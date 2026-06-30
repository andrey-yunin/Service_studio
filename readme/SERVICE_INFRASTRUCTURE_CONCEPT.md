# Service Studio Infrastructure Concept

Дата baseline: 2026-06-30

## 1. Базовая идея

Service Studio должна стать инженерной оболочкой над сервисным контрактом
DDS-240. Ее ценность не в красивой панели управления, а в том, что она
одинаково видит все executor-платы через общий transport/transaction/inventory
слой и не смешивает низкоуровневые executor responses с Host API.

Архитектура строится снизу вверх:

```text
Presentation / Qt UI
-> Application Services
  -> Domain Models / DDS-240 Decoder
  -> Infrastructure Ports
    -> Linux SocketCAN / python-can / pkexec helper
```

Строгое правило: UI не вызывает `ip`, `candump`, `sudo`, `pkexec`,
`python-can` и не парсит DDS-240 CAN ID напрямую. UI работает только через
application API.

## 2. Роли в экосистеме

### 2.1. Что делает Studio

- подключается к CAN или к Conductor service endpoint;
- выполняет discovery;
- читает UID, DeviceType, firmware, channel count;
- читает `F007` health metrics;
- запускает утвержденные bench/service процедуры;
- собирает инженерный отчет;
- помогает инженеру увидеть причину timeout/NACK/recovery.

### 2.2. Чего Studio не делает

- не заменяет Conductor;
- не исполняет recipes;
- не формирует Host-level policy;
- не принимает safety decisions вместо H723;
- не меняет executor protocol без изменения общей документации.

## 3. Рабочие процессы и timeline

Studio разделяет рабочий процесс инженера и топологию подключения.

Рабочие процессы:

```text
Monitoring / Statistics
Service Diagnostics / Debug
Configuration / Commissioning
```

Топологии подключения:

```text
CAN Passive Monitor / Statistics Collector
Bench Conductor Emulator
Analyzer Through Conductor
```

Один и тот же процесс может выполняться в разных топологиях, но с разными
safety/policy правилами. Например `Configuration / Commissioning` на
изолированном bench и в собранном анализаторе через H723 не должны иметь
одинаковую policy.

### 3.1. Monitoring / Statistics

Read-only процесс. Studio ничего не отправляет, а только наблюдает систему.
В этой роли CAN-адаптер является сборщиком статистики и passive bus listener.
Если на шине есть реальный H723 Conductor, Studio не отправляет executor
commands через CAN-адаптер.

Содержит два подслоя:

- `Live Bus Monitor`: raw/decoded frames в физической хронологии шины;
- `Statistics / Analytics`: counters, deltas, rates, active nodes, graphs,
  summaries and reports за период.

Текущий `CAN Workbench` является первым baseline этого процесса.

### 3.2. Service Diagnostics / Debug

Активная инженерная диагностика. Studio отправляет диагностические команды и
анализирует ответы. Этот процесс требует transaction engine и не должен
подменяться raw monitor-логикой.

Минимальная форма:

```text
TX COMMAND
RX ACK
RX DATA...
RX DONE
```

или:

```text
TX COMMAND
RX ACK
RX NACK
```

Пока transaction rules не вводятся в нижний `CAN Workbench`; они относятся к
следующему слою.

Первый элемент процесса находится во вкладке `Conductor Emulator` и запускается
кнопкой `System Scan`. Это не каталог всех команд, а сетевая диагностика
присутствия исполнителей от имени bench-эмулятора дирижера:

```text
System Scan
-> TX F001 GET_DEVICE_INFO dst=0x00 src=0x10
-> response window
-> responders inventory
```

Текущий implementation baseline уже содержит code path реальной отправки
`F001` через SocketCAN. Перед открытием CAN socket Studio проверяет наличие
adapter interface и `link up`; физическая bench-проверка с executor-платой
остается отдельным acceptance step.

Broadcast request не создает обычную transaction на `NodeID=0x00`: ответы
приходят от фактических source NodeID исполнителей. Поэтому результат
группируется по `src NodeID`, а не по broadcast destination.

Диагностика конкретного участника экосистемы находится не в broadcast panel, а
во вкладке участника:

```text
Thermo / Step Motors / Fluidics / Photometer
```

