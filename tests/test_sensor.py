"""Offline Sensor bench checks: wire format, streaming, timeouts and Qt state."""
import asyncio
import os
import struct
from types import SimpleNamespace

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
import pytest
from PySide6.QtWidgets import QApplication

from application.conductor_emulator_service import ConductorEmulatorService, parse_system_scan_responders
from domain.can_frame import RawCanFrame
from domain.dds240_decoder import build_can_id, decode_frame
from domain.sensor import SensorTransaction, sensor_request, GET_MASK, SET_MASK, SEARCH, READ_STATE
from infrastructure.socketcan_broadcast import BroadcastExchangeResult
from main import AppController
from views.sensor_view import SensorView
from views.main_window import MainWindow, participant_key_for_info


def rx(kind, data, node=0x9F):
    return RawCanFrame(build_can_id(1, kind, 0x10, node), data)


def ack(command, node=0x9F):
    return rx(1, struct.pack("<H", command) + bytes(6), node)


def done(command, node=0x9F, selector=0):
    return rx(3, b"\x01" + struct.pack("<H", command) + bytes([selector]) + bytes(4), node)


def data(sequence, payload, node=0x9F):
    return rx(3, bytes([2, sequence]) + payload, node)


def snapshot(sequence, pair, node=0x9F):
    return data(sequence, bytes([0, 0, 0, pair, int(pair == 0), 0]), node)


def parse(command, frames, param=0):
    transaction = SensorTransaction(0x9F, command, param=param)
    for raw in frames:
        transaction.feed(raw)
    return transaction


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


def test_wire_layout_and_validation():
    assert sensor_request(0x90, GET_MASK).hex() == "2290000000000000"
    assert sensor_request(0x9F, SET_MASK, param=0x36).hex() == "2390003600000000"
    assert sensor_request(0x9F, SEARCH).hex() == "2490000000000000"
    assert sensor_request(0x9F, READ_STATE).hex() == "2590000000000000"
    assert sensor_request(0x9F, 0xF005, param=0x90).hex() == "05f0900000000000"
    assert sensor_request(0x9F, 0xF002, param=0x55AA).hex() == "02f000aa55000000"
    assert sensor_request(0x9F, 0xF006, param=0xDEAD).hex() == "06f000adde000000"
    for mask in (2, 4, 0x10, 0x20, 0x100000, -1):
        with pytest.raises(ValueError):
            sensor_request(0x90, SET_MASK, param=mask)
    for resource, param in ((1, 0), (0, 1)):
        with pytest.raises(ValueError):
            sensor_request(0x90, SEARCH, resource, param)


def test_search_streams_ready_and_detection_before_done():
    t = SensorTransaction(0x9F, SEARCH)
    t.feed(ack(SEARCH))
    t.feed(snapshot(0, 3))
    assert not t.terminal and not t.snapshot.found and t.message == "Search ready"
    t.feed(snapshot(0x81, 0))
    assert t.snapshot.found and not t.terminal and not t.ok
    t.feed(done(SEARCH))
    assert t.ok and t.terminal
    assert parse(SEARCH, (ack(SEARCH), snapshot(0x80, 0), done(SEARCH))).ok


@pytest.mark.parametrize("pair", range(4))
def test_fresh_read_all_raw_states(pair):
    result = parse(READ_STATE, (ack(READ_STATE), snapshot(0x80, pair), done(READ_STATE)))
    assert result.ok and result.snapshot.pair_state == pair
    assert result.snapshot.found == (pair == 0)
    assert result.snapshot.source == "Fresh GPIO read"


