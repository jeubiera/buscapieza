import re
from collections import OrderedDict
from datetime import timedelta
from decimal import Decimal, InvalidOperation
from functools import wraps

from flask import Blueprint, render_template, redirect, url_for, request, flash, jsonify, abort, current_app
from flask_login import login_required, current_user
from sqlalchemy import func

from models import (db, Solicitud, Oferta, Usuario, Categoria, Provincia, Notificacion,
                    Transaccion, Rating, Publicacion, Interes, Propuesta, Coincidencia, Pago, PlanDestacado,
                    ahora_utc, ESTADOS_PAGO_EN_LINEA,
                    ESTADOS_SOLICITUD, ESTADOS_PUBLICACION, ESTADOS_INTERES, METODOS_PAGO)
from services import config_svc
from services.archivos import es_imagen_valida
from services.cloudinary_svc import subir_imagen, eliminar_imagen
from services.tareas import en_segundo_plano
from services.notificaciones import (tarea_notificar_proveedores, tarea_estado_publicacion, tarea_propuesta, tarea_pago,
                                     tarea_coincidencias_publicacion, tarea_ofrecer_coincidencia)
from services import negociacion
from services.negociacion import ErrorNegocio
from services import pagos as pagos_svc
from services import referidos as referidos_svc
from models import ComisionReferido
from services.whatsapp_svc import notificar_cliente_oferta_disponible
from logging_config import log_transaction

admin_bp = Blueprint('admin', __name__)


def admin_required(f):
    @wraps(f)
    def decorated(*args, **kwargs):
        if not current_user.is_authenticated or current_user.rol != 'admin':
            flash('Acceso restringido al administrador', 'danger')
            return redirect(url_for('main.index'))
        return f(*args, **kwargs)
    return decorated


@admin_bp.before_request
@login_required
@admin_required
def _solo_admin():
    """Todas las rutas de este blueprint requieren admin."""
    return None


def _inicio_mes():
    return ahora_utc().replace(day=1, hour=0, minute=0, second=0, microsecond=0)


# ── Dashboard ─────────────────────────────────────────────────────────────────

@admin_bp.route('/dashboard')
def dashboard():
    stats = {
        'solicitudes_total'   : Solicitud.query.count(),
        'solicitudes_pending' : Solicitud.query.filter_by(estado='pendiente').count(),
        'solicitudes_gestion' : Solicitud.query.filter_by(estado='en_gestion').count(),
        'solicitudes_done'    : Solicitud.query.filter_by(estado='completada').count(),
        'ofertas_nuevas'      : Oferta.query.filter_by(estado='nueva').count(),
        'ofertas_total'       : Oferta.query.count(),
        'proveedores'         : Usuario.query.filter_by(rol='proveedor', activo=True).count(),
        'proveedores_pendientes': Usuario.query.filter_by(rol='proveedor', activo=True, verificado=False).count(),
        'clientes'            : Usuario.query.filter_by(rol='cliente', activo=True).count(),
        'transacciones_total' : Transaccion.query.filter(Transaccion.estado_pago != 'cancelado').count(),
        'transacciones_pagadas': Transaccion.query.filter_by(estado_pago='pagado').count(),
        'transacciones_pendientes': Transaccion.query.filter_by(estado_pago='pendiente').count(),
        'publicaciones_pendientes': Publicacion.query.filter_by(estado='pendiente').count(),
        'publicaciones_activas': Publicacion.query.filter_by(estado='publicada').count(),
        'intereses_nuevos': Interes.query.filter_by(estado='nuevo').count(),
        'coincidencias_nuevas': Coincidencia.query.filter_by(estado='nueva').count(),
        'respuestas_pendientes': Propuesta.query.filter_by(estado='pendiente', autor='usuario').count(),
        'pagos_en_revision': Pago.query.filter_by(estado='en_revision').count(),
        'destacadas_activas': Publicacion.query.filter(Publicacion.destacado_hasta > ahora_utc()).count(),
        'referidos_por_pagar': float(db.session.query(func.sum(ComisionReferido.monto))
                                     .filter(ComisionReferido.estado == 'disponible').scalar() or 0),
    }

    ingresos = db.session.query(func.sum(Transaccion.comision_broker))\
        .filter(Transaccion.estado_pago == 'pagado').scalar() or 0
    ingresos_mes = db.session.query(func.sum(Transaccion.comision_broker))\
        .filter(Transaccion.estado_pago == 'pagado')\
        .filter(Transaccion.fecha_pago >= _inicio_mes()).scalar() or 0
    por_cobrar = db.session.query(func.sum(Transaccion.comision_broker))\
        .filter(Transaccion.estado_pago == 'pendiente').scalar() or 0

    stats['ingresos_total'] = float(ingresos)
    stats['ingresos_mes'] = float(ingresos_mes)
    stats['comision_por_cobrar'] = float(por_cobrar)
    stats['solicitudes_semana'] = Solicitud.query.filter(
        Solicitud.created_at >= ahora_utc() - timedelta(days=7)).count()

    top_categorias = db.session.query(
        Categoria.nombre, func.count(Solicitud.id).label('total')
    ).join(Solicitud).group_by(Categoria.id, Categoria.nombre)\
     .order_by(func.count(Solicitud.id).desc()).limit(5).all()

    top_proveedores = db.session.query(
        Usuario.nombre, Usuario.empresa, Usuario.id,
        func.avg(Rating.calificacion_general).label('rating_promedio'),
        func.count(Rating.id).label('total'),
    ).join(Rating, Usuario.id == Rating.proveedor_id)\
     .filter(Rating.visible == True)\
     .group_by(Usuario.id, Usuario.nombre, Usuario.empresa)\
     .order_by(func.avg(Rating.calificacion_general).desc()).limit(5).all()  # noqa: E712

    solicitudes    = Solicitud.query.order_by(Solicitud.created_at.desc()).limit(20).all()
    ofertas_nuevas = Oferta.query.filter_by(estado='nueva')\
        .order_by(Oferta.created_at.desc()).limit(20).all()

    return render_template('admin/dashboard.html',
        stats=stats,
        solicitudes=solicitudes,
        ofertas_nuevas=ofertas_nuevas,
        top_categorias=top_categorias,
        top_proveedores=top_proveedores
    )


# ── Analytics ─────────────────────────────────────────────────────────────────

@admin_bp.route('/analytics')
def analytics():
    """KPIs de los últimos 30 días / 6 meses (consultas portables PostgreSQL/SQLite)."""
    fecha_fin = ahora_utc()
    fecha_inicio = fecha_fin - timedelta(days=30)

    solicitudes_por_estado = dict(db.session.query(
        Solicitud.estado, func.count(Solicitud.id)
    ).group_by(Solicitud.estado).all())

    # Solicitudes por día: se agrupa en Python para no depender de funciones de fecha del motor
    por_dia = OrderedDict(((fecha_inicio + timedelta(days=i)).date(), 0) for i in range(1, 31))
    for (creada,) in db.session.query(Solicitud.created_at).filter(Solicitud.created_at >= fecha_inicio):
        if creada and creada.date() in por_dia:
            por_dia[creada.date()] += 1
    solicitudes_por_dia = list(por_dia.items())

    # Ingresos (comisiones cobradas) por mes, últimos 6 meses
    meses = OrderedDict()
    año, mes = fecha_fin.year, fecha_fin.month
    for _ in range(6):
        meses[f"{año}-{mes:02d}"] = Decimal('0')
        mes -= 1
        if mes == 0:
            año, mes = año - 1, 12
    meses = OrderedDict(reversed(list(meses.items())))
    pagos = db.session.query(Transaccion.fecha_pago, Transaccion.comision_broker)\
        .filter(Transaccion.estado_pago == 'pagado', Transaccion.fecha_pago.isnot(None)).all()
    for fecha_pago, comision in pagos:
        clave = f"{fecha_pago.year}-{fecha_pago.month:02d}"
        if clave in meses:
            meses[clave] += comision or 0
    ingresos_por_mes = list(meses.items())

    categorias_populares = db.session.query(
        Categoria.nombre, Categoria.icono, Categoria.color,
        func.count(Solicitud.id).label('total')
    ).join(Solicitud)\
     .group_by(Categoria.id, Categoria.nombre, Categoria.icono, Categoria.color)\
     .order_by(func.count(Solicitud.id).desc()).all()

    provincias_activas = db.session.query(
        Provincia.nombre, func.count(Solicitud.id).label('total')
    ).join(Solicitud)\
     .group_by(Provincia.id, Provincia.nombre)\
     .order_by(func.count(Solicitud.id).desc())\
     .limit(10).all()

    total_solicitudes = Solicitud.query.count()
    total_pagadas = Transaccion.query.filter_by(estado_pago='pagado').count()
    tasa_conversion = (total_pagadas / total_solicitudes * 100) if total_solicitudes else 0

    rating_promedio_general = db.session.query(
        func.avg(Rating.calificacion_general)
    ).filter(Rating.visible == True).scalar() or 0  # noqa: E712

    proveedores_activos = db.session.query(
        Usuario.nombre, Usuario.empresa, Usuario.id, func.count(Oferta.id).label('total_ofertas')
    ).join(Oferta, Usuario.id == Oferta.proveedor_id)\
     .group_by(Usuario.id, Usuario.nombre, Usuario.empresa)\
     .order_by(func.count(Oferta.id).desc())\
     .limit(10).all()

    clientes_activos = db.session.query(
        Usuario.nombre, Usuario.id, func.count(Solicitud.id).label('total_solicitudes')
    ).join(Solicitud, Usuario.id == Solicitud.cliente_id)\
     .group_by(Usuario.id, Usuario.nombre)\
     .order_by(func.count(Solicitud.id).desc())\
     .limit(10).all()

    return render_template('admin/analytics.html',
        solicitudes_por_estado=solicitudes_por_estado,
        solicitudes_por_dia=solicitudes_por_dia,
        max_dia=max([n for _, n in solicitudes_por_dia] + [1]),
        ingresos_por_mes=ingresos_por_mes,
        max_ingreso=max([v for _, v in ingresos_por_mes] + [Decimal('1')]),
        categorias_populares=categorias_populares,
        provincias_activas=provincias_activas,
        total_solicitudes=total_solicitudes,
        tasa_conversion=round(tasa_conversion, 2),
        rating_promedio_general=round(float(rating_promedio_general), 2),
        proveedores_activos=proveedores_activos,
        clientes_activos=clientes_activos
    )


