"""Точки диспетчеризации Systeme Platform. Это не клеммы контроллера."""

from dataclasses import dataclass


ANALOG_VALUE = 2
BINARY_VALUE = 5


@dataclass(frozen=True, slots=True)
class Tag:
    object_type: int
    instance: int
    name: str
    analog: bool
    initial: float


def platform_tags() -> list[Tag]:
    return [
        Tag(ANALOG_VALUE, 1, "Уставка", True, 21.0),
        Tag(ANALOG_VALUE, 2, "Факт", True, 20.5),
        Tag(BINARY_VALUE, 1, "Команда", False, 0),
        Tag(BINARY_VALUE, 2, "Готовность", False, 1),
    ]
