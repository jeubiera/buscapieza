"""
Tareas de notificación pensadas para ejecutarse con services.tareas.en_segundo_plano.
Reciben IDs y vuelven a cargar los objetos en su propia sesión.
"""
from flask import current_app
from extensions import db
from services.avisos import registrar as avisar


def tarea_nueva_solicitud(sol_id: int):
    from models import Solicitud
    from services.whatsapp_svc import notificar_broker_nueva_solicitud
    from services.push_svc import notificar_nueva_solicitud

    sol = db.session.get(Solicitud, sol_id)
    if not sol:
        return
    avisar('solicitud', '🔍', f'Nueva búsqueda {sol.codigo}', sol.titulo, f'/admin/solicitud/{sol.id}')
    for envio in (notificar_broker_nueva_solicitud, notificar_nueva_solicitud):
        try:
            envio(sol)
        except Exception as e:
            current_app.logger.error(f"{envio.__name__} ({sol.codigo}): {e}")


def tarea_nueva_oferta(oferta_id: int):
    from models import Oferta
    from services.whatsapp_svc import notificar_broker_nueva_oferta
    from services.push_svc import notificar_nueva_oferta

    oferta = db.session.get(Oferta, oferta_id)
    if not oferta:
        return
    avisar('oferta', '📦', f'Nueva oferta para {oferta.solicitud.codigo}',
           f'{oferta.proveedor.empresa or oferta.proveedor.nombre} · {oferta.solicitud.titulo}',
           f'/admin/solicitud/{oferta.solicitud_id}')
    for envio in (notificar_broker_nueva_oferta, notificar_nueva_oferta):
        try:
            envio(oferta, oferta.solicitud)
        except Exception as e:
            current_app.logger.error(f"{envio.__name__} (oferta {oferta_id}): {e}")


def tarea_notificar_proveedores(sol_id: int):
    """WhatsApp a cada proveedor verificado + push masivo. El resultado queda en el log."""
    from models import Solicitud, Usuario
    from services.whatsapp_svc import notificar_proveedor_solicitud
    from services.push_svc import enviar_push_a_todos_proveedores

    sol = db.session.get(Solicitud, sol_id)
    if not sol:
        return
    proveedores = (Usuario.query.filter_by(rol='proveedor', activo=True, verificado=True)
                   .filter(Usuario.id != sol.cliente_id).all())     # un proveedor que busca no se avisa a sí mismo

    wa_ok = 0
    for prov in proveedores:
        try:
            if notificar_proveedor_solicitud(prov, sol):
                wa_ok += 1
        except Exception as e:
            current_app.logger.error(f"WA proveedor {prov.id}: {e}")

    push_ok = 0
    try:
        push_ok = enviar_push_a_todos_proveedores(
            titulo=f"🔍 {sol.titulo[:50]}",
            cuerpo=f"Nueva solicitud {sol.codigo} — ¿Tienes esta pieza?",
            url=f"/ofertas/hacer/{sol.id}",
            excluir_id=sol.cliente_id,
        )
    except Exception as e:
        current_app.logger.error(f"Push proveedores: {e}")

    current_app.logger.info(
        f"{sol.codigo}: WhatsApp {wa_ok}/{len(proveedores)} proveedores · Push {push_ok} dispositivos")


# ── Compraventa ───────────────────────────────────────────────────────────────

def tarea_nueva_publicacion(pub_id: int):
    from models import Publicacion
    from services.whatsapp_svc import notificar_broker_nueva_publicacion
    from services.push_svc import enviar_push_broker

    pub = db.session.get(Publicacion, pub_id)
    if not pub:
        return
    avisar('publicacion', '🏷️', f'Publicación por aprobar {pub.codigo}', pub.titulo, f'/admin/publicacion/{pub.id}')
    try:
        notificar_broker_nueva_publicacion(pub)
    except Exception as e:
        current_app.logger.error(f"WA nueva publicación {pub.codigo}: {e}")
    try:
        enviar_push_broker(f"🏷️ Para revisar: {pub.codigo}", pub.titulo[:80], f"/admin/publicacion/{pub.id}")
    except Exception as e:
        current_app.logger.error(f"Push nueva publicación {pub.codigo}: {e}")


