"""Notes et affiches : TMDb (obligatoire pour cette fonction), OMDb en option (IMDb, Rotten Tomatoes).

Cache SQLite par (titre normalisé, type, année). Un titre introuvable est retenté après 7 jours.
"""
import logging
import re
import time

import requests

from . import config, db

log = logging.getLogger("copietv.ratings")

TMDB_API = "https://api.themoviedb.org/3"
POSTER_BASE = "https://image.tmdb.org/t/p/w185"
RETRY_MISS = 7 * 86400
REFRESH_HIT = 30 * 86400  # notes rafraîchies tous les 30 jours

SCHEMA = """
CREATE TABLE IF NOT EXISTS ratings (
  key TEXT PRIMARY KEY,     -- kind|titre normalisé|année
  kind TEXT,
  tmdb_id INTEGER,
  title TEXT,
  original_title TEXT,
  year INTEGER,
  rating REAL,              -- TMDb, sur 10
  votes INTEGER,
  poster TEXT,              -- URL complète
  overview TEXT,
  imdb_id TEXT,
  imdb_rating REAL,
  rt_score INTEGER,         -- Rotten Tomatoes, %
  fetched_at REAL
);
"""


def enabled():
    return bool(config.TMDB_TOKEN or config.TMDB_API_KEY)


def key(title, kind, year=None):
    return f"{'tv' if kind in ('series', 'episode', 'tv') else 'movie'}|{db.norm(title)}|{year or ''}"


def clean_title(title):
    """Retire les ajouts courants des catalogues : « – Épisode 3 », « (VOST) », « Saison 2 »…"""
    t = re.split(r"\s+[–—-]\s+", title or "", maxsplit=1)[0]
    t = re.sub(r"\((?:vost?f?|vf|vo|version .*?)\)", "", t, flags=re.I)
    t = re.sub(r"\bsaison\s+\d+\b.*$", "", t, flags=re.I)
    return t.strip()


# ------------------------------------------------------------- TMDb

def _tmdb(path, **params):
    headers = {"Accept": "application/json"}
    if config.TMDB_TOKEN:
        headers["Authorization"] = f"Bearer {config.TMDB_TOKEN}"
    else:
        params["api_key"] = config.TMDB_API_KEY
    for attempt in range(3):
        r = requests.get(TMDB_API + path, params=params, headers=headers, timeout=20)
        if r.status_code == 429:  # limite de débit : on patiente
            time.sleep(int(r.headers.get("Retry-After", "2")) + attempt)
            continue
        r.raise_for_status()
        return r.json()
    r.raise_for_status()
    return {}


def best_match(results, title, year=None, kind="movie"):
    """Choisit le résultat : titre identique (fr ou original) puis année proche, puis popularité."""
    nt = db.norm(title)

    def score(r):
        names = [r.get("title") or r.get("name"), r.get("original_title") or r.get("original_name")]
        exact = any(db.norm(n) == nt for n in names if n)
        date = r.get("release_date") or r.get("first_air_date") or ""
        ry = int(date[:4]) if date[:4].isdigit() else None
        year_ok = bool(year and ry and abs(ry - year) <= 1)
        return (exact, year_ok, r.get("vote_count") or 0)

    cands = [r for r in results or [] if r.get("vote_count") is not None]
    if not cands:
        return None
    best = max(cands, key=score)
    exact, year_ok, _ = score(best)
    if not exact and not year_ok:
        return None  # trop incertain : mieux vaut aucune note qu'une note fausse
    return best


def lookup(title, kind="film", year=None):
    """Recherche TMDb (+ OMDb si clé) et renvoie un dict prêt à stocker, ou None."""
    tv = kind in ("series", "episode", "tv")
    q = clean_title(title)
    if not q:
        return None
    params = {"query": q, "language": "fr-FR", "include_adult": "false"}
    if year and not tv:
        params["year"] = year
    res = _tmdb("/search/tv" if tv else "/search/movie", **params).get("results")
    if not res and year:  # l'année du guide est parfois décalée
        params.pop("year", None)
        res = _tmdb("/search/tv" if tv else "/search/movie", **params).get("results")
    m = best_match(res, q, year, "tv" if tv else "movie")
    if not m:
        return None
    date = m.get("release_date") or m.get("first_air_date") or ""
    out = {
        "tmdb_id": m["id"],
        "title": m.get("title") or m.get("name"),
        "original_title": m.get("original_title") or m.get("original_name"),
        "year": int(date[:4]) if date[:4].isdigit() else None,
        "rating": round(m["vote_average"], 1) if m.get("vote_count") else None,
        "votes": m.get("vote_count"),
        "poster": POSTER_BASE + m["poster_path"] if m.get("poster_path") else None,
        "overview": (m.get("overview") or "")[:600],
        "imdb_id": None, "imdb_rating": None, "rt_score": None,
    }
    if config.OMDB_API_KEY:
        try:
            ext = _tmdb(f"/{'tv' if tv else 'movie'}/{m['id']}/external_ids")
            out["imdb_id"] = ext.get("imdb_id")
            if out["imdb_id"]:
                out.update(omdb(out["imdb_id"]))
        except Exception as e:  # noqa: BLE001
            log.warning("OMDb %s : %s", q, e)
    return out


