FROM python:3.12-slim
RUN apt-get update && apt-get install -y --no-install-recommends ffmpeg ca-certificates tzdata \
    && rm -rf /var/lib/apt/lists/*
WORKDIR /srv
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY app ./app
COPY entrypoint.sh /entrypoint.sh
RUN chmod +x /entrypoint.sh
ENV TZ=Europe/Paris PYTHONUNBUFFERED=1 HOME=/data PYTHONUSERBASE=/data/.local
EXPOSE 8090
ENTRYPOINT ["/entrypoint.sh"]
