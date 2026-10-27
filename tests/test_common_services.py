"""Shared service parsing/logging; no physical CAN traffic."""

import asyncio
from dataclasses import replace
import struct
from types import MappingProxyType, SimpleNamespace

import pytest
from PySide6.QtWidgets import QApplication

from domain.can_frame import RawCanFrame
from domain.common_services import (
    PassiveServiceFilter, ServiceDefinition, parse_service_exchange,
)
from domain.dds240_decoder import build_can_id, decode_frame
from domain.sensor import SensorTransaction
from infrastructure.socketcan_broadcast import BroadcastExchangeResult
from views.executor_log import ExecutorLog, format_service_result


def rx(node, kind, payload):
    return RawCanFrame(build_can_id(1, kind, 0x10, node), payload)


def exchange(node, command, *, param=0, blob=b"", sequences=()):
    request = struct.pack("<H", command) + bytes([param if command == 0xF005 else 0]) + bytes(5)
    return (
        RawCanFrame(build_can_id(0, 0, node, 0x10), request),
        rx(node, 1, struct.pack("<H", command) + bytes(6)),
        *(rx(node, 3, bytes([2, sequence]) + blob[index * 6:index * 6 + 6])
          for index, sequence in enumerate(sequences)),
        rx(param if command == 0xF005 else node, 3,
           b"\x01" + struct.pack("<H", command) + bytes([param if command == 0xF005 else 0]) + bytes(4)),
    )


def status(node, base=100):
    return exchange(node, 0xF007, blob=b"".join(struct.pack("<HI", key, base + key)
                                              for key in range(1, 19)), sequences=(0x80,) * 18)


@pytest.mark.parametrize("node,type_id,channels", [(0x30, 3, 16), (0x40, 2, 8), (0x90, 8, 20)])
@pytest.mark.parametrize("command", [0xF001, 0xF002, 0xF003, 0xF004, 0xF005, 0xF006, 0xF007])
def test_common_services_for_three_executor_families(node, type_id, channels, command):
    uid = bytes(range(12))
    blob, sequences = b"", ()
    if command == 0xF001:
        blob, sequences = bytes([type_id, 1, 0, channels]) + uid + bytes(2), (0, 1, 0x82)
    elif command == 0xF004:
        blob, sequences = uid, (0, 0x81)
    frames = (status(node) if command == 0xF007 else
              exchange(node, command, param=node + 1, blob=blob, sequences=sequences))
    result = parse_service_exchange(frames, node, command, node + 1,
                                    device_type=type_id, channels=channels)
    assert result.ok and result.message == "DONE"
    if command in (0xF001, 0xF004):
        assert result.uid == uid
    if command == 0xF001:
        assert result.identity["channels"] == channels
    if command == 0xF007:
        assert dict(result.metrics)[1] == 101
    log = ExecutorLog(node, device_type=type_id, channels=channels)
    rows = [log.format(decode_frame(frame)) for frame in frames]
    assert all(row is not None for row in rows)
    assert log.service.result().ok
    assert format_service_result(command, result).startswith(f"CHECK 0x{command:04X}")


@pytest.mark.parametrize("alter", [
    lambda f: (f[0], *f[2:]),  # Missing ACK.
    lambda f: f[:-1],
    lambda f: (f[0], f[1], f[3], f[2], f[4]),
    lambda f: (*f, f[-1]),
    lambda f: (f[0], replace(f[1], data=f[1].data[:7] + b"\x01"), *f[2:]),
    lambda f: (*f[:-1], replace(f[-1], data=f[-1].data[:7] + b"\x01")),
    lambda f: (f[0], f[1], replace(f[2], data=f[2].data[:-1]), *f[3:]),
])
def test_invalid_uid_captures_fail_without_inventing_identity(alter):
    frames = exchange(0x90, 0xF004, blob=bytes(range(12)), sequences=(0, 0x81))
    result = parse_service_exchange(alter(frames), 0x90, 0xF004)
    assert not result.ok and result.uid is None


