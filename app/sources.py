"""Catalogues replay (Arte, france.tv) et vérification de copiabilité par yt-dlp."""
import html
import logging
import re
import time
from urllib.parse import urljoin, urlparse

import requests

from . import config, db

log = logging.getLogger("copietv.sources")

S = requests.Session()
S.headers.update({"User-Agent": config.USER_AGENT, "Accept-Language": "fr-FR,fr;q=0.9"})

ARTE_ID = re.compile(r"/videos/((?:\d{6}-\d{3}-[A-Z])|(?:RC-\d{6}))(?:/|$)")


def get(url, **kw):
    r = S.get(url, timeout=30, **kw)
    r.raise_for_status()
    return r


def humanize(slug):
    slug = re.sub(r"^\d+-", "", slug)
    slug = slug.replace(".html", "").replace("-", " ").strip()
    return slug[:1].upper() + slug[1:]


# ----------------------------------------------------------------- Arte

def arte_kind(program_id, kind_code=""):
    kind_code = (kind_code or "").upper()
    if program_id.startswith("RC-") or kind_code in ("TV_SERIES", "COLLECTION", "SERIES"):
        return "series"
    m = re.match(r"\d{6}-(\d{3})-[A-Z]", program_id)
    if m and m.group(1) != "000":
        return "episode"
    return "film"


def _walk(obj):
    if isinstance(obj, dict):
        yield obj
        for v in obj.values():
            yield from _walk(v)
    elif isinstance(obj, list):
        for v in obj:
            yield from _walk(v)


def parse_arte_json(data):
    """Extrait les programmes d'une réponse emac (structure parcourue de façon tolérante)."""
    out, nexts = {}, []
    for d in _walk(data):
        pid = d.get("programId")
        url = d.get("url")
        if isinstance(pid, str) and isinstance(url, str) and d.get("title") and ARTE_ID.search(url + "/"):
            url = urljoin("https://www.arte.tv/", url)
            kind_code = (d.get("kind") or {}).get("code") if isinstance(d.get("kind"), dict) else d.get("kind")
            avail = d.get("availability") or {}
            img = ""
            mainimg = d.get("mainImage") or {}
            if isinstance(mainimg, dict):
                img = (mainimg.get("url") or "").replace("__SIZE__", "400x225")
            title = d.get("title") or ""
            sub = d.get("subtitle") or ""
            k = arte_kind(pid, kind_code)
            out[url] = {
                "url": url,
                "source": "arte",
                "kind": k,
                "title": f"{title} – {sub}" if (sub and k == "episode") else title,
                "series_title": title if k == "series" else None,
                "duration": d.get("duration") if isinstance(d.get("duration"), int) else None,
                "thumb": img or None,
                "available_until": avail.get("end") if isinstance(avail, dict) else None,
            }
        pag = d.get("pagination")
        if isinstance(pag, dict):
            nxt = (pag.get("links") or {}).get("next")
            if isinstance(nxt, str) and nxt:
                nexts.append(nxt)
    return list(out.values()), nexts


def _arte_next_url(nxt):
    u = urljoin("https://www.arte.tv/", nxt)
    if "/api/emac/" in u and "/api/rproxy/" not in u:
        u = u.replace("/api/emac/", "/api/rproxy/emac/")
    return u


def fetch_arte():
    items = {}
    for page in config.ARTE_EMAC_PAGES:
        url = f"https://www.arte.tv/api/rproxy/emac/v4/{config.ARTE_LANG}/web/pages/{page}/"
        seen, queue, n = set(), [url], 0
        while queue and n < config.ARTE_MAX_PAGES:
            u = queue.pop(0)
            if u in seen:
                continue
            seen.add(u)
            n += 1
            try:
                found, nexts = parse_arte_json(get(u).json())
            except Exception as e:  # noqa: BLE001
                log.warning("Arte emac %s : %s", u, e)
                break
            for it in found:
                items.setdefault(it["url"], it)
            queue += [_arte_next_url(x) for x in nexts]
    if not items:  # repli : pages HTML, liens extraits
        for page in config.ARTE_HTML_PAGES:
            try:
                for it in parse_arte_html(get(page).text):
                    items.setdefault(it["url"], it)
            except Exception as e:  # noqa: BLE001
                log.warning("Arte HTML %s : %s", page, e)
    return list(items.values())


