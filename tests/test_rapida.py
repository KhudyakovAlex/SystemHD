import json
import socket
import struct
import threading
from urllib.request import Request, urlopen

from rapida.broker import serve_broker
from rapida.device import Controller
from rapida.http import serve


LEVEL = "Spread/State/1/Equipment/DimmingLight/1/BrightnessLevel"
SET_LEVEL = "Spread/Set/1/Equipment/DimmingLight/1/BrightnessLevel"
LOGIN = "admin"
PASSWORD = "broker"


def test_broker_rejects_wrong_password_and_serves_retained_topic() -> None:
    controller = Controller()
    broker = serve_broker(controller, "127.0.0.1", 0, LOGIN, PASSWORD)
    try:
        refused = _connect(broker.port, "admin", "nope")
        assert refused == 4
        client = _Session(broker.port, LOGIN, PASSWORD)
        try:
            client.subscribe("#")
            payload = client.wait(LEVEL)
            assert payload == b'{"value": 80}'
            assert len(controller.lights) == 10
            client.publish(SET_LEVEL, b'{"value": 25}')
            for _ in range(20):
                if controller.lights[0].brightness == 25:
                    break
                sockettimeout()
            assert controller.lights[0].brightness == 25
        finally:
            client.close()
    finally:
        broker.close()


def test_page_sets_brightness_and_mqtt_sees_it() -> None:
    controller = Controller()
    broker = serve_broker(controller, "127.0.0.1", 0, LOGIN, PASSWORD)
    server, port = _start_http(controller)
    try:
        page = urlopen(f"http://127.0.0.1:{port}/").read().decode("utf-8")
        assert "Десять светильников" in page
        assert "DI1" not in page
        client = _Session(broker.port, LOGIN, PASSWORD)
        try:
            client.subscribe(LEVEL)
            assert client.wait(LEVEL) == b'{"value": 80}'
            _post(port, "/api/light", {"id": 1, "brightness": 15})
            assert client.wait(LEVEL) == b'{"value": 15}'
        finally:
            client.close()
    finally:
        broker.close()
        server.shutdown()


def _start_http(controller: Controller):
    server = serve(controller, "127.0.0.1", 0)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server, server.server_address[1]


def _post(port: int, path: str, payload: dict[str, object]) -> None:
    request = Request(
        f"http://127.0.0.1:{port}{path}",
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urlopen(request) as response:
        assert response.status == 200


def _connect(port: int, login: str, password: str) -> int:
    sock = socket.create_connection(("127.0.0.1", port), 2)
    try:
        sock.sendall(_connect_packet(login, password))
        _kind, body = _read_packet(sock)
        return body[-1]
    finally:
        sock.close()


def sockettimeout() -> None:
    import time

    time.sleep(0.05)


class _Session:
    def __init__(self, port: int, login: str, password: str) -> None:
        self.sock = socket.create_connection(("127.0.0.1", port), 2)
        self.sock.settimeout(2)
        self.sock.sendall(_connect_packet(login, password))
        _kind, body = _read_packet(self.sock)
        assert body[-1] == 0
        self.buffer = bytearray()

    def subscribe(self, topic: str) -> None:
        raw = topic.encode()
        body = struct.pack("!H", 1) + struct.pack("!H", len(raw)) + raw + bytes((0,))
        self.sock.sendall(bytes((0x82,)) + _remaining(len(body)) + body)

    def publish(self, topic: str, payload: bytes) -> None:
        raw = topic.encode()
        body = struct.pack("!H", len(raw)) + raw + payload
        self.sock.sendall(bytes((0x30,)) + _remaining(len(body)) + body)

    def wait(self, topic: str) -> bytes:
        for _ in range(30):
            kind, body = _read_packet(self.sock)
            if kind >> 4 != 3:
                continue
            length = int.from_bytes(body[:2], "big")
            found = body[2 : 2 + length].decode()
            payload = body[2 + length :]
            if found == topic:
                return payload
        raise AssertionError(topic)

    def close(self) -> None:
        self.sock.close()


def _connect_packet(login: str, password: str) -> bytes:
    flags = 0x02 | 0x80 | 0x40
    body = _text("MQTT") + bytes((4, flags)) + struct.pack("!H", 20)
    body += _text("test") + _text(login) + _text(password)
    return bytes((0x10,)) + _remaining(len(body)) + body


def _text(value: str) -> bytes:
    raw = value.encode()
    return struct.pack("!H", len(raw)) + raw


def _remaining(length: int) -> bytes:
    out = bytearray()
    while True:
        digit = length % 128
        length //= 128
        if length:
            digit |= 0x80
        out.append(digit)
        if not length:
            return bytes(out)


def _read_packet(sock: socket.socket) -> tuple[int, bytes]:
    kind = _exact(sock, 1)[0]
    remaining = 0
    multiplier = 1
    for _ in range(4):
        digit = _exact(sock, 1)[0]
        remaining += (digit & 0x7F) * multiplier
        if not digit & 0x80:
            break
        multiplier *= 128
    body = _exact(sock, remaining) if remaining else b""
    return kind, body


def _exact(sock: socket.socket, size: int) -> bytes:
    chunks = bytearray()
    while len(chunks) < size:
        part = sock.recv(size - len(chunks))
        if not part:
            raise ConnectionError("обрыв")
        chunks.extend(part)
    return bytes(chunks)
