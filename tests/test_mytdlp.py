"""Envoi à mYtDLP et suivi d'état, avec une fausse API mYtDLP."""
import os
import tempfile

os.environ["DATA_DIR"] = os.environ.get("DATA_DIR") or tempfile.mkdtemp()
os.environ["TVREGISTER_NO_WORKERS"] = "1"

from app import config, db, worker  # noqa: E402


class Resp:
    def __init__(self, code, data):
        self.status_code, self._d, self.text = code, data, str(data)

    def json(self):
        return self._d


def test_submit_and_sync(monkeypatch):
    calls, remote = [], {}

    def fake(method, url, auth=None, timeout=None, headers=None, json=None):
        calls.append((method, url, auth, headers, json))
        assert headers["X-Requested-With"] == "mytdlp"
        if method == "POST":
            remote["abc123"] = "queued"
            return Resp(201, {"id": "abc123", "status": "queued"})
        rid = url.rsplit("/", 1)[-1]
        if rid not in remote:
            return Resp(404, {"detail": "Tâche inconnue"})
        return Resp(200, {"id": rid, "status": remote[rid], "files": ["ARTE/Le Film.mp4"], "errors": []})

    monkeypatch.setattr(worker.requests, "request", fake)
    monkeypatch.setattr(config, "COPY_MODE", "mytdlp")
    monkeypatch.setattr(config, "MYTDLP_URL", "http://nas:8080")
    monkeypatch.setattr(config, "MYTDLP_PASSWORD", "secret")
    db.x("DELETE FROM jobs")

    assert worker.enqueue("https://www.arte.tv/fr/videos/123456-000-A/f/", "Le Film")
    job = db.q("SELECT * FROM jobs")[0]
    rid = worker.submit_mytdlp(job)
    method, url, auth, _, body = calls[0]
    assert (method, url, auth) == ("POST", "http://nas:8080/api/jobs", ("admin", "secret"))
    assert body == {"url": job["url"], "mode": "video", "quality": "1080", "private": False,
                    "split_chapters": False, "keep_full": True}
    db.x("UPDATE jobs SET status='sent', remote_id=? WHERE id=?", (rid, job["id"]))

    worker.sync_mytdlp()
    assert db.q("SELECT status FROM jobs")[0]["status"] == "sent"
    remote["abc123"] = "running"
    worker.sync_mytdlp()
    assert db.q("SELECT status FROM jobs")[0]["status"] == "running"
    remote["abc123"] = "done"
    worker.sync_mytdlp()
    j = db.q("SELECT * FROM jobs")[0]
    assert j["status"] == "done" and j["error"] == "ARTE/Le Film.mp4"

    # tâche supprimée côté mYtDLP
    db.x("UPDATE jobs SET status='sent', remote_id='zzz'")
    worker.sync_mytdlp()
    assert db.q("SELECT error FROM jobs")[0]["error"] == "tâche supprimée dans mYtDLP"


def test_submit_error(monkeypatch):
    monkeypatch.setattr(worker.requests, "request",
                        lambda *a, **k: Resp(429, {"detail": "File d'attente pleine"}))
    try:
        worker.submit_mytdlp({"url": "https://x.y/z"})
    except RuntimeError as e:
        assert "429" in str(e) and "pleine" in str(e)
    else:
        raise AssertionError
