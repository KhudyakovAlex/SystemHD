"""UDP-сервер BACnet/IP."""

from __future__ import annotations

import asyncio
import logging
import threading

from .codec import (
    MAX_APDU,
    NO_SEGMENTATION,
    READ_PROPERTY,
    WRITE_PROPERTY,
    WHO_IS,
    DecodeError,
    encode_abort,
    encode_error,
    encode_iam,
    encode_read_ack,
    encode_reject,
    encode_simple_ack,
    extract_apdu,
    object_id_parts,
    read_application,
    read_tag,
)
from .device import BacnetError, Device
from .points import PRESENT_VALUE


log = logging.getLogger("emulator")


def respond(device: Device, packet: bytes, peer: str = "") -> bytes | None:
    with device.lock:
        reply = _respond(device, packet)
        note = _note(device, packet, reply)
        if note:
            device.log.append(f"{peer}  {note}".strip())
        return reply


def _respond(device: Device, packet: bytes) -> bytes | None:
    apdu = extract_apdu(packet)
    if not apdu:
        return None
    pdu_type = apdu[0] >> 4
    if pdu_type == 1:
        return _who_is(device, apdu)
    if pdu_type != 0 or len(apdu) < 4:
        return None
    if apdu[0] & 0x08:
        return encode_abort(apdu[2])
    invoke_id = apdu[2]
    service = apdu[3]
    try:
        if service == READ_PROPERTY:
            object_type, instance, property_id, array_index = _read_target(apdu)
            payload = device.read_property(object_type, instance, property_id, array_index)
            return encode_read_ack(
                invoke_id,
                object_type,
                instance,
                property_id,
                payload,
                array_index,
            )
        if service == WRITE_PROPERTY:
            (
                object_type,
                instance,
                property_id,
                array_index,
                value_type,
                value,
                priority,
            ) = _write_args(apdu)
            device.write_property(
                object_type,
                instance,
                property_id,
                array_index,
                value_type,
                value,
                priority,
            )
            return encode_simple_ack(invoke_id, WRITE_PROPERTY)
        return encode_reject(invoke_id)
    except BacnetError as exc:
        return encode_error(invoke_id, service, exc.error_class, exc.error_code)
    except DecodeError:
        return encode_error(invoke_id, service, 2, 9)


async def open_server(
    device: Device,
    bind: str,
    port: int,
    gateway: tuple[str, int] | None = None,
) -> asyncio.DatagramTransport:
    loop = asyncio.get_running_loop()
    transport, _protocol = await loop.create_datagram_endpoint(
        lambda: _Protocol(device, gateway),
        local_addr=(bind, port),
    )
    return transport


async def serve(
    device: Device,
    bind: str,
    port: int,
    gateway: tuple[str, int] | None = None,
) -> None:
    transport = await open_server(device, bind, port, gateway)
    sockname = transport.get_extra_info("sockname")
    log.info(
        "HD1407 %s instance %s слушает udp %s:%s, точек %s",
        device.name,
        device.instance,
        sockname[0],
        sockname[1],
        len(device.points),
    )
    try:
        await asyncio.Future()
    finally:
        transport.close()


class UdpServer:
    def __init__(
        self,
        device: Device,
        bind: str,
        port: int,
        gateway: tuple[str, int] | None = None,
    ) -> None:
        self.device = device
        self.bind = bind
        self.port = port
        self.gateway = gateway
        self.loop = asyncio.new_event_loop()
        self.thread = threading.Thread(target=self._run, name="bacnet", daemon=True)
        self.ready = threading.Event()
        self.error: BaseException | None = None
        self.transport: asyncio.DatagramTransport | None = None

    def start(self) -> None:
        self.thread.start()
        if not self.ready.wait(5):
            raise TimeoutError("BACnet-сервер не запустился")
        if self.error:
            raise self.error

    def close(self) -> None:
        if self.transport is not None:
            self.loop.call_soon_threadsafe(self.transport.close)
        self.loop.call_soon_threadsafe(self.loop.stop)
        self.thread.join(timeout=2)

    def _run(self) -> None:
        asyncio.set_event_loop(self.loop)
        try:
            self.transport = self.loop.run_until_complete(
                open_server(self.device, self.bind, self.port, self.gateway)
            )
        except Exception as exc:
            self.error = exc
            self.ready.set()
            return
        sockname = self.transport.get_extra_info("sockname")
        log.info("HD1407 %s слушает udp %s:%s", self.device.name, sockname[0], sockname[1])
        self.ready.set()
        self.loop.run_forever()


class _Protocol(asyncio.DatagramProtocol):
    def __init__(self, device: Device, gateway: tuple[str, int] | None = None) -> None:
        self.device = device
        self.gateway = gateway
        self.transport: asyncio.DatagramTransport | None = None

    def connection_made(self, transport: asyncio.BaseTransport) -> None:
        self.transport = transport  # type: ignore[assignment]

    def datagram_received(self, data: bytes, addr: tuple[str, int]) -> None:
        try:
            if self.gateway and _who_is_packet(data):
                self._send(respond(self.device, data, peer=addr[0]), addr)
                self._send(_relay(self.gateway, data), addr)
                return
            if self.gateway and _for_upstream(self.device, data):
                reply = _relay(self.gateway, data)
                if reply is None:
                    reply = respond(self.device, data, peer=addr[0])
                self._send(reply, addr)
                return
            self._send(respond(self.device, data, peer=addr[0]), addr)
        except Exception:
            log.exception("сбой на пакете от %s:%s", addr[0], addr[1])

    def _send(self, reply: bytes | None, addr: tuple[str, int]) -> None:
        if reply is None or self.transport is None:
            return
        self.transport.sendto(reply, addr)

    def error_received(self, exc: Exception) -> None:
        log.warning("udp: %s", exc)


