"""
Área de Servicios: profesionales verificados (electricistas, plomeros, maestros constructores...)
que BuscatodoRD asigna a los clientes, cobrando su comisión y respondiendo por el trabajo.

Flujo de una solicitud (estado):
  pendiente  → el admin asigna un profesional                         → asignada
  asignada   → el profesional cotiza (mano de obra + lista de materiales); el admin fija el precio
               y decide si ofrecer los materiales comprados por BuscatodoRD → cotizada
  cotizada   → el cliente acepta (con o sin materiales) → aceptada (se crea la transacción)
               o rechaza → asignada (el admin reasigna o pide otra cotización)
  aceptada   → el cliente paga a BuscatodoRD                           → en_curso
  en_curso   → el profesional marca el trabajo como terminado          → terminada
  terminada  → el cliente confirma (o pasa el plazo sin reclamo)        → completada (se paga al profesional)
               o reclama                                               → reclamada
  reclamada  → el admin decide caso a caso: completar (pagar) o cancelar (devolución)

Privacidad: el profesional ve provincia, sector, descripción y fotos; la dirección exacta y el teléfono
del cliente solo después del pago. Los documentos del profesional son privados (solo el admin).
"""
from datetime import timedelta
from decimal import Decimal, ROUND_HALF_UP

from flask import current_app

from extensions import db
from models import (Especialidad, Profesional, DocumentoProfesional, SolicitudServicio, ServicioFoto,
                    CotizacionServicio, Transaccion, Rating, Provincia, ahora_utc)

CENTAVO = Decimal('0.01')
MAX_FOTOS_SOLICITUD = 4
MAX_FOTOS_TRABAJOS = 6

ESPECIALIDADES_INICIALES = [
    # (nombre, icono, pide número de colegiatura CODIA)
    ('Electricista', '⚡', False),
    ('Plomero', '🔧', False),
    ('Maestro constructor', '🧱', False),
    ('Ingeniero civil', '📐', True),
    ('Arquitecto', '🏛️', True),
    ('Técnico de aire acondicionado', '❄️', False),
    ('Pintor', '🎨', False),
    ('Carpintero / Ebanista', '🪚', False),
    ('Herrero / Soldador', '🔥', False),
    ('Técnico de electrodomésticos', '🔌', False),
]

NOMBRES_ESTADO = {
    'pendiente': ('badge-orange', '⏳ Buscando profesional'),
    'asignada': ('badge-yellow', '👷 Profesional asignado'),
    'cotizada': ('badge-blue', '📄 Cotización lista'),
    'aceptada': ('badge-blue', '💳 Pendiente de pago'),
    'en_curso': ('badge-green', '🛠️ En curso'),
    'terminada': ('badge-yellow', '✅ Por confirmar'),
    'reclamada': ('badge-red', '⚠️ Reclamo abierto'),
    'completada': ('badge-green', '🏁 Completado'),
    'cancelada': ('badge-gray', 'Cancelada'),
}
NOMBRES_PROFESIONAL = {
    'pendiente': ('badge-orange', '⏳ En revisión'),
    'verificado': ('badge-green', '✅ Verificado'),
    'rechazado': ('badge-red', '✏️ Necesita cambios'),
    'suspendido': ('badge-gray', '⛔ Suspendido'),
}


class ErrorServicio(Exception):
    pass


def _dinero(valor) -> Decimal:
    return Decimal(valor).quantize(CENTAVO, ROUND_HALF_UP)


def _aviso(*args):
    from services.avisos import registrar_al_terminar
    registrar_al_terminar(*args)


def sembrar_especialidades():
    if Especialidad.query.first():
        return
    for i, (nombre, icono, colegiatura) in enumerate(ESPECIALIDADES_INICIALES):
        db.session.add(Especialidad(nombre=nombre, icono=icono, pide_colegiatura=colegiatura, activa=True, orden=i))


def especialidades_activas():
    return Especialidad.query.filter_by(activa=True).order_by(Especialidad.orden).all()


# ── Profesionales ─────────────────────────────────────────────────────────────────────────────────

