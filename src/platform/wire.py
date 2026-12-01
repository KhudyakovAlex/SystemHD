"""Кадры BACnet платформы и разбор ответов. Точки контроллера сюда не зашиты."""

from __future__ import annotations

from dataclasses import dataclass

from emulator.codec import (
    MAX_APDU,
    NO_SEGMENTATION,
    READ_PROPERTY,
    WRITE_PROPERTY,
    WHO_IS,
    DecodeError,
    bvlc,
    context_object_id,
    context_unsigned,
    encode_abort,
    encode_confirmed,
    encode_error,
    encode_iam,
    encode_read_ack,
    encode_reject,
    encode_simple_ack,
    encode_value,
    extract_apdu,
    read_application,
    read_tag,
)

from .station import Station


class ProtocolError(Exception):
    pass


@dataclass(frozen=True, slots=True)
class RemotePoint:
    object_type: int
    instance: int
    name: str
    analog: bool
    value: float


@dataclass(frozen=True, slots=True)
class RemoteDevice:
    online: bool
    name: str
    instance: int | None
    error: str
    points: list[RemotePoint]


def whois_packet() -> bytes:
    return bvlc(bytes((0x10, WHO_IS)))


def handle_local(station: Station, packet: bytes) -> bytes | None:
    apdu = extract_apdu(packet)
    if not apdu:
        return None
    kind = apdu[0] >> 4
    if kind == 1:
        try:
            return _who_is(station, apdu)
        except DecodeError:
            return None
    if kind != 0 or len(apdu) < 4:
        return None
    if apdu[0] & 0x08:
        return encode_abort(apdu[2])
    invoke_id = apdu[2]
    service = apdu[3]
    try:
        if service == READ_PROPERTY:
            object_type, instance, property_id, array_index = _target(apdu)
            payload = _read(station, object_type, instance, property_id, array_index)
            return encode_read_ack(invoke_id, object_type, instance, property_id, payload, array_index)
        if service == WRITE_PROPERTY:
            object_type, instance, property_id, value_type, value = _write_args(apdu)
            _write(station, object_type, instance, property_id, value_type, value)
            return encode_simple_ack(invoke_id, WRITE_PROPERTY)
        return encode_reject(invoke_id)
    except ProtocolError as exc:
        return encode_error(invoke_id, service, exc.args[0], exc.args[1])
    except DecodeError:
        return encode_error(invoke_id, service, 2, 9)


def probe_device(host: str, port: int, timeout: float = 0.5) -> RemoteDevice:
    """Только проверка, что шлюз System HD отвечает. Клеммы не читаются."""
    if not host:
        return RemoteDevice(False, "", None, "адрес не задан", [])
    try:
        instance = _iam_instance(exchange(whois_packet(), host, port, timeout))
        name = _one_string(host, port, 8, instance, 77, timeout)
        return RemoteDevice(True, name, instance, "", [])
    except (ProtocolError, OSError, TimeoutError) as exc:
        text = "нет ответа" if isinstance(exc, (OSError, TimeoutError)) else str(exc)
        return RemoteDevice(False, "", None, text, [])


def poll_device(host: str, port: int, timeout: float = 0.5) -> RemoteDevice:
    if not host:
        return RemoteDevice(False, "", None, "адрес не задан", [])
    try:
        instance = _iam_instance(exchange(whois_packet(), host, port, timeout))
        name = _one_string(host, port, 8, instance, 77, timeout)
        points: list[RemotePoint] = []
        for object_type, object_instance in _identifiers(host, port, instance, timeout):
            if object_type == 8:
                continue
            try:
                point_name = _one_string(host, port, object_type, object_instance, 77, timeout)
                analog, present = _present(host, port, object_type, object_instance, timeout)
            except (ProtocolError, OSError, TimeoutError):
                continue
            points.append(RemotePoint(object_type, object_instance, point_name, analog, present))
        return RemoteDevice(True, name, instance, "", points)
    except (ProtocolError, OSError, TimeoutError) as exc:
        text = "нет ответа" if isinstance(exc, (OSError, TimeoutError)) else str(exc)
        return RemoteDevice(False, "", None, text, [])