def omdb(imdb_id):
    r = requests.get("https://www.omdbapi.com/", params={"i": imdb_id, "apikey": config.OMDB_API_KEY}, timeout=20)
    r.raise_for_status()
    d = r.json()
    out = {}
    try:
        out["imdb_rating"] = float(d.get("imdbRating"))
    except (TypeError, ValueError):
        pass
    for rt in d.get("Ratings") or []:
        if rt.get("Source") == "Rotten Tomatoes":
            m = re.match(r"(\d+)%", rt.get("Value", ""))
            if m:
                out["rt_score"] = int(m.group(1))
    return out


# ------------------------------------------------------------- cache

def ensure_schema():
    with db._lock:
        db.con().executescript(SCHEMA)


def cached(k):
    r = db.q("SELECT * FROM ratings WHERE key=?", (k,))
    return r[0] if r else None


def store(k, kind, data):
    cols = ["key", "kind", "fetched_at"] + list(data or {})
    vals = [k, kind, time.time()] + list((data or {}).values())
    db.x(f"INSERT OR REPLACE INTO ratings ({', '.join(cols)}) VALUES ({', '.join('?' * len(cols))})", vals)


def wanted():
    """(titre, type, année) à rechercher : films et séries du replay et du programme TV."""
    seen, out = set(), []
    rows = db.q("SELECT title, series_title, kind, year FROM items WHERE kind IN ('film','series')")
    rows += db.q("SELECT title, NULL AS series_title, kind, year FROM guide ORDER BY start")
    for r in rows:
        t = r["series_title"] or r["title"]
        k = key(clean_title(t), r["kind"], r["year"])
        if k not in seen:
            seen.add(k)
            out.append((k, clean_title(t), r["kind"], r["year"]))
    return out


def enrich(limit=None):
    """Complète le cache ; renvoie le nombre de recherches faites."""
    if not enabled():
        return 0
    ensure_schema()
    limit = limit or config.RATINGS_MAX
    now, n = time.time(), 0
    for k, title, kind, year in wanted():
        if n >= limit:
            break
        c = cached(k)
        if c and ((c["tmdb_id"] and now - c["fetched_at"] < REFRESH_HIT) or
                  (not c["tmdb_id"] and now - c["fetched_at"] < RETRY_MISS)):
            continue
        try:
            data = lookup(title, kind, year)
        except requests.HTTPError as e:
            if e.response is not None and e.response.status_code == 401:
                log.error("TMDb refuse la clé (401) : vérifiez TMDB_TOKEN / TMDB_API_KEY")
                return n
            log.warning("TMDb %s : %s", title, e)
            continue
        except Exception as e:  # noqa: BLE001
            log.warning("TMDb %s : %s", title, e)
            continue
        store(k, "tv" if kind in ("series", "episode") else "movie", data)
        n += 1
        time.sleep(0.25)  # ~4 requêtes/s, sous la limite de TMDb
    log.info("notes : %d recherches", n)
    return n


def attach(rows, title_field="title"):
    """Ajoute rating, votes, poster, imdb_rating, rt_score… à chaque ligne (films et séries)."""
    if not enabled():
        return rows
    ensure_schema()
    cache = {r["key"]: r for r in db.q("SELECT * FROM ratings WHERE tmdb_id IS NOT NULL")}
    for r in rows:
        t = clean_title(r.get("series_title") or r.get(title_field))
        c = cache.get(key(t, r.get("kind"), r.get("year"))) or cache.get(key(t, r.get("kind")))
        if c:
            r.update({f: c[f] for f in ("tmdb_id", "rating", "votes", "poster", "imdb_rating", "rt_score",
                                        "overview")})
            r["tmdb_kind"] = c["kind"]
            if not r.get("year"):
                r["year"] = c["year"]
    return rows
