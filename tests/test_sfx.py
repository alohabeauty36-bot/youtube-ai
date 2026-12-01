"""Hiệu ứng âm thanh khớp hình (tổng hợp bằng code, không bản quyền)."""
import json
import wave
from types import SimpleNamespace as NS

import numpy as np

from ev_studio.services.media import sfx


def test_sounds_are_synthesized():
    for name in sfx.VOLUME:
        x = sfx.sound(name)
        assert x.dtype == np.float32 and 0.02 < len(x) / sfx.SR < 1.5, name
        assert 0.5 < np.max(np.abs(x)) <= 0.96, name
    assert len(sfx.sound("whoosh")) / sfx.SR == 0.75


def _layers(tmp_path, name, items):
    ov = tmp_path / f"{name}.png"
    ov.write_bytes(b"")
    ov.with_suffix(".layers.json").write_text(json.dumps(items), encoding="utf-8")
    return str(ov)


def test_events_follow_visuals(tmp_path):
    sc = [
        NS(start_seconds=0.0, visual_type="title", payload={}),
        NS(start_seconds=5.0, visual_type="slide_section", payload={}),
        NS(start_seconds=10.0, visual_type="slide_icons", payload={"overlay": _layers(tmp_path, "i", [
            {"anim": "static"}, {"anim": "pop", "delay": 0.25}, {"anim": "pop", "delay": 0.65}])}),
        NS(start_seconds=15.0, visual_type="slide_stat", payload={"overlay": _layers(tmp_path, "s", [{"anim": "count", "delay": 0.05}])}),
        NS(start_seconds=20.0, visual_type="broll", payload={"bg": {"mascot": {"path": "x"}}}),
        NS(start_seconds=25.0, visual_type="end_screen", payload={"overlay": _layers(tmp_path, "e", [{"anim": "pop", "delay": 0.4}])}),
    ]
    ev = sfx.events(sc, {1: 0, 4: 2}, [5.0] * 6)
    names = [n for _, n in ev]
    assert ("whoosh" in names) and names.count("whoosh") == 2
    assert (5.05, "hit") in ev
    assert [round(t, 2) for t, n in ev if n == "pop"] == [10.3, 10.7, 25.45]
    assert names.count("tick") == 11 and (20.12, "boing") in ev
    assert (25.85, "click") in ev and (25.0 + 1.32, "ding") in ev
    assert min(t for t, n in ev if n == "whoosh") == 5.0 - 0.38  # đỉnh tiếng vút ở điểm cắt


def test_build_track_places_sounds(tmp_path):
    p = sfx.build_track([(1.0, "hit"), (3.0, "whoosh")], 5.0, tmp_path / "fx.wav", gain_db=0)
    with wave.open(str(p)) as w:
        assert w.getnchannels() == 2 and w.getframerate() == 48000
        a = np.frombuffer(w.readframes(w.getnframes()), "<i2").reshape(-1, 2).astype(np.float32)
    assert abs(len(a) / 48000 - 6.5) < 0.01
    rms = lambda t0, t1: float(np.sqrt(np.mean(a[int(t0 * 48000):int(t1 * 48000)] ** 2)))  # noqa: E731
    assert rms(0.0, 0.9) == 0 and rms(1.0, 1.3) > 500 and rms(3.2, 3.5) > 200
    left, right = a[int(3.05 * 48000):int(3.25 * 48000)], a[int(3.5 * 48000):int(3.7 * 48000)]
    assert np.abs(left[:, 0]).mean() > np.abs(left[:, 1]).mean() and np.abs(right[:, 1]).mean() > np.abs(right[:, 0]).mean()


def test_modes():
    from ev_studio.config import get_settings

    s = get_settings()
    assert sfx.enabled_for("giai_thich", s.model_copy(update={"sound_effects": "auto"}))
    assert not sfx.enabled_for("stock", s.model_copy(update={"sound_effects": "auto"}))
    assert sfx.enabled_for("stock", s.model_copy(update={"sound_effects": "bat"}))
    assert not sfx.enabled_for("giai_thich", s.model_copy(update={"sound_effects": "tat"}))


def test_compose_mixes_sfx(tmp_path):
    import subprocess

    from ev_studio.services import renderer

    clip = tmp_path / "c.mp4"
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "color=c=black:s=1920x1080:r=30:d=4", "-c:v", "libx264",
                    "-pix_fmt", "yuv420p", str(clip)], check=True)
    voice = tmp_path / "v.wav"
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo", "-t", "4", str(voice)], check=True)
    fx = sfx.build_track([(2.0, "hit")], 4.0, tmp_path / "fx.wav", gain_db=0)
    out = renderer.compose([clip], voice, None, tmp_path / "o.mp4", tmp_path, sfx=fx)
    raw = subprocess.run(["ffmpeg", "-v", "error", "-i", str(out), "-f", "s16le", "-ac", "1", "-ar", "8000", "-"],
                         capture_output=True).stdout
    a = np.frombuffer(raw, "<i2").astype(np.float32)
    assert np.abs(a[:8000]).max() < 50 and np.abs(a[16000:20000]).max() > 1000  # im lặng → "bùm" ở giây thứ 2
