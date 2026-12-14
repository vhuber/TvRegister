#!/bin/sh
# Mise à jour de yt-dlp à chaque démarrage (les extracteurs changent souvent).
# Installée dans /data/.local, prioritaire sur la version de l'image.
pip install --user --quiet --no-cache-dir -U yt-dlp || echo "mise à jour yt-dlp impossible, version de l'image utilisée"
exec uvicorn app.main:app --host 0.0.0.0 --port "${PORT:-8090}"
