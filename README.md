# DDS-240 Service Studio

Engineering desktop tool for DDS-240 service, bring-up, CAN-bus inspection, and executor-board diagnostics.

Service Studio is not an operator application and it is not a replacement for the STM32H723 Conductor. Its current role is to help engineers configure the CAN adapter, inspect DDS-240 traffic, run controlled bench discovery, and keep reproducible session logs while developing and validating DDS-240 executor boards.

## Current Scope

- PySide6 desktop application for Linux engineering workstations.
- SocketCAN adapter setup for the DDS-240 executor bus.
- Passive CAN monitor with DDS-240 frame decoding.
- CAN statistics and error-state inspection.
- Append-only automatic session logging.
- Bench Conductor Emulator mode for controlled `F001 SRV_GET_DEVICE_INFO` discovery.
- Scan-derived participant inventory for Motion, Thermo, Fluidics, and Photometer boards.
- Mock scan mode for UI and workflow checks without hardware.

## What It Is Not

- Not production analyzer control software.
- Not a safety-policy owner for the analyzer.
- Not a bypass around the real H723 Conductor for hazardous operations.
- Not a source of truth for DDS-240 protocol constants.

Protocol constants and ecosystem rules are owned by the shared DDS-240 documentation and firmware headers. Service Studio should display protocol-derived facts; unknown inventory/status fields should stay unknown instead of being guessed locally.

## Requirements

Runtime:

- Python 3.10+
- Linux with SocketCAN support
- A CAN adapter exposed as `can0` or another `canN` interface
- `iproute2` for CAN link setup
- Optional: `pkexec` for privileged adapter setup from the GUI

Python packages are listed in `requirements.txt`:

```bash
PySide6
python-can
qasync
construct
```

Development tools are also listed there:

```bash
black
mypy
ruff
pytest
```

## Quick Start

Create and activate a virtual environment:

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
```

Run the application:

```bash
python main.py
```

Headless smoke test:

```bash
QT_QPA_PLATFORM=offscreen timeout 3s python main.py
```

Expected startup log:

```text
INFO:root:Analyzer Service Studio started.
```

The Qt offscreen warning below is expected during headless smoke tests and is not treated as a failure:

```text
This plugin does not support propagateSizeHints()
```

## CAN Adapter Setup

The DDS-240 executor bus baseline is:

- bitrate: `1_000_000`
- restart-ms: `100`
- loopback: `off`
- extended CAN identifiers
- strict `DLC=8` on Conductor-to-Executor traffic

Manual setup example:

```bash
sudo ./scripts/init_can.sh setup can0 1000000 100 off
```

Bring the link down:

```bash
sudo ./scripts/init_can.sh down can0
```

The GUI exposes the same workflow from `CAN Workbench -> Bring Up Link` when privileged setup is available.

## Basic Hardware Check

With no executor connected:

1. Open `CAN Workbench`.
2. Select the interface, usually `can0`.
3. Use `Bring Up Link`.
4. Open `Conductor Emulator`.
5. Disable `Mock mode`.
6. Run `System Scan`.

Expected result:

```text
Last scan: no responders
```

The session log should contain one broadcast request:

```text
TX SRV_GET_DEVICE_INFO
CAN ID=0x00001000
Data=01 F0 00 00 00 00 00 00
```

With an executor connected, a normal discovery exchange is:

```text
ACK -> DATA -> DATA -> DATA -> DONE
```

Participant tabs are updated only from scan-derived protocol data.

## Logging Model

Service Studio starts a session when the application starts.

- `Auto File Log` is enabled by default.
- The automatic log is append-only and stored in `can_bus_log_auto.md`.
- `Save Log` is disabled while auto-file logging is enabled.
- `Clear View` clears only the visible table and writes a checkpoint; it does not delete session history.
- Starting `Listen` after scan pulls visible entries from the current in-memory session.

CAN log files are ignored by git.

## Project Layout

```text
service_studio/
├── application/      # application services and session log model
├── core/             # protocol/discovery/transaction helpers
├── domain/           # pure domain models and DDS-240 frame decoder
├── infrastructure/   # SocketCAN, python-can monitor, privileged runner
├── views/            # PySide6 UI
├── simulator/        # mock executor support
├── scripts/          # adapter setup helpers
├── readme/           # detailed project documentation
├── main.py           # application entry point
└── requirements.txt
```

## Documentation

Recommended local reading order:

```text
QUICK_START.md
NEXT_SESSION_PROMPT.md
readme/README.md
readme/SERVICE_TOOL_SPECIFICATION.md
readme/SERVICE_INFRASTRUCTURE_CONCEPT.md
readme/IMPLEMENTATION_PLAN.md
readme/WORK_REPORT.md
```

External DDS-240 source of truth:

```text
../DDS-240_readme/DDS-240_eko_system/dds240_global_config.h
../DDS-240_readme/DDS-240_eko_system/DDS-240_ECOSYSTEM_STANDARD.md
```

## Development Checks

Compile all Python files:

```bash
python -m py_compile $(find . -path './.venv' -prune -o -name '*.py' -print)
```

Check whitespace before commit:

```bash
git diff --check
```

Inspect repository state:

```bash
git status --short --untracked-files=all
```

## Current Baseline

The current baseline includes:

- GUI startup with PySide6 and qasync.
- CAN Workbench for SocketCAN link state, statistics, passive listening, and decoded frame view.
- Session log with append-only auto-file mode enabled by default.
- Real system scan over Linux raw SocketCAN socket.
- Passive listen through `python-can`.
- Real `F001 GET_DEVICE_INFO` scan flow confirmed with no responders and with a Photometer executor.

Next engineering direction is to move current scan exchange handling into a shared transaction/service layer and then build batch command sessions on top of the same logging and diagnostics model.
