"""
Área de Servicios: clientes que piden un profesional, profesionales que cotizan y trabajan,
y el panel del admin que asigna, fija precios, resuelve reclamos y paga (ver services/servicios.py).
"""
from decimal import Decimal, InvalidOperation
from functools import wraps

from flask import Blueprint, render_template, redirect, url_for, request, flash, abort, send_file
from flask_login import login_required, current_user

from extensions import db
from models import (Especialidad, Profesional, DocumentoProfesional, SolicitudServicio, CotizacionServicio,
                    Provincia, Rating, Usuario)
from services import servicios as svc
from services.tareas import en_segundo_plano

servicios_bp = Blueprint('servicios', __name__)
admin_servicios_bp = Blueprint('admin_servicios', __name__)


def _decimal(valor):
    try:
        return Decimal(str(valor).replace(',', '').strip()) if str(valor or '').strip() else None
    except InvalidOperation:
        return None


def _contexto():
    return {'especialidades': svc.especialidades_activas(), 'ciudades': svc.ciudades_registradas(),
            'provincias': Provincia.query.order_by(Provincia.nombre).all(),
            'NOMBRES_ESTADO': svc.NOMBRES_ESTADO, 'NOMBRES_PROFESIONAL': svc.NOMBRES_PROFESIONAL}


def _notificar(sol, evento):
    en_segundo_plano(svc.tarea_servicio, sol.id, evento)


# ═════════════════════════════ PÚBLICO Y CLIENTE ══════════════════════════════

@servicios_bp.route('/')
def index():
    perfil = current_user.perfil_profesional if current_user.is_authenticated else None
    return render_template('servicios/index.html', perfil=perfil, **_contexto())


@servicios_bp.route('/solicitar', methods=['GET', 'POST'])
@login_required
def solicitar():
    if current_user.rol == 'admin':
        flash('El administrador no solicita servicios', 'warning')
        return redirect(url_for('admin_servicios.lista'))
    if request.method == 'POST':
        try:
            sol = svc.crear_solicitud(current_user, request.form.to_dict() | {
                'especialidad_id': request.form.get('especialidad_id', type=int),
                'provincia_id': request.form.get('provincia_id', type=int)}, request.files.getlist('fotos'))
            db.session.commit()
        except svc.ErrorServicio as e:
            db.session.rollback()
            for parte in str(e).split(' · '):
                flash(parte, 'danger')
            return render_template('servicios/solicitar.html', form=request.form, **_contexto()), 400
        flash(f'✅ Recibimos tu solicitud {sol.codigo}. Te asignaremos un profesional verificado y te '
              f'enviaremos la cotización.', 'success')
        return redirect(url_for('servicios.ver', sid=sol.id))
    return render_template('servicios/solicitar.html',
                           form={'especialidad_id': request.args.get('especialidad', type=int)}, **_contexto())


@servicios_bp.route('/mis-solicitudes')
@login_required
def mis_solicitudes():
    svc.confirmar_vencidos()
    lista = current_user.solicitudes_servicio.order_by(SolicitudServicio.created_at.desc()).all()
    return render_template('servicios/mis_solicitudes.html', solicitudes=lista, **_contexto())


def _mia(sid):
    sol = db.get_or_404(SolicitudServicio, sid)
    if sol.cliente_id != current_user.id:
        if current_user.rol == 'admin':
            abort(redirect(url_for('admin_servicios.ver', sid=sid)))
        abort(404)
    return sol


@servicios_bp.route('/<int:sid>')
@login_required
def ver(sid):
    sol = _mia(sid)
    svc.confirmar_vencidos()
    trans = sol.transaccion_activa()
    calificado = bool(trans and Rating.query.filter_by(transaccion_id=trans.id).first())
    return render_template('servicios/ver.html', sol=sol, cot=sol.cotizacion_vigente(), trans=trans,
                           limite=svc.limite_confirmacion(sol), calificado=calificado,
                           stats=svc.estadisticas(sol.profesional) if sol.profesional else None, **_contexto())


