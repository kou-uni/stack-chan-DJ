"""Qwen3-TTS（uni2）を、gateway の「irodori」エンジンの口に見せかける橋。

  gateway の say(voice="irodori") → GET http://127.0.0.1:8809/synth?text=...
  → uni2 の tts_emotion（:8806 /tts、Ono_Anna）で合成 → MP3 にして返す。

**文頭の絵文字を、声の気持ちにする**（2026-12-09）。顔を変える絵文字（gateway の
emoji_expression）と同じ表を使うので、顔と声が食い違わない。絵文字は読み上げない。
絵文字が無ければ、ふだんの声（uni2 側の既定）。

uni2 の宛先は持たない。~/.hermes/scripts/backyard.py の候補を速い順に試す（QWEN_TTS_URL で差し替え可）。
uni2 が居なければ失敗を返す。gateway の呼び手が VOICEVOX で言い直す（reptiles-cafe の stackchan_link）。
外すとき: .env.gateway の STACKCHAN_IRODORI_URL 行を消して gateway を再起動、この橋を止める。
（2026-12-09 追加。声の聞き比べのため）

  ./.venv/bin/python scripts/qwen_bridge.py [--port 8809]
"""
import base64, json, os, subprocess, sys, tempfile, threading, time, urllib.parse, urllib.request, uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

# 実機の音量は既に最大（100）。声のデータを持ち上げ、頭は抑えて割れないようにする（2026-12-09 本人「これ以上大きくならない？」）
GAIN_DB = float(os.getenv("QWEN_GAIN_DB", "10"))
AFILTER = f"volume={GAIN_DB}dB,alimiter=limit=0.9:level=disabled"
TTS_PORT = 8806            # uni2 の tts_emotion（scripts/tts_emotion.py の写し）
_chosen = os.getenv("QWEN_TTS_URL")
PORT = int(sys.argv[sys.argv.index("--port") + 1]) if "--port" in sys.argv else 8809
STORE = tempfile.mkdtemp(prefix="qwen_bridge_")
LOCK = threading.Lock()


# 顔の種類 → 声の指示（Qwen3-TTS の instruct は英語がいちばん効く）
INSTRUCT = {
    "happy": "Speak natural Japanese in a bright, cheerful and happy voice, smiling as she talks. Warm and lively.",
    "sad": "Speak natural Japanese in a worried, slightly sad and gentle voice, a little softer and slower, "
           "as if she cares about someone.",
    "surprised": "Speak natural Japanese with surprise and urgency, a little faster and higher, "
                 "as if she just noticed something is wrong.",
    "embarrassed": "Speak natural Japanese in a shy, slightly embarrassed and bashful voice, with a soft little laugh.",
    "thinking": "Speak natural Japanese in a calm, thoughtful voice, a little slower, as if thinking it over.",
}


def voice_for(text):
    """(読み上げる文, 声の指示) を返す。指示が None ならふだんの声。"""
    sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "vendor",
                                    "stackchan-mcp", "gateway"))
    from stackchan_mcp.tts.emoji_expression import detect_emoji_face, strip_emoji_for_plain_tts
    face = detect_emoji_face(text)
    return strip_emoji_for_plain_tts(text).strip(), INSTRUCT.get(face)


def qwen_url():
    """いま届く uni2 の声の係。最初に応答した宛先を覚え、失敗したら選び直す。"""
    global _chosen
    if _chosen:
        return _chosen
    import socket
    sys.path.insert(0, os.path.expanduser("~/.hermes/scripts"))
    try:
        import backyard
    except ImportError:
        raise RuntimeError("backyard.py が無い（この機械には裏方がいない）")
    for h in backyard.HOSTS:
        try:
            with socket.create_connection((h, TTS_PORT), timeout=1.0):
                _chosen = f"http://{h}:{TTS_PORT}/tts"
                return _chosen
        except OSError:
            continue
    raise RuntimeError("uni2 の声の係に届かない")


def synth(text):
    global _chosen
    text, instruct = voice_for(text)
    if not text:
        raise RuntimeError("text is empty after removing emoji")
    body = {"text": text, **({"instruct": instruct} if instruct else {})}
    url = qwen_url()
    req = urllib.request.Request(url, data=json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json"})
    pcm, sr = bytearray(), 24000
    try:
        r = urllib.request.urlopen(req, timeout=60)
    except OSError:
        if not os.getenv("QWEN_TTS_URL"):
            _chosen = None  # 次は選び直す
        raise
    with r:
        for line in r:
            m = json.loads(line)
            if m.get("t") == "audio":
                pcm += base64.b64decode(m["pcm"]); sr = m["sr"]
    if not pcm:
        raise RuntimeError("Qwen returned no audio")
    out = os.path.join(STORE, uuid.uuid4().hex + ".mp3")
    subprocess.run(["/opt/homebrew/bin/ffmpeg", "-loglevel", "error", "-f", "s16le", "-ar", str(sr), "-ac", "1",
                    "-i", "-", "-af", AFILTER, "-b:a", "96k", out], input=bytes(pcm), check=True)
    return os.path.basename(out)


class H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _json(self, o, code=200):
        b = json.dumps(o, ensure_ascii=False).encode()
        self.send_response(code); self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(b))); self.end_headers(); self.wfile.write(b)

    def do_GET(self):
        u = urllib.parse.urlparse(self.path)
        if u.path == "/synth":
            text = (urllib.parse.parse_qs(u.query).get("text") or [""])[0].strip()
            if not text:
                return self._json({"success": False, "error": "text is empty"}, 400)
            try:
                with LOCK:
                    t = time.time(); name = synth(text)
                print(f"synth {time.time()-t:.1f}s {text[:40]!r}", flush=True)
                return self._json({"success": True, "mp3DownloadUrl": f"http://127.0.0.1:{PORT}/a/{name}"})
            except Exception as e:
                return self._json({"success": False, "error": str(e)}, 502)
        if u.path.startswith("/a/"):
            p = os.path.join(STORE, os.path.basename(u.path))
            if os.path.exists(p):
                b = open(p, "rb").read(); os.remove(p)
                self.send_response(200); self.send_header("Content-Type", "audio/mpeg")
                self.send_header("Content-Length", str(len(b))); self.end_headers(); self.wfile.write(b)
                return
        self._json({"error": "not found"}, 404)


if __name__ == "__main__":
    print(f"qwen_bridge: http://127.0.0.1:{PORT}/synth → uni2 :{TTS_PORT}", flush=True)
    ThreadingHTTPServer(("127.0.0.1", PORT), H).serve_forever()