# ── Listados ──────────────────────────────────────────────────────────────────

@admin_bp.route('/solicitudes')
def solicitudes():
    estado = request.args.get('estado', '')
    cat_id = request.args.get('categoria', type=int)
    query = Solicitud.query
    if estado in ESTADOS_SOLICITUD:
        query = query.filter_by(estado=estado)
    else:
        estado = ''
    if cat_id:
        query = query.filter_by(categoria_id=cat_id)
    page = request.args.get('page', 1, type=int)
    pag = query.order_by(Solicitud.created_at.desc()).paginate(page=page, per_page=25, error_out=False)
    return render_template('admin/solicitudes.html',
        solicitudes=pag, estado=estado, cat_id=cat_id or '',
        categorias=Categoria.query.order_by(Categoria.nombre).all())


@admin_bp.route('/clientes')
def clientes():
    from services.servicios import especialidades_activas
    page = request.args.get('page', 1, type=int)
    q = (request.args.get('q') or '').strip()[:80]
    query = Usuario.query.filter_by(rol='cliente')
    if q:
        patron = f'%{q}%'
        query = query.filter(db.or_(Usuario.nombre.ilike(patron), Usuario.email.ilike(patron),
                                    Usuario.telefono.ilike(patron), Usuario.whatsapp.ilike(patron)))
    pag = query.order_by(Usuario.created_at.desc()).paginate(page=page, per_page=25, error_out=False)
    return render_template('admin/clientes.html', clientes=pag, q=q, especialidades=especialidades_activas())


@admin_bp.route('/clientes/<int:uid>/profesional', methods=['POST'])
def cliente_a_profesional(uid):
    """El cliente es en realidad un profesional (se registró como cliente): se le crea el perfil pendiente con
    su oficio y se le manda por WhatsApp el enlace para subir los documentos."""
    from services import servicios as serv
    from services.tareas import en_segundo_plano
    u = db.get_or_404(Usuario, uid)
    try:
        prof = serv.crear_perfil_inicial(u, request.form.getlist('especialidades', type=int), u.provincia_id,
                                         avisar_admin=False)
        db.session.commit()
    except serv.ErrorServicio as e:
        db.session.rollback()
        flash(str(e), 'danger')
        return redirect(url_for('admin.clientes', q=request.form.get('q') or None))
    en_segundo_plano(serv.tarea_invitar_documentos, prof.id)
    flash(f'✅ {u.nombre} ya es profesional (pendiente). Le enviamos por WhatsApp el enlace para subir sus documentos.',
          'success')
    return redirect(url_for('admin_servicios.profesional', pid=prof.id))


@admin_bp.route('/transacciones')
def transacciones():
    from sqlalchemy.orm import selectinload
    estado = request.args.get('estado', '')
    # Origen, cliente y proveedor de toda la página en pocas consultas (antes: ~5 por fila)
    query = Transaccion.query.options(selectinload(Transaccion.cliente), selectinload(Transaccion.proveedor),
                                      selectinload(Transaccion.solicitud), selectinload(Transaccion.publicacion),
                                      selectinload(Transaccion.servicio))
    if estado in ('pendiente', 'pagado', 'cancelado'):
        query = query.filter_by(estado_pago=estado)
    else:
        estado = ''
    page = request.args.get('page', 1, type=int)
    pag = query.order_by(Transaccion.created_at.desc()).paginate(page=page, per_page=25, error_out=False)
    return render_template('admin/transacciones.html', transacciones=pag, estado=estado)


# ── Solicitud individual ───────────────────────────────────────────────────────

@admin_bp.route('/solicitud/<int:sid>')
def ver_solicitud(sid):
    sol    = db.get_or_404(Solicitud, sid)
    ofertas = Oferta.query.filter_by(solicitud_id=sid)\
        .order_by(Oferta.precio.asc(), Oferta.created_at.asc()).all()
    trans = sol.transaccion_activa()
    coincidencias = sol.coincidencias.filter(Coincidencia.estado != 'descartada')\
        .order_by(Coincidencia.puntaje.desc()).all()
    return render_template('admin/ver_solicitud.html', sol=sol, ofertas=ofertas, trans=trans,
                           coincidencias=coincidencias,
                           comisiones=config_svc.comisiones(), metodos_pago=METODOS_PAGO)


@admin_bp.route('/solicitud/<int:sid>/estado', methods=['POST'])
def cambiar_estado(sid):
    sol    = db.get_or_404(Solicitud, sid)
    estado = request.form.get('estado', sol.estado)
    if estado not in ESTADOS_SOLICITUD:
        flash('Estado no válido', 'danger')
        return redirect(url_for('admin.ver_solicitud', sid=sid))

    trans = sol.transaccion_activa()
    if estado == 'cancelada' and trans and trans.estado_pago == 'pendiente':
        trans.estado_pago = 'cancelado'
        trans.oferta.estado = 'vista'
    sol.estado      = estado
    sol.notas_admin = request.form.get('notas_admin', '').strip()[:5000]
    db.session.commit()
    flash(f'Estado actualizado: {sol.estado}', 'success')
    return redirect(url_for('admin.ver_solicitud', sid=sid))


# ── Ofertas ───────────────────────────────────────────────────────────────────

@admin_bp.route('/oferta/<int:oid>/estado', methods=['POST'])
def cambiar_estado_oferta(oid):
    """Marcar como vista o rechazar. Para aceptar se usa aceptar_oferta (calcula la comisión)."""
    oferta = db.get_or_404(Oferta, oid)
    estado = request.form.get('estado', 'vista')
    if estado not in ('vista', 'rechazada'):
        flash('Acción no válida', 'danger')
        return redirect(url_for('admin.ver_solicitud', sid=oferta.solicitud_id))
    if oferta.estado == 'aceptada':
        flash('Esa oferta está aceptada; cancela primero su transacción', 'warning')
        return redirect(url_for('admin.ver_solicitud', sid=oferta.solicitud_id))
    oferta.estado = estado
    notas = request.form.get('notas')
    if notas is not None:
        oferta.notas_broker = notas.strip()[:2000]
    db.session.commit()
    flash('Oferta actualizada', 'success')
    return redirect(url_for('admin.ver_solicitud', sid=oferta.solicitud_id))


