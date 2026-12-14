"""Mode « courses » : l'utilisateur coche des films du programme, TvRegister s'occupe du reste.

Pour chaque commande :
  1. replay sans DRM déjà disponible  -> copie yt-dlp ;
  2. chaîne à replay (Arte, France TV) -> attente du replay ; enregistrement Freebox en secours si la chaîne est lisible ;
  3. autre chaîne lisible par la Freebox -> enregistrement, détection de la pub (Comskip), contrôle, coupe.

Statuts : waiting_replay, planned, recording, detecting, review, cutting, downloading, done, error.
"""
import json
import logging
import os
import re
import shutil
import subprocess
import threading
import time

from . import config, db, guide, worker

log = logging.getLogger("copietv.orders")

SCHEMA = """
CREATE TABLE IF NOT EXISTS orders (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  prog_id TEXT UNIQUE,
  title TEXT,
  year INTEGER,
  channel TEXT,
  start REAL,
  stop REAL,
  route TEXT,              -- replay | replay_wait | freebox
  status TEXT,
  rec_job INTEGER,         -- tâche d'enregistrement (jobs.id)
  dl_job INTEGER,          -- tâche de copie replay (jobs.id)
  ts_path TEXT,            -- enregistrement brut
  ads TEXT,                -- JSON [[début, fin], …] : pubs détectées (s)
  keep TEXT,               -- JSON [[début, fin], …] : segments conservés (s)
  duration REAL,           -- durée de l'enregistrement (s)
  final_path TEXT,
  note TEXT,
  created REAL,
  updated REAL
);
"""

ACTIVE = ("waiting_replay", "planned", "recording", "detecting", "review", "cutting", "downloading")
_detect_q, _cut_q = [], []
_wake = threading.Event()


def ensure_schema():
    with db._lock:
        db.con().executescript(SCHEMA)


def _upd(oid, **f):
    f["updated"] = time.time()
    db.x(f"UPDATE orders SET {', '.join(k + '=?' for k in f)} WHERE id=?", list(f.values()) + [oid])


def get(oid):
    r = db.q("SELECT * FROM orders WHERE id=?", (oid,))
    return r[0] if r else None


# ------------------------------------------------------------- passer commande

def replay_match(title):
    """Replay sans DRM déjà vérifié pour ce titre."""
    n = db.norm(title)
    for r in db.q("SELECT url, title FROM items WHERE kind='film' AND status='ok'"):
        if db.norm(r["title"]) == n:
            return r
    return None


def place(prog_id):
    """Commande un programme du guide. Renvoie la commande."""
    ensure_schema()
    old = db.q("SELECT * FROM orders WHERE prog_id=?", (prog_id,))
    if old:
        return old[0]
    p = db.q("SELECT * FROM guide WHERE id=?", (prog_id,))
    if not p:
        raise ValueError("programme inconnu")
    p = p[0]
    now = time.time()
    db.x("INSERT INTO orders (prog_id, title, year, channel, start, stop, status, created, updated) "
         "VALUES (?,?,?,?,?,?,?,?,?)",
         (prog_id, p["title"], p["year"], p["channel"], p["start"], p["stop"], "planned", now, now))
    o = db.q("SELECT * FROM orders WHERE prog_id=?", (prog_id,))[0]

    hit = replay_match(p["title"])
    if hit:
        worker.enqueue(hit["url"], p["title"], "film")
        job = db.q("SELECT id FROM jobs WHERE url=? AND kind='download'", (hit["url"],))
        _upd(o["id"], route="replay", status="downloading", dl_job=job[0]["id"] if job else None,
             note="copie depuis le replay")
        return get(o["id"])

    rec = None
    if guide.freebox_stream(p["channel"]):
        rec = worker.plan_recording(prog_id)
    if guide.is_replay_channel(p["channel"]):
        _upd(o["id"], route="replay_wait", status="waiting_replay", rec_job=rec,
             note="attente du replay" + (" ; enregistrement Freebox en secours" if rec else ""))
    elif rec:
        _upd(o["id"], route="freebox", status="planned", rec_job=rec, note="enregistrement Freebox planifié")
    else:
        db.x("DELETE FROM orders WHERE id=?", (o["id"],))
        raise ValueError(f"« {p['title']} » : ni replay, ni chaîne lisible par la Freebox")
    return get(o["id"])


