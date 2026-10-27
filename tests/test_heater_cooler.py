import asyncio
import os
import struct
from dataclasses import replace
from types import SimpleNamespace

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtWidgets import QApplication, QPushButton

from application.conductor_emulator_service import (
    ConductorEmulatorService, SEQUENTIAL_POLL_ADDRESSES, parse_system_scan_responders,
)
from domain.adapter_models import AdapterConfig
from domain.can_frame import RawCanFrame
from domain.dds240_decoder import build_can_id, parse_can_id
from domain.heater_cooler import decode_heater_status, parse_heater_exchange
from infrastructure.socketcan_broadcast import BroadcastExchangeResult
from views.conductor_emulator_view import ConductorEmulatorView, DeviceControlPanelDialog
from views.main_window import participant_key_for_info
from views.participant_views import HeaterCoolerView


def response(kind, data, node=0x80):
    return RawCanFrame(build_can_id(1, kind, 0x10, node), data)


def exchange(payload=bytes.fromhex("01 1E FF FF 00 01"), cmd=0x0810, ch=1, node=0x80):
    return (
        response(1, struct.pack("<H", cmd) + bytes(6), node),
        response(3, b"\x02\x80" + payload, node),
        response(3, b"\x01" + struct.pack("<H", cmd) + bytes([ch]) + bytes(4), node),
    )


@pytest.mark.parametrize("payload", [
    "00 00 FF FF 00 00", "00 64 FF FF 00 01", "01 00 FF FF 00 01",
    "01 1E FF FF 00 01", "01 00 FF FF 01 02", "02 00 FF FF 04 02",
    "01 00 FF FF 07 02", "02 64 40 01 00 01",
])
def test_status_contract(payload):
    data = bytes.fromhex(payload)
    status = decode_heater_status(data)
    result = parse_heater_exchange(exchange(data, ch=status.channel), 0x80, 0x0810, status.channel)
    assert result.ok and result.status == status
    assert (status.feedback_mv is None) == (data[2:4] == b"\xff\xff")


@pytest.mark.parametrize("payload", [
    "04 00 FF FF 00 00", "00 32 FF FF 00 01", "01 65 FF FF 00 01",
    "01 00 FF FF 08 02", "01 00 FF FF 00 03", "01 1E FF FF 00 00",
    "01 00 FF FF 01 01", "01 00 FF FF 00 02", "01 00",
])
def test_invalid_status(payload):
    with pytest.raises(ValueError):
        decode_heater_status(bytes.fromhex(payload))


@pytest.mark.parametrize("alter", [
    lambda frames: frames[1:],  # No ACK
    lambda frames: frames[:2],  # No DONE
    lambda frames: (frames[0], frames[2]),  # No DATA
    lambda frames: (frames[0], frames[1], frames[1], frames[2]),
    lambda frames: (frames[0], replace(frames[1], data=b"\x02\x00" + frames[1].data[2:]), frames[2]),
    lambda frames: (frames[0], replace(frames[1], data=frames[1].data[:-1]), frames[2]),
    lambda frames: (frames[0], response(1, b"\x07\xf0" + bytes(6)), *frames[1:]),
])
def test_reject_incomplete_or_ambiguous_exchange(alter):
    result = parse_heater_exchange(alter(exchange()), 0x80, 0x0810, 1)
    assert not result.ok and result.status is None


def test_runtime_node_channel_and_unrelated_frames():
    assert parse_heater_exchange(exchange(node=0x35), 0x35, 0x0810, 1).ok
    assert not parse_heater_exchange(exchange(), 0x35, 0x0810, 1).ok
    assert not parse_heater_exchange(exchange(), 0x80, 0x0810, 2).ok
    assert parse_heater_exchange(exchange(node=0x35) + exchange(), 0x80, 0x0810, 1).ok


def test_nack_and_f007_are_not_channel_status():
    nack = response(2, struct.pack("<HHI", 0x0810, 3, 0))
    result = parse_heater_exchange((exchange()[0], nack), 0x80, 0x0810, 1)
    assert not result.ok and "DEVICE_BUSY" in result.message
    frames = exchange(struct.pack("<HI", 1, 77), cmd=0xF007, ch=0)
    result = parse_heater_exchange(frames, 0x80, 0xF007, 0)
    assert not result.ok and "missing" in result.message
    assert result.status is None and result.metrics == ((1, 77),)
    assert not parse_heater_exchange(frames, 0x80, 0x0810, 1).ok


def test_discovery_uses_device_type_at_changed_address():
    payload = bytes([7, 1, 0, 4]) + bytes(14)
    frames = (response(1, bytes.fromhex("01 F0 00 00 00 00 00 00"), 0x8F),)
    frames += tuple(response(3, bytes([2, index | (0x80 if index == 2 else 0)])
                             + payload[index*6:index*6+6], 0x8F) for index in range(3))
    frames += (response(3, bytes.fromhex("01 01 F0 00 00 00 00 00"), 0x8F),)
    info = parse_system_scan_responders(frames)[0x8F]
    assert info["role"] == "Heater/Cooler" and info["channels"] == 4
    assert participant_key_for_info(0x8F, info) == "heater_cooler"
    assert participant_key_for_info(0x80, {"type_id": None}) is None


class FakePort:
    def __init__(self):
        self.sent = []
        self.active = 0
        self.peak = 0

    async def exchange(self, interface, frame, window, **kwargs):
        self.sent.append(frame)
        self.active += 1
        self.peak = max(self.peak, self.active)
        await asyncio.sleep(0)
        self.active -= 1
        return BroadcastExchangeResult(True, (frame,))


