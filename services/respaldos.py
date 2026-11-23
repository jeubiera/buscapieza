"""
Estado de los respaldos para el panel y la campanita (los hace scripts/respaldar_db.py).
"""
import glob
import os
from datetime import datetime, timedelta, timezone

from flask import current_app

HORAS_ATRASO = 48      # sin copia en la nube en este tiempo → pendiente en la campanita


def _leer(clave):
    from models import Configuracion
    fila = Configuracion.query.filter_by(clave=clave).first()
    if not fila or not fila.valor or '|' not in fila.valor:
        return None, ''
    fecha, detalle = fila.valor.split('|', 1)
    try:
        return datetime.strptime(fecha, '%Y-%m-%d %H:%M'), detalle
    except ValueError:
        return None, detalle


def nube_configurada() -> bool:
    return os.path.isfile(os.path.join(current_app.root_path, 'secrets', 'rclone.conf'))


def estado() -> dict:
    locales = sorted(glob.glob(os.path.join(current_app.root_path, 'backups', '*.dump')), key=os.path.getmtime)
    ultimo_local = None
    if locales:
        ultimo_local = {'archivo': os.path.basename(locales[-1]),
                        # en UTC sin zona, como el resto de fechas (el filtro |hace las compara así)
                        'fecha': datetime.fromtimestamp(os.path.getmtime(locales[-1]), timezone.utc).replace(tzinfo=None),
                        'total': len(locales)}
    ok_fecha, ok_archivo = _leer('respaldo_nube_ok')
    err_fecha, err_detalle = _leer('respaldo_nube_error')
    return {
        'local': ultimo_local,
        'nube': nube_configurada(),
        'ok_fecha': ok_fecha, 'ok_archivo': ok_archivo,
        'error_fecha': err_fecha if err_fecha and (not ok_fecha or err_fecha > ok_fecha) else None,
        'error_detalle': err_detalle,
    }


def atrasada() -> bool:
    """La nube está configurada pero hace más de HORAS_ATRASO que no se sube una copia."""
    if not nube_configurada():
        return False
    from models import ahora_utc
    ok_fecha, _ = _leer('respaldo_nube_ok')
    return ok_fecha is None or ahora_utc() - ok_fecha > timedelta(hours=HORAS_ATRASO)
