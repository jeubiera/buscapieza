"""
Seguridad de las cuentas:
- Recuperar la contraseña con un código de 6 dígitos enviado por WhatsApp (vence en 15 minutos, 5 intentos).
- Cambiar o recuperar la contraseña cierra las demás sesiones (Usuario.sesion_version, ver Usuario.get_id).
- Segundo factor (TOTP, el estándar de Google Authenticator / Microsoft Authenticator / Authy) con códigos
  de respaldo de un solo uso. El secreto se guarda cifrado con la SECRET_KEY.
"""
import base64
import hashlib
import hmac
import re
import secrets
import struct
import time
from datetime import timedelta
from urllib.parse import quote

from flask import current_app
from werkzeug.security import generate_password_hash, check_password_hash

from extensions import db
from models import Usuario, ahora_utc

MINUTOS_CODIGO = 15
MAX_INTENTOS_CODIGO = 5
PERIODO_TOTP = 30
CODIGOS_RESPALDO = 8


class ErrorSeguridad(Exception):
    pass


def _digitos(texto) -> str:
    return re.sub(r'\D', '', texto or '')


# ── Sesiones ──────────────────────────────────────────────────────────────────────────────────────

def cerrar_otras_sesiones(usuario: Usuario):
    """Invalida todas las sesiones y cookies "recordarme" del usuario (también la actual: hay que volver a
    llamar a login_user para seguir dentro en este navegador)."""
    usuario.sesion_version = (usuario.sesion_version or 0) + 1


# ── Recuperar contraseña ──────────────────────────────────────────────────────────────────────────

def buscar_cuenta(identificador: str):
    """Por correo, o por teléfono / WhatsApp (se comparan los últimos 10 dígitos)."""
    identificador = (identificador or '').strip()
    if '@' in identificador:
        return Usuario.query.filter_by(email=identificador.lower()).first()
    digitos = _digitos(identificador)[-10:]
    if len(digitos) < 10:
        return None
    # Los números se guardan con guiones o espacios: se filtra por los 4 últimos dígitos (siempre van juntos)
    # y se compara el número completo ya normalizado
    for u in Usuario.query.filter(db.or_(Usuario.telefono.contains(digitos[-4:]),
                                         Usuario.whatsapp.contains(digitos[-4:]))).limit(500):
        if digitos in (_digitos(u.telefono)[-10:], _digitos(u.whatsapp)[-10:]):
            return u
    return None


def numero_whatsapp(usuario: Usuario):
    return usuario.whatsapp or usuario.telefono


def iniciar_recuperacion(usuario: Usuario) -> str:
    """Genera el código (se guarda solo su hash) y lo devuelve para enviarlo por WhatsApp."""
    codigo = f'{secrets.randbelow(10 ** 6):06d}'
    usuario.reset_hash = generate_password_hash(codigo)
    usuario.reset_expira = ahora_utc() + timedelta(minutes=MINUTOS_CODIGO)
    usuario.reset_intentos = 0
    return codigo


def enviar_codigo(usuario_id: int, codigo: str):
    """En segundo plano: WhatsApp con el código."""
    from services.whatsapp_svc import _enviar
    u = db.session.get(Usuario, usuario_id)
    if not u or not numero_whatsapp(u):
        return
    marca = current_app.config.get('BROKER_NOMBRE', 'BuscatodoRD')
    try:
        _enviar(numero_whatsapp(u), f'🔐 *{marca}* — Tu código para cambiar la contraseña es: *{codigo}*\n'
                                    f'Vence en {MINUTOS_CODIGO} minutos. Si no lo pediste, ignora este mensaje '
                                    f'y nadie podrá entrar a tu cuenta.')
    except Exception as e:
        current_app.logger.error(f'No se pudo enviar el código de recuperación a {usuario_id}: {e}')


