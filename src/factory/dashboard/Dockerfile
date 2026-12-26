FROM ghcr.io/astral-sh/uv:0.11.21 AS uv
FROM python:3.13-slim
COPY --from=uv /uv /usr/local/bin/uv
RUN apt-get update && apt-get install -y --no-install-recommends git \
    && rm -rf /var/lib/apt/lists/*
WORKDIR /repo
COPY src/factory/pyproject.toml src/factory/uv.lock ./
RUN uv sync --locked --no-dev
COPY src/factory/dashboard/ src/factory/dashboard/
COPY src/factory/factory_telemetry.py src/factory/factory_telemetry.py
COPY .github/workflows/ .github/workflows/
ENV PATH="/repo/.venv/bin:$PATH"
USER 10001:10001
EXPOSE 8765
CMD ["uvicorn", "hosted:create_app", "--factory", "--app-dir", "src/factory/dashboard", "--host", "0.0.0.0", "--port", "8765", "--no-access-log", "--limit-concurrency", "32"]
