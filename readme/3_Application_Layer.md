# DDS-240 Application Layer Notes for Service Studio

Дата baseline: 2026-06-30

Этот файл является локальной краткой памяткой для `service_studio`. Полный
норматив находится в:

```text
../../DDS-240_readme/DDS-240_eko_system/CAN_Protocol/3_Application_Layer.md
../../DDS-240_readme/DDS-240_eko_system/DDS-240_ECOSYSTEM_STANDARD.md
```

## 1. Executor-level lifecycle

Все кадры `Conductor/Service Master <-> Executor` используют:

```text
29-bit Extended ID
DLC=8
little-endian command code
zero padding for unused bytes
```

Нормальный цикл:

```text
COMMAND -> ACK -> DATA... -> DONE
```

Ошибка прикладной валидации:

```text
COMMAND -> ACK -> NACK
```

Транспортно невалидный кадр:

```text
COMMAND -> no response -> ACK timeout on requester
```

## 2. CAN ID layout

```text
bits 28..26: priority
bits 25..24: message type
bits 23..16: destination NodeID
bits 15..8 : source NodeID
bits 7..0  : reserved, zero
```

Message types:

| Value | Name |
|:------|:-----|
| `0` | `COMMAND` |
| `1` | `ACK` |
| `2` | `NACK` |
| `3` | `DATA_DONE_LOG` |

## 3. Payloads

### COMMAND

```text
byte 0..1: command_code uint16 LE
byte 2..7: command-defined payload / zero padding
```

### ACK

```text
byte 0..1: command_code uint16 LE
byte 2..3: 0
byte 4..7: 0
```

### NACK

```text
byte 0..1: command_code uint16 LE
byte 2..3: error_code uint16 LE
byte 4..7: 0
```

### DATA

```text
byte 0: subtype DATA = 0x02
byte 1: sequence/info
byte 2..7: command-defined payload
```

`DATA` does not carry a mandatory universal command code. It belongs to the
currently active transaction opened by `ACK`.

### DONE

```text
byte 0: subtype DONE = 0x01
byte 1..2: command_code uint16 LE
byte 3..7: domain-specific status/channel or zero padding
```

`DONE` is terminal. `DATA` after `DONE/NACK` is late/stale and must not advance
UI state or smoke-test steps.

## 4. Service baseline commands

| Command | Name | Required |
|:--------|:-----|:---------|
| `0xF001` | `GET_DEVICE_INFO` | yes |
| `0xF002` | `REBOOT` | yes, protected |
| `0xF003` | `FLASH_COMMIT` | yes |
| `0xF004` | `GET_UID` | yes |
| `0xF005` | `SET_NODE_ID` | yes, protected |
| `0xF006` | `FACTORY_RESET` | yes, protected |
| `0xF007` | `GET_STATUS` | yes |
| `0xF020` | `GET_DIAG_CAPS` | roadmap/read-only |
| `0xF021` | `GET_DIAG_BLOCK` | roadmap/read-only |

## 5. Device identity

`GET_DEVICE_INFO` returns DeviceType, not NodeID.

| NodeID | Device | DeviceType |
|:-------|:-------|:-----------|
| `0x20` | Motion | `0x01` |
| `0x30` | Fluidics | `0x03` |
| `0x40` | Thermo | `0x02` |
| `0x50` | Photometer | `0x04` |

## 6. Service Studio parser rule

The transaction manager must key active operations by at least:

```text
source node
destination node
command code
operation owner/mode
```

For the current prototype a narrower key can be used temporarily, but the
industrial implementation must reject ambiguous concurrent transactions from
the same node.
