import base64
import re
import time
from urllib.parse import urlparse

from flask import Blueprint, render_template, redirect, url_for, request, flash, session, current_app
from flask_login import login_user, logout_user, login_required, current_user
from models import db, Usuario, Provincia, ROLES_REGISTRO
from services import limites, seguridad

auth_bp = Blueprint('auth', __name__)

LOGIN_VENTANA = 15 * 60          # segundos
LOGIN_MAX_CUENTA = 5             # fallos por correo en la ventana
LOGIN_MAX_IP = 20                # fallos por IP en la ventana (oficinas comparten IP)
REGISTRO_VENTANA = 60 * 60
REGISTRO_MAX_IP = 10             # cuentas nuevas por IP en una hora


def _limitar():
    return current_app.config.get('LIMITAR_INTENTOS', True)

EMAIL_RE = re.compile(r'^[^@\s]+@[^@\s]+\.[^@\s]+$')
PASSWORD_MIN = 8
# Contraseña que traía el seed antiguo: se avisa para que se cambie
PASSWORD_ANTIGUA_ADMIN = 'Admin2024!'


def url_segura(destino):
    """Solo permite redirecciones a rutas internas ("/algo"), nunca a otros dominios."""
    if not destino or '\\' in destino:
        return None
    p = urlparse(destino)
    if p.scheme or p.netloc or not destino.startswith('/') or destino.startswith('//'):
        return None
    return destino


def _destino_por_rol(user):
    if user.rol == 'admin':
        return url_for('admin.dashboard')
    if user.rol == 'proveedor':
        return url_for('ofertas.mis_ofertas')
    if user.perfil_profesional:
        return url_for('servicios.panel_profesional')
    return url_for('solicitudes.mis_solicitudes')


def validar_password(pw, pw2):
    if len(pw) < PASSWORD_MIN:
        return f'La contraseña debe tener al menos {PASSWORD_MIN} caracteres'
    if pw2 is not None and pw != pw2:
        return 'Las contraseñas no coinciden'
    return None


@auth_bp.route('/login', methods=['GET', 'POST'])
def login():
    if current_user.is_authenticated:
        return redirect(_destino_por_rol(current_user))
    if request.method == 'POST':
        email = request.form.get('email', '').lower().strip()
        pw    = request.form.get('password', '')
        # Fuerza bruta: 5 fallos por cuenta o 20 por IP en 15 minutos bloquean un rato
        k_email, k_ip = f'login:{email}', f'login-ip:{request.remote_addr}'
        espera = _limitar() and max(limites.bloqueado(k_email, LOGIN_MAX_CUENTA, LOGIN_VENTANA),
                                    limites.bloqueado(k_ip, LOGIN_MAX_IP, LOGIN_VENTANA))
        if espera:
            flash(f'Demasiados intentos fallidos. Espera {limites.en_minutos(espera)} y vuelve a intentarlo.', 'danger')
            return render_template('auth/login.html'), 429
        user  = Usuario.query.filter_by(email=email, activo=True).first()
        if user and user.password_hash and user.check_password(pw):
            limites.olvidar(k_email)
            recordar = bool(request.form.get('recordar', '1'))
            if user.totp_activo:
                # Contraseña correcta, pero falta el segundo factor: todavía no se inicia la sesión
                session['2fa'] = {'uid': user.id, 'v': user.sesion_version or 0, 'r': recordar,
                                  'next': url_segura(request.args.get('next')), 't': int(time.time())}
                return redirect(url_for('auth.segundo_factor'))
            login_user(user, remember=recordar)
            if user.rol == 'admin' and pw == PASSWORD_ANTIGUA_ADMIN:
                flash('⚠️ Estás usando la contraseña por defecto. Cámbiala ahora.', 'warning')
                return redirect(url_for('auth.cambiar_password'))
            return redirect(url_segura(request.args.get('next')) or _destino_por_rol(user))
        limites.registrar(k_email, LOGIN_VENTANA)
        limites.registrar(k_ip, LOGIN_VENTANA)
        flash('Correo o contraseña incorrectos', 'danger')
    return render_template('auth/login.html')