def _guardar_documento(prof, tipo, archivo):
    from services.archivos import es_comprobante_valido, es_imagen_valida
    from services.cloudinary_svc import subir_documento_privado, subir_imagen
    if tipo == 'trabajo':
        if not es_imagen_valida(archivo):
            raise ErrorServicio(f'"{archivo.filename}" no es una foto válida (JPG, PNG, WEBP)')
        url, pid = subir_imagen(archivo, carpeta='buscatodo/trabajos')
        doc = DocumentoProfesional(tipo=tipo, url=url, referencia=f'pub:{pid}', nombre=archivo.filename[:200])
    else:
        if not es_comprobante_valido(archivo):
            raise ErrorServicio(f'"{archivo.filename}" debe ser una foto o un PDF')
        doc = DocumentoProfesional(tipo=tipo, referencia=subir_documento_privado(archivo),
                                   nombre=archivo.filename[:200])
    prof.documentos.append(doc)


def normalizar_ciudad(valor) -> str:
    """'  santiago  DE los caballeros ' → 'Santiago de los Caballeros' (para que el filtro agrupe igual)."""
    import re as _re
    palabras = _re.sub(r'\s+', ' ', (valor or '').strip())[:80].split(' ')
    menores = {'de', 'del', 'la', 'las', 'los', 'el', 'y'}
    return ' '.join(p.lower() if i and p.lower() in menores else p[:1].upper() + p[1:].lower()
                    for i, p in enumerate(palabras) if p)


def ciudades_registradas() -> list:
    """Ciudades que ya escribieron los profesionales (para sugerirlas y filtrar)."""
    return [c for (c,) in db.session.query(Profesional.ciudad).filter(Profesional.ciudad.isnot(None))
            .distinct().order_by(Profesional.ciudad)]


def crear_perfil_inicial(usuario, especialidad_ids, provincia_id=None, avisar_admin=True) -> Profesional:
    """Paso 1 (al crear la cuenta con "Soy Profesional"): el perfil nace ya con su profesión, así aparece
    en Pendientes del admin aunque todavía no haya subido los documentos (paso 2, registrar_profesional)."""
    if usuario.rol == 'admin':
        raise ErrorServicio('El administrador no puede ser profesional')
    if usuario.perfil_profesional:
        raise ErrorServicio('Ya tiene perfil de profesional')
    especialidades = Especialidad.query.filter(Especialidad.id.in_(especialidad_ids or [0]),
                                               Especialidad.activa.is_(True)).all()
    if not especialidades:
        raise ErrorServicio('Elige la profesión u oficio')
    prof = Profesional(usuario_id=usuario.id, especialidades=especialidades)
    provincia = db.session.get(Provincia, provincia_id) if provincia_id else None
    if provincia:
        prof.provincias = [provincia]
    db.session.add(prof)
    db.session.flush()
    if avisar_admin:
        _aviso('profesional', '👷', f'Nuevo profesional (faltan documentos): {usuario.nombre}',
               ', '.join(e.nombre for e in especialidades) + f' · {usuario.whatsapp or usuario.telefono}',
               f'/admin/servicios/profesionales/{prof.id}')
    return prof


def tarea_invitar_documentos(prof_id: int):
    """WhatsApp al cliente que el admin marcó como profesional: falta subir los documentos."""
    from services import whatsapp_svc as wa
    prof = db.session.get(Profesional, prof_id)
    if not prof or not _numero(prof.usuario):
        return
    marca = current_app.config.get('BROKER_NOMBRE', 'BuscatodoRD')
    nombre = (prof.usuario.nombre or '').split()[0] if prof.usuario.nombre else ''
    oficios = ', '.join(e.nombre for e in prof.especialidades)
    texto = (f"👷 *{marca}* — Hola {nombre}, activamos tu perfil de profesional ({oficios}). "
             f"Para verificarte y enviarte trabajos solo falta subir tu cédula y el certificado de no "
             f"antecedentes. Entra con tu misma cuenta aquí: {wa._url('/servicios/profesional/registro')}")
    try:
        wa._enviar(_numero(prof.usuario), texto)
    except Exception as e:
        current_app.logger.error(f'WhatsApp invitación profesional {prof.id}: {e}')


