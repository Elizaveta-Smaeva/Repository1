#!/usr/bin/env python3
"""
Мок OpenAI-совместимого сервиса инференса (только для тестов, профиль "test").

Отвечает:
  GET  /v1/models          — список моделей
  POST /v1/chat/completions — фиктивный ответ модели (без реального инференса)

Нужен для проверки механизма автообнаружения/регистрации discovery -> LiteLLM
на машине без GPU и без загруженных весов.
"""
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

MODELS = json.loads(__import__("os").environ.get("MOCK_MODELS", '["mock-model"]'))

_counter_lock = threading.Lock()
_counter = [0]


class Handler(BaseHTTPRequestHandler):
    def _json(self, code: int, payload: dict) -> None:
        body = json.dumps(payload).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):  # noqa: N802
        if self.path == "/v1/models":
            self._json(200, {"object": "list", "data": [{"id": m, "object": "model"} for m in MODELS]})
        elif self.path == "/health":
            self._json(200, {"status": "ok"})
        else:
            self._json(404, {"error": "not found"})

    def do_POST(self):  # noqa: N802
        if self.path == "/v1/chat/completions":
            n = self.rfile.read(int(self.headers.get("Content-Length", 0)))
            try:
                req = json.loads(n or b"{}")
            except ValueError:
                req = {}
            model = req.get("model", MODELS[0])
            with _counter_lock:
                _counter[0] += 1
                n_req = _counter[0]
            time.sleep(0.3)
            self._json(200, {
                "id": f"chatcmpl-mock-{n_req}",
                "object": "chat.completion",
                "created": int(time.time()),
                "model": model,
                "choices": [{
                    "index": 0,
                    "message": {"role": "assistant",
                                "content": f"[mock] Запрос #{n_req} к модели {model} принят (тестовый ответ)"},
                    "finish_reason": "stop",
                }],
                "usage": {"prompt_tokens": 8, "completion_tokens": 12, "total_tokens": 20},
            })
        else:
            self._json(404, {"error": "not found"})

    def log_message(self, fmt, *args):  # тише
        print("[mock]", fmt % args)


if __name__ == "__main__":
    print("[mock] OpenAI-compatible mock на :8000, модели:", MODELS)
    ThreadingHTTPServer(("0.0.0.0", 8000), Handler).serve_forever()
