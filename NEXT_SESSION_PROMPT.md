# Next Session Prompt: Service Studio DDS-240

Дата контрольной точки: 2026-07-08

## Правила Работы

- Сначала обсуждение задачи, границ и архитектурных договоренностей.
- Код менять только после явного согласования пользователя.
- Если нужны правки, сначала назвать файлы, цель изменения и ожидаемый эффект.
- Файл быстрого входа обновляется только в конце всей рабочей сессии.
- Studio не принимает решений за систему: UI показывает raw/decoded CAN data,
  результаты команд и статусы, пришедшие из ответов исполнителей.
- Не называть отсутствие ответа статусом системы. Для результата скана
  используется нейтральная строка `Last scan: ...`.
- Все поля инвентаризации и статусы во вкладках участников должны приходить
  из protocol response. Если поле не пришло или не распознано, показывать
  placeholder, а не подставлять адрес/тип из локального предположения.
- Session log начинается при запуске Studio. `Clear View` очищает только
  отображение и ставит checkpoint, но не удаляет историю текущей сессии.

## Где Работать

```bash
cd /home/andrey/STM32CubeIDE/workspace_1.19.0/service_studio
source .venv/bin/activate
```

## Что Читать Первым

```text
QUICK_START.md
readme/README.md
readme/SERVICE_TOOL_SPECIFICATION.md
readme/SERVICE_INFRASTRUCTURE_CONCEPT.md
readme/IMPLEMENTATION_PLAN.md
readme/WORK_REPORT.md
```

Общий источник истины DDS-240:

```text
../DDS-240_readme/DDS-240_eko_system/dds240_global_config.h
../DDS-240_readme/DDS-240_eko_system/DDS-240_ECOSYSTEM_STANDARD.md
```

## Принятая Архитектура

Рабочие процессы:

```text
Monitoring / Statistics
Service Diagnostics / Debug
Configuration / Commissioning
```

Роли подключения:

```text
CAN Passive Monitor / Statistics Collector
Bench Conductor Emulator
Analyzer Through Conductor
```

Текущий реализуемый слой:

```text
Service Studio -> Bench Conductor Emulator -> CAN adapter -> Executors
```

И параллельно добавленный Host-интерфейс:

```text
Service Studio Host Emulator -> USB (binary CM> protocol) -> real H723 Conductor
```

### CAN-стек (единый)

```text
domain.dds240_decoder -> infrastructure.socketcan_broadcast / python_can_monitor
                     -> application.conductor_emulator_service
```

Legacy `core/protocol.py`, `core/transport.py`, `simulator/` удалены.

## Текущий GUI Baseline

Вкладки:

```text
CAN Workbench
Conductor Emulator
Host Emulator
Thermo
Step Motors
Fluidics
Photometer
```

`CAN Workbench`:

- `Bring Up Link` через `pkexec scripts/init_can.sh ...`;
- `Bring Down Link` через `pkexec scripts/init_can.sh down can0`;
- `Setup preview` и `Default settings`;
- adapter state/statistics/error counters;
- `Start Listen` / `Stop` passive monitor через `python-can`;
- session log создается при старте Studio;
- `Auto File Log` включен по умолчанию и пишет append-only `logs/can_bus_log_auto.md`;
- при включенном `Auto File Log` кнопка `Save Log` активна (сохраняет снапшот сессии);
- `Clear View` двигает marker отображения и пишет checkpoint в auto-log;
- structured DDS-240 decode;
- filters, `Pause View`, `Autoscroll`, стандартное копирование выделения через `Ctrl+C`, markdown/JSON export;
- фоновый монитор (автостарт) НЕ показывает фреймы в таблице, только логирует; таблица заполняется после нажатия `Start Listen`.

`Conductor Emulator`:

- `System Scan` для обнаружения исполнителей (broadcast `0xF001`);
- responders table показывает фактические ответы исполнителей;
- **Fluidics Direct Test (Target: Pump Board 0x30)**: пульт ручного управления нагрузками (насосами/клапанами) на шине CAN с выбором канала (0-15) и длительности (мс).
- Кнопки: `Run Pump (0x0201)`, `Start (0x0202)`, `Stop (0x0203)`, `Open Valve (0x0204)`, `Close Valve (0x0205)`.
- Все ручные команды пишутся в live лог `CAN Workbench` и в авто-лог.

`Fluidics` (Вкладка участника):
- Автоматическая динамическая визуализация состояния каналов (13 насосов, 3 клапана) в реальном времени;
- Зеленая подсветка активных нагрузок (с заполнением QProgressBar) и сброс в серый цвет при выключении;
- Автовыключение индикации по кадру `DONE` для `PUMP_RUN_DURATION (0x0201)` и постоянное удержание во включенном состоянии для `PUMP_START (0x0202)` до прихода явной команды останова/DONE.