def registrar_profesional(usuario, datos: dict, especialidad_ids, provincia_ids, archivos: dict) -> Profesional:
    """Alta (o reenvío tras un rechazo) del perfil profesional. archivos = {tipo: [FileStorage, ...]}."""
    if usuario.rol == 'admin':
        raise ErrorServicio('El administrador no puede registrarse como profesional')
    prof = usuario.perfil_profesional
    if prof and prof.estado != 'rechazado' and not (prof.estado == 'pendiente' and not prof.documentos_completos):
        raise ErrorServicio('Ya tienes un perfil de profesional')
    especialidades = Especialidad.query.filter(Especialidad.id.in_(especialidad_ids or [0]),
                                               Especialidad.activa.is_(True)).all()
    provincias = Provincia.query.filter(Provincia.id.in_(provincia_ids or [0])).all()
    descripcion = (datos.get('descripcion') or '').strip()
    colegiatura = (datos.get('colegiatura') or '').strip()[:40]
    ciudad = normalizar_ciudad(datos.get('ciudad'))
    try:
        experiencia = int(datos.get('experiencia') or 0)
    except ValueError:
        experiencia = -1

    errores = []
    if not especialidades:
        errores.append('Elige al menos una especialidad')
    if not provincias:
        errores.append('Elige al menos una provincia donde trabajas')
    if len(descripcion) < 20:
        errores.append('Cuéntanos sobre tu experiencia (al menos 20 caracteres)')
    if not ciudad:
        errores.append('Indica tu ciudad o municipio')
    if not 0 <= experiencia <= 70:
        errores.append('Indica tus años de experiencia')
    if any(e.pide_colegiatura for e in especialidades) and not colegiatura:
        errores.append('Para ingeniería o arquitectura indica tu número de colegiatura (CODIA)')
    tiene = {t: bool([f for f in archivos.get(t, []) if f and f.filename]) for t in ('cedula', 'antecedentes')}
    ya_tiene = {d.tipo for d in prof.documentos} if prof else set()
    if not tiene['cedula'] and 'cedula' not in ya_tiene:
        errores.append('Sube una foto de tu cédula')
    if not tiene['antecedentes'] and 'antecedentes' not in ya_tiene:
        errores.append('Sube tu certificado de no antecedentes penales')
    if errores:
        raise ErrorServicio(' · '.join(errores))

    if not prof:
        prof = Profesional(usuario_id=usuario.id)
        db.session.add(prof)
    prof.descripcion, prof.experiencia, prof.colegiatura = descripcion[:3000], experiencia, colegiatura or None
    prof.ciudad = ciudad
    prof.especialidades, prof.provincias = especialidades, provincias
    prof.estado, prof.motivo = 'pendiente', None

    fotos = 0
    for tipo in ('cedula', 'antecedentes', 'colegiatura', 'certificado', 'trabajo'):
        for archivo in [f for f in archivos.get(tipo, []) if f and f.filename]:
            if tipo == 'trabajo':
                if len(prof.fotos_trabajos) >= MAX_FOTOS_TRABAJOS:
                    continue
                fotos += 1
            _guardar_documento(prof, tipo, archivo)
    db.session.flush()
    _aviso('profesional', '👷', f'Profesional por verificar: {usuario.nombre}',
           ', '.join(e.nombre for e in especialidades), f'/admin/servicios/profesionales/{prof.id}')
    return prof


def cambiar_estado_profesional(prof: Profesional, accion: str, motivo: str = ''):
    motivo = (motivo or '').strip()
    if accion == 'verificar':
        prof.estado, prof.motivo, prof.verificado_en = 'verificado', None, ahora_utc()
    elif accion in ('rechazar', 'suspender'):
        if len(motivo) < 5:
            raise ErrorServicio('Escribe el motivo para que el profesional sepa qué corregir')
        prof.estado, prof.motivo = ('rechazado' if accion == 'rechazar' else 'suspendido'), motivo[:2000]
    else:
        raise ErrorServicio('Acción no válida')


