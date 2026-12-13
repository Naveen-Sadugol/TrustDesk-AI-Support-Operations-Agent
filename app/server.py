from __future__ import annotations

import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

from .core import TrustDesk


class Handler(BaseHTTPRequestHandler):
    service: TrustDesk

    def _send(self, status: int, payload: object, content_type: str = "application/json") -> None:
        body = payload if isinstance(payload, bytes) else (json.dumps(payload).encode() if content_type == "application/json" else str(payload).encode())
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _json(self) -> dict:
        size = int(self.headers.get("Content-Length", 0))
        return json.loads(self.rfile.read(size) or b"{}")

    def do_GET(self) -> None:
        parsed = urlparse(self.path)
        path = parsed.path.strip("/").split("/") if parsed.path.strip("/") else []
        try:
            if not path:
                html = (self.service.root / "static" / "index.html").read_bytes()
                return self._send(200, html, "text/html; charset=utf-8")
            if path == ["health"]:
                return self._send(200, {"ok": True})
            if path == ["tickets"]:
                return self._send(200, {"tickets": [{key: value for key, value in ticket.items() if not key.startswith("expected_")} for ticket in self.service.tickets()]})
            if len(path) == 2 and path[0] == "tickets":
                context = self.service.ticket_context(path[1])
                return self._send(200 if context else 404, context or {"error": "not found"})
            if path == ["documents", "search"]:
                query = parse_qs(parsed.query).get("q", [""])[0]
                return self._send(200, {"query": query, "results": self.service.search(query)})
            if len(path) == 2 and path[0] == "agent-runs":
                trace = self.service.trace(path[1])
                return self._send(200 if trace else 404, trace or {"error": "not found"})
            return self._send(404, {"error": "not found"})
        except Exception as exc:
            return self._send(400, {"error": str(exc)})

    def do_POST(self) -> None:
        path = self.path.strip("/").split("/")
        try:
            body = self._json()
            if path == ["seed"]:
                return self._send(200, self.service.seed(reset=body.get("reset", False)))
            if len(path) == 2 and path[0] == "tickets" and path[1] and body.get("operation") == "triage":
                return self._send(200, self.service.triage(path[1]))
            if len(path) == 2 and path[0] == "tickets" and body.get("operation") == "draft-reply":
                return self._send(200, self.service.draft(path[1]))
            if path == ["tool-actions"]:
                return self._send(201, self.service.create_action(body))
            if len(path) == 3 and path[0] == "tool-actions" and path[2] == "approve":
                return self._send(200, self.service.approve_action(path[1], body.get("reviewer_id", "demo-manager"), body.get("decision", "rejected"), body.get("reason", "")))
            if len(path) == 3 and path[0] == "tool-actions" and path[2] == "execute":
                return self._send(200, self.service.execute_action(path[1]))
            if path == ["eval-runs"]:
                return self._send(200, self.service.evaluate())
            return self._send(404, {"error": "not found"})
        except KeyError as exc:
            return self._send(404, {"error": f"not found: {exc.args[0]}"})
        except PermissionError as exc:
            return self._send(403, {"error": str(exc)})
        except Exception as exc:
            return self._send(400, {"error": str(exc)})


def serve(service: TrustDesk, host: str = "127.0.0.1", port: int = 8000) -> None:
    Handler.service = service
    server = ThreadingHTTPServer((host, port), Handler)
    print(f"TrustDesk running at http://{host}:{port}")
    server.serve_forever()

