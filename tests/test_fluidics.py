"""Offline regressions for the unified Fluidics executor contract."""
import asyncio
import os
import struct
from types import SimpleNamespace

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
import pytest
from PySide6.QtWidgets import QApplication

from application.conductor_emulator_service import (
    ConductorEmulatorService, parse_system_scan_responders, SEQUENTIAL_POLL_ADDRESSES,
)
from domain.can_frame import RawCanFrame
from domain.dds240_decoder import build_can_id, decode_frame
from domain.common_services import parse_service_exchange
from infrastructure.socketcan_broadcast import BroadcastExchangeResult
from main import AppController
from views.participant_views import FluidicsView
from views.conductor_emulator_view import ConductorEmulatorView, DeviceControlPanelDialog


def rx(kind, data, node=0x3F):
    return RawCanFrame(build_can_id(1, kind, 0x10, node), data)


def exchange(command, payloads=(), sequences=(), node=0x3F, selector=0, reply_node=None):
    return (
        rx(1, struct.pack("<H", command) + bytes(6), node),
        *(rx(3, bytes([2, seq]) + payload, node) for seq, payload in zip(sequences, payloads)),
        rx(3, b"\x01" + struct.pack("<H", command) + bytes([selector]) + bytes(4),
           node if reply_node is None else reply_node),
    )


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


@pytest.mark.parametrize("command", [0xF001, 0xF004])
def test_fragment_sequence_and_missing_data(command):
    uid = bytes(range(12))
    blob = bytes([3, 1, 0, 16]) + uid + bytes(2) if command == 0xF001 else uid
    seq = (0, 1, 0x82) if command == 0xF001 else (0, 0x81)
    frames = exchange(command, [blob[i:i+6] for i in range(0, len(blob), 6)], seq)
    assert parse_service_exchange(frames, 0x3F, command).uid == uid
    assert not parse_service_exchange(frames[:-2] + frames[-1:], 0x3F, command).ok
    assert not parse_service_exchange((frames[0], frames[2], frames[1], *frames[3:]), 0x3F, command).ok
    if command == 0xF001:
        assert parse_system_scan_responders(frames)[0x3F]["uid"] == uid.hex().upper()
        incomplete = parse_system_scan_responders(frames[:-2] + frames[-1:])[0x3F]
        assert incomplete["type_id"] is None
        assert "Incomplete" in incomplete["status"]


def test_f007_independent_records_and_concurrent_run_done():
    frames = exchange(0xF007, [struct.pack("<HI", n, n * 10) for n in range(1, 19)], [0x80] * 18)
    run_done = exchange(0x0201, selector=2)[-1]
    result = parse_service_exchange(frames[:3] + (run_done,) + frames[3:], 0x3F, 0xF007)
    assert result.ok and len(result.metrics) == 18
    assert not parse_service_exchange(frames[:-2] + frames[-1:], 0x3F, 0xF007).ok
    assert not parse_service_exchange(frames[:2] + frames[1:], 0x3F, 0xF007).ok


def test_f005_ack_old_done_new_and_poll_range():
    frames = exchange(0xF005, node=0x30, selector=0x3F, reply_node=0x3F)
    assert parse_service_exchange(frames, 0x30, 0xF005, 0x3F).ok
    assert not parse_service_exchange(exchange(0xF005, node=0x30, selector=0x3F), 0x30, 0xF005, 0x3F).ok
    assert set(range(0x30, 0x40)) <= set(SEQUENTIAL_POLL_ADDRESSES)


def test_wire_payloads_without_bus():
    captures = []
    class Port:
        async def exchange(self, interface, frame, window_ms, **options):
            captures.append(frame)
            return BroadcastExchangeResult(True)
    async def run():
        service = ConductorEmulatorService(Port())
        await service.send_command("unused", 0x3F, 0x0201, 12, 2000)
        await service.send_command("unused", 0x30, 0xF005, 0, 0x3F)
    asyncio.run(run())
    assert captures[0].data.hex() == "01020cd007000000"
    assert captures[1].data.hex() == "05f03f0000000000"
    assert all(frame.is_extended_id and frame.dlc == 8 for frame in captures)