def estadisticas(prof: Profesional) -> dict:
    """Calificación promedio y trabajos completados (en SQL)."""
    from sqlalchemy import func
    prom, n = db.session.query(func.avg(Rating.calificacion_general), func.count(Rating.id)).filter(
        Rating.proveedor_id == prof.usuario_id, Rating.visible.is_(True),
        Rating.calificacion_general.isnot(None)).one()
    completados = prof.servicios.filter_by(estado='completada').count()
    return {'rating': round(float(prom), 1) if prom else None, 'opiniones': n, 'completados': completados}


def estadisticas_varios(profesionales) -> dict:
    """estadisticas() de muchos a la vez, con 2 consultas agregadas (no 2 por profesional)."""
    from sqlalchemy import func
    if not profesionales:
        return {}
    por_usuario = {p.usuario_id: p.id for p in profesionales}
    ratings = {uid: (prom, n) for uid, prom, n in db.session.query(
        Rating.proveedor_id, func.avg(Rating.calificacion_general), func.count(Rating.id)).filter(
        Rating.proveedor_id.in_(list(por_usuario)), Rating.visible.is_(True),
        Rating.calificacion_general.isnot(None)).group_by(Rating.proveedor_id)}
    completados = dict(db.session.query(SolicitudServicio.profesional_id, func.count(SolicitudServicio.id)).filter(
        SolicitudServicio.profesional_id.in_(list(por_usuario.values())),
        SolicitudServicio.estado == 'completada').group_by(SolicitudServicio.profesional_id))
    resultado = {}
    for p in profesionales:
        prom, n = ratings.get(p.usuario_id, (None, 0))
        resultado[p.id] = {'rating': round(float(prom), 1) if prom else None, 'opiniones': n,
                           'completados': completados.get(p.id, 0)}
    return resultado


def sugerir_profesionales(sol: SolicitudServicio) -> list:
    """Verificados de esa especialidad; primero los que cubren la provincia, luego por calificación."""
    candidatos = (Profesional.query.filter_by(estado='verificado')
                  .filter(Profesional.especialidades.any(Especialidad.id == sol.especialidad_id)).all())
    filas = []
    todas = estadisticas_varios(candidatos)
    for p in candidatos:
        if not p.usuario.activo:
            continue
        est = todas[p.id]
        cubre = sol.provincia_id is None or any(pr.id == sol.provincia_id for pr in p.provincias)
        filas.append({'profesional': p, 'cubre': cubre, **est})
    filas.sort(key=lambda f: (not f['cubre'], -(f['rating'] or 0), -f['completados']))
    return filas


# ── Solicitudes del cliente ───────────────────────────────────────────────────────────────────────

def crear_solicitud(cliente, datos: dict, fotos) -> SolicitudServicio:
    from services.archivos import es_imagen_valida
    from services.cloudinary_svc import subir_imagen
    if cliente.rol == 'admin':
        raise ErrorServicio('El administrador no solicita servicios')
    esp = db.session.get(Especialidad, datos.get('especialidad_id') or 0)
    titulo = (datos.get('titulo') or '').strip()
    descripcion = (datos.get('descripcion') or '').strip()
    prov = db.session.get(Provincia, datos.get('provincia_id') or 0) if datos.get('provincia_id') else None
    errores = []
    if not esp or not esp.activa:
        errores.append('Elige qué tipo de profesional necesitas')
    if not titulo:
        errores.append('Indica qué necesitas')
    if len(descripcion) < 15:
        errores.append('Describe el trabajo (al menos 15 caracteres)')
    if not prov:
        errores.append('Elige la provincia')
    if not (datos.get('direccion') or '').strip():
        errores.append('Indica la dirección (solo la verá el profesional después del pago)')
    if errores:
        raise ErrorServicio(' · '.join(errores))
    sol = SolicitudServicio(
        cliente_id=cliente.id, especialidad_id=esp.id, provincia_id=prov.id,
        sector=(datos.get('sector') or '').strip()[:120] or None,
        direccion=(datos.get('direccion') or '').strip()[:300],
        titulo=titulo[:200], descripcion=descripcion[:5000],
        urgencia='urgente' if datos.get('urgencia') == 'urgente' else 'normal',
        cuando=(datos.get('cuando') or '').strip()[:120] or None,
    )
    db.session.add(sol)
    db.session.flush()
    sol.generar_codigo()
    subidas = 0
    for f in [f for f in (fotos or []) if f and f.filename][:MAX_FOTOS_SOLICITUD]:
        if not es_imagen_valida(f):
            continue
        url, pid = subir_imagen(f, carpeta='buscatodo/servicios')
        db.session.add(ServicioFoto(servicio_id=sol.id, url=url, public_id=pid, orden=subidas))
        subidas += 1
    _aviso('servicio', '🛠️', f'Servicio solicitado {sol.codigo}', f'{esp.nombre} · {titulo[:80]}',
           f'/admin/servicios/{sol.id}')
    return sol


