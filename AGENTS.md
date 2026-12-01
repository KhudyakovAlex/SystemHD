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

Проверка: `python -m pytest`.

Опорные кадры: Who-Is `810b000801001008`, I-Am device 100 `810a001401001000c4020000642204009100210a`, SimpleACK записи `810a0009010020010f`.
