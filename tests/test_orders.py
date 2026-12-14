"""Mode courses : commandes, détection de la pub (Comskip simulé) et coupe réelle avec ffmpeg."""
import json
import os
import shutil
import subprocess
import tempfile
import time

import pytest

os.environ["DATA_DIR"] = os.environ.get("DATA_DIR") or tempfile.mkdtemp()
os.environ["TVREGISTER_NO_WORKERS"] = "1"

from app import config, db, guide, orders  # noqa: E402

M3U = "#EXTINF:0,1 - TF1 HD\nrtsp://box/tf1\n#EXTINF:0,2 - France 2 HD\nrtsp://box/f2\n"


@pytest.fixture(autouse=True)
def clean(monkeypatch, tmp_path):
    monkeypatch.setattr(guide, "freebox_channels", lambda: guide.parse_m3u(M3U))
    monkeypatch.setattr(config, "FILMS_DIR", str(tmp_path / "films"))
    orders.ensure_schema()
    for t in ("orders", "jobs", "guide", "items"):
        db.x(f"DELETE FROM {t}")
    orders._detect_q.clear()
    orders._cut_q.clear()


def prog(pid, channel, title, start_in=3600, dur=6000):
    now = time.time()
    db.x("INSERT INTO guide (id, channel_id, channel, start, stop, title, kind, year) VALUES (?,?,?,?,?,?,'film',2001)",
         (pid, channel, channel, now + start_in, now + start_in + dur, title))


def test_segments():
    assert orders.parse_edl("10.5\t70.0\t0\n300\t420\t0\nbad line\n") == [[10.5, 70.0], [300.0, 420.0]]
    keep = orders.keep_segments([[0, 200], [1000, 1300], [5000, 5100]], 6000, 240, 5800)
    assert keep == [[240, 1000], [1300, 5000], [5100, 5800]]
    assert orders.keep_segments([[260, 280]], 6000, 240, 5800) == [[280, 5800]]  # bout de 20 s écarté


def test_routes():
    prog("a", "TF1", "Film Privé")
    prog("b", "France 2", "Film Public")
    prog("c", "Canal+", "Film Crypté")
    prog("d", "TF1", "Film En Replay")
    db.upsert_item({"url": "https://www.arte.tv/fr/videos/1-000-A/x/", "source": "arte", "kind": "film",
                    "title": "Film en replay"})
    db.x("UPDATE items SET status='ok'")

    a = orders.place("a")
    assert (a["route"], a["status"]) == ("freebox", "planned") and a["rec_job"]
    assert orders.place("a")["id"] == a["id"]                       # pas de doublon
    b = orders.place("b")
    assert (b["route"], b["status"]) == ("replay_wait", "waiting_replay") and b["rec_job"]
    with pytest.raises(ValueError):
        orders.place("c")
    d = orders.place("d")
    assert (d["route"], d["status"]) == ("replay", "downloading") and d["dl_job"]

    # le replay de « Film Public » arrive : copie, et l'enregistrement de secours est annulé
    db.upsert_item({"url": "https://www.france.tv/films/2-film-public.html", "source": "francetv", "kind": "film",
                    "title": "Film Public"})
    db.x("UPDATE items SET status='ok'")
    orders.advance()
    b = orders.get(b["id"])
    assert b["status"] == "downloading"
    assert not db.q("SELECT 1 FROM jobs WHERE id=?", (b["rec_job"],))
    db.x("UPDATE jobs SET status='done' WHERE id=?", (b["dl_job"],))
    orders.advance()
    assert orders.get(b["id"])["status"] == "done"

    # deux enregistrements simultanés + un troisième : conflit au-delà de 2 flux
    prog("e", "TF1", "Autre", start_in=3700)
    prog("f", "France 2", "Encore", start_in=3800)
    orders.place("e")
    orders.place("f")
    assert set(orders.conflicts()) >= {"a", "e"}

    assert orders.cancel(a["id"]) and not db.q("SELECT 1 FROM jobs WHERE id=?", (a["rec_job"],))


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="ffmpeg absent")
def test_record_detect_cut(tmp_path, monkeypatch):
    ts = str(tmp_path / "rec.ts")
    subprocess.run(["ffmpeg", "-loglevel", "error", "-f", "lavfi", "-i", "testsrc=size=320x240:rate=25:duration=90",
                    "-f", "lavfi", "-i", "sine=frequency=440:duration=90", "-c:v", "libx264", "-g", "25",
                    "-c:a", "aac", "-f", "mpegts", ts], check=True)
    monkeypatch.setattr(config, "RECORD_MARGIN_BEFORE", 1)      # le film commence à 0 s
    monkeypatch.setattr(config, "RECORD_TAIL_EXTRA", 0)
    # faux Comskip : une pub de 35 à 45 s
    fake = tmp_path / "comskip"
    fake.write_text('#!/bin/sh\nfor a in "$@"; do case $a in --output=*) d=${a#--output=};; esac; done\n'
                    'for a; do f=$a; done\nb=$(basename "$f" .ts)\nprintf "35.00\\t45.00\\t0\\n" > "$d/$b.edl"\n')
    fake.chmod(0o755)
    monkeypatch.setattr(config, "COMSKIP_BIN", str(fake))

    now = time.time()
    db.x("INSERT INTO guide (id, channel, start, stop, title, kind, year) VALUES ('r','TF1',?,?,'Le Film','film',1999)",
         (now + 60, now + 60 + 58))
    o = orders.place("r")
    db.x("UPDATE jobs SET status='running' WHERE id=?", (o["rec_job"],))
    orders.advance()
    assert orders.get(o["id"])["status"] == "recording"
    db.x("UPDATE jobs SET status='done', output=? WHERE id=?", (ts, o["rec_job"]))
    orders.advance()
    assert orders.get(o["id"])["status"] == "detecting"

    orders.detect(o["id"])
    o = orders.get(o["id"])
    assert o["status"] == "review" and json.loads(o["ads"]) == [[35.0, 45.0]]
    keep = json.loads(o["keep"])
    assert keep[0] == [0.0, 35.0] and keep[1][0] == 45.0
    assert orders.frame(o["id"], 10)

    orders.set_keep(o["id"], [[0, 35], [45, 90]])
    orders.validate(o["id"])
    orders.cut(o["id"])
    o = orders.get(o["id"])
    assert o["status"] == "done" and o["final_path"].endswith("Le Film (1999)/Le Film (1999).mkv")
    dur = float(subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0",
                                o["final_path"]], capture_output=True, text=True).stdout)
    assert 78 <= dur <= 82, dur   # 35 + 45 s, à une image clé près
