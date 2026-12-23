FROM node:22-bookworm-slim AS build
WORKDIR /app
COPY src/app/frontend/package.json src/app/frontend/package-lock.json src/app/frontend/.npmrc ./
RUN npm ci
COPY src/app/frontend/ ./
RUN npm run build

FROM python:3.13-slim
WORKDIR /app
COPY --from=build /app/dist/ ./
COPY src/app/frontend/container-server.py /container-server.py
USER 10001:10001
EXPOSE 8080
CMD ["python", "/container-server.py"]