@admin_bp.route('/oferta/<int:oid>/aceptar', methods=['POST'])
def aceptar_oferta(oid):
    """
    Acepta la oferta de un proveedor: aplica la comisión del broker, crea la
    transacción (pendiente de pago) y rechaza el resto de ofertas abiertas.
    """
    oferta = db.get_or_404(Oferta, oid)
    sol = oferta.solicitud
    volver = redirect(url_for('admin.ver_solicitud', sid=sol.id))

    if sol.transaccion_activa():
        flash('Esta solicitud ya tiene una transacción en curso', 'warning')
        return volver
    if sol.estado in ('completada', 'cancelada'):
        flash('La solicitud está cerrada', 'warning')
        return volver

    com = config_svc.comisiones()
    try:
        porcentaje = Decimal(request.form.get('porcentaje', '').strip() or str(com['comision_default']))
    except InvalidOperation:
        flash('Porcentaje de comisión no válido', 'danger')
        return volver
    if not (com['comision_minima'] <= porcentaje <= com['comision_maxima']):
        flash(f"La comisión debe estar entre {com['comision_minima']}% y {com['comision_maxima']}%", 'danger')
        return volver

    oferta.calcular_precio_cliente(porcentaje)
    oferta.estado = 'aceptada'
    for otra in sol.ofertas.filter(Oferta.id != oferta.id, Oferta.estado.in_(['nueva', 'vista'])):
        otra.estado = 'rechazada'

    trans = Transaccion(
        solicitud_id=sol.id, oferta_id=oferta.id,
        cliente_id=sol.cliente_id, proveedor_id=oferta.proveedor_id,
        precio_proveedor=oferta.precio, precio_cliente=oferta.precio_cliente,
        comision_broker=oferta.margen_broker, estado_pago='pendiente',
    )
    trans.calcular_comision()
    db.session.add(trans)
    sol.estado = 'en_gestion'
    db.session.commit()
    log_transaction(current_app, trans, 'creada')
    flash(f'✅ Oferta aceptada. Precio al cliente: RD${trans.precio_cliente:,.2f} '
          f'(comisión RD${trans.comision_broker:,.2f})', 'success')
    return volver


# ── Transacciones ─────────────────────────────────────────────────────────────

def _volver_a_origen(trans):
    if trans.publicacion_id:
        return redirect(url_for('admin.ver_publicacion', pid=trans.publicacion_id))
    if trans.solicitud_id:
        return redirect(url_for('admin.ver_solicitud', sid=trans.solicitud_id))
    if trans.servicio_id:
        return redirect(url_for('admin_servicios.ver', sid=trans.servicio_id))
    return redirect(url_for('admin.transacciones'))


@admin_bp.route('/transaccion/<int:tid>/pagar', methods=['POST'])
def pagar_transaccion(tid):
    trans = db.get_or_404(Transaccion, tid)
    if trans.estado_pago != 'pendiente':
        flash('La transacción no está pendiente', 'warning')
        return _volver_a_origen(trans)
    metodo = request.form.get('metodo_pago', 'efectivo')
    trans.metodo_pago = metodo if metodo in METODOS_PAGO else 'otro'
    trans.estado_pago = 'pagado'
    trans.fecha_pago  = ahora_utc()
    trans.notas = request.form.get('notas', '').strip()[:2000] or trans.notas
    if trans.solicitud:
        trans.solicitud.estado = 'completada'
    if trans.publicacion:
        trans.publicacion.estado = 'vendida'
    from services.envios import al_pagar
    env = al_pagar(trans)
    if trans.servicio_id:
        from services.servicios import al_pagar as servicio_al_pagar
        servicio_al_pagar(trans)
    from services.referidos import generar_comisiones
    generar_comisiones(trans)
    db.session.commit()
    log_transaction(current_app, trans, 'pagada')
    from services.notificaciones import tarea_comisiones_referido, tarea_envio
    en_segundo_plano(tarea_comisiones_referido, trans.id)
    if env:
        en_segundo_plano(tarea_envio, env.id, 'por_despachar')
    if trans.servicio_id:
        from services.servicios import tarea_servicio
        en_segundo_plano(tarea_servicio, trans.servicio_id, 'pagada')
    flash(f'💰 Pago registrado. Comisión ganada: RD${trans.comision_broker:,.2f}', 'success')
    return _volver_a_origen(trans)


@admin_bp.route('/transaccion/<int:tid>/cancelar', methods=['POST'])
def cancelar_transaccion(tid):
    """Cancela una venta pendiente y reabre la solicitud para aceptar otra oferta."""
    trans = db.get_or_404(Transaccion, tid)
    if trans.estado_pago != 'pendiente':
        flash('Solo se pueden cancelar transacciones pendientes', 'warning')
        return _volver_a_origen(trans)
    trans.estado_pago = 'cancelado'
    if trans.oferta:
        trans.oferta.estado = 'vista'
    if trans.solicitud:
        trans.solicitud.estado = 'en_gestion'
    if trans.publicacion:
        trans.publicacion.estado = 'publicada'
    db.session.commit()
    log_transaction(current_app, trans, 'cancelada')
    flash('Venta cancelada. ' + ('El artículo vuelve a estar publicado.' if trans.publicacion
                                 else 'Puedes aceptar otra oferta.'), 'info')
    return _volver_a_origen(trans)


# ── Compraventa ───────────────────────────────────────────────────────────────

@admin_bp.route('/publicaciones')
def publicaciones():
    estado = request.args.get('estado', '')
    query = Publicacion.query
    if estado in ESTADOS_PUBLICACION:
        query = query.filter_by(estado=estado)
    else:
        estado = ''
    # Primero lo que requiere acción: pendientes de revisar
    orden = db.case((Publicacion.estado == 'pendiente', 0), (Publicacion.estado == 'reservada', 1), else_=2)
    pag = query.order_by(orden, Publicacion.updated_at.desc()).paginate(
        page=request.args.get('page', 1, type=int), per_page=25, error_out=False)
    conteos = dict(db.session.query(Publicacion.estado, func.count(Publicacion.id)).group_by(Publicacion.estado).all())
    return render_template('admin/publicaciones.html', publicaciones=pag, estado=estado, conteos=conteos,
                           estados=ESTADOS_PUBLICACION)


@admin_bp.route('/publicacion/<int:pid>')
def ver_publicacion(pid):
    pub = db.get_or_404(Publicacion, pid)
    intereses = pub.intereses.order_by(Interes.created_at.desc()).all()
    coincidencias = pub.coincidencias.filter(Coincidencia.estado != 'descartada')\
        .order_by(Coincidencia.puntaje.desc()).all()
    comisiones = config_svc.comisiones()
    pendiente = pub.propuesta_vendedor_pendiente()
    ultima_admin = (pub.propuestas.filter_by(tipo='vendedor', autor='admin')
                    .order_by(Propuesta.created_at.desc()).first())
    # Los formularios parten de lo último negociado (no del precio pedido ni de la comisión por defecto)
    sugerido = {
        'monto': next(v for v in (pendiente.monto if pendiente else None,
                                  ultima_admin.monto if ultima_admin else None,
                                  pub.precio_vendedor, pub.precio_pedido) if v is not None),
        'porcentaje': next(v for v in (ultima_admin.porcentaje if ultima_admin else None,
                                       pub.porcentaje_margen, comisiones['comision_default']) if v is not None),
        'mostrar': ultima_admin.mostrar_precio if ultima_admin and ultima_admin.mostrar_precio is not None
                   else pub.mostrar_precio,
    }
    return render_template('admin/ver_publicacion.html', pub=pub, intereses=intereses,
                           trans=pub.transaccion_activa(), comisiones=comisiones,
                           metodos_pago=METODOS_PAGO, estados_interes=ESTADOS_INTERES,
                           propuestas_vendedor=pub.propuestas_vendedor(),
                           propuesta_vendedor=pendiente, sugerido=sugerido,
                           coincidencias=coincidencias)


def _decimal_form(nombre, minimo=Decimal('0.01')):
    try:
        d = Decimal((request.form.get(nombre) or '').replace(',', '').strip())
    except InvalidOperation:
        return None
    return d.quantize(Decimal('0.01')) if d >= minimo else None


