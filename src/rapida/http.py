"""Страница эмулятора RAPIDA. С Dominion он говорит по MQTT, не по этому HTTP."""

from __future__ import annotations

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from .device import Controller


_PAGE = Path(__file__).with_name("web") / "index.html"


def serve(controller: Controller, bind: str, port: int) -> ThreadingHTTPServer:
    handler = _handler(controller)
    return ThreadingHTTPServer((bind, port), handler)


def _handler(controller: Controller) -> type[BaseHTTPRequestHandler]:
    page = _PAGE.read_text(encoding="utf-8")

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:  # noqa: N802
            path, query = _split(self.path)
            if path == "/":
                self._send(200, "text/html; charset=utf-8", page.encode("utf-8"))
                return
            if path == "/api/state":
                self._send(200, "application/json; charset=utf-8", _dump(controller.snapshot()))
                return
            self._send(404, "text/plain; charset=utf-8", "нет страницы".encode("utf-8"))

        def do_POST(self) -> None:  # noqa: N802
            path, query = _split(self.path)
            try:
                payload = _body(self)
            except ValueError as exc:
                self._send(400, "text/plain; charset=utf-8", str(exc).encode("utf-8"))
                return
            if path == "/api/light":
                try:
                    light_id = int(payload["id"])
                    if "brightness" in payload:
                        controller.set_brightness(light_id, int(payload["brightness"]))
                    elif "on" in payload:
                        controller.set_on(light_id, bool(payload["on"]))
                    else:
                        raise ValueError("нужна яркость или питание")
                except (KeyError, TypeError, ValueError) as exc:
                    self._send(400, "text/plain; charset=utf-8", str(exc).encode("utf-8"))
                    return
                self._send(200, "application/json; charset=utf-8", _dump(controller.snapshot()))
                return
            if path == "/api/sensor":
                try:
                    if payload.get("kind") == "lux":
                        controller.set_lux(int(payload["value"]))
                    elif payload.get("kind") == "presence":
                        controller.set_presence(bool(payload["value"]))
                    else:
                        raise ValueError("нет датчика")
                except (KeyError, TypeError, ValueError) as exc:
                    self._send(400, "text/plain; charset=utf-8", str(exc).encode("utf-8"))
                    return
                self._send(200, "application/json; charset=utf-8", _dump(controller.snapshot()))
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


def _split(raw: str) -> tuple[str, dict[str, list[str]]]:
    parsed = urlsplit(raw)
    return parsed.path, parse_qs(parsed.query)


def _body(handler: BaseHTTPRequestHandler) -> dict[str, object]:
    length = int(handler.headers.get("Content-Length", "0"))
    if length > 8000:
        raise ValueError("слишком длинный запрос")
    raw = handler.rfile.read(length)
    try:
        payload = json.loads(raw.decode("utf-8")) if raw else {}
    except json.JSONDecodeError as exc:
        raise ValueError("нужен json") from exc
    if not isinstance(payload, dict):
        raise ValueError("нужен объект")
    return payload


def _dump(payload: dict[str, object]) -> bytes:
    return json.dumps(payload, ensure_ascii=False).encode("utf-8")
