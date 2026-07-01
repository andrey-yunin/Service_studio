# Service Studio Work Report

Дата: 2026-06-30, обновлено 2026-07-01

## 1. Выполнено

- Выполнен вход в контекст `service_studio`.
- Прочитаны текущие локальные документы проекта.
- Сверены ключевые документы общей экосистемы DDS-240:
  `dds240_global_config.h`, `DDS-240_ECOSYSTEM_STANDARD.md`,
  service infrastructure/specification и CAN application layer.
- Найдено основное расхождение: локальная документация и код Studio были
  основаны на старой модели `DeviceType == NodeID`.
- Зафиксирован актуальный принцип:
  `NodeID` определяет адрес на CAN, `DeviceType` определяет класс платы.
- Починен `main.py`: удален поврежденный хвост с `e:` и дублированным `main()`.
- Выполнена компиляционная проверка Python-модулей.
- Реализован первый GUI-инструмент Phase 1A: вкладка `CAN Workbench`.
- Добавлены слои `domain`, `application`, `infrastructure` для CAN adapter
  workflow.
- Добавлен безопасный helper `scripts/init_can.sh`; запуск из Studio идет через
  `pkexec`, без передачи sudo-пароля в Python/Qt.
- Добавлены чтение состояния SocketCAN, statistics/errors, baseline/delta,
  live monitor через `python-can`, DDS-240 frame decoder и экспорт markdown log.
- Исправлено переключение вкладок после добавления `CAN Workbench`: теперь UI
  выбирает вкладку по виджету, а не по жесткому индексу.
- Пользователь подтвердил headless smoke-test:

```text
QT_QPA_PLATFORM=offscreen timeout 3s python main.py
INFO:root:Analyzer Service Studio started.
This plugin does not support propagateSizeHints()
```

Qt warning для `offscreen` считается нефатальным.

## 2. Переписанная документация

Обновлены:

- `readme/SERVICE_TOOL_SPECIFICATION.md`
- `readme/SERVICE_INFRASTRUCTURE_CONCEPT.md`
- `readme/3_Application_Layer.md`

Созданы:

- `readme/IMPLEMENTATION_PLAN.md`
- `readme/WORK_REPORT.md`
- `NEXT_SESSION_PROMPT.md`
- `readme/README.md`

## 3. Ключевые выводы

Service Studio должна развиваться как инженерный инструмент DDS-240, а не как
операторская панель.

Принятая архитектурная рамка:

```text
Рабочие процессы:
1. Monitoring / Statistics
2. Service Diagnostics / Debug
3. Configuration / Commissioning

Топологии подключения:
1. CAN Passive Monitor / Statistics Collector
2. Bench Conductor Emulator
3. Analyzer Through Conductor

Общий слой:
Session Timeline -> Live Tables / Statistics / Graphs / Reports
```

`Monitoring / Statistics` объединяет пассивное прослушивание и статистику,
потому что это один read-only capture session. В этом режиме CAN-адаптер
работает как сборщик статистики и слушает шину без отправки команд. Live bus
monitor является источником событий, statistics/graphs/report являются
производными от общего timeline.

Базовые роли/модули:

- CAN Adapter Workbench;
- Conductor Emulator: `System Scan`;
- CAN protocol workbench;
- discovery/inventory;
- `F001/F004/F007` health baseline;
- smoke-test runner;
- доменные плагины поверх общего transaction engine;
- сервисный клиент собранного анализатора через Conductor policy.

## 4. Текущее техническое состояние

Проект запускается после установки зависимостей.

Текущий GUI baseline:

- первая вкладка: `CAN Workbench`;
- настройка `can0`, bitrate, restart-ms, loopback;
- вкладки `Setup preview` и `Default settings`;
- кнопка `Bring Up Link` вызывает `pkexec scripts/init_can.sh ...`;
- кнопка `Bring Down Link` вызывает `pkexec scripts/init_can.sh down can0`;
- `Refresh` показывает состояние интерфейса и statistics;
- `Set Baseline` / `Clear Baseline` показывают дельты ошибок;
- `Start Listen` / `Stop` читают CAN frames через `python-can`;
- таблица показывает structured decode: priority, message type, subtype,
  command code, label, group, error, src/dst/reserved, CAN ID, DLC, raw data;
- `TX` строки визуально выделены как начало блока наблюдения;
- `format issue` кадры подсвечены отдельно;
- фильтры: `RX`, `TX`, `Extended only`, `Format issue`, `Command only`;
- `Pause` останавливает дорисовку таблицы без потери кадров в log storage;
- `Autoscroll` управляет прокруткой live-таблицы;
- стандартное `Ctrl+C` копирует выделенные ячейки/строки как TSV;
- `Auto File Log` включен по умолчанию и дописывает историю в
  `can_bus_log_auto.md`;
- `Save Log` сохраняет markdown с session header или JSON, но неактивен при
  включенном `Auto File Log`;
- `Clear View` очищает только таблицу и двигает view marker, не удаляя события
  текущей сессии.

Остаются устаревшими:

