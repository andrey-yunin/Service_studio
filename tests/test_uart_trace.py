"""Software UART trace and Studio's three-exchange workflow; no hardware access."""
import struct
import pytest
from PySide6.QtWidgets import QApplication
from domain.motion import format_uart_trace
from domain.common_services import ServiceResult
from views.conductor_emulator_view import ConductorEmulatorView, DeviceControlPanelDialog


def records(rx=b'', tx_status=0, arm=0, result=3, offset=255):
    tx=bytes.fromhex('05 00 06 6f')
    words=[1,0x600,arm | tx_status<<8 | result<<16 | offset<<24,
           4 | len(rx)<<8,21,0,int.from_bytes(tx,'little'),0]
    padded=rx.ljust(12,b'\0')
    words += [int.from_bytes(padded[i:i+4],'little') for i in (0,4,8)] + [0]
    return tuple(struct.pack('<HI',i,v) for i,v in enumerate(words,1))


@pytest.mark.parametrize('rx,expected',[(b'','нет принятых байтов'),
    (bytes.fromhex('0500066f'),'только эхо'),
    (bytes.fromhex('05ff0601'),'корректный ответ с ожидаемым')])
def test_rx_preserved(rx,expected):
    text=format_uart_trace(records(rx),0)
    assert 'TX запрос (4 байт): 05 00 06 6F' in text
    assert expected in text and 'передача HAL: HAL_OK' in text
    if rx:assert rx.hex(' ').upper() in text


def test_tx_failure_and_receive_not_started_distinct():
    assert 'передача HAL: HAL_TIMEOUT' in format_uart_trace(records(tx_status=3),0)
    text=format_uart_trace(records(tx_status=255,arm=2,result=2),0)
    assert 'Запуск приёма: HAL_BUSY' in text and 'передача HAL: не выполнялось' in text


@pytest.mark.parametrize('change',[
    lambda r:r[:-1], lambda r:(r[0],)*12,
    lambda r:r[:3]+(struct.pack('<HI',4,0x1004),)+r[4:],
    lambda r:r[:2]+(struct.pack('<HI',3,0x05000000),)+r[3:],
    lambda r:r[:11]+(struct.pack('<HI',12,1),),
])
def test_invalid_trace_rejected(change):
    with pytest.raises(ValueError):format_uart_trace(change(records()),0)


def test_reply_offset_and_no_completed_exchange():
    text=format_uart_trace(records(bytes.fromhex('05ff062100000100'),result=0,offset=0),0)
    assert 'смещение 0' in text
    empty=tuple(struct.pack('<HI',i,0) for i in range(1,13))
    assert 'завершённых обменов пока нет' in format_uart_trace(empty,0)


@pytest.mark.parametrize('failure',[False,True])
def test_ui_fetches_trace_after_summary_and_restores_button(failure):
    app=QApplication.instance() or QApplication([])
    view=ConductorEmulatorView();dialog=DeviceControlPanelDialog(0x20,{'type_id':1},view)
    view.mock_mode_enabled=lambda:False
    sent=[];view.emulator_command_requested.connect(lambda *args:sent.append(args))
    def deliver(cmd,param,rs):
        view.diagnostic_exchange_completed.emit(0x20,cmd,param,ServiceResult(True,'DONE',diagnostic_records=rs))
    dialog._read_tmc_diagnostics()
    deliver(0xF020,0,(bytes.fromhex('03d101830000'),bytes.fromhex('06d101830000')))
    summary=tuple(struct.pack('<HI',i,v) for i,v in enumerate((0,3,0,2,3,0,0,0,0,0,0,0),1))
    deliver(0xF021,0xD103,summary)
    assert sent==[(0x20,0xF020,0,0),(0x20,0xF021,0,0xD103),(0x20,0xF021,0,0xD106)]
    assert not dialog.tmc_diagnostics_button.isEnabled()
    # A late duplicate summary must not be decoded as trace.
    deliver(0xF021,0xD103,summary)
    assert not dialog.tmc_diagnostics_button.isEnabled()
    if failure:
        view.diagnostic_exchange_completed.emit(0x20,0xF021,0xD106,ServiceResult(False,'test timeout'))
    else:deliver(0xF021,0xD106,records(bytes.fromhex('0500066f')))
    text=dialog.tmc_diagnostics_label.text()
    assert 'Этап 2' in text
    assert ('test timeout' if failure else 'только эхо') in text
    assert dialog.tmc_diagnostics_button.isEnabled()
    dialog.close();view.close()


def test_trace_selector_matches_shared_config():
    from pathlib import Path
    import re
    config=(Path(__file__).resolve().parents[2]/'DDS-240_readme/DDS-240_eko_system/dds240_global_config.h').read_text()
    assert re.search(r'#define CAN_DIAG_BLOCK_MOTION_UART_TRACE\s+0xD106U',config)
