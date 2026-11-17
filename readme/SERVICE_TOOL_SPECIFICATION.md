# Analyzer Service Studio: Product Specification

Дата baseline: 2026-06-30

## 1. Назначение

Analyzer Service Studio - инженерный инструмент DDS-240 для ввода в работу,
проверки, настройки и диагностики executor-плат и собранного анализатора.

Основная работа Studio — читать фактические команды и ответы в CAN-шине,
представлять их инженеру в удобном, читаемом виде и отправлять команды
строго в согласованном формате экосистемы. Отображение расшифровывает
полученные данные с учётом контекста обмена. Последовательность состояний
сохраняется вместе со временем приёма; одинаковые повторные состояния
остаются отдельными записями. Просмотр и переключение представлений сами
по себе не должны создавать CAN-трафик.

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
| `0xF001 GET_DEVICE_INFO` | DeviceType, FW, channel count, полный UID |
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

Поддерживаемые семейства исполнителей. Диапазон включает 16 экземпляров;
фактический NodeID определяется обнаружением, а не подстановкой базового адреса.

| Role | Диапазон NodeID | DeviceType | Каналы/ресурсы |
|:-----|:---------------|:-----------|:--------------|
| Step Motors / Motion | `0x20–0x2F` | `0x01` | 8 |
| Fluidics | `0x30–0x3F` | `0x03` | 16 |
| Thermo | `0x40–0x4F` | `0x02` | 8 |
| Photometer | `0x50–0x5F` | `0x04` | 8 |
| Scanner | `0x60–0x6F` | `0x05` | 1 |
| LLD | `0x70–0x7F` | `0x06` | 1 |
| Heater/Cooler | `0x80–0x8F` | `0x07` | 4 |
| Sensors | `0x90–0x9F` | `0x08` | 20 |

Общий реестр `domain/executor_profiles.py` сверяется с глобальным конфигом.
Sequential Poll охватывает 128 адресов `0x20–0x9F`. Только полный валидный
F001 с UID и адресом своего семейства подтверждает участника и допускает его
в фоновый опрос. Один ACK, частичный или некорректный ответ сохраняются как
диагностика и не подтверждают online.

F001/F004/F005 обновляют identity, UID и адрес через общий обработчик для всех
восьми типов. Успешные подтверждённые F002/F006 удаляют прежнюю запись inventory
и фонового клиента; повторный Scan подтверждает плату заново. Ошибка или
отсутствие DONE не считаются успешным reset. Смена NodeID либо UID очищает
прежние показания и статистику. Эти последствия едины для всех вкладок.

