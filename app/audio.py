"""Contrôle du son d'un fichier : pistes audio présentes et silence (ffprobe / ffmpeg volumedetect)."""
import json
import re
import subprocess

SILENCE_DB = -60.0   # en dessous, la piste est considérée muette


def audio_streams(path):
    """[{index, codec, channels, language, title}] des pistes audio."""
    r = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "a", "-show_entries",
                        "stream=index,codec_name,channels:stream_tags=language,title,handler_name",
                        "-of", "json", path], capture_output=True, text=True, timeout=120)
    out = []
    for s in json.loads(r.stdout or "{}").get("streams", []):
        tags = s.get("tags") or {}
        out.append({"index": s.get("index"), "codec": s.get("codec_name"), "channels": s.get("channels"),
                    "language": tags.get("language"), "title": tags.get("title")})
    return out


def duration(path):
    r = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", path],
                       capture_output=True, text=True, timeout=120)
    try:
        return float(r.stdout.strip())
    except ValueError:
        return None


def max_volume(path, audio_index=0, start=0.0, length=30.0):
    """Volume maximal (dB) de la piste audio n° audio_index entre start et start+length ; None si illisible."""
    r = subprocess.run(["ffmpeg", "-nostdin", "-hide_banner", "-ss", str(start), "-t", str(length), "-i", path,
                        "-map", f"0:a:{audio_index}", "-af", "volumedetect", "-f", "null", "-"],
                       capture_output=True, text=True, timeout=600)
    m = re.search(r"max_volume:\s*(-?[\d.]+|-inf) dB", r.stderr)
    if not m:
        return None
    return float("-inf") if m.group(1) == "-inf" else float(m.group(1))


def check(path):
    """Renvoie (ok, message). ok=False si aucune piste audio ou si toutes sont muettes sur 3 extraits."""
    streams = audio_streams(path)
    if not streams:
        return False, "aucune piste audio dans le fichier"
    dur = duration(path) or 600
    points = [dur * f for f in (0.1, 0.5, 0.8)]
    report = []
    for i, s in enumerate(streams):
        vols = [max_volume(path, i, p) for p in points]
        vols = [v for v in vols if v is not None]
        loud = max(vols) if vols else None
        report.append(f"piste {i + 1} ({s['language'] or '?'}, {s['codec']}) : "
                      + ("illisible" if loud is None else f"{loud:.0f} dB"))
        if loud is not None and loud > SILENCE_DB:
            return True, "; ".join(report)
    return False, "son muet : " + "; ".join(report)
