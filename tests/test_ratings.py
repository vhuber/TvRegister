"""Notes et affiches avec une fausse API TMDb / OMDb."""
import os
import tempfile
import time

os.environ["DATA_DIR"] = os.environ.get("DATA_DIR") or tempfile.mkdtemp()
os.environ["TVREGISTER_NO_WORKERS"] = "1"

from app import config, db, ratings  # noqa: E402


class Resp:
    status_code = 200
    headers = {}

    def __init__(self, data):
        self._d = data

    def json(self):
        return self._d

    def raise_for_status(self):
        pass


MOVIES = [
    {"id": 1, "title": "Le Grand Bleu (remake)", "original_title": "X", "release_date": "2030-01-01",
     "vote_average": 5.0, "vote_count": 3, "poster_path": "/x.jpg"},
    {"id": 2, "title": "Le Grand Bleu", "original_title": "The Big Blue", "release_date": "1988-05-11",
     "vote_average": 7.456, "vote_count": 2100, "poster_path": "/gb.jpg", "overview": "Deux plongeurs…"},
]


def fake_get(url, params=None, headers=None, timeout=None):
    if "omdbapi" in url:
        return Resp({"imdbRating": "7.5", "Ratings": [{"Source": "Rotten Tomatoes", "Value": "64%"}]})
    if url.endswith("/search/movie"):
        return Resp({"results": MOVIES if "bleu" in params["query"].lower() else []})
    if url.endswith("/search/tv"):
        return Resp({"results": [{"id": 9, "name": "Ma Série", "first_air_date": "2020-01-01",
                                  "vote_average": 8.1, "vote_count": 50, "poster_path": "/s.jpg"}]})
    if url.endswith("/external_ids"):
        return Resp({"imdb_id": "tt0095250"})
    raise AssertionError(url)


def test_best_match_refuses_uncertain():
    assert ratings.best_match([{"id": 1, "title": "Autre chose", "vote_count": 10, "release_date": "1990"}],
                              "Mon film", 2001) is None
    assert ratings.best_match(MOVIES, "le grand bleu", 1988)["id"] == 2


def test_clean_title():
    assert ratings.clean_title("Ma Série – Épisode 3") == "Ma Série"
    assert ratings.clean_title("Le Film (VOSTF)") == "Le Film"


def test_enrich_and_attach(monkeypatch):
    monkeypatch.setattr(ratings.requests, "get", fake_get)
    monkeypatch.setattr(ratings.time, "sleep", lambda s: None)
    monkeypatch.setattr(config, "TMDB_TOKEN", "tok")
    monkeypatch.setattr(config, "OMDB_API_KEY", "k")
    ratings.ensure_schema()
    db.x("DELETE FROM ratings")
    db.x("DELETE FROM items")
    db.x("DELETE FROM guide")
    db.upsert_item({"url": "u1", "source": "arte", "kind": "film", "title": "Le Grand Bleu", "year": 1988})
    db.upsert_item({"url": "u2", "source": "arte", "kind": "film", "title": "Introuvable"})
    db.upsert_item({"url": "u3", "source": "francetv", "kind": "series", "title": "Ma Série",
                    "series_title": "Ma Série"})
    db.x("INSERT INTO guide (id, channel, start, stop, title, kind, year) VALUES ('g','TF1',?,?,'Le grand bleu','film',1988)",
         (time.time() + 60, time.time() + 7200))

    assert ratings.enrich() == 3            # le titre du guide partage la clé du replay
    assert ratings.enrich() == 0            # tout est en cache
    rows = ratings.attach(db.q("SELECT * FROM items ORDER BY url"))
    gb, miss, serie = rows
    assert gb["rating"] == 7.5 and gb["votes"] == 2100 and gb["poster"].endswith("/w185/gb.jpg")
    assert gb["imdb_rating"] == 7.5 and gb["rt_score"] == 64
    assert "rating" not in miss
    assert serie["rating"] == 8.1 and serie["tmdb_kind"] == "tv"
    g = ratings.attach(db.q("SELECT * FROM guide"))[0]
    assert g["rating"] == 7.5


def test_disabled(monkeypatch):
    monkeypatch.setattr(config, "TMDB_TOKEN", "")
    monkeypatch.setattr(config, "TMDB_API_KEY", "")
    assert ratings.enrich() == 0
    assert ratings.attach([{"title": "x"}]) == [{"title": "x"}]
