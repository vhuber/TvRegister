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
FREEBOX_MAX_STREAMS = int(_env("FREEBOX_MAX_STREAMS", "2"))  # flux simultanés acceptés par la box (H)

# Mode « courses » : commandes, retrait de la pub
REPLAY_WAIT_DAYS = float(_env("REPLAY_WAIT_DAYS", "3"))   # attente du replay avant d'utiliser l'enregistrement
RECORD_TAIL_EXTRA = int(_env("RECORD_TAIL_EXTRA", "5"))   # minutes gardées après la fin annoncée
COMSKIP_BIN = _env("COMSKIP_BIN", "comskip")
COMSKIP_INI = _env("COMSKIP_INI", os.path.join(os.path.dirname(__file__), "comskip.ini"))
AUTO_CUT = _env("AUTO_CUT", "0") == "1"                   # 1 : coupe sans validation
KEEP_RAW_DAYS = float(_env("KEEP_RAW_DAYS", "7"))         # conservation de l'enregistrement brut

# Copie : ytdlp (téléchargement par ce conteneur) | file (URL ajoutée à une liste, sans téléchargement)
COPY_MODE = _env("COPY_MODE", "ytdlp")
COPY_LIST_FILE = _env("COPY_LIST_FILE", os.path.join(DATA_DIR, "a_copier.txt"))
# Toutes les pistes audio sont gardées (la préférée en premier : français, hors audiodescription)
YTDLP_FORMAT = _env("YTDLP_FORMAT", "bv*[height<=1080]+mergeall[vcodec=none][acodec!=none]/bv*[height<=1080]+ba/b")
SUB_LANGS = _env("SUB_LANGS", "fr.*,fr")

# Notes et affiches : TMDb (clé gratuite, usage non commercial) ; OMDb facultatif (notes IMDb et Rotten Tomatoes)
TMDB_TOKEN = _env("TMDB_TOKEN", "")      # « jeton d'accès en lecture » (API v4), recommandé
TMDB_API_KEY = _env("TMDB_API_KEY", "")  # ou « clé d'API » (v3)
OMDB_API_KEY = _env("OMDB_API_KEY", "")
RATINGS_MAX = int(_env("RATINGS_MAX", "400"))  # recherches TMDb par passage

USER_AGENT = _env(
    "USER_AGENT",
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36",
)