def completar_recuperacion(usuario: Usuario, codigo: str, nueva: str):
    from blueprints.auth import validar_password
    if not usuario or not usuario.reset_hash or not usuario.reset_expira or usuario.reset_expira < ahora_utc():
        raise ErrorSeguridad('El código venció o no es válido. Pide uno nuevo.')
    if (usuario.reset_intentos or 0) >= MAX_INTENTOS_CODIGO:
        raise ErrorSeguridad('Demasiados intentos con este código. Pide uno nuevo.')
    if not check_password_hash(usuario.reset_hash, _digitos(codigo)):
        usuario.reset_intentos = (usuario.reset_intentos or 0) + 1
        raise ErrorSeguridad('El código no es correcto.')
    error = validar_password(nueva, None)
    if error:
        raise ErrorSeguridad(error)
    usuario.set_password(nueva)
    usuario.reset_hash = usuario.reset_expira = None
    usuario.reset_intentos = 0
    cerrar_otras_sesiones(usuario)


# ── Segundo factor (TOTP, RFC 6238) ───────────────────────────────────────────────────────────────

def generar_secreto() -> str:
    return base64.b32encode(secrets.token_bytes(20)).decode().rstrip('=')


def _codigo_totp(secreto: str, contador: int) -> str:
    clave = base64.b32decode(secreto + '=' * (-len(secreto) % 8), casefold=True)
    resumen = hmac.new(clave, struct.pack('>Q', contador), hashlib.sha1).digest()
    inicio = resumen[-1] & 0x0F
    numero = struct.unpack('>I', resumen[inicio:inicio + 4])[0] & 0x7FFFFFFF
    return f'{numero % 10 ** 6:06d}'


def totp_valido(secreto: str, codigo: str, ahora: float = None, ventana: int = 1) -> bool:
    """Acepta el código actual y el de ±30 s (relojes un poco desfasados)."""
    codigo = _digitos(codigo)
    if len(codigo) != 6 or not secreto:
        return False
    contador = int((ahora or time.time()) // PERIODO_TOTP)
    return any(hmac.compare_digest(_codigo_totp(secreto, contador + d), codigo) for d in range(-ventana, ventana + 1))


def uri_totp(secreto: str, cuenta: str) -> str:
    emisor = current_app.config.get('BROKER_NOMBRE', 'BuscatodoRD')
    return (f'otpauth://totp/{quote(emisor)}:{quote(cuenta)}?secret={secreto}&issuer={quote(emisor)}'
            f'&digits=6&period={PERIODO_TOTP}')


def _secreto(usuario: Usuario) -> str:
    from services.config_svc import descifrar
    return descifrar(usuario.totp_secreto or '')


def activar_totp(usuario: Usuario, secreto: str, codigo: str) -> list:
    """Si el código es correcto, activa el segundo factor y devuelve los códigos de respaldo (se muestran una vez)."""
    from services.config_svc import cifrar
    if not totp_valido(secreto, codigo):
        raise ErrorSeguridad('El código no coincide. Revisa que la hora del celular esté bien y prueba de nuevo.')
    usuario.totp_secreto = cifrar(secreto)
    usuario.totp_activo = True
    return nuevos_codigos_respaldo(usuario)


def nuevos_codigos_respaldo(usuario: Usuario) -> list:
    codigos = [f'{secrets.token_hex(2)}-{secrets.token_hex(2)}'.upper() for _ in range(CODIGOS_RESPALDO)]
    usuario.totp_respaldo = ','.join(generate_password_hash(c.replace('-', '')) for c in codigos)
    return codigos


def verificar_segundo_factor(usuario: Usuario, codigo: str) -> bool:
    """Código de la app, o uno de respaldo (que se gasta)."""
    if not usuario.totp_activo:
        return True
    if totp_valido(_secreto(usuario), codigo):
        return True
    limpio = re.sub(r'[^0-9A-Fa-f]', '', codigo or '').upper()
    if len(limpio) != 8:
        return False
    hashes = [h for h in (usuario.totp_respaldo or '').split(',') if h]
    for h in hashes:
        if check_password_hash(h, limpio):
            hashes.remove(h)
            usuario.totp_respaldo = ','.join(hashes)
            return True
    return False


def codigos_respaldo_restantes(usuario: Usuario) -> int:
    return len([h for h in (usuario.totp_respaldo or '').split(',') if h])


def desactivar_totp(usuario: Usuario):
    usuario.totp_activo = False
    usuario.totp_secreto = usuario.totp_respaldo = None