def test_registry_can_extend_parser_without_changing_panel_formatter(monkeypatch):
    from domain import common_services
    monkeypatch.setattr(common_services, "SERVICES", MappingProxyType({
        **common_services.SERVICES, 0xF008: ServiceDefinition((0x80,), lambda blob: {"uid": blob})}))
    frames = exchange(0x30, 0xF008, blob=b"ABCDEF", sequences=(0x80,))
    result = parse_service_exchange(frames, 0x30, 0xF008)
    assert result.ok and result.uid == b"ABCDEF"
    # Existing formatter needs no command-specific branch.
    assert "UID=414243444546" in format_service_result(0xF008, result)


def test_log_filters_addresses_and_does_not_decode_unscoped_data():
    log = ExecutorLog(0x90)
    frames = status(0x90)
    assert log.format(decode_frame(status(0x30)[2])) is None
    raw = log.format(decode_frame(frames[2]))
    assert "data=010065000000" in raw and "RX_TOTAL" not in raw
    for frame in frames[:2]:
        log.format(decode_frame(frame))
    parsed = log.format(decode_frame(frames[2]))
    assert "data=010065000000" in parsed and "metric=0x0001 RX_TOTAL=101" in parsed
    duplicate = log.format(decode_frame(frames[2]))
    assert "validation=Duplicate" in duplicate and "RX_TOTAL=101" not in duplicate


def test_passive_filter_retains_domain_done_and_tracks_f005_reply_address():
    filtered = PassiveServiceFilter()
    frames = exchange(0x30, 0xF005, param=0x3F)
    assert all(not filtered.consumes(decode_frame(frame)) for frame in frames)
    filtered.expect(0x30, 0xF005, 0x3F)
    assert all(filtered.consumes(decode_frame(frame)) for frame in frames)
    assert not filtered.contexts
    domain_done = rx(0x30, 3, bytes.fromhex("01 01 02 00 00 00 00 00"))
    assert not filtered.consumes(decode_frame(domain_done))


def test_filter_handles_multiple_queued_owners_and_cancelled_send():
    filtered = PassiveServiceFilter()
    first, second = status(0x30), status(0x90)
    a, b = filtered.expect(0x30, 0xF007), filtered.expect(0x90, 0xF007)
    filtered.capture_complete(a, first)
    filtered.capture_complete(b, second)
    for pair in zip(first, second):
        assert all(filtered.consumes(decode_frame(frame)) for frame in pair)
    assert not filtered.contexts and not filtered.expected
    unsent = filtered.expect(0x90, 0xF007)
    filtered.capture_complete(unsent, ())
    assert all(not filtered.consumes(decode_frame(frame)) for frame in second)
    cancelled = filtered.expect(0x90, 0xF007)
    filtered.cancel(cancelled)
    assert all(not filtered.consumes(decode_frame(frame)) for frame in second)


def test_unknown_metric_keeps_its_id_value_and_raw_bytes_in_log():
    log = ExecutorLog(0x90)
    for frame in status(0x90)[:-1]:
        log.format(decode_frame(frame))
    unknown = rx(0x90, 3, b"\x02\x80" + struct.pack("<HI", 0x1234, 987))
    text = log.format(decode_frame(unknown))
    assert "data=3412DB030000" in text
    assert "metric=0x1234 0x1234=987" in text


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


