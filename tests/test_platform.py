import asyncio
import json
import socket
import threading
from urllib.request import Request, urlopen

from emulator.codec import context_unsigned
from emulator.device import Device
from emulator.server import UdpServer, open_server
from platform.http import serve
from platform.station import Station
from platform.wire import handle_local, poll_device, probe_device, whois_packet, write_remote


def test_whois_packet_matches_unicast() -> None:
    assert whois_packet() == bytes.fromhex("810a000801001008")


def test_platform_answers_whois_and_keeps_its_own_tags() -> None:
    station = _station()
    reply = handle_local(station, whois_packet())
    assert reply is not None
    assert reply[0:2] == b"\x81\x0a"
    names = [tag.name for tag in station.tags]
    assert names == ["Уставка", "Факт", "Команда", "Готовность"]
    assert "DI1" not in names
    write_local = _write_packet(2, 1, "real", 19.5)
    assert handle_local(station, write_local) is not None
    assert station.values[(2, 1)] == 19.5


def test_platform_reads_controller_without_hardcoded_terminals() -> None:
    server = UdpServer(Device(), "127.0.0.1", 0)
    server.start()
    port = server.transport.get_extra_info("sockname")[1]
    try:
        remote = poll_device("127.0.0.1", port, timeout=1)
        assert remote.online
        assert remote.name == "HD1407"
        assert {point.name for point in remote.points} >= {"DI1", "UI1", "DO1", "AO1", "VO1"}
        write_remote("127.0.0.1", port, 4, 1, 1, False)
        again = poll_device("127.0.0.1", port, timeout=1)
        do1 = next(point for point in again.points if point.name == "DO1")
        assert do1.value == 1
    finally:
        server.close()


def test_probe_sees_gateway_without_terminals() -> None:
    server = UdpServer(Device(), "127.0.0.1", 0)
    server.start()
    port = server.transport.get_extra_info("sockname")[1]
    try:
        remote = probe_device("127.0.0.1", port, timeout=1)
        assert remote.online
        assert remote.name == "HD1407"
        assert remote.points == []
    finally:
        server.close()


def test_hd_gateway_carries_platform_tag() -> None:
    asyncio.run(_gateway())


async def _gateway() -> None:
    station = _station()
    stop = threading.Event()
    ready = threading.Event()
    holder: list[int] = []

    def listen() -> None:
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock.bind(("127.0.0.1", 0))
        holder.append(sock.getsockname()[1])
        ready.set()
        sock.settimeout(0.2)
        while not stop.is_set():
            try:
                data, addr = sock.recvfrom(4096)
            except TimeoutError:
                continue
            reply = handle_local(station, data)
            if reply:
                sock.sendto(reply, addr)
        sock.close()

    thread = threading.Thread(target=listen, daemon=True)
    thread.start()
    assert ready.wait(2)
    hd = await open_server(Device(), "127.0.0.1", 0, ("127.0.0.1", holder[0]))
    loop = asyncio.get_running_loop()
    port = hd.get_extra_info("sockname")[1]
    inbox: list[bytes] = []

    class Client(asyncio.DatagramProtocol):
        def datagram_received(self, data: bytes, addr: tuple[str, int]) -> None:
            del addr
            inbox.append(data)

    client, _protocol = await loop.create_datagram_endpoint(Client, local_addr=("127.0.0.1", 0))
    try:
        client.sendto(_whois_one(7001), ("127.0.0.1", port))
        for _ in range(20):
            if inbox:
                break
            await asyncio.sleep(0.05)
        from emulator.codec import encode_iam

        assert inbox[0] == encode_iam(7001, 1476, 3, 0)
        await asyncio.to_thread(write_remote, "127.0.0.1", port, 2, 1, 17.5, True)
        assert station.values[(2, 1)] == 17.5
        await asyncio.to_thread(write_remote, "127.0.0.1", port, 4, 1, 1, False)
        assert station.values[(2, 1)] == 17.5
    finally:
        client.close()
        hd.close()
        stop.set()
        thread.join(timeout=2)


def test_web_switches_mode_and_writes_local_tag() -> None:
    station = _station()
    server = serve(station, "127.0.0.1", 0)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    port = server.server_address[1]
    try:
        page = urlopen(f"http://127.0.0.1:{port}/").read().decode("utf-8")
        assert "Через System HD" in page
        assert "DI1" not in page
        assert "hd-rows" not in page
        _post(port, "/api/mode", {"mode": "hd"})
        state = json.load(urlopen(f"http://127.0.0.1:{port}/api/state"))
        assert state["mode"] == "hd"
        _post(port, "/api/write", {"target": "self", "objectType": 5, "instance": 1, "value": 1, "analog": False})
        state = json.load(urlopen(f"http://127.0.0.1:{port}/api/state"))
        command = next(point for point in state["self"]["points"] if point["name"] == "Команда")
        assert command["value"] == 1
    finally:
        server.shutdown()


def _station() -> Station:
    return Station(instance=7001, name="Systeme Platform", port=47809, hd_host="127.0.0.1", hd_port=1)


def _post(port: int, path: str, payload: dict[str, object]) -> None:
    request = Request(
        f"http://127.0.0.1:{port}{path}",
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urlopen(request) as response:
        assert response.status == 200


def _whois_one(instance: int) -> bytes:
    from emulator.codec import WHO_IS, bvlc

    body = bytes((0x10, WHO_IS)) + context_unsigned(0, instance) + context_unsigned(1, instance)
    return bvlc(body)


def _write_packet(object_type: int, instance: int, value_type: str, value: object) -> bytes:
    from emulator.codec import WRITE_PROPERTY, context_object_id, context_unsigned, encode_confirmed, encode_value

    body = bytearray(context_object_id(0, object_type, instance) + context_unsigned(1, 85))
    body += b"\x3e" + encode_value(value_type, value) + b"\x3f"
    return encode_confirmed(WRITE_PROPERTY, body)