def _who_is_packet(packet: bytes) -> bool:
    apdu = extract_apdu(packet)
    return bool(apdu) and apdu[0] >> 4 == 1 and len(apdu) > 1 and apdu[1] == WHO_IS


def _for_upstream(device: Device, packet: bytes) -> bool:
    apdu = extract_apdu(packet)
    if not apdu or apdu[0] >> 4 != 0 or len(apdu) < 4:
        return False
    try:
        if apdu[3] == READ_PROPERTY:
            object_type, instance, _property_id, _index = _read_target(apdu)
        elif apdu[3] == WRITE_PROPERTY:
            object_type, instance, *_rest = _write_args(apdu)
        else:
            return False
    except DecodeError:
        return False
    if object_type == 8 and instance == device.instance:
        return False
    return (object_type, instance) not in device.points


def _relay(gateway: tuple[str, int], packet: bytes) -> bytes | None:
    import socket

    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.settimeout(0.4)
    try:
        sock.sendto(packet, gateway)
        data, _addr = sock.recvfrom(4096)
        return data
    except OSError:
        return None
    finally:
        sock.close()


def _who_is(device: Device, apdu: bytes) -> bytes | None:
    if len(apdu) < 2 or apdu[1] != WHO_IS:
        return None
    low, high = _who_is_limits(apdu)
    if low is not None and high is not None and not low <= device.instance <= high:
        return None
    return encode_iam(device.instance, MAX_APDU, NO_SEGMENTATION, device.vendor_id)


def _who_is_limits(apdu: bytes) -> tuple[int | None, int | None]:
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


def _read_target(apdu: bytes) -> tuple[int, int, int, int | None]:
    object_type, instance, property_id, array_index, offset = _header(apdu)
    if offset != len(apdu):
        raise DecodeError("лишние данные")
    return object_type, instance, property_id, array_index


def _write_args(
    apdu: bytes,
) -> tuple[int, int, int, int | None, str, object, int | None]:
    object_type, instance, property_id, array_index, offset = _header(apdu)
    if offset >= len(apdu) or apdu[offset] != 0x3E:
        raise DecodeError("нет значения")
    value_type, value, offset = read_application(apdu, offset + 1)
    tag, offset = read_tag(apdu, offset)
    if not tag.closing or tag.number != 3:
        raise DecodeError("значение не закрыто")
    priority = None
    if offset < len(apdu):
        priority_tag, offset = read_tag(apdu, offset)
        if priority_tag.number != 4:
            raise DecodeError("приоритет")
        priority = int.from_bytes(priority_tag.value, "big")
    if offset != len(apdu):
        raise DecodeError("лишние данные")
    return object_type, instance, property_id, array_index, value_type, value, priority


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
        if tag.opening or tag.closing:
            raise DecodeError("тег")
        if tag.number == 0:
            object_type, instance = object_id_parts(tag.value)
        elif tag.number == 1:
            property_id = int.from_bytes(tag.value, "big")
        elif tag.number == 2:
            array_index = int.from_bytes(tag.value, "big")
    if object_type is None or instance is None or property_id is None:
        raise DecodeError("нет объекта")
    return object_type, instance, property_id, array_index, offset


def _note(device: Device, packet: bytes, reply: bytes | None) -> str | None:
    if reply is None:
        return None
    apdu = extract_apdu(packet)
    if not apdu:
        return None
    if apdu[0] >> 4 == 1 and len(apdu) > 1 and apdu[1] == WHO_IS:
        return "who-is"
    if apdu[0] >> 4 != 0 or len(apdu) < 4 or apdu[3] != WRITE_PROPERTY:
        return None
    try:
        object_type, instance, property_id, _index, value_type, value, _priority = _write_args(apdu)
    except DecodeError:
        return None
    if property_id != PRESENT_VALUE:
        return None
    name = _point_name(device, object_type, instance)
    if len(reply) > 6 and reply[6] >> 4 == 5:
        return f"write {name} отказ"
    return f"write {name} = {_shown(value_type, value)}"


def _point_name(device: Device, object_type: int, instance: int) -> str:
    if object_type == 8 and instance == device.instance:
        return device.name
    point = device.points.get((object_type, instance))
    if point is None:
        return f"{object_type}:{instance}"
    return point.spec.name


def _shown(value_type: str, value: object) -> str:
    if value_type == "null":
        return "null"
    if value_type == "boolean":
        return "вкл" if value else "выкл"
    if value_type in {"enumerated", "unsigned", "signed"} and value in (0, 1):
        return "вкл" if value else "выкл"
    if isinstance(value, float):
        return f"{value:.1f}"
    return str(value)


def _label(packet: bytes) -> str:
    apdu = extract_apdu(packet)
    if not apdu:
        return "мусор"
    if apdu[0] >> 4 == 1 and len(apdu) > 1 and apdu[1] == WHO_IS:
        return "who-is"
    if apdu[0] >> 4 == 0 and len(apdu) > 3:
        return {READ_PROPERTY: "read", WRITE_PROPERTY: "write"}.get(apdu[3], f"service {apdu[3]}")
    return "apdu"