def _accion_cliente(sid, funcion, ok, evento=None):
    sol = _mia(sid)
    try:
        resultado = funcion(sol)
        db.session.commit()
    except svc.ErrorServicio as e:
        db.session.rollback()
        flash(str(e), 'warning')
        return redirect(url_for('servicios.ver', sid=sid))
    if evento:
        _notificar(sol, evento)
    flash(ok(resultado) if callable(ok) else ok, 'success')
    if isinstance(resultado, object) and getattr(resultado, 'estado_pago', None) == 'pendiente':
        return redirect(url_for('pagos.pagar_venta', tid=resultado.id))     # aceptó: a pagar
    return redirect(url_for('servicios.ver', sid=sid))


@servicios_bp.route('/<int:sid>/responder', methods=['POST'])
@login_required
def responder(sid):
    acepta = request.form.get('accion') == 'aceptar'
    return _accion_cliente(
        sid, lambda s: svc.responder_cliente(s, current_user, acepta, bool(request.form.get('con_materiales')),
                                             request.form.get('motivo', '')),
        lambda t: ('✅ Aceptaste la cotización. Ahora elige cómo pagar.' if t else
                   'Rechazaste la cotización. Buscaremos otra opción para ti.'))


@servicios_bp.route('/<int:sid>/confirmar', methods=['POST'])
@login_required
def confirmar(sid):
    return _accion_cliente(sid, lambda s: svc.confirmar(s, 'cliente'),
                           '🏁 ¡Gracias! Confirmaste que el trabajo quedó bien.', 'completada')


@servicios_bp.route('/<int:sid>/reclamar', methods=['POST'])
@login_required
def reclamar(sid):
    return _accion_cliente(sid, lambda s: svc.reclamar(s, current_user, request.form.get('texto', '')),
                           'Recibimos tu reporte. BuscatodoRD lo revisará y te contactará; el pago al '
                           'profesional queda retenido mientras tanto.')


@servicios_bp.route('/<int:sid>/cancelar', methods=['POST'])
@login_required
def cancelar(sid):
    return _accion_cliente(sid, lambda s: svc.cancelar(s, 'cliente'), 'Solicitud cancelada.')


@servicios_bp.route('/<int:sid>/calificar', methods=['POST'])
@login_required
def calificar(sid):
    return _accion_cliente(sid, lambda s: svc.calificar(s, current_user, request.form.get('estrellas', type=int),
                                                         request.form.get('comentario', '')),
                           '⭐ ¡Gracias por tu calificación!')


# ═════════════════════════════ PROFESIONAL ════════════════════════════════════

@servicios_bp.route('/profesional/registro', methods=['GET', 'POST'])
def registro_profesional():
    if not current_user.is_authenticated:
        # Sin cuenta: primero se crea la cuenta como "Profesional" y luego vuelve aquí a completar el perfil
        return redirect(url_for('auth.registro', rol='profesional'))
    perfil = current_user.perfil_profesional
    if current_user.rol == 'admin':
        flash('El administrador no puede registrarse como profesional', 'warning')
        return redirect(url_for('servicios.index'))
    if perfil and perfil.estado != 'rechazado' and not (perfil.estado == 'pendiente' and not perfil.documentos_completos):
        return redirect(url_for('servicios.panel_profesional'))
    if request.method == 'POST':
        archivos = {t: request.files.getlist(t) for t in ('cedula', 'antecedentes', 'colegiatura',
                                                           'certificado', 'trabajo')}
        try:
            svc.registrar_profesional(current_user, request.form,
                                      request.form.getlist('especialidades', type=int),
                                      request.form.getlist('provincias', type=int), archivos)
            db.session.commit()
        except svc.ErrorServicio as e:
            db.session.rollback()
            for parte in str(e).split(' · '):
                flash(parte, 'danger')
            return render_template('servicios/registro_profesional.html', form=request.form, perfil=perfil,
                                   elegidas=request.form.getlist('especialidades', type=int),
                                   provs=request.form.getlist('provincias', type=int), **_contexto()), 400
        flash('✅ Recibimos tu registro. Revisaremos tus documentos y te avisaremos por WhatsApp.', 'success')
        return redirect(url_for('servicios.panel_profesional'))
    form = {}
    elegidas, provs = [], [current_user.provincia_id] if current_user.provincia_id else []
    if perfil:
        form = {'descripcion': perfil.descripcion, 'experiencia': perfil.experiencia,
                'colegiatura': perfil.colegiatura, 'ciudad': perfil.ciudad}
        elegidas = [e.id for e in perfil.especialidades]
        provs = [p.id for p in perfil.provincias]
    return render_template('servicios/registro_profesional.html', form=form, perfil=perfil, elegidas=elegidas,
                           provs=provs, **_contexto())