@pytest.mark.parametrize("frames", [
    (snapshot(0x80, 0), done(READ_STATE)),
    (ack(READ_STATE), snapshot(0, 0), done(READ_STATE)),
    (ack(READ_STATE), snapshot(0x80, 0), done(READ_STATE, selector=1)),
    (ack(READ_STATE), done(READ_STATE)),
    (ack(READ_STATE), snapshot(0x80, 0), done(SEARCH)),
    (ack(READ_STATE), snapshot(0x80, 0), done(READ_STATE), snapshot(0x80, 0)),
    (ack(READ_STATE), data(0x80, bytes([0, 0, 0, 3, 1, 0])), done(READ_STATE)),
    (ack(READ_STATE), rx(3, bytes.fromhex("02800000000001")), done(READ_STATE)),
])
def test_rejects_invalid_order_payload_or_terminal(frames):
    assert not parse(READ_STATE, frames).ok


def test_mask_identity_service_and_f005():
    frames = (ack(GET_MASK), data(0x80, struct.pack("<I", 0x36) + bytes(2)), done(GET_MASK))
    assert parse(GET_MASK, frames).mask == 0x36
    assert not parse(GET_MASK, frames[:-1]).ok
    assert not parse(GET_MASK, (ack(GET_MASK), data(0x80, struct.pack("<I", 2) + bytes(2)), done(GET_MASK))).ok
    blob = bytes([8, 1, 0, 20]) + bytes(range(12)) + bytes(2)
    identity = (ack(0xF001), *(data(seq, blob[i:i+6]) for seq, i in zip((0, 1, 0x82), (0, 6, 12))), done(0xF001))
    nodes = parse_system_scan_responders(identity)
    assert nodes[0x9F]["type_id"] == 8 and nodes[0x9F]["channels"] == 20
    assert nodes[0x9F]["uid"] == bytes(range(12)).hex().upper()
    incomplete = parse_system_scan_responders(identity[:2] + identity[-1:])
    assert incomplete[0x9F]["type_id"] is None
    assert parse(0xF005, (ack(0xF005), done(0xF005, node=0x90, selector=0x90)), param=0x90).ok
    assert not parse(0xF005, (ack(0xF005), done(0xF005, selector=0x90)), param=0x90).ok
    metrics = (ack(0xF007), *(data(0x80, struct.pack("<HI", n, n)) for n in range(1, 19)), done(0xF007))
    assert parse(0xF007, metrics).ok
    assert not parse(0xF007, metrics[:-2] + metrics[-1:]).ok


def test_unrelated_node_does_not_supply_snapshot():
    assert not parse(READ_STATE, (ack(READ_STATE), snapshot(0x80, 0, node=0x90), done(READ_STATE))).ok


def test_sensor_service_stream_callback_and_serialization():
    seen = []
    class Port:
        active = 0
        async def exchange(self, interface, frame, window_ms, **options):
            self.active += 1
            assert self.active == 1
            assert window_ms == 30000 and options["stop_after_done"] == SEARCH
            assert frame.data == sensor_request(0x9F, SEARCH)
            options["on_frame"](ack(SEARCH))
            options["on_frame"](snapshot(0, 3))
            await asyncio.sleep(0)
            assert len(seen) >= 2  # callbacks execute while exchange is still open
            self.active -= 1
            return BroadcastExchangeResult(True)
    async def run():
        service = ConductorEmulatorService(Port())
        await asyncio.gather(*(service.send_sensor_command("unused", 0x9F, SEARCH, window_ms=30000, on_frame=seen.append) for _ in range(2)))
    asyncio.run(run())
    assert len(seen) == 4


def test_sensor_view_is_read_only_and_response_derived(app):
    from PySide6.QtWidgets import QPushButton, QCheckBox, QSpinBox
    view = SensorView()
    assert view.node_id_label.text() == "------"
    assert view.pair_label.text() == "—"
    view.update_identity(dict(addr=0x9F, type_id=8, channels=20))
    assert not hasattr(view, "bench_mode")
    assert not hasattr(view, "command_requested")
    assert not view.findChildren(QPushButton)
    assert not view.findChildren(QCheckBox)
    assert not view.findChildren(QSpinBox)
    assert view.confirmed_mask is None
    frames = (ack(GET_MASK), data(0x80, struct.pack("<I", 0x36) + bytes(2)), done(GET_MASK))
    view.apply_result(parse(GET_MASK, frames), "DONE")
    assert view.confirmed_mask == 0x36
    assert view.channel_table.item(4, 2).text() == "installed / —"
    assert participant_key_for_info(0x9F, {"type_id": 8}) == "sensors"
    assert participant_key_for_info(0x90, {}) is None
    view.close()


