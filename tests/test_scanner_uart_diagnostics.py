"""Scanner-specific schema through the shared diagnostics workflow; no hardware."""
from pathlib import Path
import re
import struct
import pytest
from domain.scanner import parse_scanner_uart_rx, format_scanner_uart_rx, SCANNER_UART_RX_BLOCK
from domain.common_services import ServiceResult, parse_service_exchange
from domain.can_frame import RawCanFrame
from domain.dds240_decoder import build_can_id
from application.uart_diagnostics_service import UartDiagnosticsService


def records(raw=b'\x06\xe1\x00\xff', event=2, seq=1, arm=0, errors=0):
    values=[seq, 123 if seq else 0, 115200, arm | 0x20<<8 | event<<16, errors, bool(errors), len(raw), 0]
    values += [int.from_bytes(raw.ljust(128,b'\0')[i:i+4],'little') for i in range(0,128,4)]
    return tuple(struct.pack('<HI',i,v) for i,v in enumerate(values,1))


def test_invalid_ssi_bytes_retained_and_empty_distinct():
    raw=bytes.fromhex('FF 00 01 80 7F')
    snapshot=parse_scanner_uart_rx(records(raw))
    assert snapshot.raw == raw
    assert raw.hex(' ').upper() in format_scanner_uart_rx(records(raw),0)
    text=format_scanner_uart_rx(records(b'',event=255,seq=0,arm=1,errors=8),0)
    assert 'RX-событий пока нет' in text and 'HAL_ERROR' in text and '0x00000008' in text
    assert 'префикс' in format_scanner_uart_rx(records(bytes(range(64)),event=1,arm=2),0)


@pytest.mark.parametrize('mutate',[
    lambda r:r[:-1], lambda r:r+(r[0],), lambda r:(r[1],r[0],*r[2:]),
    lambda r:r[:6]+(struct.pack('<HI',7,129),)+r[7:],
    lambda r:r[:7]+(struct.pack('<HI',8,1),)+r[8:],
    lambda r:r[:3]+(struct.pack('<HI',4,0xFF2000),)+r[4:],
    lambda r:(struct.pack('<HI',1,0),)+r[1:],
    lambda r:r[:-1]+(struct.pack('<HI',40,1),),
])
def test_malformed_snapshot_rejected(mutate):
    with pytest.raises(ValueError):parse_scanner_uart_rx(mutate(records()))


def test_real_candidate_encoder_output_matches_studio():
    root=Path(__file__).resolve().parents[2]
    blob=(root/'DDS-240_readme/DDS-240_eko_system/Scanner/archive/test_artifacts/uart_diag_20261027/host_snapshot.bin').read_bytes()
    result=parse_scanner_uart_rx(tuple(blob[i:i+6] for i in range(0,len(blob),6)))
    assert result.raw == bytes(range(128)) and result.sequence == 4
    assert result.error_mask == 12 and result.error_count == 2 and result.tick_ms == 1234
    config=(root/'DDS-240_readme/DDS-240_eko_system/dds240_global_config.h').read_text()
    assert re.search(r'#define CAN_DIAG_BLOCK_SCANNER_UART_RX\s+0xD501U',config)
    assert SCANNER_UART_RX_BLOCK == 0xD501


def test_old_firmware_nack_and_new_firmware_use_same_service():
    sent=[]
    service=UartDiagnosticsService(lambda *args:sent.append(args),lambda _:None)
    service.start(0x61,5)
    assert sent == [(0x61,0xF020,0,0)]
    service.accept(0x61,0xF020,0,ServiceResult(False,'NACK UNKNOWN_CMD'))
    assert service.state.status == 'error' and not service.state.blocks
    service.start(0x61,5)
    service.accept(0x61,0xF020,0,ServiceResult(True,'DONE',diagnostic_records=(bytes.fromhex('01d501830000'),)))
    assert sent[-1] == (0x61,0xF021,0,0xD501)
    assert not service.accept(0x60,0xF021,0xD501,ServiceResult(True,'DONE',diagnostic_records=records()))
    service.accept(0x61,0xF021,0xD501,ServiceResult(True,'DONE',diagnostic_records=records()))
    assert service.state.status == 'partial' and service.state.blocks[0].records == records()


def test_full_common_capture_and_missing_data():
    node=0x61;cmd=0xF021
    def rx(kind,payload): return RawCanFrame(build_can_id(1,kind,0x10,node),payload)
    frames=[RawCanFrame(build_can_id(0,0,node,0x10),bytes.fromhex('21f001d500000000')),
            rx(1,struct.pack('<H',cmd)+bytes(6))]
    frames += [rx(3,bytes([2,i | (0x80 if i==39 else 0)])+record) for i,record in enumerate(records())]
    frames += [rx(3,b'\x01'+struct.pack('<H',cmd)+bytes(5))]
    result=parse_service_exchange(frames,node,cmd)
    assert result.ok and parse_scanner_uart_rx(result.diagnostic_records).raw == bytes.fromhex('06e100ff')
    assert not parse_service_exchange(frames[:20]+frames[21:],node,cmd).ok
