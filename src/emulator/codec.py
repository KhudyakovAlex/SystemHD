"""Кадры BACnet/IP, которые уже принимает клиент Dominion."""

from __future__ import annotations

import struct
from dataclasses import dataclass


MAX_APDU = 1476
NO_SEGMENTATION = 3
READ_PROPERTY = 12
WRITE_PROPERTY = 15
WHO_IS = 8
_INSTANCE_MASK = 0x3FFFFF


class DecodeError(ValueError):
    pass


@dataclass(frozen=True, slots=True)
class Tag:
    number: int
    opening: bool
    closing: bool
    value: bytes


def encode_iam(instance: int, max_apdu: int, segmentation: int, vendor_id: int) -> bytes:
    apdu = bytearray((0x10, 0x00))
    apdu += encode_value("object-identifier", (8, instance))
    apdu += encode_value("unsigned", max_apdu)
    apdu += encode_value("enumerated", segmentation)
    apdu += encode_value("unsigned", vendor_id)
    return bvlc(bytes(apdu))


def encode_simple_ack(invoke_id: int, service: int) -> bytes:
    return bvlc(bytes((0x20, invoke_id, service)))


def encode_error(invoke_id: int, service: int, error_class: int, error_code: int) -> bytes:
    apdu = bytes((0x50, invoke_id, service))
    apdu += encode_value("enumerated", error_class)
    apdu += encode_value("enumerated", error_code)
    return bvlc(apdu)


def encode_reject(invoke_id: int, reason: int = 9) -> bytes:
    return bvlc(bytes((0x60, invoke_id, reason)))


def encode_abort(invoke_id: int, reason: int = 4) -> bytes:
    return bvlc(bytes((0x71, invoke_id, reason)))


def encode_read_ack(
    invoke_id: int,
    object_type: int,
    instance: int,
    property_id: int,
    payload: bytes,
    array_index: int | None = None,
) -> bytes:
    apdu = bytearray((0x30, invoke_id, READ_PROPERTY))
    apdu += context_object_id(0, object_type, instance)
    apdu += context_unsigned(1, property_id)
    if array_index is not None:
        apdu += context_unsigned(2, array_index)
    apdu.append(0x3E)
    apdu += payload
    apdu.append(0x3F)
    return bvlc(bytes(apdu))


def encode_confirmed(service: int, payload: bytes, invoke_id: int = 1) -> bytes:
    apdu = bytes((0x00, 0x05, invoke_id, service)) + payload
    body = bytes((0x01, 0x04)) + apdu
    return _wrap(0x0A, body)


def encode_value(value_type: str, value: object) -> bytes:
    if value_type == "null":
        return b"\x00"
    if value_type == "boolean":
        if not isinstance(value, bool):
            raise ValueError("boolean")
        return bytes((0x11 if value else 0x10,))
    if value_type == "unsigned":
        return _application(2, _unsigned_bytes(value))
    if value_type == "signed":
        return _application(3, _signed_bytes(value))
    if value_type == "real":
        return _application(4, struct.pack(">f", _real(value)))
    if value_type == "enumerated":
        return _application(9, _unsigned_bytes(value))
    if value_type == "character-string":
        if not isinstance(value, str):
            raise ValueError("character-string")
        return _application(7, b"\x00" + value.encode("utf-8"))
    if value_type == "object-identifier":
        if not isinstance(value, tuple) or len(value) != 2:
            raise ValueError("object-identifier")
        object_type, instance = value
        raw = ((int(object_type) << 22) | int(instance)).to_bytes(4, "big")
        return _application(12, raw)
    if value_type == "bit-string":
        if not isinstance(value, tuple) or len(value) != 2:
            raise ValueError("bit-string")
        unused, raw = value
        if isinstance(unused, bool) or not isinstance(unused, int) or not 0 <= unused <= 7:
            raise ValueError("bit-string")
        if not isinstance(raw, bytes):
            raise ValueError("bit-string")
        return _application(8, bytes((unused,)) + raw)
    raise ValueError(value_type)


def context_unsigned(tag: int, value: int) -> bytes:
    raw = _unsigned_bytes(value)
    if len(raw) > 4:
        raise ValueError("unsigned")
    return bytes(((tag << 4) | 0x08 | len(raw),)) + raw


def context_object_id(tag: int, object_type: int, instance: int) -> bytes:
    raw = ((int(object_type) << 22) | int(instance)).to_bytes(4, "big")
    return bytes(((tag << 4) | 0x0C,)) + raw


def bvlc(apdu: bytes) -> bytes:
    return _wrap(0x0A, bytes((0x01, 0x00)) + apdu)