def asignar(sol: SolicitudServicio, prof: Profesional):
    if sol.estado not in ('pendiente', 'asignada', 'cotizada'):
        raise ErrorServicio('Esta solicitud ya no se puede reasignar')
    if not prof or prof.estado != 'verificado':
        raise ErrorServicio('Solo se pueden asignar profesionales verificados')
    if prof.usuario_id == sol.cliente_id:
        raise ErrorServicio('El profesional no puede ser el mismo cliente')
    for c in sol.cotizaciones.filter(CotizacionServicio.estado.in_(['nueva', 'enviada'])).all():
        c.estado, c.respondida_en = 'retirada', ahora_utc()
    sol.profesional_id, sol.estado = prof.id, 'asignada'


def cotizar(sol: SolicitudServicio, prof: Profesional, mano_obra, alcance: str, duracion: str = '',
            materiales: str = '') -> CotizacionServicio:
    """El profesional (o el admin por él) cotiza la mano de obra y, si hacen falta, los materiales."""
    if sol.profesional_id != prof.id:
        raise ErrorServicio('Este trabajo no está asignado a ti')
    if sol.estado != 'asignada':
        raise ErrorServicio('Ahora mismo no se puede cotizar este trabajo')
    if sol.cotizaciones.filter_by(estado='nueva').first():
        raise ErrorServicio('Ya enviaste una cotización; BuscatodoRD la está revisando')
    mano_obra = _dinero(mano_obra)
    alcance = (alcance or '').strip()
    if mano_obra <= 0:
        raise ErrorServicio('Indica cuánto cobras por la mano de obra')
    if len(alcance) < 10:
        raise ErrorServicio('Describe qué incluye el trabajo (al menos 10 caracteres)')
    cot = CotizacionServicio(servicio_id=sol.id, profesional_id=prof.id, mano_obra=mano_obra,
                             alcance=alcance[:5000], duracion=(duracion or '').strip()[:100] or None,
                             materiales=(materiales or '').strip()[:5000] or None)
    db.session.add(cot)
    db.session.flush()
    _aviso('servicio', '📄', f'Cotización recibida {sol.codigo}',
           f'{prof.usuario.nombre}: mano de obra RD${mano_obra:,.2f}'
           + (' · con lista de materiales' if cot.materiales else ''), f'/admin/servicios/{sol.id}')
    return cot


def enviar_al_cliente(cot: CotizacionServicio, porcentaje, ofrece_materiales: bool, costo_materiales=None,
                      precio_materiales=None, nota: str = ''):
    """El admin fija el precio al cliente (mano de obra + su %) y, si quiere, ofrece los materiales."""
    from services import config_svc
    sol = cot.servicio
    if cot.estado != 'nueva' or sol.estado != 'asignada':
        raise ErrorServicio('Esta cotización ya fue enviada o no está vigente')
    porcentaje = Decimal(porcentaje)
    lim = config_svc.comisiones()
    if not lim['comision_minima'] <= porcentaje <= lim['comision_maxima']:
        raise ErrorServicio(f"El % debe estar entre {lim['comision_minima']} y {lim['comision_maxima']}")
    cot.porcentaje = porcentaje
    cot.precio_mano_obra = _dinero(Decimal(cot.mano_obra) * (1 + porcentaje / 100))
    cot.ofrece_materiales = bool(ofrece_materiales)
    if cot.ofrece_materiales:
        costo, precio = _dinero(costo_materiales or 0), _dinero(precio_materiales or 0)
        if costo <= 0 or precio <= 0:
            raise ErrorServicio('Indica cuánto te cuestan los materiales y a cuánto se los cobras al cliente')
        if precio < costo:
            raise ErrorServicio('El precio de los materiales al cliente no puede ser menor que su costo')
        cot.costo_materiales, cot.precio_materiales = costo, precio
    else:
        cot.costo_materiales = cot.precio_materiales = None
    cot.nota_cliente = (nota or '').strip()[:2000] or None
    cot.estado, cot.enviada_en = 'enviada', ahora_utc()
    sol.estado = 'cotizada'