def _perfil():
    perfil = current_user.perfil_profesional
    if not perfil:
        abort(redirect(url_for('servicios.registro_profesional')))
    return perfil


@servicios_bp.route('/profesional')
@login_required
def panel_profesional():
    perfil = _perfil()
    svc.confirmar_vencidos()
    trabajos = perfil.servicios.order_by(SolicitudServicio.updated_at.desc()).all()
    return render_template('servicios/panel_profesional.html', perfil=perfil, trabajos=trabajos,
                           stats=svc.estadisticas(perfil), **_contexto())


def _trabajo(sid):
    perfil = _perfil()
    sol = db.get_or_404(SolicitudServicio, sid)
    if sol.profesional_id != perfil.id:
        abort(404)
    return perfil, sol


@servicios_bp.route('/trabajo/<int:sid>')
@login_required
def trabajo(sid):
    perfil, sol = _trabajo(sid)
    cot = sol.cotizaciones.filter(CotizacionServicio.profesional_id == perfil.id,
                                  CotizacionServicio.estado.in_(['nueva', 'enviada', 'aceptada'])).first()
    pagado = sol.estado in ('en_curso', 'terminada', 'reclamada', 'completada')
    return render_template('servicios/trabajo.html', sol=sol, perfil=perfil, cot=cot, pagado=pagado,
                           trans=sol.transaccion_activa(), limite=svc.limite_confirmacion(sol), **_contexto())


@servicios_bp.route('/trabajo/<int:sid>/cotizar', methods=['POST'])
@login_required
def cotizar(sid):
    perfil, sol = _trabajo(sid)
    try:
        svc.cotizar(sol, perfil, _decimal(request.form.get('mano_obra')) or 0, request.form.get('alcance', ''),
                    request.form.get('duracion', ''), request.form.get('materiales', ''))
        db.session.commit()
        flash('✅ Cotización enviada. BuscatodoRD la revisará y se la presentará al cliente.', 'success')
    except svc.ErrorServicio as e:
        db.session.rollback()
        flash(str(e), 'warning')
    return redirect(url_for('servicios.trabajo', sid=sid))


@servicios_bp.route('/trabajo/<int:sid>/terminado', methods=['POST'])
@login_required
def terminado(sid):
    perfil, sol = _trabajo(sid)
    try:
        svc.marcar_terminado(sol, perfil, request.form.get('nota', ''))
        db.session.commit()
    except svc.ErrorServicio as e:
        db.session.rollback()
        flash(str(e), 'warning')
        return redirect(url_for('servicios.trabajo', sid=sid))
    _notificar(sol, 'terminada')
    flash('✅ Marcado como terminado. Le pedimos al cliente que lo confirme.', 'success')
    return redirect(url_for('servicios.trabajo', sid=sid))


# ═════════════════════════════ ADMIN ══════════════════════════════════════════

@admin_servicios_bp.before_request
@login_required
def _solo_admin():
    if current_user.rol != 'admin':
        flash('Acceso restringido al administrador', 'danger')
        return redirect(url_for('main.index'))
    return None


FILTROS = ('activas', 'pendiente', 'asignada', 'cotizada', 'aceptada', 'en_curso', 'terminada', 'reclamada',
           'completada', 'cancelada', 'todas')


@admin_servicios_bp.route('')
@admin_servicios_bp.route('/')
def lista():
    svc.confirmar_vencidos()
    filtro = request.args.get('estado', 'activas')
    filtro = filtro if filtro in FILTROS else 'activas'
    q = SolicitudServicio.query
    if filtro == 'activas':
        q = q.filter(SolicitudServicio.estado.notin_(['completada', 'cancelada']))
    elif filtro != 'todas':
        q = q.filter_by(estado=filtro)
    from sqlalchemy.orm import joinedload
    # Todo lo que muestra la tabla en la misma consulta (antes: unas 3 consultas por fila)
    solicitudes = (q.options(joinedload(SolicitudServicio.especialidad), joinedload(SolicitudServicio.cliente),
                             joinedload(SolicitudServicio.provincia),
                             joinedload(SolicitudServicio.profesional).joinedload(Profesional.usuario))
                   .order_by(SolicitudServicio.updated_at.desc()).limit(300).all())
    por_pagar = {t.servicio_id for t in svc.por_pagar_a_profesionales()}
    return render_template('admin/servicios.html', solicitudes=solicitudes, filtro=filtro, filtros=FILTROS,
                           por_pagar=por_pagar, **_contexto())


