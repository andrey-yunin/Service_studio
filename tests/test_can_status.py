"""Common CAN metrics: contract, transaction isolation and participant tables."""

import asyncio
from dataclasses import replace
from pathlib import Path
import re
import struct
from types import SimpleNamespace

import pytest
from PySide6.QtWidgets import QApplication

from application.conductor_emulator_service import ConductorEmulatorService
from domain.can_frame import RawCanFrame
from domain.can_status import METRICS, REQUIRED_METRICS, metric_name, parse_can_status_exchange
from domain.dds240_decoder import build_can_id, parse_can_id
from domain.common_services import parse_service_exchange
from domain.heater_cooler import parse_heater_exchange
from domain.sensor import SensorTransaction
from domain.thermo import parse_thermo_exchange
from infrastructure.socketcan_broadcast import BroadcastExchangeResult


def response(kind, data, node=0x90, timestamp=0):
    return RawCanFrame(build_can_id(1, kind, 0x10, node), data, timestamp=timestamp)


def capture(node=0x90, base=100, ids=range(1, 19)):
    # Explicit current wire fixture, independently checked against the header.
    return (
        response(1, bytes.fromhex("07 F0 00 00 00 00 00 00"), node),
        *(response(3, b"\x02\x80" + struct.pack("<HI", key, base + key), node)
          for key in ids),
        response(3, bytes.fromhex("01 07 F0 00 00 00 00 00"), node),
    )


def test_registry_matches_canonical_common_decision_metrics():
    header = (Path(__file__).resolve().parents[2] / "DDS-240_readme" /
              "DDS-240_eko_system" / "dds240_global_config.h").read_text()
    block = header.split("F007 scalar metric IDs: common Decision metrics.")[1]
    block = block.split("Common status action notes:")[0]
    expected = {name: int(value, 16) for name, value in re.findall(
        r"#define\s+(CAN_STATUS_\w+)\s+(0x[0-9A-Fa-f]+)U", block)}
    assert {definition.symbol: key for key, definition in METRICS.items()} == expected
    assert REQUIRED_METRICS == frozenset(expected.values())
    with pytest.raises(TypeError):
        METRICS[123] = None


@pytest.mark.parametrize("node", [0x20, 0x30, 0x40, 0x50, 0x60, 0x70, 0x80, 0x9F])
def test_common_contract_for_every_executor_family(node):
    result = parse_can_status_exchange(capture(node), node)
    assert result.ok and result.message == "DONE"
    assert dict(result.metrics) == {key: 100 + key for key in range(1, 19)}


def test_future_metric_is_retained_and_does_not_hide_missing_required_id():
    result = parse_can_status_exchange(capture(ids=(*range(18, 0, -1), 0x1234)), 0x90)
    assert result.ok and dict(result.metrics)[0x1234] == 0x1234 + 100
    assert metric_name(0x1234) == "0x1234"
    partial = parse_can_status_exchange(capture(ids=(*range(1, 18), 0x1234)), 0x90)
    assert not partial.ok and "0x0012" in partial.message
    assert 18 not in dict(partial.metrics)


@pytest.mark.parametrize("alter", [
    lambda f: f[1:],
    lambda f: f[:-1],
    lambda f: (f[0], f[0], *f[1:]),
    lambda f: (f[0], f[1], *f[1:]),
    lambda f: (*f, f[1]),
    lambda f: (f[0], replace(f[1], data=b"\x02\x00" + f[1].data[2:]), *f[2:]),
    lambda f: (f[0], replace(f[1], data=f[1].data[:-1]), *f[2:]),
    lambda f: (f[0], replace(f[1], arbitration_id=f[1].arbitration_id | 1), *f[2:]),
    lambda f: (replace(f[0], data=f[0].data[:7] + b"\x01"), *f[1:]),
    lambda f: (*f[:-1], replace(f[-1], data=f[-1].data[:3] + b"\x01" + bytes(4))),
    lambda f: (*f[:-1], replace(f[-1], data=f[-1].data[:7] + b"\x01")),
    lambda f: (replace(f[0], data=b"\x04\xf0" + bytes(6)), *f[1:]),
])
def test_invalid_exchange_never_publishes_success(alter):
    result = parse_can_status_exchange(alter(capture()), 0x90)
    assert not result.ok and result.message != "DONE"


def test_nack_is_terminal_and_preserves_error_code():
    nack = response(2, struct.pack("<HHI", 0xF007, 3, 0))
    result = parse_can_status_exchange((nack,), 0x90)
    assert not result.ok and result.error_code == 3 and "NACK" in result.message