def responder_cliente(sol: SolicitudServicio, cliente, acepta: bool, con_materiales: bool = False,
                      motivo: str = ''):
    """El cliente acepta (crea la transacción pendiente de pago) o rechaza la cotización."""
    if sol.cliente_id != cliente.id:
        raise ErrorServicio('Esta solicitud no es tuya')
    cot = sol.cotizaciones.filter_by(estado='enviada').first()
    if sol.estado != 'cotizada' or not cot:
        raise ErrorServicio('No hay una cotización esperando tu respuesta')
    cot.respondida_en = ahora_utc()
    if not acepta:
        cot.estado, cot.motivo_rechazo = 'rechazada', (motivo or '').strip()[:2000] or None
        sol.estado = 'asignada'
        _aviso('servicio', '↩️', f'Cotización rechazada {sol.codigo}', cot.motivo_rechazo or 'Sin motivo',
               f'/admin/servicios/{sol.id}')
        return None
    con_materiales = bool(con_materiales and cot.ofrece_materiales)
    cot.estado, cot.con_materiales = 'aceptada', con_materiales
    trans = Transaccion(servicio_id=sol.id, cliente_id=sol.cliente_id, proveedor_id=cot.profesional.usuario_id,
                        precio_proveedor=cot.mano_obra, precio_cliente=cot.total_cliente(con_materiales),
                        costo_materiales=cot.costo_materiales if con_materiales else Decimal('0'),
                        comision_broker=0, estado_pago='pendiente')
    trans.calcular_comision()
    db.session.add(trans)
    sol.estado = 'aceptada'
    db.session.flush()
    _aviso('servicio', '🤝', f'Cotización aceptada {sol.codigo}',
           f'RD${trans.precio_cliente:,.2f}' + (' · BuscatodoRD compra los materiales' if con_materiales else ''),
           f'/admin/servicios/{sol.id}')
    return trans


def cancelar(sol: SolicitudServicio, por: str):
    """Antes del pago, el cliente o el admin pueden cancelar."""
    if sol.estado not in ('pendiente', 'asignada', 'cotizada', 'aceptada'):
        raise ErrorServicio('Con el pago hecho ya no se puede cancelar desde aquí; escríbenos')
    trans = sol.transaccion_activa()
    if trans and trans.estado_pago == 'pagado':
        raise ErrorServicio('Este servicio ya está pagado; escríbenos para cancelarlo')
    if trans:
        trans.estado_pago = 'cancelado'
    for c in sol.cotizaciones.filter(CotizacionServicio.estado.in_(['nueva', 'enviada', 'aceptada'])).all():
        c.estado = 'retirada'
    sol.estado = 'cancelada'
    if por == 'cliente':
        _aviso('servicio', '✖️', f'Servicio cancelado por el cliente {sol.codigo}', sol.titulo[:120],
               f'/admin/servicios/{sol.id}')


def al_pagar(trans: Transaccion):
    """Se llama cuando el cliente paga (en línea o registrado por el admin)."""
    sol = trans.servicio
    if sol and sol.estado == 'aceptada':
        sol.estado = 'en_curso'
        cot = sol.cotizacion_vigente()
        if cot and cot.con_materiales:
            _aviso('servicio', '🧰', f'Comprar materiales {sol.codigo}',
                   f'El cliente pagó con materiales incluidos (costo RD${cot.costo_materiales:,.2f}). '
                   'Coordina la compra y la entrega al profesional.', f'/admin/servicios/{sol.id}')