def tarea_nuevo_interes(interes_id: int):
    from models import Interes
    from services.whatsapp_svc import notificar_broker_interes
    from services.push_svc import enviar_push_broker

    interes = db.session.get(Interes, interes_id)
    if not interes:
        return
    pub = interes.publicacion
    avisar('interes', '🛒', f'Interesado en {pub.codigo}', f'{interes.comprador.nombre} · {pub.titulo}',
           f'/admin/publicacion/{pub.id}')
    try:
        notificar_broker_interes(interes)
    except Exception as e:
        current_app.logger.error(f"WA interés {pub.codigo}: {e}")
    try:
        enviar_push_broker(f"🛒 Interesado en {pub.codigo}", pub.titulo[:80], f"/admin/publicacion/{pub.id}")
    except Exception as e:
        current_app.logger.error(f"Push interés {pub.codigo}: {e}")


def tarea_estado_publicacion(pub_id: int):
    from models import Publicacion
    from services.whatsapp_svc import notificar_vendedor_estado

    pub = db.session.get(Publicacion, pub_id)
    if pub:
        try:
            notificar_vendedor_estado(pub)
        except Exception as e:
            current_app.logger.error(f"WA estado publicación {pub.codigo}: {e}")


# ── Negociación y coincidencias (Fase 2) ──────────────────────────────────────

def tarea_propuesta(prop_id: int, evento: str):
    """
    evento='nueva'  → propuesta del admin: avisar al vendedor o al comprador.
    otro evento     → respuesta del usuario (aceptada/contraofertada/rechazada): avisar al broker.
    """
    from models import Propuesta
    from services import whatsapp_svc as wa
    from services.push_svc import enviar_push_broker

    prop = db.session.get(Propuesta, prop_id)
    if not prop:
        return
    try:
        if evento == 'nueva':
            if prop.tipo == 'vendedor':
                wa.notificar_vendedor_propuesta(prop)
            else:
                wa.notificar_comprador_cotizacion(prop)
        else:
            avisar('propuesta', '💬', f"{'Vendedor' if prop.tipo == 'vendedor' else 'Comprador'} {evento}: {prop.publicacion.codigo}",
                   f'RD${prop.monto:,.0f} · {prop.publicacion.titulo}', f'/admin/publicacion/{prop.publicacion_id}')
            wa.notificar_broker_respuesta(prop, evento)
            enviar_push_broker(f"💬 {'Vendedor' if prop.tipo == 'vendedor' else 'Comprador'}: {evento}",
                               f"{prop.publicacion.codigo} · RD${prop.monto:,.0f}",
                               f"/admin/publicacion/{prop.publicacion_id}")
    except Exception as e:
        current_app.logger.error(f"Notificación de propuesta {prop_id} ({evento}): {e}")


def _avisar_coincidencias(nuevas):
    from services.whatsapp_svc import notificar_broker_coincidencias
    from services.push_svc import enviar_push_broker
    if not nuevas:
        return
    avisar('coincidencia', '🎯', f'{len(nuevas)} coincidencia(s) nueva(s)', nuevas[0].publicacion.titulo, '/admin/coincidencias')
    try:
        notificar_broker_coincidencias(nuevas)
        enviar_push_broker(f"🎯 {len(nuevas)} coincidencia(s)", nuevas[0].publicacion.titulo[:80], '/admin/coincidencias')
    except Exception as e:
        current_app.logger.error(f"Aviso de coincidencias: {e}")


def tarea_coincidencias_publicacion(pub_id: int):
    from models import Publicacion
    from services.coincidencias import detectar_para_publicacion
    pub = db.session.get(Publicacion, pub_id)
    if pub:
        _avisar_coincidencias(detectar_para_publicacion(pub))


def tarea_coincidencias_solicitud(sol_id: int):
    from models import Solicitud
    from services.coincidencias import detectar_para_solicitud
    sol = db.session.get(Solicitud, sol_id)
    if sol:
        _avisar_coincidencias(detectar_para_solicitud(sol))