def write_remote(
    host: str,
    port: int,
    object_type: int,
    instance: int,
    value: float,
    analog: bool,
    timeout: float = 0.8,
) -> None:
    if analog:
        encoded = encode_value("real", float(value))
    else:
        number = int(value)
        if number not in {0, 1}:
            raise ValueError("дискретное значение 0 или 1")
        encoded = encode_value("enumerated", number)
    body = context_object_id(0, object_type, instance) + context_unsigned(1, 85)
    body += b"\x3e" + encoded + b"\x3f"
    reply = exchange(encode_confirmed(WRITE_PROPERTY, body), host, port, timeout)
    apdu = extract_apdu(reply)
    if not apdu:
        raise ProtocolError("пустой ответ")
    if apdu[0] >> 4 == 5:
        raise ProtocolError("запись отклонена")
    if apdu[0] >> 4 != 2:
        raise ProtocolError("нет подтверждения")


def exchange(payload: bytes, host: str, port: int, timeout: float) -> bytes:
    import socket

    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.settimeout(timeout)
    try:
        sock.sendto(payload, (host, port))
        data, _addr = sock.recvfrom(4096)
        return data
    finally:
        sock.close()


def _who_is(station: Station, apdu: bytes) -> bytes | None:
    if len(apdu) < 2 or apdu[1] != WHO_IS:
        return None
    low, high = _limits(apdu)
    if low is not None and high is not None and not low <= station.instance <= high:
        return None
    return encode_iam(station.instance, MAX_APDU, NO_SEGMENTATION, 0)


def _limits(apdu: bytes) -> tuple[int | None, int | None]:
    low = None
    high = None
    offset = 2
    while offset < len(apdu):
        tag, offset = read_tag(apdu, offset)
        if tag.number == 0:
            low = int.from_bytes(tag.value, "big")
        elif tag.number == 1:
            high = int.from_bytes(tag.value, "big")
    return low, high


def _read(station: Station, object_type: int, instance: int, property_id: int, array_index: int | None) -> bytes:
    if object_type == 8 and instance == station.instance:
        return _read_device(station, property_id, array_index)
    tag = station.tag(object_type, instance)
    if tag is None:
        raise ProtocolError(1, 31)
    if array_index is not None:
        raise ProtocolError(2, 50)
    if property_id == 75:
        return encode_value("object-identifier", (object_type, instance))
    if property_id == 77:
        return encode_value("character-string", tag.name)
    if property_id == 79:
        return encode_value("enumerated", object_type)
    if property_id == 85:
        with station.lock:
            current = station.values[(object_type, instance)]
        if tag.analog:
            return encode_value("real", current)
        return encode_value("enumerated", int(current))
    raise ProtocolError(2, 32)


def _read_device(station: Station, property_id: int, array_index: int | None) -> bytes:
    if property_id == 76:
        return _object_list(station, array_index)
    if array_index is not None:
        raise ProtocolError(2, 50)
    fields: dict[int, tuple[str, object]] = {
        75: ("object-identifier", (8, station.instance)),
        77: ("character-string", station.name),
        79: ("enumerated", 8),
        28: ("character-string", "Эмулятор диспетчеризации Systeme Platform"),
        70: ("character-string", "Systeme Platform"),
        121: ("character-string", "Systeme Electric"),
        120: ("unsigned", 0),
    }
    found = fields.get(property_id)
    if found is None:
        raise ProtocolError(2, 32)
    return encode_value(found[0], found[1])


def _object_list(station: Station, array_index: int | None) -> bytes:
    identifiers = [(8, station.instance), *((tag.object_type, tag.instance) for tag in station.tags)]
    if array_index is None:
        return b"".join(encode_value("object-identifier", item) for item in identifiers)
    if array_index == 0:
        return encode_value("unsigned", len(identifiers))
    if 1 <= array_index <= len(identifiers):
        return encode_value("object-identifier", identifiers[array_index - 1])
    raise ProtocolError(2, 42)


def _write(
    station: Station,
    object_type: int,
    instance: int,
    property_id: int,
    value_type: str,
    value: object,
) -> None:
    if property_id != 85:
        raise ProtocolError(2, 40)
    tag = station.tag(object_type, instance)
    if tag is None:
        raise ProtocolError(1, 31)
    if value_type == "null":
        stored = tag.initial
    elif tag.analog:
        if value_type not in {"real", "double", "unsigned", "signed"} or isinstance(value, bool):
            raise ProtocolError(2, 9)
        stored = float(value)  # type: ignore[arg-type]
    else:
        stored = float(_binary(value_type, value))
    with station.lock:
        station.values[(object_type, instance)] = stored
        station.log.append(f"запись {tag.name} = {_shown(tag.analog, stored)}")


def _binary(value_type: str, value: object) -> int:
    if value_type == "boolean":
        return 1 if value else 0
    if value_type not in {"enumerated", "unsigned", "signed"} or isinstance(value, bool) or value not in {0, 1}:
        raise ProtocolError(2, 37)
    return int(value)  # type: ignore[arg-type]


