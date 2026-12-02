"""Брокер MQTT 3.1.1 эмулятора RAPIDA. Отдельный канал, без REST-прокси."""

from __future__ import annotations

import socket
import threading

from .device import Controller


def serve_broker(
    controller: Controller,
    bind: str,
    port: int,
    login: str,
    password: str,
) -> "Broker":
    broker = Broker(controller, login, password)
    broker.start(bind, port)
    return broker


class Broker:
    def __init__(self, controller: Controller, login: str, password: str) -> None:
        self.controller = controller
        self.login = login
        self.password = password
        self.retained: dict[str, bytes] = {}
        self.clients: list[Client] = []
        self.lock = threading.Lock()
        self.socket: socket.socket | None = None
        self.port = 0
        for topic, payload in controller.messages():
            self.retained[topic] = payload
        controller.listener = self.publish

    def start(self, bind: str, port: int) -> None:
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.bind((bind, port))
        sock.listen()
        sock.settimeout(0.5)
        self.socket = sock
        self.port = sock.getsockname()[1]
        threading.Thread(target=self._accept, name="rapida-mqtt", daemon=True).start()

    def close(self) -> None:
        sock = self.socket
        self.socket = None
        if sock is not None:
            sock.close()
        with self.lock:
            clients = list(self.clients)
        for client in clients:
            client.close()

    def publish(self, topic: str, payload: bytes) -> None:
        with self.lock:
            self.retained[topic] = payload
            targets = [client for client in self.clients if client.wants(topic)]
        packet = _publish(topic, payload, retain=True)
        for client in targets:
            client.send(packet)

    def _accept(self) -> None:
        while self.socket is not None:
            try:
                conn, _addr = self.socket.accept()
            except TimeoutError:
                continue
            except OSError:
                return
            client = Client(self, conn)
            threading.Thread(target=client.run, name="rapida-mqtt-client", daemon=True).start()

    def add(self, client: "Client") -> None:
        with self.lock:
            self.clients.append(client)

    def drop(self, client: "Client") -> None:
        with self.lock:
            if client in self.clients:
                self.clients.remove(client)

    def apply_remote(self, topic: str, payload: bytes) -> None:
        try:
            self.controller.apply(topic, payload)
        except KeyError:
            return


class Client:
    def __init__(self, broker: Broker, conn: socket.socket) -> None:
        self.broker = broker
        self.conn = conn
        self.filters: list[str] = []
        self.send_lock = threading.Lock()
        self.alive = True

    def wants(self, topic: str) -> bool:
        return any(_match(item, topic) for item in self.filters)

    def send(self, packet: bytes) -> None:
        if not self.alive:
            return
        with self.send_lock:
            try:
                self.conn.sendall(packet)
            except OSError:
                self.alive = False

    def close(self) -> None:
        self.alive = False
        try:
            self.conn.close()
        except OSError:
            return

    def run(self) -> None:
        try:
            self.conn.settimeout(1)
            if not self._connect():
                return
            self.broker.add(self)
            while self.alive and self.broker.socket is not None:
                try:
                    kind, body = _read_packet(self.conn)
                except TimeoutError:
                    continue
                if kind is None:
                    return
                self._handle(kind, body)
        except (OSError, TimeoutError):
            return
        finally:
            self.broker.drop(self)
            self.close()

    def _connect(self) -> bool:
        kind, body = _read_packet(self.conn)
        if kind is None or kind >> 4 != 1:
            self.send(_connack(2))
            return False
        login, password = _credentials(body)
        if login != self.broker.login or password != self.broker.password:
            self.send(_connack(4))
            return False
        self.send(_connack(0))
        return True

    def _handle(self, kind: int, body: bytes) -> None:
        packet_type = kind >> 4
        if packet_type == 8:
            self._subscribe(body)
        elif packet_type == 3:
            self._incoming(kind, body)
        elif packet_type == 12:
            self.send(bytes((0xD0, 0x00)))
        elif packet_type == 14:
            self.alive = False

    def _subscribe(self, body: bytes) -> None:
        if len(body) < 2:
            return
        packet_id = body[:2]
        filters, codes = _filters(body[2:])
        self.filters.extend(filters)
        self.send(bytes((0x90,)) + _remaining(2 + len(codes)) + packet_id + bytes(codes))
        for topic_filter in filters:
            for topic, payload in list(self.broker.retained.items()):
                if _match(topic_filter, topic):
                    self.send(_publish(topic, payload, retain=True))

    def _incoming(self, kind: int, body: bytes) -> None:
        qos = (kind >> 1) & 0x03
        topic, payload, packet_id = _publish_parts(body, qos)
        if topic is None:
            return
        if qos == 1 and packet_id is not None:
            self.send(bytes((0x40, 0x02)) + packet_id)
        self.broker.apply_remote(topic, payload)


