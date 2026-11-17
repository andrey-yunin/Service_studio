# Service Studio Implementation Plan

Дата baseline: 2026-07-01

## 1. Цель ближайшего этапа

Перевести `service_studio` из демонстрационного GUI-прототипа в минимальный
инженерный инструмент, совместимый с текущим DDS-240 executor/service baseline.

Первый технический результат:

```text
Studio can configure/check the CAN adapter, listen to the bus, decode raw
DDS-240 frames, show bus error statistics and keep baseline/delta health before
it starts sending service commands.
```

Accepted role split:

```text
CAN Monitor / Statistics Collector
  CAN adapter listens only and collects raw frames/statistics.

Bench Conductor Emulator
  Studio emulates Conductor over CAN adapter on isolated executor bus.

Future Host Emulator
  Studio talks USB to real H723 Conductor; CAN adapter is passive monitor.
```

## 2. Hard Rules

- Применять [обязательное правило эмуляции реальной DDS-240](SERVICE_INFRASTRUCTURE_CONCEPT.md#ecosystem-emulation-rule):
  Conductor Emulator воспроизводит реального Дирижёра; собственные системные
  политики Studio не вводятся. Команды находятся в пульте Дирижёра,
  вкладки исполнителей служат для наблюдения и проверки. Общие слои едины;
  доменная специфика платы не изменяет архитектуру остальных исполнителей.
- Перед реализацией сопоставить изменяемое поведение с применимыми
  контрактами и конкретными функциями реального Дирижёра/исполнителя.
  Непроверенное соответствие и отсутствующие алгоритмы отмечать явно.
- Скрипты, декодеры, терминал и UI показывают фактическое выполнение
  подсистем. Подмена/внешняя коррекция результатов ради ожидаемого вывода
  запрещена; ошибки исправляются в ответственном коде и остаются видимы
  в исходных свидетельствах обмена.
- Не начинать с декоративного UI.
- Не расширять Host API и executor protocol из Studio.
- Не считать `NodeID` равным `DeviceType`.
- Не использовать старые `DeviceType=0x40/0x20`.
- Не отправлять executor-level frames с `DLC != 8`.
- Не принимать `DATA` после `DONE/NACK`.
- Не подставлять inventory/status из локальных предположений: `NodeID`,
  `DeviceType`, firmware и статус участника должны приходить из protocol
  response или оставаться placeholder.
- Не смешивать direct bench mode и analyzer mode в одном скрытом path.
- Не использовать `F020/F021` как обязательный baseline до реализации на
  executor-платах.
- UI не вызывает `ip`, `candump`, `sudo`, `pkexec` или `python-can` напрямую.
- Взаимодействие слоев только через явные API.
- Studio не видит и не хранит sudo-пароль.
- Привилегированные действия только через `pkexec` и allowlisted helper script.

## 3. Phase 0: Restore Project Baseline

Статус: baseline restored.

Checklist:

- [x] Удалить поврежденный хвост `main.py`.
- [x] Проверить `py_compile` проектных модулей.
- [x] Подтвердить headless startup после установки зависимостей.
- [ ] Добавить минимальный тест/скрипт запуска без GUI, если потребуется CI.
- [ ] Привести `.gitignore` и untracked docs к ожидаемому состоянию.

## 3.1. Accepted Architecture Frame

Принятая рамка Studio состоит из двух независимых осей.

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

Общий сквозной слой:

```text
Session Timeline -> Live Tables / Statistics / Graphs / Reports
```

Правила:

- `Monitoring / Statistics` является read-only процессом: no TX.
- `Service Diagnostics / Debug` может отправлять service/diagnostic команды,
  но не должен выполнять persistent configuration changes.
- `Configuration / Commissioning` выполняет persistent changes только через
  `prepare -> apply -> verify/readback -> commit/report`.
- Фильтры UI и `Pause View` работают только на отображении timeline и не
  удаляют события из session storage.
- Перед широковещательными и configuration командами нужно явно понимать,
  какой процесс и какая топология активны.
- Первый элемент процесса `Service Diagnostics / Debug` находится во вкладке
  `Conductor Emulator` и называется `System Scan`: один
  `F001 GET_DEVICE_INFO` broadcast request, response window и responders
  inventory. Это не address sweep.
- Диагностика конкретных участников находится во вкладках участников:
  `Thermo`, `Step Motors`, `Fluidics`, `Photometer`.
- Вкладки участников получают scan-индикатор после ответа на `System Scan`;
  identity поля должны обновляться только из protocol response.

## 4. Phase 1A: CAN Adapter Workbench

Статус: first GUI baseline implemented; basic physical adapter verification done.

Цель: заменить ручной терминальный workflow работы с CAN-адаптером на
безопасный инженерный UI без отправки service-команд.

Scope:

- настройка SocketCAN интерфейса под DDS-240;
- проверка состояния `can0`;
- чтение statistics/errors;
- baseline/delta statistics;
- live bus monitor;
- raw frame log в стиле `candump`;
- базовая DDS-240 расшифровка CAN ID и payload;
- нейтральный decode label `no local label` для кодов без локальной подписи;
- визуальная подсветка `TX` и `format issue`;
- фильтры live-таблицы;
- `Pause`/`Autoscroll`;
- standard `Ctrl+C` copy for selected cells/rows;
- session log, append-only auto-file history and manual markdown/JSON export.

Терминальные операции, которые Studio должна закрыть:

```bash
sudo ip link set can0 down
sudo ip link set can0 type can bitrate 1000000 restart-ms 100 loopback off
sudo ip link set can0 up

candump can0
candump -x can0
candump -c -t d can0

ip -details -statistics link show can0
```

### 4.1. Layering

Слои Phase 1A:

```text
views/*
  -> application/can_workbench_service.py
    -> domain/*
    -> infrastructure/*
```

UI не имеет прямого доступа к shell, `ip`, `pkexec`, `python-can` или DDS-240
parser internals.

### 4.2. Implemented Files

```text
domain/adapter_models.py
domain/can_frame.py
domain/dds240_decoder.py

infrastructure/socketcan_adapter.py
infrastructure/python_can_monitor.py
infrastructure/privileged_runner.py

application/can_workbench_service.py
application/bus_log.py

views/can_workbench_view.py

scripts/init_can.sh
```

### 4.3. Module Responsibilities

| Module | Responsibility |
|:-------|:---------------|
| `domain/adapter_models.py` | dataclasses for config/state/statistics/snapshots |
| `domain/can_frame.py` | raw frame dataclasses independent of Qt/python-can |
| `domain/dds240_decoder.py` | pure DDS-240 decode: CAN ID, msg type, dst/src, payload |
| `infrastructure/socketcan_adapter.py` | read Linux SocketCAN state/statistics, build setup commands |
| `infrastructure/python_can_monitor.py` | read raw CAN frames through python-can |
| `infrastructure/privileged_runner.py` | run allowlisted privileged helper through `pkexec` |
| `application/can_workbench_service.py` | use-cases consumed by UI |
| `application/bus_log.py` | in-memory frame log and export |
| `views/can_workbench_view.py` | Qt display for adapter setup, bus health, monitor, log export |
| `scripts/init_can.sh` | narrow root helper for SocketCAN setup/downlink |

### 4.4. Privileged Operation Policy

Studio must not use `sudo` directly and must not receive a password.

Allowed path:

```text
Service Studio -> pkexec -> scripts/init_can.sh -> ip link
```

Rules:

- `PrivilegedCommandRunner` accepts only allowlisted helper commands.
- No arbitrary shell string execution.
- `scripts/init_can.sh` validates arguments.
- Password entry is handled by PolicyKit, outside Python/Qt.
- Studio logs command result, not credentials.

Baseline helper signatures:

```bash
scripts/init_can.sh <interface> <bitrate> <restart_ms> <loopback>
scripts/init_can.sh down <interface>
```

Expected default:

```bash
pkexec scripts/init_can.sh can0 1000000 100 off
pkexec scripts/init_can.sh down can0
```

### 4.5. API Draft

```python
class CanWorkbenchService:
    def get_adapter_snapshot(self) -> AdapterSnapshot: ...
    def get_setup_commands(self) -> list[str]: ...
    def get_down_commands(self) -> list[str]: ...
    def get_default_adapter_settings(self) -> list[str]: ...
    async def configure_adapter(self) -> CommandResult: ...
    async def shutdown_adapter(self) -> CommandResult: ...
    def set_statistics_baseline(self) -> None: ...
    async def start_monitoring(self) -> None: ...
    async def stop_monitoring(self) -> None: ...
    def export_log_markdown(self, path: str) -> None: ...
    def export_log_json(self, path: str) -> None: ...
```

```python
class SocketCanAdapterPort:
    def get_state(self, interface: str) -> AdapterState: ...
    def get_statistics(self, interface: str) -> AdapterStats: ...
    def build_setup_commands(self, config: AdapterConfig) -> list[str]: ...
    def build_down_commands(self, config: AdapterConfig) -> list[str]: ...
```

```python
class PrivilegedCommandRunner:
    async def run_init_can(self, config: AdapterConfig) -> CommandResult: ...
    async def run_down_can(self, config: AdapterConfig) -> CommandResult: ...
```

### 4.6. Acceptance

- [x] UI can show `can0` state and statistics.
- [x] UI can show setup command preview.
- [x] UI shows default DDS-240 adapter settings next to setup preview.
- [x] UI has code path for `pkexec scripts/init_can.sh can0 1000000 100 off`.
- [x] UI has code path for `pkexec scripts/init_can.sh down can0`.
- [x] Studio never sees sudo password.
- [x] UI can set statistics baseline and show deltas.
- [x] UI has code path to listen to CAN frames through `python-can`.
- [x] UI shows raw frame and decoded DDS-240 fields.
- [x] UI uses neutral `no local label` when local registry has no command label.
- [x] UI highlights `TX` rows.
- [x] UI highlights `format issue` rows.
- [x] UI supports `RX`, `TX`, `Extended only`, `Format issue`, `Command only`
  filters.
- [x] UI supports `Pause` and `Autoscroll`.
- [x] UI can copy selected cells/rows through standard `Ctrl+C`.
- [x] UI can save markdown bus log with session header.
- [x] UI can save JSON bus log.
- [x] UI starts a Studio session log on startup.
- [x] `Auto File Log` is enabled by default and appends to
  `can_bus_log_auto.md`.
- [x] `Clear View` clears only the visible table and records a checkpoint.
- [x] No service command is sent in Phase 1A.
- [x] Physical verification: `Bring Up Link` through PolicyKit desktop prompt.
- [x] Physical verification: basic live bus listen and log export.
- [x] Physical verification: photometer response chain
  `ACK -> DATA -> DATA -> DATA -> DONE`.

### 4.7. Next Lower-Layer Extension

Первый session log уже реализован в `application/bus_log.py` и
`CanWorkbenchService`. Перед активными service/configuration сценариями нужно
оформить общий session/report/statistics слой:

- `SessionTimeline` model;
- event types: raw frame, decoded frame, adapter snapshot, statistics snapshot,
  transaction step, configuration step, user note;
- statistics intervals and summaries;
- graph-ready counters over time;
- markdown/JSON/CSV report outputs from one event source.

## 5. Phase 1B: Protocol Constants and Frame Codec

Цель: выровнять `core/protocol.py` с `dds240_global_config.h`.

> Исторический раздел (17.11.2026): константы протокола реализованы и живут
> в `domain/dds240_decoder.py`, `domain/common_services.py` и
> `application/conductor_emulator_service.py`; отдельного `core/protocol.py`
> больше нет. Чек-лист ниже отражает состояние на момент написания и
> задним числом не переписывается.

Tasks:

- [ ] Добавить canonical constants:
  `CAN_BITRATE=1000000`, `CAN_FRAME_DLC=8`.
- [ ] Добавить NodeID:
  `BROADCAST=0x00`, `HOST=0x01`, `CONDUCTOR=0x10`,
  `MOTION=0x20`, `FLUIDICS=0x30`, `THERMO=0x40`, `PHOTOMETER=0x50`.
- [ ] Добавить DeviceType:
  `MOTION=0x01`, `THERMO=0x02`, `FLUIDIC=0x03`, `PHOTOMETER=0x04`.
- [ ] Добавить service commands `F001..F007`, `F020..F021`.
- [ ] Добавить Thermo service commands `F101..F105`.
- [ ] Исправить common NACK registry:
  `DEVICE_BUSY=0x0003`, `INVALID_PARAM=0x0006`.
- [x] Добавить domain NACK ranges: `E400`, `E500`, `E600`, `E700`, `E800`, `E900`
  разобраны в `domain/dds240_decoder.py` (`E500` — 12 кодов Photometer, 17.11.2026).
  `E200`/`E300` не добавлялись: в прошивках Motion и Fluidics таких кодов нет.
- [ ] Сделать helpers для padding payload до 8 bytes.
- [ ] Добавить parser result dataclasses для CAN ID и payload.

Acceptance:

- [ ] Unit tests for CAN ID build/parse.
- [ ] Unit tests for strict payload length.
- [ ] No stale `type_id == 0x40` logic remains.

## 5.1. Phase 1C: Conductor Emulator / System Scan

Статус: UI skeleton implemented; real broadcast `F001` implemented; physical
bench verification done without executors and with one photometer board.

Цель: создать базу процесса `Service Diagnostics / Debug` через безопасное
широковещательное обнаружение исполнителей в bench-режиме, где Studio
эмулирует Conductor через CAN-адаптер.

Scope:

- [x] отдельная вкладка `Conductor Emulator`;
- [x] явная подпись режима: Studio emulates Conductor over CAN adapter;
- [x] кнопка `System Scan`;
- [x] read-only sender label: `Conductor-compatible 0x10`;
- [x] вкладки участников:
  `Thermo`, `Step Motors`, `Fluidics`, `Photometer`;
- [x] scan-индикаторы участников;
- [x] дублирующая кнопка скана из левой панели убрана;
- [x] левая панель является только inventory-summary;
- [x] mock/virtual scan требует явного `Mock mode`;
- [x] без `Mock mode` scan выполняет реальный broadcast `F001` через
  SocketCAN, если CAN adapter найден и link up;
- [x] mock/virtual scan обновляет responders table и scan-индикаторы только
  при включенном `Mock mode`;
- [x] отправка только `F001 GET_DEVICE_INFO` на `dst=0x00`, `src=0x10`;
- [x] response window, default `1000 ms`;
- [x] grouping responses by actual `src NodeID`;
- [x] responders table;
- [x] все TX/RX события пишутся в session timeline/bus log;
- [x] если adapter отсутствует или link down, scan не открывает CAN socket и
  показывает понятный status.
- [x] active broadcast path uses Linux SocketCAN raw socket via stdlib
  `socket.AF_CAN`, not `python-can`.
- [x] active scan frames are recorded into the Studio session log and auto-file
  even when passive `Start Listen` is off.
- [x] F001 DATA decode fills `DeviceType`, firmware major/minor and channels
  from the payload.

Acceptance:

- [x] Без подключенных плат: `System Scan` отправляет TX broadcast и закрывает
  окно с результатом `no responders`.
- [x] С одной платой фотометра: найден `NodeID=0x50`,
  `DeviceType=0x04`, firmware `1.0`, `channels=8`.
- [ ] С несколькими платами: ответы группируются по `src NodeID`.
- [ ] `Broadcast dst=0x00` не создает обычную active transaction.
- [x] Scan-индикатор соответствующей вкладки становится зеленым при
  распознанном `DeviceType`.
- [ ] Protected/config commands недоступны в `System Scan`.
- [ ] Если реальный H723 Conductor активен на executor-шине, этот режим не
  используется; CAN adapter остается passive listener/statistics collector.

### 5.2. Immediate Cleanup Before Phase 2

Цель: закрыть правило, что Studio не должна угадывать inventory/status.

Tasks:

- [ ] Убрать fallback выбора participant tab по `NodeID`, если `DeviceType` не
  декодирован из ответа.
- [ ] Для неизвестной платы оставлять запись в responders table без назначения
  доменной вкладки.
- [ ] Унифицировать placeholder для неизвестных `NodeID`, `DeviceType`,
  firmware/status полей.
- [ ] Проверить, что participant tabs не показывают hardcoded status/identity.

Acceptance:

- [ ] Если F001 вернул только ACK без DATA, вкладки участников не получают
  доменное назначение по одному `src NodeID`.
- [ ] Если DATA содержит неизвестный `DeviceType`, запись остается в
  responders table и не привязывается к Thermo/Fluidics/Photometer/etc.
- [ ] Если DATA содержит известный `DeviceType`, вкладка обновляется из
  response payload.

## 6. Phase 2: Transaction Engine

Цель: корректная модель `ACK -> DATA... -> DONE/NACK`.

Текущий F001 scan уже подтвердил реальную цепочку фотометра. Следующий шаг -
не добавлять отдельные UI-path для каждой команды, а вынести exchange в общий
transaction manager/service client.

Tasks:

- [ ] Ввести transaction state enum.
- [ ] Ключ transaction минимум: `src_node`, `dst_node`, `command_code`.
- [ ] ACK opens data window.
- [ ] DONE closes transaction successfully.
- [ ] NACK closes transaction with error.
- [ ] DATA without active transaction is logged as unexpected.
- [ ] DATA after DONE/NACK is logged as late/stale.
- [ ] ACK timeout and DONE timeout are distinct results.
- [ ] Frame log attaches raw frames to transaction result.
- [ ] Current `System Scan` uses transaction/service layer instead of local
  one-off frame grouping.

Acceptance:

- [ ] Simulator test: ACK/DATA/DONE success.
- [ ] Simulator test: ACK/NACK failure.
- [ ] Simulator test: ACK timeout.
- [ ] Simulator test: DONE timeout.
- [ ] Simulator test: late DATA ignored.

## 7. Phase 3: Service Client and Discovery

Цель: service baseline без доменных UI assumptions.

Стартовая точка: текущий scan path уже умеет декодировать F001 DATA
фотометра (`DeviceType=0x04`, firmware `1.0`, `channels=8`), но это еще не
общий service client.

Tasks:

- [x] `get_device_info(node_id)`.
- [x] Parse first DATA frame:
  `device_type`, `fw_major`, `fw_minor`, `channel_count`, UID start.
- [x] `get_uid(node_id)`.
- [x] `get_status(node_id)` metrics `0x0001..0x0012`.
- [x] 2026-09-25: Sequential Poll reduced to ten addresses per executor family,
  `0x20–0x29` through `0x80–0x89` (70 total), including Heater/Cooler.
  This replaces the earlier planned `0x02..0x7F` sweep; broadcast scan remains.
- [x] Mock/virtual mode должен использовать актуальные DeviceType values.
- [x] Separate display label: `Node 0x40 / Thermo / type 0x02`.

Acceptance:

- [ ] Mock scan returns Step Motors, Fluidics, Thermo, Photometer using current IDs.
- [ ] Real scan path uses strict DLC and current commands.
- [ ] UI no longer switches Thermo plugin on `type_id == 0x40`; it uses
  `device_type == 0x02`.

## 8. Phase 4: Service Smoke-Test Runner

Цель: Studio как инженерный protocol workbench.

Tasks:

- [ ] Raw frame table: timestamp, dir, can_id, msg_type, dst, src, data.
- [ ] Decoded log: command, ACK/NACK, error name, DATA seq, DONE.
- [ ] Smoke-test template Level A:
  `F001`, `F004`, strict DLC, foreign dst, ordering.
- [ ] Smoke-test template Level B:
  `F007`, NACK matrix, status deltas.
- [ ] Markdown/JSON report export.

Acceptance:

- [ ] Report contains adapter/backend, node list, results, raw errors.
- [ ] Failed step records reason and raw frames.

## 9. Phase 5: Domain Plugins (Fluidics & Thermo)

Цель: реализация доменных плагинов на общей архитектуре. (Fluidics реализован в первую очередь)

Tasks:

- [x] `Fluidics`: `PUMP_RUN`, `PUMP_START`, `PUMP_STOP`, `VALVE_OPEN`, `VALVE_CLOSE` with live UI sync.
- [x] `Fluidics`: Service control panel with auto-polling for health stats.
- [ ] `Thermo`: `F101 SCAN_1WIRE`.
- [ ] `F102 GET_PHYS_ID`.
- [ ] `F103/F105 SET_CHANNEL_MAP` two-frame mapping flow.
- [ ] `F104 GET_CHANNEL_MAP`.
- [ ] Warm finger UI based on actual/mocked temperature trend.
- [ ] Commit prompt through `F003`.

Acceptance:

- [ ] Plugin cannot send raw CAN directly.
- [ ] Plugin works through Service Client / Transaction Manager.
- [ ] Mapping changes are visibly RAM-only until commit.

## 10. Phase 6: Analyzer Mode Design

Цель: определить путь Studio к собранному анализатору через H723.

Tasks:

- [ ] Document transport: USB Host API, Ethernet, or future service endpoint.
- [ ] Define which operations are allowed through Conductor.
- [ ] Define how Conductor exposes inventory/service results.
- [ ] Keep dangerous actions behind Conductor state/safety policy.
- [ ] Decide whether direct CAN mode is disabled by default when H723 is present.

Acceptance:

- [ ] No executor dangerous action bypasses H723 in Analyzer Mode.
- [ ] UI visibly shows current mode and owner of safety policy.

## 11. Open Design Decisions

1. Direct Bench source address:
   `0x01 HOST`, `0x10 CONDUCTOR-compatible`, or new service-master address.
2. Whether Studio should parse `dds240_global_config.h` automatically or keep a
   generated Python constants module.
3. Storage format for inventory: JSON first or SQLite from the beginning.
4. Test report format: Markdown only or Markdown + machine-readable JSON.
5. Packaging target order: Linux development first, then Windows service build.

## 12. Компактный ID и назначение температурных зон — 01.10.2026

Основание: [стандарт DDS-240 §3.2.9](../../DDS-240_readme/DDS-240_eko_system/DDS-240_ECOSYSTEM_STANDARD.md#329-компактный-идентификатор-ds18b20-и-привязка-к-зоне).
Это целевой переход; существующие F102/F104 parsers пока собирают полный
ROM из двух DATA. Предыдущие checklist сохраняют историческое состояние.

- [ ] После согласования версии и пустого F104 принимать один DATA с шестью
  байтами serial; связывать с selector запроса и проверять DONE. Старый
  payload нельзя интерпретировать как новый по догадке.
- [ ] Обновить ROM-потребителей в conductor_emulator_view.py и main.py.
  Восстанавливать 0x28+serial+CRC для показа полного ROM и прежних F103/F105.
- [ ] Ввести назначение по именованной зоне с каналом из карты Дирижёра;
  определить источник/версию карты, исключить её тихое расхождение.
- [ ] Предусмотреть идентификацию датчика по контролируемому воздействию
  или маркировке и подтверждение первоначального назначения/замены.
- [ ] Различать RAM-привязку Thermo, сохранение F003 и утверждение назначения
  в Дирижёре; определить порядок обновления и поведение при частичном отказе.
- [ ] Согласовать сервисные изменения при отключённом регулировании зоны
  и поведение Direct Bench / Analyzer Mode.
- [ ] Проверить обе редакции, пустой канал, смену ROM, selector/DONE,
  отсутствие подтверждения и сохранение после перезапуска.

GET_TEMP/GET_ALL и 18 метрик F007 сохраняют свои форматы. Конкретные версия,
capability, новые команды и ответ для пустого канала пока не назначены.
Код Studio не изменён.

## Thermo после T15 — 06.10.2026

- [x] Compact F102/F104, CRC восстановления ROM и F001/F004 fragmentation.
- [x] Терминальный NACK/DONE, адресный контекст и окно захвата Thermo.
- [x] Последовательные F103/F105, readback и очистка старых температур.
- [x] GET_ALL polling с пропуском занятых ticks и ожидаемыми каналами 0–3.
- [x] Offline-тесты Thermo и регрессия HC: 60 passed; offscreen-панель проверена.
- [ ] Реальная CAN-проверка Studio по B01–B04 и сервисным сценариям Thermo.
- [ ] Измерение фонового периода/возраста на CAN+1-Wire, нагрузка и ошибки.

Общие recovery-настройки Дирижёра не реализованы. core/transaction.py
не используется этим путём и не переделывался. Штатный Thermo/HC код не менялся.

## Стендовые уточнения — 06.10.2026

- [x] Пользователь подтвердил порядок кадров/итога Thermo на стенде (11:39:30).
- [x] Короткий совместный GET_ALL/F007: все отправленные команды завершены,
  четыре канала присутствуют, ошибки CAN/очередей по F007 нулевые.
- [ ] STUDIO-POLL-01: реализовать и проверить ограниченный отложенный опрос
  вместо пропуска совпавшего тика; сейчас GET_ALL иногда отправляется через 2 с.
- [x] TH-BENCH-01 снято с открытых замечаний по решению пользователя:
  не воспроизведено в повторных проверках и прогоне 10 мин 20 с.
  Причина исторического случая не установлена; расследование не запланировано.
- [ ] Завершить B01–B06 и остальные сценарии по плану Thermo; краткий прогон
  не заменяет 10 минут B06. Порядок вывода HC проверить на реальном исполнителе.

68 offline-тестов PASS. Изменение планировщика выше только запланировано.
Подробности и времена — WORK_REPORT.md и отчёт Thermo §33.42.

## Соответствие эмулятора Дирижёру — 06.10.2026

Уточняет STUDIO-POLL-01: отдельную очередь двух периодических запросов не вводим.
Источник поведения — текущий STM32H723_mother_board, не прежний bench-профиль.

- [x] Thermo cadence 2000 мс от DONE, проверка 100 мс, сохранение срока при
  блокировке; ошибка сохраняет время попытки. Отдельный ThermoPollSchedule.
- [x] Периодический F007 и произвольный период доступны только в Bench override.
- [x] 75 offline-тестов PASS, проверка констант против исходников Дирижёра.
- [ ] Повторить CAN-проверку нового опроса и блокировки сервисной командой.
- [ ] Согласовать модель остальных состояний и транзакций с H723: READY/safety,
  HostDirect/recipe, startup/recovery, ACK 50 мс и операция 1000 мс. Сейчас
  локальное окно захвата 2000 мс; полное соответствие НЕ подтверждено.
- [ ] Проверить исходные метки времени и разделение сырых CAN-событий/сводок;
  не представлять панель завершённых обменов как полный пассивный журнал шины.

TH-BENCH-01 снято с открытых замечаний; история сохранена в отчёте Thermo §33.44. Firmware и Release не изменены.