def cancel(oid):
    o = get(oid)
    if not o:
        return False
    for jid in (o["rec_job"], o["dl_job"]):
        if jid:
            db.x("DELETE FROM jobs WHERE id=? AND status IN ('planned','queued')", (jid,))
    db.x("DELETE FROM orders WHERE id=?", (oid,))
    return True


def conflicts():
    """Enregistrements Freebox simultanés au-delà de la limite de la box : {prog_id: nb de flux}."""
    recs = db.q("SELECT o.prog_id, j.start, j.stop FROM orders o JOIN jobs j ON j.id=o.rec_job "
                "WHERE j.status IN ('planned','running')")
    out = {}
    for r in recs:
        n = sum(1 for x in recs if x["start"] < r["stop"] and x["stop"] > r["start"])
        if n > config.FREEBOX_MAX_STREAMS:
            out[r["prog_id"]] = n
    return out


# ------------------------------------------------------------- suivi

def _job(jid):
    r = db.q("SELECT * FROM jobs WHERE id=?", (jid,)) if jid else []
    return r[0] if r else None


def advance():
    """Fait progresser toutes les commandes actives (appelé toutes les 30 s)."""
    ensure_schema()
    now = time.time()
    for o in db.q(f"SELECT * FROM orders WHERE status IN ({','.join('?' * len(ACTIVE))})", ACTIVE):
        dl, rec = _job(o["dl_job"]), _job(o["rec_job"])

        # replay arrivé pendant l'attente : on le préfère à l'enregistrement
        if o["status"] == "waiting_replay" and not dl:
            hit = replay_match(o["title"])
            if hit:
                worker.enqueue(hit["url"], o["title"], "film")
                j = db.q("SELECT id FROM jobs WHERE url=? AND kind='download'", (hit["url"],))
                _upd(o["id"], dl_job=j[0]["id"] if j else None, status="downloading", note="copie depuis le replay")
                if rec and rec["status"] == "planned":
                    db.x("DELETE FROM jobs WHERE id=?", (rec["id"],))
                continue

        if o["status"] == "downloading" and dl:
            if dl["status"] == "done":
                _upd(o["id"], status="done", note="copié depuis le replay")
                if o["ts_path"]:
                    _remove(o["ts_path"])
            elif dl["status"] == "error":
                if o["ts_path"]:
                    _upd(o["id"], status="detecting", note="replay en échec : enregistrement utilisé")
                    _detect_q.append(o["id"])
                elif rec and rec["status"] in ("planned", "running"):
                    _upd(o["id"], status="planned", note="replay en échec : enregistrement Freebox")
                else:
                    _upd(o["id"], status="error", note="replay en échec : " + (dl["error"] or "")[:200])
            continue

        if rec:
            if rec["status"] == "running" and o["status"] in ("planned", "waiting_replay"):
                _upd(o["id"], status="recording" if o["status"] == "planned" else o["status"])
            elif rec["status"] == "done" and not o["ts_path"]:
                _upd(o["id"], ts_path=rec["output"])
                if o["status"] == "waiting_replay":
                    # on garde l'enregistrement de côté ; le replay reste prioritaire pendant REPLAY_WAIT_DAYS
                    pass
                else:
                    _upd(o["id"], status="detecting")
                    _detect_q.append(o["id"])
                    _wake.set()
            elif rec["status"] == "error" and o["status"] in ("planned", "recording"):
                _upd(o["id"], status="error", note="enregistrement en échec : " + (rec["error"] or "")[:200])

        # replay attendu trop longtemps : on bascule sur l'enregistrement s'il existe
        if o["status"] == "waiting_replay" and now > o["stop"] + config.REPLAY_WAIT_DAYS * 86400:
            o = get(o["id"])
            if o["ts_path"]:
                _upd(o["id"], status="detecting", note="pas de replay : enregistrement utilisé")
                _detect_q.append(o["id"])
                _wake.set()
            else:
                _upd(o["id"], status="error", note="pas de replay et pas d'enregistrement")

    # reprise après redémarrage
    for o in db.q("SELECT id, status FROM orders WHERE status IN ('detecting','cutting')"):
        q = _detect_q if o["status"] == "detecting" else _cut_q
        if o["id"] not in q:
            q.append(o["id"])
            _wake.set()


