"""Веб-сервер эмулятора Systeme Platform."""

from __future__ import annotations

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path

from .station import Station


_PAGE = Path(__file__).with_name("web") / "index.html"


def serve(station: Station, bind: str, port: int) -> ThreadingHTTPServer:
    handler = _handler(station)
    server = ThreadingHTTPServer((bind, port), handler)
    return server


def _handler(station: Station) -> type[BaseHTTPRequestHandler]:
    page = _PAGE.read_text(encoding="utf-8")

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:  # noqa: N802
            if self.path.split("?", 1)[0] == "/":
                body = page.encode("utf-8")
                self._send(200, "text/html; charset=utf-8", body)
                return
            if self.path.split("?", 1)[0] == "/api/state":
                self._send(200, "application/json; charset=utf-8", _dump(station.snapshot()))
                return
            self._send(404, "text/plain; charset=utf-8", "нет страницы".encode("utf-8"))

        def do_POST(self) -> None:  # noqa: N802
            path = self.path.split("?", 1)[0]
            try:
                payload = _body(self)
            except ValueError as exc:
                self._send(400, "text/plain; charset=utf-8", str(exc).encode("utf-8"))
                return
            if path == "/api/mode":
                try:
                    station.set_mode(str(payload.get("mode", "")))
                except ValueError as exc:
                    self._send(400, "text/plain; charset=utf-8", str(exc).encode("utf-8"))
                    return
                self._send(200, "application/json; charset=utf-8", _dump(station.snapshot()))
                return
            if path == "/api/write":
                _write(self, station, payload)
                return
            self._send(404, "text/plain; charset=utf-8", "нет страницы".encode("utf-8"))

        def log_message(self, fmt: str, *args: object) -> None:
            del fmt, args

        def _send(self, status: int, content_type: str, body: bytes) -> None:
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    return Handler


def _write(handler: BaseHTTPRequestHandler, station: Station, payload: dict[str, object]) -> None:
    try:
        target = str(payload["target"])
        object_type = int(payload["objectType"])  # type: ignore[arg-type]
        instance = int(payload["instance"])  # type: ignore[arg-type]
        value = float(payload["value"])  # type: ignore[arg-type]
    except (KeyError, TypeError, ValueError):
        handler._send(400, "text/plain; charset=utf-8", "неполная запись".encode("utf-8"))
        return
    if target != "self":
        handler._send(400, "text/plain; charset=utf-8", "запись только своих точек".encode("utf-8"))
        return
    try:
        station.set_local(object_type, instance, value)
    except (KeyError, ValueError) as exc:
        handler._send(400, "text/plain; charset=utf-8", str(exc).encode("utf-8"))
        return
    handler._send(200, "application/json; charset=utf-8", _dump(station.snapshot()))


def _body(handler: BaseHTTPRequestHandler) -> dict[str, object]:
    length = int(handler.headers.get("Content-Length", "0"))
    if length > 8000:
        raise ValueError("слишком длинный запрос")
    raw = handler.rfile.read(length)
    try:
        payload = json.loads(raw.decode("utf-8"))
    except json.JSONDecodeError as exc:
        raise ValueError("нужен json") from exc
    if not isinstance(payload, dict):
        raise ValueError("нужен объект")
    return payload


def _dump(payload: dict[str, object]) -> bytes:
    return json.dumps(payload, ensure_ascii=False).encode("utf-8")