def controller_fixture():
    controller = AppController()
    view = SensorView()
    info = dict(addr=0x9F, type_id=8, channels=20)
    view.update_identity(info)
    controller.discovery.discovered_nodes = {0x9F: info}
    controller._scan_readiness_error = lambda *_: ""
    controller._record_active_command_frames = lambda _: ()
    controller._emit_panel_exchange = lambda *_: None
    controller.window = SimpleNamespace(
        sensor_view=view,
        statusBar=lambda: SimpleNamespace(showMessage=lambda _: None),
        conductor_emulator_view=SimpleNamespace(
            mock_mode_enabled=lambda: False,
            command_result_received=SimpleNamespace(emit=lambda *_: None)),
        can_workbench_view=SimpleNamespace(
            apply_current_config=lambda: True,
            auto_file_logging_enabled=lambda: False,
            service=SimpleNamespace(config=SimpleNamespace(interface="unused"),
                                    get_adapter_snapshot=lambda: None)))
    return controller, view


def test_controller_live_search_and_timeout_retains_uncertainty(app):
    controller, view = controller_fixture()
    class Service:
        async def send_sensor_command(self, *args, **kwargs):
            assert kwargs["window_ms"] == 30000
            frames = (ack(SEARCH), snapshot(0, 3), snapshot(0x81, 0))
            for raw in frames:
                kwargs["on_frame"](raw)
            assert view.found_label.text().startswith("1")
            return BroadcastExchangeResult(True, frames)
    controller.conductor_emulator = Service()
    async def run():
        controller._sensor_pending.add(0x9F)
        view.begin_exchange(SEARCH)
        await controller._run_sensor_command(SensorTransaction(0x9F, SEARCH))
    asyncio.run(run())
    assert 0x9F in controller._sensor_unresolved
    assert view.unresolved_search
    controller._handle_sensor_late_response(done(SEARCH, node=0x90))
    assert controller._sensor_unresolved
    controller._handle_sensor_late_response(done(SEARCH))
    assert not controller._sensor_unresolved
    assert not view.unresolved_search
    view.close()


def test_controller_set_automatically_reads_back(app):
    controller, view = controller_fixture()
    calls = []
    class Service:
        async def send_sensor_command(self, interface, node, command, resource, param, **kwargs):
            calls.append(command)
            payload = (data(0x80, struct.pack("<I", 0x36) + bytes(2)),) if command == GET_MASK else ()
            frames = (ack(command), *payload, done(command))
            for raw in frames:
                kwargs["on_frame"](raw)
            return BroadcastExchangeResult(True, frames)
    controller.conductor_emulator = Service()
    async def run():
        await controller._run_sensor_command(SensorTransaction(0x9F, SET_MASK, param=0x36))
        await asyncio.sleep(0)
    asyncio.run(run())
    assert calls == [SET_MASK, GET_MASK]
    assert view.confirmed_mask == 0x36
    view.close()


def test_main_window_has_sensor_tab(app):
    window = MainWindow(SimpleNamespace())
    window.update_participants_from_nodes({0x9F: dict(addr=0x9F, type_id=8, channels=20)})
    assert window.sensor_view.current_node_id == 0x9F
    assert window.sensor_view.online
    assert window.tabs.tabText(window.participant_tab_indexes["sensors"]) == "Sensors"
    window.close()