@admin_servicios_bp.route('/<int:sid>')
def ver(sid):
    from services import config_svc
    sol = db.get_or_404(SolicitudServicio, sid)
    trans = sol.transaccion_activa()
    from services.envios import puede_pagar_vendedor
    return render_template('admin/servicio.html', sol=sol, trans=trans, cot=sol.cotizacion_vigente(),
                           historial=sol.cotizaciones.all(),
                           sugeridos=svc.sugerir_profesionales(sol) if sol.estado in ('pendiente', 'asignada', 'cotizada') else [],
                           comisiones=config_svc.comisiones(), limite=svc.limite_confirmacion(sol),
                           puede_pagar=bool(trans and puede_pagar_vendedor(trans)), **_contexto())


def _accion_admin(sid, funcion, ok, evento=None):
    sol = db.get_or_404(SolicitudServicio, sid)
    try:
        funcion(sol)
        db.session.commit()
    except svc.ErrorServicio as e:
        db.session.rollback()
        flash(str(e), 'warning')
        return redirect(url_for('admin_servicios.ver', sid=sid))
    if evento:
        _notificar(sol, evento)
    flash(ok, 'success')
    return redirect(url_for('admin_servicios.ver', sid=sid))


@admin_servicios_bp.route('/<int:sid>/asignar', methods=['POST'])
def asignar(sid):
    prof = db.session.get(Profesional, request.form.get('profesional_id', type=int) or 0)
    return _accion_admin(sid, lambda s: svc.asignar(s, prof),
                         'Profesional asignado. Le avisamos por WhatsApp para que cotice.', 'asignada')


@admin_servicios_bp.route('/<int:sid>/cotizar', methods=['POST'])
def cotizar_por_profesional(sid):
    """El admin anota la cotización que el profesional le dio por teléfono."""
    def hacer(s):
        if not s.profesional:
            raise svc.ErrorServicio('Primero asigna un profesional')
        svc.cotizar(s, s.profesional, _decimal(request.form.get('mano_obra')) or 0, request.form.get('alcance', ''),
                    request.form.get('duracion', ''), request.form.get('materiales', ''))
    return _accion_admin(sid, hacer, 'Cotización anotada. Ahora fija el precio y envíala al cliente.')


@admin_servicios_bp.route('/cotizacion/<int:cid>/enviar', methods=['POST'])
def enviar_cotizacion(cid):
    cot = db.get_or_404(CotizacionServicio, cid)
    f = request.form
    return _accion_admin(
        cot.servicio_id,
        lambda s: svc.enviar_al_cliente(cot, _decimal(f.get('porcentaje')) or 0, bool(f.get('ofrece_materiales')),
                                        _decimal(f.get('costo_materiales')), _decimal(f.get('precio_materiales')),
                                        f.get('nota', '')),
        'Cotización enviada al cliente.', 'cotizada')


@admin_servicios_bp.route('/<int:sid>/completar', methods=['POST'])
def completar(sid):
    return _accion_admin(sid, lambda s: svc.confirmar(s, 'admin'), 'Servicio marcado como completado.',
                         'completada')


@admin_servicios_bp.route('/<int:sid>/resolver', methods=['POST'])
def resolver(sid):
    completar_ = request.form.get('accion') == 'completar'
    return _accion_admin(sid, lambda s: svc.resolver_reclamo(s, request.form.get('resolucion', ''), completar_),
                         'Reclamo resuelto: ' + ('se completa y se paga al profesional' if completar_
                                                 else 'servicio cancelado (gestiona la devolución al cliente)'),
                         'completada' if completar_ else None)