@admin_bp.route('/publicacion/<int:pid>/aprobar', methods=['POST'])
def aprobar_publicacion(pid):
    """Publica directamente con el precio ya acordado (p. ej. por teléfono) o actualiza los precios."""
    pub = db.get_or_404(Publicacion, pid)
    volver = redirect(url_for('admin.ver_publicacion', pid=pid))
    precio_vendedor = _decimal_form('precio_vendedor')
    if precio_vendedor is None:
        flash('Indica el precio acordado con el vendedor', 'danger')
        return volver
    try:
        porcentaje = Decimal(request.form.get('porcentaje', '').strip() or str(config_svc.comisiones()['comision_default']))
        era_nueva = negociacion.publicar(pub, precio_vendedor, porcentaje, request.form.get('mostrar_precio'))
    except InvalidOperation:
        flash('Porcentaje de comisión no válido', 'danger')
        return volver
    except ErrorNegocio as e:
        db.session.rollback()
        flash(str(e), 'danger')
        return volver
    pub.notas_admin = request.form.get('notas_admin', '').strip()[:5000] or pub.notas_admin
    db.session.commit()
    if era_nueva:
        en_segundo_plano(tarea_estado_publicacion, pub.id)
    en_segundo_plano(tarea_coincidencias_publicacion, pub.id)
    flash(f"✅ {'Publicada' if era_nueva else 'Precios actualizados'}: RD${pub.precio_publico:,.0f} al público "
          f"(vendedor RD${pub.precio_vendedor:,.2f}, comisión RD${pub.comision_estimada:,.2f}) · "
          f"precio {'visible' if pub.mostrar_precio else 'oculto'}", 'success')
    return volver


@admin_bp.route('/publicacion/<int:pid>/proponer', methods=['POST'])
def proponer_a_vendedor(pid):
    """Envía al vendedor una propuesta de cuánto recibirá (con la comisión y visibilidad ya decididas)."""
    pub = db.get_or_404(Publicacion, pid)
    volver = redirect(url_for('admin.ver_publicacion', pid=pid))
    monto = _decimal_form('monto')
    if monto is None:
        flash('Indica cuánto recibiría el vendedor', 'danger')
        return volver
    try:
        porcentaje = Decimal(request.form.get('porcentaje', '').strip() or str(config_svc.comisiones()['comision_default']))
        prop = negociacion.proponer_a_vendedor(pub, monto, porcentaje, request.form.get('mostrar_precio'),
                                               request.form.get('mensaje', '').strip()[:1000] or None)
        db.session.commit()
    except InvalidOperation:
        flash('Porcentaje de comisión no válido', 'danger')
        return volver
    except ErrorNegocio as e:
        db.session.rollback()
        flash(str(e), 'danger')
        return volver
    en_segundo_plano(tarea_propuesta, prop.id, 'nueva')
    flash(f'📨 Propuesta enviada al vendedor: recibe RD${monto:,.2f}. Se publicará sola si acepta.', 'success')
    return volver


@admin_bp.route('/publicacion/<int:pid>/aceptar-vendedor', methods=['POST'])
def aceptar_contrapropuesta_vendedor(pid):
    pub = db.get_or_404(Publicacion, pid)
    try:
        prop = negociacion.admin_acepta_vendedor(pub)
        db.session.commit()
    except ErrorNegocio as e:
        db.session.rollback()
        flash(str(e), 'danger')
        return redirect(url_for('admin.ver_publicacion', pid=pid))
    en_segundo_plano(tarea_estado_publicacion, pub.id)
    en_segundo_plano(tarea_coincidencias_publicacion, pub.id)
    flash(f'✅ Aceptaste RD${prop.monto:,.2f} para el vendedor. Publicada a RD${pub.precio_publico:,.0f}.', 'success')
    return redirect(url_for('admin.ver_publicacion', pid=pid))


@admin_bp.route('/publicacion/<int:pid>/rechazar', methods=['POST'])
def rechazar_publicacion(pid):
    pub = db.get_or_404(Publicacion, pid)
    motivo = request.form.get('motivo', '').strip()[:2000]
    if not motivo:
        flash('Escribe el motivo: el vendedor lo recibirá para corregir la publicación', 'danger')
    elif pub.estado not in ('pendiente', 'publicada'):
        flash('Solo se pueden rechazar publicaciones pendientes o publicadas sin venta en curso', 'warning')
    else:
        pub.estado, pub.motivo_rechazo = 'rechazada', motivo
        db.session.commit()
        en_segundo_plano(tarea_estado_publicacion, pub.id)
        flash('Publicación rechazada; se avisó al vendedor', 'info')
    return redirect(url_for('admin.ver_publicacion', pid=pid))


@admin_bp.route('/publicacion/<int:pid>/estado', methods=['POST'])
def estado_publicacion(pid):
    """Retirar del catálogo o reactivar."""
    pub = db.get_or_404(Publicacion, pid)
    accion = request.form.get('accion')
    if accion == 'retirar' and pub.estado in ('pendiente', 'publicada', 'rechazada'):
        pub.estado = 'retirada'
        flash('Publicación retirada del catálogo', 'info')
    elif accion == 'reactivar' and pub.estado == 'retirada':
        pub.estado = 'publicada' if pub.precio_publico is not None else 'pendiente'
        flash('Publicación reactivada', 'success')
    else:
        flash('Acción no válida para el estado actual', 'warning')
        return redirect(url_for('admin.ver_publicacion', pid=pid))
    db.session.commit()
    return redirect(url_for('admin.ver_publicacion', pid=pid))


@admin_bp.route('/interes/<int:iid>', methods=['POST'])
def actualizar_interes(iid):
    it = db.get_or_404(Interes, iid)
    estado = request.form.get('estado')
    if estado in ESTADOS_INTERES:
        it.estado = estado
    notas = request.form.get('notas_admin')
    if notas is not None:
        it.notas_admin = notas.strip()[:2000]
    db.session.commit()
    flash('Interesado actualizado', 'success')
    return redirect(url_for('admin.ver_publicacion', pid=it.publicacion_id))


@admin_bp.route('/publicacion/<int:pid>/vender', methods=['POST'])
def vender_publicacion(pid):
    """
    Registra a mano la venta negociada con un interesado: precio final al comprador y lo que
    recibe el vendedor. La comisión es la diferencia real. Queda pendiente de pago.
    """
    pub = db.get_or_404(Publicacion, pid)
    volver = redirect(url_for('admin.ver_publicacion', pid=pid))
    it = db.session.get(Interes, request.form.get('interes_id', type=int) or 0)
    precio_final = _decimal_form('precio_final')
    precio_vendedor = _decimal_form('precio_vendedor')
    if not it:
        flash('Elige al comprador entre los interesados', 'danger')
        return volver
    if precio_final is None or precio_vendedor is None:
        flash('Indica el precio final al comprador y lo que recibe el vendedor', 'danger')
        return volver
    try:
        trans = negociacion.registrar_venta(pub, it, precio_final, precio_vendedor,
                                            request.form.get('notas', '').strip()[:2000] or None)
        db.session.commit()
    except ErrorNegocio as e:
        db.session.rollback()
        flash(str(e), 'danger')
        return volver
    flash(f'🤝 Venta registrada con {it.comprador.nombre}: RD${trans.precio_cliente:,.2f} '
          f'(comisión RD${trans.comision_broker:,.2f}). Pendiente de pago.', 'success')
    return volver


@admin_bp.route('/interes/<int:iid>/cotizar', methods=['POST'])
def cotizar_interes(iid):
    """Envía un precio privado a un interesado (solo lo ve esa persona)."""
    it = db.get_or_404(Interes, iid)
    volver = redirect(url_for('admin.ver_publicacion', pid=it.publicacion_id))
    monto = _decimal_form('monto')
    if monto is None:
        flash('Indica el precio para este comprador', 'danger')
        return volver
    try:
        prop = negociacion.cotizar_a_comprador(it, monto, request.form.get('mensaje', '').strip()[:1000] or None)
        db.session.commit()
    except ErrorNegocio as e:
        db.session.rollback()
        flash(str(e), 'danger')
        return volver
    en_segundo_plano(tarea_propuesta, prop.id, 'nueva')
    flash(f'📨 Precio enviado a {it.comprador.nombre}: RD${monto:,.2f}', 'success')
    return volver


@admin_bp.route('/interes/<int:iid>/aceptar-oferta', methods=['POST'])
def aceptar_oferta_comprador(iid):
    it = db.get_or_404(Interes, iid)
    try:
        trans = negociacion.admin_acepta_comprador(it)
        db.session.commit()
    except ErrorNegocio as e:
        db.session.rollback()
        flash(str(e), 'danger')
        return redirect(url_for('admin.ver_publicacion', pid=it.publicacion_id))
    flash(f'🤝 Oferta aceptada: venta a {it.comprador.nombre} por RD${trans.precio_cliente:,.2f} '
          f'(comisión RD${trans.comision_broker:,.2f}). Pendiente de pago.', 'success')
    return redirect(url_for('admin.ver_publicacion', pid=it.publicacion_id))


