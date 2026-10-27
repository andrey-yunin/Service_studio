"""Deterministic background scheduling and real shared parser, no CAN adapter."""
import asyncio
import struct
from types import SimpleNamespace

import pytest
from PySide6.QtWidgets import QApplication

from application.health_monitor import HealthMonitor, HealthState
from domain.adapter_models import AdapterConfig
from domain.can_frame import RawCanFrame
from domain.common_services import ServiceResult
from domain.dds240_decoder import build_can_id, decode_frame
from infrastructure.socketcan_broadcast import BroadcastExchangeResult


def inventory():
    return {0x20 + i * 0x10: dict(type_id=i + 1, uid=f"uid{i}", role=f"board{i}")
            for i in range(8)}


def test_each_client_once_per_period_with_staggered_requests():
    monitor = HealthMonitor()
    monitor.sync(inventory(), 0)
    monitor.start(0)
    sent = []
    for now in range(0, 20_000, 50):
        client = monitor.take_due(now)
        if client is not None:
            sent.append((now, client.node))
            monitor.finish(client, ServiceResult(True, "DONE"), now + 3)
    assert [time for time, _ in sent] == list(range(0, 20_000, 1250))
    assert [node for _, node in sent[:8]] == list(inventory())
    assert sent[8:] == [(time + 10_000, node) for time, node in sent[:8]]


def test_three_clients_keep_phase_on_timer_ticks_and_inventory_change_keeps_period():
    monitor = HealthMonitor()
    nodes = {node: info for node, info in list(inventory().items())[:3]}
    monitor.sync(nodes, 0)
    monitor.start(0)
    sent = []
    for now in range(0, 20_000, 100):
        client = monitor.take_due(now)
        if client:
            sent.append((now, client.node))
            monitor.finish(client, ServiceResult(True, "DONE"), now + 3)
    assert [time for time, _ in sent] == [0, 3400, 6700, 10_000, 13_400, 16_700]
    monitor.sync({**nodes, 0x90: dict(uid="new", type_id=8)}, 17_000)
    assert monitor.clients[0x40].next_due_ms >= 26_700


def test_blocked_client_does_not_block_other_nodes_or_create_catchup_burst():
    monitor = HealthMonitor()
    monitor.sync(inventory(), 0)
    monitor.start(0)
    assert monitor.take_due(20_000, "transport busy") is None
    assert monitor.clients[0x20].deferred == "transport busy"
    client = monitor.take_due(20_100, blocked_nodes={0x20: "RUN pending"})
    assert client.node == 0x30
    assert monitor.take_due(25_000) is None  # Wait for the terminal response.
    monitor.finish(client, ServiceResult(False, "No DONE"), 25_000)
    assert client.failures == 1 and client.last_success_ms is None
    next_client = monitor.take_due(25_000)
    assert next_client.node == 0x20
    monitor.finish(next_client, ServiceResult(True, "DONE"), 25_003)
    assert monitor.take_due(25_100) is None  # No backlog burst.
    assert next_client.next_due_ms == 35_000


def test_partial_reply_cannot_refresh_last_success_or_replace_good_snapshot():
    monitor = HealthMonitor()
    monitor.sync({0x40: dict(type_id=2, uid="a")}, 0)
    monitor.start(0)
    client = monitor.take_due(0)
    monitor.finish(client, ServiceResult(True, "DONE", metrics=((1, 4),)), 3)
    client = monitor.take_due(10_000)
    monitor.finish(client, ServiceResult(False, "No DONE", metrics=((1, 5),)), 11_000)
    assert client.state is HealthState.FAILED
    assert client.last_success_ms == 3 and client.failures == 1
    assert client.last_good_metrics == ((1, 4),)
    assert client.result.metrics == ((1, 5),)  # Partial evidence is retained.


def test_stop_and_inventory_replacement_do_not_transfer_inflight_result():
    monitor = HealthMonitor()
    monitor.sync({0x40: dict(type_id=2, uid="a")}, 0)
    monitor.start(0)
    old_client = monitor.take_due(0)
    monitor.stop()
    assert monitor.take_due(100_000) is None
    monitor.sync({0x40: dict(type_id=2, uid="b")}, 10)
    monitor.finish(old_client, ServiceResult(True, "DONE"), 20)
    assert monitor.active is None
    assert monitor.clients[0x40].last_success_ms is None
    monitor.sync({}, 30)
    assert not monitor.clients


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


