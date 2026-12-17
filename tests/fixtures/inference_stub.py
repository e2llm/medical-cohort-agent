"""Test-only OpenAI protocol fixture. No model, credentials, file writes or network clients."""
import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import time


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_POST(self):
        length = int(self.headers.get("Content-Length", "0"))
        if length <= 0 or length > 4_000_000:
            return self.send_error(400)
        request = json.loads(self.rfile.read(length))
        if self.path == "/v1/embeddings":
            texts = request["input"]
            if isinstance(texts, str):
                texts = [texts]
            size = request.get("dimensions", 1024)
            rows = []
            for i, text in enumerate(texts):
                vector = list(hashlib.shake_256(text.encode()).digest(size))
                rows.append({"index": i, "object": "embedding", "embedding": vector})
            body = {"object": "list", "data": rows}
        elif self.path == "/v1/chat/completions":
            message = {"role": "assistant", "content": "Offline protocol test only."}
            body = {"object": "chat.completion", "id": "chatcmpl-fixture", "created": int(time.time()),
                    "choices": [{"index": 0, "message": message, "finish_reason": "stop"}]}
        else:
            return self.send_error(404)
        body.update(model=request["model"], usage={"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2})
        data = json.dumps(body).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


if __name__ == "__main__":
    ThreadingHTTPServer(("0.0.0.0", 11434), Handler).serve_forever()