# ── Coincidencias (oferta ↔ demanda) ─────────────────────────────────────────

@admin_bp.route('/coincidencias')
def coincidencias():
    estado = request.args.get('estado', 'nueva')
    query = Coincidencia.query.join(Publicacion).join(Solicitud)
    if estado in ('nueva', 'ofrecida', 'descartada'):
        query = query.filter(Coincidencia.estado == estado)
    else:
        estado = ''
    lista = query.order_by(Coincidencia.created_at.desc(), Coincidencia.puntaje.desc()).limit(200).all()
    conteos = dict(db.session.query(Coincidencia.estado, func.count(Coincidencia.id)).group_by(Coincidencia.estado).all())
    return render_template('admin/coincidencias.html', coincidencias=lista, estado=estado, conteos=conteos)


@admin_bp.route('/coincidencias/recalcular', methods=['POST'])
def recalcular_coincidencias():
    from services.coincidencias import recalcular_todo
    n = recalcular_todo()
    flash(f'🎯 {n} coincidencia(s) nueva(s) encontrada(s)' if n else 'No hay coincidencias nuevas', 'info')
    return redirect(url_for('admin.coincidencias'))


@admin_bp.route('/coincidencia/<int:cid>/ofrecer', methods=['POST'])
def ofrecer_coincidencia(cid):
    """Ofrece el artículo al cliente que lo buscaba y lo anota como interesado."""
    c = db.get_or_404(Coincidencia, cid)
    volver = redirect(request.referrer or url_for('admin.coincidencias'))
    pub, sol = c.publicacion, c.solicitud
    if pub.estado != 'publicada':
        flash('El artículo ya no está disponible', 'warning')
        return volver
    it = Interes.query.filter_by(publicacion_id=pub.id, comprador_id=sol.cliente_id).first()
    if not it:
        it = Interes(publicacion_id=pub.id, comprador_id=sol.cliente_id, estado='contactado',
                     mensaje=f'Coincidencia con su búsqueda {sol.codigo}: {sol.titulo}'[:1000])
        db.session.add(it)
    c.estado = 'ofrecida'
    db.session.commit()
    en_segundo_plano(tarea_ofrecer_coincidencia, c.id)
    flash(f'📨 Ofrecido a {sol.cliente.nombre} por WhatsApp; ya aparece entre los interesados de {pub.codigo}.', 'success')
    return volver


@admin_bp.route('/coincidencia/<int:cid>/descartar', methods=['POST'])
def descartar_coincidencia(cid):
    c = db.get_or_404(Coincidencia, cid)
    c.estado = 'descartada'
    db.session.commit()
    flash('Coincidencia descartada', 'info')
    return redirect(request.referrer or url_for('admin.coincidencias'))


# ── Pagos en línea ────────────────────────────────────────────────────────────

@admin_bp.route('/pagos')
def pagos():
    estado = request.args.get('estado', 'en_revision')
    query = Pago.query.filter(Pago.estado != 'cancelado') if estado == 'todos' else Pago.query
    if estado in ESTADOS_PAGO_EN_LINEA:
        query = query.filter(Pago.estado == estado)
    elif estado != 'todos':
        estado = 'en_revision'
        query = query.filter(Pago.estado == estado)
    pag = query.order_by(Pago.created_at.desc()).paginate(
        page=request.args.get('page', 1, type=int), per_page=30, error_out=False)
    conteos = dict(db.session.query(Pago.estado, func.count(Pago.id)).group_by(Pago.estado).all())
    cobrado_mes = db.session.query(func.sum(Pago.monto)).filter(
        Pago.estado == 'aprobado', Pago.pagado_en >= _inicio_mes()).scalar() or 0
    return render_template('admin/pagos.html', pagos=pag, estado=estado, conteos=conteos,
                           cobrado_mes=cobrado_mes, estados=ESTADOS_PAGO_EN_LINEA)


@admin_bp.route('/pago/<int:pid>/aprobar', methods=['POST'])
def aprobar_pago(pid):
    pago = db.get_or_404(Pago, pid)
    if pago.estado not in ('en_revision', 'pendiente', 'rechazado'):
        flash('Ese pago no se puede aprobar en su estado actual', 'warning')
        return redirect(url_for('admin.pagos'))
    try:
        pagos_svc.aprobar(pago, autorizacion=request.form.get('autorizacion', '').strip() or None,
                          revisado_por=current_user)
        db.session.commit()
    except pagos_svc.ErrorPago as e:
        db.session.rollback()
        flash(str(e), 'danger')
        return redirect(url_for('admin.pagos'))
    en_segundo_plano(tarea_pago, pago.id, 'resuelto')
    flash(f'✅ Pago {pago.referencia} aprobado (RD${pago.monto:,.2f}). Se avisó al cliente.', 'success')
    return redirect(url_for('admin.pagos'))


@admin_bp.route('/pago/<int:pid>/rechazar', methods=['POST'])
def rechazar_pago(pid):
    pago = db.get_or_404(Pago, pid)
    motivo = request.form.get('motivo', '').strip()
    if not motivo:
        flash('Escribe el motivo: el cliente lo recibirá', 'danger')
        return redirect(url_for('admin.pagos'))
    try:
        pagos_svc.rechazar(pago, motivo, revisado_por=current_user)
        db.session.commit()
    except pagos_svc.ErrorPago as e:
        db.session.rollback()
        flash(str(e), 'danger')
        return redirect(url_for('admin.pagos'))
    en_segundo_plano(tarea_pago, pago.id, 'resuelto')
    flash(f'Pago {pago.referencia} rechazado; se avisó al cliente.', 'info')
    return redirect(url_for('admin.pagos'))


@admin_bp.route('/planes', methods=['GET', 'POST'])
def planes():
    """Planes de destacado: crear, editar y activar/desactivar."""
    if request.method == 'POST':
        pid = request.form.get('id', type=int)
        plan = db.session.get(PlanDestacado, pid) if pid else PlanDestacado(orden=PlanDestacado.query.count())
        if request.form.get('accion') == 'alternar' and pid:
            plan.activo = not plan.activo
        else:
            nombre = request.form.get('nombre', '').strip()[:80]
            dias = request.form.get('dias', type=int)
            precio = _decimal_form('precio')
            if not nombre or not dias or dias < 1 or dias > 365 or precio is None:
                flash('Indica nombre, días (1-365) y precio', 'danger')
                return redirect(url_for('admin.planes'))
            plan.nombre, plan.dias, plan.precio = nombre, dias, precio
            if not pid:
                plan.activo = True
                db.session.add(plan)
        db.session.commit()
        flash('Plan guardado', 'success')
        return redirect(url_for('admin.planes'))
    lista = PlanDestacado.query.order_by(PlanDestacado.orden, PlanDestacado.dias).all()
    activas = Publicacion.query.filter(Publicacion.destacado_hasta > ahora_utc())\
        .order_by(Publicacion.destacado_hasta).all()
    return render_template('admin/planes.html', planes=lista, activas=activas)


# ── Programa de referidos ─────────────────────────────────────────────────────

@admin_bp.route('/referidos', methods=['GET', 'POST'])
def referidos():
    from models import ComisionReferido, CierreReferido
    if request.method == 'POST':
        error = referidos_svc.guardar_config(request.form)
        flash(error or '✅ Programa de referidos guardado', 'danger' if error else 'success')
        return redirect(url_for('admin.referidos'))

    totales = dict(db.session.query(ComisionReferido.estado, func.sum(ComisionReferido.monto))
                   .group_by(ComisionReferido.estado).all())
    por_pagar = (db.session.query(Usuario, func.sum(ComisionReferido.monto).label('total'),
                                  func.count(ComisionReferido.id).label('n'))
                 .join(ComisionReferido, ComisionReferido.beneficiario_id == Usuario.id)
                 .filter(ComisionReferido.estado == 'disponible')
                 .group_by(Usuario.id).order_by(func.sum(ComisionReferido.monto).desc()).all())
    recientes = ComisionReferido.query.order_by(ComisionReferido.created_at.desc()).limit(60).all()
    cierres = CierreReferido.query.order_by(CierreReferido.periodo.desc()).limit(12).all()
    periodo_cerrable = referidos_svc.ultimo_periodo_cerrable()
    ya_cerrado = CierreReferido.query.filter_by(periodo=periodo_cerrable).first() is not None
    con_red = Usuario.query.filter(Usuario.patrocinador_id.isnot(None)).count()
    return render_template('admin/referidos.html', cfg=referidos_svc.config(), totales=totales, por_pagar=por_pagar,
                           recientes=recientes, cierres=cierres, periodo_cerrable=periodo_cerrable,
                           ya_cerrado=ya_cerrado, con_red=con_red, nombre_privado=referidos_svc.nombre_privado)