def test_sequential_poll_addresses_and_progress():
    async def run():
        port = FakePort()
        service = ConductorEmulatorService(port)
        progress = []
        async def update(done, found):
            progress.append(done)
        result = await service.sequential_poll(AdapterConfig(), progress=update)
        assert result.ok
        addresses = [parse_can_id(frame.arbitration_id).dst for frame in port.sent]
        expected = list(range(0x20, 0xA0))
        assert addresses == expected
        assert tuple(addresses) == SEQUENTIAL_POLL_ADDRESSES
        assert progress == list(range(1, 129))
    asyncio.run(run())


def test_serial_exchange_and_exact_command_bytes():
    async def run():
        port = FakePort()
        service = ConductorEmulatorService(port)
        await asyncio.gather(service.send_command("can0", 0x80, 0x0801, 1, 30),
                             service.send_command("can0", 0x80, 0x0810, 1, 0))
        assert port.peak == 1
        assert port.sent[0].data == bytes.fromhex("01 08 01 1E 00 00 00 00")
        assert port.sent[1].data == bytes.fromhex("10 08 01 00 00 00 00 00")
    asyncio.run(run())


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


def test_heater_ui_controls_and_mock_guard(app):
    parent = ConductorEmulatorView()
    panel = DeviceControlPanelDialog(0x80, {"type_id": 7, "channels": 4}, parent)
    sent = []
    parent.emulator_command_requested.connect(lambda *args: sent.append(args))
    power = next(b for b in panel.findChildren(QPushButton) if b.text().startswith("Set Power"))
    assert panel.ch_spin.maximum() == 3 and not power.isEnabled()
    panel.ch_spin.setValue(1)
    assert power.isEnabled()
    panel.param_spin.setValue(101)
    power.click()
    assert not sent
    panel.param_spin.setValue(30)
    power.click()
    assert sent == [(0x80, 0x0801, 1, 30)]
    parent.mock_mode_check.setChecked(True)
    power.click()
    assert len(sent) == 1
    panel.reject()


def test_view_unknown_feedback_and_reset(app):
    view = HeaterCoolerView()
    assert "unknown" in view.channel_cells[0].state_label.text()
    view.update_status(decode_heater_status(bytes.fromhex("01 00 FF FF 00 01")))
    text = view.channel_cells[1].state_label.text()
    assert "ENABLED" in text and "unavailable" in text
    view.update_identity({"addr": 0x35, "type_id": 7, "channels": 4})
    assert "unknown" in view.channel_cells[1].state_label.text()
    view.set_online(False)
    assert "unknown" in view.channel_cells[1].state_label.text()


def test_controller_updates_without_passive_monitor(app):
    from main import AppController
    async def run():
        controller = AppController()
        controller.discovery.discovered_nodes[0x80] = {"type_id": 7}
        participant = HeaterCoolerView()
        conductor = ConductorEmulatorView()
        class Workbench:
            def __init__(self):
                self.service = SimpleNamespace(config=AdapterConfig(), get_adapter_snapshot=lambda: None)
            def apply_current_config(self): return True
            def auto_file_logging_enabled(self): return False
        controller.window = SimpleNamespace(
            can_workbench_view=Workbench(), conductor_emulator_view=conductor,
            heater_cooler_view=participant,
            statusBar=lambda: SimpleNamespace(showMessage=lambda text: None))
        controller._scan_readiness_error = lambda *args: ""
        controller._record_active_command_frames = lambda frames: ()
        class Sender:
            async def send_command(self, *args):
                return BroadcastExchangeResult(True, exchange())
        controller.conductor_emulator = Sender()
        events = []
        conductor.device_log_received.connect(lambda node, decoded: events.append(decoded.frame_type))
        conductor.command_result_received.connect(lambda *args: events.append("SUMMARY"))
        await controller._run_emulator_command(0x80, 0x0810, 1, 0)
        assert "30%" in participant.channel_cells[1].state_label.text()
        from domain.dds240_decoder import decode_frame
        expected = [decode_frame(raw).frame_type for raw in exchange()] + ["SUMMARY"]
        assert events == expected
        for raw in exchange():
            controller.handle_can_frame_for_fluidics(SimpleNamespace(raw=raw, decoded=decode_frame(raw)))
        assert events == expected
    asyncio.run(run())


def test_reassigned_heater_does_not_enter_legacy_thermo_handler(app):
    from main import AppController
    from domain.dds240_decoder import decode_frame
    controller = AppController()
    controller.discovery.discovered_nodes[0x40] = {"type_id": 7}
    conductor = ConductorEmulatorView()
    controller.window = SimpleNamespace(conductor_emulator_view=conductor)
    def unexpected(*args):
        pytest.fail("Heater response routed into another executor")
    controller._handle_thermo_frames = unexpected
    controller._handle_fluidics_frames = unexpected
    raw = exchange(node=0x40)[1]
    controller.handle_can_frame_for_fluidics(SimpleNamespace(raw=raw, decoded=decode_frame(raw)))


def test_f007_does_not_complete_without_done():
    frames = exchange(struct.pack("<HI", 1, 77), cmd=0xF007, ch=0)
    result = parse_heater_exchange(frames[:2], 0x80, 0xF007, 0)
    assert not result.ok and result.metrics == ((1, 77),)
    assert "No complete" in result.message