@auth_bp.route('/registro', methods=['GET', 'POST'])
def registro():
    provincias = Provincia.query.order_by(Provincia.nombre).all()
    if request.method == 'POST':
        k_reg = f'registro-ip:{request.remote_addr}'
        if _limitar() and limites.bloqueado(k_reg, REGISTRO_MAX_IP, REGISTRO_VENTANA):
            flash('Se crearon demasiadas cuentas desde esta conexión. Inténtalo más tarde.', 'danger')
            return redirect(url_for('auth.registro'))
        f = request.form
        rol      = f.get('rol', 'cliente')
        # "Profesional" es una cuenta normal que después completa su perfil (especialidades y documentos)
        es_profesional = rol == 'profesional'
        if es_profesional:
            rol = 'cliente'
        nombre   = f.get('nombre', '').strip()
        email    = f.get('email', '').lower().strip()
        telefono = f.get('telefono', '').strip()
        pw       = f.get('password', '')
        pw2      = f.get('password2')
        prov_id  = f.get('provincia_id', type=int)
        empresa  = f.get('empresa', '').strip()
        whatsapp = f.get('whatsapp', '').strip() or telefono

        errores = []
        if rol not in ROLES_REGISTRO:          # nunca se puede crear un admin desde aquí
            errores.append('Tipo de cuenta no válido')
        if not nombre or len(nombre) > 120:
            errores.append('El nombre es obligatorio')
        if not EMAIL_RE.match(email) or len(email) > 150:
            errores.append('Correo electrónico no válido')
        if len(re.sub(r'\D', '', telefono)) < 10:
            errores.append('Teléfono no válido (incluye el código de área, ej: 809-555-0000)')
        error_pw = validar_password(pw, pw2)
        if error_pw:
            errores.append(error_pw)
        if prov_id and not db.session.get(Provincia, prov_id):
            prov_id = None
        especialidad_ids = f.getlist('especialidades', type=int)
        if es_profesional and not especialidad_ids:
            errores.append('Elige tu profesión u oficio')
        if not errores and Usuario.query.filter_by(email=email).first():
            errores.append('Este correo ya está registrado')

        if errores:
            for e in errores:
                flash(e, 'danger')
            return render_template('auth/registro.html', provincias=provincias, form=f,
                                   especialidades=_especialidades(), elegidas=especialidad_ids,
                                   invitado_por=_invitado_por(f.get('ref'))), 400

        user = Usuario(
            nombre=nombre, email=email, telefono=telefono,
            rol=rol, provincia_id=prov_id,
            empresa=empresa[:150] if rol == 'proveedor' else None,
            whatsapp=whatsapp[:20],
            activo=True,
            verificado=(rol == 'cliente'),   # los proveedores los verifica el broker
        )
        user.set_password(pw)
        db.session.add(user)
        from services.referidos import asignar_patrocinador, asegurar_codigo
        if asignar_patrocinador(user, f.get('ref') or session.get('ref')):
            from services.promo import ref_valida
            user.plantilla_ref = ref_valida(f.get('p') or session.get('ref_p'))
        asegurar_codigo(user)
        if es_profesional:
            from services.servicios import crear_perfil_inicial, ErrorServicio
            db.session.flush()
            try:
                crear_perfil_inicial(user, especialidad_ids, prov_id)
            except ErrorServicio as e:
                db.session.rollback()
                flash(str(e), 'danger')
                return render_template('auth/registro.html', provincias=provincias, form=f,
                                       especialidades=_especialidades(), elegidas=[],
                                       invitado_por=_invitado_por(f.get('ref'))), 400
        db.session.commit()
        from services import promo as promo_svc
        vino_por_servicios = promo_svc.categoria_de(f.get('p') or session.get('ref_p')) == promo_svc.DESTINO_SERVICIOS
        session.pop('ref', None)
        session.pop('ref_p', None)
        limites.registrar(k_reg, REGISTRO_VENTANA)
        login_user(user, remember=True)
        flash(f'¡Bienvenido, {nombre}!', 'success')
        if rol == 'proveedor':
            from services.avisos import registrar
            registrar('proveedor', '🏪', 'Nuevo proveedor por verificar', f'{empresa or nombre} · {telefono}',
                      '/admin/proveedores')
            flash('Tu cuenta de proveedor está pendiente de verificación por el equipo de BuscatodoRD.', 'info')
            return redirect(url_for('ofertas.mis_ofertas'))
        if es_profesional:
            flash('Último paso: sube tu cédula y tu certificado de no antecedentes para verificarte.', 'info')
            return redirect(url_for('servicios.registro_profesional'))
        if vino_por_servicios:                 # entró por una imagen o frase de Servicios del kit
            return redirect(url_for('servicios.solicitar'))
        return redirect(url_for('solicitudes.nueva'))
    return render_template('auth/registro.html', provincias=provincias, form={},
                           especialidades=_especialidades(), elegidas=[],
                           invitado_por=_invitado_por(request.args.get('ref') or session.get('ref')))


