"""Programme TV (XMLTV) et playlist Freebox."""
import gzip
import hashlib
import io
import logging
import re
import time
import zipfile
from datetime import datetime
import xml.etree.ElementTree as ET

from . import config, db
from .sources import get

log = logging.getLogger("copietv.guide")


def parse_xmltv_time(s):
    # 20261214205500 +0100
    s = s.strip()
    if len(s) > 14:
        return datetime.strptime(s[:20], "%Y%m%d%H%M%S %z").timestamp()
    return datetime.strptime(s, "%Y%m%d%H%M%S").timestamp()  # heure locale du conteneur


def classify(categories, duration_min):
    cats = " ".join(c.lower() for c in categories)
    if any(w in cats for w in ("série", "serie", "feuilleton", "saga")):
        return "series"
    if "film" in cats and duration_min >= config.FILM_MIN_MINUTES * 0.5:  # film, téléfilm, film d'animation
        return "film"
    return None


def _open_xml(raw):
    if raw[:2] == b"\x1f\x8b":
        return io.BytesIO(gzip.decompress(raw))
    if raw[:2] == b"PK":
        z = zipfile.ZipFile(io.BytesIO(raw))
        name = next(n for n in z.namelist() if n.endswith(".xml"))
        return io.BytesIO(z.read(name))
    return io.BytesIO(raw)


def parse_xmltv(fh, now=None, days=None):
    now = now or time.time()
    horizon = now + (days or config.GUIDE_DAYS) * 86400
    channels, progs = {}, []
    for _, el in ET.iterparse(fh, events=("end",)):
        if el.tag == "channel":
            name = el.findtext("display-name") or el.get("id")
            channels[el.get("id")] = name
            el.clear()
        elif el.tag == "programme":
            try:
                start = parse_xmltv_time(el.get("start"))
                stop = parse_xmltv_time(el.get("stop")) if el.get("stop") else start + 3600
            except Exception:  # noqa: BLE001
                el.clear()
                continue
            if stop < now or start > horizon:
                el.clear()
                continue
            cats = [c.text or "" for c in el.findall("category")]
            kind = classify(cats, (stop - start) / 60)
            if kind:
                title = el.findtext("title") or ""
                ch = el.get("channel")
                ep = ""
                for en in el.findall("episode-num"):
                    if en.get("system") == "onscreen" or not ep:
                        ep = (en.text or "").strip()
                year = el.findtext("date") or ""
                m = re.match(r"(\d{4})", year)
                progs.append({
                    "id": hashlib.sha1(f"{ch}{start}{title}".encode()).hexdigest()[:16],
                    "channel_id": ch,
                    "start": start, "stop": stop, "title": title,
                    "sub_title": el.findtext("sub-title") or "",
                    "category": ", ".join(c for c in cats if c),
                    "kind": kind, "episode": ep,
                    "year": int(m.group(1)) if m else None,
                    "descr": (el.findtext("desc") or "")[:600],
                })
            el.clear()
    for p in progs:
        p["channel"] = channels.get(p["channel_id"], p["channel_id"])
    return progs


def refresh_guide():
    raw = get(config.XMLTV_URL).content
    progs = parse_xmltv(_open_xml(raw))
    with db._lock:
        db.con().execute("DELETE FROM guide")
        db.con().executemany(
            "INSERT OR REPLACE INTO guide (id, channel_id, channel, start, stop, title, sub_title, category, "
            "kind, episode, year, descr) VALUES (:id,:channel_id,:channel,:start,:stop,:title,:sub_title,"
            ":category,:kind,:episode,:year,:descr)", progs)
        db.con().commit()
    db.set_meta("guide_refreshed", time.time())
    log.info("guide : %d films/séries", len(progs))
    return len(progs)


# ------------------------------------------------------------- Freebox

def chan_norm(s):
    s = db.norm(s or "")
    s = re.sub(r"\b(hd|fhd|uhd|4k|sd|fr)\b", " ", s)
    return re.sub(r"\s+", "", s)


def parse_m3u(text):
    """{nom normalisé: url} ; garde le premier flux (souvent HD) par chaîne."""
    out, name = {}, None
    for line in text.splitlines():
        line = line.strip()
        if line.startswith("#EXTINF"):
            name = line.split(",", 1)[-1]
            name = re.sub(r"^\d+\s*-\s*", "", name)  # « 2 - France 2 (HD) »
            name = re.sub(r"\((?:hd|sd|bas débit|standard|auto|ld)\)", "", name, flags=re.I).strip()
        elif line and not line.startswith("#") and name:
            out.setdefault(chan_norm(name), {"name": name, "url": line})
            name = None
    return out


_freebox_cache = {"t": 0, "map": {}}


def freebox_channels():
    if time.time() - _freebox_cache["t"] > 6 * 3600:
        try:
            r = get(config.FREEBOX_PLAYLIST)
            r.encoding = r.encoding or "utf-8"
            _freebox_cache["map"] = parse_m3u(r.text)
        except Exception as e:  # noqa: BLE001
            log.warning("playlist Freebox inaccessible : %s", e)
        _freebox_cache["t"] = time.time()
    return _freebox_cache["map"]


def freebox_stream(channel_name):
    return freebox_channels().get(chan_norm(channel_name))


def is_replay_channel(channel_name):
    n = db.norm(channel_name)
    return any(n == db.norm(c) or n.startswith(db.norm(c) + " ") for c in config.REPLAY_CHANNELS)
