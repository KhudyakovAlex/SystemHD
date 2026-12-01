import asyncio

import pytest

from emulator.codec import (
    WRITE_PROPERTY,
    context_object_id,
    context_unsigned,
    encode_confirmed,
    encode_error,
    encode_iam,
    encode_simple_ack,
    encode_value,
)
from emulator.device import Device
from emulator.points import hd1407_points
from emulator.server import open_server, respond


WHO_IS_BROADCAST = bytes.fromhex("810b000801001008")
WHO_IS_UNICAST = bytes.fromhex("810a000801001008")


def test_point_map() -> None:
    points = hd1407_points()
    assert len(points) == 21
    keys = [(point.object_type, point.instance) for point in points]
    assert len(keys) == len(set(keys))
    assert keys[0] == (3, 1)
    assert keys[6] == (0, 1)
    assert keys[-1] == (1, 4)
    assert points[-1].name == "VO2"


def test_iam_matches_dominion_sample() -> None:
    assert encode_iam(100, 1024, 0, 10) == bytes.fromhex(
        "810a001401001000c4020000642204009100210a"
    )


def test_simple_ack_and_error_match_dominion_samples() -> None:
    assert encode_simple_ack(1, 15) == bytes.fromhex("810a0009010020010f")
    assert encode_error(1, 15, 1, 2) == bytes.fromhex("810a000d010050010f91019102")


def test_who_is_answers_unicast_iam() -> None:
    device = Device()
    reply = respond(device, WHO_IS_BROADCAST)
    assert reply == respond(device, WHO_IS_UNICAST)
    assert reply is not None
    assert reply[0:2] == b"\x81\x0a"
    assert encode_iam(1407, 1476, 3, 0) == reply


def test_who_is_range_skips_other_devices() -> None:
    device = Device()
    limited = bytearray(bytes.fromhex("1008"))
    limited += context_unsigned(0, 1)
    limited += context_unsigned(1, 10)
    packet = bytes.fromhex("810b") + bytes((0x00, 4 + 2 + len(limited))) + bytes((0x01, 0x00)) + limited
    assert respond(device, packet) is None


def test_read_ui_present_value_is_real_zero() -> None:
    reply = respond(Device(), _read(0, 1, 85))
    assert reply == bytes.fromhex("810a0017010030010c0c0000000119553e44000000003f")


def test_write_ao_then_priority_zero_wins() -> None:
    device = Device()
    assert respond(device, _write_real(1, 1, 12.5, priority=16)) == encode_simple_ack(1, 15)
    assert respond(device, _write_real(1, 1, 0.0, priority=8)) == encode_simple_ack(1, 15)
    reply = respond(device, _read(1, 1, 85))
    assert reply is not None
    assert reply.endswith(bytes.fromhex("3e44000000003f"))
    assert respond(device, _write_null(1, 1, priority=8)) == encode_simple_ack(1, 15)
    released = respond(device, _read(1, 1, 85))
    assert released is not None
    assert b"\x44\x41\x48\x00\x00" in released


def test_write_do_enumerated() -> None:
    device = Device()
    body = context_object_id(0, 4, 1) + context_unsigned(1, 85) + b"\x3e" + encode_value("enumerated", 1) + b"\x3f"
    assert respond(device, encode_confirmed(WRITE_PROPERTY, body)) == encode_simple_ack(1, 15)
    reply = respond(device, _read(4, 1, 85))
    assert reply is not None
    assert reply.endswith(bytes.fromhex("3e91013f"))


def test_unknown_object() -> None:
    reply = respond(Device(), bytes.fromhex("810a001101040005010c0c020000641955"))
    assert reply == encode_error(1, 12, 1, 31)


def test_object_list_count() -> None:
    device = Device()
    body = context_object_id(0, 8, 1407) + context_unsigned(1, 76) + context_unsigned(2, 0)
    reply = respond(device, encode_confirmed(12, body))
    assert reply is not None
    assert encode_value("unsigned", 22) in reply


def test_journal_records_write_and_panel_follows() -> None:
    device = Device()
    respond(device, _write_real(1, 1, 12.5), peer="10.0.0.8")
    assert device.log[-1] == "10.0.0.8  write AO1 = 12.5"
    device.set_present(3, 1, 1)
    assert device.points[(3, 1)].present() == 1
    device.reset_values()
    assert device.points[(3, 1)].present() == 0
    assert device.points[(1, 1)].present() == 0.0


def test_window_shows_remote_value() -> None:
    pytest.importorskip("tkinter")
    from emulator.ui import Window

    device = Device()
    window = Window(device, "127.0.0.1", 47808, present=False)
    try:
        device.set_present(4, 1, 1)
        window._tick()
        assert window._rows[(4, 1)]["var"].get() == 1
        assert window._rows[(4, 1)]["text"].get() == "замкнут"
        window._rows[(0, 1)]["var"].set(4.0)
        window._suspend = False
        window._commit((0, 1))
        assert device.points[(0, 1)].present() == 4.0
    finally:
        window.close()


def test_udp_who_is_and_write() -> None:
    asyncio.run(_udp())


async def _udp() -> None:
    device = Device()
    server = await open_server(device, "127.0.0.1", 0)
    loop = asyncio.get_running_loop()
    port = server.get_extra_info("sockname")[1]
    inbox: list[bytes] = []
    done = asyncio.Event()

    class Client(asyncio.DatagramProtocol):
        def datagram_received(self, data: bytes, addr: tuple[str, int]) -> None:
            del addr
            inbox.append(data)
            done.set()

    client, _protocol = await loop.create_datagram_endpoint(
        Client,
        local_addr=("127.0.0.1", 0),
    )
    try:
        client.sendto(WHO_IS_UNICAST, ("127.0.0.1", port))
        await asyncio.wait_for(done.wait(), 2)
        assert inbox[0] == encode_iam(1407, 1476, 3, 0)
        done.clear()
        client.sendto(_write_real(1, 2, 12.5), ("127.0.0.1", port))
        await asyncio.wait_for(done.wait(), 2)
        assert inbox[1] == encode_simple_ack(1, 15)
        assert device.points[(1, 2)].present() == 12.5
    finally:
        client.close()
        server.close()


def _read(object_type: int, instance: int, property_id: int) -> bytes:
    body = context_object_id(0, object_type, instance) + context_unsigned(1, property_id)
    return encode_confirmed(12, body)


def _write_real(object_type: int, instance: int, value: float, priority: int | None = None) -> bytes:
    body = bytearray(context_object_id(0, object_type, instance) + context_unsigned(1, 85))
    body.append(0x3E)
    body += encode_value("real", value)
    body.append(0x3F)
    if priority is not None:
        body += context_unsigned(4, priority)
    return encode_confirmed(WRITE_PROPERTY, body)


def _write_null(object_type: int, instance: int, priority: int) -> bytes:
    body = bytearray(context_object_id(0, object_type, instance) + context_unsigned(1, 85))
    body += b"\x3e\x00\x3f"
    body += context_unsigned(4, priority)
    return encode_confirmed(WRITE_PROPERTY, body)
