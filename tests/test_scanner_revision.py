import asyncio
from types import SimpleNamespace
import pytest
from PySide6.QtWidgets import QApplication, QPushButton
from domain.scanner import parse_scanner_revision_capture, format_scanner_revision_capture
from domain.observed_domain import ObservedDomainReply
from domain.dds240_decoder import decode_frame
from test_executor_alignment import frames
from application.conductor_emulator_service import ConductorEmulatorService
from infrastructure.socketcan_broadcast import BroadcastExchangeResult
from main import AppController
from views.conductor_emulator_view import ConductorEmulatorView, DeviceControlPanelDialog


def envelope(raw=b"", flags=0, errors=0):
    data = bytes([1, flags]) + len(raw).to_bytes(2, "little") + errors.to_bytes(4, "little") + raw
    return data + bytes((-len(data)) % 6)


def reply(op=0xA4, data=b"REV-TEST", status=0):
    body = bytes([4+len(data), op, 0, status]) + data
    return body + (-sum(body) & 65535).to_bytes(2, "big")


@pytest.mark.parametrize("raw,expected", [(b"", "ответ не зарегистрирован"),
    (reply(), "REPLY_REVISION: 'REV-TEST'"), (reply(0xD0,b""), "не содержит версии"),
    (reply(0xD1,b"\x01"), "CMD_NAK: 01"), (reply()[:-1], "Неполный"),
    (reply()[:-1]+b"\x00", "checksum/source")])
def test_capture_preserves_any_bytes_and_distinguishes_ssi(raw, expected):
    blob=envelope(raw)
    assert parse_scanner_revision_capture(blob)[0] == raw
    assert expected in format_scanner_revision_capture(blob)


@pytest.mark.parametrize("flags,errors,status", [(1,0,0),(0,8,0),(0,0,2)])
def test_partial_or_error_never_confirms_revision(flags,errors,status):
    assert "REPLY_REVISION:" not in format_scanner_revision_capture(envelope(reply(status=status),flags,errors))


@pytest.mark.parametrize("fault", ["missing", "padding", "length", "schema", "flags"])
def test_invalid_envelope_or_can_sequence_rejected(fault):
    blob=bytearray(envelope(reply()))
    if fault=="padding": blob[-1]=1
    if fault=="length": blob[2]=190
    if fault=="schema": blob[0]=2
    if fault=="flags": blob[1]=2
    capture=frames(0x61,0x0603,bytes(blob))
    if fault=="missing": capture=(*capture[:2],*capture[3:])
    observer=ObservedDomainReply(0x61,(0x0603,))
    outcomes=[r for raw in capture if (r:=observer.feed(decode_frame(raw))) is not None]
    assert len(outcomes)==1 and not outcomes[0].ok


@pytest.mark.parametrize("monitoring", [False, True])
def test_revision_action_reaches_board_and_formats_device_log(monitoring):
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
            assert request.data==bytes.fromhex("0306000000000000")
            assert kwargs.get("stop_after_done")==0x0603
            return BroadcastExchangeResult(True,frames(0x61,0x0603,envelope(reply())))
    controller.conductor_emulator=ConductorEmulatorService(Port())
    view.emulator_command_requested.connect(controller.handle_emulator_command)
    async def run():
        button = next(b for b in dialog.findChildren(QPushButton) if "0x0603" in b.text())
        button.click()
        for _ in range(5):
            pending=[t for t in asyncio.all_tasks() if t is not asyncio.current_task()]
            if not pending: break
            await asyncio.gather(*pending)
    asyncio.run(run())
    assert "REPLY_REVISION: 'REV-TEST'" in dialog.console.toPlainText()
    dialog.close(); view.close()

@pytest.mark.parametrize("status", [4, 0x10, 0x80])
def test_revision_rejects_unknown_status_bits(status):
    assert "REPLY_REVISION:" not in format_scanner_revision_capture(envelope(reply(status=status)))


def test_revision_nak_without_data_byte_is_invalid():
    assert "неверной длины" in format_scanner_revision_capture(envelope(reply(0xD1, b"")))