Согласование отсутствующих в сети Motion, Photometer, Scanner, LLD и HC
проверено локально; аппаратная приёмка остаётся отдельным шагом. Известные
несовместимости сервисного DONE LLD и описания barcode Scanner перечислены
в [ADR-008](ARCHITECTURE_DECISIONS.md#adr-008-согласование-остальных-вкладок-исполнителей)
и [отчёте](WORK_REPORT.md); ошибки не маскируются исключениями валидатора.

### 6.4. Health и Diagnostics

Реализованный шаг 21.10.2026: общий фоновый F007 включается во вкладке
Conductor Emulator. Клиенты из inventory всех типов плат, целевой период
10 с на клиента, разнесение 10/N с, ожидание terminal/таймаута и откладывание
при занятом локальном транспорте. 10 с — стартовый PROPOSED профиль стандарта,
не новый утверждённый норматив. UI показывает результаты и метрики каждого
клиента; частичный ответ не обновляет последний успешный контроль. Stop
запрещает новые запросы, уже отправленный завершается. Автоматическое
восстановление и контроль обязательного манифеста остаются вне этого шага.
Подробности — [ARCHITECTURE §8.1](ARCHITECTURE.md#81-общий-фоновый-f007), ADR-007.

`F007 GET_STATUS` является текущим обязательным health baseline. Студия должна
уметь показывать значения и дельты метрик:

```text
0x0001..0x0012 common executor/CAN health metrics
```

Текущая реализация общая для всех исполнителей: `domain/can_status.py`.
`METRICS` — единственный справочник Studio (ID, символ из глобального
CAN-конфига, название, обязательность). При изменении перечня редактируется
этот справочник в соответствии с `dds240_global_config.h`; вкладки менять
не требуется. Соответствие обязательного набора глобальному конфигу проверяет
`tests/test_can_status.py`.

`CanStatusTransaction` / `parse_can_status_exchange` проверяют адреса,
ACK → DATA → DONE, DLC, sequence, повторы и наличие обязательных ID.
Число DATA не фиксировано: ответ читается до DONE; дополнительные неизвестные
ID сохраняются и показываются числом `0xNNNN`. Пропуски не заполняются нулями.
Каждый запрос хранит собственные значения; общий справочник неизменяемый.

Все вкладки используют `ParticipantView.apply_can_status(node, result)`:
таблица заменяется целиком после успешного ответа соответствующего узла.
При ошибке/неполном ответе таблица нового снимка пуста, причина видна над ней;
старые значения не дополняют следующий ответ. При смене NodeID или UID
прежний снимок очищается. Пассивные DATA без контекста завершённого запроса
не интерпретируются по предположению о последней команде. Raw CAN-журнал
сохраняет фактические кадры. Дельты в этом изменении не реализуются.

Общие сервисы F001–F007 описаны в реестре `SERVICES` в
`domain/common_services.py`: `ServiceTransaction` и `parse_service_exchange`
проверяют ответы одинаково для всех исполнителей. Доменные адаптеры передают
сюда общие команды; специфичными остаются тип/число каналов в F001 и
документированные доменные контракты. Последствия общих сервисных операций
для inventory, фонового клиента и UI также общие. F007 использует общий
`CanStatusTransaction`, а не отдельный разбор байтов.

Все пульты используют `views/executor_log.py`: адресный фильтр → контекст
`ServiceTransaction` → единый текст кадра. DATA сохраняет hex payload;
для подтверждённого контекста F007 добавляются ID, название и uint32-значение.
Для UID показывается индекс фактически принятого фрагмента; собранный UID
появляется в итоговой строке только после полного корректного ответа.
DONE показывает `selector` (первый байт после command), а не код результата.
ACK/NACK/запрос также показывают исходные байты. Время кадров берётся из
capture timestamp; ACK/DONE latency рассчитывается относительно записанного TX.

`REQUEST` означает намерение отправить команду; `TX` — фактически записанный
кадр запроса; `CHECK` — итог проверки принятого обмена. Итог выводится после
кадров, без сортировки или достраивания последовательности. Общие сервисы
поступают в пульт из активного capture; `PassiveServiceFilter` исключает там
только повторные копии зарегистрированных обменов Studio из Listen, включая
отложенную доставку после CHECK. Исходный CAN Workbench не фильтруется.
Внешние обмены, не принадлежащие Studio, этим фильтром не поглощаются.

Расширение: добавить общий контракт в `SERVICES` (sequence и функцию разбора
payload), его имя в общем CAN-декодере и при необходимости кнопку в общем
списке `SERVICE_COMMANDS`. Адресные исключения и новые if/ветки форматирования
во вкладках не нужны. Нестандартный новый контракт требует соответствующего
парсера и тестов; форматтер использует общий результат. Частоты/режимы опроса,
в том числе фоновый GET_ALL Thermo, этот слой не задаёт и не меняет.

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

### 6.6. Sensors: состояния механизмов

Во вкладке Sensors выбирается логический ресурс платы: дозатор, миксер,
ротор образцов/реагентов или реакционный ротор. Каталог назначений входов
общий для отображения; resource ID определяется global config. Выбор
ресурса не отправляет команд. Управление чтением/поиском находится
в Conductor Emulator → Test.

Таблица содержит хронологический журнал фактически полученных снимков
READ/SEARCH из обменов Conductor Emulator: номер, время приёма Studio,
сырые GPIO, расшифровку XS5/XS6, полученный START/found и источник.
Каждый снимок добавляет строку, включая повтор того же состояния;
ACK/DONE и повторная обработка захвата строк не добавляют. Новое чтение
и переключение ресурса сохраняют историю. Подсветка отмечает последнюю
полученную запись. Время берётся из timestamp CAN-кадра; неизвестное время
остаётся «—». Это время приёма, а не время изменения входа на MCU.
Справочные комбинации не добавляются как измерения. Для дозатора
00 означает оба открыты, 01 — перекрыт XS5, 10 — XS6, 11 — оба;
START/found отображается из пакета.
Данные разных ресурсов не смешиваются; неизвестное состояние остаётся
placeholder. Журнал живёт в памяти представления; смена идентичности,
reset и успешная установка маски очищают его вместе с текущими показаниями.
Другие ресурсы показывают назначенные входы и доступность функции:
чтение не реализовано; условие START не назначается по аналогии с дозатором.
Внутренний журнал EXTI этим интерфейсом не запрашивается и не отображается.

### 6.7. Motion: пульт текущей рефакторинговой прошивки

Conductor Emulator → Motion Test адресует motor_id0..7 через меню
«Выход1 — motor_id0» … «Выход8 — motor_id7». Это номера таблицы firmware;
соответствие надписям физических разъёмов проверяется отдельно по схеме.
Пульт использует domain.motion как единый упаковщик доменных запросов.

| Команда | Ввод инженера | CAN payload для текущей firmware |
|:--|:--|:--|
| 0101 ROTATE | Число STEP0..2147483647, направление +/−, скорость4..1020 STEP/с кратно4 | CMD LE, motor_id, steps int32 LE в3..6, speed/4 в7 |
| 0102 HOME (не поддерживается) | Не отправляется из пульта | Текущая прошивка: NACK INVALID_PARAM; кодирование сохранено только для protocol test |
| 0103 Непрерывно | Скорость100..20000 STEP/с кратно100 | CMD LE, motor_id, speed/100 в3, остальные байты0 |
| 0104 STOP | Только выбранный motor_id | CMD LE, motor_id, пять нулевых байтов |

0102 HOME текущая прошивка отклоняет ответом NACK INVALID_PARAM: программный
ноль не поддерживается, кнопка в пульте отключена и оставлена только для
protocol test. Выбор направления применяется к ROTATE; 0103 берёт
текущее направление оси из firmware и не содержит собственного DIR-поля.
Несовместимые скорость/диапазон/NodeID/ID не округляются и не усекаются,
запрос не отправляется. 0103 со speed=0 прошивка отклоняет NACK
INVALID_PARAM; пульт не позволяет ввести 0. INT32_MIN исключён из-за знакового отрицания
в текущем dispatcher. STOP независим от чисел в полях остальных команд.

Дополнительная скорость ROTATE проходит от пульта к контроллеру и сервису
отдельным параметром; общий сервисный путь F001..F007 сохраняется.
ACK означает приём; DONE ROTATE — завершение, DONE continuous — запуск
режима. Отсутствие DONE не превращается в успех. После короткого capture
поздние ответы видны через Listen; при выключенном Listen это явно сообщается.
Отправка из Mock не выполняется, ошибок транспорта пульт не объявляет успехом.
Меню не добавляет автоматических повторов, STOP по таймеру или CAN-опроса.

Это совместимость Studio с текущим wire-контрактом. Проблемы TIM1 completion,
драйверов и аппаратной подпитки исправляются в своих блоках Motion;
изменение пульта их не устраняет и аппаратную приёмку не заменяет.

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

## 26.10.2026 — MOTION_TMC: диагностика запуска motor_id 0 через Studio

Реализован согласованный optional engineering contract: F020 объявляет D103,
schema v1, READ_ONLY|INDEXED|EXPERIMENTAL; F021 читает индекс 0. Возвращаются
12 записей с последовательностью 00..0A/8B и DONE selector=0. Схема полей
зафиксирована в dds240_global_config.h. F007 сохраняет прежние 18 метрик.

Это сохранённый RAM-снимок настройки после reset: state, ready, stage,
hal_status, valid_mask, IOIN/GCONF/CHOPCONF/IFCNT/GSTAT/DRV_STATUS.
Запрос не обращается к UART, не переписывает регистры, не снимает блокировку
и не запускает движение. Неуспешно прочитанные регистры помечаются как
невалидные; Studio показывает «нет данных», не трактуя нули RAM как измерения.
Индексы 1..7/ALL не реализованы и получают NACK INVALID_DEVICE_ID.

В Conductor Emulator → Motion Test добавлена кнопка
«Прочитать диагностику TMC / UART»: F020 → проверка D103/schema/flags → F021.
Используются общий транспорт, журнал и service transaction parser; работают
с включённым и выключенным Listen. Потерянные DATA, неверная последовательность,
отсутствие EOT/ACK/DONE, NACK и неподдерживаемая схема не становятся успехом.
В панели видны этап/статус ошибки и валидные регистры; reset инвалидирует снимок.

Проверено офлайн: Debug build PASS (text51024/data256/bss14624), C-тесты UART,
snapshot и production diagnostics handler PASS; кадры C-обработчика приняты
парсером Studio. Полная регрессия Studio: 510 PASS. Это CODE/BUILD/OFFLINE;
новая версия не прошивалась ассистентом, реальный F020/F021 BENCH pending.

Ранее пользователь сообщил об устранении подпитки; вращение пока не подтверждено.
Запуск 0x0103 motor0 в16:43:40 дал ACK→NACK0003. В текущей bench-прошивке
это может означать неподтверждённую UART-настройку; диагноз по stage ещё не получен.
Следующий опыт: прошить новый ELF, перезапустить Studio, выбрать motor_id0,
нажать кнопку диагностики и сохранить фактический результат.


## 2026-10-27 — UART bytes through CAN (D106 v1)

Added read-only `CAN_DIAG_BLOCK_MOTION_UART_TRACE=0xD106`, schema 1, flags 0x83.
F020 advertises D103 and D106; D103 v1 remains unchanged. F021 D106 currently
supports only motor_id 0 / USART1. Each block has 12 DATA records, sequences
00..0A,8B followed by DONE. Each record is item_id u16 + value u32, little endian.
Each response fits the existing 16-entry TX queue in isolation; Studio rejects
missing/out-of-order fragments rather than publishing partial data.

D106 item definitions:

| ID | Value |
|---|---|
| 1 | Completed exchange sequence; 0 = no completed exchange |
| 2 | byte0 slave address, byte1 register (without write bit), byte2 write flag 0/1, byte3 zero |
| 3 | bytes: RX arm HAL status, TX HAL status, operation HAL status, valid reply offset; FF = not attempted/not found |
| 4 | byte0 TX requested length, byte1 RX captured length, upper bytes zero |
| 5 | Elapsed milliseconds including TX and receive wait |
| 6 | HAL UART ErrorCode captured before abort |
| 7,8 | TX requested bytes 0..7, packed in wire order from least significant byte |
| 9,10,11 | RX captured bytes 0..11, same packing |
| 12 | Reserved, zero |

The trace records the last completed low-level read/write, not a continuous log.
During configuration a read can return the preceding completed exchange. Invalid
and partial replies, including echo-only responses, remain visible. RX count is
captured before HAL_UART_AbortReceive clears it. IRQ is masked during final capture
and publication; diagnostics only copies RAM and never initiates UART traffic.
Writes capture TX only (RX arm FF); verified writes subsequently read IFCNT, which
becomes the last exchange. TX bytes are the requested HAL buffer, not proof of bytes
on the physical pin; HAL_OK confirms completion from the MCU peripheral viewpoint.

Studio automatically fetches D106 after D103 when advertised with supported schema.
It displays TX, RX, separate RX-arm/TX/operation statuses, errors and valid-response
offset; older firmware still shows D103 with a missing-trace notice.

Validation: host C UART model covers valid replies with/without echo, echo-only,
silence, malformed replies, TX timeout and RX-arm failure; production dispatcher
encoder is exercised on host. Firmware builds; offline Studio tests cover discovery,
sequential block reads, byte decoding and malformed records. Hardware verification
requires flashing the new image and restarting Studio; no bench success is claimed.