def test_foreign_traffic_is_ignored_and_previous_domain_done_can_finish():
    first, second = capture(0x30, 100), capture(0x90, 900)
    interleaved = tuple(raw for pair in zip(first, second) for raw in pair)
    domain_done = response(3, bytes.fromhex("01 01 02 00 00 00 00 00"), 0x30)
    result = parse_can_status_exchange(interleaved[:8] + (domain_done,) + interleaved[8:], 0x30)
    assert result.ok and dict(result.metrics)[1] == 101
    other = parse_can_status_exchange(interleaved, 0x90)
    assert other.ok and dict(other.metrics)[1] == 901


def test_all_typed_parsers_use_same_completeness_and_extension_rules():
    def sensor(frames):
        result = SensorTransaction(0x90, 0xF007)
        for frame in frames:
            result.feed(frame)
        return result
    parsers = (
        lambda f: parse_heater_exchange(f, 0x90, 0xF007, 0),
        lambda f: parse_service_exchange(f, 0x90, 0xF007),
        lambda f: parse_thermo_exchange(f, 0x90, 0xF007, 0),
        sensor,
    )
    for parse in parsers:
        result = parse(capture(ids=(*range(1, 19), 0x20)))
        assert result.ok and dict(result.metrics)[0x20] == 132
        assert not parse(capture(ids=range(1, 18))).ok


def test_timing_survives_common_thermo_adapter():
    frames = capture(0x40)
    tx = RawCanFrame(build_can_id(0, 0, 0x40, 0x10), b"\x07\xf0" + bytes(6), timestamp=1)
    frames = (tx, replace(frames[0], timestamp=1.01), *frames[1:-1],
              replace(frames[-1], timestamp=1.04))
    result = parse_thermo_exchange(frames, 0x40, 0xF007, 0)
    assert result.ok and result.ack_ms == pytest.approx(10) and result.done_ms == pytest.approx(40)


def test_queued_node_requests_and_later_incomplete_response_are_isolated():
    class Port:
        active = peak = 0
        partial = False
        async def exchange(self, interface, frame, window, **options):
            self.active += 1
            self.peak = max(self.peak, self.active)
            node = parse_can_id(frame.arbitration_id).dst
            await asyncio.sleep(0)
            ids = (1,) if self.partial and node == 0x90 else range(1, 19)
            frames = capture(node, node * 100, ids=ids)
            self.active -= 1
            return BroadcastExchangeResult(True, (frame, *frames))
    async def run():
        port = Port()
        service = ConductorEmulatorService(port)
        first, second = await asyncio.gather(
            service.send_command("can0", 0x30, 0xF007, 0, 0, complete_response=True),
            service.send_sensor_command("can0", 0x90, 0xF007))
        a = parse_can_status_exchange(first.frames, 0x30)
        b = parse_can_status_exchange(second.frames, 0x90)
        assert port.peak == 1 and a.ok and b.ok
        assert dict(a.metrics)[1] == 4801 and dict(b.metrics)[1] == 14401
        port.partial = True
        next_first, next_second = await asyncio.gather(
            service.send_command("can0", 0x30, 0xF007, 0, 0, complete_response=True),
            service.send_sensor_command("can0", 0x90, 0xF007))
        assert parse_can_status_exchange(next_first.frames, 0x30).ok
        partial = parse_can_status_exchange(next_second.frames, 0x90)
        assert not partial.ok and partial.metrics == ((1, 14401),)
        assert dict(a.metrics)[1] == 4801 and dict(b.metrics)[1] == 14401
    asyncio.run(run())


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


def test_all_tabs_share_display_and_keep_their_own_values(app):
    from views.main_window import MainWindow
    window = MainWindow(SimpleNamespace())
    for index, view in enumerate(window.participant_views.values()):
        node = view.current_node_id
        view.apply_can_status(node, parse_can_status_exchange(capture(node, index * 100), node))
        assert view.stats_table.item(0, 0).text() == metric_name(1)
        assert view.stats_table.item(0, 1).text() == str(index * 100 + 1)
    fluidics, sensor = window.fluidics_view, window.sensor_view
    fluidics_value = fluidics.stats_table.item(0, 1).text()
    sensor.apply_can_status(0x90, parse_can_status_exchange(
        capture(0x90, ids=(*range(1, 19), 0x1234)), 0x90))
    assert sensor.stats_table.rowCount() == 19
    assert sensor.stats_table.item(18, 0).text() == "0x1234"
    sensor.apply_can_status(0x90, parse_can_status_exchange(capture(0x90, ids=(1,)), 0x90))
    assert sensor.stats_table.rowCount() == 0 and "missing" in sensor.stats_status_label.text()
    assert fluidics.stats_table.item(0, 1).text() == fluidics_value
    fluidics.update_identity(dict(addr=0x31, type_id=3, uid="different board"))
    fluidics.apply_can_status(0x30, parse_can_status_exchange(capture(0x30), 0x30))
    assert fluidics.stats_table.rowCount() == 0
    window.close()