def test_control_panel_f007_works_without_additional_sensor_mode(app):
    from views.conductor_emulator_view import ConductorEmulatorView, DeviceControlPanelDialog
    controller, view = controller_fixture()
    panel = ConductorEmulatorView()
    controller.window.conductor_emulator_view = panel
    panel.mock_mode_check.setChecked(False)
    panel.emulator_command_requested.connect(controller.handle_emulator_command)
    dialog = DeviceControlPanelDialog(0x9F, {"type_id": 8}, panel)
    sent = []
    class Service:
        async def send_sensor_command(self, interface, node, command, resource, param, **kwargs):
            sent.append((node, command, resource, param))
            frames = (ack(command), *(data(0x80, struct.pack("<HI", n, n)) for n in range(1, 19)), done(command))
            for raw in frames:
                kwargs["on_frame"](raw)
            return BroadcastExchangeResult(True, frames)
    controller.conductor_emulator = Service()
    # Even an unresolved Sensor search must not introduce a new permission
    # requirement for the ecosystem's common service command.
    controller._sensor_unresolved[0x9F] = SensorTransaction(0x9F, SEARCH)
    async def run():
        dialog._make_sender(0xF007, False, False)()
        await asyncio.sleep(0)
    asyncio.run(run())
    log = dialog.console.toPlainText()
    assert "TX: cmd=0xF007" in log
    assert "NOT SENT" not in log and "DONE" in log
    assert sent == [(0x9F, 0xF007, 0, 0)]
    assert view.stats_table.rowCount() == 18
    assert not controller._sensor_pending
    dialog.close()
    panel.close()
    view.close()


def test_sensor_does_not_change_common_discovery_entry_points(app):
    controller, view = controller_fixture()
    controller._sensor_pending.add(0x9F)
    controller._sensor_unresolved[0x9F] = SensorTransaction(0x9F, SEARCH)
    calls = []
    async def scan():
        calls.append("scan")
    async def poll():
        calls.append("poll")
    controller._run_scan_task = scan
    controller._run_sequential_poll_task = poll
    async def run():
        controller.handle_scan()
        controller.handle_sequential_poll()
        await asyncio.gather(controller._scan_task, controller._seq_poll_task)
    asyncio.run(run())
    assert calls == ["scan", "poll"]
    view.close()


def test_controller_f007_uses_sensor_exchange_and_displays_all_metrics(app):
    controller, view = controller_fixture()
    reported = []
    controller.window.conductor_emulator_view.command_result_received.emit = lambda *args: reported.append(args)
    class Service:
        async def send_sensor_command(self, interface, node, command, resource, param, **kwargs):
            assert node == 0x9F and command == 0xF007 and resource == param == 0
            frames = (ack(command), *(data(0x80, struct.pack("<HI", n, n * 100)) for n in range(1, 19)), done(command))
            for raw in frames:
                kwargs["on_frame"](raw)
            return BroadcastExchangeResult(True, frames)
    controller.conductor_emulator = Service()
    asyncio.run(controller._run_sensor_command(SensorTransaction(0x9F, 0xF007)))
    assert view.stats_table.rowCount() == 18
    assert view.stats_table.item(0, 1).text() == "100"
    assert reported[-1] == (0x9F, "DONE")
    view.close()


@pytest.mark.parametrize("command, key", [(0xF002, 0), (0xF002, 0x1234),
                                         (0xF002, 0x55AA), (0xF006, 0),
                                         (0xF006, 0x1234), (0xF006, 0xDEAD)])
def test_protected_key_is_transmitted_unchanged(command, key):
    sent = []
    class Port:
        async def exchange(self, interface, frame, window_ms, **options):
            sent.append(frame)
            return BroadcastExchangeResult(True)
    async def run():
        service = ConductorEmulatorService(Port())
        await service.send_command("unused", 0x9F, command, 0, key)
        await service.send_sensor_command("unused", 0x9F, command, 0, key)
    asyncio.run(run())
    # Sensor must have exactly the same key bytes as the existing common path.
    assert sent[0].data == sent[1].data
    assert sent[1].data[3:5] == struct.pack("<H", key)
    assert sent[1].data[5:] == bytes(3)


