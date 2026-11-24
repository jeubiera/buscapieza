"""
Kit de promoción del programa de referidos (como el kit de clientes_app de AmbarERP).

- Enlace de invitación con seguimiento: /auth/registro?ref=CODIGO&p=<plantilla>
  (p = f12 para la frase 12, i3 para la imagen 3, qr para el QR) → se guarda en usuarios.plantilla_ref
- Frases con marcadores {link}, {nombre} y {codigo}
- QR generado en el servidor (PNG), que también se incrusta en las imágenes del kit
"""
import io
import re

from flask import current_app, url_for

from extensions import db
from models import PromoPlantilla, Usuario

REF_VALIDA = re.compile(r'^[a-z0-9_-]{1,30}$')

CATEGORIAS = {
    'ganancias': '💰 Gana recomendando',
    'buscar': '🔍 Encuentra lo que buscas',
    'vender': '🏷️ Vende lo que no usas',
    'servicios': '🔧 Servicios con garantía',
    'profesionales': '👷 Profesionales: consigue clientes',
    'general': '✨ General',
}

# Adónde lleva el enlace corto según la categoría del material (ver blueprints/referidos.corto)
DESTINO_PROFESIONAL = 'profesionales'     # registro con "Soy Profesional" ya marcado
DESTINO_SERVICIOS = 'servicios'           # tras registrarse va a pedir un servicio

FRASES_INICIALES = [
    ('ganancias', 'Estoy ganando dinero recomendando BuscatodoRD 💰 Regístrate gratis con mi enlace y empieza tú también: {link}'),
    ('ganancias', 'Cada vez que alguien que invito compra en BuscatodoRD, yo gano. Únete con mi código {codigo}: {link}'),
    ('ganancias', '¿Quieres un ingreso extra sin tener que vender nada? Recomienda BuscatodoRD y gana por las compras de tu gente 👉 {link}'),
    ('buscar', '¿Buscas una pieza, un repuesto o algo difícil de conseguir? Publícalo en BuscatodoRD y te lo consiguen en toda la RD 🔍 {link}'),
    ('buscar', 'Deja de dar vueltas buscando. En BuscatodoRD publicas lo que necesitas y te llegan las ofertas 🙌 {link}'),
    ('buscar', 'Compra seguro: BuscatodoRD verifica el artículo y coordina el pago y la entrega. Mira lo que hay a la venta: {link}'),
    ('vender', '¿Tienes cosas que ya no usas? En BuscatodoRD las publicas gratis y ellos te las venden 🏷️ {link}'),
    ('vender', 'Vende tu nevera, tu celular o tus repuestos sin regatear con desconocidos. BuscatodoRD lo hace por ti: {link}'),
] + [
    ('servicios', '¿Se te dañó la luz, una tubería o necesitas una remodelación? En BuscatodoRD te recomendamos un profesional verificado y respondemos por el trabajo 🔧 {link}'),
    ('servicios', 'Electricistas, plomeros, maestros constructores, ingenieros y arquitectos verificados. Pides el servicio, te cotizan y pagas seguro por BuscatodoRD 🛡️ {link}'),
    ('servicios', 'Ahorra en materiales: en BuscatodoRD puedes pedir que ellos los compren a mejor precio para tu obra 🧱 Regístrate gratis: {link}'),
    ('profesionales', '¿Eres electricista, plomero o constructor? Regístrate gratis en BuscatodoRD y recibe clientes de tu zona sin salir a buscarlos 👷 {link}'),
    ('profesionales', 'Profesional: en BuscatodoRD cobras lo que cotizas, tu perfil sale verificado y el pago es seguro. Únete gratis 💪 {link}'),
    ('profesionales', 'Ingenieros y arquitectos: muestren su experiencia y consigan proyectos nuevos con BuscatodoRD. Registro gratis 📐 {link}'),
]

# Material de Servicios: se agrega también a las instalaciones que ya tenían el kit (ver sembrar)
SERVICIOS_DESDE = 8

IMAGENES_INICIALES = [
    ('ganancias', 'Recomienda y gana', 'Gana por cada compra de las personas que invites', '💰', '#0B5CAD', '#001838'),
    ('buscar', '¿No lo encuentras?', 'Publícalo gratis y te lo conseguimos en toda la RD', '🔍', '#D7141A', '#7A0B0F'),
    ('vender', 'Vende lo que ya no usas', 'Publica gratis: nosotros lo vendemos por ti', '🏷️', '#F59E0B', '#B45309'),
    ('buscar', 'Compra seguro', 'Artículos verificados, pago y entrega coordinados', '🛡️', '#10B981', '#065F46'),
] + [
    # Un subtítulo con "|" se dibuja como lista de ventajas con ✓ (sin emoji, para que quepa)
    ('servicios', '¿Necesitas un técnico de confianza?', 'Electricistas, plomeros y constructores verificados por BuscatodoRD', '🔧', '#0EA5E9', '#075985'),
    ('servicios', 'Regístrate gratis y contrata seguro', 'Profesionales verificados|Cotización sin compromiso|Garantía en el trabajo|Pago seguro por la plataforma', '✅', '#D7141A', '#7A0B0F'),
    ('servicios', 'Trabajos con garantía', 'Paga por BuscatodoRD y respondemos por el trabajo del profesional', '🛡️', '#10B981', '#065F46'),
    ('servicios', 'Materiales a mejor precio', 'Si quieres, nosotros los compramos por ti para tu obra', '🧱', '#F59E0B', '#B45309'),
    ('profesionales', '¿Eres electricista, plomero o constructor?', 'Regístrate gratis y recibe clientes de tu zona', '👷', '#0B5CAD', '#001838'),
    ('profesionales', 'Más clientes para tu oficio', 'Registro gratis|Clientes de tu zona sin salir a buscar|Cobras lo que cotizas|Perfil verificado que da confianza', '💪', '#7C3AED', '#4C1D95'),
    ('profesionales', 'Ingenieros y arquitectos', 'Muestra tu experiencia y consigue proyectos nuevos', '📐', '#334155', '#0F172A'),
]
IMAGENES_SERVICIOS_DESDE = 4


