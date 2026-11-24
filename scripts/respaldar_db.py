"""
Respaldo de la base PostgreSQL (formato personalizado de pg_dump, comprimido).

    python scripts/respaldar_db.py

- Lee DATABASE_URL del .env.
- Guarda en backups/buscapieza_AAAAMMDD_HHMM.dump
- Borra respaldos con más de RESPALDOS_DIAS días (14 por defecto).
- El instalador lo programa a diario (tarea "BuscatodoRD-Respaldo").
- Si existe secrets\\rclone.conf, sube además el respaldo y las fotos locales a Google Drive (cifrados)
  y borra allá los de más de RESPALDOS_NUBE_DIAS días (60). Ver RESPALDOS_NUBE.md.
  Si la subida falla: aviso en la campanita y código de salida 2 (el respaldo local sí quedó).

Restaurar:
    pg_restore -h localhost -U buscapieza -d buscapieza --clean --if-exists backups\\archivo.dump
"""
import glob
import os
import shutil
import subprocess
import sys
import time
from datetime import datetime

from dotenv import load_dotenv
from sqlalchemy.engine import make_url

# La salida puede no ser una consola UTF-8 (tarea programada, redirección): no fallar por ✓ o tildes
for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(errors='replace')
    except (AttributeError, ValueError):
        pass

RAIZ = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
load_dotenv(os.path.join(RAIZ, '.env'))


def buscar_pg_dump():
    ruta = shutil.which('pg_dump')
    if ruta:
        return ruta
    candidatos = glob.glob(r'C:\Program Files\PostgreSQL\*\bin\pg_dump.exe')
    # La versión más alta (pg_dump debe ser >= que el servidor)
    candidatos.sort(key=lambda p: int(''.join(c for c in p.split('\\')[-3] if c.isdigit()) or 0))
    return candidatos[-1] if candidatos else None


def main():
    raw = os.environ.get('DATABASE_URL', '')
    if not raw:
        sys.exit('DATABASE_URL no está definida en .env')
    url = make_url(raw.replace('postgres://', 'postgresql://', 1))

    pg_dump = buscar_pg_dump()
    if not pg_dump:
        sys.exit('No se encontró pg_dump (instala PostgreSQL o añade su carpeta bin al PATH)')

    carpeta = os.path.join(RAIZ, 'backups')
    os.makedirs(carpeta, exist_ok=True)
    destino = os.path.join(carpeta, f"{url.database}_{datetime.now():%Y%m%d_%H%M}.dump")

    entorno = dict(os.environ, PGPASSWORD=url.password or '')
    cmd = [pg_dump, '-h', url.host or 'localhost', '-p', str(url.port or 5432),
           '-U', url.username, '-Fc', '-f', destino, url.database]
    r = subprocess.run(cmd, env=entorno, capture_output=True, text=True)
    if r.returncode != 0:
        if os.path.exists(destino):
            os.remove(destino)
        sys.exit(f'pg_dump falló: {r.stderr.strip()}')
    print(f'✓ Respaldo: {destino} ({os.path.getsize(destino) / 1024:.0f} KB)')

    dias = int(os.environ.get('RESPALDOS_DIAS', '14') or 14)
    limite = time.time() - dias * 86400
    for viejo in glob.glob(os.path.join(carpeta, '*.dump')):
        if os.path.getmtime(viejo) < limite:
            os.remove(viejo)
            print(f'  borrado respaldo antiguo: {os.path.basename(viejo)}')

    if not subir_a_la_nube(destino):
        sys.exit(2)     # el respaldo local quedó bien, pero la copia fuera del servidor falló


# ── Copia fuera del servidor (Google Drive con rclone; ver RESPALDOS_NUBE.md) ──────────────────

RCLONE_CONF = os.path.join(RAIZ, 'secrets', 'rclone.conf')
REMOTO = os.environ.get('RESPALDO_NUBE_REMOTO', 'buscatodord-nube')


def buscar_rclone():
    for ruta in (os.environ.get('RCLONE_EXE'), shutil.which('rclone'),
                 r'C:\rclone\rclone.exe', r'C:\Program Files\rclone\rclone.exe'):
        if ruta and os.path.isfile(ruta):
            return ruta
    return None


def _rclone(rclone, *args, timeout=3600):
    r = subprocess.run([rclone, *args, '--config', RCLONE_CONF], capture_output=True, text=True,
                       timeout=timeout, encoding='utf-8', errors='replace')
    if r.returncode != 0:
        raise RuntimeError((r.stderr or r.stdout).strip()[-500:] or f'rclone terminó con código {r.returncode}')
    return r.stdout


def subir_a_la_nube(dump) -> bool:
    """Sube el respaldo y las fotos locales. True si salió bien o si la nube no está configurada."""
    if not os.path.isfile(RCLONE_CONF):
        print('  (copia en la nube no configurada: ver RESPALDOS_NUBE.md)')
        return True
    rclone = buscar_rclone()
    try:
        if not rclone:
            raise RuntimeError(r'no se encontró rclone.exe (ponlo en C:\rclone\rclone.exe)')
        if f'{REMOTO}:' not in _rclone(rclone, 'listremotes', timeout=60).split():
            raise RuntimeError(f'en secrets\\rclone.conf no existe el remoto "{REMOTO}"')
        _rclone(rclone, 'copy', dump, f'{REMOTO}:respaldos')
        uploads = os.path.join(RAIZ, 'static', 'uploads')
        if os.path.isdir(uploads):
            # copy (no sync): lo que se borre del servidor se conserva en la nube
            _rclone(rclone, 'copy', uploads, f'{REMOTO}:fotos', '--exclude', '.gitkeep')
        privado = os.path.join(RAIZ, 'privado')
        if os.path.isdir(privado):
            # Documentos de profesionales guardados en el disco (cédulas...): van cifrados como todo lo demás
            _rclone(rclone, 'copy', privado, f'{REMOTO}:privado')
        dias = int(os.environ.get('RESPALDOS_NUBE_DIAS', '60') or 60)
        _rclone(rclone, 'delete', f'{REMOTO}:respaldos', '--min-age', f'{dias}d')
    except Exception as e:
        print(f'✗ No se pudo subir la copia a la nube: {e}')
        _anotar(False, str(e))
        return False
    print(f'✓ Copia en la nube: {REMOTO}:respaldos/{os.path.basename(dump)}')
    _anotar(True, os.path.basename(dump))
    return True


def _anotar(ok: bool, detalle: str):
    """Guarda el resultado para el panel y, si falló, avisa en la campanita. Nunca rompe el respaldo."""
    try:
        sys.path.insert(0, RAIZ)
        from app import create_app
        from extensions import db
        from models import Configuracion, ahora_utc
        app = create_app(os.environ.get('FLASK_ENV') or 'production')
        with app.app_context():
            clave = 'respaldo_nube_ok' if ok else 'respaldo_nube_error'
            fila = Configuracion.query.filter_by(clave=clave).first() or Configuracion(clave=clave)
            fila.valor = f'{ahora_utc():%Y-%m-%d %H:%M}|{detalle[:400]}'
            db.session.add(fila)
            db.session.commit()
            if not ok:
                from services.avisos import registrar
                registrar('sistema', '💾', 'Falló la copia del respaldo en Google Drive', detalle[:280],
                          '/admin/configuracion')
    except Exception as e:
        print(f'  (no se pudo anotar el resultado en la base: {e})')


if __name__ == '__main__':
    main()
