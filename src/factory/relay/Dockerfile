FROM ghcr.io/astral-sh/uv:0.11.21 AS uv
FROM python:3.13-slim
COPY --from=uv /uv /usr/local/bin/uv
WORKDIR /app
COPY src/factory/pyproject.toml src/factory/uv.lock ./
RUN uv sync --locked --no-dev
COPY src/factory/relay/*.py ./
COPY src/factory/factory_telemetry.py ./factory_telemetry.py
ENV PATH="/app/.venv/bin:$PATH"
USER 10001:10001
EXPOSE 8767
HEALTHCHECK --interval=30s --timeout=5s CMD python3 -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8767/healthz', timeout=3)"
ENTRYPOINT ["python3", "relay.py"]
CMD ["serve", "--bind", "0.0.0.0"]