@admin_bp.route('/referidos/cerrar', methods=['POST'])
def cerrar_referidos():
    periodo = (request.form.get('periodo') or referidos_svc.ultimo_periodo_cerrable()).strip()[:7]
    try:
        cierre = referidos_svc.cerrar_periodo(periodo, current_user)
        db.session.commit()
    except referidos_svc.ErrorReferidos as e:
        db.session.rollback()
        flash(str(e), 'warning')
        return redirect(url_for('admin.referidos'))
    flash(f'Periodo {periodo} cerrado: {cierre.disponibles} disponibles, {cierre.acumuladas} acumuladas, '
          f'{cierre.vencidas} vencidas', 'success')
    return redirect(url_for('admin.referidos'))


@admin_bp.route('/referidos/liquidar/<int:uid>', methods=['POST'])
def liquidar_referidos(uid):
    u = db.get_or_404(Usuario, uid)
    try:
        liq = referidos_svc.liquidar(u, current_user, request.form.get('metodo', 'transferencia'),
                                     request.form.get('referencia', '').strip(), forzar=bool(request.form.get('forzar')))
        db.session.commit()
    except referidos_svc.ErrorReferidos as e:
        db.session.rollback()
        flash(str(e), 'warning')
        return redirect(url_for('admin.referidos'))
    from services.notificaciones import tarea_liquidacion_referido
    en_segundo_plano(tarea_liquidacion_referido, liq.id)
    flash(f'💸 Pago de RD${liq.monto:,.2f} a {u.nombre} registrado; se le avisó por WhatsApp.', 'success')
    return redirect(url_for('admin.referidos'))


@admin_bp.route('/comision-referido/<int:cid>/reversar', methods=['POST'])
def reversar_comision_referido(cid):
    from models import ComisionReferido
    c = db.get_or_404(ComisionReferido, cid)
    try:
        referidos_svc.reversar(c)
        db.session.commit()
        flash('Comisión reversada', 'info')
    except referidos_svc.ErrorReferidos as e:
        flash(str(e), 'warning')
    return redirect(url_for('admin.referidos'))


# ── Notificaciones manuales ───────────────────────────────────────────────────

@admin_bp.route('/notificar-proveedores/<int:sid>', methods=['POST'])
def notificar_proveedores(sid):
    """Envía la solicitud a los proveedores verificados (WhatsApp + Push) en segundo plano."""
    sol = db.get_or_404(Solicitud, sid)
    if not sol.acepta_ofertas:
        flash('Esta solicitud ya no recibe ofertas', 'warning')
        return redirect(url_for('admin.ver_solicitud', sid=sid))

    total = Usuario.query.filter_by(rol='proveedor', activo=True, verificado=True).count()
    if sol.estado == 'pendiente':
        sol.estado = 'en_gestion'
    db.session.commit()

    en_segundo_plano(tarea_notificar_proveedores, sol.id)
    flash(f'📤 Enviando a {total} proveedores verificados. '
          f'Revisa el resultado en el log de notificaciones.', 'success')
    return redirect(url_for('admin.ver_solicitud', sid=sid))


@admin_bp.route('/notificar-cliente/<int:sid>', methods=['POST'])
def notificar_cliente(sid):
    """Avisa al cliente que hay respuesta (sin revelar al proveedor)."""
    sol = db.get_or_404(Solicitud, sid)
    try:
        if notificar_cliente_oferta_disponible(sol):
            flash('✅ Cliente notificado por WhatsApp', 'success')
        else:
            flash('⚠️ WhatsApp no configurado o número inválido', 'warning')
    except Exception as e:
        flash(f'Error: {e}', 'danger')
    return redirect(url_for('admin.ver_solicitud', sid=sid))


# ── Proveedores ───────────────────────────────────────────────────────────────

@admin_bp.route('/proveedores')
def proveedores():
    lista = Usuario.query.filter_by(rol='proveedor')\
        .order_by(Usuario.verificado.asc(), Usuario.created_at.desc()).all()
    # Rating y ventas en dos consultas agregadas (antes se cargaban todos los ratings y ventas de cada proveedor)
    ratings = {pid: (round(float(prom), 1), n) for pid, prom, n in db.session.query(
        Rating.proveedor_id, func.avg(Rating.calificacion_general), func.count(Rating.id))
        .filter(Rating.visible.is_(True), Rating.calificacion_general.isnot(None))
        .group_by(Rating.proveedor_id)}
    ventas = dict(db.session.query(Transaccion.proveedor_id, func.count(Transaccion.id))
                  .filter(Transaccion.estado_pago == 'pagado').group_by(Transaccion.proveedor_id))
    return render_template('admin/proveedores.html', proveedores=lista, ratings=ratings, ventas=ventas)


@admin_bp.route('/proveedor/<int:uid>/toggle', methods=['POST'])
def toggle_proveedor(uid):
    """accion = verificar | desactivar | activar"""
    u = db.get_or_404(Usuario, uid)
    if u.rol != 'proveedor':
        abort(404)
    accion = request.form.get('accion')
    if accion is None:   # compatibilidad con el formulario antiguo
        accion = 'desactivar' if u.activo else 'activar'

    if accion == 'verificar':
        u.activo, u.verificado = True, True
        msg = 'Proveedor verificado'
    elif accion == 'desactivar':
        u.activo = False
        msg = 'Proveedor desactivado'
    elif accion == 'activar':
        u.activo, u.verificado = True, True
        msg = 'Proveedor activado'
    else:
        flash('Acción no válida', 'danger')
        return redirect(url_for('admin.proveedores'))
    db.session.commit()
    flash(msg, 'success')
    return redirect(url_for('admin.proveedores'))


@admin_bp.route('/rating/<int:rid>/visibilidad', methods=['POST'])
def toggle_rating(rid):
    r = db.get_or_404(Rating, rid)
    r.visible = not r.visible
    db.session.commit()
    flash('Reseña ' + ('visible' if r.visible else 'oculta'), 'success')
    return redirect(request.referrer or url_for('admin.proveedores'))


# ── Log de notificaciones ─────────────────────────────────────────────────────

@admin_bp.route('/notificaciones')
def notificaciones():
    logs = Notificacion.query.order_by(Notificacion.created_at.desc()).limit(100).all()
    return render_template('admin/notificaciones.html', logs=logs)


# ── Configuración ─────────────────────────────────────────────────────────────

@admin_bp.route('/configuracion', methods=['GET', 'POST'])
def configuracion():
    if request.method == 'POST':
        error = config_svc.guardar_comisiones(request.form) or config_svc.guardar_itbis(request.form.get('itbis_porcentaje'))
        if error:
            flash(error, 'danger')
            return redirect(url_for('admin.configuracion'))

        for secreto in config_svc.CLAVES_SECRETAS:
            if request.form.get(f'borrar_{secreto}'):
                config_svc.borrar_secreto(secreto)
        config_svc.guardar_config(request.form)

        from services.push_svc import reiniciar_firebase
        reiniciar_firebase()
        flash('✅ Configuración guardada', 'success')
        return redirect(url_for('admin.configuracion'))

    from services import respaldos as respaldos_svc
    return render_template('admin/configuracion.html', cfg=config_svc.valores_para_formulario(),
                           respaldos=respaldos_svc.estado())


@admin_bp.route('/configuracion/test-whatsapp', methods=['POST'])
def test_whatsapp():
    """Envía mensaje de prueba para verificar la integración."""
    from services.whatsapp_svc import _enviar, _cfg
    instance, token = _cfg()
    numero = request.form.get('numero', '').strip()
    if not instance or not token:
        return jsonify({'ok': False, 'msg': 'Green API no configurada'})
    if not numero:
        return jsonify({'ok': False, 'msg': 'Número requerido'})
    ok = _enviar(numero, '✅ *BuscatodoRD* — Conexión WhatsApp verificada correctamente 🎉')
    return jsonify({'ok': ok, 'msg': 'Mensaje enviado' if ok else 'Error al enviar'})


