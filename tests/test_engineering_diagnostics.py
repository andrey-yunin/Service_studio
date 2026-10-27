"""Engineering service wire/lifecycle/UI tests; never opens CAN hardware."""
import asyncio
import os
import struct
from dataclasses import replace
from types import SimpleNamespace
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
import pytest
from PySide6.QtWidgets import QApplication
from domain.can_frame import RawCanFrame
from domain.dds240_decoder import build_can_id
from domain.common_services import parse_service_exchange, ServiceResult
from domain.motion import format_tmc_diagnostics
from application.conductor_emulator_service import ConductorEmulatorService
from infrastructure.socketcan_broadcast import BroadcastExchangeResult
from views.conductor_emulator_view import ConductorEmulatorView, DeviceControlPanelDialog
from main import AppController


def capture(command, records, node=0x20, param=0):
    request = struct.pack('<H',command) + (param.to_bytes(3,'little') + bytes(3) if command==0xF021 else bytes(6))
    def rx(kind,data):return RawCanFrame(build_can_id(1,kind,0x10,node),data)
    return (RawCanFrame(build_can_id(0,0,node,0x10),request),
            rx(1,struct.pack('<H',command)+bytes(6)),
            *(rx(3,bytes([2,i | (0x80 if i==len(records)-1 else 0)])+r) for i,r in enumerate(records)),
            rx(3,b'\x01'+struct.pack('<H',command)+bytes(5)))


def snapshot():
    # Failed first UART read: registers have no valid data, even though RAM is zero.
    return tuple(struct.pack('<HI',i,v) for i,v in enumerate((0,3,0,2,3,0,0,0,0,0,0,0),1))


CAPS = (bytes.fromhex('03d101830000'),)

@pytest.mark.parametrize('command,param,wire',[(0xF020,0,'20f0000000000000'),
    (0xF021,0xD103,'21f003d100000000'), (0xF021,0x7D103,'21f003d107000000')])
def test_actual_service_packing(command,param,wire):
    sent=[]
    class Port:
        async def exchange(self,interface,frame,window_ms,**kw):
            sent.append(frame); return BroadcastExchangeResult(True,(frame,))
    out=asyncio.run(ConductorEmulatorService(Port()).send_command('unused',0x20,command,0,param))
    assert out.ok and sent[0].data.hex()==wire and sent[0].is_extended_id

@pytest.mark.parametrize('command,param',[(0xF020,1),(0xF021,-1),(0xF021,0x1000000)])
def test_invalid_diagnostic_request_not_sent(command,param):
    class Port:
        async def exchange(self,*a,**k):pytest.fail('must not send')
    out=asyncio.run(ConductorEmulatorService(Port()).send_command('unused',0x20,command,0,param))
    assert not out.ok

@pytest.mark.parametrize('node',[0x20,0x2f,0x40,0x90])
def test_common_service_parser_for_all_nodes(node):
    for command,records in [(0xF020,CAPS),(0xF021,snapshot())]:
        out=parse_service_exchange(capture(command,records,node),node,command)
        assert out.ok and out.diagnostic_records==records

@pytest.mark.parametrize('mutate',[
    lambda f:f[:-1], lambda f:(f[0],*f[2:]),
    lambda f:(*f,f[-1]), lambda f:(f[0],f[1],f[3],f[2],*f[4:]),
    lambda f:(f[0],f[1],replace(f[2],data=bytes([2,0x80])+f[2].data[2:]),*f[3:]),
    lambda f:(*f[:-2],replace(f[-2],data=bytes([2,11])+f[-2].data[2:]),f[-1]),
    lambda f:(f[0],f[1],replace(f[2],data=f[2].data[:-1]),*f[3:]),
    lambda f:(*f[:-1],replace(f[-1],data=f[-1].data[:3]+bytes([1])+bytes(4))),
])
def test_invalid_snapshots_never_publish_values(mutate):
    out=parse_service_exchange(mutate(capture(0xF021,snapshot())),0x20,0xF021)
    assert not out.ok and not out.diagnostic_records


def test_duplicate_items_and_caps_reserved_rejected():
    for command,records in [(0xF020,CAPS + CAPS), (0xF020,(bytes.fromhex('03d101830100'),))]:
        out=parse_service_exchange(capture(command,records),0x20,command)
        assert not out.ok and not out.diagnostic_records
    with pytest.raises(ValueError):
        format_tmc_diagnostics((snapshot()[0],)*12,0)
    assert parse_service_exchange(capture(0xF020,()),0x20,0xF020).ok
    assert not parse_service_exchange(capture(0xF021,()),0x20,0xF021).ok


def test_unknown_values_not_replaced_with_zero():
    text=format_tmc_diagnostics(snapshot(),0)
    assert 'HAL_TIMEOUT' in text and 'Этап 2' in text and 'IOIN: нет данных' in text
    assert '0x00000000' not in text
    with pytest.raises(ValueError):format_tmc_diagnostics(snapshot()[:-1],0)
    with pytest.raises(ValueError):format_tmc_diagnostics(snapshot(),1)

@pytest.fixture(scope='module')
def app():return QApplication.instance() or QApplication([])


