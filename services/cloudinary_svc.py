"""
Servicio de subida de imágenes.
- Si Cloudinary está configurado → sube a la nube
- Si no → guarda localmente en static/uploads/
"""
import os, time, uuid
from flask import current_app

AVISO_CADA_SEGUNDOS = 600
_ultimo_aviso = {}     # mensaje de error -> cuándo se avisó (para no llenar la campanita)


def usa_cloudinary() -> bool:
    cfg = current_app.config
    return bool(cfg.get('CLOUDINARY_CLOUD_NAME') and cfg.get('CLOUDINARY_API_KEY') and cfg.get('CLOUDINARY_API_SECRET'))


def subir_imagen(file_obj, carpeta='buscapieza'):
    """
    Recibe un FileStorage de Flask (ya validado con services.archivos.es_imagen_valida).
    Retorna (url, public_id). Si falla, avisa al admin en la campanita con el motivo y relanza el error.
    """
    destino = 'Cloudinary' if usa_cloudinary() else 'el disco del servidor (static/uploads)'
    try:
        return _subir_cloudinary(file_obj, carpeta) if usa_cloudinary() else _subir_local(file_obj)
    except Exception as e:
        _avisar_fallo(destino, e)
        raise


def _avisar_fallo(destino, error):
    detalle = f'{type(error).__name__}: {error}'[:250]
    ahora = time.monotonic()
    if ahora - _ultimo_aviso.get(detalle, -AVISO_CADA_SEGUNDOS) < AVISO_CADA_SEGUNDOS:
        return
    _ultimo_aviso[detalle] = ahora
    current_app.logger.error(f'No se pudo guardar una imagen en {destino}: {detalle}', exc_info=True)
    # Al terminar la petición: ahora mismo puede haber una publicación a medio crear que la vista
    # va a descartar; registrarlo aquí (commit) la guardaría sin fotos.
    from services.avisos import registrar_al_terminar
    consejo = (' Revisa los datos de Cloudinary en Configuración (botón "Probar subida de fotos").'
               if destino == 'Cloudinary' else ' Revisa el espacio y los permisos de la carpeta.')
    registrar_al_terminar('sistema', '🖼️', f'Fallo al guardar fotos en {destino}', detalle + '.' + consejo,
                          '/admin/configuracion')


def eliminar_imagen(public_id):
    """Elimina imagen de Cloudinary o del disco local"""
    try:
        if not public_id:
            return
        if public_id.startswith('local_'):
            fname = public_id[len('local_'):]
            path = os.path.join(current_app.root_path, current_app.config['UPLOAD_FOLDER'], os.path.basename(fname))
            if os.path.exists(path):
                os.remove(path)
        elif current_app.config.get('CLOUDINARY_CLOUD_NAME'):
            import cloudinary.uploader
            _configurar_cloudinary()
            cloudinary.uploader.destroy(public_id)
    except Exception as e:
        current_app.logger.error(f"Error eliminando imagen: {e}")


def _configurar_cloudinary():
    import cloudinary
    cloudinary.config(
        cloud_name = current_app.config['CLOUDINARY_CLOUD_NAME'],
        api_key    = current_app.config['CLOUDINARY_API_KEY'],
        api_secret = current_app.config['CLOUDINARY_API_SECRET'],
        secure     = True
    )


def _subir_cloudinary(file_obj, carpeta):
    import cloudinary.uploader
    _configurar_cloudinary()

    result = cloudinary.uploader.upload(
        file_obj,
        folder          = carpeta,
        resource_type   = 'image',
        transformation  = [
            {'width': 1200, 'height': 1200, 'crop': 'limit', 'quality': 'auto:good'},
        ]
    )
    return result['secure_url'], result['public_id']


def _subir_local(file_obj):
    # Extensión según el contenido real (un .jfif o un archivo sin extensión se guarda como .jpg y se sirve bien)
    from services.archivos import tipo_imagen
    ext    = tipo_imagen(file_obj) or file_obj.filename.rsplit('.', 1)[-1].lower()
    fname  = f"local_{uuid.uuid4().hex}.{ext}"
    folder = os.path.join(current_app.root_path, current_app.config['UPLOAD_FOLDER'])
    os.makedirs(folder, exist_ok=True)
    file_obj.save(os.path.join(folder, fname))
    return f"/static/uploads/{fname}", f"local_{fname}"


# ── Documentos privados (cédula, antecedentes, certificados de profesionales) ─────────────────────────
# Nunca tienen una URL pública: en Cloudinary se suben como "private" y el admin los abre con un enlace
# que vence en unos minutos; sin Cloudinary se guardan en privado/documentos (fuera de static/).

ENLACE_DOCUMENTO_SEGUNDOS = 600


def carpeta_privada():
    return os.path.join(current_app.root_path, 'privado', 'documentos')


def subir_documento_privado(file_obj, carpeta='buscatodo/profesionales') -> str:
    """Devuelve la referencia para recuperarlo: 'cld:<formato>:<public_id>' o 'local:<archivo>'."""
    from services.archivos import tipo_imagen
    ext = tipo_imagen(file_obj) or 'pdf'
    destino = 'Cloudinary' if usa_cloudinary() else 'el disco del servidor (privado/documentos)'
    try:
        if usa_cloudinary():
            import cloudinary.uploader
            _configurar_cloudinary()
            r = cloudinary.uploader.upload(file_obj, folder=carpeta, type='private', resource_type='image')
            return f"cld:{r.get('format') or ext}:{r['public_id']}"
        os.makedirs(carpeta_privada(), exist_ok=True)
        nombre = f'{uuid.uuid4().hex}.{ext}'
        file_obj.save(os.path.join(carpeta_privada(), nombre))
        return f'local:{nombre}'
    except Exception as e:
        _avisar_fallo(destino, e)
        raise


def enlace_documento(referencia: str):
    """Para Cloudinary: enlace firmado que vence. Para local: None (lo sirve una ruta del admin)."""
    if not referencia or not referencia.startswith('cld:'):
        return None
    import cloudinary.utils
    _configurar_cloudinary()
    _, formato, public_id = referencia.split(':', 2)
    return cloudinary.utils.private_download_url(public_id, formato, resource_type='image', type='private',
                                                 expires_at=int(time.time()) + ENLACE_DOCUMENTO_SEGUNDOS)


def ruta_documento_local(referencia: str):
    if not referencia or not referencia.startswith('local:'):
        return None
    ruta = os.path.join(carpeta_privada(), os.path.basename(referencia[len('local:'):]))
    return ruta if os.path.isfile(ruta) else None


def eliminar_documento_privado(referencia: str):
    try:
        if referencia and referencia.startswith('cld:') and usa_cloudinary():
            import cloudinary.uploader
            _configurar_cloudinary()
            cloudinary.uploader.destroy(referencia.split(':', 2)[2], type='private', resource_type='image')
        else:
            ruta = ruta_documento_local(referencia)
            if ruta:
                os.remove(ruta)
    except Exception as e:
        current_app.logger.error(f'Error eliminando documento privado: {e}')