@admin_bp.route('/configuracion/test-fotos', methods=['POST'])
def test_fotos():
    """Sube una imagen diminuta a donde se guardan las fotos (Cloudinary o disco) y la borra."""
    import io
    import struct
    import zlib
    from werkzeug.datastructures import FileStorage
    from services import cloudinary_svc

    def _bloque(tipo, datos):
        return struct.pack('>I', len(datos)) + tipo + datos + struct.pack('>I', zlib.crc32(tipo + datos) & 0xffffffff)
    png = (b'\x89PNG\r\n\x1a\n' + _bloque(b'IHDR', struct.pack('>IIBBBBB', 1, 1, 8, 2, 0, 0, 0))
           + _bloque(b'IDAT', zlib.compress(b'\x00\xd7\x14\x1a')) + _bloque(b'IEND', b''))
    destino = 'Cloudinary' if cloudinary_svc.usa_cloudinary() else 'el disco del servidor'
    try:
        _, public_id = cloudinary_svc.subir_imagen(FileStorage(io.BytesIO(png), 'prueba.png', content_type='image/png'),
                                                   carpeta='buscatodo/prueba')
    except Exception as e:
        texto = str(e)
        if destino == 'Cloudinary' and any(p in texto.lower() for p in ('api_key', 'api key', 'signature', 'cloud_name',
                                                                        'unknown api', '401', 'not found')):
            texto += (' → Revisa Cloud Name, API Key y API Secret en Cloudinary → Settings → API Keys. El Cloud name '
                      'es la etiqueta "Cloud name: ..." junto al título (no el nombre de la clave ni "Root"). '
                      'También puedes pegar ahí el CLOUDINARY_URL completo con tu clave y secreto.')
        return jsonify(ok=False, msg=f'No se pudo guardar en {destino}: {type(e).__name__}: {texto}'[:600])
    cloudinary_svc.eliminar_imagen(public_id)
    return jsonify(ok=True, msg=f'Funciona: la imagen de prueba se guardó en {destino} y se borró.')


@admin_bp.route('/configuracion/test-push', methods=['POST'])
def test_push():
    """Envía una notificación de prueba a los navegadores suscritos de este admin, con diagnóstico."""
    import json
    import os
    from models import PushToken
    from services import push_svc

    web_cfg = current_app.config.get('FIREBASE_WEB_CONFIG') or ''
    try:
        if not isinstance(json.loads(web_cfg), dict):
            raise ValueError
    except ValueError:
        return jsonify(ok=False, msg='El firebaseConfig no es un JSON válido: los navegadores no pueden suscribirse. '
                                     'Debe empezar con { y llevar comillas en cada nombre ("apiKey": "...").')
    if not current_app.config.get('FIREBASE_VAPID_PUBLIC'):
        return jsonify(ok=False, msg='Falta la VAPID public key.')

    ruta = push_svc._ruta_credenciales()
    if not ruta:
        return jsonify(ok=False, msg='Falta la ruta del JSON de cuenta de servicio.')
    if not os.path.isfile(ruta):
        return jsonify(ok=False, msg=f'No existe el archivo {ruta}. Revisa la ruta y el nombre del archivo.')
    push_svc.reiniciar_firebase()          # que la prueba use siempre la configuración guardada
    if not push_svc._inicializar_firebase():
        return jsonify(ok=False, msg='Firebase no aceptó el archivo de credenciales: descarga de nuevo la clave en '
                                     'Project settings → Service accounts → Generate new private key.')

    tokens = [t.token for t in PushToken.query.filter_by(usuario_id=current_user.id).all()]
    if not tokens:
        return jsonify(ok=False, sin_suscripcion=True,
                       msg='Firebase está bien configurado, pero ningún navegador tuyo está suscrito. '
                           'Pulsa "Activar en este navegador", acepta el permiso y vuelve a probar.')
    enviados = sum(push_svc.enviar_push(t, '🔔 Prueba de BuscatodoRD',
                                        'Si ves esto, las notificaciones funcionan.', '/admin/configuracion')
                   for t in tokens)
    if not enviados:
        return jsonify(ok=False, msg='Firebase rechazó el envío a tus navegadores (los vencidos se borraron). '
                                     'Activa de nuevo las notificaciones en este navegador y vuelve a probar; '
                                     'el detalle queda en logs/notificaciones.log.')
    return jsonify(ok=True, msg=f'Enviada a {enviados} de {len(tokens)} navegador(es) tuyo(s). Debe aparecer en unos segundos.')


# ── Kit de promoción (frases e imágenes para los referidos) ────────────────────

COLOR_RE = re.compile(r'^#[0-9A-Fa-f]{6}$')


@admin_bp.route('/promo', methods=['GET', 'POST'])
def promo():
    from models import PromoPlantilla, TIPOS_PROMO
    from services import promo as promo_svc
    if request.method == 'POST':
        f = request.form
        pid = f.get('id', type=int)
        p = db.get_or_404(PromoPlantilla, pid) if pid else PromoPlantilla(orden=PromoPlantilla.query.count())
        tipo = f.get('tipo', 'frase') if not pid else p.tipo
        texto = f.get('texto', '').strip()
        if tipo not in TIPOS_PROMO:
            abort(400)
        if tipo == 'frase' and '{link}' not in texto:
            flash('La frase debe incluir {link} para que lleve el enlace del socio', 'danger')
            return redirect(url_for('admin.promo', editar=pid) if pid else url_for('admin.promo'))
        titulo = f.get('titulo', '').strip()[:80]
        if tipo == 'imagen' and not titulo:
            flash('La imagen necesita un título', 'danger')
            return redirect(url_for('admin.promo', editar=pid) if pid else url_for('admin.promo'))
        p.tipo = tipo
        p.texto = (texto or 'Únete a BuscatodoRD con mi enlace: {link}')[:2000]
        p.categoria = f.get('categoria') if f.get('categoria') in promo_svc.CATEGORIAS else 'general'
        p.titulo, p.subtitulo = titulo or None, f.get('subtitulo', '').strip()[:120] or None
        p.emoji = f.get('emoji', '').strip()[:10] or None
        p.color_ini = f.get('color_ini') if COLOR_RE.match(f.get('color_ini') or '') else '#0B5CAD'
        p.color_fin = f.get('color_fin') if COLOR_RE.match(f.get('color_fin') or '') else '#001838'
        p.con_qr = bool(f.get('con_qr')) if tipo == 'imagen' else False
        p.orden = f.get('orden', type=int) if f.get('orden', type=int) is not None else p.orden
        foto = request.files.get('imagen')
        if tipo == 'imagen' and (foto and foto.filename or f.get('quitar_imagen')):
            if p.imagen_public_id:
                eliminar_imagen(p.imagen_public_id)
            p.imagen_url = p.imagen_public_id = None
            if foto and foto.filename:
                if not es_imagen_valida(foto):
                    flash('El fondo debe ser una imagen JPG, PNG o WEBP', 'danger')
                    return redirect(url_for('admin.promo', editar=pid) if pid else url_for('admin.promo'))
                p.imagen_url, p.imagen_public_id = subir_imagen(foto, carpeta='buscatodo/promo')
        if not pid:
            p.activa = True
            db.session.add(p)
        db.session.commit()
        flash('✅ Material guardado', 'success')
        return redirect(url_for('admin.promo') + ('#imagenes' if tipo == 'imagen' else '#frases'))

    todas = PromoPlantilla.query.order_by(PromoPlantilla.tipo, PromoPlantilla.orden, PromoPlantilla.id).all()
    editar = db.session.get(PromoPlantilla, request.args.get('editar', type=int) or 0)
    stats = promo_svc.estadisticas()
    return render_template('admin/promo.html', plantillas=todas, editar=editar, stats=stats,
                           categorias=promo_svc.CATEGORIAS, total_registros=sum(stats.values()))


@admin_bp.route('/promo/<int:pid>/alternar', methods=['POST'])
def promo_alternar(pid):
    from models import PromoPlantilla
    p = db.get_or_404(PromoPlantilla, pid)
    p.activa = not p.activa
    db.session.commit()
    return redirect(url_for('admin.promo'))


@admin_bp.route('/promo/<int:pid>/eliminar', methods=['POST'])
def promo_eliminar(pid):
    from models import PromoPlantilla
    p = db.get_or_404(PromoPlantilla, pid)
    if p.imagen_public_id:
        eliminar_imagen(p.imagen_public_id)
    db.session.delete(p)
    db.session.commit()
    flash('Material eliminado', 'info')
    return redirect(url_for('admin.promo'))


# ── Campanita de avisos ───────────────────────────────────────────────────────

