"""Короткое дерево MQTT как у RAPIDA на объекте: 10 светильников."""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass
import json
import threading


PROJECT = 1
BUS = 0


@dataclass(slots=True)
class Light:
    id: int
    name: str
    line: int
    address: int
    gear: int
    location: int
    on: bool
    brightness: int


def default_lights() -> list[Light]:
    lights: list[Light] = []
    for number in range(1, 11):
        lights.append(
            Light(
                id=number,
                name=f"Светильник {number}",
                line=1,
                address=number,
                gear=100 + number,
                location=1 if number <= 5 else 2,
                on=number <= 3,
                brightness=80 if number <= 3 else 0,
            )
        )
    return lights


class Controller:
    def __init__(self, name: str = "AWADA RAPIDA") -> None:
        self.name = name
        self.project = PROJECT
        self.lights = default_lights()
        self.lux = 320
        self.presence = False
        self.log: deque[str] = deque(maxlen=40)
        self.lock = threading.Lock()
        self.listener = None

    def apply(self, topic: str, payload: bytes) -> None:
        command = _command(topic)
        if command is None:
            return
        value = _value(payload)
        kind, item_id = command
        if kind == "brightness" and isinstance(value, int) and not isinstance(value, bool):
            self.set_brightness(item_id, value, source="mqtt")
        elif kind == "on" and isinstance(value, bool):
            self.set_on(item_id, value, source="mqtt")
        elif kind == "lux" and isinstance(value, int) and not isinstance(value, bool):
            self.set_lux(value, source="mqtt")
        elif kind == "presence" and isinstance(value, bool):
            self.set_presence(value, source="mqtt")

    def set_brightness(self, light_id: int, brightness: int, source: str = "web") -> None:
        level = max(0, min(100, int(brightness)))
        with self.lock:
            light = self._light(light_id)
            if light is None:
                raise KeyError("нет светильника")
            light.brightness = level
            light.on = level > 0
            self.log.append(f"{source}: {light.name} яркость {level}")
            topics = self._light_topics(light)
        self._emit(topics)

    def set_on(self, light_id: int, on: bool, source: str = "web") -> None:
        with self.lock:
            light = self._light(light_id)
            if light is None:
                raise KeyError("нет светильника")
            light.on = bool(on)
            if not light.on:
                light.brightness = 0
            elif light.brightness == 0:
                light.brightness = 80
            self.log.append(f"{source}: {light.name} = {'вкл' if light.on else 'выкл'}")
            topics = self._light_topics(light)
        self._emit(topics)

    def set_lux(self, lux: int, source: str = "web") -> None:
        level = max(0, min(10000, int(lux)))
        with self.lock:
            self.lux = level
            self.log.append(f"{source}: освещённость {level}")
            topic = _lux_topic()
        self._emit([(topic, _state(level))])

    def set_presence(self, present: bool, source: str = "web") -> None:
        with self.lock:
            self.presence = bool(present)
            self.log.append(f"{source}: присутствие = {'да' if self.presence else 'нет'}")
            topic = _presence_topic()
            payload = _state(self.presence)
        self._emit([(topic, payload)])

    def snapshot(self) -> dict[str, object]:
        with self.lock:
            lights = [
                {
                    "id": light.id,
                    "name": light.name,
                    "on": light.on,
                    "brightness": light.brightness,
                    "location": light.location,
                    "topic": _brightness_topic(light.id),
                }
                for light in self.lights
            ]
            sensors = [
                {"kind": "lux", "name": "Освещённость", "value": self.lux, "topic": _lux_topic()},
                {"kind": "presence", "name": "Присутствие", "value": self.presence, "topic": _presence_topic()},
            ]
            return {
                "name": self.name,
                "project": self.project,
                "lights": lights,
                "sensors": sensors,
                "log": list(self.log),
            }

    def messages(self) -> list[tuple[str, bytes]]:
        with self.lock:
            rows: list[tuple[str, bytes]] = [
                (_header_project(), _raw({"id": self.project, "name": self.name})),
                (_header_firmware(), _raw({"version": "emu"})),
                (_hardware_topic(), _raw({"type": "Dali", "id": 1, "line": 1})),
            ]
            for location in (1, 2):
                rows.append((_location_topic(location), _raw({"type": "Location", "id": location})))
                rows.append((_area_topic(location), _raw({"type": "LightingArea", "id": location})))
                rows.append((_location_on_topic(location), _state(self._location_on(location))))
            rows.append((_sensor_topic("LightSensor"), _raw({"type": "LightSensor", "id": 1, "name": "Освещённость"})))
            rows.append((_sensor_topic("PresenceSensor"), _raw({"type": "PresenceSensor", "id": 1, "name": "Присутствие"})))
            rows.append((_lux_topic(), _state(self.lux)))
            rows.append((_presence_topic(), _state(self.presence)))
            for light in self.lights:
                rows.append((_config_topic(light.id), _raw(_config(light))))
                rows.extend(self._light_state(light))
            return rows

    def _light(self, light_id: int) -> Light | None:
        for light in self.lights:
            if light.id == light_id:
                return light
        return None

    def _location_on(self, location: int) -> bool:
        return any(light.on for light in self.lights if light.location == location)

    def _light_topics(self, light: Light) -> list[tuple[str, bytes]]:
        rows = self._light_state(light)
        rows.append((_location_on_topic(light.location), _state(self._location_on(light.location))))
        return rows

    def _light_state(self, light: Light) -> list[tuple[str, bytes]]:
        level = light.brightness if light.on else 0
        return [
            (_brightness_topic(light.id), _state(level)),
            (_on_topic(light.id), _state(light.on)),
            (_tuning_topic(light), _state(level)),
            (_bus_topic(light), _state(level)),
        ]

    def _emit(self, rows: list[tuple[str, bytes]]) -> None:
        listener = self.listener
        if listener is None:
            return
        for topic, payload in rows:
            listener(topic, payload)


