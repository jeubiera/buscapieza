# ============================================
# BUSCATODO RD - DOCKERFILE
# ============================================
# Debian 13 (trixie). pg_dump 18 viene del repositorio oficial de PostgreSQL (PGDG):
# debe ser igual o más nuevo que el servidor (postgres:18 en docker-compose.yml).
FROM python:3.11-slim-trixie

LABEL description="BuscatodoRD - plataforma de intermediación"

ENV FLASK_APP="app:create_app" \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /app

# pg_dump y rclone para scripts/respaldar_db.py (respaldo diario + copia cifrada en Google Drive)
RUN apt-get update && \
    apt-get install -y --no-install-recommends ca-certificates curl rclone && \
    install -d /usr/share/postgresql-common/pgdg && \
    curl -fsSL -o /usr/share/postgresql-common/pgdg/apt.postgresql.org.asc https://www.postgresql.org/media/keys/ACCC4CF8.asc && \
    echo "deb [signed-by=/usr/share/postgresql-common/pgdg/apt.postgresql.org.asc] https://apt.postgresql.org/pub/repos/apt trixie-pgdg main" > /etc/apt/sources.list.d/pgdg.list && \
    apt-get update && \
    apt-get install -y --no-install-recommends postgresql-client-18 && \
    apt-get purge -y curl && apt-get autoremove -y && \
    rm -rf /var/lib/apt/lists/*

COPY requirements.txt .
RUN pip install -r requirements.txt

COPY . .

# Usuario sin privilegios. uid 1000 = usuario "deploy" del servidor: así puede escribir
# en las carpetas montadas (uploads, privado, backups, logs) sin cambiar permisos.
RUN useradd -m -u 1000 buscatodo && \
    mkdir -p static/uploads privado backups logs secrets && \
    chown -R buscatodo:buscatodo /app
USER buscatodo

EXPOSE 5050

HEALTHCHECK --interval=30s --timeout=10s --start-period=60s --retries=3 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:5050/', timeout=8).read()" || exit 1

# Antes de arrancar: migraciones y datos iniciales (idempotente).
# 2 vCPU en el servidor: GUNICORN_WORKERS=2 por defecto (cada proceso ~150-250 MB).
CMD ["sh", "-c", "flask db upgrade && flask seed && exec gunicorn wsgi:app --bind 0.0.0.0:5050 --workers ${GUNICORN_WORKERS:-2} --threads ${GUNICORN_THREADS:-4} --timeout 120 --max-requests 1000 --max-requests-jitter 100 --access-logfile - --error-logfile -"]
