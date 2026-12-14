"""TvRegister : page des films et séries copiables (replay sans DRM + programme TV)."""
import json
import logging
import os
import threading
import time

from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse, Response
from pydantic import BaseModel

from . import config, db, guide, orders, ratings, sources, worker

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")
STATIC = os.path.join(os.path.dirname(__file__), "static")


@asynccontextmanager
async def lifespan(_app):
    db.con()
    ratings.ensure_schema()
    orders.ensure_schema()
    if os.environ.get("TVREGISTER_NO_WORKERS") != "1":
        worker.start()
        orders.start()
    yield


app = FastAPI(title="TvRegister", lifespan=lifespan)


@app.get("/")
def index():
    return FileResponse(os.path.join(STATIC, "index.html"))


# ------------------------------------------------------------- lecture

@app.get("/api/status")
def status():
    def ts(k):
        v = db.get_meta(k)
        return float(v) if v else None
    return {
        "replay_refreshed": ts("replay_refreshed"), "guide_refreshed": ts("guide_refreshed"),
        "copy_mode": config.COPY_MODE, "recorder": config.RECORDER_ENABLED,
        "freebox_channels": len(guide.freebox_channels()),
        "ratings": ratings.enabled(), "omdb": bool(config.OMDB_API_KEY),
        "counts": db.q("SELECT source, kind, status, COUNT(*) n FROM items GROUP BY 1,2,3"),
    }


def _sort_filter(rows, sort, min_rating):
    if min_rating:
        rows = [r for r in rows if (r.get("rating") or 0) >= min_rating]
    if sort == "rating":
        rows.sort(key=lambda r: (r.get("rating") is None, -(r.get("rating") or 0)))
    return rows


@app.get("/api/replay")
def replay(kind: str = "film", q: str = "", show_all: bool = False, sort: str = "", min_rating: float = 0):
    rules = {r["title_norm"] for r in db.q("SELECT title_norm FROM rules")}
    if kind == "series":
        rows = db.q("SELECT * FROM items WHERE kind='series' ORDER BY title COLLATE NOCASE")
        stats = {r["series_url"]: r for r in db.q(
            "SELECT series_url, COUNT(*) n, SUM(status='ok') ok, SUM(status='drm') drm "
            "FROM items WHERE kind='episode' AND series_url IS NOT NULL GROUP BY series_url")}
        for r in rows:
            s = stats.get(r["url"]) or {}
            r.update(episodes=s.get("n"), ok=s.get("ok"), drm=s.get("drm"))
            r["status"] = "drm" if (s.get("drm") and not s.get("ok")) else ("ok" if s.get("ok") else "unknown")
    else:
        rows = db.q("SELECT * FROM items WHERE kind='film' ORDER BY first_seen DESC")
    if q:
        nq = db.norm(q)
        rows = [r for r in rows if nq in db.norm(r["title"])]
    if not show_all:
        rows = [r for r in rows if r["status"] not in ("drm", "error")]
    for r in rows:
        r["followed"] = db.norm(r["series_title"] or r["title"]) in rules
    return _sort_filter(ratings.attach(rows), sort, min_rating)


@app.get("/api/guide")
def tv_guide(kind: str = "", q: str = "", sort: str = "", min_rating: float = 0):
    rules = {r["title_norm"] for r in db.q("SELECT title_norm FROM rules")}
    replay_ok = {}
    for r in db.q("SELECT url, title, series_title, kind FROM items WHERE status='ok' OR kind='series'"):
        replay_ok.setdefault(db.norm(r["series_title"] or r["title"]), r)
    planned = {(r["title"], r["start"]) for r in db.q("SELECT title, start FROM jobs WHERE kind='record'")}
    orders.ensure_schema()
    ords = {o["prog_id"]: o for o in db.q("SELECT id, prog_id, status FROM orders")}
    confl = orders.conflicts()
    sql, args = "SELECT * FROM guide WHERE stop > ?", [time.time()]
    if kind:
        sql += " AND kind=?"
        args.append(kind)
    rows = db.q(sql + " ORDER BY start", args)
    if q:
        nq = db.norm(q)
        rows = [r for r in rows if nq in db.norm(r["title"])]
    for r in rows:
        n = db.norm(r["title"])
        r["followed"] = n in rules
        hit = replay_ok.get(n)
        if hit:
            r["way"], r["replay_url"], r["replay_kind"] = "now", hit["url"], hit["kind"]
        elif guide.is_replay_channel(r["channel"]):
            r["way"] = "replay_later"
        elif guide.freebox_stream(r["channel"]):
            r["way"] = "freebox"
        else:
            r["way"] = "none"
        r["planned"] = any(t.startswith(r["title"]) and abs(s - r["start"]) < 3600 for t, s in planned)
        o = ords.get(r["id"])
        r["order_id"], r["order_status"] = (o["id"], o["status"]) if o else (None, None)
        r["conflict"] = confl.get(r["id"])
    return _sort_filter(ratings.attach(rows), sort, min_rating)


