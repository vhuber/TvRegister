"""File de copie (yt-dlp ou mYtDLP), enregistrements Freebox (ffmpeg) et règles de suivi."""
import logging
import os
import re
import subprocess
import threading
import time
from datetime import datetime

import requests

from . import config, db, guide, sources

log = logging.getLogger("copietv.worker")
_wake = threading.Event()


def safe(s):
    return re.sub(r'[\\/:*?"<>|]+', " ", s or "").strip()[:150] or "sans titre"


# ------------------------------------------------------------- file d'attente

def enqueue(url, title, target="film", series_title=None):
    """Ajoute une copie. Retourne True si nouvelle."""
    if db.q("SELECT 1 FROM jobs WHERE url=? AND kind='download' AND status!='error'", (url,)):
        return False
    db.x("DELETE FROM jobs WHERE url=? AND kind='download'", (url,))
    if config.COPY_MODE == "file":
        with open(config.COPY_LIST_FILE, "a", encoding="utf-8") as f:
            f.write(url + "\n")
        status, err = "done", f"ajouté à {config.COPY_LIST_FILE}"
    else:
        status, err = "queued", None
    try:
        db.x("INSERT INTO jobs (url, title, kind, target, series_title, start, status, error, created) "
             "VALUES (?,?,?,?,?,0,?,?,?)",
             (url, title, "download", target, series_title, status, err, time.time()))
    except Exception:  # noqa: BLE001  (déjà en file)
        return False
    _wake.set()
    return True


def enqueue_series(series_url, series_title):
    eps = sources.expand_series(series_url)
    n = sum(enqueue(e["url"], e["title"], "series", series_title) for e in eps)
    return n, len(eps)


def plan_recording(prog_id):
    p = db.q("SELECT * FROM guide WHERE id=?", (prog_id,))
    if not p:
        raise ValueError("programme inconnu")
    p = p[0]
    st = guide.freebox_stream(p["channel"])
    if not st:
        raise ValueError(f"chaîne « {p['channel']} » absente de la playlist Freebox")
    start = p["start"] - config.RECORD_MARGIN_BEFORE * 60
    stop = p["stop"] + config.RECORD_MARGIN_AFTER * 60
    title = p["title"] + (f" – {p['sub_title']}" if p["sub_title"] else "")
    try:
        db.x("INSERT INTO jobs (url, title, kind, target, series_title, start, stop, status, created) "
             "VALUES (?,?,?,?,?,?,?,?,?)",
             (st["url"], title, "record", p["kind"], p["title"] if p["kind"] == "series" else None,
              start, stop, "planned", time.time()))
        return True
    except Exception:  # noqa: BLE001
        return False


# ------------------------------------------------------------- mYtDLP

def _mytdlp(method, path, **kw):
    """Appel de l'API mYtDLP : en-tête anti-CSRF obligatoire, HTTP Basic si mot de passe."""
    auth = (config.MYTDLP_USER, config.MYTDLP_PASSWORD) if config.MYTDLP_PASSWORD else None
    r = requests.request(method, config.MYTDLP_URL + path, auth=auth, timeout=20,
                         headers={"X-Requested-With": "mytdlp"}, **kw)
    if r.status_code >= 400:
        try:
            detail = r.json().get("detail")
        except ValueError:
            detail = r.text[:200]
        raise RuntimeError(f"mYtDLP {r.status_code} : {detail}")
    return r.json()


def submit_mytdlp(job):
    """Crée la tâche dans la file de mYtDLP (mode vidéo MP4) et retourne son identifiant."""
    res = _mytdlp("POST", "/api/jobs", json={
        "url": job["url"], "mode": "video", "quality": config.MYTDLP_QUALITY,
        "private": config.MYTDLP_PRIVATE, "split_chapters": False, "keep_full": True,
    })
    return res["id"]


# statut mYtDLP -> statut local
_REMOTE = {"queued": "sent", "running": "running", "done": "done", "partial": "done",
           "error": "error", "cancelled": "error"}


def sync_mytdlp():
    """Recopie l'état des tâches envoyées à mYtDLP."""
    for j in db.q("SELECT id, remote_id FROM jobs WHERE remote_id IS NOT NULL AND status IN ('sent','running')"):
        try:
            r = _mytdlp("GET", f"/api/jobs/{j['remote_id']}")
        except RuntimeError as e:
            if " 404 " in str(e):
                _set(j["id"], "error", "tâche supprimée dans mYtDLP")
            continue
        except Exception:  # noqa: BLE001  (mYtDLP momentanément injoignable)
            return
        st = _REMOTE.get(r.get("status"), "running")
        err = "; ".join(r.get("errors") or []) or None
        if r.get("status") == "cancelled":
            err = "annulée dans mYtDLP"
        elif st == "done":
            err = ", ".join(r.get("files") or []) or None  # chemin relatif au dossier vidéo de mYtDLP
        if st in ("done", "error"):
            _set(j["id"], st, err)
        else:
            db.x("UPDATE jobs SET status=? WHERE id=?", (st, j["id"]))


# ------------------------------------------------------------- exécution

def _outtmpl(job, year=None):
    if job["target"] == "series":
        base = os.path.join(config.SERIES_DIR, safe(job["series_title"] or "Séries"))
        return os.path.join(base, "Saison %(season_number|0)s", "%(title)s [%(id)s].%(ext)s")
    name = "%(title)s" + (f" ({int(year)})" if year else "")
    return os.path.join(config.FILMS_DIR, name, name + ".%(ext)s")