def test_ui_requests_caps_before_block_and_shows_failure_snapshot(app):
    view=ConductorEmulatorView(); dialog=DeviceControlPanelDialog(0x20,{'type_id':1},view)
    view.mock_mode_enabled=lambda:False
    sent=[]; view.emulator_command_requested.connect(lambda *args:sent.append(args))
    dialog.tmc_diagnostics_button.click()
    assert sent==[(0x20,0xF020,0,0)] and not dialog.tmc_diagnostics_button.isEnabled()
    view.diagnostic_exchange_completed.emit(0x20,0xF020,0,parse_service_exchange(capture(0xF020,CAPS),0x20,0xF020))
    assert sent[-1]==(0x20,0xF021,0,0xD103)
    view.diagnostic_exchange_completed.emit(0x20,0xF021,0xD103,parse_service_exchange(capture(0xF021,snapshot()),0x20,0xF021))
    assert 'HAL_TIMEOUT' in dialog.tmc_diagnostics_label.text() and dialog.tmc_diagnostics_button.isEnabled()
    dialog.close();view.close()

@pytest.mark.parametrize('result', [ServiceResult(False,'NACK 0x0001'),
    ServiceResult(True,'DONE'), ServiceResult(True,'DONE',diagnostic_records=(bytes.fromhex('03d102830000'),))])
def test_unsupported_caps_never_send_block(app,result):
    view=ConductorEmulatorView();dialog=DeviceControlPanelDialog(0x20,{'type_id':1},view)
    view.mock_mode_enabled=lambda:False
    sent=[]; view.emulator_command_requested.connect(lambda *args:sent.append(args))
    dialog._read_tmc_diagnostics();view.diagnostic_exchange_completed.emit(0x20,0xF020,0,result)
    assert len(sent)==1 and dialog.tmc_diagnostics_button.isEnabled()
    dialog.close();view.close()

@pytest.mark.parametrize('failure',['', 'transport', 'readiness', 'mock'])
def test_menu_controller_service_capture_without_listen(app,failure):
    controller=AppController();view=ConductorEmulatorView();info={'type_id':1,'channels':8,'addr':0x20}
    dialog=DeviceControlPanelDialog(0x20,info,view)
    view.mock_mode_enabled=lambda:failure=='mock'
    controller.discovery.discovered_nodes={0x20:info}
    controller._scan_readiness_error=lambda *_:'adapter down' if failure=='readiness' else ''
    controller._record_active_command_frames=lambda frames:tuple(SimpleNamespace(raw=f) for f in frames)
    controller.window=SimpleNamespace(conductor_emulator_view=view,heater_cooler_view=None,
        statusBar=lambda:SimpleNamespace(showMessage=lambda _:None),
        can_workbench_view=SimpleNamespace(apply_current_config=lambda:True,auto_file_logging_enabled=lambda:False,
        service=SimpleNamespace(config=SimpleNamespace(interface='unused'),get_adapter_snapshot=lambda:None,
                                monitor=SimpleNamespace(is_running=False))))
    sent=[]
    class Port:
        async def exchange(self,interface,frame,window_ms,**kw):
            sent.append(frame.data.hex());cmd=int.from_bytes(frame.data[:2],'little')
            assert window_ms==1000 and kw['stop_after_done']==cmd
            if failure=='transport':return BroadcastExchangeResult(False,(),error='test failure')
            return BroadcastExchangeResult(True,capture(cmd,CAPS if cmd==0xF020 else snapshot()))
    controller.conductor_emulator=ConductorEmulatorService(Port())
    view.emulator_command_requested.connect(controller.handle_emulator_command)
    async def execute():
        dialog._read_tmc_diagnostics()
        for _ in range(5):
            pending=[t for t in asyncio.all_tasks() if t is not asyncio.current_task()]
            if not pending:break
            await asyncio.gather(*pending)
        assert controller._generic_pending==0
    asyncio.run(execute())
    assert dialog.tmc_diagnostics_button.isEnabled()
    if not failure:
        assert sent==['20f0000000000000','21f003d100000000']
        assert 'HAL_TIMEOUT' in dialog.tmc_diagnostics_label.text()
    elif failure=='transport':assert len(sent)==1 and 'test failure' in dialog.tmc_diagnostics_label.text()
    else:assert not sent
    dialog.close();view.close()


def test_tmc_schema_matches_canonical_config():
    from pathlib import Path
    import re
    config=(Path(__file__).resolve().parents[2]/"DDS-240_readme/DDS-240_eko_system/dds240_global_config.h").read_text()
    expected={"CAN_DIAG_BLOCK_MOTION_TMC":0xD103,"CAN_DIAG_MOTION_TMC_SCHEMA_VERSION":1}
    names=("MOTOR_ID","STATE","READY","STAGE","HAL_STATUS","VALID_MASK","IOIN","GCONF","CHOPCONF","IFCNT","GSTAT","DRV_STATUS")
    expected.update({"CAN_DIAG_TMC_ITEM_"+name:i for i,name in enumerate(names,1)})
    for name,value in expected.items():
        found=re.search(r"#define " + name + r"\s+(0x[0-9A-Fa-f]+|[0-9]+)U",config)
        assert found and int(found[1],0)==value
