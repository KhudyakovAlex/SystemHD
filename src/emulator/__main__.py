from __future__ import annotations

import asyncio
import logging
import os

from .device import Device
from .server import UdpServer, serve


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    device = Device(
        instance=int(os.environ.get("BACNET_DEVICE_INSTANCE", "1407")),
        name=os.environ.get("BACNET_DEVICE_NAME", "HD1407"),
        vendor_id=int(os.environ.get("BACNET_VENDOR_ID", "0")),
    )
    port = int(os.environ.get("BACNET_PORT", "47808"))
    bind = os.environ.get("BACNET_BIND", "0.0.0.0")
    gateway = _gateway()
    if os.environ.get("BACNET_HEADLESS") == "1":
        asyncio.run(serve(device, bind, port, gateway))
        return
    _run_window(device, bind, port, gateway)


def _gateway() -> tuple[str, int] | None:
    host = os.environ.get("BACNET_GATEWAY_HOST", "").strip()
    if not host:
        return None
    return host, int(os.environ.get("BACNET_GATEWAY_PORT", "47809"))


def _run_window(device: Device, bind: str, port: int, gateway: tuple[str, int] | None) -> None:
    import tkinter as tk
    from tkinter import messagebox

    from .ui import Window

    try:
        server = UdpServer(device, bind, port, gateway)
        server.start()
    except OSError:
        root = tk.Tk()
        root.withdraw()
        messagebox.showinfo(
            "SystemeHD — эмулятор контроллера",
            f"UDP {port} занят. Закройте второе окно или контейнер systemhd-hd1407.",
        )
        root.destroy()
        return
    window = Window(device, bind, port)
    try:
        window.run()
    finally:
        server.close()
        window.close()


if __name__ == "__main__":
    main()
