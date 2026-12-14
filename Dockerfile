# --- Comskip (détection des écrans publicitaires), compilé depuis les sources
FROM python:3.12-slim AS comskip
RUN apt-get update && apt-get install -y --no-install-recommends \
      git ca-certificates build-essential autoconf automake libtool pkg-config \
      libargtable2-dev libavformat-dev libavcodec-dev libavutil-dev libswscale-dev \
    && rm -rf /var/lib/apt/lists/*
RUN git clone --depth 1 https://github.com/erikkaashoek/Comskip /src \
    && cd /src && ./autogen.sh && ./configure && make -j"$(nproc)" \
    && install -m 755 comskip /usr/local/bin/comskip

# --- Application
FROM python:3.12-slim
RUN apt-get update && apt-get install -y --no-install-recommends ffmpeg libargtable2-0 ca-certificates tzdata \
    && rm -rf /var/lib/apt/lists/*
COPY --from=comskip /usr/local/bin/comskip /usr/local/bin/comskip
WORKDIR /srv
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY app ./app
COPY entrypoint.sh /entrypoint.sh
RUN chmod +x /entrypoint.sh
ENV TZ=Europe/Paris PYTHONUNBUFFERED=1 HOME=/data PYTHONUSERBASE=/data/.local
EXPOSE 8090
ENTRYPOINT ["/entrypoint.sh"]
