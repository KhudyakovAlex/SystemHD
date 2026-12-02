from __future__ import annotations

import logging
import os
from pathlib import Path

from .broker import serve_broker
from .device import Controller
from .http import serve


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    _load_env()
    controller = Controller(os.environ.get("RAPIDA_NAME", "AWADA RAPIDA"))
    bind = os.environ.get("RAPIDA_BIND", "0.0.0.0")
    http_port = int(os.environ.get("RAPIDA_HTTP_PORT", "8081"))
    mqtt_port = int(os.environ.get("RAPIDA_MQTT_PORT", "1884"))
    login = os.environ.get("MQTT_LOGIN", "admin")
    password = os.environ.get("MQTT_PASSWORD", "broker")
    broker = serve_broker(controller, bind, mqtt_port, login, password)
    server = serve(controller, bind, http_port)
    logging.getLogger("rapida").info(
        "AWADA RAPIDA web http://%s:%s, MQTT %s:%s",
        bind,
        http_port,
        bind,
        broker.port,
    )
    try:
        server.serve_forever()
    finally:
        broker.close()
        server.server_close()


def _load_env() -> None:
    path = Path(__file__).resolve().parents[2] / ".env"
    if not path.is_file():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip() or line.lstrip().startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip())


if __name__ == "__main__":
    main()