def test_output_evidence_at_reassigned_address(app):
    view = FluidicsView()
    view.update_identity({"addr": 0x3F, "type_id": 3})
    controller = SimpleNamespace(
        window=SimpleNamespace(fluidics_view=view),
        discovery=SimpleNamespace(discovered_nodes={0x3F: {"type_id": 3}}))
    def feed(raw):
        decoded = decode_frame(raw)
        AppController._handle_fluidics_frames(controller, decoded.id_fields, decoded, raw)
    original = view.channel_cells[2].state_label.text()
    feed(RawCanFrame(build_can_id(0, 0, 0x3F, 0x10), bytes.fromhex("010202d007000000")))
    assert view.channel_cells[2].state_label.text() == original
    feed(rx(2, bytes.fromhex("0102030000000000")))
    assert view.channel_cells[2].state_label.text() == original
    assert "NACK" in view.exchange_label.text()
    feed(exchange(0x0203, selector=2)[-1])
    assert "STOP completed" in view.channel_cells[2].state_label.text()
    feed(exchange(0x0202, selector=2)[-1])
    assert "current state unknown" in view.channel_cells[2].state_label.text()
    assert view.channel_cells[2].level.value() == 0
    feed(exchange(0x0201, selector=2, node=0x30)[-1])
    assert "START confirmed" in view.channel_cells[2].state_label.text()
    feed(exchange(0xF002)[-1])
    assert all("reset" in cell.state_label.text() for cell in view.channel_cells)
    view.close()


def test_fluidics_node_range_in_panel(app):
    panel = ConductorEmulatorView()
    dialog = DeviceControlPanelDialog(0x30, {"type_id": 3}, panel)
    sent = []
    panel.emulator_command_requested.connect(lambda *args: sent.append(args))
    for value in (0x2F, 0x40, 0x7F):
        dialog.param_spin.setValue(value)
        dialog._make_sender(0xF005, False, True)()
    assert not sent
    for value in (0x30, 0x3F):
        dialog.param_spin.setValue(value)
        dialog._make_sender(0xF005, False, True)()
    assert [args[3] for args in sent] == [0x30, 0x3F]
    dialog.close()
    panel.close()


def test_controller_moves_panel_only_after_confirmed_f005(app):
    panel = ConductorEmulatorView()
    info = {"addr": 0x30, "type_id": 3}
    dialog = DeviceControlPanelDialog(0x30, info, panel)
    panel._active_dialogs[0x30] = dialog
    view = FluidicsView()
    view.update_identity(info)
    results = []
    panel.command_result_received.connect(lambda *args: results.append(args))
    controller = AppController()
    controller.discovery.discovered_nodes = {0x30: info}
    controller._scan_readiness_error = lambda *_: ""
    controller._record_active_command_frames = lambda _: ()
    controller._emit_panel_exchange = lambda *_: None
    controller._apply_scan_nodes = lambda nodes: view.update_identity(nodes[0x3F])
    controller.window = SimpleNamespace(
        conductor_emulator_view=panel, fluidics_view=view, heater_cooler_view=None,
        statusBar=lambda: SimpleNamespace(showMessage=lambda _: None),
        can_workbench_view=SimpleNamespace(
            apply_current_config=lambda: True,
            auto_file_logging_enabled=lambda: False,
            service=SimpleNamespace(config=SimpleNamespace(interface="unused"),
                                    get_adapter_snapshot=lambda: None,
                                    monitor=SimpleNamespace(is_running=True))))
    calls = []
    class Service:
        async def send_command(self, *args, **kwargs):
            calls.append(kwargs)
            if len(calls) == 1:
                return BroadcastExchangeResult(True, exchange(0xF005, node=0x30, selector=0x3F))
            return BroadcastExchangeResult(True, exchange(0xF005, node=0x30, selector=0x3F, reply_node=0x3F))
    controller.conductor_emulator = Service()
    async def run():
        await controller._run_emulator_command(0x30, 0xF005, 0, 0x3F)
        assert dialog.node_id == 0x30
        await controller._run_emulator_command(0x30, 0xF005, 0, 0x3F)
    asyncio.run(run())
    assert dialog.node_id == view.current_node_id == 0x3F
    assert 0x30 not in controller.discovery.discovered_nodes
    assert panel._active_dialogs[0x3F] is dialog
    assert results[-1] == (0x3F, "CHECK 0xF005 SRV_SET_NODE_ID: DONE")
    assert calls == [{"window_ms": 1000, "complete_response": True}] * 2
    dialog.close()
    panel.close()
    view.close()
