FROM ghcr.io/astral-sh/uv:0.11.21 AS uv
FROM python:3.13-slim
COPY --from=uv /uv /usr/local/bin/uv
WORKDIR /app
COPY src/app/backend/pyproject.toml src/app/backend/uv.lock ./
RUN uv sync --locked --no-dev --no-install-project
COPY src/app/backend/app ./app
COPY src/app/backend/migrations ./migrations
COPY src/app/backend/alembic.ini ./
ENV PATH="/app/.venv/bin:$PATH" \
    SSL_CERT_FILE="/etc/ssl/certs/ca-certificates.crt"
USER 10001:10001
EXPOSE 8000
CMD ["uvicorn", "app.main:create_app", "--factory", "--host", "0.0.0.0", "--port", "8000"]