def _especialidades():
    from services.servicios import especialidades_activas
    return especialidades_activas()


def _invitado_por(codigo):
    """(código, 'Ana P.') de quien invita, o None."""
    from services.referidos import resolver_codigo, nombre_privado
    u = resolver_codigo(codigo)
    return (u.codigo_referido, nombre_privado(u)) if u else None


@auth_bp.route('/cambiar-password', methods=['GET', 'POST'])
@login_required
def cambiar_password():
    if request.method == 'POST':
        actual = request.form.get('actual', '')
        nueva  = request.form.get('password', '')
        nueva2 = request.form.get('password2', '')
        if not current_user.check_password(actual):
            flash('La contraseña actual no es correcta', 'danger')
        elif nueva == actual:
            flash('La nueva contraseña debe ser distinta de la actual', 'danger')
        else:
            error = validar_password(nueva, nueva2)
            if error:
                flash(error, 'danger')
            else:
                current_user.set_password(nueva)
                seguridad.cerrar_otras_sesiones(current_user)
                db.session.commit()
                login_user(current_user._get_current_object(), remember=True)   # este navegador sigue dentro
                flash('✅ Contraseña actualizada. Se cerró la sesión en tus otros dispositivos.', 'success')
                return redirect(_destino_por_rol(current_user))
    return render_template('auth/cambiar_password.html')


# ── Recuperar contraseña (código por WhatsApp) ────────────────────────────────

RECUPERAR_VENTANA = 60 * 60
RECUPERAR_MAX_IP = 10        # pedidos de código por conexión y hora
RECUPERAR_MAX_CUENTA = 3     # códigos por cuenta y hora (cada uno es un WhatsApp)


@auth_bp.route('/recuperar', methods=['GET', 'POST'])
def recuperar():
    if current_user.is_authenticated:
        return redirect(url_for('auth.cambiar_password'))
    if request.method == 'POST':
        identificador = request.form.get('identificador', '').strip()[:150]
        k_ip = f'recuperar-ip:{request.remote_addr}'
        if _limitar() and limites.bloqueado(k_ip, RECUPERAR_MAX_IP, RECUPERAR_VENTANA):
            flash('Demasiadas solicitudes desde esta conexión. Inténtalo más tarde.', 'danger')
            return render_template('auth/recuperar.html', identificador=identificador), 429
        limites.registrar(k_ip, RECUPERAR_VENTANA)
        usuario = seguridad.buscar_cuenta(identificador)
        if usuario and usuario.activo and seguridad.numero_whatsapp(usuario):
            k_cuenta = f'recuperar:{usuario.id}'
            if not (_limitar() and limites.bloqueado(k_cuenta, RECUPERAR_MAX_CUENTA, RECUPERAR_VENTANA)):
                limites.registrar(k_cuenta, RECUPERAR_VENTANA)
                codigo = seguridad.iniciar_recuperacion(usuario)
                db.session.commit()
                from services.tareas import en_segundo_plano
                en_segundo_plano(seguridad.enviar_codigo, usuario.id, codigo)
        # Siempre la misma respuesta: no se revela si la cuenta existe
        session['recuperar_id'] = identificador
        flash('Si los datos corresponden a una cuenta, te enviamos un código por WhatsApp. Vence en '
              f'{seguridad.MINUTOS_CODIGO} minutos.', 'info')
        return redirect(url_for('auth.recuperar_codigo'))
    return render_template('auth/recuperar.html', identificador='')


@auth_bp.route('/recuperar/codigo', methods=['GET', 'POST'])
def recuperar_codigo():
    if current_user.is_authenticated:
        return redirect(url_for('auth.cambiar_password'))
    identificador = request.form.get('identificador') or session.get('recuperar_id', '')
    if request.method == 'POST':
        usuario = seguridad.buscar_cuenta(identificador)
        nueva, nueva2 = request.form.get('password', ''), request.form.get('password2', '')
        try:
            if nueva != nueva2:
                raise seguridad.ErrorSeguridad('Las contraseñas no coinciden')
            if not usuario:
                raise seguridad.ErrorSeguridad('El código venció o no es válido. Pide uno nuevo.')
            seguridad.completar_recuperacion(usuario, request.form.get('codigo', ''), nueva)
            db.session.commit()
        except seguridad.ErrorSeguridad as e:
            db.session.commit()          # guarda el intento fallido
            flash(str(e), 'danger')
            return render_template('auth/recuperar_codigo.html', identificador=identificador), 400
        session.pop('recuperar_id', None)
        limites.olvidar(f'login:{usuario.email}')
        flash('✅ Contraseña cambiada. Ya puedes iniciar sesión (se cerraron las sesiones anteriores).', 'success')
        return redirect(url_for('auth.login'))
    return render_template('auth/recuperar_codigo.html', identificador=identificador)


