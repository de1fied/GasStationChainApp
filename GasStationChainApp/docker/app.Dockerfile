FROM node:22-bookworm-slim AS frontend-build
WORKDIR /build
COPY package.json package-lock.json vite.config.js ./
RUN npm ci --no-audit --no-fund
COPY frontend frontend
RUN npm run build

FROM python:3.12-slim
WORKDIR /app
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY server server
COPY migrations migrations
COPY --from=frontend-build /build/frontend/dist frontend/dist
COPY data data
USER 65534:65534
CMD ["python", "-m", "server.app"]
