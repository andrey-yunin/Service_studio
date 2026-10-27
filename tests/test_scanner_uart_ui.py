"""Scanner UART launcher through the real controller/service/parser, without CAN."""
import asyncio
from types import SimpleNamespace
import pytest
from PySide6.QtWidgets import QApplication, QPushButton
from application.conductor_emulator_service import ConductorEmulatorService
from infrastructure.socketcan_broadcast import BroadcastExchangeResult
from main import AppController
from views.conductor_emulator_view import ConductorEmulatorView, DeviceControlPanelDialog
from test_engineering_diagnostics import capture
from test_scanner_uart_diagnostics import records
from test_scanner_uart_tx import tx_records


@pytest.mark.parametrize('mode', ['success', 'with_tx', 'old_firmware', 'mock', 'incomplete'])
def test_click_scanner_uart_runs_shared_workflow_and_logs_rx(mode):
    app=QApplication.instance() or QApplication([])
    controller=AppController()
    view=ConductorEmulatorView()
    info={'type_id':5,'channels':1,'addr':0x61}
    dialog=DeviceControlPanelDialog(0x61,info,view)
    view.mock_mode_enabled=lambda:mode=='mock'
    controller.discovery.discovered_nodes={0x61:info}
    controller._scan_readiness_error=lambda *_:''
    controller._record_active_command_frames=lambda frames:tuple(SimpleNamespace(raw=f) for f in frames)
    controller.window=SimpleNamespace(conductor_emulator_view=view,heater_cooler_view=None,
        statusBar=lambda:SimpleNamespace(showMessage=lambda _:None),
        can_workbench_view=SimpleNamespace(apply_current_config=lambda:True,auto_file_logging_enabled=lambda:False,
        service=SimpleNamespace(config=SimpleNamespace(interface='unused'),get_adapter_snapshot=lambda:None,
                                monitor=SimpleNamespace(is_running=False))))
    sent=[]
    class Port:
        async def exchange(self,interface,frame,window_ms,**kw):
            sent.append(frame.data.hex())
            cmd=int.from_bytes(frame.data[:2],'little')
            if cmd==0xF020:
                caps=() if mode=='old_firmware' else (bytes.fromhex('01d501830000'),)
                if mode=='with_tx':caps += (bytes.fromhex('02d501830000'),)
                frames=capture(cmd,caps,node=0x61)
            else:
                param=int.from_bytes(frame.data[2:5],'little')
                frames=capture(cmd,tx_records() if param==0xD502 else records(),node=0x61,param=param)
                if mode=='incomplete':frames=frames[:-1]
            return BroadcastExchangeResult(True,frames)
    controller.conductor_emulator=ConductorEmulatorService(Port())
    view.emulator_command_requested.connect(controller.handle_emulator_command)
    assert dialog.uart_diagnostics_button.text()=='Диагностика UART (RX/TX)'
    assert len([b for b in dialog.findChildren(QPushButton) if 'UART' in b.text()])==1
    async def run():
        dialog.uart_diagnostics_button.click()
        for _ in range(5):
            pending=[t for t in asyncio.all_tasks() if t is not asyncio.current_task()]
            if not pending:break
            await asyncio.gather(*pending)
    asyncio.run(run())
    assert dialog.uart_diagnostics_button.isEnabled()
    text=dialog.console.toPlainText()
    if mode in ('success','with_tx'):
        assert sent==['20f0000000000000','21f001d500000000'] + (['21f002d500000000'] if mode=='with_tx' else [])
        if mode=='with_tx':assert '03 E4 04 00 15 FF' in text and 'callback: получен' in text
        assert 'RX до SSI-разбора (4 байт): 06 E1 00 FF' in text
        assert 'RX событие №1' in text
    elif mode=='old_firmware':
        assert len(sent)==1 and 'не объявила поддерживаемый SCANNER_UART_RX' in text
    elif mode=='mock':
        assert not sent and 'Mock: запрос не отправлен' in text
    else:
        assert len(sent)==2 and 'Диагностика не получена' in text
        assert 'RX до SSI-разбора' not in text
    assert all(not command.startswith('0106') for command in sent)
    dialog.close();view.close()
