from __future__ import annotations

import logging
import os
import socket
import threading

from .http import serve
from .station import Station
from .wire import handle_local, probe_device


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    station = Station(
        instance=int(os.environ.get("PLATFORM_DEVICE_INSTANCE", "7001")),
        name=os.environ.get("PLATFORM_DEVICE_NAME", "Systeme Platform"),
        port=int(os.environ.get("PLATFORM_BACNET_PORT", "47809")),
        hd_host=os.environ.get("PLATFORM_HD_HOST", "hd1407"),
        hd_port=int(os.environ.get("PLATFORM_HD_PORT", "47808")),
    )
    http_port = int(os.environ.get("PLATFORM_HTTP_PORT", "8080"))
    bind = os.environ.get("PLATFORM_BIND", "0.0.0.0")
    stop = threading.Event()
    threading.Thread(target=_udp, args=(station, bind, station.port, stop), name="platform-bacnet", daemon=True).start()
    threading.Thread(target=_poll, args=(station, stop), name="platform-hd", daemon=True).start()
    server = serve(station, bind, http_port)
    logging.getLogger("platform").info(
        "Systeme Platform web http://%s:%s, BACnet udp %s, System HD %s:%s",
        bind,
        http_port,
        station.port,
        station.hd_host,
        station.hd_port,
    )
    try:
        server.serve_forever()
    finally:
        stop.set()
        server.server_close()


def _udp(station: Station, bind: str, port: int, stop: threading.Event) -> None:
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.bind((bind, port))
    sock.settimeout(0.5)
    while not stop.is_set():
        try:
            data, addr = sock.recvfrom(4096)
        except TimeoutError:
            continue
        reply = handle_local(station, data)
        if reply:
            sock.sendto(reply, addr)
    sock.close()


def _poll(station: Station, stop: threading.Event) -> None:
    while not stop.wait(1):
        remote = probe_device(station.hd_host, station.hd_port)
        station.apply_remote(online=remote.online, error=remote.error)


if __name__ == "__main__":
    main()