@admin_bp.route('/avisos')
def avisos():
    from models import AvisoAdmin
    from services import avisos as avisos_svc
    lista = AvisoAdmin.query.order_by(AvisoAdmin.created_at.desc(), AvisoAdmin.id.desc()).limit(200).all()
    visto = current_user.avisos_vistos_hasta
    avisos_svc.marcar_vistos(current_user)
    return render_template('admin/avisos.html', avisos=lista, visto=visto, pendientes=avisos_svc.pendientes())


@admin_bp.route('/avisos/resumen')
def avisos_resumen():
    """Para refrescar el número de la campanita sin recargar la página."""
    from services import avisos as avisos_svc
    r = avisos_svc.resumen(current_user)
    return jsonify(sin_ver=r['sin_ver'], total_pendientes=r['total_pendientes'])


@admin_bp.route('/avisos/panel')
def avisos_panel():
    """Contenido del desplegable de la campanita (se pide al abrirla)."""
    from services import avisos as avisos_svc
    return render_template('admin/_campanita_panel.html', pendientes=avisos_svc.pendientes(),
                           recientes=avisos_svc.recientes(8), visto=current_user.avisos_vistos_hasta)


@admin_bp.route('/avisos/vistos', methods=['POST'])
def avisos_vistos():
    from services import avisos as avisos_svc
    avisos_svc.marcar_vistos(current_user)
    return jsonify(ok=True)


# ── Envíos y pago al vendedor ─────────────────────────────────────────────────

FILTROS_ENVIO = ('activos', 'por_cotizar', 'pendiente_pago', 'por_despachar', 'despachado', 'reclamado', 'entregado',
                 'por_pagar', 'todos')


@admin_bp.route('/envios')
def envios():
    from models import Envio
    from services import envios as envios_svc
    envios_svc.confirmar_vencidos()
    filtro = request.args.get('estado', 'activos')
    filtro = filtro if filtro in FILTROS_ENVIO else 'activos'
    q = Envio.query.join(Transaccion, Envio.transaccion_id == Transaccion.id)
    if filtro == 'activos':
        q = q.filter(Envio.estado.in_(('por_cotizar', 'por_despachar', 'despachado', 'reclamado')))
    elif filtro == 'por_pagar':
        q = q.filter(Envio.estado == 'entregado', Transaccion.vendedor_pagado_en.is_(None),
                     Transaccion.estado_pago == 'pagado')
    elif filtro != 'todos':
        q = q.filter(Envio.estado == filtro)
    lista = q.order_by(Envio.created_at.desc()).limit(300).all()
    conteo = dict(db.session.query(Envio.estado, func.count(Envio.id)).group_by(Envio.estado).all())
    conteo['por_pagar'] = len(envios_svc.por_pagar_a_vendedores())
    return render_template('admin/envios.html', envios=lista, filtro=filtro, conteo=conteo,
                           estados=envios_svc.NOMBRES_ESTADO, nombres=envios_svc.NOMBRES_METODO,
                           puede_pagar=envios_svc.puede_pagar_vendedor, limite=envios_svc.limite_confirmacion)


def _accion_envio(eid, funcion, ok, evento=None):
    """Ejecuta una acción de envío con manejo de errores y aviso opcional."""
    from models import Envio
    from services import envios as envios_svc
    from services.notificaciones import tarea_envio
    env = db.get_or_404(Envio, eid)
    try:
        resultado = funcion(env)
        db.session.commit()
    except (envios_svc.ErrorEnvio, InvalidOperation) as e:
        db.session.rollback()
        flash(str(e) or 'Dato no válido', 'danger')
        return redirect(url_for('admin.envios'))
    if evento and resultado is not False:
        en_segundo_plano(tarea_envio, env.id, evento)
    flash(ok, 'success')
    return redirect(url_for('admin.envios', estado=request.form.get('volver') or 'activos'))


@admin_bp.route('/envio/<int:eid>/cotizar', methods=['POST'])
def envio_cotizar(eid):
    from services import envios as envios_svc
    costo = _decimal_form('costo', minimo=Decimal('0'))
    if costo is None:
        flash('Indica el costo del envío', 'danger')
        return redirect(url_for('admin.envios'))
    return _accion_envio(eid, lambda e: envios_svc.cotizar(e, costo),
                         f'Costo de envío: RD${costo:,.2f}. Avisamos al comprador.', 'cotizado')


@admin_bp.route('/envio/<int:eid>/despachar', methods=['POST'])
def envio_despachar(eid):
    from services import envios as envios_svc
    return _accion_envio(eid, lambda e: envios_svc.despachar(e, True, request.form.get('empresa'),
                                                            request.form.get('guia'), None, request.form.get('nota')),
                         'Despacho registrado', 'despachado')


@admin_bp.route('/envio/<int:eid>/entregado', methods=['POST'])
def envio_entregado(eid):
    from services import envios as envios_svc
    return _accion_envio(eid, lambda e: envios_svc.confirmar_recepcion(e, 'admin'), 'Marcado como entregado', 'entregado')


@admin_bp.route('/envio/<int:eid>/resolver', methods=['POST'])
def envio_resolver(eid):
    from services import envios as envios_svc
    entregar = request.form.get('accion') == 'entregar'
    return _accion_envio(eid, lambda e: envios_svc.resolver_reclamo(e, request.form.get('resolucion'), entregar),
                         'Reclamo resuelto: ' + ('se da por entregado' if entregar
                                                 else 'envío cancelado (gestiona la devolución al comprador)'),
                         'entregado' if entregar else None)


@admin_bp.route('/transaccion/<int:tid>/pagar-vendedor', methods=['POST'])
def pagar_vendedor(tid):
    from services import envios as envios_svc
    from services.notificaciones import tarea_envio
    trans = db.get_or_404(Transaccion, tid)
    try:
        envios_svc.pagar_vendedor(trans, request.form.get('metodo', 'transferencia'), request.form.get('referencia', ''),
                                  forzar=bool(request.form.get('forzar')))
        db.session.commit()
    except envios_svc.ErrorEnvio as e:
        db.session.rollback()
        flash(str(e), 'warning')
        return redirect(url_for('admin.envios', estado='por_pagar'))
    if trans.envio:
        en_segundo_plano(tarea_envio, trans.envio.id, 'vendedor_pagado')
    flash(f'💸 Pago de RD${trans.precio_proveedor:,.2f} a {trans.proveedor.nombre} registrado.', 'success')
    return redirect(url_for('admin.envios', estado='por_pagar'))


@admin_bp.route('/envios/tarifas', methods=['GET', 'POST'])
def tarifas_envio():
    from models import TarifaEnvio, METODOS_ENVIO
    from services import envios as envios_svc
    if request.method == 'POST':
        if request.form.get('accion') == 'horas':
            error = envios_svc.guardar_horas_confirmacion(request.form.get('horas'))
            if error:
                flash(error, 'danger')
            else:
                db.session.commit()
                flash('Plazo de confirmación guardado', 'success')
            return redirect(url_for('admin.tarifas_envio'))
        tid = request.form.get('id', type=int)
        t = db.get_or_404(TarifaEnvio, tid) if tid else TarifaEnvio(orden=TarifaEnvio.query.count(), activa=True)
        if request.form.get('accion') == 'alternar' and tid:
            t.activa = not t.activa
        else:
            nombre = request.form.get('nombre', '').strip()[:100]
            metodo = request.form.get('metodo')
            a_cotizar = bool(request.form.get('a_cotizar'))
            precio = None if a_cotizar else _decimal_form('precio', minimo=Decimal('0'))
            if not nombre or metodo not in METODOS_ENVIO or (not a_cotizar and precio is None):
                flash('Indica nombre, tipo y precio (o marca "a cotizar")', 'danger')
                return redirect(url_for('admin.tarifas_envio'))
            t.nombre, t.metodo, t.precio = nombre, metodo, precio
            t.descripcion = request.form.get('descripcion', '').strip()[:250] or None
            t.pide_direccion = bool(request.form.get('pide_direccion'))
            if not tid:
                db.session.add(t)
        db.session.commit()
        flash('Tarifa guardada', 'success')
        return redirect(url_for('admin.tarifas_envio'))
    lista = TarifaEnvio.query.order_by(TarifaEnvio.orden, TarifaEnvio.id).all()
    return render_template('admin/tarifas_envio.html', tarifas=lista, metodos=METODOS_ENVIO,
                           nombres=envios_svc.NOMBRES_METODO, horas=envios_svc.horas_confirmacion())