@admin_servicios_bp.route('/<int:sid>/cancelar', methods=['POST'])
def cancelar_admin(sid):
    return _accion_admin(sid, lambda s: svc.cancelar(s, 'admin'), 'Solicitud cancelada.')


@admin_servicios_bp.route('/<int:sid>/notas', methods=['POST'])
def notas(sid):
    def guardar(s):
        s.notas_admin = request.form.get('notas_admin', '').strip()[:5000] or None
    return _accion_admin(sid, guardar, 'Notas guardadas.')


@admin_servicios_bp.route('/<int:sid>/pagar-profesional', methods=['POST'])
def pagar_profesional(sid):
    from services import envios as envios_svc
    sol = db.get_or_404(SolicitudServicio, sid)
    trans = sol.transaccion_activa()
    try:
        if not trans:
            raise envios_svc.ErrorEnvio('Este servicio no tiene una venta registrada')
        envios_svc.pagar_vendedor(trans, request.form.get('metodo', 'transferencia'),
                                  request.form.get('referencia', ''), forzar=bool(request.form.get('forzar')))
        db.session.commit()
    except envios_svc.ErrorEnvio as e:
        db.session.rollback()
        flash(str(e).replace('el artículo', 'el trabajo'), 'warning')
        return redirect(url_for('admin_servicios.ver', sid=sid))
    flash(f'💸 Pago de RD${trans.precio_proveedor:,.2f} a {trans.proveedor.nombre} registrado.', 'success')
    return redirect(url_for('admin_servicios.ver', sid=sid))


# ── Profesionales ──

ORDENES_PROFESIONALES = {
    'recientes': 'Más recientes', 'antiguos': 'Más antiguos', 'nombre': 'Nombre (A-Z)',
    'ciudad': 'Ciudad (A-Z)', 'calificacion': 'Mejor calificados', 'trabajos': 'Más trabajos',
}


@admin_servicios_bp.route('/profesionales')
def profesionales():
    """Lista con filtros (estado, provincia donde trabaja, ciudad, profesión, documentos, texto), orden y páginas."""
    from sqlalchemy import func, and_
    from sqlalchemy.orm import joinedload
    a = request.args
    f = {
        'estado': a.get('estado') if a.get('estado') in svc.NOMBRES_PROFESIONAL else 'todos',
        'provincia': a.get('provincia', type=int), 'especialidad': a.get('especialidad', type=int),
        'ciudad': (a.get('ciudad') or '').strip()[:80], 'q': (a.get('q') or '').strip()[:80],
        'docs': a.get('docs') if a.get('docs') in ('faltan', 'completos') else '',
        'orden': a.get('orden') if a.get('orden') in ORDENES_PROFESIONALES else 'recientes',
    }
    q = Profesional.query.join(Usuario, Profesional.usuario_id == Usuario.id)
    if f['estado'] != 'todos':
        q = q.filter(Profesional.estado == f['estado'])
    if f['provincia']:
        q = q.filter(Profesional.provincias.any(Provincia.id == f['provincia']))
    if f['especialidad']:
        q = q.filter(Profesional.especialidades.any(Especialidad.id == f['especialidad']))
    if f['ciudad']:
        q = q.filter(Profesional.ciudad.ilike(f['ciudad']))
    if f['q']:
        patron = f"%{f['q']}%"
        q = q.filter(db.or_(Usuario.nombre.ilike(patron), Usuario.email.ilike(patron), Usuario.telefono.ilike(patron),
                            Usuario.whatsapp.ilike(patron), Profesional.ciudad.ilike(patron)))
    completos = and_(*[Profesional.documentos.any(DocumentoProfesional.tipo == t)
                       for t in Profesional.DOCUMENTOS_OBLIGATORIOS])
    if f['docs'] == 'faltan':
        q = q.filter(~completos)
    elif f['docs'] == 'completos':
        q = q.filter(completos)

    orden = f['orden']
    if orden == 'calificacion':
        sub = (db.session.query(Rating.proveedor_id.label('uid'), func.avg(Rating.calificacion_general).label('prom'))
               .filter(Rating.visible.is_(True), Rating.calificacion_general.isnot(None))
               .group_by(Rating.proveedor_id).subquery())
        q = q.outerjoin(sub, sub.c.uid == Profesional.usuario_id).order_by(sub.c.prom.desc().nulls_last(),
                                                                           Usuario.nombre)
    elif orden == 'trabajos':
        sub = (db.session.query(SolicitudServicio.profesional_id.label('pid'), func.count(SolicitudServicio.id).label('n'))
               .filter(SolicitudServicio.estado == 'completada').group_by(SolicitudServicio.profesional_id).subquery())
        q = q.outerjoin(sub, sub.c.pid == Profesional.id).order_by(sub.c.n.desc().nulls_last(), Usuario.nombre)
    elif orden == 'nombre':
        q = q.order_by(Usuario.nombre)
    elif orden == 'ciudad':
        q = q.order_by(Profesional.ciudad.asc().nulls_last(), Usuario.nombre)
    elif orden == 'antiguos':
        q = q.order_by(Profesional.created_at.asc())
    else:
        q = q.order_by(Profesional.created_at.desc())

    pag = q.options(joinedload(Profesional.usuario)).paginate(page=a.get('page', 1, type=int), per_page=30,
                                                               error_out=False)
    conteo = dict(db.session.query(Profesional.estado, func.count(Profesional.id)).group_by(Profesional.estado).all())
    activos = {k: v for k, v in f.items() if v and k not in ('orden',) and not (k == 'estado' and v == 'todos')}
    return render_template('admin/profesionales.html', profesionales=pag.items, pag=pag,
                           stats=svc.estadisticas_varios(pag.items), filtro=f['estado'], f=f, activos=activos,
                           conteo=conteo, total=sum(conteo.values()), ordenes=ORDENES_PROFESIONALES,
                           **_contexto())


