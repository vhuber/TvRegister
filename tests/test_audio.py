"""Contrôle du son et sélection de toutes les pistes audio."""
import shutil
import subprocess

import pytest
import yt_dlp

from app import audio, config

pytestmark = pytest.mark.skipif(not shutil.which("ffmpeg"), reason="ffmpeg absent")


def make(path, audio_src):
    subprocess.run(["ffmpeg", "-loglevel", "error", "-f", "lavfi", "-i", "testsrc=size=160x120:rate=10:duration=40",
                    "-f", "lavfi", "-i", audio_src, "-shortest", "-c:v", "libx264", "-c:a", "aac", str(path)],
                   check=True)


def test_silent_detected(tmp_path):
    p = tmp_path / "muet.mkv"
    make(p, "anullsrc=r=48000:cl=stereo")
    ok, msg = audio.check(str(p))
    assert not ok and msg.startswith("son muet")


def test_sound_ok(tmp_path):
    p = tmp_path / "son.mkv"
    make(p, "sine=frequency=440:duration=40")
    ok, msg = audio.check(str(p))
    assert ok, msg


def test_no_audio(tmp_path):
    p = tmp_path / "video.mkv"
    subprocess.run(["ffmpeg", "-loglevel", "error", "-f", "lavfi", "-i", "testsrc=duration=5", "-c:v", "libx264",
                    str(p)], check=True)
    assert audio.check(str(p)) == (False, "aucune piste audio dans le fichier")


def test_all_audio_tracks_selected():
    fmts = [
        {"format_id": "v1080", "url": "http://x/v", "ext": "mp4", "vcodec": "avc1", "acodec": "none", "height": 1080},
        {"format_id": "v2160", "url": "http://x/v4", "ext": "mp4", "vcodec": "avc1", "acodec": "none", "height": 2160},
        {"format_id": "a-ad", "url": "http://x/ad", "ext": "m4a", "vcodec": "none", "acodec": "mp4a", "language": "fr",
         "language_preference": -10},
        {"format_id": "a-fr", "url": "http://x/fr", "ext": "m4a", "vcodec": "none", "acodec": "mp4a", "language": "fr",
         "language_preference": 10},
        {"format_id": "a-en", "url": "http://x/en", "ext": "m4a", "vcodec": "none", "acodec": "mp4a", "language": "en"},
    ]
    y = yt_dlp.YoutubeDL({"format": config.YTDLP_FORMAT, "allow_multiple_audio_streams": True,
                          "simulate": True, "quiet": True, "merge_output_format": "mkv"})
    info = y.process_ie_result({"id": "x", "title": "t", "formats": fmts, "extractor": "x", "extractor_key": "X",
                                "webpage_url": "http://x"}, download=False)
    ids = info["format_id"].split("+")
    assert ids[0] == "v1080" and ids[1] == "a-fr" and set(ids[1:]) == {"a-fr", "a-en", "a-ad"}
