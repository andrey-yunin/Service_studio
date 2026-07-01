# Next Session Prompt: Service Studio DDS-240

Дата контрольной точки: 2026-07-01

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

Будущий слой полной системы:

```text
Service Studio Host Emulator -> USB -> real H723 Conductor -> CAN -> Executors
CAN adapter listens only for correlation/statistics
```

## Текущий GUI Baseline

Вкладки:

```text
CAN Workbench
Conductor Emulator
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
- `Auto File Log` включен по умолчанию и пишет append-only
  `can_bus_log_auto.md`;
- при включенном `Auto File Log` кнопка `Save Log` неактивна;
- `Clear View` двигает marker отображения и пишет checkpoint в auto-log;
- structured DDS-240 decode;
- filters, `Pause View`, `Autoscroll`, стандартное копирование выделения
  через `Ctrl+C`, markdown/JSON export для ручного сохранения.

`Conductor Emulator`:

- `System Scan`;
- read-only sender: `Conductor-compatible 0x10`;
- response window default `1000 ms`;
- `Mock mode` для UI simulation;
- real scan без `Mock mode`: broadcast `F001 GET_DEVICE_INFO`,
  `dst=0x00`, `src=0x10`, `DLC=8`;
- верхняя строка называется `Last scan`, это не статус системы;
- responders table показывает фактические ответы исполнителей.
- real scan требует готового CAN adapter: interface exists, link up, не
  BUS-OFF, bitrate совпадает если читается из SocketCAN.
- TX/RX активного scan пишутся в session log и auto-file даже если
  `Start Listen` выключен. При последующем `Start Listen` таблица подтягивает
  видимые записи текущей сессии после последнего `Clear View`.
- вкладки участников показывают `Scan: seen/not seen`; `NodeID`,
  `DeviceType`, `Firmware` должны появляться только из ответа scan.

## Подтверждено Пользователем

Adapter setup/listen:

- `Bring Up Link` выполняется через GUI;
- CAN log сохраняется, `Auto File Log` включается при старте Studio;
- `Pause View` не теряет кадры: при снятии паузы накопленные кадры появляются;
- стандартное копирование выделения в таблице работает через `Ctrl+C`;
- bus statistics без подключенных устройств показывают нули.

Real `System Scan` без подключенных исполнителей:

```text
INFO:root:System scan: TX broadcast F001 dst=0x00 src=0x10 on can0, window=1000 ms
INFO:root:System scan complete: 0 responder(s).
```

В окне прослушивания подтвержден один TX:

```text
Time=...; Dir=TX; Prio=0; Msg Type=COMMAND;
Cmd=0xF001; Cmd Label=SRV_GET_DEVICE_INFO;
Src=0x10; Dst=0x00; CAN ID=0x00001000; DLC=8;
Data=01 F0 00 00 00 00 00 00
```

Исправлено по ходу тестов:

- native segfault при активном `System Scan` через `python-can`;
- active broadcast переведен на Linux raw socket `socket.AF_CAN`;
- `python-can` оставлен только для passive `Start Listen`;
- дублирование TX при включенном `Start Listen`;
- теперь при passive monitor scan не дублирует TX в bus log;
- активный scan без `Start Listen` пишет TX/RX в session log и auto-file;
- `Start Listen` подтягивает текущую видимую историю сессии в таблицу;
- `Auto File Log` стал append-only историей запусков, а не файлом только
  текущего запуска.

Real `System Scan` с подключенной платой фотометра подтвержден пользователем.

Фактическая последовательность:

```text
TX F001 SRV_GET_DEVICE_INFO broadcast src=0x10 dst=0x00
RX ACK  src=0x50 dst=0x10 cmd=0xF001
RX DATA src=0x50 data=02 00 04 01 00 08 0C 22
RX DATA src=0x50 data=02 01 07 14 52 16 30 30
RX DATA src=0x50 data=02 82 30 30 30 32 00 00
RX DONE src=0x50 dst=0x10 cmd=0xF001
```

Текущая расшифровка F001:

```text
NodeID:     0x50
DeviceType: 0x04 Photometer
Firmware:   1.0
Channels:   8
Status:     DONE
```

## Следующая Практическая Задача

Сначала закрыть оставшийся inventory gap, затем переходить к transaction layer.

Ближайший cleanup перед расширением команд:

- убрать fallback выбора вкладки участника по `NodeID`, если `DeviceType` не
  пришел из ответа;
- унифицировать placeholder для нераспознанных identity-полей;
- оставить нераспознанную плату в responders table, не назначая ее доменной
  вкладке без `DeviceType`;
- проверить, что во вкладках участников нет hardcoded status/identity.

Дальше основной технический слой:

- вынести текущий scan exchange в общий transaction/service layer;
- formalize lifecycle `ACK -> DATA... -> DONE/NACK`;
- добавить service client для `F001 GET_DEVICE_INFO`, `F004 GET_UID`,
  `F007 GET_STATUS`;
- после этого проектировать batch command session runner: выбранные команды
  выполняются в одной сессии, все кадры и результаты уходят в session log.

Базовый сценарий проверки после cleanup:

```text
1. Подключить одну executor-плату к isolated executor CAN bus.
2. CAN Workbench -> Bring Up Link.
3. Auto File Log остается включенным.
4. Conductor Emulator -> Mock mode OFF.
5. Conductor Emulator -> System Scan.
6. CAN Workbench -> Start Listen.
7. Проверить, что таблица подтянула текущую историю после последнего
   `Clear View`, а файл auto-log содержит session marker и exchange.
```

Ожидаемо:

- приложение не падает;
- в CAN log один TX `F001` от `src=0x10` к `dst=0x00`;
- executor отвечает ACK/DATA/DONE или NACK;
- ответы группируются по фактическому `src NodeID`;
- responders table заполняется;
- соответствующая вкладка участника обновляется только если из ответа получен
  распознанный `DeviceType`;
- `Last scan` показывает количество responders, не оценивая состояние системы.

## Hard Rules

- `dds240_global_config.h` - источник истины для CAN constants.
- Не считать `NodeID` равным `DeviceType`.
- Не выбирать доменную вкладку по `NodeID`, если `DeviceType` не декодирован.
- Executor bus: 29-bit Extended ID, strict `DLC=8`, zero padding.
- Lifecycle: `ACK -> DATA... -> DONE` или `ACK -> NACK`.
- `DONE` терминальный; `DATA` после `DONE/NACK` stale.
- `F020/F021` только roadmap/read-only, не baseline.
- Status/identity в Studio не хардкодятся: только protocol response или
  placeholder.
- Bench Conductor Emulator допустим только если реальный H723 Conductor
  отсутствует, отключен или silent/service-suspended.
- Если H723 активен на executor-шине, CAN adapter работает как passive monitor.

## Проверочные Команды

```bash
python -m py_compile $(find . -path './.venv' -prune -o -name '*.py' -print)
git diff --check
QT_QPA_PLATFORM=offscreen timeout 3s python main.py
git status --short --untracked-files=all
```

`This plugin does not support propagateSizeHints()` в offscreen smoke-test не
считать ошибкой.

## Коммит

Текст коммита уже подготовлен по запросу пользователя, но коммит не выполнять
без отдельной команды пользователя.
