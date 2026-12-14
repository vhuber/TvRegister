"""Stockage SQLite."""
import os
import sqlite3
import threading
import time
import unicodedata
import re

from . import config

_lock = threading.RLock()

SCHEMA = """
CREATE TABLE IF NOT EXISTS items (
  url TEXT PRIMARY KEY,
  source TEXT,            -- arte | francetv
  kind TEXT,              -- film | series | episode
  title TEXT,
  series_title TEXT,
  series_url TEXT,
  season INTEGER,
  episode INTEGER,
  year INTEGER,
  duration INTEGER,       -- secondes
  thumb TEXT,
  available_until TEXT,
  status TEXT DEFAULT 'unknown',   -- unknown | ok | drm | error
  status_msg TEXT,
  checked_at REAL,
  first_seen REAL,
  last_seen REAL
);
CREATE TABLE IF NOT EXISTS guide (
  id TEXT PRIMARY KEY,
  channel_id TEXT,
  channel TEXT,
  start REAL,
  stop REAL,
  title TEXT,
  sub_title TEXT,
  category TEXT,
  kind TEXT,              -- film | series
  episode TEXT,
  year INTEGER,
  descr TEXT
);
CREATE TABLE IF NOT EXISTS rules (
  title_norm TEXT PRIMARY KEY,
  title TEXT,
  kind TEXT,
  created REAL
);
CREATE TABLE IF NOT EXISTS jobs (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  url TEXT,
  title TEXT,
  kind TEXT,              -- download | record
  target TEXT,            -- film | series
  series_title TEXT,
  start REAL,             -- enregistrements : début (marge incluse)
  stop REAL,
  status TEXT DEFAULT 'queued',  -- queued | planned | running | done | error
  error TEXT,
  created REAL,
  done_at REAL,
  remote_id TEXT,         -- identifiant de la tâche dans mYtDLP
  UNIQUE(url, kind, start)
);
CREATE TABLE IF NOT EXISTS meta (k TEXT PRIMARY KEY, v TEXT);
"""


def connect():
    os.makedirs(os.path.dirname(config.DB_PATH) or ".", exist_ok=True)
    con = sqlite3.connect(config.DB_PATH, check_same_thread=False, timeout=30)
    con.row_factory = sqlite3.Row
    return con


_con = None


def con():
    global _con
    with _lock:
        if _con is None:
            _con = connect()
            _con.executescript(SCHEMA)
            cols = {r[1] for r in _con.execute("PRAGMA table_info(jobs)")}
            if "remote_id" not in cols:  # base créée par la version précédente
                _con.execute("ALTER TABLE jobs ADD COLUMN remote_id TEXT")
                _con.commit()
        return _con


def q(sql, args=()):
    with _lock:
        return [dict(r) for r in con().execute(sql, args).fetchall()]


def x(sql, args=()):
    with _lock:
        c = con().execute(sql, args)
        con().commit()
        return c


def set_meta(k, v):
    x("INSERT OR REPLACE INTO meta VALUES (?,?)", (k, str(v)))


def get_meta(k, default=None):
    r = q("SELECT v FROM meta WHERE k=?", (k,))
    return r[0]["v"] if r else default


def norm(s):
    """Titre normalisé pour comparer guide, replay et règles."""
    if not s:
        return ""
    s = unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode().lower()
    s = re.sub(r"\(.*?\)", " ", s)
    s = re.sub(r"[^a-z0-9]+", " ", s)
    s = re.sub(r"^(le|la|les|l|the) ", "", s.strip())
    return s.strip()


def upsert_item(it):
    now = time.time()
    with _lock:
        old = con().execute("SELECT url FROM items WHERE url=?", (it["url"],)).fetchone()
        if old:
            fields = [k for k in it if k != "url" and it[k] not in (None, "")]
            if fields:
                con().execute(
                    f"UPDATE items SET {', '.join(f + '=?' for f in fields)}, last_seen=? WHERE url=?",
                    [it[f] for f in fields] + [now, it["url"]],
                )
            else:
                con().execute("UPDATE items SET last_seen=? WHERE url=?", (now, it["url"]))
        else:
            cols = list(it) + ["first_seen", "last_seen"]
            con().execute(
                f"INSERT INTO items ({', '.join(cols)}) VALUES ({', '.join('?' * len(cols))})",
                list(it.values()) + [now, now],
            )
        con().commit()