@pytest.mark.parametrize("command", [0xF002, 0xF006])
@pytest.mark.parametrize("key, accepted", [(0x1234, True), (0, True), (0x55AA, False)])
def test_sensor_and_fluidics_panels_use_same_key_prompt(app, monkeypatch, command, key, accepted):
    from PySide6.QtWidgets import QInputDialog
    from views.conductor_emulator_view import ConductorEmulatorView, DeviceControlPanelDialog
    prompts = []
    def enter_key(*args):
        prompts.append(args[1:])
        return key, accepted
    monkeypatch.setattr(QInputDialog, "getInt", enter_key)
    panel = ConductorEmulatorView()
    dialog = DeviceControlPanelDialog(0x9F, {"type_id": 8}, panel)
    fluidics = DeviceControlPanelDialog(0x30, {"type_id": 3}, panel)
    panel_sent = []
    panel.emulator_command_requested.connect(lambda *args: panel_sent.append(args))
    dialog._make_sender(command, False, False)()
    fluidics._make_sender(command, False, False)()
    assert prompts[0] == prompts[1]
    assert panel_sent == ([(0x9F, command, 0, key), (0x30, command, 0, key)] if accepted else [])
    fluidics.close()
    dialog.close()
    panel.close()


@pytest.mark.parametrize("command", [0xF002, 0xF006])
def test_invalid_key_nack_never_becomes_success(command):
    frames = (ack(command), rx(2, struct.pack("<HH", command, 4) + bytes(4)))
    result = parse(command, frames, param=0x1234)
    assert result.terminal and not result.ok
    assert "INVALID_KEY" in result.message


def test_sensor_domain_commands_live_in_existing_emulator_panel(app):
    from PySide6.QtWidgets import QPushButton
    from views.conductor_emulator_view import ConductorEmulatorView, DeviceControlPanelDialog
    panel = ConductorEmulatorView()
    dialog = DeviceControlPanelDialog(0x9F, {"type_id": 8}, panel)
    sent = []
    panel.emulator_command_requested.connect(lambda *args: sent.append(args))
    for code in (GET_MASK, SET_MASK, SEARCH, READ_STATE):
        assert any(f"0x{code:04X}" in b.text() for b in dialog.findChildren(QPushButton))
    dialog.param_spin.setValue(0x36)
    dialog._make_sender(GET_MASK, False, False)()
    dialog._make_sender(SET_MASK, False, True)()
    dialog._make_sender(SEARCH, False, False)()
    dialog._make_sender(READ_STATE, False, False)()
    assert sent == [(0x9F, GET_MASK, 0, 0), (0x9F, SET_MASK, 0, 0x36),
                    (0x9F, SEARCH, 0, 0), (0x9F, READ_STATE, 0, 0)]
    dialog.param_spin.setValue(2)
    dialog._make_sender(SET_MASK, False, True)()
    assert len(sent) == 4
    assert dialog.sensor_capture_seconds.value() == 30
    dialog.close()
    panel.close()


def test_sensor_search_capture_setting_is_read_from_emulator_panel(app):
    from views.conductor_emulator_view import ConductorEmulatorView, DeviceControlPanelDialog
    controller, view = controller_fixture()
    panel = ConductorEmulatorView()
    panel.mock_mode_check.setChecked(False)
    controller.window.conductor_emulator_view = panel
    dialog = DeviceControlPanelDialog(0x9F, {"type_id": 8}, panel)
    panel._active_dialogs[0x9F] = dialog
    dialog.sensor_capture_seconds.setValue(45)
    panel.emulator_command_requested.connect(controller.handle_emulator_command)
    windows = []
    class Service:
        async def send_sensor_command(self, *args, **kwargs):
            windows.append(kwargs["window_ms"])
            frames = (ack(SEARCH), snapshot(0x80, 0), done(SEARCH))
            for raw in frames:
                kwargs["on_frame"](raw)
            return BroadcastExchangeResult(True, frames)
    controller.conductor_emulator = Service()
    async def run():
        dialog._make_sender(SEARCH, False, False)()
        await asyncio.sleep(0)
    asyncio.run(run())
    assert windows == [45000]
    assert view.source_label.text() == "Initial detection"
    assert not controller._sensor_pending
    dialog.close()
    panel.close()
    view.close()
