r"""
Servidor de producción (Windows) para BuscatodoRD.

Usa waitress (gunicorn no funciona en Windows) y escucha solo en 127.0.0.1:
el tráfico público entra por el túnel de Cloudflare, que reenvía a esta dirección.

    venv\Scripts\python.exe servidor.py

El instalador lo registra como tarea programada "BuscatodoRD-Servidor"
(arranca con Windows y se reinicia si se cae).
"""
import os
import sys

RAIZ = os.path.dirname(os.path.abspath(__file__))
os.chdir(RAIZ)
sys.path.insert(0, RAIZ)

from waitress import serve                                   # noqa: E402
from werkzeug.middleware.proxy_fix import ProxyFix           # noqa: E402

from app import create_app                                   # noqa: E402

app = create_app(os.environ.get('FLASK_ENV') or 'production')
# Cloudflare Tunnel envía X-Forwarded-For / X-Forwarded-Proto: así Flask ve https y la IP real
app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1)


if __name__ == '__main__':
    host = app.config.get('FLASK_HOST', '127.0.0.1')
    port = int(app.config.get('FLASK_PORT', 5050))
    hilos = int(os.environ.get('WAITRESS_THREADS', '8'))
    app.logger.info(f'Servidor waitress en http://{host}:{port} ({hilos} hilos)')
    if host not in ('127.0.0.1', 'localhost', '::1'):
        # ProxyFix confía en X-Forwarded-*: solo es seguro si únicamente el túnel llega a este puerto
        app.logger.warning(f'Escuchando en {host}: cualquiera que alcance el puerto {port} puede falsear '
                           'X-Forwarded-For/Proto. Usa FLASK_HOST=127.0.0.1 detrás de Cloudflare.')
    print(f'BuscatodoRD escuchando en http://{host}:{port}', flush=True)
    serve(app, host=host, port=port, threads=hilos, ident='BuscatodoRD',
          clear_untrusted_proxy_headers=False)
