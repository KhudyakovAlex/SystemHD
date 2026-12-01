"""Состояние устройства HD1407 и свойства BACnet."""

from __future__ import annotations

from collections import deque
import math
import threading

from .codec import MAX_APDU, NO_SEGMENTATION, bitstring, encode_value
from .points import (
    DEVICE,
    PRESENT_VALUE,
    PointSpec,
    hd1407_points,
)


class BacnetError(Exception):
    def __init__(self, error_class: int, error_code: int) -> None:
        super().__init__(f"{error_class}/{error_code}")
        self.error_class = error_class
        self.error_code = error_code


class Point:
    def __init__(self, spec: PointSpec) -> None:
        self.spec = spec
        self.direct: float | int = 0.0 if spec.analog else 0
        self.slots: list[float | int | None] = [None] * 16

    def present(self) -> float | int:
        if self.spec.output:
            for value in self.slots:
                if value is not None:
                    return value
            return 0.0 if self.spec.analog else 0
        return self.direct


class Device:
    def __init__(self, instance: int = 1407, name: str = "HD1407", vendor_id: int = 0) -> None:
        if isinstance(instance, bool) or not isinstance(instance, int) or not 0 <= instance <= 4_194_302:
            raise ValueError("device instance 0..4194302")
        if isinstance(vendor_id, bool) or not isinstance(vendor_id, int) or not 0 <= vendor_id <= 65535:
            raise ValueError("vendor id 0..65535")
        self.instance = instance
        self.name = name
        self.vendor_id = vendor_id
        self.revision = 1
        self.lock = threading.Lock()
        self.log: deque[str] = deque(maxlen=40)
        self.points = {(spec.object_type, spec.instance): Point(spec) for spec in hd1407_points()}

    def panel_state(self) -> dict[str, object]:
        with self.lock:
            return {
                "name": self.name,
                "log": list(self.log),
                "values": {key: point.present() for key, point in self.points.items()},
            }

    def rename(self, name: str) -> None:
        with self.lock:
            self.name = name.strip() or self.name

    def set_present(self, object_type: int, instance: int, value: float) -> None:
        with self.lock:
            point = self.points[(object_type, instance)]
            if point.spec.analog:
                self._write_present(point, "real", float(value), None)
            else:
                self._write_present(point, "enumerated", 1 if value else 0, None)
            self._bump()

    def reset_values(self) -> None:
        with self.lock:
            for point in self.points.values():
                point.direct = 0.0 if point.spec.analog else 0
                point.slots = [None] * 16
            self._bump()
            self.log.append("сброс значений")

    def _bump(self) -> None:
        self.revision = self.revision + 1 if self.revision < 0xFFFFFFFF else 1

    def identifiers(self) -> list[tuple[int, int]]:
        return [(DEVICE, self.instance), *self.points.keys()]

    def read_property(
        self,
        object_type: int,
        instance: int,
        property_id: int,
        array_index: int | None,
    ) -> bytes:
        point = self._point(object_type, instance)
        if point is None:
            return self._read_device(property_id, array_index)
        if array_index is not None:
            raise BacnetError(2, 50)
        spec = point.spec
        if property_id == 75:
            return encode_value("object-identifier", (spec.object_type, spec.instance))
        if property_id == 77:
            return encode_value("character-string", spec.name)
        if property_id == 79:
            return encode_value("enumerated", spec.object_type)
        if property_id == 28:
            return encode_value("character-string", spec.description)
        if property_id == 81:
            return encode_value("boolean", False)
        if property_id == 111:
            return encode_value("bit-string", (4, b"\x00"))
        if property_id == 117 and spec.analog:
            return encode_value("enumerated", 95)
        if property_id == PRESENT_VALUE:
            return self._encode_present(point)
        raise BacnetError(2, 32)

    def write_property(
        self,
        object_type: int,
        instance: int,
        property_id: int,
        array_index: int | None,
        value_type: str,
        value: object,
        priority: int | None,
    ) -> None:
        if array_index is not None:
            raise BacnetError(2, 50)
        point = self._point(object_type, instance)
        if point is None:
            if property_id == PRESENT_VALUE:
                raise BacnetError(2, 32)
            self._read_device(property_id, None)
            raise BacnetError(2, 40)
        if property_id != PRESENT_VALUE:
            self.read_property(object_type, instance, property_id, None)
            raise BacnetError(2, 40)
        self._write_present(point, value_type, value, priority)
        self._bump()

    def _read_device(self, property_id: int, array_index: int | None) -> bytes:
        if property_id == 76:
            return self._object_list(array_index)
        if array_index is not None:
            raise BacnetError(2, 50)
        values: dict[int, tuple[str, object]] = {
            75: ("object-identifier", (DEVICE, self.instance)),
            77: ("character-string", self.name),
            79: ("enumerated", DEVICE),
            28: ("character-string", "Эмулятор контроллера SystemeHD HD1407"),
            70: ("character-string", "HD1407"),
            44: ("character-string", "08.11.01.01"),
            12: ("character-string", "0.1.0"),
            121: ("character-string", "Systeme Electric"),
            120: ("unsigned", self.vendor_id),
            112: ("enumerated", 0),
            98: ("unsigned", 1),
            139: ("unsigned", 19),
            62: ("unsigned", MAX_APDU),
            107: ("enumerated", NO_SEGMENTATION),
            11: ("unsigned", 3000),
            73: ("unsigned", 3),
            155: ("unsigned", self.revision),
            97: ("bit-string", bitstring({12, 15, 26, 34}, 35)),
            96: ("bit-string", bitstring({0, 1, 3, 4, 8}, 16)),
        }
        found = values.get(property_id)
        if found is None:
            raise BacnetError(2, 32)
        return encode_value(found[0], found[1])

    def _object_list(self, array_index: int | None) -> bytes:
        identifiers = self.identifiers()
        if array_index is None:
            return b"".join(
                encode_value("object-identifier", item) for item in identifiers
            )
        if array_index == 0:
            return encode_value("unsigned", len(identifiers))
        if 1 <= array_index <= len(identifiers):
            return encode_value("object-identifier", identifiers[array_index - 1])
        raise BacnetError(2, 42)

    def _encode_present(self, point: Point) -> bytes:
        value = point.present()
        if point.spec.analog:
            return encode_value("real", value)
        return encode_value("enumerated", value)

    def _write_present(
        self,
        point: Point,
        value_type: str,
        value: object,
        priority: int | None,
    ) -> None:
        if value_type == "null":
            if point.spec.output:
                point.slots[self._priority(priority) - 1] = None
            else:
                point.direct = 0.0 if point.spec.analog else 0
            return
        stored: float | int
        if point.spec.analog:
            stored = self._analog(value_type, value)
        else:
            stored = self._binary(value_type, value)
        if point.spec.output:
            point.slots[self._priority(priority) - 1] = stored
        else:
            point.direct = stored

    def _point(self, object_type: int, instance: int) -> Point | None:
        if object_type == DEVICE and instance == self.instance:
            return None
        point = self.points.get((object_type, instance))
        if point is None:
            raise BacnetError(1, 31)
        return point

    @staticmethod
    def _priority(priority: int | None) -> int:
        if priority is None:
            return 16
        if isinstance(priority, bool) or not isinstance(priority, int) or not 1 <= priority <= 16:
            raise BacnetError(2, 37)
        return priority

    @staticmethod
    def _analog(value_type: str, value: object) -> float:
        if value_type not in {"real", "double", "unsigned", "signed"}:
            raise BacnetError(2, 9)
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise BacnetError(2, 9)
        number = float(value)
        if not math.isfinite(number):
            raise BacnetError(2, 37)
        return number

    @staticmethod
    def _binary(value_type: str, value: object) -> int:
        if value_type == "boolean":
            if not isinstance(value, bool):
                raise BacnetError(2, 9)
            return 1 if value else 0
        if value_type not in {"enumerated", "unsigned", "signed"}:
            raise BacnetError(2, 9)
        if isinstance(value, bool) or not isinstance(value, int) or value not in {0, 1}:
            raise BacnetError(2, 37)
        return value