def parse_arte_html(text):
    out = {}
    for m in re.finditer(r'href="(https://www\.arte\.tv/fr/videos/((?:\d{6}-\d{3}-[A-Z])|(?:RC-\d{6}))/([\w-]+)/?)"', text):
        url, pid, slug = m.groups()
        k = arte_kind(pid)
        out[url] = {"url": url, "source": "arte", "kind": k, "title": humanize(slug),
                    "series_title": humanize(slug) if k == "series" else None}
    return list(out.values())


# ------------------------------------------------------------- france.tv

FTV_CHANNELS = ("france-2", "france-3", "france-4", "france-5", "slash", "la1ere", "france-tv")
_FTV_LINK = re.compile(r'<a\b([^>]*?)href="((?:https://www\.france\.tv)?/[^"#?]+)"([^>]*)>', re.I)
_ATTR = re.compile(r'(?:aria-label|title)="([^"]+)"', re.I)


def ftv_program_prefix(path):
    """/france-2/ma-serie/saison-2/123-ep.html -> /france-2/ma-serie/"""
    parts = [p for p in path.split("/") if p]
    parts = parts[:-1] if parts and parts[-1].endswith(".html") else parts
    parts = [p for p in parts if not re.match(r"saison-\d+$", p)]
    if len(parts) >= 2:
        return "/" + "/".join(parts[:2]) + "/"
    return None


def parse_ftv_html(text, page_url):
    is_films = "/films" in urlparse(page_url).path
    out = {}
    for m in _FTV_LINK.finditer(text):
        attrs = m.group(1) + m.group(3)
        path = urlparse(m.group(2)).path
        url = urljoin("https://www.france.tv/", path)
        label = _ATTR.search(attrs)
        label = html.unescape(label.group(1)).strip() if label else ""
        if path.endswith(".html"):
            if path.endswith("/direct.html"):
                continue
            slug = path.rsplit("/", 1)[-1]
            is_ep = "/saison-" in path or (not is_films and ftv_program_prefix(path) and
                                           path.split("/")[1] in FTV_CHANNELS)
            prefix = ftv_program_prefix(path)
            out[url] = {
                "url": url, "source": "francetv",
                "kind": "episode" if is_ep else "film",
                "title": label or humanize(slug),
                "series_url": urljoin("https://www.france.tv/", prefix) if (is_ep and prefix) else None,
            }
        else:
            parts = [p for p in path.split("/") if p]
            if len(parts) == 2 and parts[0] in FTV_CHANNELS and parts[1] not in ("direct", "programme-tv"):
                out.setdefault(url, {
                    "url": url, "source": "francetv", "kind": "series",
                    "title": label or humanize(parts[1]), "series_title": label or humanize(parts[1]),
                })
    # séries déduites des épisodes
    for it in list(out.values()):
        su = it.get("series_url")
        if su and su not in out:
            slug = [p for p in urlparse(su).path.split("/") if p][-1]
            out[su] = {"url": su, "source": "francetv", "kind": "series",
                       "title": humanize(slug), "series_title": humanize(slug)}
    return list(out.values())


def fetch_ftv():
    items = {}
    for page in config.FTV_PAGES:
        try:
            for it in parse_ftv_html(get(page).text, page):
                items.setdefault(it["url"], it)
        except Exception as e:  # noqa: BLE001
            log.warning("france.tv %s : %s", page, e)
    return list(items.values())