`Host Emulator`:
- Панель выбора COM-порта (через `pyserial`), скорости (Baudrate, по умолчанию 9600) с возможностью перезагрузки списка;
- Кнопка «Connect / Disconnect» и индикатор состояния;
- Окно «Exchange Monitor» для отображения логов обмена (TX/RX/INFO/ERROR);
- Бэкенд-сервис `HostEmulatorService` в фоновом режиме читает сырые байты из последовательного порта.
- Блок кнопок запуска хост-команд: `GET_STATUS (0x1000)`, `GET_VERSION (0x1003)`, `GET_DATETIME (0x1005)`, `SENSOR_GET_ALL_TEMPS (0x9010)`, и `INIT (0x1002)` с выбором маски.
- Кастомная ручная отправка команд по Hex-коду и параметрам.

## Структура логов

- Файлы логов хранятся в `logs/` (корень проекта не засоряется)
- `logs/can_bus_log_auto.md` — append-only авто-лог, включён по умолчанию
- Ротация: если авто-лог не обновлялся более 3 дней, при старте Studio он архивируется в `logs/can_bus_log_auto_YYYYMMDD.md`
- `logs/` добавлен в `.gitignore`
- Ручное сохранение (`Save Log`) активно даже при включённом авто-логе

## Подтверждено на Реальном Стенде (Успешно)

- Соединение Host Emulator по USB VCP к плате дирижера STM32H723 работает стабильно на скорости 9600.
- Системные VCP-команды `GET_STATUS`, `GET_VERSION`, `GET_DATETIME` возвращают корректные ответы. Версия прошивки дирижера: v1.0 Build 42 (2026-04-13).
- **Обход блокировки дирижера:** При старте дирижер уходит в ошибку `0x0005` (`ERR_NOT_INIT`), блокируя все команды. Разблокировка выполняется последовательностью: `EMERGENCY_STOP (0x1010)` (взвод Latch) -> `INIT (0x1002)` с маской `0x00` -> Переход дирижера в состояние `Ready` (0x0000).
- **Тесты нагрузок Fluidics:**
  - `PUMP_RUN_DURATION (0x0201)` успешно включает кулер на каналах 1 и 2 на заданное время.
  - `PUMP_START (0x0202)` и `PUMP_STOP (0x0203)` принудительно включают/выключают нагрузку.
  - Попытка повторного запуска занятого канала возвращает статус `CAN_ERR_DEVICE_BUSY (0x0003)`.
  - Все фреймы декодируются с именами команд на вкладке прослушивания CAN.
- **Динамическая визуализация:**
  - Индикаторы ячеек насосов/клапанов автоматически зажигаются зеленым цветом и сбрасываются в серый цвет (`Stopped` / `Closed`) по приходящим с платы сообщениям `DONE`.
  - Фоновый монитор шины CAN запускается автоматически на старте приложения (с отложенным стартом на 100 мс через `QTimer.singleShot` в контексте `QEventLoop`), исключая необходимость ручной активации Workbench для работы визуализации.
  - При `System Scan` активные состояния каналов жидкостной вкладки больше не стираются, если плата `0x30` находится онлайн.

## Следующая Практическая Задача

После полной верификации ручного управления нагрузками переходить к:

1. **Точечному транзакционному слою CAN (Phase 2):**
   - Вынести scan/fluidic exchange в общий transaction/service layer;
   - Формализовать жизненный цикл `ACK -> DATA... -> DONE/NACK` на сырых сокетах SocketCAN точка-точка;
   - Написать `ServiceClient` для точечных `F001 GET_DEVICE_INFO`, `F004 GET_UID`, `F007 GET_STATUS`.
   - Интегрировать автоматический опросUID и расширенного статуса для обнаруженных плат.

2. **Проектированию сессионного запуска (Batch Command Runner):**
   - Возможность формировать список команд в UI и запускать их в одной сессии с общим логом.

## Hard Rules

- `dds240_global_config.h` - источник истины для CAN constants.
- Хост-протокол общения с Conductor по USB является строго бинарным **`CM>`** (с CRC и контролем длины), а не JSON.
- Не считать `NodeID` равным `DeviceType`.
- Не выбирать доменную вкладку по `NodeID`, если `DeviceType` не декодирован.
- Executor bus: 29-bit Extended ID, strict `DLC=8`, zero padding.
- Status/identity в Studio не хардкодятся: только protocol response или placeholder.
- Единый источник протокольных констант — `domain.dds240_decoder` (не `core.protocol`, он удалён).
- Фоновый монитор CAN стартует автоматически, но не показывает фреймы в таблице до нажатия `Start Listen`.

## Проверочные Команды

```bash
.venv/bin/python -m py_compile $(find . -path './.venv' -prune -o -name '*.py' -print)
git diff --check
QT_QPA_PLATFORM=offscreen timeout 3s .venv/bin/python main.py
git status --short --untracked-files=all
```

## Коммит

Коммит не выполнять без отдельной команды пользователя.
