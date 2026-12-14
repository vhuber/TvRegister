import io
import os
import time
import tempfile
from datetime import datetime, timedelta

os.environ.setdefault("DATA_DIR", tempfile.mkdtemp())
os.environ["TVREGISTER_NO_WORKERS"] = "1"

from app import db, guide, sources  # noqa: E402


def test_arte_json():
    data = {"value": {"zones": [{"content": {"data": [
        {"programId": "123456-000-A", "url": "/fr/videos/123456-000-A/un-film/", "title": "Un film",
         "kind": {"code": "SHOW"}, "duration": 5400, "availability": {"end": "2027-01-01T00:00:00Z"},
         "mainImage": {"url": "https://img/__SIZE__.jpg"}},
        {"programId": "RC-012345", "url": "https://www.arte.tv/fr/videos/RC-012345/une-serie/",
         "title": "Une série", "kind": {"code": "TV_SERIES"}},
        {"programId": "111111-003-A", "url": "/fr/videos/111111-003-A/ep/", "title": "Une série",
         "subtitle": "Épisode 3"},
    ], "pagination": {"links": {"next": "/api/emac/v4/fr/web/zones/abc/content?page=2"}}}}]}}
    items, nexts = sources.parse_arte_json(data)
    k = {i["url"]: i for i in items}
    f = k["https://www.arte.tv/fr/videos/123456-000-A/un-film/"]
    assert f["kind"] == "film" and f["duration"] == 5400 and f["thumb"] == "https://img/400x225.jpg"
    assert k["https://www.arte.tv/fr/videos/RC-012345/une-serie/"]["kind"] == "series"
    assert k["https://www.arte.tv/fr/videos/111111-003-A/ep/"]["title"] == "Une série – Épisode 3"
    assert sources._arte_next_url(nexts[0]).startswith("https://www.arte.tv/api/rproxy/emac/v4/")


def test_ftv_html():
    html = '''
    <a href="/films/comedies/7012345-le-grand-film.html" aria-label="Le Grand Film">x</a>
    <a class="c" href="https://www.france.tv/france-2/ma-serie/saison-2/7000001-l-episode.html" title="Ma série S2E1">x</a>
    <a href="/france-3/autre-serie/">Autre</a>
    <a href="/france-2/direct.html">direct</a>
    '''
    items = {i["url"]: i for i in sources.parse_ftv_html(html, "https://www.france.tv/films/")}
    assert items["https://www.france.tv/films/comedies/7012345-le-grand-film.html"]["kind"] == "film"
    ep = items["https://www.france.tv/france-2/ma-serie/saison-2/7000001-l-episode.html"]
    assert ep["kind"] == "episode" and ep["series_url"] == "https://www.france.tv/france-2/ma-serie/"
    assert items["https://www.france.tv/france-2/ma-serie/"]["kind"] == "series"
    assert items["https://www.france.tv/france-3/autre-serie/"]["kind"] == "series"
    assert not any("direct" in u for u in items)


def _xmltv(now):
    f = lambda d: (now + d).strftime("%Y%m%d%H%M%S +0100")  # noqa: E731
    return f'''<?xml version="1.0" encoding="UTF-8"?>
<tv><channel id="France2.fr"><display-name>France 2</display-name></channel>
<channel id="TF1.fr"><display-name>TF1</display-name></channel>
<programme start="{f(timedelta(hours=1))}" stop="{f(timedelta(hours=3))}" channel="TF1.fr">
 <title>Un Film</title><category lang="fr">Film</category><date>1999</date></programme>
<programme start="{f(timedelta(hours=2))}" stop="{f(timedelta(hours=3))}" channel="France2.fr">
 <title>Ma Série</title><sub-title>Le retour</sub-title><category lang="fr">Série</category>
 <episode-num system="onscreen">S2E3</episode-num></programme>
<programme start="{f(timedelta(hours=1))}" stop="{f(timedelta(hours=2))}" channel="France2.fr">
 <title>Journal</title><category lang="fr">Information</category></programme>
<programme start="{f(timedelta(days=-2))}" stop="{f(timedelta(days=-2, hours=2))}" channel="TF1.fr">
 <title>Vieux film</title><category lang="fr">Film</category></programme>
</tv>'''.encode()


def test_xmltv():
    from datetime import timezone
    now = datetime.now(timezone(timedelta(hours=1)))
    progs = guide.parse_xmltv(io.BytesIO(_xmltv(now)), now=time.time())
    by = {p["title"]: p for p in progs}
    assert set(by) == {"Un Film", "Ma Série"}
    assert by["Un Film"]["kind"] == "film" and by["Un Film"]["year"] == 1999 and by["Un Film"]["channel"] == "TF1"
    assert by["Ma Série"]["kind"] == "series" and by["Ma Série"]["episode"] == "S2E3"
    import gzip
    assert len(guide.parse_xmltv(guide._open_xml(gzip.compress(_xmltv(now))))) == 2


def test_m3u_and_channels():
    m = guide.parse_m3u("#EXTM3U\n#EXTINF:0,2 - France 2 (HD)\nrtsp://mafreebox.freebox.fr/fbxtv_pub/stream?namespace=1&service=201\n"
                        "#EXTINF:0,2 - France 2 (bas débit)\nrtsp://x/low\n#EXTINF:0,1 - TF1 HD\nrtsp://x/tf1\n")
    assert m[guide.chan_norm("France 2")]["url"].endswith("service=201")
    assert guide.chan_norm("TF1") in m
    assert guide.is_replay_channel("France 2") and guide.is_replay_channel("Arte")
    assert not guide.is_replay_channel("TF1")


def test_norm():
    assert db.norm("Le Grand Bleu (1988)") == db.norm("grand bleu")
    assert db.norm("Été 85") == "ete 85"