def _target(apdu: bytes) -> tuple[int, int, int, int | None]:
    object_type, instance, property_id, array_index, offset = _header(apdu)
    if offset != len(apdu):
        raise DecodeError("лишние данные")
    return object_type, instance, property_id, array_index


def _write_args(apdu: bytes) -> tuple[int, int, int, str, object]:
    object_type, instance, property_id, _array_index, offset = _header(apdu)
    if offset >= len(apdu) or apdu[offset] != 0x3E:
        raise DecodeError("нет значения")
    value_type, value, offset = read_application(apdu, offset + 1)
    tag, offset = read_tag(apdu, offset)
    if not tag.closing or tag.number != 3 or offset != len(apdu):
        raise DecodeError("значение")
    return object_type, instance, property_id, value_type, value


def _header(apdu: bytes) -> tuple[int, int, int, int | None, int]:
    offset = 4
    object_type = None
    instance = None
    property_id = None
    array_index = None
    while offset < len(apdu):
        if apdu[offset] == 0x3E:
            break
        tag, offset = read_tag(apdu, offset)
        if tag.number == 0 and len(tag.value) == 4:
            raw = int.from_bytes(tag.value, "big")
            object_type, instance = raw >> 22, raw & 0x3FFFFF
        elif tag.number == 1:
            property_id = int.from_bytes(tag.value, "big")
        elif tag.number == 2:
            array_index = int.from_bytes(tag.value, "big")
    if object_type is None or instance is None or property_id is None:
        raise DecodeError("нет объекта")
    return object_type, instance, property_id, array_index, offset


def _iam_instance(packet: bytes) -> int:
    apdu = extract_apdu(packet)
    if not apdu or len(apdu) < 3 or apdu[0] >> 4 != 1 or apdu[1] != 0:
        raise ProtocolError("не I-Am")
    kind, value, _offset = read_application(apdu, 2)
    if kind != "object-identifier" or not isinstance(value, tuple) or value[0] != 8:
        raise ProtocolError("не устройство")
    return int(value[1])


def _identifiers(host: str, port: int, instance: int, timeout: float) -> list[tuple[int, int]]:
    found = []
    for kind, value in _ack_values(_read_packet(host, port, 8, instance, 76, timeout)):
        if kind == "object-identifier" and isinstance(value, tuple):
            found.append((int(value[0]), int(value[1])))
    return found


def _one_string(host: str, port: int, object_type: int, instance: int, property_id: int, timeout: float) -> str:
    values = _ack_values(_read_packet(host, port, object_type, instance, property_id, timeout))
    if not values or values[0][0] != "character-string" or not isinstance(values[0][1], str):
        raise ProtocolError("нет имени")
    return values[0][1]


def _present(host: str, port: int, object_type: int, instance: int, timeout: float) -> tuple[bool, float]:
    values = _ack_values(_read_packet(host, port, object_type, instance, 85, timeout))
    if not values:
        raise ProtocolError("нет значения")
    kind, value = values[0]
    if kind in {"real", "double"} and isinstance(value, (int, float)) and not isinstance(value, bool):
        return True, float(value)
    if kind in {"enumerated", "unsigned", "signed"} and isinstance(value, int) and not isinstance(value, bool):
        return False, float(value)
    if kind == "boolean":
        return False, 1.0 if value else 0.0
    raise ProtocolError("непонятное значение")


def _read_packet(host: str, port: int, object_type: int, instance: int, property_id: int, timeout: float) -> bytes:
    body = context_object_id(0, object_type, instance) + context_unsigned(1, property_id)
    return exchange(encode_confirmed(READ_PROPERTY, body), host, port, timeout)


def _ack_values(packet: bytes) -> list[tuple[str, object]]:
    apdu = extract_apdu(packet)
    if not apdu:
        raise ProtocolError("пустой ответ")
    if apdu[0] >> 4 == 5:
        raise ProtocolError("отказ")
    if apdu[0] >> 4 != 3:
        raise ProtocolError("не чтение")
    offset = 3
    values: list[tuple[str, object]] = []
    while offset < len(apdu):
        if apdu[offset] == 0x3E:
            offset += 1
            while offset < len(apdu) and apdu[offset] != 0x3F:
                kind, value, offset = read_application(apdu, offset)
                values.append((kind, value))
            return values
        _tag, offset = read_tag(apdu, offset)
    raise ProtocolError("нет значения")


def _shown(analog: bool, value: float) -> str:
    if analog:
        return f"{value:.1f}"
    return "вкл" if value else "выкл"