def marcar_terminado(sol: SolicitudServicio, prof: Profesional, nota: str = ''):
    if sol.profesional_id != prof.id:
        raise ErrorServicio('Este trabajo no está asignado a ti')
    if sol.estado != 'en_curso':
        raise ErrorServicio('Este trabajo no está en curso')
    sol.estado, sol.terminado_en = 'terminada', ahora_utc()
    sol.nota_profesional = (nota or '').strip()[:500] or None


def limite_confirmacion(sol: SolicitudServicio):
    from services.envios import horas_confirmacion
    return sol.terminado_en + timedelta(hours=horas_confirmacion()) if sol.terminado_en else None


def confirmar(sol: SolicitudServicio, por: str) -> bool:
    """El trabajo queda completado: se puede pagar al profesional y nacen las comisiones de referidos."""
    if sol.estado == 'completada':
        return False
    if sol.estado not in ('terminada', 'reclamada') or (sol.estado == 'reclamada' and por != 'admin'):
        raise ErrorServicio('Este trabajo no se puede confirmar ahora')
    sol.estado, sol.completado_en, sol.confirmado_por = 'completada', ahora_utc(), por
    trans = sol.transaccion_activa()
    if trans:
        from services.referidos import generar_comisiones
        generar_comisiones(trans)
    _aviso('servicio', '💵', f'Servicio completado {sol.codigo}: pagar al profesional',
           f'{sol.profesional.usuario.nombre if sol.profesional else ""} · '
           f'RD${trans.precio_proveedor:,.2f}' if trans else '', f'/admin/servicios/{sol.id}')
    return True


def reclamar(sol: SolicitudServicio, cliente, texto: str):
    if sol.cliente_id != cliente.id:
        raise ErrorServicio('Esta solicitud no es tuya')
    if sol.estado not in ('en_curso', 'terminada'):
        raise ErrorServicio('Solo puedes reportar un problema mientras el trabajo está en curso o por confirmar')
    texto = (texto or '').strip()
    if len(texto) < 10:
        raise ErrorServicio('Cuéntanos qué pasó (al menos 10 caracteres)')
    sol.estado, sol.reclamo, sol.reclamado_en = 'reclamada', texto[:2000], ahora_utc()
    _aviso('servicio', '⚠️', f'Reclamo en servicio {sol.codigo}', texto[:200], f'/admin/servicios/{sol.id}')


def resolver_reclamo(sol: SolicitudServicio, resolucion: str, completar: bool):
    """Caso a caso: completar (se le paga al profesional) o cancelar (gestionar la devolución al cliente)."""
    if sol.estado != 'reclamada':
        raise ErrorServicio('Este servicio no tiene un reclamo abierto')
    resolucion = (resolucion or '').strip()
    if len(resolucion) < 5:
        raise ErrorServicio('Escribe cómo se resolvió el reclamo')
    sol.resolucion = resolucion[:2000]
    if completar:
        confirmar(sol, 'admin')
    else:
        sol.estado = 'cancelada'
        trans = sol.transaccion_activa()
        if trans:
            from services.referidos import anular_por_devolucion
            anular_por_devolucion(trans)


def confirmar_vencidos() -> list:
    """Trabajos terminados sin reclamo pasado el plazo: se dan por buenos."""
    from services.envios import horas_confirmacion
    limite = ahora_utc() - timedelta(hours=horas_confirmacion())
    vencidos = SolicitudServicio.query.filter(SolicitudServicio.estado == 'terminada',
                                              SolicitudServicio.terminado_en <= limite).all()
    for sol in vencidos:
        confirmar(sol, 'automatico')
    if vencidos:
        db.session.commit()
    return vencidos


def calificar(sol: SolicitudServicio, cliente, estrellas: int, comentario: str = ''):
    if sol.cliente_id != cliente.id or sol.estado != 'completada':
        raise ErrorServicio('Solo puedes calificar un servicio completado')
    trans = sol.transaccion_activa()
    if not trans or Rating.query.filter_by(transaccion_id=trans.id).first():
        raise ErrorServicio('Este servicio ya fue calificado')
    if estrellas not in range(1, 6):
        raise ErrorServicio('Elige de 1 a 5 estrellas')
    db.session.add(Rating(transaccion_id=trans.id, proveedor_id=trans.proveedor_id, cliente_id=cliente.id,
                          calificacion_general=estrellas, atencion_cliente=estrellas,
                          comentario=(comentario or '').strip()[:2000] or None, visible=True))


