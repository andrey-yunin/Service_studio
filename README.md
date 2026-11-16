# DDS-240 Service Studio

Engineering desktop tool for DDS-240 service, bring-up, CAN-bus inspection, and executor-board diagnostics.

Architecture: [current modules and requirements](readme/ARCHITECTURE.md),
[agreed requirements and decisions](readme/ARCHITECTURE_DECISIONS.md),
[documentation index](readme/README.md).

Service Studio is not an operator application and it is not a replacement for the STM32H723 Conductor. Its current role is to help engineers configure the CAN adapter, inspect DDS-240 traffic, run controlled bench discovery, and keep reproducible session logs while developing and validating DDS-240 executor boards.

**Mandatory ecosystem rule (user clarification, 2026-10-21):** Conductor
Emulator reproduces the real DDS-240 Conductor's role and behaviour. System
control belongs to the Conductor. Executor commands belong in its control
panel; participant tabs display received states, statistics and operation
results for verification. Common layers/services are shared across executors;
board-specific behaviour stays in the domain. Studio must not invent its own
system policies, permission modes or protocol. Before changing behaviour,
check the ecosystem contracts and the corresponding real firmware functions.
Unimplemented or unverified emulation remains explicitly incomplete.
**Same contract means the same implementation and behaviour for every board,
including command side effects:** inventory, background clients, statistics,
data invalidation and UI. This rule is not limited to parsing or logging.
Exceptions require a documented domain contract. See ST-R13 and ADR-002.
Terminal output, logs and UI must reflect actual subsystem execution. Scripts,
wrappers and decoders must not fabricate or repair results to obtain expected
output, hide errors, or turn incomplete exchanges into success. Fix the
responsible subsystem code and retain the actual raw evidence.
See the [binding architecture rule](readme/SERVICE_INFRASTRUCTURE_CONCEPT.md#ecosystem-emulation-rule).

## Current Scope

Fluidics compatibility update (2026-10-09): the unified pump/valve firmware
uses NodeIDs `0x30–0x3F`; Sequential Poll includes the full Fluidics range.
F005 switches the control panel to the new address only after its DONE.
F001/F004 replies are checked for complete sequence/EOT and UID; F007 requires
all 18 standalone metrics. The Fluidics channel panel shows last command
confirmations, not live GPIO telemetry: TX/ACK do not prove an output change,
NACK does not change the prior channel evidence, and STOP/CLOSE complete on
DONE. START/OPEN can auto-off without another response. Keep the CAN monitor
running to observe delayed RUN/STOP completion; the immediate command capture
alone does not cover long operations. Hardware acceptance remains pending.

- PySide6 desktop application for Linux engineering workstations.
- SocketCAN adapter setup for the DDS-240 executor bus.
- Passive CAN monitor with DDS-240 frame decoding.
- CAN statistics and error-state inspection.
- Append-only automatic session logging.
- Bench Conductor Emulator mode for controlled `F001 SRV_GET_DEVICE_INFO` discovery.
- Scan-derived participant inventory, including Heater/Cooler (DeviceType `0x07`).
- Mock scan mode for UI and workflow checks without hardware.

## What It Is Not

- Not production analyzer control software.
- Not a safety-policy owner for the analyzer.
- Not a bypass around the real H723 Conductor for hazardous operations.
- Not a source of truth for DDS-240 protocol constants.

Protocol constants and ecosystem rules are owned by the shared DDS-240 documentation and firmware headers. Service Studio should display protocol-derived facts; unknown inventory/status fields should stay unknown instead of being guessed locally.

## Thermo bench checks after T15

Thermo is identified by DeviceType `0x02`, including reassigned NodeIDs
`0x40..0x4F`. Use real discovery, then open its **Test / Control Panel**.

- **Detect All** reads F101 and compact F102 IDs. **Read Map** decodes the
  single six-byte serial from F104. The mapping field reconstructs the full
  DS18B20 ROM using family `28` and CRC; manual full ROM input is validated.
- **Write Map** awaits successful F103 completion before sending F105, then
  reads back a nonempty map. Flash persistence still requires explicit F003.
- **Poll GET_ALL temperatures** uses the current STM32H723 ThermoMonitor cadence:
  2000 ms after successful DONE, with eligibility checked every 100 ms. A busy
  exchange leaves the poll due; it starts on the next eligible check, without
  accumulating missed requests. Enable starts a new local observation period;
  closing the panel stops polls. Failed cycles retain the attempt-time baseline.
- **Bench override (not Conductor behaviour)** explicitly enables an adjustable
  20–10000 ms period and optional periodic F007. Changing mode stops both timers.
  The default mode locks the period to the firmware setting.
- **DDS-240 profile: expect channels 0–3** checks completeness of each GET_ALL.
  The board still exposes eight channels. Missing channels lose their previous
  displayed temperature; a missing reply is not automatically an empty ROM-map.
- In Conductor cadence mode F007 is manual; firmware uses F007 in discovery/
  recovery service chains, not a periodic 10-second poll. The opt-in 10-second
  timer is available only under Bench override. Automatic recovery is not added.
- Data is published from a completed ACK/DATA/DONE exchange or a terminal NACK,
  even without passive Listen. The Thermo tab is not updated from guessed
  passive DATA context. Passive traffic remains available in the CAN log.
- Thermo capture lasts up to 2000 ms and ends early on the addressed DONE/NACK.
  This is a bench capture window, not an approved ecosystem response deadline.
  ACK/completion timings use host capture timestamps, not sensor timestamps.

Compact IDs, fragment order, terminal responses, partial data, UI workflows and
HC regression are tested offline. Real-CAN acceptance remains open. Do not run
a real Conductor concurrently with its Studio emulator at address `0x10`.
For intentional overlapping-command/FIFO tests, use controlled raw frames with
automatic polling stopped; the normal panel deliberately serializes commands.
The real 3000 ms measurement cadence and 9000 ms sample age still require
CAN plus 1-Wire observation; a repeated temperature alone does not prove an update.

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

### Heater/Cooler bench controls (2026-09-25)

`Conductor Emulator -> System Scan / Sequential Poll -> Test` opens the common
device panel. Heater/Cooler is identified by the returned DeviceType `0x07`,
including after a NodeID change. Its default address is `0x80`.

Sequential Poll queries **128 allocated addresses**, `0x20–0x9F`, sixteen
instances per family, including Sensor. These are discovery candidates;
identity and UID come from a complete validated F001, never from the address.

Offline executor alignment (2026-10-21): Motion, Photometer, Scanner, LLD and
Heater/Cooler share the same service parsing, UID display, F005 relocation,
reset effects and F007 tables. Unknown channel values stay unknown. Scanner
and LLD domain replies are assembled separately from service DATA; incomplete
responses never become zero-filled measurements. Firmware/HAL is not changed.
The LLD service DONE selector was aligned in firmware on 2026-11-13 (selector
6); Studio already accepts it. Hardware validation is pending.

LLD domain status (2026-11-16): `0x0701` always answers with 17 bytes in three
DATA fragments. `state=0` in IDLE now means a successful hardware probe: real
F1/F2 are reported and no measurement exists. `state=3` is a latched ERROR that
only DISARM clears. `0xE701` is a hardware failure, `0xE702` busy, `0xE703`
DISARM while not armed; `0xE700` is reserved and never emitted. NACK is
terminal: no DATA/DONE follows it.

Heater/Cooler controls:

- Channels 0/3: SSR ENABLE/DISABLE. SET_POWER is disabled for these channels.
- Channels 1/2: Peltier SET_POWER (integer 0–100%), ENABLE/DISABLE.
- GET_STATUS `0x0810`: one selected channel; shows state, applied duty,
  shunt feedback in mV and RES/ADC/PWM_START fault flags in the participant tab.
- SAFE_OFF `0x08FF`: all channels, zero selector/parameter.
- CHANNEL_SELF_TEST `0x0804`: current firmware returns UNKNOWN_CMD; exposed
  for protocol testing and labelled as not implemented.
- Common service commands, including F007 health metrics, remain available.

Read channel status after changing an output. Sending a command invalidates
the affected displayed status; it does not fabricate a measurement or output
state. Status DATA is accepted only in a matching ACK/DATA/DONE exchange.
`0xFFFF` feedback is displayed as unavailable, including in firmware STUB mode.
It is not a temperature or a direct measurement across the Peltier element.
Timeout/NACK/malformed responses do not produce a successful status update.
Active status and F007 updates also work with passive Listen stopped.

Mock scan includes Heater/Cooler inventory only; its panel does not send commands
in Mock mode and does not simulate hardware measurements. After changing NodeID,
rescan and reopen the panel for the new address. The current firmware permits
F005 addresses `0x02..0x7F`, excluding `0x10`; factory default `0x80` is separate.

Software checks: `.venv/bin/python -m pytest -q tests/test_heater_cooler.py`.
Real CAN, GPIO/PWM and fault-injection acceptance remains pending.

### Link setup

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

## Thermo emulator fidelity — 06.10.2026

Polling cadence is implemented in `application/thermo_poll_schedule.py`, based on
`STM32H723_mother_board/App/Inc/Dispatcher/thermo_monitor.h`,
`App/Src/Dispatcher/thermo_monitor.c` and `App/Src/Tasks/task_jobs_monitor.c`.
Tests compare 2000/100 ms constants against these firmware sources. The earlier
1000 ms GET_ALL + 10000 ms F007 experiment was a bench profile, not the current
Conductor algorithm. Future changes must start from the firmware contract.

This correction covers polling cadence, not a complete H723 runtime model.
Studio gates polls on local exchanges/discovery/workflows, but does not reproduce
MCU READY, safety latches, HostDirect/recipe arbitration or its startup/recovery
chain. The panel still uses its 2000 ms capture window; H723's 50 ms ACK and
1000 ms operation timeouts are not yet modelled here. OS/Qt timing is not RTOS
scheduling. These remaining differences must not be described as full emulator
conformance. The changed scheduler has offline coverage; real-CAN retest is open.

## Sensor bench tab — 2026-10-21

`Sensors` is selected from a complete F001 DeviceType `0x08` response, including
reassigned NodeIDs `0x90–0x9F`. Sequential Poll includes this entire family.
Commands use the existing Conductor Emulator connection and shared exchange
serialization. There is no additional Sensor mode or permission switch;
mock discovery does not send Sensor commands.

All sending controls are in **Conductor Emulator → Sensor responder → Test**.
The **Sensors** tab is read-only: identity/UID, confirmed installed mask, GPIO
snapshots, search/read results and common health metrics. F001 identity comes
from discovery; F002–F007 use the existing common service panel and key prompt.

- Read/apply the 20-channel installed mask (`0x9022/0x9023`). Mixer 2/3 and
  dispenser 5/6 are whole pairs. SET is followed by GET readback; F003 saves
  configuration to Flash separately. Enter SET's mask in the panel's Parameter
  field in decimal: e.g. 54 = 0x36 for channels 2/3/5/6. Mask is not GPIO state.
- Search dispenser START (`0x9024`) with a selectable 1–300 s capture window
  (default 30 s, a bench setting). Ready/detection DATA are shown immediately
  while the transaction remains open. Move the test strip manually; no Motion
  commands or automatic calibration are added.
- Read fresh dispenser state (`0x9025`). Raw GPIO 00 means found=1; the panel
  labels initial/detection snapshots separately from fresh reads. Other
  resources, WORK and GPIO reads for the remaining channels are pending.
- F001–F007 services include identity/UID, health, RAM NodeID, reboot/reset
  and Flash commit. NodeID changes are applied to discovery only after the
  valid old-address ACK/new-address DONE exchange.

Missing DONE/NACK does not cancel an MCU search. A new Sensor position command
waits for the previous search's terminal result. Common services and discovery
retain their existing entry points; Sensor does not add global scan blocking.
A matching late terminal response from the passive monitor releases that block.
Restarting Studio does not reset the board: resolve any outstanding MCU search
before starting another bench session. User bench trace at 10:40:53 on
2026-10-21 confirms Sensor F007 ACK → 18 DATA → DONE. Domain-command hardware
acceptance and the relocated controls remain to be checked on the bench.
