FROM postgres:16-bookworm AS postgres-tools

FROM python:3.12-slim-bookworm

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /app

RUN apt-get update \
    && apt-get install -y --no-install-recommends libpq5 \
    && rm -rf /var/lib/apt/lists/* \
    && addgroup --system django \
    && adduser --system --ingroup django --home /home/django django

# Keep the dump client at the same major version as the PostgreSQL 16 service.
# A floating Debian postgresql-client package can otherwise be older than the
# server and refuse to create a backup during an incident.
COPY --from=postgres-tools /usr/lib/postgresql/16/bin/pg_dump /usr/local/bin/pg_dump

COPY requirements.txt .
COPY wheelhouse/ /wheelhouse/
RUN pip install --no-cache-dir --no-index --find-links=/wheelhouse -r requirements.txt && rm -rf /wheelhouse

COPY --chown=django:django . .
RUN mkdir -p /app/media /app/staticfiles \
    && chown -R django:django /app /home/django

USER django

EXPOSE 8008

CMD ["daphne", "-b", "0.0.0.0", "-p", "8008", "config.asgi:application"]