@pytest.mark.parametrize("type_id", range(1, 9))
@pytest.mark.parametrize("command", [0xF002, 0xF006])
def test_invalid_service_key_has_visible_feedback_for_every_panel(app, type_id, command):
    from domain.executor_profiles import EXECUTOR_PROFILES
    from views.conductor_emulator_view import ConductorEmulatorView, DeviceControlPanelDialog
    profile = EXECUTOR_PROFILES[type_id]
    node = profile.address_base
    parent = ConductorEmulatorView()
    panel = DeviceControlPanelDialog(node, {"type_id": type_id, "channels": profile.channels}, parent)
    assert panel.service_rejection.isHidden()
    parent.device_log_received.emit(node, decode_frame(
        rx(node, 1, struct.pack("<H", command) + bytes(6))))
    assert panel.service_rejection.isHidden()  # ACK alone is not a rejection.
    parent.device_log_received.emit(node, decode_frame(
        rx(node, 2, struct.pack("<HH", command, 4) + bytes(4))))
    assert not panel.service_rejection.isHidden()
    message = panel.service_rejection_label.text()
    assert "Ключ не принят" in message
    assert f"0x{command:04X}" in message and "0x0004" in message
    # A later successful poll must not silently erase the rejection.
    for raw in status(node):
        parent.device_log_received.emit(node, decode_frame(raw))
    assert not panel.service_rejection.isHidden()
    assert panel.service_rejection_label.text() == message
    panel.close()
    parent.close()


def test_service_rejection_ignores_foreign_and_malformed_nack(app):
    from views.conductor_emulator_view import ConductorEmulatorView, DeviceControlPanelDialog
    parent = ConductorEmulatorView()
    panel = DeviceControlPanelDialog(0x90, {"type_id": 8}, parent)
    foreign = rx(0x91, 2, bytes.fromhex("02 F0 04 00 00 00 00 00"))
    parent.device_log_received.emit(0x90, decode_frame(foreign))
    assert panel.service_rejection.isHidden()
    parent.device_log_received.emit(0x90, decode_frame(
        rx(0x90, 1, bytes.fromhex("02 F0 00 00 00 00 00 00"))))
    parent.device_log_received.emit(0x90, decode_frame(
        rx(0x90, 2, bytes.fromhex("02 F0 04 00 01 00 00 00"))))
    assert panel.service_rejection.isHidden()
    panel.close()
    parent.close()