def _credentials(body: bytes) -> tuple[str, str]:
    if len(body) < 10:
        return "", ""
    flags = body[7]
    offset = 10
    _client_id, offset = _utf8(body, offset)
    if flags & 0x80 == 0 or flags & 0x40 == 0:
        return "", ""
    login, offset = _utf8(body, offset)
    password, _offset = _utf8(body, offset)
    return login, password


def _filters(body: bytes) -> tuple[list[str], list[int]]:
    filters: list[str] = []
    codes: list[int] = []
    offset = 0
    while offset + 3 <= len(body):
        topic, offset = _utf8(body, offset)
        if offset >= len(body):
            break
        filters.append(topic)
        codes.append(0)
        offset += 1
    return filters, codes


def _publish_parts(body: bytes, qos: int) -> tuple[str | None, bytes, bytes | None]:
    topic, offset = _utf8(body, 0)
    packet_id = None
    if qos:
        if offset + 2 > len(body):
            return None, b"", None
        packet_id = body[offset : offset + 2]
        offset += 2
    return topic, body[offset:], packet_id


def _utf8(body: bytes, offset: int) -> tuple[str, int]:
    if offset + 2 > len(body):
        return "", offset
    length = int.from_bytes(body[offset : offset + 2], "big")
    start = offset + 2
    end = start + length
    if end > len(body):
        return "", len(body)
    return body[start:end].decode("utf-8", "replace"), end


def _connack(code: int) -> bytes:
    return bytes((0x20, 0x02, 0x00, code))


def _publish(topic: str, payload: bytes, *, retain: bool) -> bytes:
    flags = 0x31 if retain else 0x30
    body = _text(topic) + payload
    return bytes((flags,)) + _remaining(len(body)) + body


def _text(value: str) -> bytes:
    raw = value.encode("utf-8")
    return len(raw).to_bytes(2, "big") + raw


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


def _match(topic_filter: str, topic: str) -> bool:
    pattern = topic_filter.split("/")
    parts = topic.split("/")
    for index, item in enumerate(pattern):
        if item == "#":
            return True
        if index >= len(parts):
            return False
        if item != "+" and item != parts[index]:
            return False
    return len(pattern) == len(parts)


def _read_packet(conn: socket.socket) -> tuple[int | None, bytes]:
    raw = _exact(conn, 1)
    if not raw:
        return None, b""
    kind = raw[0]
    remaining = 0
    multiplier = 1
    for _ in range(4):
        digit = _exact(conn, 1)
        if not digit:
            return None, b""
        remaining += (digit[0] & 0x7F) * multiplier
        if not digit[0] & 0x80:
            break
        multiplier *= 128
    body = _exact(conn, remaining) if remaining else b""
    return kind, body


def _exact(conn: socket.socket, size: int) -> bytes:
    chunks = bytearray()
    while len(chunks) < size:
        part = conn.recv(size - len(chunks))
        if not part:
            return b""
        chunks.extend(part)
    return bytes(chunks)