def run_download(job):
    import yt_dlp
    year = None
    if job["target"] == "film":
        year = (db.q("SELECT year FROM items WHERE url=?", (job["url"],)) or [{}])[0].get("year")
    opts = {
        "quiet": True, "no_warnings": True, "noplaylist": True,
        "format": config.YTDLP_FORMAT, "merge_output_format": "mkv",
        "outtmpl": _outtmpl(job, year),
        "writesubtitles": True, "subtitleslangs": config.SUB_LANGS.split(","),
        "postprocessors": [{"key": "FFmpegEmbedSubtitle"}],
        "download_archive": os.path.join(config.DATA_DIR, "archive.txt"),
        "windowsfilenames": True,
        "http_headers": {"User-Agent": config.USER_AGENT},
    }
    with yt_dlp.YoutubeDL(opts) as y:
        y.download([job["url"]])


def run_record(job):
    d = datetime.fromtimestamp(job["start"] + config.RECORD_MARGIN_BEFORE * 60)
    folder = os.path.join(config.RECORD_DIR, safe(job["series_title"] or job["title"]))
    os.makedirs(folder, exist_ok=True)
    out = os.path.join(folder, f"{safe(job['title'])} {d:%Y-%m-%d %Hh%M}.ts")
    dur = max(60, int(job["stop"] - time.time()))
    cmd = ["ffmpeg", "-nostdin", "-loglevel", "error", "-rtsp_transport", "udp",
           "-i", job["url"], "-map", "0", "-c", "copy", "-t", str(dur), "-y", out]
    log.info("enregistrement : %s", " ".join(cmd))
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=dur + 600)
    if not os.path.exists(out) or os.path.getsize(out) < 1_000_000:
        raise RuntimeError(f"fichier vide ou absent (ffmpeg : {r.stderr[-300:]})")


def _set(job_id, status, err=None):
    db.x("UPDATE jobs SET status=?, error=?, done_at=? WHERE id=?",
         (status, err, time.time() if status in ("done", "error") else None, job_id))


def download_loop():
    while True:
        jobs = db.q("SELECT * FROM jobs WHERE kind='download' AND status='queued' ORDER BY id LIMIT 1")
        if not jobs:
            _wake.wait(60)
            _wake.clear()
            continue
        j = jobs[0]
        if config.COPY_MODE == "mytdlp":
            try:
                rid = submit_mytdlp(j)
                db.x("UPDATE jobs SET status='sent', remote_id=?, error=NULL WHERE id=?", (rid, j["id"]))
            except Exception as e:  # noqa: BLE001
                _set(j["id"], "error", f"envoi à mYtDLP impossible : {str(e)[-300:]}")
            continue
        _set(j["id"], "running")
        try:
            run_download(j)
            _set(j["id"], "done")
        except Exception as e:  # noqa: BLE001
            _set(j["id"], "error", str(e)[-400:])


def record_loop():
    while True:
        now = time.time()
        for j in db.q("SELECT * FROM jobs WHERE kind='record' AND status='planned' AND start<=? AND stop>?",
                      (now, now)):
            _set(j["id"], "running")

            def go(job=j):
                try:
                    run_record(job)
                    _set(job["id"], "done")
                except Exception as e:  # noqa: BLE001
                    _set(job["id"], "error", str(e)[-400:])
            threading.Thread(target=go, daemon=True).start()
        db.x("UPDATE jobs SET status='error', error='heure passée (conteneur arrêté ?)' "
             "WHERE kind='record' AND status='planned' AND stop<=?", (now,))
        time.sleep(20)


# ------------------------------------------------------------- règles

def apply_rules():
    """Pour chaque titre suivi : copie des replays disponibles, enregistrement des diffusions Freebox."""
    rules = {r["title_norm"]: r for r in db.q("SELECT * FROM rules")}
    if not rules:
        return 0
    n = 0
    for it in db.q("SELECT * FROM items WHERE kind IN ('film','series')"):
        key = db.norm(it["series_title"] or it["title"])
        if key not in rules:
            continue
        if it["kind"] == "series":
            try:
                n += enqueue_series(it["url"], it["series_title"] or it["title"])[0]
            except Exception as e:  # noqa: BLE001
                log.warning("règle série %s : %s", it["url"], e)
        elif it["status"] == "ok":
            n += enqueue(it["url"], it["title"], "film")
    if config.RECORDER_ENABLED:
        for p in db.q("SELECT * FROM guide WHERE start > ?", (time.time(),)):
            if db.norm(p["title"]) in rules and not guide.is_replay_channel(p["channel"]):
                try:
                    n += plan_recording(p["id"])
                except ValueError:
                    pass
    return n


def refresh_all():
    try:
        sources.refresh_replay()
    except Exception as e:  # noqa: BLE001
        log.exception("replay : %s", e)
    try:
        guide.refresh_guide()
    except Exception as e:  # noqa: BLE001
        log.warning("guide : %s", e)
    try:
        apply_rules()
    except Exception as e:  # noqa: BLE001
        log.exception("règles : %s", e)


def sync_loop():
    while True:
        if config.COPY_MODE == "mytdlp":
            try:
                sync_mytdlp()
            except Exception as e:  # noqa: BLE001
                log.warning("suivi mYtDLP : %s", e)
        time.sleep(30)


def refresh_loop():
    while True:
        refresh_all()
        time.sleep(config.REFRESH_HOURS * 3600)


def start():
    for f in (download_loop, record_loop, refresh_loop, sync_loop):
        threading.Thread(target=f, daemon=True, name=f.__name__).start()
