# Build context is the repository root (see deployment/docker-compose.yml), so every
# backend path is prefixed with backend/.
FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app
RUN apt-get update && apt-get install -y --no-install-recommends curl ca-certificates tzdata && rm -rf /var/lib/apt/lists/*
COPY backend/requirements.txt ./requirements.txt
RUN pip install --no-cache-dir -r requirements.txt
COPY backend/app ./app
COPY backend/migrations ./migrations
COPY backend/alembic.ini ./alembic.ini
# Volume mount points must exist and belong to appuser before the named volumes are first
# created; Docker copies this ownership into a new empty volume.
RUN useradd --create-home --uid 10001 appuser \
 && mkdir -p /app/var/documents /app/var/exports /app/var/accounting_inbox /app/var/systems /app/var/logs /app/var/config /app/var/backups \
 && chown -R appuser:appuser /app
USER appuser
EXPOSE 8000
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
