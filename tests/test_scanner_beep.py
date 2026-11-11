import asyncio
from types import SimpleNamespace
import pytest
from PySide6.QtWidgets import QApplication, QPushButton
from test_scanner_revision import envelope, reply, frames
from application.conductor_emulator_service import ConductorEmulatorService
from infrastructure.socketcan_broadcast import BroadcastExchangeResult
from main import AppController
from views.conductor_emulator_view import ConductorEmulatorView, DeviceControlPanelDialog
from domain.scanner import format_scanner_beep_capture

@pytest.mark.parametrize("raw,expected", [(reply(0xD0,b""), "Получен SSI CMD_ACK"),
    (b"", "ответ не зарегистрирован"), (reply(0xD1,b"\x01"), "CMD_NAK: 01"),
    (reply(0xD0,b"")[:-1], "Некорректный".lower())])
def test_beep_capture(raw,expected):
    text=format_scanner_beep_capture(envelope(raw))
    assert "05 E6 04 00 00 FF 11" in text
    assert expected.lower() in text.lower()

@pytest.mark.parametrize("flags,errors,status", [(1,0,0),(0,8,0),(0,0,2)])
def test_beep_invalid_capture_does_not_claim_ack(flags,errors,status):
    assert "Получен SSI CMD_ACK" not in format_scanner_beep_capture(envelope(reply(0xD0,b"",status),flags,errors))

@pytest.mark.parametrize("monitoring", [False, True])
def test_beep_action_reaches_board_and_formats_device_log(monitoring):
    app=QApplication.instance() or QApplication([])
    controller=AppController()
    view=ConductorEmulatorView()
    info={"type_id":5,"channels":1,"addr":0x61}
    dialog=DeviceControlPanelDialog(0x61,info,view)
    controller.discovery.discovered_nodes={0x61:info}
    controller._scan_readiness_error=lambda *_:""
    controller._record_active_command_frames=lambda fs:() if monitoring else tuple(SimpleNamespace(raw=f) for f in fs)
    controller.window=SimpleNamespace(conductor_emulator_view=view,heater_cooler_view=None,
        scanner_view=SimpleNamespace(current_node_id=None),lld_view=SimpleNamespace(current_node_id=None),
        statusBar=lambda:SimpleNamespace(showMessage=lambda _:None),
        can_workbench_view=SimpleNamespace(apply_current_config=lambda:True,auto_file_logging_enabled=lambda:False,
        service=SimpleNamespace(config=SimpleNamespace(interface="unused"),get_adapter_snapshot=lambda:None,
            monitor=SimpleNamespace(is_running=monitoring))))
    class Port:
        async def exchange(self, interface, request, *args, **kwargs):
            assert request.data==bytes.fromhex("0406000000000000")
            assert kwargs.get("stop_after_done")==0x0604
            return BroadcastExchangeResult(True,frames(0x61,0x0604,envelope(reply(0xD0,b""))))
    controller.conductor_emulator=ConductorEmulatorService(Port())
    view.emulator_command_requested.connect(controller.handle_emulator_command)
    async def run():
        button = next(b for b in dialog.findChildren(QPushButton) if "0x0604" in b.text())
        button.click()
        for _ in range(5):
            pending=[t for t in asyncio.all_tasks() if t is not asyncio.current_task()]
            if not pending: break
            await asyncio.gather(*pending)
    asyncio.run(run())
    assert "Получен SSI CMD_ACK" in dialog.console.toPlainText()
    dialog.close(); view.close()

def test_beep_nak_without_data_byte_is_invalid():
    text = format_scanner_beep_capture(envelope(reply(0xD1, b"")))
    assert "Получен SSI CMD_ACK" not in text
    assert "некорректный" in text.lower()
