"""Configuration par variables d'environnement."""
import os


def _env(name, default):
    return os.environ.get(name, default)


def _list(name, default):
    return [x.strip() for x in _env(name, default).split(",") if x.strip()]


DATA_DIR = _env("DATA_DIR", "/data")
DB_PATH = os.path.join(DATA_DIR, "copietv.sqlite")
FILMS_DIR = _env("FILMS_DIR", "/films")
SERIES_DIR = _env("SERIES_DIR", "/series")
RECORD_DIR = _env("RECORD_DIR", "/enregistrements")

REFRESH_HOURS = float(_env("REFRESH_HOURS", "6"))
VERIFY_MAX = int(_env("VERIFY_MAX", "60"))  # vérifications yt-dlp par passage

# Arte : pages de l'API « emac » utilisée par le site (H : non documentée)
ARTE_LANG = _env("ARTE_LANG", "fr")
ARTE_EMAC_PAGES = _list("ARTE_EMAC_PAGES", "CINEMA,SER")
ARTE_HTML_PAGES = _list(
    "ARTE_HTML_PAGES",
    "https://www.arte.tv/fr/videos/cinema/,https://www.arte.tv/fr/videos/series-et-fictions/",
)
ARTE_MAX_PAGES = int(_env("ARTE_MAX_PAGES", "15"))

# france.tv : pages catalogue HTML
FTV_PAGES = _list(
    "FTV_PAGES",
    "https://www.france.tv/films/,https://www.france.tv/series-et-fictions/",
)

# Guide TV XMLTV (H : xmltvfr.fr publie xmltv_tnt.xml.gz)
XMLTV_URL = _env("XMLTV_URL", "https://xmltvfr.fr/xmltv/xmltv_tnt.xml.gz")
GUIDE_DAYS = int(_env("GUIDE_DAYS", "7"))
FILM_MIN_MINUTES = int(_env("FILM_MIN_MINUTES", "70"))

# Chaînes dont le replay est sans DRM (en général) : copiables plus tard via yt-dlp
REPLAY_CHANNELS = _list(
    "REPLAY_CHANNELS",
    "arte,france 2,france 3,france 4,france 5,franceinfo,france info",
)

# Freebox
FREEBOX_PLAYLIST = _env("FREEBOX_PLAYLIST", "http://mafreebox.freebox.fr/freeboxtv/playlist.m3u")
RECORD_MARGIN_BEFORE = int(_env("RECORD_MARGIN_BEFORE", "5"))   # minutes
RECORD_MARGIN_AFTER = int(_env("RECORD_MARGIN_AFTER", "15"))    # minutes
RECORDER_ENABLED = _env("RECORDER_ENABLED", "1") == "1"

# Copie : mytdlp (file de mYtDLP, API POST /api/jobs) | ytdlp (téléchargement par ce conteneur) | file
COPY_MODE = _env("COPY_MODE", "mytdlp")
MYTDLP_URL = _env("MYTDLP_URL", "http://127.0.0.1:8080").rstrip("/")  # adresse de mYtDLP, sans /api
MYTDLP_USER = _env("MYTDLP_USER", "admin")
MYTDLP_PASSWORD = _env("MYTDLP_PASSWORD", "")      # vide si l'authentification de mYtDLP est désactivée
MYTDLP_QUALITY = _env("MYTDLP_QUALITY", "1080")    # best, 2160, 1440, 1080, 720, 480, 360
MYTDLP_PRIVATE = _env("MYTDLP_PRIVATE", "0") == "1"  # 1 : dossier « privé » de mYtDLP
COPY_LIST_FILE = _env("COPY_LIST_FILE", os.path.join(DATA_DIR, "a_copier.txt"))
YTDLP_FORMAT = _env("YTDLP_FORMAT", "bv*[height<=1080]+ba/b")
SUB_LANGS = _env("SUB_LANGS", "fr.*,fr")

USER_AGENT = _env(
    "USER_AGENT",
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36",
)
