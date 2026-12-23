FROM node:22-bookworm-slim AS build
WORKDIR /app
COPY src/app/frontend/package.json src/app/frontend/package-lock.json src/app/frontend/.npmrc ./
RUN npm ci
COPY src/app/frontend/ ./
RUN npm run build

FROM python:3.13-slim
RUN apt-get update && apt-get install -y --no-install-recommends nginx \
    && rm -rf /var/lib/apt/lists/*
WORKDIR /app
COPY --from=build /app/dist/ ./
COPY src/app/frontend/container-server.py /container-server.py
COPY src/app/frontend/nginx.conf /etc/nginx/aw-test.conf
USER 10001:10001
EXPOSE 8080
CMD ["sh", "-c", "python /container-server.py --write-config /tmp/runtime-config.js && exec nginx -c /etc/nginx/aw-test.conf -g 'daemon off;'"]