def status_frames(node, complete=True):
    def rx(kind, payload):
        return RawCanFrame(build_can_id(1, kind, 0x10, node), payload)
    frames = [RawCanFrame(build_can_id(0, 0, node, 0x10), bytes.fromhex("07F0000000000000")),
              rx(1, bytes.fromhex("07F0000000000000"))]
    frames.extend(rx(3, b"\x02\x80" + struct.pack("<HI", key, 100 if key == 1 else 0))
                  for key in range(1, 19))
    if complete:
        frames.append(rx(3, bytes.fromhex("0107F00000000000")))
    return tuple(frames)


@pytest.mark.parametrize("node,info", list(inventory().items()))
@pytest.mark.parametrize("complete", [True, False])
def test_background_uses_common_f007_for_every_board(app, node, info, complete):
    from main import AppController
    from views.conductor_emulator_view import ConductorEmulatorView
    panel = ConductorEmulatorView()
    controller = AppController()
    controller.discovery.discovered_nodes = {node: info}
    frames = status_frames(node, complete)
    sent, recorded, summaries = [], [], []
    class Sender:
        _exchange_lock = asyncio.Lock()
        async def send_command(self, *args, **kwargs):
            sent.append((args, kwargs))
            return BroadcastExchangeResult(True, frames)
    controller.conductor_emulator = Sender()
    controller._health_clock_ms = lambda: 0
    controller._scan_readiness_error = lambda *args: ""
    controller._record_active_command_frames = lambda raw: recorded.extend(raw) or ()
    controller.window = SimpleNamespace(
        conductor_emulator_view=panel, participant_views={},
        can_workbench_view=SimpleNamespace(
            apply_current_config=lambda: True, auto_file_logging_enabled=lambda: False,
            service=SimpleNamespace(config=AdapterConfig(), get_adapter_snapshot=lambda: None)))
    panel.command_result_received.connect(lambda *args: summaries.append(args))
    controller._set_health_polling(True)
    asyncio.run(controller._run_health_poll())
    client = controller.health_monitor.clients[node]
    assert sent[0][0][1:] == (node, 0xF007, 0, 0)
    assert sent[0][1] == dict(window_ms=1000, complete_response=True)
    assert recorded == list(frames)
    assert client.result.ok is complete
    assert client.failures == (0 if complete else 1)
    assert client.last_success_ms == (0 if complete else None)
    assert len(client.result.metrics) == 18
    assert len(summaries) == 1
    panel.health_table.selectRow(0)
    assert panel.health_metrics_table.rowCount() == 18
    panel.close()


def test_domain_terminal_and_stop_new_queries_preserve_unresolved_owner(app):
    from main import AppController
    controller = AppController()
    node = 0x30
    request = RawCanFrame(build_can_id(0, 0, node, 0x10), bytes.fromhex("010200E803000000"))
    controller._observe_health_domain_transaction(decode_frame(request))
    assert controller._health_domain_pending == {node: 0x0201}
    unrelated = RawCanFrame(build_can_id(1, 3, 0x10, node), bytes.fromhex("0107F00000000000"))
    controller._observe_health_domain_transaction(decode_frame(unrelated))
    assert node in controller._health_domain_pending
    terminal = RawCanFrame(build_can_id(1, 3, 0x10, node), bytes.fromhex("0101020000000000"))
    controller._observe_health_domain_transaction(decode_frame(terminal))
    assert not controller._health_domain_pending


def test_monitor_disables_duplicate_panel_polling_and_stop_keeps_manual_access(app):
    from views.conductor_emulator_view import ConductorEmulatorView, DeviceControlPanelDialog
    parent = ConductorEmulatorView()
    fluidics = DeviceControlPanelDialog(0x30, dict(type_id=3), parent)
    parent._active_dialogs[0x30] = fluidics
    fluidics.poll_checkbox.setChecked(True)
    assert fluidics.poll_timer.isActive()
    parent.health_poll_check.setChecked(True)
    assert not fluidics.poll_checkbox.isChecked() and not fluidics.poll_timer.isActive()
    assert not fluidics.poll_checkbox.isEnabled()
    thermo = DeviceControlPanelDialog(0x40, dict(type_id=2), parent)
    parent._active_dialogs[0x40] = thermo
    thermo.thermo_bench_mode.setChecked(True)
    assert not thermo.poll_checkbox.isEnabled()
    parent.health_poll_check.setChecked(False)
    assert fluidics.poll_checkbox.isEnabled() and thermo.poll_checkbox.isEnabled()
    assert not fluidics.poll_timer.isActive()  # Old automatic work is not restarted.
    fluidics.close()
    thermo.close()
    parent.close()