@app.get("/api/jobs")
def jobs():
    return db.q("SELECT * FROM jobs ORDER BY CASE status WHEN 'running' THEN 0 WHEN 'planned' THEN 1 "
                "WHEN 'queued' THEN 2 ELSE 3 END, COALESCE(done_at, start, created) DESC LIMIT 300")


@app.get("/api/rules")
def rules():
    return db.q("SELECT * FROM rules ORDER BY title COLLATE NOCASE")


# ------------------------------------------------------------- actions

class Copy(BaseModel):
    url: str
    title: str = ""


class Follow(BaseModel):
    title: str
    kind: str = "series"


class Rec(BaseModel):
    id: str


@app.post("/api/copy")
def copy(c: Copy):
    res = sources.verify(c.url)
    if res["status"] != "ok":
        raise HTTPException(409, f"non copiable ({res['status']}) : {res.get('status_msg', '')}")
    return {"added": worker.enqueue(c.url, c.title, "film")}


@app.post("/api/copy_series")
def copy_series(c: Copy):
    n, total = worker.enqueue_series(c.url, c.title)
    return {"added": n, "episodes": total}


@app.post("/api/verify")
def verify(c: Copy):
    res = sources.verify(c.url)
    res["checked_at"] = time.time()
    db.x("UPDATE items SET status=?, status_msg=?, checked_at=? WHERE url=?",
         (res["status"], res.get("status_msg"), res["checked_at"], c.url))
    return res


@app.post("/api/record")
def record(r: Rec):
    try:
        return {"added": bool(worker.plan_recording(r.id))}
    except ValueError as e:
        raise HTTPException(409, str(e)) from e


@app.post("/api/follow")
def follow(f: Follow):
    db.x("INSERT OR REPLACE INTO rules VALUES (?,?,?,?)", (db.norm(f.title), f.title, f.kind, time.time()))
    threading.Thread(target=worker.apply_rules, daemon=True).start()
    return {"ok": True}


@app.delete("/api/follow/{title}")
def unfollow(title: str):
    db.x("DELETE FROM rules WHERE title_norm=?", (db.norm(title),))
    return {"ok": True}


@app.post("/api/jobs/{job_id}/retry")
def retry(job_id: int):
    db.x("UPDATE jobs SET status=CASE kind WHEN 'record' THEN 'planned' ELSE 'queued' END, error=NULL "
         "WHERE id=? AND status='error'", (job_id,))
    worker._wake.set()
    return {"ok": True}


@app.delete("/api/jobs/{job_id}")
def delete_job(job_id: int):
    db.x("DELETE FROM jobs WHERE id=? AND status!='running'", (job_id,))
    return {"ok": True}


@app.post("/api/refresh")
def refresh():
    threading.Thread(target=worker.refresh_all, daemon=True).start()
    return {"ok": True}


# ------------------------------------------------------------- courses

class Order(BaseModel):
    prog_id: str


class Keep(BaseModel):
    keep: list[list[float]]


@app.get("/api/orders")
def list_orders():
    orders.ensure_schema()
    rows = db.q("SELECT * FROM orders ORDER BY CASE WHEN status='review' THEN 0 WHEN status IN "
                "('done','error') THEN 2 ELSE 1 END, start DESC")
    for r in rows:
        r["ads"] = json.loads(r["ads"] or "[]")
        r["keep"] = json.loads(r["keep"] or "[]")
    return ratings.attach([dict(r, kind="film") for r in rows])


@app.post("/api/orders")
def place_order(o: Order):
    try:
        return orders.place(o.prog_id)
    except ValueError as e:
        raise HTTPException(409, str(e)) from e


@app.delete("/api/orders/{oid}")
def cancel_order(oid: int):
    return {"ok": orders.cancel(oid)}


@app.post("/api/orders/{oid}/keep")
def set_keep(oid: int, k: Keep):
    try:
        return {"keep": orders.set_keep(oid, k.keep)}
    except (ValueError, TypeError) as e:
        raise HTTPException(409, str(e)) from e


@app.post("/api/orders/{oid}/validate")
def validate_order(oid: int):
    try:
        orders.validate(oid)
    except ValueError as e:
        raise HTTPException(409, str(e)) from e
    return {"ok": True}


@app.get("/api/orders/{oid}/frame")
def order_frame(oid: int, t: float):
    p = orders.frame(oid, t)
    if not p:
        return Response(status_code=404)
    return FileResponse(p, media_type="image/jpeg", headers={"Cache-Control": "max-age=86400"})
