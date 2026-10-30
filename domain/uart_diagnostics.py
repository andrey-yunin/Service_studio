"""UART diagnostic profiles over existing executor contracts; no Qt or transport."""
from domain.scanner import SCANNER_UART_RX_BLOCK, SCANNER_UART_RX_SCHEMA, format_scanner_uart_rx
from domain.scanner import SCANNER_UART_TX_BLOCK, SCANNER_UART_TX_SCHEMA, format_scanner_uart_tx
from dataclasses import dataclass
from types import MappingProxyType
from typing import Callable
from domain.motion import (MOTION_TMC_BLOCK, MOTION_TMC_SCHEMA, format_tmc_diagnostics,
                           MOTION_UART_TRACE_BLOCK, format_uart_trace)


@dataclass(frozen=True)
class UartBlock:
    selector: int
    schema: int
    name: str
    formatter: Callable
    required: bool = True


@dataclass(frozen=True)
class UartProfile:
    indices: tuple[int, ...]
    blocks: tuple[UartBlock, ...]


# Firmware capabilities gate every profile. Scanner D501 requires the prepared
# firmware patch; current installed images may reject F020 or omit this block.
UART_PROFILES = MappingProxyType({
    5: UartProfile((0,), (
        UartBlock(SCANNER_UART_RX_BLOCK, SCANNER_UART_RX_SCHEMA, "SCANNER_UART_RX", format_scanner_uart_rx),
        UartBlock(SCANNER_UART_TX_BLOCK, SCANNER_UART_TX_SCHEMA, "SCANNER_UART_TX_START", format_scanner_uart_tx, False),
    )),
    1: UartProfile((0, 2, 6), (  # legacy index0; UART1 index2 and UART2 index6
        UartBlock(MOTION_TMC_BLOCK, MOTION_TMC_SCHEMA, "MOTION_TMC", format_tmc_diagnostics),
        UartBlock(MOTION_UART_TRACE_BLOCK, 1, "UART-трасса", format_uart_trace, False),
    )),
})


@dataclass(frozen=True)
class UartBlockResult:
    selector: int
    records: tuple[bytes, ...]
    text: str


@dataclass(frozen=True)
class UartDiagnosticState:
    node: int
    device_type: int
    index: int
    status: str
    message: str
    blocks: tuple[UartBlockResult, ...] = ()

    @property
    def busy(self):
        return self.status == "pending"


def select_uart_blocks(profile, records):
    """Validate capabilities and select understood read-only indexed schemas."""
    caps = {}
    for r in records:
        if len(r) != 6:
            raise ValueError("Неполное описание диагностического блока")
        selector = int.from_bytes(r[:2], "little")
        if selector in caps or r[2] == 0 or not r[3] & 1 or r[3] & ~0x83 or any(r[4:]):
            raise ValueError("Некорректное описание диагностических возможностей")
        caps[selector] = r
    selected, missing = [], []
    for block in profile.blocks:
        cap = caps.get(block.selector)
        if cap is not None and cap[2] == block.schema and cap[3] & 3 == 3:
            selected.append(block)
        elif block.required:
            raise ValueError(f"Плата не объявила поддерживаемый {block.name} v{block.schema}. Проверьте версию прошивки.")
        else:
            missing.append(f"Прошивка не предоставляет байты UART ({block.selector:04X}).")
    return tuple(selected), tuple(missing)
