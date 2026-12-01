"""
Punto de entrada WSGI para gunicorn (Linux / Docker).

    gunicorn wsgi:app

Igual que servidor.py (Windows): la app va detrás del túnel de Cloudflare, que envía
X-Forwarded-For / X-Forwarded-Proto. ProxyFix hace que Flask vea https y la IP real.
Solo es seguro porque el puerto se publica únicamente en 127.0.0.1 (ver docker-compose.yml).
"""
import os

from werkzeug.middleware.proxy_fix import ProxyFix

from app import create_app

app = create_app(os.environ.get('FLASK_ENV') or 'production')
app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1)