# ── Segundo factor ────────────────────────────────────────────────────────────

SEGUNDO_FACTOR_SEGUNDOS = 5 * 60     # tiempo para escribir el código después de la contraseña


@auth_bp.route('/2fa/verificar', methods=['GET', 'POST'])
def segundo_factor():
    pendiente = session.get('2fa')
    if not pendiente or time.time() - pendiente.get('t', 0) > SEGUNDO_FACTOR_SEGUNDOS:
        session.pop('2fa', None)
        flash('Vuelve a iniciar sesión.', 'info')
        return redirect(url_for('auth.login'))
    usuario = db.session.get(Usuario, pendiente['uid'])
    if not usuario or not usuario.activo or (usuario.sesion_version or 0) != pendiente['v']:
        session.pop('2fa', None)
        return redirect(url_for('auth.login'))
    if request.method == 'POST':
        clave = f'2fa:{usuario.id}'
        if _limitar() and limites.bloqueado(clave, LOGIN_MAX_CUENTA, LOGIN_VENTANA):
            session.pop('2fa', None)
            flash('Demasiados códigos incorrectos. Espera unos minutos e inicia sesión de nuevo.', 'danger')
            return redirect(url_for('auth.login'))
        if seguridad.verificar_segundo_factor(usuario, request.form.get('codigo', '')):
            db.session.commit()          # por si se gastó un código de respaldo
            limites.olvidar(clave)
            session.pop('2fa', None)
            login_user(usuario, remember=pendiente.get('r', True))
            if seguridad.codigos_respaldo_restantes(usuario) <= 2:
                flash('⚠️ Te quedan pocos códigos de respaldo. Genera nuevos en Seguridad de la cuenta.', 'warning')
            return redirect(pendiente.get('next') or _destino_por_rol(usuario))
        limites.registrar(clave, LOGIN_VENTANA)
        flash('Código incorrecto', 'danger')
    return render_template('auth/segundo_factor.html')


@auth_bp.route('/seguridad', methods=['GET', 'POST'])
@login_required
def seguridad_cuenta():
    """Activar / desactivar el segundo factor y regenerar los códigos de respaldo."""
    codigos = None
    if request.method == 'POST':
        accion = request.form.get('accion')
        codigo = request.form.get('codigo', '')
        try:
            if accion == 'activar':
                secreto = session.get('totp_nuevo')
                if not secreto:
                    raise seguridad.ErrorSeguridad('Vuelve a cargar la página e inténtalo de nuevo')
                codigos = seguridad.activar_totp(current_user, secreto, codigo)
                session.pop('totp_nuevo', None)
                flash('✅ Segundo factor activado. Guarda tus códigos de respaldo.', 'success')
            elif accion in ('desactivar', 'respaldo'):
                if not seguridad.verificar_segundo_factor(current_user, codigo):
                    raise seguridad.ErrorSeguridad('Código incorrecto')
                if accion == 'desactivar':
                    seguridad.desactivar_totp(current_user)
                    flash('Segundo factor desactivado.', 'info')
                else:
                    codigos = seguridad.nuevos_codigos_respaldo(current_user)
                    flash('✅ Nuevos códigos de respaldo generados (los anteriores ya no sirven).', 'success')
            db.session.commit()
        except seguridad.ErrorSeguridad as e:
            db.session.rollback()
            flash(str(e), 'danger')
    qr = secreto = None
    if not current_user.totp_activo:
        secreto = session.get('totp_nuevo') or seguridad.generar_secreto()
        session['totp_nuevo'] = secreto
        from services.promo import qr_png
        qr = 'data:image/png;base64,' + base64.b64encode(
            qr_png(seguridad.uri_totp(secreto, current_user.email), tamano_modulo=6)).decode()
    return render_template('auth/seguridad.html', qr=qr, secreto=secreto, codigos=codigos,
                           restantes=seguridad.codigos_respaldo_restantes(current_user))


@auth_bp.route('/logout')
@login_required
def logout():
    # Limpia todo (mensajes pendientes, token CSRF...): el siguiente que use el navegador empieza de cero.
    # Importante: limpiar ANTES de logout_user(), que deja en la sesión la orden de borrar la cookie
    # "recordarme"; si se limpia después, la cookie sobrevive y la sesión se vuelve a abrir sola.
    session.clear()
    logout_user()
    return redirect(url_for('main.index'))