@pytest.mark.parametrize("type_id", range(1, 9))
@pytest.mark.parametrize("command,key", [(0xF002, 0x55AA), (0xF006, 0xDEAD)])
@pytest.mark.parametrize("reply", ["done", "nack", "no_done", "transport_failure"])
def test_reset_effects_are_common_across_every_executor(app, type_id, command, key, reply):
    from domain.adapter_models import AdapterConfig
    from domain.common_services import ServiceResult
    from main import AppController
    from views.conductor_emulator_view import DeviceControlPanelDialog
    from views.main_window import MainWindow, PARTICIPANT_BY_DEVICE_TYPE
    controller = AppController()
    window = MainWindow(SimpleNamespace())
    controller.window = window
    node = {1: 0x20, 2: 0x40, 3: 0x30, 4: 0x50,
            5: 0x60, 6: 0x70, 7: 0x80, 8: 0x90}[type_id]
    other = 0xA0
    info = dict(addr=node, type_id=type_id, uid="identity", fw_version="1.0")
    controller.discovery.discovered_nodes = {
        node: info, other: dict(addr=other, type_id=99, uid="unaffected", fw_version="1.0")}
    controller._apply_scan_nodes(controller.discovery.discovered_nodes)
    controller._set_health_polling(True)
    client = controller.health_monitor.clients[node]
    client.result = ServiceResult(True, "DONE", metrics=((1, 5),))
    view = window.participant_views[PARTICIPANT_BY_DEVICE_TYPE[type_id]]
    view.apply_can_status(node, client.result)
    dialog = DeviceControlPanelDialog(node, info, window.conductor_emulator_view)
    window.conductor_emulator_view._active_dialogs[node] = dialog
    if type_id == 2:
        dialog.thermo_bench_mode.setChecked(True)
        dialog.temp_poll_checkbox.setChecked(True)
    dialog.poll_checkbox.setChecked(True)
    controller._sensor_unresolved[node] = object()
    controller._sensor_readback_expected[node] = 3
    controller._health_domain_pending[node] = 0x1234
    frames = exchange(node, command)
    if reply == "nack":
        frames = frames[:-1] + (rx(node, 2, struct.pack("<HHI", command, 4, 0)),)
    elif reply == "no_done":
        frames = frames[:-1]
    class Sender:
        async def send_command(self, *args, **kwargs):
            return BroadcastExchangeResult(reply != "transport_failure", frames,
                                           error="transport failed" if reply == "transport_failure" else "")
        async def send_sensor_command(self, *args, **kwargs):
            for raw in frames:
                kwargs["on_frame"](raw)
            return await self.send_command(*args, **kwargs)
    controller.conductor_emulator = Sender()
    controller._scan_readiness_error = lambda *args: ""
    controller._record_active_command_frames = lambda raw: ()
    window.can_workbench_view = SimpleNamespace(
        apply_current_config=lambda: True, auto_file_logging_enabled=lambda: False,
        service=SimpleNamespace(config=AdapterConfig(), get_adapter_snapshot=lambda: None))
    async def run():
        if type_id == 8:
            await controller._run_sensor_command(SensorTransaction(node, command, param=key))
        elif type_id == 2:
            await controller._run_thermo_command(node, command, 0, key)
        else:
            await controller._run_emulator_command(node, command, 0, key)
    asyncio.run(run())
    if reply == "done":
        assert not dialog.reset_feedback.isHidden()
        assert dialog._reset_identity_pending
        assert "ещё не подтверждена" in dialog.reset_feedback_label.text()
        assert node not in controller.discovery.discovered_nodes
        assert node not in controller.health_monitor.clients
        assert window.conductor_emulator_view.responders_table.rowCount() == 1
        assert window.conductor_emulator_view.health_table.rowCount() == 1
        assert view.stats_table.rowCount() == 0 and not view.online
        assert not dialog.poll_timer.isActive() and not dialog.poll_checkbox.isChecked()
        if type_id == 2:
            assert not dialog.temp_poll_timer.isActive()
        assert node not in controller._sensor_unresolved
        assert node not in controller._sensor_readback_expected
        assert node not in controller._health_domain_pending
        # Only rediscovery confirms this identity and creates a fresh client.
        controller.discovery.discovered_nodes[node] = info
        controller._apply_scan_nodes(controller.discovery.discovered_nodes)
        assert not dialog._reset_identity_pending
        assert "UID совпадает" in dialog.reset_feedback_label.text()
        assert controller.health_monitor.clients[node] is not client
        assert controller.health_monitor.clients[node].result is None
        assert view.online
    else:
        assert dialog.reset_feedback.isHidden()
        assert not dialog._reset_identity_pending
        assert controller.discovery.discovered_nodes[node] == info
        assert controller.health_monitor.clients[node] is client
        assert window.conductor_emulator_view.responders_table.rowCount() == 2
        assert view.online
    assert other in controller.discovery.discovered_nodes
    assert other in controller.health_monitor.clients
    dialog.close()
    window.close()


def test_reset_feedback_requires_uid_and_follows_rediscovered_address(app):
    from views.conductor_emulator_view import ConductorEmulatorView, DeviceControlPanelDialog
    parent = ConductorEmulatorView()
    uid = "35FF70063354423536481551"
    dialog = DeviceControlPanelDialog(0x91, {"type_id": 8, "uid": uid}, parent)
    parent._active_dialogs[0x91] = dialog
    dialog.begin_reset_feedback(0xF006)
    parent.update_responders({0x91: {"type_id": 8, "uid": "other"}})
    assert dialog._reset_identity_pending
    parent.update_responders({0x90: {"type_id": 7, "uid": uid}})
    assert dialog._reset_identity_pending
    scanned = []
    parent.system_scan_requested.connect(lambda: scanned.append(True))
    dialog.reset_scan_button.click()
    assert scanned == [True]
    parent.update_responders({0x90: {"type_id": 8, "uid": uid}})
    assert not dialog._reset_identity_pending
    assert dialog.node_id == 0x90
    assert parent._active_dialogs[0x90] is dialog
    assert 0x91 not in parent._active_dialogs
    assert "UID совпадает" in dialog.reset_feedback_label.text()
    dialog.close()
    parent.close()