def ref_valida(valor):
    valor = (valor or '').strip().lower()[:30]
    return valor if REF_VALIDA.match(valor) else None


def enlace(usuario: Usuario, ref=None) -> str:
    """Enlace corto de invitación: https://buscatodo.com.do/r/CODIGO[/material] (lleva al registro con ?ref=).
    Corto para que se pueda escribir a mano, leer en las imágenes del kit y dé un QR más fácil de escanear."""
    from services.referidos import asegurar_codigo
    base = current_app.config.get('APP_URL', '').rstrip('/')
    url = f"{base}{url_for('referidos.corto', codigo=asegurar_codigo(usuario))}"
    ref = ref_valida(ref)
    return f'{url}/{ref}' if ref else url


def personalizar(texto: str, usuario: Usuario, ref=None) -> str:
    from services.referidos import asegurar_codigo
    nombre = (usuario.nombre or '').split()[0] if usuario.nombre else ''
    return (texto.replace('{link}', enlace(usuario, ref))
                 .replace('{nombre}', nombre)
                 .replace('{codigo}', asegurar_codigo(usuario)))


def qr_png(texto: str, tamano_modulo: int = 10, borde: int = 2) -> bytes:
    import qrcode
    from qrcode.image.pure import PyPNGImage
    img = qrcode.make(texto, image_factory=PyPNGImage, box_size=tamano_modulo, border=borde,
                      error_correction=qrcode.constants.ERROR_CORRECT_M)
    buf = io.BytesIO()
    img.save(buf)
    return buf.getvalue()


def activas(tipo: str):
    return (PromoPlantilla.query.filter_by(tipo=tipo, activa=True)
            .order_by(PromoPlantilla.orden, PromoPlantilla.id).all())


def estadisticas() -> dict:
    """{ref: nº de personas que se registraron con ese material}"""
    from sqlalchemy import func
    return dict(db.session.query(Usuario.plantilla_ref, func.count(Usuario.id))
                .filter(Usuario.plantilla_ref.isnot(None)).group_by(Usuario.plantilla_ref).all())


MARCA_SERVICIOS = 'PROMO_KIT_SERVICIOS'


def sembrar():
    """Material inicial del kit. El de Servicios se agrega una sola vez también donde el kit ya existía
    (queda una marca en configuracion para no volver a crearlo si el admin lo borra)."""
    from models import Configuracion
    vacio = not PromoPlantilla.query.first()
    marcado = Configuracion.query.filter_by(clave=MARCA_SERVICIOS).first() is not None
    if not vacio and marcado:
        return
    frases, imagenes = FRASES_INICIALES, IMAGENES_INICIALES
    if not vacio:
        frases, imagenes = frases[SERVICIOS_DESDE:], imagenes[IMAGENES_SERVICIOS_DESDE:]
    base = PromoPlantilla.query.count()
    for i, (cat, texto) in enumerate(frases):
        db.session.add(PromoPlantilla(tipo='frase', categoria=cat, texto=texto, orden=base + i, activa=True,
                                      con_qr=False))
    for i, (cat, titulo, sub, emoji, c1, c2) in enumerate(imagenes):
        texto = ('Regístrate gratis como profesional en BuscatodoRD con mi enlace: {link}' if cat == DESTINO_PROFESIONAL
                 else 'Pide tu servicio con garantía en BuscatodoRD con mi enlace: {link}' if cat == DESTINO_SERVICIOS
                 else 'Únete a BuscatodoRD con mi enlace: {link}')
        db.session.add(PromoPlantilla(tipo='imagen', categoria=cat, texto=texto,
                                      titulo=titulo, subtitulo=sub, emoji=emoji, color_ini=c1, color_fin=c2,
                                      orden=base + i, activa=True, con_qr=True))
    if not marcado:
        db.session.add(Configuracion(clave=MARCA_SERVICIOS, valor='1'))
    db.session.flush()


def categoria_de(ref):
    """Categoría del material que trajo a la persona (f12 / i3), o None."""
    ref = ref_valida(ref)
    if not ref or ref[0] not in 'fi' or not ref[1:].isdigit():
        return None
    p = db.session.get(PromoPlantilla, int(ref[1:]))
    return p.categoria if p and p.tipo == ('frase' if ref[0] == 'f' else 'imagen') else None