def por_pagar_a_profesionales():
    return (Transaccion.query.join(SolicitudServicio, Transaccion.servicio_id == SolicitudServicio.id)
            .filter(Transaccion.estado_pago == 'pagado', Transaccion.vendedor_pagado_en.is_(None),
                    SolicitudServicio.estado == 'completada')
            .order_by(SolicitudServicio.completado_en).all())


# ── Avisos por WhatsApp (en segundo plano) ────────────────────────────────────────────────────────

def _numero(u):
    return u.whatsapp or u.telefono


def tarea_servicio(sol_id: int, evento: str):
    from services import whatsapp_svc as wa
    sol = db.session.get(SolicitudServicio, sol_id)
    if not sol:
        return
    marca = current_app.config.get('BROKER_NOMBRE', 'BuscatodoRD')
    prof = sol.profesional.usuario if sol.profesional else None
    cliente = sol.cliente
    enlace_cliente = wa._url(f'/servicios/{sol.id}')
    enlace_prof = wa._url(f'/servicios/trabajo/{sol.id}')
    mensajes = []
    if evento == 'asignada' and prof:
        mensajes.append((prof, f"👷 *{marca}* — Tienes un trabajo nuevo {sol.codigo}: {sol.titulo}\n"
                               f"📍 {sol.provincia.nombre if sol.provincia else ''} {sol.sector or ''}\n"
                               f"Mira los detalles y envía tu cotización: {enlace_prof}"))
    elif evento == 'cotizada':
        mensajes.append((cliente, f"📄 *{marca}* — Tu cotización para {sol.codigo} ({sol.titulo}) está lista.\n"
                                  f"Revísala y acéptala aquí: {enlace_cliente}"))
    elif evento == 'pagada' and prof:
        mensajes.append((prof, f"✅ *{marca}* — ¡Trabajo confirmado y pagado! {sol.codigo}: {sol.titulo}\n"
                               f"Cliente: {cliente.nombre} · Tel: {_numero(cliente)}\n"
                               f"Dirección: {sol.direccion or ''} ({sol.sector or ''})\n"
                               f"Coordina con el cliente y, al terminar, márcalo como terminado: {enlace_prof}"))
    elif evento == 'terminada':
        mensajes.append((cliente, f"🛠️ *{marca}* — El profesional marcó como terminado {sol.codigo}.\n"
                                  f"Confírmalo o repórtanos cualquier problema aquí: {enlace_cliente}"))
    elif evento == 'completada' and prof:
        mensajes.append((prof, f"🏁 *{marca}* — {sol.codigo} quedó completado. Te enviaremos tu pago en breve. "
                               f"¡Gracias por tu buen trabajo!"))
    for usuario, texto in mensajes:
        try:
            if _numero(usuario):
                wa._enviar(_numero(usuario), texto)
        except Exception as e:
            current_app.logger.error(f'WhatsApp servicio {sol.codigo} ({evento}): {e}')


def tarea_profesional(prof_id: int):
    """Avisa al profesional el resultado de la verificación."""
    from services import whatsapp_svc as wa
    prof = db.session.get(Profesional, prof_id)
    if not prof or not _numero(prof.usuario):
        return
    marca = current_app.config.get('BROKER_NOMBRE', 'BuscatodoRD')
    if prof.estado == 'verificado':
        texto = (f"✅ *{marca}* — ¡Tu perfil de profesional fue verificado! Te avisaremos cuando tengamos "
                 f"un trabajo para ti: {wa._url('/servicios/profesional')}")
    else:
        texto = (f"✏️ *{marca}* — Tu perfil de profesional necesita cambios: {prof.motivo}\n"
                 f"{wa._url('/servicios/profesional')}")
    try:
        wa._enviar(_numero(prof.usuario), texto)
    except Exception as e:
        current_app.logger.error(f'WhatsApp profesional {prof.id}: {e}')
