"""
Validación de imágenes subidas por usuarios.
Lo que manda es la firma real del archivo (magic bytes), no el nombre: así no se puede subir otra cosa
renombrada como .jpg, y a la vez se aceptan imágenes con nombres raros (.jfif, .jpe, sin extensión...).
"""
ALLOWED = {'png', 'jpg', 'jpeg', 'jpe', 'jfif', 'webp', 'gif', 'avif'}

# Marcas "ftyp" de contenedores ISO (bytes 8-12): AVIF se ve en los navegadores; HEIC (iPhone) no
_FTYP_AVIF = {b'avif', b'avis'}
_FTYP_HEIC = {b'heic', b'heix', b'hevc', b'hevx', b'heim', b'heis', b'mif1', b'msf1'}


def extension_permitida(filename: str) -> bool:
    return bool(filename) and '.' in filename and filename.rsplit('.', 1)[1].lower() in ALLOWED


def _tipo_por_firma(cabecera: bytes):
    if cabecera.startswith(b'\x89PNG\r\n\x1a\n'):
        return 'png'
    if cabecera.startswith(b'\xff\xd8\xff'):
        return 'jpg'
    if cabecera[:6] in (b'GIF87a', b'GIF89a'):
        return 'gif'
    if cabecera[:4] == b'RIFF' and cabecera[8:12] == b'WEBP':
        return 'webp'
    if cabecera[4:8] == b'ftyp':
        marca = cabecera[8:12]
        if marca in _FTYP_AVIF:
            return 'avif'
        if marca in _FTYP_HEIC:
            return 'heic'
    return None


def _firma_de_imagen(cabecera: bytes) -> bool:
    return _tipo_por_firma(cabecera) not in (None, 'heic')


def _leer_cabecera(file_storage, n=16) -> bytes:
    stream = file_storage.stream
    pos = stream.tell()
    cabecera = stream.read(n)
    stream.seek(pos)
    return cabecera


def tipo_imagen(file_storage):
    """'jpg' | 'png' | 'gif' | 'webp' | 'avif' según el contenido real, o None si no es una imagen web."""
    if not file_storage or not file_storage.filename:
        return None
    tipo = _tipo_por_firma(_leer_cabecera(file_storage))
    return None if tipo == 'heic' else tipo


def es_imagen_valida(file_storage) -> bool:
    """True si el contenido es una imagen que los navegadores muestran (el nombre del archivo no importa)."""
    return tipo_imagen(file_storage) is not None


def motivo_rechazo(file_storage) -> str:
    """Explicación para el usuario de por qué no se aceptó el archivo."""
    nombre = (file_storage.filename or 'archivo') if file_storage else 'archivo'
    cabecera = _leer_cabecera(file_storage) if file_storage else b''
    if not cabecera:
        return f'"{nombre}" está vacío o no se pudo leer'
    if _tipo_por_firma(cabecera) == 'heic':
        return (f'"{nombre}" es una foto HEIC de iPhone, que los navegadores no muestran. '
                'En el iPhone: Ajustes → Cámara → Formatos → "Más compatible", o compártela como JPG')
    return f'"{nombre}" no es una imagen JPG, PNG, WEBP, GIF ni AVIF'


def es_comprobante_valido(file_storage) -> bool:
    """Comprobante de pago: imagen válida o PDF real (firma %PDF)."""
    if not file_storage or not file_storage.filename:
        return False
    if es_imagen_valida(file_storage):
        return True
    if not file_storage.filename.lower().endswith('.pdf'):
        return False
    return _leer_cabecera(file_storage, 5) == b'%PDF-'