@admin_servicios_bp.route('/profesionales/<int:pid>')
def profesional(pid):
    prof = db.get_or_404(Profesional, pid)
    trabajos = prof.servicios.order_by(SolicitudServicio.created_at.desc()).limit(50).all()
    opiniones = (Rating.query.filter_by(proveedor_id=prof.usuario_id, visible=True)
                 .order_by(Rating.created_at.desc()).limit(20).all())
    return render_template('admin/profesional.html', prof=prof, trabajos=trabajos, opiniones=opiniones,
                           stats=svc.estadisticas(prof), **_contexto())


@admin_servicios_bp.route('/profesionales/<int:pid>/ciudad', methods=['POST'])
def profesional_ciudad(pid):
    prof = db.get_or_404(Profesional, pid)
    prof.ciudad = svc.normalizar_ciudad(request.form.get('ciudad')) or None
    db.session.commit()
    flash(f'Ciudad guardada: {prof.ciudad}' if prof.ciudad else 'Ciudad borrada', 'success')
    return redirect(url_for('admin_servicios.profesional', pid=pid))


@admin_servicios_bp.route('/profesionales/<int:pid>/estado', methods=['POST'])
def profesional_estado(pid):
    prof = db.get_or_404(Profesional, pid)
    try:
        svc.cambiar_estado_profesional(prof, request.form.get('accion', ''), request.form.get('motivo', ''))
        db.session.commit()
    except svc.ErrorServicio as e:
        db.session.rollback()
        flash(str(e), 'warning')
        return redirect(url_for('admin_servicios.profesional', pid=pid))
    en_segundo_plano(svc.tarea_profesional, prof.id)
    flash({'verificado': '✅ Profesional verificado.', 'rechazado': 'Registro devuelto para corregir.',
           'suspendido': 'Profesional suspendido.'}[prof.estado], 'success')
    return redirect(url_for('admin_servicios.profesional', pid=pid))


@admin_servicios_bp.route('/profesionales/documento/<int:did>')
def documento(did):
    """Abre un documento privado: enlace temporal de Cloudinary o el archivo guardado en el servidor."""
    from services.cloudinary_svc import enlace_documento, ruta_documento_local
    doc = db.get_or_404(DocumentoProfesional, did)
    if doc.url:
        return redirect(doc.url)
    enlace = enlace_documento(doc.referencia)
    if enlace:
        return redirect(enlace)
    ruta = ruta_documento_local(doc.referencia)
    if not ruta:
        abort(404)
    return send_file(ruta, download_name=doc.nombre or None)
