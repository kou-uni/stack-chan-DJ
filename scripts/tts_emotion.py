#!/usr/bin/env python3
"""スタックチャンの声（Qwen3-TTS・Ono_Anna）を、気持ちの指示つきで作る。uni2 で常駐させる。

ながら英会話の tts_server（:8796）は指示が固定なので触らずに、スタックチャン用にこれを別に立てる。
元はこのファイル（母艦 ~/stackchan-lab/scripts/tts_emotion.py）。uni2 には写しを置く（~/stackchan-tools/tts/）。

  ~/build/qwen-mlx/bin/python tts_emotion.py --model <Qwen3-TTS-12Hz-1.7B-CustomVoice-bf16> [--port 8806]

  GET  /health                                   → {"ok": true, "model": ..., "host": ...}
  POST /tts {"text": "...", "instruct": "..."}   → 1行ずつの JSON（tts_server と同じ形）
       {"t": "audio", "sr": 24000, "pcm": "<16bit・1ch・base64>"} … 0.5秒分ずつ
       {"t": "done", "first_s": ..., "total_s": ..., "audio_s": ...}
  instruct を省くと、ふだんの声（DEFAULT_INSTRUCT）。同時に作るのは1本だけ。音も文字も残さない。
"""
import base64, json, os, socket, sys, threading, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import numpy as np

SPEAKER = "Ono_Anna"
SEED = 7
STREAM = 0.5
DEFAULT_INSTRUCT = ("Speak natural Japanese in a friendly, warm and gentle voice, "
                    "like a cheerful young woman talking to a friend at home. Clear and easy to hear.")
LOCK = threading.Lock()
M = {}


def load(model):
    import mlx.core as mx
    from mlx_audio.tts.utils import load_model
    M["mx"], M["m"], M["name"] = mx, load_model(model), os.path.basename(model.rstrip("/"))
    for _ in gen("はーい。", DEFAULT_INSTRUCT):  # 読み込みと最初のコンパイルを、最初の返事に数えない
        pass


def gen(text, instruct):
    M["mx"].random.seed(SEED)
    for r in M["m"].generate(text=text, voice=SPEAKER, instruct=instruct, lang_code="auto",
                             stream=True, streaming_interval=STREAM):
        a = np.clip(np.array(r.audio, dtype=np.float32).reshape(-1), -1, 1)
        yield (a * 32767).astype("<i2").tobytes(), r.sample_rate


class H(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.0"  # 長さを書かず、最後は閉じる（流しながら返すため）

    def log_message(self, *a):
        pass

    def _json(self, code, o):
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(json.dumps(o, ensure_ascii=False).encode())

    def do_GET(self):
        if self.path == "/health":
            return self._json(200, {"ok": "m" in M, "model": M.get("name"), "host": socket.gethostname(),
                                    "speaker": SPEAKER})
        self._json(404, {"error": "not found"})

    def do_POST(self):
        if self.path != "/tts":
            return self._json(404, {"error": "not found"})
        body = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))) or b"{}")
        text = (body.get("text") or "").strip()
        instruct = (body.get("instruct") or "").strip() or DEFAULT_INSTRUCT
        if not text:
            return self._json(400, {"error": "text is empty"})
        self.send_response(200)
        self.send_header("Content-Type", "application/x-ndjson")
        self.end_headers()
        with LOCK:
            t0, first, n, rate = time.perf_counter(), None, 0, 24000
            try:
                for pcm, sr in gen(text, instruct):
                    if first is None:
                        first = time.perf_counter() - t0
                    n, rate = n + len(pcm) // 2, sr
                    self.wfile.write((json.dumps({"t": "audio", "sr": sr,
                                                  "pcm": base64.b64encode(pcm).decode()}) + "\n").encode())
                    self.wfile.flush()
                self.wfile.write((json.dumps({"t": "done", "first_s": round(first or 0, 3),
                                              "total_s": round(time.perf_counter() - t0, 3),
                                              "audio_s": round(n / rate, 3)}) + "\n").encode())
            except (BrokenPipeError, ConnectionResetError):
                pass


def main(argv):
    model = argv[argv.index("--model") + 1]
    port = int(argv[argv.index("--port") + 1]) if "--port" in argv else 8806
    t = time.time()
    load(model)
    print(f"tts_emotion：{M['name']} を読み込んだ（{time.time() - t:.1f}秒）。:{port}", flush=True)
    # uni2 の外への口は母艦との直結だけ（アドレスは起動のたびに変わりうるので、決め打ちしない）
    ThreadingHTTPServer(("0.0.0.0", port), H).serve_forever()


if __name__ == "__main__":
    main(sys.argv[1:])
