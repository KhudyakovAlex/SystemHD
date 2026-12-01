# AGENTS

Эмулятор контроллера SystemeHD HD1407 в сети по BACnet/IP. Клиент (сейчас Dominion, `packages/shared/bacnet`) ходит на IP этой машины, UDP 47808.

Окно запускается вместе с сервером, как у Synapse: `run.bat` или `python -m emulator`. Контейнер — тот же сервер без окна (`BACNET_HEADLESS=1`). Окно и контейнер вместе на 47808 не поднимать.

Руководство: `docs/SystemeHD - Руководство.pdf`. Штатные клеммы HD1407: 6 DI, 8 UI, 3 DO, 2 AO, 2 VO.

## Сейчас в протоколе

- Who-Is → I-Am unicast отправителю
- ReadProperty и WriteProperty
- Запись имеет смысл для Present Value (85)

Пока не добавлять: COV, BBMD, Schedule, Loop, Accumulator, MSV, AV, BV, Modbus, FBD, модули HM.

## Точки

| Клемма | BACnet | Экземпляры |
| --- | --- | --- |
| DI1–DI6 | binary-input | 1–6 |
| UI1–UI8 | analog-input | 1–8 |
| DO1–DO3 | binary-output | 1–3 |
| AO1–AO2 | analog-output | 1–2 |
| VO1–VO2 | analog-output | 3–4 |

Device instance по умолчанию 1407. VO — это 0…10 В, поэтому analog-output.

Бинарный Present Value — enumerated: 0 inactive, 1 active. Аналоговый — real. Запись входа имитирует датчик. Запись выхода кладётся в priority 1…16; без приоритета это слот 16. null снимает слот. Ноль в старшем приоритете перекрывает младший.

Vendor ID в руководстве нет. По умолчанию 0, свойство меняется через `BACNET_VENDOR_ID`. Имя прошивки в объекте Device — `08.11.01.01` из руководства, версия приложения — `0.1.0`.

## Сеть

Контейнер публикует `47808/udp`. Who-Is слать на IP этой машины. Широковещание `255.255.255.255` до процесса в Docker не доходит. Ответ I-Am уходит unicast на адрес отправителя, так ответ проходит через проброс порта.

```bash
run.bat
docker compose up --build -d
```

Переменные: `BACNET_DEVICE_INSTANCE`, `BACNET_DEVICE_NAME`, `BACNET_VENDOR_ID`, `BACNET_PORT`, `BACNET_BIND`.

## Код

Стек — Python и стандартная библиотека. Формат кадров зафиксирован байтами клиента Dominion. Новый разбор не подменять другим стеком, пока те же байты не проходят тесты.

- `src/emulator/points.py` — состав HD1407
- `src/emulator/codec.py` — кадры
- `src/emulator/device.py` — значения
- `src/emulator/server.py` — UDP
- `src/emulator/ui.py` — окно: клеммы, ползунки, журнал
- `src/emulator/__main__.py` — запуск
- `run.bat` — окно на рабочем столе

## Systeme Platform

Отдельное приложение `src/platform`. Это диспетчеризация, не контроллер. Клеммы HD в интерфейсе не показывать. Контроллер Systeme HD в обмен Dominion с System Platform пока не входит.

Назначенный обмен с Dominion — два вида. Код этого обмена пока не писать.

1. События. System Platform — клиент: подписывается COV на событие сервера Dominion. Сервер подкладывает новое событие, платформа забирает его в журнал.
2. Параметры. System Platform по своей инициативе запрашивает значения параметров у сервера Dominion.

На ВДНХ в здании стоят отдельные полевые контроллеры AWADA RAPIDA. Все они работают с одним сервером Dominion по MQTT. Сервер Dominion работает с System Platform по BACnet.

Сейчас в коде другое: свои точки AV Уставка, AV Факт, BV Команда, BV Готовность. Напрямую Dominion ходит на UDP 47809, device 7001. Через шлюз те же запросы на UDP 47808. Контроллер отвечает за свои клеммы, чужие объекты отдаёт платформе. В контейнере это `BACNET_GATEWAY_HOST`.

Веб: http://127.0.0.1:8080. Контейнер `systemhd-platform` в том же `docker compose`.

Проверка: `python -m pytest`.

Опорные кадры: Who-Is `810b000801001008`, I-Am device 100 `810a001401001000c4020000642204009100210a`, SimpleACK записи `810a0009010020010f`.