def expand_ftv_series(series_url, max_pages=12):
    """Tous les épisodes .html d'un programme france.tv (pages saison comprises)."""
    prefix = urlparse(series_url).path
    todo, seen, eps = [series_url], set(), {}
    while todo and len(seen) < max_pages:
        u = todo.pop(0)
        if u in seen:
            continue
        seen.add(u)
        try:
            text = get(u).text
        except Exception as e:  # noqa: BLE001
            log.warning("france.tv série %s : %s", u, e)
            continue
        for m in _FTV_LINK.finditer(text):
            path = urlparse(m.group(2)).path
            if not path.startswith(prefix):
                continue
            full = urljoin("https://www.france.tv/", path)
            if path.endswith(".html"):
                label = _ATTR.search(m.group(1) + m.group(3))
                eps[full] = html.unescape(label.group(1)) if label else humanize(path.rsplit("/", 1)[-1])
            elif re.search(r"/saison-\d+/?$", path):
                todo.append(full)
    return [{"url": u, "title": t} for u, t in eps.items()]


# ------------------------------------------------------------- yt-dlp

def _ydl(extra=None):
    import yt_dlp
    opts = {"quiet": True, "no_warnings": True, "skip_download": True, "noplaylist": True,
            "format": config.YTDLP_FORMAT, "http_headers": {"User-Agent": config.USER_AGENT}}
    opts.update(extra or {})
    return yt_dlp.YoutubeDL(opts)


def verify(url):
    """Teste par yt-dlp (sans télécharger) : ok / drm / error, et récupère les métadonnées."""
    try:
        with _ydl() as y:
            info = y.extract_info(url, download=False)
    except Exception as e:  # noqa: BLE001
        msg = str(e)
        status = "drm" if "DRM" in msg else "error"
        return {"status": status, "status_msg": msg[-300:]}
    year = info.get("release_year")
    if not year and info.get("upload_date"):
        year = None  # date de mise en ligne ≠ année du film
    return {
        "status": "ok", "status_msg": f"{info.get('height') or '?'}p",
        "duration": int(info["duration"]) if info.get("duration") else None,
        "thumb": info.get("thumbnail"),
        "year": year,
        "season": info.get("season_number"),
        "episode": info.get("episode_number"),
    }


def expand_series(url):
    """Liste des épisodes d'une série (Arte : playlist yt-dlp RC-… ; france.tv : pages programme)."""
    if "france.tv" in url:
        return expand_ftv_series(url)
    with _ydl({"extract_flat": "in_playlist", "noplaylist": False}) as y:
        info = y.extract_info(url, download=False)
    return [{"url": e.get("url"), "title": e.get("title") or e.get("id")}
            for e in (info.get("entries") or []) if e and e.get("url")]


# ------------------------------------------------------------- rafraîchissement

def refresh_replay():
    t0 = time.time()
    total = 0
    for fetch in (fetch_arte, fetch_ftv):
        try:
            found = fetch()
        except Exception as e:  # noqa: BLE001
            log.exception("catalogue : %s", e)
            continue
        for it in found:
            db.upsert_item(it)
        total += len(found)
    # éléments disparus des catalogues depuis plus de 2 jours : supprimés
    db.x("DELETE FROM items WHERE last_seen < ?", (time.time() - 2 * 86400,))
    verify_pending(config.VERIFY_MAX)
    db.set_meta("replay_refreshed", time.time())
    log.info("replay : %d éléments en %.0f s", total, time.time() - t0)
    return total


def verify_pending(limit):
    """Vérifie films et épisodes jamais testés (ou testés il y a plus de 3 jours)."""
    rows = db.q(
        "SELECT url FROM items WHERE kind IN ('film','episode') AND "
        "(checked_at IS NULL OR checked_at < ?) ORDER BY checked_at IS NOT NULL, first_seen DESC LIMIT ?",
        (time.time() - 3 * 86400, limit),
    )
    for r in rows:
        res = verify(r["url"])
        res["checked_at"] = time.time()
        sets = ", ".join(f"{k}=COALESCE(?, {k})" if k not in ("status", "status_msg", "checked_at")
                         else f"{k}=?" for k in res)
        db.x(f"UPDATE items SET {sets} WHERE url=?", list(res.values()) + [r["url"]])
    return len(rows)
