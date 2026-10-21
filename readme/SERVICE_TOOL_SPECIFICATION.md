# Analyzer Service Studio: Product Specification

Дата baseline: 2026-06-30

## 1. Назначение

Analyzer Service Studio - инженерный инструмент DDS-240 для ввода в работу,
проверки, настройки и диагностики executor-плат и собранного анализатора.

Это не операторское приложение, не recipe runner и не замена
`STM32H723_mother_board` Conductor. Студия должна делать видимым и управляемым
сервисный слой экосистемы, не обходя safety/policy владельца системы.

## 2. Источник истины

**Обязательная архитектурная граница:** Studio работает в составе DDS-240.
Conductor Emulator воспроизводит реального Дирижёра, который владеет
системным управлением. Команды исполнителям находятся в его пульте;
вкладки исполнителей показывают данные, статистику и результаты проверок.
Общие слои и сервисы едины, особенности платы добавляются в её домене.
Полный порядок сверки и запрет самостоятельных политик Studio закреплены в
[правиле эмуляции реальной DDS-240](SERVICE_INFRASTRUCTURE_CONCEPT.md#ecosystem-emulation-rule).
Терминал, журналы и UI должны отражать фактическую работу кода подсистем.
Адаптации скриптами, обёртками или декодерами для получения ожидаемого
вывода, подстановка данных и сокрытие ошибок запрещены. Проверка фиксирует
реальный результат; дефект устраняется в ответственном коде подсистемы.

Канонический контракт берется из общей экосистемы:

```text
../DDS-240_readme/DDS-240_eko_system/dds240_global_config.h
../DDS-240_readme/DDS-240_eko_system/DDS-240_ECOSYSTEM_STANDARD.md
```

Локальные копии протокольных файлов внутри `service_studio/readme` не являются
источником истины. Если есть противоречие, выигрывает `dds240_global_config.h`.

Обязательные значения текущего baseline:

| Область | Значение |
|:--------|:---------|
| CAN bitrate | `1 Mbit/s` |
| CAN ID | `29-bit Extended` |
| Executor DLC | strict `DLC=8`, zero padding |
| Lifecycle | `ACK -> DATA... -> DONE` или `ACK -> NACK` |
| NodeID Motion | `0x20` |
| NodeID Fluidics | `0x30` |
| NodeID Thermo | `0x40` |
| NodeID Photometer | `0x50` |
| DeviceType Motion | `0x01` |
| DeviceType Thermo | `0x02` |
| DeviceType Fluidics | `0x03` |
| DeviceType Photometer | `0x04` |

Важно: `NodeID` и `DeviceType` не одно и то же. Например Thermo имеет
`NodeID=0x40`, но `DeviceType=0x02`.

## 3. Рабочие процессы Studio

Studio имеет три глобальных рабочих процесса. Это не transport backend и не
CAN-топология, а смысловой режим сессии инженера.

### 3.1. Monitoring / Statistics

Read-only процесс. Studio ничего не отправляет в шину или service endpoint.
CAN-адаптер в этом процессе работает как passive listener и сборщик статистики.
Если на executor-шине активен реальный H723 Conductor, это базовый безопасный
режим Studio.

Назначение процесса:

- пассивное прослушивание работающей системы;
- live decode CAN traffic;
- сбор counters/statistics за период;
- фиксация `format issue`, bus errors, активных NodeID;
- графики, таблицы, timeline и отчет за интервал наблюдения.

Внутренне процесс делится на:

- `Live Frames`: raw/decoded frames в хронологии capture;
- `Statistics`: производные counters, rates, deltas, summaries;
- `Report`: человекочитаемый и machine-readable артефакт сессии.

### 3.2. Service Diagnostics / Debug

Активная инженерная диагностика. Studio отправляет диагностические/service
команды и анализирует ответы.

Назначение процесса:

- `F001/F004/F007` smoke-test;
- чтение inventory/UID/status;
- проверка timeout/NACK/error paths;
- доменные bench-проверки без постоянного изменения конфигурации;
- помощь инженеру принять решение по результатам ответа платы.

Этот процесс требует transaction engine: `TX COMMAND -> RX ACK/DATA/DONE` или
`TX COMMAND -> RX ACK/NACK`.

Первый сценарий процесса - `System Scan`: безопасная широковещательная
диагностика присутствия исполнителей из вкладки `Conductor Emulator`.

```text
tab:    Conductor Emulator
button: System Scan
sender: Conductor-compatible emulator 0x10
TX:     F001 GET_DEVICE_INFO, dst=0x00 broadcast, src=0x10
window: response collection window, default 1000 ms
result: responders/inventory table
```

`System Scan` не является перебором адресов `0x02..0x7F`. Studio отправляет
один broadcast request и собирает ответы от реальных `src NodeID`.
Команды `F004`, `F007` и configuration actions в этот сценарий не входят.
Перед отправкой Studio проверяет, что SocketCAN interface существует и link up.
Все TX/RX кадры `System Scan` пишутся в общий CAN bus log и видны в
`CAN Workbench`.

### 3.3. Configuration / Commissioning

Процесс изменения persistent/system configuration.

Назначение процесса:

- назначение NodeID;
- channel/resource mapping;
- сервисные настройки;
- проверка before/after;
- commit во flash;
- отчет о примененном change-set.

Требования:

- явно показывать target UID/NodeID;
- отделять RAM-only изменения от flash-commit;
- выполнять readback verification;
- сохранять отчет о том, что было изменено и подтверждено.

## 4. Топологии подключения

Рабочий процесс и топология подключения являются разными осями:

```text
Process:   Monitoring / Diagnostics / Configuration
Topology:  CAN Passive Monitor / Bench Conductor Emulator / Analyzer Through Conductor
```

### 4.1. Bench Direct CAN

Изолированный стенд, PC подключен напрямую к executor-шине через PCAN,
CANable/CandleLight или SocketCAN. В этом режиме Studio работает как
`Bench Conductor Emulator`: формирует executor-level CAN commands от имени
Conductor-compatible source `0x10`, а CAN-адаптер является только transport.

Назначение режима:

- первичная проверка платы после прошивки;
- discovery/inventory;
- `F001/F004/F007` smoke-test;
- настройка NodeID и Flash-config;
- Thermo 1-Wire mapping и warm finger;
- доменные сервисные проверки на стенде.

Ограничение: режим `Bench Conductor Emulator` не используется параллельно с
активным настоящим Conductor на той же executor-шине. Реальный H723 должен быть
отсутствовать, отключен или находиться в согласованном silent/service-suspended
state.

### 4.2. Analyzer Through Conductor

Собранный анализатор с H723 Conductor как владельцем system safety, Host policy,
recovery и маршрутизации.

Назначение режима:

- чтение inventory и health через утвержденный сервисный путь;
- прикрепление diagnostic snapshots к сервисному отчету;
- запуск только тех сервисных процедур, которые разрешены Conductor policy;
- отображение состояния анализатора без прямого обхода H723.

Ограничение: опасные действия не отправляются напрямую executor-платам в обход
Conductor на собранном анализаторе.

Будущий активный слой для полной системы будет отдельным:

```text
Service Studio Host Emulator -> USB -> real H723 Conductor -> CAN -> Executors
```

В этом сценарии CAN-адаптер используется для пассивной корреляции и статистики,
а не для прямого командования исполнителями:

```text
Studio Host Emulator -> USB -> Conductor -> CAN -> Executors
                                  |
CAN adapter listens only <--------+
```

## 5. Session Timeline and Report Layer

`Session Timeline` - общий событийный слой для всех рабочих процессов.
Он не является отдельным режимом, а служит источником для live таблиц,
статистики, графиков и отчетов.

Минимальное событие timeline:

```text
timestamp
session_id
process
topology
source
event_type
raw_frame / adapter_snapshot / transaction_step / configuration_step
decoded_fields
severity
notes
```

Назначение timeline:

- связывать raw frames, decoded fields, adapter state и counters;
- строить live таблицы и графики из одного источника;
- формировать markdown/JSON/CSV отчеты;
- сохранять session artifacts для диагностики за период времени;
- не терять события при `Pause View`, фильтрах или смене вкладки.

## 6. Базовые функции

### 6.1. CAN Adapter Workbench

Первый базовый инструмент Studio заменяет ручной терминальный workflow инженера
для CAN-адаптера:

- проверка наличия и состояния SocketCAN интерфейса;
- настройка `can0` под DDS-240: `bitrate=1000000`, `restart-ms=100`,
  `loopback=off`;
- безопасный запуск настройки через `pkexec` и узкий helper script;
- безопасное выключение линка через `Bring Down Link` и тот же allowlisted helper;
- вкладки `Setup preview` и `Default settings` для сравнения текущей
  настраиваемой команды с базовым DDS-240 adapter profile;
- отображение `ERROR-ACTIVE`, `ERROR-PASSIVE`, `BUS-OFF`;
- отображение `ip -details -statistics link show can0`;
- baseline/delta для error statistics;
- live bus listen;
- raw log в стиле `candump`;
- structured decode по полям CAN ID и payload;
- нейтральное отображение кодов без локальной подписи: `no local label`;
- визуальная подсветка `TX` и `format issue`;
- фильтры live-таблицы;
- `Pause`/`Autoscroll`;
- копирование выбранной строки;
- сохранение markdown/JSON лога с session header.

Привилегированные действия:

```text
Service Studio -> pkexec -> scripts/init_can.sh -> ip link
```

Studio не видит и не хранит пароль. Пароль вводится только в системном PolicyKit
окне. Прямой `sudo` из GUI запрещен.

### 6.2. CAN Protocol Workbench

Минимальный нижний слой приложения:

- подключение к `python-can` backend;
- сборка и разбор 29-bit CAN ID;
- отображение priority, message type, dst, src;
- strict `DLC=8` для executor bus;
- человекочитаемый raw frame log;
- декодирование `ACK`, `NACK`, `DATA`, `DONE`, `LOG`;
- обнаружение late/stale DATA после `DONE/NACK`.

### 6.3. Discovery и Inventory

Обязательные service-команды:

| Command | Назначение |
|:--------|:-----------|
| `0xF001 GET_DEVICE_INFO` | DeviceType, FW, channel count, начало UID |
| `0xF004 GET_UID` | полный MCU UID |
| `0xF007 GET_STATUS` | common health metrics `0x0001..0x0012` |

Inventory должен хранить:

- UID платы;
- текущий NodeID;
- DeviceType;
- firmware version;
- channel/resource count;
- назначение платы в анализаторе;
- историю smoke-test и обслуживания.

Первичное bench-обнаружение выполняется через `System Scan` во вкладке
`Conductor Emulator`:

```text
Broadcast F001 GET_DEVICE_INFO -> response window -> responders inventory
```

Ожидаемые участники текущей экосистемы:

| Role | NodeID | DeviceType |
|:-----|:-------|:-----------|
| Step Motors / Motion | `0x20` | `0x01` |
| Fluidics | `0x30` | `0x03` |
| Thermo | `0x40` | `0x02` |
| Photometer | `0x50` | `0x04` |

Если участник ответил на `System Scan`, его вкладка может показывать зеленый
online-индикатор. Если ответа нет, индикатор остается серым.

### 6.4. Health и Diagnostics

`F007 GET_STATUS` является текущим обязательным health baseline. Студия должна
уметь показывать значения и дельты метрик:

```text
0x0001..0x0012 common executor/CAN health metrics
```

`F020 GET_DIAG_CAPS` и `F021 GET_DIAG_BLOCK` являются roadmap/read-only
engineering diagnostics layer. UI может проектироваться с учетом этих команд,
но не должен считать их обязательными для текущих executor-плат.

### 6.5. Smoke-Test Runner

Целевой smoke-test уровень A:

- `GET_DEVICE_INFO`;
- `GET_UID`;
- strict `DLC=8`;
- foreign destination timeout/no ACK;
- ACK/DATA/DONE ordering;
- unknown command -> NACK;
- invalid channel/resource -> NACK;
- invalid magic key -> NACK;
- final `GET_STATUS` baseline.

Отчет smoke-test должен быть пригоден для приложения к сервисной документации.

## 7. Доменные плагины

Доменные экраны строятся только поверх общего protocol/transaction/inventory
слоя.

| Plugin | Первый смысловой объем |
|:-------|:-----------------------|
| Thermo | `F101..F105`, 1-Wire scan, ROM IDs, channel map, warm finger |
| Step Motors | inventory, status, limits/faults после утверждения diag blocks |
| Fluidics | bench checks насосов/клапанов с явным safety mode |
| Photometer | inventory, calibration/status/ADC diagnostics после стабилизации контракта |

Доменные плагины не должны менять общий transaction lifecycle.

## 8. UI Требования

Первая версия UI должна быть инженерной, а не демонстрационной:

- слева network/inventory tree;
- сверху выбранный connection profile и текущий режим;
- центр: выбранный node/plugin;
- снизу: raw/decoded CAN log;
- отдельная вкладка для `F007` health metrics;
- явные статусы `ACK timeout`, `DONE timeout`, `NACK`, `late DATA`;
- опасные действия только с подтверждением и видимым target NodeID/UID.

## 9. Safety Boundaries

Service Studio не принимает технологические решения вместо Conductor.

Запрещено для baseline:

- выполнять recipe sequencing;
- считать executor `DATA` прямым Host API response;
- смешивать service/recovery responses с активной Host operation;
- запускать опасные domain actions на собранном анализаторе в обход H723;
- расширять `F007` driver internals без изменения общего стандарта.

## 10. Технический стек

| Слой | Технология |
|:-----|:-----------|
| GUI | PySide6 / Qt |
| CAN | python-can |
| Async | asyncio + qasync |
| Linux CAN setup | SocketCAN `ip link` через `pkexec` helper |
| Parsing | стандартные `struct`/dataclass, при необходимости `construct` |
| Tests | pytest |
| Packaging | PyInstaller или Nuitka после стабилизации API |

## 11. Текущее состояние проекта

На 2026-06-30 проект является прототипом GUI:

- `main.py` запускается после удаления поврежденного хвоста;
- есть mock discovery и Thermo view;
- добавлена первая инженерная вкладка `CAN Workbench`;
- добавлен application/domain/infrastructure baseline для adapter setup,
  SocketCAN statistics, live monitor, DDS-240 frame decode и log export;
- protocol constants частично устарели;
- transaction manager не полностью соответствует текущему DDS-240 baseline;
- документация переписана под актуальную концепцию;
- следующий технический этап после физической проверки адаптера - выровнять
  `core/protocol.py` с `dds240_global_config.h`.
