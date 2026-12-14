import os
import tempfile
import time

os.environ["DATA_DIR"] = os.environ.get("DATA_DIR") or tempfile.mkdtemp()
os.environ["TVREGISTER_NO_WORKERS"] = "1"
os.environ["COPY_MODE"] = "file"

from fastapi.testclient import TestClient  # noqa: E402
from app import db, guide, main, sources, worker  # noqa: E402


def test_flow(monkeypatch):
    monkeypatch.setattr(guide, "freebox_channels", lambda: guide.parse_m3u("#EXTINF:0,1 - TF1 HD\nrtsp://x/tf1\n"))
    monkeypatch.setattr(sources, "verify", lambda u: {"status": "ok", "status_msg": "1080p"})
    monkeypatch.setattr(sources, "expand_series", lambda u: [{"url": u + "e1.html", "title": "E1"}, {"url": u + "e2.html", "title": "E2"}])
    db.upsert_item({"url": "https://www.arte.tv/fr/videos/123456-000-A/f/", "source": "arte", "kind": "film", "title": "Le Film"})
    db.x("UPDATE items SET status='ok'")
    db.upsert_item({"url": "https://www.france.tv/france-2/s/", "source": "francetv", "kind": "series", "title": "Ma Série", "series_title": "Ma Série"})
    now = time.time()
    db.x("INSERT INTO guide (id, channel_id, channel, start, stop, title, kind) VALUES ('g1','TF1.fr','TF1',?,?,'Autre film','film')", (now + 3600, now + 9000))
    db.x("INSERT INTO guide (id, channel_id, channel, start, stop, title, kind) VALUES ('g2','France2.fr','France 2',?,?,'Film Le','film')", (now + 3600, now + 9000))
    db.x("INSERT INTO guide (id, channel_id, channel, start, stop, title, kind) VALUES ('g3','France2.fr','France 2',?,?,'Ma série','series')", (now + 3600, now + 9000))
    db.x("INSERT INTO guide (id, channel_id, channel, start, stop, title, kind) VALUES ('g4','M6.fr','M6',?,?,'X','film')", (now + 3600, now + 9000))

    c = TestClient(main.app)
    assert c.get("/").status_code == 200
    films = c.get("/api/replay?kind=film").json()
    assert [f["title"] for f in films] == ["Le Film"]
    g = {r["id"]: r for r in c.get("/api/guide").json()}
    assert g["g1"]["way"] == "freebox"
    assert g["g2"]["way"] == "replay_later"
    assert g["g3"]["way"] == "now" and g["g3"]["replay_kind"] == "series"
    assert g["g4"]["way"] == "none"

    assert c.post("/api/copy", json={"url": films[0]["url"], "title": "Le Film"}).json()["added"]
    assert not c.post("/api/copy", json={"url": films[0]["url"], "title": "Le Film"}).json()["added"]
    r = c.post("/api/copy_series", json={"url": "https://www.france.tv/france-2/s/", "title": "Ma Série"}).json()
    assert r == {"added": 2, "episodes": 2}
    assert c.post("/api/record", json={"id": "g1"}).json()["added"]
    assert c.post("/api/record", json={"id": "g4"}).status_code == 409
    jobs = c.get("/api/jobs").json()
    assert {j["kind"] for j in jobs} == {"download", "record"}
    assert c.get("/api/guide").json()[0]["planned"] in (True, False)

    c.post("/api/follow", json={"title": "Autre film", "kind": "film"})
    time.sleep(0.5)
    assert c.get("/api/rules").json()[0]["title"] == "Autre film"
    with open(os.path.join(os.environ["DATA_DIR"], "a_copier.txt")) as f:
        assert len(f.read().split()) == 3