def tarea_ofrecer_coincidencia(coinc_id: int):
    from models import Coincidencia
    from services.whatsapp_svc import notificar_cliente_coincidencia
    c = db.session.get(Coincidencia, coinc_id)
    if c:
        try:
            notificar_cliente_coincidencia(c)
        except Exception as e:
            current_app.logger.error(f"Ofrecer coincidencia {coinc_id}: {e}")



# ── Pagos (Fase 3) ────────────────────────────────────────────────────────────

def tarea_pago(pago_id: int, evento: str):
    """evento: 'comprobante' → broker · 'aprobado_pasarela' → broker y usuario · 'resuelto' → usuario."""
    from models import Pago
    from services import whatsapp_svc as wa
    from services.push_svc import enviar_push_broker

    pago = db.session.get(Pago, pago_id)
    if not pago:
        return
    if evento == 'comprobante':
        avisar('pago', '🧾', f'Comprobante por verificar {pago.referencia}',
               f'RD${pago.monto:,.2f} · {pago.descripcion}', '/admin/pagos')
    elif evento == 'aprobado_pasarela':
        avisar('pago', '💳', f'Pago con tarjeta aprobado {pago.referencia}',
               f'RD${pago.monto:,.2f} · {pago.descripcion}', '/admin/pagos?estado=aprobado')
    try:
        if evento == 'comprobante':
            wa.notificar_broker_pago(pago, 'comprobante')
            enviar_push_broker(f"🧾 Comprobante {pago.referencia}", f"RD${pago.monto:,.0f}", '/admin/pagos')
        elif evento == 'aprobado_pasarela':
            wa.notificar_broker_pago(pago, 'aprobado')
            wa.notificar_usuario_pago(pago)
        else:
            wa.notificar_usuario_pago(pago)
    except Exception as e:
        current_app.logger.error(f"Notificación de pago {pago_id} ({evento}): {e}")
    if pago.concepto == 'venta' and pago.estado == 'aprobado' and pago.transaccion_id:
        env = pago.transaccion.envio
        if env and env.estado == 'por_despachar' and evento in ('aprobado_pasarela', 'resuelto'):
            tarea_envio(env.id, 'por_despachar')
        if pago.transaccion.servicio_id and evento in ('aprobado_pasarela', 'resuelto'):
            from services.servicios import tarea_servicio
            tarea_servicio(pago.transaccion.servicio_id, 'pagada')     # al profesional: datos del cliente
        tarea_comisiones_referido(pago.transaccion_id)



# ── Referidos ─────────────────────────────────────────────────────────────────

def tarea_comisiones_referido(trans_id: int, desde=None):
    """Avisa a cada persona de la red que ganó una comisión por esta compra (desde: solo las creadas después)."""
    from models import ComisionReferido
    from services.whatsapp_svc import notificar_comision_referido
    q = ComisionReferido.query.filter_by(transaccion_id=trans_id)
    if desde is not None:
        q = q.filter(ComisionReferido.created_at >= desde)
    for c in q.all():
        try:
            notificar_comision_referido(c)
        except Exception as e:
            current_app.logger.error(f"Aviso de comisión de referido {c.id}: {e}")


def tarea_liquidacion_referido(liq_id: int):
    from models import LiquidacionReferido
    from services.whatsapp_svc import notificar_liquidacion_referido
    liq = db.session.get(LiquidacionReferido, liq_id)
    if liq:
        try:
            notificar_liquidacion_referido(liq)
        except Exception as e:
            current_app.logger.error(f"Aviso de liquidación {liq_id}: {e}")


# ── Envíos ────────────────────────────────────────────────────────────────────

def tarea_envio(envio_id: int, evento: str):
    from models import Envio
    from services.envios import notificar
    env = db.session.get(Envio, envio_id)
    if env:
        try:
            notificar(env, evento)
        except Exception as e:
            current_app.logger.error(f"Aviso de envío {envio_id} ({evento}): {e}")
        if evento == 'entregado' and env.entregado_en:
            # Las comisiones de referidos nacen al entregar; las de ventas viejas ya se avisaron al pagar
            tarea_comisiones_referido(env.transaccion_id, desde=env.entregado_en)
