"""Состояние платформы: свои точки и выбранный путь к Dominion."""

from __future__ import annotations

from collections import deque
import threading

from .points import Tag, platform_tags


class Station:
    def __init__(self, *, instance: int, name: str, port: int, hd_host: str, hd_port: int) -> None:
        self.instance = instance
        self.name = name
        self.port = port
        self.hd_host = hd_host
        self.hd_port = hd_port
        self.mode = "direct"
        self.tags = platform_tags()
        self.values = {(tag.object_type, tag.instance): tag.initial for tag in self.tags}
        self.hd_online = False
        self.hd_error = ""
        self.log: deque[str] = deque(maxlen=40)
        self.lock = threading.Lock()

    def tag(self, object_type: int, instance: int) -> Tag | None:
        for item in self.tags:
            if item.object_type == object_type and item.instance == instance:
                return item
        return None

    def set_mode(self, mode: str) -> None:
        if mode not in {"direct", "hd"}:
            raise ValueError("режим direct или hd")
        with self.lock:
            self.mode = mode
            self.log.append("напрямую" if mode == "direct" else "через шлюз System HD")

    def set_local(self, object_type: int, instance: int, value: float) -> None:
        tag = self.tag(object_type, instance)
        if tag is None:
            raise KeyError("нет точки")
        stored = _stored(tag.analog, value)
        with self.lock:
            self.values[(object_type, instance)] = stored
            path = "напрямую" if self.mode == "direct" else "через шлюз"
            self.log.append(f"{path} {tag.name} = {_text(tag.analog, stored)}")

    def apply_remote(self, *, online: bool, error: str) -> None:
        with self.lock:
            changed = online != self.hd_online
            self.hd_online = online
            self.hd_error = error
            if changed:
                self.log.append("шлюз System HD на связи" if online else "шлюз System HD молчит")

    def snapshot(self) -> dict[str, object]:
        with self.lock:
            return {
                "mode": self.mode,
                "self": {
                    "name": self.name,
                    "instance": self.instance,
                    "port": self.port,
                    "points": [
                        {
                            "objectType": tag.object_type,
                            "instance": tag.instance,
                            "name": tag.name,
                            "analog": tag.analog,
                            "value": self.values[(tag.object_type, tag.instance)],
                        }
                        for tag in self.tags
                    ],
                },
                "hd": {
                    "online": self.hd_online,
                    "error": self.hd_error,
                },
                "log": list(self.log),
            }


def _stored(analog: bool, value: float) -> float:
    if analog:
        return float(value)
    number = int(value)
    if number not in {0, 1}:
        raise ValueError("дискретное значение 0 или 1")
    return float(number)


def _text(analog: bool, value: float) -> str:
    if analog:
        return f"{float(value):.1f}"
    return "вкл" if value else "выкл"