# ------------------------------------------------------------- détection de la pub

def probe_duration(path):
    r = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", path],
                       capture_output=True, text=True, timeout=120)
    try:
        return float(r.stdout.strip())
    except ValueError:
        return None


def parse_edl(text):
    """EDL de Comskip : « début fin type » par ligne (secondes)."""
    out = []
    for line in text.splitlines():
        parts = line.split()
        if len(parts) >= 2:
            try:
                a, b = float(parts[0]), float(parts[1])
            except ValueError:
                continue
            if b > a:
                out.append([round(a, 2), round(b, 2)])
    return out


def keep_segments(ads, duration, film_start, film_end, min_len=30):
    """Segments à garder : [début du film, fin du film] moins les pubs ; segments trop courts écartés."""
    segs = [[max(0.0, film_start), min(duration, film_end)]]
    for a, b in sorted(ads):
        nxt = []
        for s, e in segs:
            if b <= s or a >= e:
                nxt.append([s, e])
                continue
            if a > s:
                nxt.append([s, a])
            if b < e:
                nxt.append([b, e])
        segs = nxt
    return [[round(s, 2), round(e, 2)] for s, e in segs if e - s >= min_len]


def detect(oid):
    o = get(oid)
    ts = o["ts_path"]
    if not ts or not os.path.exists(ts):
        _upd(oid, status="error", note="enregistrement introuvable")
        return
    duration = probe_duration(ts) or (o["stop"] - o["start"] + (config.RECORD_MARGIN_BEFORE + config.RECORD_MARGIN_AFTER) * 60)
    # horaires annoncés, relatifs au début de l'enregistrement (qui démarre RECORD_MARGIN_BEFORE min plus tôt)
    film_start = config.RECORD_MARGIN_BEFORE * 60 - 60
    film_end = film_start + 60 + (o["stop"] - o["start"]) + config.RECORD_TAIL_EXTRA * 60
    ads, note = [], ""
    if shutil.which(config.COMSKIP_BIN):
        workdir = os.path.join(config.DATA_DIR, "comskip", str(oid))
        os.makedirs(workdir, exist_ok=True)
        cmd = [config.COMSKIP_BIN, "--quiet", f"--ini={config.COMSKIP_INI}", f"--output={workdir}", ts]
        log.info("comskip : %s", " ".join(cmd))
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=6 * 3600)
        edl = os.path.join(workdir, os.path.splitext(os.path.basename(ts))[0] + ".edl")
        if os.path.exists(edl):
            with open(edl, encoding="utf-8", errors="replace") as f:
                ads = parse_edl(f.read())
            note = f"{len(ads)} coupure(s) pub détectée(s)"
        elif r.returncode == 1:
            note = "aucune pub détectée"
        else:
            note = f"Comskip en échec ({r.returncode}) : seules les marges sont coupées"
    else:
        note = "Comskip absent : seules les marges sont coupées"
    keep = keep_segments(ads, duration, film_start, film_end)
    _upd(oid, ads=json.dumps(ads), keep=json.dumps(keep), duration=duration, note=note,
         status="cutting" if config.AUTO_CUT else "review")
    if config.AUTO_CUT:
        _cut_q.append(oid)


# ------------------------------------------------------------- coupe

def final_path(o):
    name = worker.safe(o["title"]) + (f" ({o['year']})" if o["year"] else "")
    return os.path.join(config.FILMS_DIR, name, name + ".mkv")


