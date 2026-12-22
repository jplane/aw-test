FROM python:3.13-slim
RUN mkdir /data && chown 10001:10001 /data && chmod 700 /data
WORKDIR /app
COPY src/factory/relay/relay.py .
USER 10001:10001
EXPOSE 8767 8768
HEALTHCHECK --interval=30s --timeout=5s CMD python3 -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8767/healthz', timeout=3)"
ENTRYPOINT ["python3", "relay.py", "--data-dir", "/data"]
CMD ["serve", "--bind", "0.0.0.0", "--status-bind", "0.0.0.0"]
