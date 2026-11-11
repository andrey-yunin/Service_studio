"""D502 preserves raw requested TX and distinguishes submission from completion."""
from pathlib import Path
import struct
import pytest
from domain.scanner import format_scanner_uart_tx


def tx_records(status=0, complete=1, raw=bytes.fromhex('03e4040015ff')):
    v=[1,100,102 if complete else 0,status|complete<<8|0x21<<16,0,len(raw),min(len(raw),16),115200]
    blob=raw[:16].ljust(16,b'\0')
    v += [int.from_bytes(blob[i:i+4],'little') for i in range(0,16,4)]
    return tuple(struct.pack('<HI',i,n) for i,n in enumerate(v,1))


def test_completion_and_busy_are_distinct():
    text=format_scanner_uart_tx(tx_records(),0)
    assert '03 E4 04 00 15 FF' in text and 'callback: получен' in text
    assert 'HAL_BUSY' in format_scanner_uart_tx(tx_records(2,0),0)
    assert 'не зарегистрирован' in format_scanner_uart_tx(tx_records(0,0),0)
    assert 'усечён' in format_scanner_uart_tx(tx_records(raw=bytes(range(30))),0)


def test_no_attempt():
    r=tuple(struct.pack('<HI',i,255 if i==4 else 0) for i in range(1,13))
    assert 'попыток передачи с запуска ещё не было' in format_scanner_uart_tx(r,0)


@pytest.mark.parametrize('change',[
    lambda r:r[:-1],lambda r:(r[0],)*12,
    lambda r:r[:3]+(struct.pack('<HI',4,0x210102),)+r[4:],
    lambda r:r[:6]+(struct.pack('<HI',7,17),)+r[7:],
    lambda r:r[:-1]+(struct.pack('<HI',12,1),),
])
def test_invalid_rejected(change):
    with pytest.raises(ValueError):format_scanner_uart_tx(change(tx_records()),0)


def test_production_c_encoder_fixture():
    root=Path(__file__).resolve().parents[2]
    blob=(root/'DDS-240_readme/DDS-240_eko_system/Scanner/archive/test_artifacts/uart_tx_20261027/host_tx_snapshot.bin').read_bytes()
    text=format_scanner_uart_tx(tuple(blob[i:i+6] for i in range(0,len(blob),6)),0)
    assert '03 E4 04 00 15 FF' in text and 'MCU tick 1235' in text
