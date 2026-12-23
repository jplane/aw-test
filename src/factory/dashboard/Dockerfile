FROM python:3.13-slim
RUN apt-get update && apt-get install -y --no-install-recommends socat git \
    && rm -rf /var/lib/apt/lists/*
WORKDIR /repo
COPY src/factory/dashboard/ src/factory/dashboard/
COPY .github/workflows/ .github/workflows/
COPY src/factory/dashboard/container-start.sh /container-start.sh
USER 10001:10001
EXPOSE 8766 8767
ENTRYPOINT ["sh", "/container-start.sh"]