- `core/protocol.py`;
- `core/transaction.py`;
- `core/discovery.py`;
- `simulator/executor_sim.py`;
- локальный `readme/can_protocol.h`;
- старый `readme/content`.

## 5. Риски

| Риск | Почему важно |
|:-----|:-------------|
| Не выбран source address для direct Bench Mode | Executor docs ориентированы на Conductor `0x10`, прототип использует Host `0x01` |
| Локальные копии протокола расходятся с global config | Можно снова получить старые magic keys, DeviceType и error codes |
| UI может уйти вперед ядра | Красивый экран без строгого transaction engine не даст промышленной пользы |
| Analyzer Mode может обойти H723 | Это нарушит safety/policy границы экосистемы |
| GUI может получить root-пароль | Недопустимо для промышленного сервисного инструмента; нужен `pkexec`/PolicyKit |

## 6. Проверки текущего шага

Выполнено:

```text
.venv/bin/python -m py_compile ...
git diff --check
QT_QPA_PLATFORM=offscreen timeout 3s .venv/bin/python main.py
QT_QPA_PLATFORM=offscreen ... CanWorkbenchView().refresh_adapter()
QT_QPA_PLATFORM=offscreen ... TX/style/filter/pause/copy/export smoke check
```

Результат:

- Python-компиляция без ошибок;
- whitespace check без ошибок;
- приложение стартует в offscreen-режиме;
- вкладка `CAN Workbench` создается и строит preview команд.
- markdown export содержит session header;
- JSON export содержит structured entries;
- фильтры, pause, copy row и подсветка `TX`/`format issue` проверены
  offscreen smoke-сценарием.

Не выполнено в sandbox:

- реальный `pkexec` setup адаптера;
- live listen физической CAN-шины.

Эти проверки требуют обычной desktop-сессии и подключенного CAN-адаптера.

Пользователь отдельно подтвердил физический запуск команды адаптера из GUI и
сохранение CAN log. Также подтверждены live listen без подключенных executor
устройств, structured decode `TX COMMAND`, стандартное копирование выделения
и `Pause View`: при
включенной паузе кадры накапливаются, а после снятия паузы отображаются в
таблице.

Получение executor sequence подтверждено на плате фотометра:
`ACK -> DATA -> DATA -> DATA -> DONE`.

Принято UI-решение для следующего процесса:

- следующий процесс: `Service Diagnostics / Debug`;
- первый элемент процесса находится во вкладке `Conductor Emulator`;
- кнопка действия называется `System Scan`;
- отправитель отображается как read-only `Conductor-compatible 0x10`;
- Studio эмулирует дирижера через CAN-адаптер на isolated executor bus;
- реальный H723 Conductor должен отсутствовать, быть отключен или находиться в
  согласованном silent/service-suspended state;
- действие не перебирает адреса, а отправляет один broadcast
  `F001 GET_DEVICE_INFO` на `dst=0x00`, `src=0x10`;
- ответы собираются в response window и группируются по фактическому
  `src NodeID`;
- диагностика конкретных исполнителей остается во вкладках участников:
  `Thermo`, `Step Motors`, `Fluidics`, `Photometer`;
- вкладка участника получает scan-индикатор `seen`, если исполнитель найден
  через `System Scan` и его можно сопоставить с доменной вкладкой.

Реализован UI-каркас этого решения:

- добавлена вкладка `Conductor Emulator`;
- добавлена подпись режима: Studio emulates Conductor over CAN adapter;
- добавлена кнопка `System Scan`;
- добавлены вкладки участников:
  `Thermo`, `Step Motors`, `Fluidics`, `Photometer`;
- у вкладок участников добавлены scan-индикаторы;
- `Base Info` и старый `Thermo Control` убраны из основной вкладочной зоны;
- дублирующая кнопка скана из левой панели убрана;
- левая панель является только inventory-summary;
- mock/virtual scan доступен только через явный `Mock mode`;
- без `Mock mode` нажатие `System Scan` выполняет реальный broadcast `F001`
  через SocketCAN, если adapter найден и link up;
- mock/virtual scan обновляет responders table и scan-индикаторы всех четырех
  участников только при включенном `Mock mode`.

Реализован code path реального broadcast:

- новый infrastructure port `SocketCanBroadcastPort` открывает SocketCAN,
  отправляет TX frame и слушает response window;
- новый application service `ConductorEmulatorService` формирует
  `F001 GET_DEVICE_INFO`, `dst=0x00`, `src=0x10`, `DLC=8`;
- ответы группируются по фактическому `src NodeID`;
- ACK/NACK/DATA/DONE кадры декодируются настолько, насколько возможно;
- TX/RX кадры scan пишутся в общий CAN bus log и отображаются в `CAN Workbench`;
- перед открытием socket проверяется, что adapter существует и link up.

После пользовательской проверки обнаружено аварийное закрытие окна при
`System Scan`. Исправлено:

- scan task теперь ловит неожиданные исключения и показывает
  `Last scan: scan could not complete ...` вместо закрытия GUI;