def _config(light: Light) -> dict[str, object]:
    return {
        "recipe": {"type": "Simple"},
        "type": "DimmingLight",
        "id": light.id,
        "name": light.name,
        "gear": light.gear,
        "location": light.location,
    }


def _command(topic: str) -> tuple[str, int] | None:
    parts = topic.strip().strip("/").split("/")
    if (
        len(parts) == 7
        and parts[0] == "Spread"
        and parts[1] in {"Set", "State"}
        and parts[2] == str(PROJECT)
        and parts[3] == "Equipment"
    ):
        try:
            item_id = int(parts[5])
        except ValueError:
            return None
        if parts[4] == "DimmingLight" and parts[6] == "BrightnessLevel":
            return "brightness", item_id
        if parts[4] == "DimmingLight" and parts[6] == "On":
            return "on", item_id
        if parts[4] == "LightSensor" and parts[6] == "CurrentLuminosity":
            return "lux", item_id
        if parts[4] == "PresenceSensor" and parts[6] == "On":
            return "presence", item_id
    return None


def _brightness_topic(light_id: int) -> str:
    return f"Spread/State/{PROJECT}/Equipment/DimmingLight/{light_id}/BrightnessLevel"


def _on_topic(light_id: int) -> str:
    return f"Spread/State/{PROJECT}/Equipment/DimmingLight/{light_id}/On"


def _config_topic(light_id: int) -> str:
    return f"Project/{PROJECT}/Local/Equipment/DimmingLight/{light_id}"


def _tuning_topic(light: Light) -> str:
    return f"Spread/State/{PROJECT}/Hardware/Dali/{light.line}/DaliDimmer/{light.gear}/Tuning"


def _bus_topic(light: Light) -> str:
    return f"Bus/State/Rapida/{BUS}/Dali/{light.line}/{light.address}/Status"


def _lux_topic() -> str:
    return f"Spread/State/{PROJECT}/Equipment/LightSensor/1/CurrentLuminosity"


def _presence_topic() -> str:
    return f"Spread/State/{PROJECT}/Equipment/PresenceSensor/1/On"


def _sensor_topic(kind: str) -> str:
    return f"Project/{PROJECT}/Local/Equipment/{kind}/1"


def _location_topic(location: int) -> str:
    return f"Project/{PROJECT}/Local/Location/{location}"


def _area_topic(location: int) -> str:
    return f"Project/{PROJECT}/Local/Equipment/LightingArea/{location}"


def _location_on_topic(location: int) -> str:
    return f"Spread/State/{PROJECT}/Location/{location}/Lighting/On"


def _hardware_topic() -> str:
    return f"Project/{PROJECT}/Local/Hardware/Dali/1"


def _header_project() -> str:
    return f"Project/{PROJECT}/Local/Header/Project"


def _header_firmware() -> str:
    return f"Project/{PROJECT}/Local/Header/Firmware"


def _state(value: object) -> bytes:
    return json.dumps({"value": value}, ensure_ascii=False).encode("utf-8")


def _raw(payload: dict[str, object]) -> bytes:
    return json.dumps(payload, ensure_ascii=False).encode("utf-8")


def _value(payload: bytes) -> object | None:
    text = payload.decode("utf-8", "replace").strip()
    lowered = text.lower()
    if lowered == "true":
        return True
    if lowered == "false":
        return False
    try:
        return int(text)
    except ValueError:
        pass
    try:
        parsed = json.loads(text)
    except json.JSONDecodeError:
        return None
    if isinstance(parsed, dict) and "value" in parsed:
        inner = parsed["value"]
        if isinstance(inner, float) and inner.is_integer():
            return int(inner)
        return inner
    if isinstance(parsed, bool):
        return parsed
    if isinstance(parsed, int):
        return parsed
    return None
