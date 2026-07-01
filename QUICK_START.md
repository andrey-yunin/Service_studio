# Service Studio Quick Start

Дата обновления: 2026-07-01

## 1. Назначение проекта

`service_studio` - инженерный инструмент DDS-240 для ввода, проверки,
настройки и диагностики executor-плат и собранного анализатора.

Это не операторское приложение и не замена H723 Conductor.

## 2. Location

```bash
cd /home/andrey/STM32CubeIDE/workspace_1.19.0/service_studio
```

## 3. Environment

```bash
source .venv/bin/activate
python -m pip install -r requirements.txt
```

Быстрая проверка зависимостей:

```bash
python - <<'PY'
import PySide6
import can
import qasync
import construct
print("deps ok")
PY
```

## 4. Run

Обычный запуск:

```bash
python main.py
```

Headless smoke-test:

```bash
QT_QPA_PLATFORM=offscreen timeout 3s python main.py
```

Ожидаемый успешный старт:

```text
INFO:root:Analyzer Service Studio started.
```

Предупреждение Qt offscreen plugin:

```text
This plugin does not support propagateSizeHints()
```

не считать ошибкой.

## 5. Verification

```bash
python -m py_compile $(find . -path './.venv' -prune -o -name '*.py' -print)
git diff --check
git status --short --untracked-files=all
```

Минимальная физическая проверка CAN-адаптера:

```text
CAN Workbench -> Bring Up Link
Auto File Log остается включенным
Conductor Emulator -> Mock mode OFF
Conductor Emulator -> System Scan
CAN Workbench -> Start Listen
```

Без подключенных исполнителей ожидается:

```text
Last scan: no responders
TX SRV_GET_DEVICE_INFO
CAN ID=0x00001000
Data=01 F0 00 00 00 00 00 00
```

С подключенной платой фотометра подтверждено:

```text
ACK -> DATA -> DATA -> DATA -> DONE
NodeID=0x50
DeviceType=0x04 Photometer
Firmware=1.0
Channels=8
```

`Start Listen` можно включить после scan: таблица подтянет видимые записи
текущей сессии из памяти. Полная история запусков дописывается в
`can_bus_log_auto.md`, если `Auto File Log` включен.

## 6. Documentation Entry Points

Читать в таком порядке:

```text
NEXT_SESSION_PROMPT.md
readme/README.md
readme/SERVICE_TOOL_SPECIFICATION.md
readme/SERVICE_INFRASTRUCTURE_CONCEPT.md
readme/IMPLEMENTATION_PLAN.md
readme/WORK_REPORT.md
```

Общий источник истины протокола:

```text
../DDS-240_readme/DDS-240_eko_system/dds240_global_config.h
../DDS-240_readme/DDS-240_eko_system/DDS-240_ECOSYSTEM_STANDARD.md
```

## 7. Current Baseline

- `main.py` починен после старого `SyntaxError`.
- GUI стартует после установки зависимостей.
- Документация переписана под текущую экосистему DDS-240.
- `CAN Workbench` умеет поднимать/опускать SocketCAN link, слушать шину,
  показывать statistics/errors, декодировать DDS-240 frames и сохранять log.
- `Auto File Log` включен по умолчанию, пишет append-only
  `can_bus_log_auto.md`; `Save Log` неактивен, пока включен auto-file.
- `Clear View` очищает только таблицу и ставит checkpoint, не удаляя историю
  текущей сессии.
- `Conductor Emulator` умеет выполнять реальный `System Scan`: broadcast
  `F001 GET_DEVICE_INFO`, `dst=0x00`, `src=0x10`, `DLC=8`.
- Активный `System Scan` использует Linux `socket.AF_CAN`, а не `python-can`,
  чтобы избежать native segfault на активной отправке.
- Без подключенных исполнителей физически подтвержден результат
  `0 responder(s)`.
- С фотометром физически подтвержден `F001` exchange
  `ACK -> DATA -> DATA -> DATA -> DONE`.
- Следующий технический этап: закрыть inventory gap без `NodeID` fallback,
  затем вынести F001/F004/F007 в общий transaction/service layer.

## 8. Git Notes

Service Studio является отдельным git-репозиторием.

Перед коммитом:

```bash
git status --short --untracked-files=all
git diff --check
```

`.venv/` не коммитить.