После `System Scan` online-индикатор вкладки участника становится зеленым,
если соответствующий NodeID/DeviceType ответил на `F001`.

### 3.3. Configuration / Commissioning

Процесс изменения конфигурации системы: NodeID, mapping, service settings,
flash commit.

Правило: persistent action выполняется только как change-set:

```text
prepare -> apply -> verify/readback -> commit/report
```

До flash commit Studio должна явно показывать, что изменение RAM-only.

### 3.4. Session Timeline

`Session Timeline` - общий источник событий для live-таблиц, статистики,
графиков и отчетов. Это не отдельный режим, а сквозной слой.

Минимальные типы событий:

- raw CAN frame;
- decoded CAN frame;
- adapter snapshot;
- statistics snapshot;
- transaction step;
- configuration step;
- user note;
- export/report checkpoint.

Свойства события:

```text
timestamp
session_id
process
topology
source
event_type
raw_data
decoded_fields
severity
notes
```

Фильтры и `Pause View` работают только на отображении timeline. Они не должны
удалять события из session storage.

## 4. Слои приложения

### 4.1. Presentation Layer

Ответственность:

- отображать adapter state, bus monitor, health deltas и logs;
- передавать пользовательские действия в application services;
- не выполнять shell/CAN/protocol operations напрямую.

Модули:

```text
views/can_workbench_view.py
views/adapter_panel.py
views/bus_monitor_panel.py
views/bus_health_panel.py
```

### 4.2. Application Services

Ответственность:

- предоставлять UI понятные use-cases;
- связывать infrastructure ports с domain decoder/model;
- управлять bus log и statistics baseline;
- писать события в session timeline/report layer;
- скрывать детали `ip`, `python-can`, `pkexec`.

Основной сервис первого этапа:

```text
application/can_workbench_service.py
```

### 4.3. Domain Layer

Ответственность:

- чистые dataclasses adapter/frame/statistics;
- DDS-240 decode без Qt, subprocess и железа;
- build/parse 29-bit Extended CAN ID;
- decode message type/subtype;
- формировать человекочитаемое описание frame.

Модули:

```text
domain/adapter_models.py
domain/can_frame.py
domain/dds240_decoder.py
```

Domain не решает, успешна ли команда на уровне workflow. Он только описывает и
декодирует данные.

### 4.4. Infrastructure Ports

Ответственность:

- Linux SocketCAN state/statistics;
- `python-can` raw frame monitor;
- privileged helper execution through `pkexec`;
- no UI imports.

Модули:

```text
infrastructure/socketcan_adapter.py
infrastructure/python_can_monitor.py
infrastructure/privileged_runner.py
scripts/init_can.sh
```

### 4.5. CAN Adapter Workbench

Это первый реализуемый use-case Studio.

Закрывает ручной терминальный workflow:

```bash
sudo ip link set can0 down
sudo ip link set can0 type can bitrate 1000000 restart-ms 100 loopback off
sudo ip link set can0 up
candump can0
ip -details -statistics link show can0
```

Root policy:

```text
Studio -> pkexec -> scripts/init_can.sh -> ip link
```

Studio не видит и не хранит пароль. Ввод пароля выполняет PolicyKit.

### 4.6. Transport Layer

Ответственность:

- backend `python-can`;
- profile `socketcan`, `pcan`, `slcan`, `virtual`;
- bitrate `1 Mbit/s` для executor bus;
- raw RX/TX stream;
- graceful disconnect.

Transport не знает команд DDS-240. Он передает и принимает raw CAN frames.

### 4.7. Frame Codec and Transaction Manager

После Adapter Workbench добавляется executor transaction layer:

- открывать transaction по `dst_node + command_code`;
- ждать `ACK`;
- связывать `DATA` с активной transaction;
- закрывать transaction по `DONE` или `NACK`;
- фиксировать `ACK timeout`, `DONE timeout`, `late DATA`, `unexpected frame`;
- не принимать `DATA` после `DONE/NACK`.

Ключевое правило: `DATA` не содержит обязательного универсального command code.
Связь с командой идет через активный transaction context.

### 4.8. Service Client

Ответственность:

- `F001 GET_DEVICE_INFO`;
- `F004 GET_UID`;
- `F007 GET_STATUS`;
- protected actions `F002/F003/F005/F006`;
- later: read-only `F020/F021` diagnostics;
- uniform result model для UI и smoke-test runner.

Service Client не знает про layout конкретного UI и использует Transaction
Manager API.

### 4.9. Inventory Model

Ответственность:

- хранить обнаруженные узлы;
- связывать UID с ожидаемой ролью;
- отличать NodeID mismatch от чужой платы;
- хранить last status snapshot и deltas;
- отдавать данные UI и отчетам.

### 4.10. Device Plugins

Плагины используют общий Service Client и Transaction Manager. Они не имеют
собственного CAN lifecycle.

Первый plugin target:

```text
Thermo:
F101 SCAN_1WIRE
F102 GET_PHYS_ID
F103 SET_CHANNEL_MAP
F104 GET_CHANNEL_MAP
F105 SET_CH_MAP_P2
```

## 5. Режимы подключения

### 5.1. Bench Conductor Emulator

Studio подключена напрямую к isolated executor bus и эмулирует дирижера через
CAN-адаптер:

```text
Service Studio -> CAN adapter -> executor CAN bus -> Executors
```

Принятое правило текущего этапа: Studio использует `src=0x10` как
Conductor-compatible source только в bench/silent режиме. CAN-адаптер не
является дирижером сам по себе; он только физический transport, через который
Studio отправляет команды.

Этот режим допустим, если реальный H723 Conductor отсутствует, отключен от
executor-шины или переведен в согласованный silent/service-suspended state.
Если реальный Conductor активен, этот режим не используется.

### 5.2. Analyzer Through Conductor

Studio работает с собранным анализатором через Conductor-owned service path.

В этом режиме:

- H723 остается owner safety/recovery;
- Studio не шлет опасные executor commands напрямую;
- service operations должны быть согласованы с Conductor state;
- результаты executor transaction не транслируются пользователю без policy.

Для собранной системы активный верхний путь будет вводиться отдельным слоем:

```text
Service Studio Host Emulator -> USB -> real H723 Conductor -> CAN -> Executors
```

CAN-адаптер в этой структуре работает как passive monitor/statistics collector:

```text
Studio Host Emulator -> USB -> Conductor -> CAN -> Executors
                                  |
CAN adapter listens only <--------+
```

## 6. Data Model

Минимальная модель узла:

```text
node_id
device_type
firmware_major
firmware_minor
channel_count
uid
online/offline
last_seen
last_status_snapshot
last_status_delta
supported_diag_blocks
```

Минимальная модель transaction:

```text
command_code
dst_node
src_node
state
ack_time
done_time
data_frames
error_code
timeout_kind
raw_frames
```

Минимальная модель timeline event:

```text
timestamp
session_id
process
topology
source
event_type
raw_data
decoded_fields
severity
notes
```

Минимальная модель statistics interval:

```text
start_time
end_time
rx_frames
tx_frames
format_issues
nack_count
bus_errors_delta
error_passive_delta
bus_off_delta
active_node_ids
command_labels
```

## 7. Reporting

Отчет студии должен включать:

- дату/время;
- рабочий процесс: Monitoring, Diagnostics или Configuration;
- роль/топологию подключения: CAN Passive Monitor, Bench Conductor Emulator
  или Analyzer Through Conductor;
- adapter/backend/bitrate;
- session timeline summary;
- список обнаруженных узлов;
- UID и firmware;
- smoke-test steps;
- raw NACK/error codes;
- `F007` metrics before/after;
- итог `PASS/FAIL/BLOCKED`;
- open notes инженера.

## 8. Правила развития

- Сначала обновляется низкий протокольный слой, потом UI.
- Новые константы не дублируются вручную без сверки с global config.
- Domain plugin не получает прямой доступ к `transport.send()`.
- UI не получает прямой доступ к shell, privileged runner или `python-can`.
- Привилегированные операции должны проходить только через allowlisted helper.
- Studio никогда не запрашивает, не читает и не хранит пароль.
- Любое изменение semantics `ACK/DATA/DONE/NACK` обсуждается как изменение
  экосистемы, а не локальная правка Studio.
- Roadmap diagnostics `F020/F021` добавляются как read-only layer после
  `F001/F004/F007` baseline.
