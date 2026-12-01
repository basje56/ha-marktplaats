ARG BUILD_FROM=ghcr.io/home-assistant/amd64-base-python:3.13-alpine3.24-2026.11.1
FROM ${BUILD_FROM}

RUN apk add --no-cache tzdata

WORKDIR /app
COPY app/requirements.txt .
RUN pip3 install --no-cache-dir -r requirements.txt
COPY app/ .

# Everything that must survive an update lives in /data (kept by Home Assistant).
# S6_KEEP_ENV: without it the s6-overlay /init of the base image starts the program without
# these variables (the database would end up inside the container and be lost on a restart).
# Quiet hours use local time; Marktplaats is Dutch, so Dutch time unless TZ is given.
ENV S6_KEEP_ENV=1 \
    TZ=Europe/Amsterdam \
    MP_DB_PATH=/data/marktplaats.db \
    MP_HOST=0.0.0.0 \
    MP_PORT=5000 \
    PYTHONUNBUFFERED=1

CMD ["python3", "/app/run.py"]