def cut(oid):
    o = get(oid)
    keep = json.loads(o["keep"] or "[]")
    if not keep:
        _upd(oid, status="review", note="aucun segment à garder : vérifiez les coupures")
        return
    tmp = os.path.join(config.DATA_DIR, "cut", str(oid))
    shutil.rmtree(tmp, ignore_errors=True)
    os.makedirs(tmp)
    parts = []
    for i, (a, b) in enumerate(keep):
        part = os.path.join(tmp, f"{i:03d}.ts")
        # -ss avant -i : recherche rapide sur l'image clé précédente ; copie sans réencodage
        cmd = ["ffmpeg", "-nostdin", "-loglevel", "error", "-ss", str(a), "-i", o["ts_path"], "-t", str(b - a),
               "-map", "0:v:0", "-map", "0:a?", "-c", "copy", "-avoid_negative_ts", "make_zero", "-y", part]
        subprocess.run(cmd, check=True, capture_output=True, timeout=3600)
        parts.append(part)
    lst = os.path.join(tmp, "list.txt")
    with open(lst, "w", encoding="utf-8") as f:
        f.writelines(f"file '{p}'\n" for p in parts)
    out = final_path(o)
    os.makedirs(os.path.dirname(out), exist_ok=True)
    cmd = ["ffmpeg", "-nostdin", "-loglevel", "error", "-f", "concat", "-safe", "0", "-i", lst,
           "-map", "0", "-c", "copy", "-y", out]
    subprocess.run(cmd, check=True, capture_output=True, timeout=3600)
    shutil.rmtree(tmp, ignore_errors=True)
    total = sum(b - a for a, b in keep)
    _upd(oid, status="done", final_path=out, note=f"film de {int(total // 60)} min, sans pub")


def _remove(path):
    try:
        os.remove(path)
    except OSError:
        pass


def cleanup():
    """Enregistrements bruts supprimés KEEP_RAW_DAYS jours après la fin de la commande."""
    limit = time.time() - config.KEEP_RAW_DAYS * 86400
    for o in db.q("SELECT id, ts_path FROM orders WHERE status='done' AND ts_path IS NOT NULL AND updated < ?",
                  (limit,)):
        _remove(o["ts_path"])
        _upd(o["id"], ts_path=None)


def frame(oid, t):
    """Vignette JPEG de l'enregistrement à l'instant t (s), mise en cache."""
    o = get(oid)
    if not o or not o["ts_path"] or not os.path.exists(o["ts_path"]):
        return None
    t = max(0, int(t))
    d = os.path.join(config.DATA_DIR, "frames", str(oid))
    os.makedirs(d, exist_ok=True)
    path = os.path.join(d, f"{t}.jpg")
    if not os.path.exists(path):
        subprocess.run(["ffmpeg", "-nostdin", "-loglevel", "error", "-ss", str(t), "-i", o["ts_path"],
                        "-frames:v", "1", "-vf", "scale=320:-2", "-y", path], capture_output=True, timeout=60)
    return path if os.path.exists(path) else None


def set_keep(oid, keep):
    clean = []
    for s in keep:
        a, b = float(s[0]), float(s[1])
        if b - a >= 1:
            clean.append([round(a, 2), round(b, 2)])
    clean.sort()
    if not re.match(r"^(review|error|done)$", get(oid)["status"] or ""):
        raise ValueError("commande non modifiable à ce stade")
    _upd(oid, keep=json.dumps(clean))
    return clean


def validate(oid):
    o = get(oid)
    if o["status"] not in ("review", "error", "done") or not o["ts_path"]:
        raise ValueError("rien à couper")
    _upd(oid, status="cutting")
    _cut_q.append(oid)
    _wake.set()


# ------------------------------------------------------------- boucles

def media_loop():
    """Une seule détection ou coupe à la fois (le NAS a peu de cœurs)."""
    while True:
        oid = _cut_q.pop(0) if _cut_q else (_detect_q.pop(0) if _detect_q else None)
        if oid is None:
            _wake.wait(30)
            _wake.clear()
            continue
        o = get(oid)
        if not o:
            continue
        try:
            if o["status"] == "cutting":
                cut(oid)
            elif o["status"] == "detecting":
                detect(oid)
        except Exception as e:  # noqa: BLE001
            log.exception("commande %s", oid)
            _upd(oid, status="error", note=str(e)[-300:])


def advance_loop():
    while True:
        try:
            advance()
            cleanup()
        except Exception as e:  # noqa: BLE001
            log.warning("commandes : %s", e)
        time.sleep(30)


def start():
    ensure_schema()
    for f in (advance_loop, media_loop):
        threading.Thread(target=f, daemon=True, name=f.__name__).start()