def test_reset_without_prior_uid_never_confirms_same_board(app):
    from views.conductor_emulator_view import ConductorEmulatorView, DeviceControlPanelDialog
    parent = ConductorEmulatorView()
    dialog = DeviceControlPanelDialog(0x90, {"type_id": 8}, parent)
    parent._active_dialogs[0x90] = dialog
    dialog.begin_reset_feedback(0xF002)
    parent.update_responders({0x90: {"type_id": 8, "uid": "new"}})
    assert dialog._reset_identity_pending
    assert "не подтверждено" in dialog.reset_feedback_label.text()
    dialog.close()
    parent.close()


@pytest.mark.parametrize("delayed_passive", [False, True])
@pytest.mark.parametrize("key,node,type_id", [("fluidics", 0x30, 3), ("thermo", 0x40, 2), ("sensors", 0x90, 8)])
def test_panels_share_detailed_f007_and_summary_follows_wire_done(app, key, node, type_id, delayed_passive):
    from domain.adapter_models import AdapterConfig
    from main import AppController
    from views.conductor_emulator_view import DeviceControlPanelDialog
    from views.main_window import MainWindow
    window = MainWindow(SimpleNamespace())
    controller = AppController()
    info = dict(addr=node, type_id=type_id)
    controller.discovery.discovered_nodes = {node: info}
    view = window.participant_views[key]
    view.update_identity(info)
    panel = DeviceControlPanelDialog(node, info, window.conductor_emulator_view)
    frames = status(node)
    def passive():
        for raw in frames:
            controller.handle_can_frame_for_fluidics(SimpleNamespace(raw=raw, decoded=decode_frame(raw)))
    class Sender:
        async def send_command(self, *args, **kwargs):
            if not delayed_passive:
                passive()
            return BroadcastExchangeResult(True, frames)
        async def send_sensor_command(self, *args, **kwargs):
            if not delayed_passive:
                passive()
            for raw in frames:
                kwargs["on_frame"](raw)
            return BroadcastExchangeResult(True, frames)
    controller.conductor_emulator = Sender()
    controller._scan_readiness_error = lambda *args: ""
    controller._record_active_command_frames = lambda frames: ()  # Listen owns Workbench.
    controller._handle_fluidics_frames = lambda *args: None
    controller._handle_scanner_frames = lambda *args: None
    controller._handle_lld_frames = lambda *args: None
    workbench = SimpleNamespace(
        apply_current_config=lambda: True, auto_file_logging_enabled=lambda: False,
        service=SimpleNamespace(config=AdapterConfig(), get_adapter_snapshot=lambda: None,
                                monitor=SimpleNamespace(is_running=True)))
    controller.window = SimpleNamespace(
        conductor_emulator_view=window.conductor_emulator_view,
        participant_views=window.participant_views, can_workbench_view=workbench,
        fluidics_view=window.fluidics_view, heater_cooler_view=window.heater_cooler_view,
        thermo_view=window.thermo_view, sensor_view=window.sensor_view,
        statusBar=lambda: SimpleNamespace(showMessage=lambda text: None))
    async def run():
        if type_id == 2:
            await controller._run_thermo_command(node, 0xF007, 0, 0)
        elif type_id == 8:
            await controller._run_sensor_command(SensorTransaction(node, 0xF007))
        else:
            await controller._run_emulator_command(node, 0xF007, 0, 0)
    asyncio.run(run())
    if delayed_passive:
        passive()
    rows = panel.console.toPlainText().splitlines()
    assert len(rows) == len(frames) + 1  # No dropped or duplicated panel rows.
    assert "RX: DONE" in rows[-2]
    assert rows[-1].endswith("CHECK 0xF007 SRV_GET_STATUS: DONE | received_metrics=18")
    assert "metric=0x0001 RX_TOTAL=101" in rows[2]
    assert "metric=0x0012 APP_Q_OVF=118" in rows[-3]
    assert view.stats_table.rowCount() == 18
    panel.close()
    window.close()