@pytest.mark.parametrize("key,type_id", [
    ("step_motors", 1), ("fluidics", 3), ("photometer", 4),
    ("scanner", 5), ("lld", 6), ("heater_cooler", 7),
])
def test_controller_routes_f007_to_common_table_without_passive_monitor(app, key, type_id):
    from domain.adapter_models import AdapterConfig
    from main import AppController
    from views.main_window import MainWindow
    controller = AppController()
    window = MainWindow(SimpleNamespace())
    view = window.participant_views[key]
    node = view.current_node_id
    controller.discovery.discovered_nodes[node] = {"type_id": type_id}
    calls = []
    class Sender:
        async def send_command(self, interface, dst, command, channel, param, **options):
            calls.append((dst, command, options))
            return BroadcastExchangeResult(True, capture(dst))
    workbench = SimpleNamespace(
        apply_current_config=lambda: True, auto_file_logging_enabled=lambda: False,
        service=SimpleNamespace(config=AdapterConfig(), get_adapter_snapshot=lambda: None))
    controller.window = SimpleNamespace(
        can_workbench_view=workbench, participant_views=window.participant_views,
        conductor_emulator_view=window.conductor_emulator_view,
        heater_cooler_view=window.heater_cooler_view, fluidics_view=window.fluidics_view,
        statusBar=lambda: SimpleNamespace(showMessage=lambda text: None))
    controller._scan_readiness_error = lambda *args: ""
    controller._record_active_command_frames = lambda frames: ()
    controller.conductor_emulator = Sender()
    asyncio.run(controller._run_emulator_command(node, 0xF007, 0, 0))
    assert calls == [(node, 0xF007, {"window_ms": 1000, "complete_response": True})]
    assert view.stats_table.rowCount() == 18
    assert view.stats_table.item(0, 1).text() == "101"
    assert all(other.stats_table.rowCount() == 0
               for other in window.participant_views.values() if other is not view)
    window.close()


@pytest.mark.parametrize("command,sequence,payload", [
    (0xF001, 0x82, bytes.fromhex("11 22 33 44 00 00")),
    (0xF004, 0x81, bytes.fromhex("A1 B2 C3 D4 E5 F6")),
    (0xF007, 0x80, bytes.fromhex("01 00 79 00 00 00")),
])
def test_service_frame_log_preserves_same_bytes_for_all_executors(app, command, sequence, payload):
    from domain.dds240_decoder import decode_frame
    from views.conductor_emulator_view import ConductorEmulatorView, DeviceControlPanelDialog
    parent = ConductorEmulatorView()
    for type_id, node in ((1, 0x20), (2, 0x40), (3, 0x30), (4, 0x50),
                          (5, 0x60), (6, 0x70), (7, 0x80), (8, 0x90)):
        dialog = DeviceControlPanelDialog(node, {"type_id": type_id}, parent)
        parent.record_command(node, command)
        raw = response(3, bytes([2, sequence]) + payload, node)
        parent.device_log_received.emit(node, decode_frame(raw))
        assert dialog.console.toPlainText().endswith(
            f"RX: DATA seq=0x{sequence:02X} src=0x{node:02X} data={payload.hex().upper()}")
        terminal = response(3, b"\x01" + struct.pack("<H", command) + bytes(5), node)
        parent.device_log_received.emit(node, decode_frame(terminal))
        assert dialog.console.toPlainText().splitlines()[-1].endswith(
            f"src=0x{node:02X} data=0000000000 | selector=0")
        nack = response(2, struct.pack("<HHI", command, 4, 0), node)
        parent.device_log_received.emit(node, decode_frame(nack))
        assert "CAN_ERR_INVALID_KEY" in dialog.console.toPlainText().splitlines()[-1]
        dialog.close()
    parent.close()
