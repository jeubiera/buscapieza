"""
Campanita del panel de administración.

Dos partes:
- Avisos (eventos): "pago recibido", "nueva publicación"... se guardan en avisos_admin cuando ocurren.
  Cada admin tiene su marca avisos_vistos_hasta: lo posterior cuenta como "sin ver".
- Pendientes (en vivo): lo que está esperando una acción del admin, contado directamente de la BD.
"""
import time
from datetime import timedelta

from flask import current_app
from sqlalchemy import func

from extensions import db
from models import AvisoAdmin, ahora_utc

MAX_DIAS_SIN_VER = 30


def registrar(tipo: str, icono: str, titulo: str, detalle: str = '', url: str = '/admin/dashboard'):
    """Guarda un aviso. Nunca rompe el flujo que lo llama."""
    try:
        db.session.add(AvisoAdmin(tipo=tipo[:30], icono=icono[:10], titulo=titulo[:150],
                                  detalle=(detalle or '')[:300], url=(url or '')[:300]))
        db.session.commit()
        invalidar_cache()   # un aviso nuevo suele traer un pendiente nuevo
    except Exception as e:
        db.session.rollback()
        current_app.logger.error(f'No se pudo registrar el aviso "{titulo}": {e}')


def registrar_al_terminar(*args, **kwargs):
    """Como registrar(), pero si hay una petición en curso lo hace al terminarla: registrar() hace commit,
    y llamarlo a mitad de un proceso confirmaría cambios a medias o soltaría bloqueos antes de tiempo."""
    from flask import after_this_request, has_request_context
    if not has_request_context():
        return registrar(*args, **kwargs)

    @after_this_request
    def _despues(respuesta):
        db.session.rollback()          # lo que la vista no confirmó no se debe colar con el aviso
        registrar(*args, **kwargs)
        return respuesta


def _desde(admin):
    limite = ahora_utc() - timedelta(days=MAX_DIAS_SIN_VER)
    visto = admin.avisos_vistos_hasta
    return max(visto, limite) if visto else limite


def sin_ver(admin) -> int:
    return AvisoAdmin.query.filter(AvisoAdmin.created_at > _desde(admin)).count()


def recientes(limite: int = 12):
    return AvisoAdmin.query.order_by(AvisoAdmin.created_at.desc(), AvisoAdmin.id.desc()).limit(limite).all()


def marcar_vistos(admin):
    admin.avisos_vistos_hasta = ahora_utc()
    db.session.commit()


def pendientes(confirmar: bool = True) -> list:
    """[(icono, texto, cantidad, url)] de lo que espera una acción del admin (solo lo que tiene algo).

    confirmar=True primero da por recibidos los envíos vencidos (escribe en la BD y avisa por WhatsApp).
    """
    from models import (Publicacion, Pago, Propuesta, Interes, Coincidencia, Oferta, Solicitud, Usuario,
                        ComisionReferido, Envio)
    from models import Profesional, SolicitudServicio, CotizacionServicio
    from services.envios import por_pagar_a_vendedores, confirmar_vencidos
    from services import servicios
    if confirmar:
        confirmar_vencidos()
        servicios.confirmar_vencidos()
    pagos_referidos = db.session.query(func.count(func.distinct(ComisionReferido.beneficiario_id)))\
        .filter(ComisionReferido.estado == 'disponible').scalar() or 0
    filas = [
        ('🧾', 'pago(s) por verificar', Pago.query.filter_by(estado='en_revision').count(), '/admin/pagos'),
        ('⚠️', 'reclamo(s) de envío', Envio.query.filter_by(estado='reclamado').count(), '/admin/envios?estado=reclamado'),
        ('🚚', 'envío(s) por cotizar', Envio.query.filter_by(estado='por_cotizar').count(), '/admin/envios?estado=por_cotizar'),
        ('📦', 'venta(s) por despachar', Envio.query.filter_by(estado='por_despachar').count(), '/admin/envios?estado=por_despachar'),
        ('💵', 'vendedor(es) por pagar', len(por_pagar_a_vendedores()), '/admin/envios?estado=por_pagar'),
        ('🏷️', 'publicación(es) por aprobar', Publicacion.query.filter_by(estado='pendiente').count(),
         '/admin/publicaciones?estado=pendiente'),
        ('💬', 'respuesta(s) de vendedores/compradores', Propuesta.query.filter_by(estado='pendiente', autor='usuario').count(),
         '/admin/publicaciones'),
        ('🛒', 'interesado(s) por atender', Interes.query.filter_by(estado='nuevo').count(), '/admin/publicaciones'),
        ('🎯', 'coincidencia(s) nuevas', Coincidencia.query.filter_by(estado='nueva').count(), '/admin/coincidencias'),
        ('🔍', 'búsqueda(s) pendientes', Solicitud.query.filter_by(estado='pendiente').count(),
         '/admin/solicitudes?estado=pendiente'),
        ('📦', 'oferta(s) de proveedores sin ver', Oferta.query.filter_by(estado='nueva').count(), '/admin/solicitudes'),
        ('🏪', 'proveedor(es) por verificar',
         Usuario.query.filter_by(rol='proveedor', activo=True, verificado=False).count(), '/admin/proveedores'),
        ('💸', 'referido(s) con comisiones por pagar', pagos_referidos, '/admin/referidos'),
        ('🛠️', 'servicio(s) por asignar', SolicitudServicio.query.filter_by(estado='pendiente').count(),
         '/admin/servicios?estado=pendiente'),
        ('📄', 'cotización(es) de servicio por revisar', CotizacionServicio.query.filter_by(estado='nueva').count(),
         '/admin/servicios?estado=asignada'),
        ('⚠️', 'reclamo(s) de servicio', SolicitudServicio.query.filter_by(estado='reclamada').count(),
         '/admin/servicios?estado=reclamada'),
        ('💵', 'profesional(es) por pagar', len(servicios.por_pagar_a_profesionales()),
         '/admin/servicios?estado=completada'),
        ('👷', 'profesional(es) por verificar', Profesional.query.filter_by(estado='pendiente').count(),
         '/admin/servicios/profesionales?estado=pendiente'),
        ('💾', 'copia del respaldo en Google Drive atrasada', 1 if _respaldo_atrasado() else 0,
         '/admin/configuracion#respaldos'),
    ]
    return [f for f in filas if f[2]]


def _respaldo_atrasado() -> bool:
    try:
        from services.respaldos import atrasada
        return atrasada()
    except Exception as e:
        current_app.logger.error(f'Estado de respaldos: {e}')
        return False


def resumen(admin) -> dict:
    """Números de la campanita (se pinta en cada página del admin y se refresca cada minuto).

    El total de pendientes (una docena de COUNT) es igual para todos los admins: se guarda unos
    segundos para no repetirlo en cada página. La lista completa y la confirmación automática de
    envíos vencidos se hacen al abrir el panel o la página de envíos, no aquí.
    """
    return {'sin_ver': sin_ver(admin), 'total_pendientes': _total_pendientes()}


CACHE_SEGUNDOS = 30
_cache_total = {'en': 0.0, 'valor': 0}


def _total_pendientes() -> int:
    ahora = time.monotonic()
    if ahora - _cache_total['en'] >= CACHE_SEGUNDOS:
        _cache_total['valor'] = sum(f[2] for f in pendientes(confirmar=False))
        _cache_total['en'] = ahora
    return _cache_total['valor']


def invalidar_cache():
    _cache_total['en'] = 0.0