- повторное нажатие `System Scan` во время активного scan игнорируется;
- `SocketCanBroadcastPort` безопасно закрывает CAN socket даже при ошибке
  `send/recv/shutdown`;
- `ConductorEmulatorService` возвращает `ok=False` вместо проброса backend
  exception.
- Верхняя строка результата во вкладке `Conductor Emulator` называется
  `Last scan`; это не статус системы и не оценка Studio. Реальные статусы
  исполнителей отображаются только в responders table из полученных ответов.

После повторной пользовательской проверки обнаружен native segfault:
`can.interfaces.socketcan.socketcan:Created a socket` -> `Ошибка
сегментирования`. Исправлено: активный `System Scan` больше не использует
`python-can`; `SocketCanBroadcastPort` переведен на стандартный Linux
SocketCAN raw socket через `socket.AF_CAN`. `python-can` пока остается только
для пассивного `Start Listen`, который ранее работал.

После проверки `System Scan` при включенном `Start Listen` обнаружено
дублирование TX в окне прослушивания: scan path писал TX вручную, а passive
monitor видел тот же outgoing frame через SocketCAN loopback. Исправлено:
если passive monitor запущен, `System Scan` не пишет кадры вручную в bus log и
оставляет логирование monitor'у; если monitor выключен, scan пишет TX/RX сам.

Пользователь подтвердил финальную физическую проверку без подключенных
исполнителей:

```text
INFO:root:System scan: TX broadcast F001 dst=0x00 src=0x10 on can0, window=1000 ms
INFO:root:System scan complete: 0 responder(s).
```

В окне прослушивания отображается один TX `SRV_GET_DEVICE_INFO`:

```text
CAN ID=0x00001000
DLC=8
Data=01 F0 00 00 00 00 00 00
Src=0x10
Dst=0x00
```

Следующий физический шаг выполнен на плате фотометра. Подтвержден один
responder с `src NodeID=0x50`, `DeviceType=0x04 Photometer`, firmware `1.0`,
`channels=8`, terminal status `DONE`.

Дополнительно принято для будущей полной системы: активный верхний слой будет
`Host Emulator -> USB -> real H723 Conductor -> CAN -> Executors`, а
CAN-адаптер в этой структуре останется passive monitor/statistics collector.

## 7. Рекомендуемый следующий шаг

Согласованный первый этап Phase 1A доведен до первого GUI baseline.

Цель: заменить ручные терминальные операции:

```text
sudo ip link set can0 down
sudo ip link set can0 type can bitrate 1000000 restart-ms 100 loopback off
sudo ip link set can0 up
candump can0 / candump -x can0
ip -details -statistics link show can0
```

Принятая security policy:

```text
Studio -> pkexec -> scripts/init_can.sh -> ip link
```

Studio не видит и не хранит пароль. UI работает только через API application
service layer.

Дополнено в текущей сессии:

- helper `scripts/init_can.sh` получил allowlisted action `down`;
- application service получил `shutdown_adapter()`;
- UI получил кнопку `Bring Down Link`;
- `Setup preview` перенесен во вкладочный блок рядом с `Default settings`;
- `Default settings` показывает baseline DDS-240 adapter profile:
  `can0`, `1000000`, `restart-ms=100`, `loopback=off`.

Следующий шаг: закрыть оставшийся inventory gap без fallback по `NodeID`, затем
вынести разбор ACK/DATA/DONE в общий transaction layer под реальные ответы
платы.

## 8. Обновление 2026-07-01

Принята и реализована модель session logging:

- сессия log начинается при запуске Studio;
- `Auto File Log` включен по умолчанию и пишет append-only файл
  `can_bus_log_auto.md`;
- при включенном `Auto File Log` ручная кнопка `Save Log` неактивна;
- `Clear View` очищает только таблицу, двигает marker отображения и пишет
  checkpoint в auto-log;
- active `System Scan` пишет TX/RX в session log и auto-file даже без
  включенного passive `Start Listen`;
- при включении `Start Listen` CAN Workbench подтягивает видимые записи текущей
  сессии после последнего `Clear View`.

Физически подтвержден F001 scan с фотометром:

```text
TX F001 SRV_GET_DEVICE_INFO broadcast src=0x10 dst=0x00
RX ACK  src=0x50 dst=0x10 cmd=0xF001
RX DATA src=0x50 data=02 00 04 01 00 08 0C 22
RX DATA src=0x50 data=02 01 07 14 52 16 30 30
RX DATA src=0x50 data=02 82 30 30 30 32 00 00
RX DONE src=0x50 dst=0x10 cmd=0xF001
```

Текущий decode:

```text
NodeID=0x50
DeviceType=0x04 Photometer
Firmware=1.0
Channels=8
Status=DONE
```

Оставшийся ближайший техдолг перед расширением команд:

- убрать fallback выбора вкладки участника по `NodeID`, если `DeviceType` не
  пришел из ответа;
- унифицировать placeholder для неизвестных identity/status полей;
- оставить нераспознанные платы только в responders table до появления
  надежного `DeviceType`;
- после этого перейти к общему transaction/service layer для `F001`, `F004`,
  `F007` и будущего batch command runner.
