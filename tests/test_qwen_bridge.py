"""声の橋（scripts/qwen_bridge.py）の仕様。

## 何のため（2026-12-09 本人の要望）

スタックチャンの声を Ono_Anna（Qwen3-TTS）にして、**気持ちのある声**で話させる。
文頭の絵文字は、すでに顔を変える合図になっている（gateway の emoji_expression）。
**同じ絵文字を、声の気持ちにも使う。** 顔と声が別々の合図だと、いつか食い違う。

- 絵文字は読み上げない（「笑顔」と読まれたら台無し）
- 絵文字が無ければ、ふだんの声（指示を送らない＝ uni2 側の既定）
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from qwen_bridge import INSTRUCT, voice_for   # noqa: E402


def test_絵文字は読まずに気持ちに変える():
    text, instruct = voice_for("😊ちょうどいい温度だよ。")
    assert text == "ちょうどいい温度だよ。"
    assert instruct == INSTRUCT["happy"]


def test_顔の種類ごとに声の指示がある():
    for face in ("happy", "sad", "surprised", "embarrassed", "thinking"):
        assert INSTRUCT[face].startswith("Speak natural Japanese")


def test_心配の声():
    assert voice_for("😢寒いよ。")[1] == INSTRUCT["sad"]


def test_驚きの声():
    assert voice_for("😲暑すぎるよ！")[1] == INSTRUCT["surprised"]


def test_絵文字が無ければふだんの声():
    assert voice_for("こんにちは。") == ("こんにちは。", None)


def test_uni2の宛先を決め打ちしない():
    # 裏方（uni2）の宛先は ~/.hermes/scripts/backyard.py の1箇所だけが知っている。橋は名前も番地も持たない
    import re
    src = (Path(__file__).resolve().parents[1] / "scripts" / "qwen_bridge.py").read_text()
    assert ".local" not in src
    assert not re.search(r"\b(?:10|169\.254|192\.168)\.\d+\.\d+", src)


def test_声は大きく_でも割れない():
    # 2026-12-09 本人「音量ってこれ以上大きくならない？」。実機の音量は既に最大（100）。
    # Anna の生の声は平均 -26dB（VOICEVOX は -25dB）。データの側で持ち上げ、頭は抑える
    import subprocess
    import numpy as np
    from qwen_bridge import AFILTER
    sr = 24000
    t = np.arange(sr * 2) / sr
    pcm = (0.07 * np.sin(2 * np.pi * 220 * t) * 32767).astype("<i2").tobytes()  # 平均 -26dB 前後
    out = subprocess.run(["/opt/homebrew/bin/ffmpeg", "-loglevel", "error", "-f", "s16le", "-ar", str(sr), "-ac", "1",
                          "-i", "-", "-af", AFILTER, "-f", "s16le", "-"], input=pcm, capture_output=True, check=True).stdout
    y = np.frombuffer(out, dtype="<i2").astype(np.float32) / 32768
    mean_db = 20 * np.log10(np.sqrt((y ** 2).mean()))
    assert mean_db > -18          # 8dB 以上大きい
    assert np.abs(y).max() < 0.99  # 割れない