def test_queued_foreground_and_mock_defer_background_without_failure(app):
    from main import AppController
    from views.conductor_emulator_view import ConductorEmulatorView
    panel = ConductorEmulatorView()
    controller = AppController()
    controller.window = SimpleNamespace(conductor_emulator_view=panel)
    controller.discovery.discovered_nodes = inventory()
    controller._health_clock_ms = lambda: 0
    controller._set_health_polling(True)
    controller._generic_pending = 1
    asyncio.run(controller._run_health_poll())
    assert all(c.result is None and c.failures == 0 for c in controller.health_monitor.clients.values())
    assert controller.health_monitor.clients[0x20].deferred == "Отложен: выполняется команда"
    controller._generic_pending = 0
    panel.mock_mode_check.setChecked(True)
    asyncio.run(controller._run_health_poll())
    assert "Mock" in controller.health_monitor.clients[0x20].deferred
    assert controller.health_monitor.active is None
    panel.close()


def test_unchecking_stops_refresh_timer_and_freezes_display(app):
    from main import AppController
    from PySide6.QtCore import QTimer
    from views.conductor_emulator_view import ConductorEmulatorView
    panel = ConductorEmulatorView()
    controller = AppController()
    controller.window = SimpleNamespace(conductor_emulator_view=panel)
    controller._health_timer = QTimer(panel)
    controller._health_timer.setInterval(100)
    controller._health_timer.timeout.connect(controller._health_tick)
    controller.discovery.discovered_nodes = {0x30: dict(type_id=3)}
    now = [0]
    controller._health_clock_ms = lambda: now[0]
    panel.health_poll_toggled.connect(controller._set_health_polling)
    assert not controller._health_timer.isActive()
    panel.health_poll_check.setChecked(True)
    assert controller._health_timer.isActive()
    controller.health_monitor.clients[0x30].last_success_ms = 0
    now[0] = 2000
    panel.health_poll_check.setChecked(False)
    assert not controller._health_timer.isActive()
    assert panel.health_table.item(0, 3).text() == "2.0"
    assert panel.health_table.item(0, 6).text() == "—"
    now[0] = 9000
    controller._health_tick()  # A previously queued timeout cannot refresh/send.
    assert panel.health_table.item(0, 3).text() == "2.0"
    assert "при остановке" in panel.health_table.horizontalHeaderItem(3).text()
    panel.health_poll_check.setChecked(True)
    assert controller._health_timer.isActive()
    assert panel.health_table.item(0, 3).text() == "9.0"
    panel.health_poll_check.setChecked(False)
    panel.close()


def test_stop_while_waiting_completes_sent_query_without_starting_another(app):
    from main import AppController
    from views.conductor_emulator_view import ConductorEmulatorView
    panel = ConductorEmulatorView()
    controller = AppController()
    controller.discovery.discovered_nodes = inventory()
    controller._health_clock_ms = lambda: 0
    controller._scan_readiness_error = lambda *args: ""
    controller._record_active_command_frames = lambda raw: ()
    entered = asyncio.Event()
    finish = asyncio.Event()
    calls = []
    class Sender:
        _exchange_lock = asyncio.Lock()
        async def send_command(self, *args, **kwargs):
            calls.append(args)
            entered.set()
            await finish.wait()
            return BroadcastExchangeResult(True, status_frames(args[1]))
    controller.conductor_emulator = Sender()
    controller.window = SimpleNamespace(
        conductor_emulator_view=panel, participant_views={},
        can_workbench_view=SimpleNamespace(
            apply_current_config=lambda: True, auto_file_logging_enabled=lambda: False,
            service=SimpleNamespace(config=AdapterConfig(), get_adapter_snapshot=lambda: None)))
    async def run():
        controller._set_health_polling(True)
        task = asyncio.create_task(controller._run_health_poll())
        await entered.wait()
        controller._set_health_polling(False)
        finish.set()
        await task
        await controller._run_health_poll()
    asyncio.run(run())
    assert len(calls) == 1
    assert controller.health_monitor.clients[0x20].result.ok
    assert not controller.health_monitor.enabled and controller.health_monitor.active is None
    panel.close()