def extract_apdu(packet: bytes) -> bytes | None:
    if len(packet) < 6 or packet[0] != 0x81 or packet[1] not in {0x0A, 0x0B}:
        return None
    length = int.from_bytes(packet[2:4], "big")
    if length != len(packet) or packet[4] != 1:
        return None
    control = packet[5]
    if control & 0x80:
        return None
    offset = 6
    try:
        if control & 0x20:
            address_length = packet[offset + 2]
            offset += 4 + address_length
        if control & 0x08:
            address_length = packet[offset + 2]
            offset += 3 + address_length
    except IndexError:
        return None
    if offset > len(packet):
        return None
    return packet[offset:]


def read_tag(data: bytes, offset: int) -> tuple[Tag, int]:
    if offset >= len(data):
        raise DecodeError("обрыв")
    first = data[offset]
    offset += 1
    number = first >> 4
    if number == 15:
        raise DecodeError("extended tag")
    length_code = first & 0x07
    if length_code == 6:
        return Tag(number, True, False, b""), offset
    if length_code == 7:
        return Tag(number, False, True, b""), offset
    if length_code == 5:
        if offset >= len(data):
            raise DecodeError("обрыв")
        length = data[offset]
        offset += 1
        if length == 254:
            length = int.from_bytes(data[offset : offset + 2], "big")
            offset += 2
        elif length == 255:
            length = int.from_bytes(data[offset : offset + 4], "big")
            offset += 4
    else:
        length = length_code
    if offset + length > len(data):
        raise DecodeError("обрыв")
    return Tag(number, False, False, data[offset : offset + length]), offset + length


def read_application(data: bytes, offset: int) -> tuple[str, object, int]:
    if offset >= len(data):
        raise DecodeError("обрыв")
    first = data[offset]
    if first & 0x08:
        raise DecodeError("не прикладной тег")
    # BACnet boolean хранит значение в поле длины: 0x10 / 0x11.
    if first >> 4 == 1:
        return "boolean", bool(first & 0x01), offset + 1
    tag, offset = read_tag(data, offset)
    value_type, value = _decode_application(tag.number, tag.value)
    return value_type, value, offset


def object_id_parts(raw: bytes) -> tuple[int, int]:
    if len(raw) != 4:
        raise DecodeError("object-identifier")
    value = int.from_bytes(raw, "big")
    return value >> 22, value & _INSTANCE_MASK


def bitstring(flags: set[int], width: int) -> tuple[int, bytes]:
    size = (width + 7) // 8
    raw = bytearray(size)
    for flag in flags:
        raw[flag // 8] |= 0x80 >> (flag % 8)
    return size * 8 - width, bytes(raw)


def _decode_application(tag: int, raw: bytes) -> tuple[str, object]:
    if tag == 0:
        return "null", None
    if tag == 2:
        return "unsigned", int.from_bytes(raw, "big")
    if tag == 3:
        return "signed", int.from_bytes(raw, "big", signed=True)
    if tag == 4 and len(raw) == 4:
        return "real", struct.unpack(">f", raw)[0]
    if tag == 7:
        return "character-string", _character_string(raw)
    if tag == 9:
        return "enumerated", int.from_bytes(raw, "big")
    if tag == 12 and len(raw) == 4:
        return "object-identifier", object_id_parts(raw)
    raise DecodeError(f"тег {tag}")


def _character_string(raw: bytes) -> str:
    if not raw:
        return ""
    charset = raw[0]
    text = raw[1:]
    if charset == 0:
        return text.decode("utf-8", errors="replace")
    if charset == 4:
        return text.decode("utf-16-be", errors="replace")
    return text.decode("latin-1", errors="replace")


def _application(tag: int, raw: bytes) -> bytes:
    if len(raw) <= 4:
        return bytes(((tag << 4) | len(raw),)) + raw
    if len(raw) < 254:
        return bytes(((tag << 4) | 5, len(raw))) + raw
    raise ValueError("длинное значение")


def _unsigned_bytes(value: object) -> bytes:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise ValueError("unsigned")
    if value == 0:
        return b"\x00"
    return value.to_bytes((value.bit_length() + 7) // 8, "big")


def _signed_bytes(value: object) -> bytes:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError("signed")
    if value == 0:
        return b"\x00"
    length = max(1, (value.bit_length() + 8) // 8)
    raw = value.to_bytes(length, "big", signed=True)
    while len(raw) > 1 and (
        (raw[0] == 0x00 and raw[1] < 0x80) or (raw[0] == 0xFF and raw[1] >= 0x80)
    ):
        raw = raw[1:]
    return raw


def _real(value: object) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError("real")
    return float(value)


def _wrap(function: int, body: bytes) -> bytes:
    length = 4 + len(body)
    return bytes((0x81, function, length >> 8, length & 0xFF)) + body
