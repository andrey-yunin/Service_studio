# Next Session Prompt: Service Studio DDS-240

Дата контрольной точки: 2026-06-30

## Правила Работы

- Сначала обсуждение задачи, границ и архитектурных договоренностей.
- Код менять только после явного согласования пользователя.
- Если нужны правки, сначала назвать файлы, цель изменения и ожидаемый эффект.
- Файл быстрого входа обновляется только в конце всей рабочей сессии.
- Studio не принимает решений за систему: UI показывает raw/decoded CAN data,
  результаты команд и статусы, пришедшие из ответов исполнителей.
- Не называть отсутствие ответа статусом системы. Для результата скана
  используется нейтральная строка `Last scan: ...`.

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
- structured DDS-240 decode;
- filters, `Pause View`, `Autoscroll`, `Copy Row`, markdown/JSON export.

`Conductor Emulator`:

- `System Scan`;
- read-only sender: `Conductor-compatible 0x10`;
- response window default `1000 ms`;
- `Mock mode` для UI simulation;
- real scan без `Mock mode`: broadcast `F001 GET_DEVICE_INFO`,
  `dst=0x00`, `src=0x10`, `DLC=8`;
- верхняя строка называется `Last scan`, это не статус системы;
- responders table показывает фактические ответы исполнителей.

## Подтверждено Пользователем

Adapter setup/listen:

- `Bring Up Link` выполняется через GUI;
- CAN log сохраняется;
- `Pause View` не теряет кадры: при снятии паузы накопленные кадры появляются;
- `Copy Row` работает;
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
- теперь при active monitor scan не пишет кадры вручную в bus log.

## Следующая Практическая Задача

Тестировать `System Scan` с работающим executor.

Стартовый сценарий:

```text
1. Подключить одну executor-плату к isolated executor CAN bus.
2. CAN Workbench -> Bring Up Link.
3. CAN Workbench -> Start Listen.
4. Conductor Emulator -> Mock mode OFF.
5. Conductor Emulator -> System Scan.
```

Ожидаемо:

- приложение не падает;
- в CAN log один TX `F001` от `src=0x10` к `dst=0x00`;
- executor отвечает ACK/DATA/DONE или NACK;
- ответы группируются по фактическому `src NodeID`;
- responders table заполняется;
- соответствующая вкладка участника получает online-индикатор;
- `Last scan` показывает количество responders, не оценивая состояние системы.

Если ответ пришел, следующий шаг обсуждать до кода:

- как именно executor кодирует `GET_DEVICE_INFO` DATA;
- какие поля можно надежно расшифровать сейчас;
- что переносить в transaction layer;
- когда добавлять `F004 GET_UID` и `F007 GET_STATUS`.

## Hard Rules

- `dds240_global_config.h` - источник истины для CAN constants.
- Не считать `NodeID` равным `DeviceType`.
- Executor bus: 29-bit Extended ID, strict `DLC=8`, zero padding.
- Lifecycle: `ACK -> DATA... -> DONE` или `ACK -> NACK`.
- `DONE` терминальный; `DATA` после `DONE/NACK` stale.
- `F020/F021` только roadmap/read-only, не baseline.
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

Пользователь отдельно попросит подготовить текст коммита после завтрашнего
теста с работающим исполнителем. До этого коммит не готовить без запроса.
