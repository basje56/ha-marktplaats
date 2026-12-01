ARG BUILD_FROM=ghcr.io/home-assistant/amd64-base-python:3.13-alpine3.24-2026.11.1
FROM ${BUILD_FROM}

RUN apk add --no-cache tzdata

WORKDIR /app
COPY app/requirements.txt .
RUN pip3 install --no-cache-dir -r requirements.txt
COPY app/ .

# Everything that must survive an update lives in /data (kept by Home Assistant).
ENV MP_DB_PATH=/data/marktplaats.db \
    MP_HOST=0.0.0.0 \
    MP_PORT=5000 \
    PYTHONUNBUFFERED=1

CMD ["python3", "/app/run.py"]
