"""Штатные входы и выходы HD1407: 6 DI, 8 UI, 3 DO, 2 AO, 2 VO."""

from dataclasses import dataclass


ANALOG_INPUT = 0
ANALOG_OUTPUT = 1
BINARY_INPUT = 3
BINARY_OUTPUT = 4
DEVICE = 8

PRESENT_VALUE = 85


@dataclass(frozen=True, slots=True)
class PointSpec:
    object_type: int
    instance: int
    name: str
    description: str
    analog: bool
    output: bool


def hd1407_points() -> list[PointSpec]:
    points: list[PointSpec] = []
    for index in range(1, 7):
        points.append(
            PointSpec(BINARY_INPUT, index, f"DI{index}", f"Дискретный вход {index}", False, False)
        )
    for index in range(1, 9):
        points.append(
            PointSpec(
                ANALOG_INPUT, index, f"UI{index}", f"Универсальный вход {index}", True, False
            )
        )
    for index in range(1, 4):
        points.append(
            PointSpec(
                BINARY_OUTPUT, index, f"DO{index}", f"Дискретный выход {index}", False, True
            )
        )
    for index in range(1, 3):
        points.append(
            PointSpec(
                ANALOG_OUTPUT, index, f"AO{index}", f"Аналоговый выход {index}", True, True
            )
        )
    for index, instance in enumerate((3, 4), start=1):
        points.append(
            PointSpec(
                ANALOG_OUTPUT,
                instance,
                f"VO{index}",
                f"Выход напряжения {index}",
                True,
                True,
            )
        )
    return points
