import sys
import asyncio
import logging
import time
from dataclasses import replace
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication
from qasync import QEventLoop

from application.conductor_emulator_service import ConductorEmulatorService
from application.host_emulator_service import HostEmulatorService
from application.health_monitor import HealthMonitor
from domain.adapter_models import AdapterCanState
from core.discovery import DiscoveryManager
from domain.heater_cooler import HEATER_COMMANDS, parse_heater_exchange
from domain.thermo import ThermoExchange, parse_thermo_exchange
from domain.common_services import SERVICES, PassiveServiceFilter, ServiceResult, parse_service_exchange
from domain.sensor import SensorTransaction, SEARCH, READ_STATE, SET_MASK, GET_MASK
from domain.photometer import (
    CMD_PHOTOMETER_SCAN,
    CMD_PHOTOMETER_SCAN_CHANNELS,
    CMD_SRV_PHOTOMETER_SET_GAIN,
    PhotometerGainTransaction,
    PhotometerScanTransaction,
)
from domain.motion import MOTION_COMMANDS, motion_request
from domain.timing import (
    SENSOR_DOMAIN_WINDOW_MS, SERVICE_WINDOW_MS, THERMO_MEASUREMENT_WINDOW_MS,
    scanner_window_ms)
from views.main_window import MainWindow
from views.log_console import LogHandler
from views.executor_log import format_service_result
from domain.dds240_decoder import (
    decode_frame,
    CAN_ADDR_BROADCAST,
    CAN_ADDR_CONDUCTOR,
    CAN_MSG_TYPE_COMMAND,
)


class AppController:
    """
    Controller that connects UI events with application logic.
    """
    def __init__(self):
        self.discovery = DiscoveryManager()
        self.conductor_emulator = ConductorEmulatorService()
        self.host_emulator = HostEmulatorService()
        self.window = None
        self._scan_task = None
        self._seq_poll_task = None
        self._domain_observers = {}
        self._heater_pending = set()
        self._thermo_pending = set()
        self._sensor_pending = set()
        self._photometer_pending = False
        self._sensor_unresolved = {}
        self._sensor_readback_expected = {}
        self._passive_service_filter = PassiveServiceFilter()
        self.health_monitor = HealthMonitor()
        self._health_task = None
        self._health_domain_pending = {}
        self._generic_pending = 0
        self._health_clock_ms = lambda: int(time.monotonic() * 1000)

    def set_window(self, window):
        self.window = window
        self.window.conductor_emulator_view.thermo_poll_allowed = self._thermo_poll_allowed
        self.window.discovery.node_selected.connect(self.handle_node_selected)
        self.window.conductor_emulator_view.system_scan_requested.connect(self.handle_scan)
        self.window.conductor_emulator_view.sequential_poll_requested.connect(self.handle_sequential_poll)
        self.window.conductor_emulator_view.emulator_command_requested.connect(self.handle_emulator_command)
        self.window.conductor_emulator_view.motion_command_requested.connect(self.handle_emulator_command)
        self.window.conductor_emulator_view.health_poll_toggled.connect(self._set_health_polling)
        self.window.photometer_view.scan_requested.connect(
            lambda node: self.handle_emulator_command(node, CMD_PHOTOMETER_SCAN_CHANNELS, 0, 0))
        # The node control panel owns the gain mixer (service plane, 0xF401).
        self.window.conductor_emulator_view.photometer_mixer_requested.connect(
            lambda node, gains: asyncio.create_task(
                self._apply_photometer_mixer(node, gains)))
        self._health_timer = QTimer(window)
        self._health_timer.setInterval(100)
        self._health_timer.timeout.connect(self._health_tick)
        self.window.can_workbench_view.service.add_frame_listener(self.handle_can_frame_for_fluidics)

        # Host emulator connections
        self.window.host_emulator_view.connect_requested.connect(self.handle_host_connect)
        self.window.host_emulator_view.disconnect_requested.connect(self.handle_host_disconnect)
        self.window.host_emulator_view.command_requested.connect(self.handle_host_command)
        self.host_emulator.log_received.connect(self.window.host_emulator_view.append_log)
        self.host_emulator.state_changed.connect(self.window.host_emulator_view.set_connected_state)

    def _set_health_polling(self, enabled):
        now = self._health_clock_ms()
        self._sync_health_inventory(now)
        if enabled:
            self.health_monitor.start(now)
        else:
            self.health_monitor.stop()
        timer = getattr(self, "_health_timer", None)
        if timer is not None:
            timer.start() if enabled else timer.stop()
        self.window.conductor_emulator_view.render_health(self.health_monitor, now)

    def _sync_health_inventory(self, now):
        previous = self.health_monitor.clients.copy()
        self.health_monitor.sync(self.discovery.discovered_nodes, now)
        for node, client in previous.items():
            if self.health_monitor.clients.get(node) is not client:
                self._health_domain_pending.pop(node, None)

    def _health_blocked_reason(self):
        if self.window.conductor_emulator_view.mock_mode_enabled():
            return "Mock mode: запросы не отправляются"
        if any(task is not None and not task.done() for task in (self._scan_task, self._seq_poll_task)):
            return "Отложен: выполняется discovery"
        if (self._thermo_pending or self._sensor_pending or self._heater_pending
                or self._photometer_pending or self._generic_pending):
            return "Отложен: выполняется команда"
        if self.conductor_emulator._exchange_lock.locked():
            return "Отложен: транспорт занят"
        for dialog in self.window.conductor_emulator_view._active_dialogs.values():
            if dialog.info.get("type_id") == 2 and dialog._thermo_workflow_active():
                return "Отложен: операция Thermo"
        return ""

    def _health_tick(self):
        if not self.health_monitor.enabled:
            return
        now = self._health_clock_ms()
        self._sync_health_inventory(now)
        if self.health_monitor.enabled and (self._health_task is None or self._health_task.done()):
            # Selection and claiming the transport happen in the same coroutine
            # turn, so a queued foreground operation can win before selection.
            self._health_task = asyncio.create_task(self._run_health_poll())
        self.window.conductor_emulator_view.render_health(self.health_monitor, now)

    async def _run_health_poll(self):
        monitor = self.health_monitor
        blocked_nodes = {node: f"Отложен: команда 0x{cmd:04X} без DONE/NACK"
                         for node, cmd in self._health_domain_pending.items()}
        blocked_nodes.update({node: "Отложен: Sensor SEARCH без терминального ответа"
                              for node in self._sensor_unresolved})
        client = monitor.take_due(self._health_clock_ms(), self._health_blocked_reason(), blocked_nodes)
        if client is None:
            return
        outcome = ServiceResult(False, "Запрос не завершён")
        node = client.node
        try:
            workbench = self.window.can_workbench_view
            if not workbench.apply_current_config():
                raise ValueError("Invalid CAN configuration")
            config = workbench.service.config
            error = self._scan_readiness_error(workbench.service.get_adapter_snapshot(), config)
            if error:
                raise ValueError(error)
            for view in self.window.participant_views.values():
                view.begin_can_status(node)
            result = await self._capture_panel_command(
                self.conductor_emulator.send_command, node, 0xF007, 0,
                config.interface, node, 0xF007, 0, 0,
                window_ms=SERVICE_WINDOW_MS, complete_response=True)
            entries = self._record_active_command_frames(result.frames)
            if workbench.auto_file_logging_enabled():
                workbench.append_auto_file_entries(entries)
            self._emit_panel_exchange(node, result.frames)
            outcome = parse_service_exchange(result.frames, node, 0xF007)
            if not result.ok:
                outcome = replace(outcome, ok=False, message=f"Exchange failed: {result.error}")
        except asyncio.CancelledError:
            outcome = ServiceResult(False, "Проверка прервана при завершении приложения")
            raise
        except Exception as exc:
            outcome = ServiceResult(False, str(exc))
            logging.exception("Background F007 failed for 0x%02X", node)
        finally:
            monitor.finish(client, outcome, self._health_clock_ms())
            if monitor.clients.get(node) is client:
                for view in self.window.participant_views.values():
                    view.apply_can_status(node, outcome)
            self.window.conductor_emulator_view.command_result_received.emit(
                node, format_service_result(0xF007, outcome))
            self.window.conductor_emulator_view.render_health(monitor, self._health_clock_ms())

    def _thermo_poll_allowed(self, node):
        # Local arbitration only: Studio has no MCU READY/safety/job runtime.
        # Leave the poll due while discovery or another local exchange owns TX.
        if self.window.conductor_emulator_view.mock_mode_enabled():
            return False
        if any(task is not None and not task.done()
               for task in (self._scan_task, self._seq_poll_task)):
            return False
        return not (self._thermo_pending or self._heater_pending
                    or self.conductor_emulator._exchange_lock.locked())

    def handle_host_connect(self, port, baudrate):
        self.host_emulator.connect(port, baudrate)

    def handle_host_disconnect(self):
        self.host_emulator.disconnect()

    def handle_host_command(self, cmd_code, params):
        self.host_emulator.send_command(cmd_code, params)

    def handle_scan(self):
        if self._scan_task is not None and not self._scan_task.done():
            return
        self._scan_task = asyncio.create_task(self._run_scan_task())
        self._scan_task.add_done_callback(self._handle_scan_task_done)

    def _handle_scan_task_done(self, task):
        try:
            task.result()
        except asyncio.CancelledError:
            logging.info("System scan cancelled.")
        except Exception:
            logging.exception("Unhandled system scan task error.")
        finally:
            if task is self._scan_task:
                self._scan_task = None
            if task is self._seq_poll_task:
                self._seq_poll_task = None

    async def _run_scan_task(self):
        self.window.discovery.set_scanning(True)
        self.window.conductor_emulator_view.set_scanning(True)
        try:
            if self.window.conductor_emulator_view.mock_mode_enabled():
                await self._run_mock_scan_task()
                return

            await self._run_real_system_scan_task()
        except Exception as exc:
            logging.exception("System scan failed with unexpected error.")
            self.discovery.discovered_nodes.clear()
            self._apply_scan_nodes({})
            self.window.conductor_emulator_view.set_status(f"scan could not complete: {exc}")
            self.window.statusBar().showMessage(f"System Scan error: {exc}")
        finally:
            self.window.discovery.set_scanning(False)
            self.window.conductor_emulator_view.set_scanning(False)

    async def _run_mock_scan_task(self):
        self.window.statusBar().showMessage("Mock system scan...")
        logging.info("Mock system scan...")

        nodes = await self.discovery.scan_bus()
        self._apply_scan_nodes(nodes)

        self.window.conductor_emulator_view.set_status(f"mock scan complete, {len(nodes)} responder(s)")
        self.window.statusBar().showMessage(f"Mock scan complete. Found {len(nodes)} nodes.")
        logging.info(f"Mock scan found {len(nodes)} nodes.")

    async def _run_real_system_scan_task(self):
        if not self.window.can_workbench_view.apply_current_config():
            self.window.conductor_emulator_view.set_status("invalid CAN adapter config")
            self.window.statusBar().showMessage("System Scan failed: invalid CAN adapter config.")
            return

        config = self.window.can_workbench_view.service.config
        snapshot = self.window.can_workbench_view.service.get_adapter_snapshot()
        readiness_error = self._scan_readiness_error(snapshot, config)
        if readiness_error:
            self.discovery.discovered_nodes.clear()
            self._apply_scan_nodes({})
            self.window.conductor_emulator_view.set_status(readiness_error)
            self.window.statusBar().showMessage(f"System Scan failed: {readiness_error}")
            return

        window_ms = self.window.conductor_emulator_view.response_window_ms()
        self.window.statusBar().showMessage(
            f"System Scan: broadcasting F001 on {config.interface}, window {window_ms} ms..."
        )
        logging.info(
            "System scan: TX broadcast F001 dst=0x00 src=0x10 on %s, window=%d ms",
            config.interface,
            window_ms,
        )

        result = await self.conductor_emulator.system_scan(config, window_ms)
        logged_entries = self._record_active_command_frames(result.frames)
        if logged_entries:
            self.window.can_workbench_view.refresh_session_status()
            self.window.can_workbench_view.append_auto_file_entries(logged_entries)

        if not result.ok:
            self.discovery.discovered_nodes.clear()
            self._apply_scan_nodes({})
            self.window.conductor_emulator_view.set_status(f"scan could not complete: {result.error}")
            self.window.statusBar().showMessage(f"System Scan failed: {result.error}")
            logging.warning("System scan failed: %s", result.error)
            return

        self.discovery.discovered_nodes.clear()
        self.discovery.discovered_nodes.update(result.responders)
        self._apply_scan_nodes(result.responders)

        count = len(result.responders)
        status = "no responders" if count == 0 else f"real scan complete, {count} responder(s)"
        if logged_entries:
            status = f"{status}; logged {len(logged_entries)} frame(s)"
        self.window.conductor_emulator_view.set_status(status)
        self.window.statusBar().showMessage(f"System Scan complete: {count} responder(s).")
        logging.info("System scan complete: %d responder(s).", count)

    def handle_sequential_poll(self):
        if self._seq_poll_task is not None and not self._seq_poll_task.done():
            return
        self._seq_poll_task = asyncio.create_task(self._run_sequential_poll_task())
        self._seq_poll_task.add_done_callback(self._handle_scan_task_done)

    async def _run_sequential_poll_task(self):
        self.window.discovery.set_scanning(True)
        self.window.conductor_emulator_view.set_scanning(True, mode="poll")
        try:
            if self.window.conductor_emulator_view.mock_mode_enabled():
                await self._run_mock_scan_task()
                return

            if not self.window.can_workbench_view.apply_current_config():
                self.window.conductor_emulator_view.set_status("invalid CAN adapter config")
                self.window.statusBar().showMessage("Sequential Poll failed: invalid CAN adapter config.")
                return

            config = self.window.can_workbench_view.service.config
            snapshot = self.window.can_workbench_view.service.get_adapter_snapshot()
            readiness_error = self._scan_readiness_error(snapshot, config)
            if readiness_error:
                self.discovery.discovered_nodes.clear()
                self._apply_scan_nodes({})
                self.window.conductor_emulator_view.set_status(readiness_error)
                self.window.statusBar().showMessage(f"Sequential Poll failed: {readiness_error}")
                return

            from application.conductor_emulator_service import (
                SEQUENTIAL_POLL_ADDRESSES,
            )
            total = len(SEQUENTIAL_POLL_ADDRESSES)

            async def _progress(done, found):
                self.window.conductor_emulator_view.set_status(f"polling {done}/{total}... found {found}")

            self.window.statusBar().showMessage("Sequential Poll: direct F001 sweep...")
            logging.info("Sequential poll: direct F001 sweep on %s", config.interface)

            result = await self.conductor_emulator.sequential_poll(config, progress=_progress)
            logged_entries = self._record_active_command_frames(result.frames)
            if logged_entries:
                self.window.can_workbench_view.refresh_session_status()
                self.window.can_workbench_view.append_auto_file_entries(logged_entries)

            if not result.ok:
                self.discovery.discovered_nodes.clear()
                self._apply_scan_nodes({})
                self.window.conductor_emulator_view.set_status(f"sequential poll could not complete: {result.error}")
                self.window.statusBar().showMessage(f"Sequential Poll failed: {result.error}")
                logging.warning("Sequential poll failed: %s", result.error)
                return

            self.discovery.discovered_nodes.clear()
            self.discovery.discovered_nodes.update(result.responders)
            self._apply_scan_nodes(result.responders)

            count = len(result.responders)
            status = f"sequential poll complete, {count} responder(s)"
            if logged_entries:
                status = f"{status}; logged {len(logged_entries)} frame(s)"
            self.window.conductor_emulator_view.set_status(status)
            self.window.statusBar().showMessage(f"Sequential Poll complete: {count} responder(s).")
            logging.info("Sequential poll complete: %d responder(s).", count)
        except Exception as exc:
            logging.exception("Sequential poll failed with unexpected error.")
            self.discovery.discovered_nodes.clear()
            self._apply_scan_nodes({})
            self.window.conductor_emulator_view.set_status(f"sequential poll could not complete: {exc}")
            self.window.statusBar().showMessage(f"Sequential Poll error: {exc}")
        finally:
            self.window.discovery.set_scanning(False)
            self.window.conductor_emulator_view.set_scanning(False)

    def _record_active_command_frames(self, frames):
        if self.window.can_workbench_view.service.monitor.is_running:
            return ()

        entries = []
        for raw in frames:
            self._observe_health_domain_transaction(decode_frame(raw))
            entries.append(
                self.window.can_workbench_view.service.record_frame(
                    raw,
                    notify_listeners=False,
                    visible_in_live=True,
                )
            )
        return tuple(entries)

    def _observe_health_domain_transaction(self, decoded):
        fields = decoded.id_fields
        if fields is None:
            return
        if (fields.src == CAN_ADDR_CONDUCTOR and decoded.frame_type == "COMMAND"
                and decoded.command_code not in SERVICES and decoded.command_code is not None):
            self._health_domain_pending[fields.dst] = decoded.command_code
        elif (fields.dst == CAN_ADDR_CONDUCTOR and decoded.frame_type in ("DONE", "NACK")
              and self._health_domain_pending.get(fields.src) == decoded.command_code):
            self._health_domain_pending.pop(fields.src, None)

    def _scan_readiness_error(self, snapshot, config):
        state = snapshot.state
        if not state.exists:
            return f"adapter {config.interface} not found"
        if not state.is_up:
            return f"adapter {config.interface} is not initialized; use Bring Up Link first"
        if state.can_state == AdapterCanState.BUS_OFF:
            return f"adapter {config.interface} is BUS-OFF; check wiring and bring link up again"
        if state.bitrate is not None and state.bitrate != config.bitrate:
            return (
                f"adapter {config.interface} bitrate mismatch: "
                f"{state.bitrate}, expected {config.bitrate}"
            )
        return ""

    async def _capture_panel_command(self, sender, node, command, param, *args, **kwargs):
        monitor = getattr(self.window.can_workbench_view.service, "monitor", None)
        owner = (self._passive_service_filter.expect(node, command, param)
                 if command in SERVICES and getattr(monitor, "is_running", False) else None)
        try:
            result = await sender(*args, **kwargs)
        except BaseException:
            self._passive_service_filter.cancel(owner)
            raise
        self._passive_service_filter.capture_complete(owner, result.frames)
        return result

    def _emit_panel_exchange(self, node_id, frames, reply_node=None):
        """Publish only this participant's capture, in wire order."""
        for raw in frames:
            decoded = decode_frame(raw)
            fields = decoded.id_fields
            if fields is None:
                continue
            node = fields.dst if fields.src == CAN_ADDR_CONDUCTOR else fields.src
            if node not in (node_id, reply_node):
                continue
            self.window.conductor_emulator_view.device_log_received.emit(node_id, decoded)

    def _apply_scan_nodes(self, nodes: dict[int, dict]):
        self.window.discovery.update_nodes(nodes)
        self.window.conductor_emulator_view.update_responders(nodes)
        self.window.update_participants_from_nodes(nodes)
        now = self._health_clock_ms()
        self._sync_health_inventory(now)
        self.window.conductor_emulator_view.render_health(self.health_monitor, now)

    def _apply_common_service_effects(self, node, command, outcome, param=0):
        """Same identity, UID, address and reset effects for every executor.

        A successful reset invalidates the previous inventory confirmation;
        neither DONE nor old snapshots prove the restarted node's identity.
        """
        if not outcome.ok:
            return outcome
        panel = self.window.conductor_emulator_view
        if command == 0xF001 and getattr(outcome, "identity", None) is not None:
            from application.conductor_emulator_service import ROLE_BY_DEVICE_TYPE
            info = dict(outcome.identity)
            info["role"] = ROLE_BY_DEVICE_TYPE.get(info["type_id"], "no local label")
            self.discovery.discovered_nodes[node] = info
            self._apply_scan_nodes(self.discovery.discovered_nodes)
            return outcome
        if command == 0xF004 and outcome.uid is not None:
            info = self.discovery.discovered_nodes.get(node)
            if info is not None:
                info["uid"] = outcome.uid.hex().upper()
                self._apply_scan_nodes(self.discovery.discovered_nodes)
            return outcome
        if command == 0xF005:
            info = self.discovery.discovered_nodes.pop(node, None)
            if info is not None:
                info = dict(info, addr=param)
                self.discovery.discovered_nodes[param] = info
                dialog = panel._active_dialogs.pop(node, None)
                if dialog is not None:
                    dialog.invalidate_tmc_diagnostics()
                    dialog._node_before_readdress = node
                    dialog.node_id, dialog.info = param, info
                    dialog._thermo_requested_param = param
                    dialog.poll_checkbox.setChecked(False)
                    if hasattr(dialog, "temp_poll_checkbox"):
                        dialog.temp_poll_checkbox.setChecked(False)
                    dialog.setWindowTitle(f"Control Panel: Node 0x{param:02X} ({info.get('role', '')})")
                    panel._active_dialogs[param] = dialog
                panel._last_commands.pop(node, None)
                panel._last_params_global.pop(node, None)
                self._sensor_unresolved.pop(node, None)
                self._sensor_readback_expected.pop(node, None)
                self._health_domain_pending.pop(node, None)
                self._domain_observers.pop(node, None)
                self._apply_scan_nodes(self.discovery.discovered_nodes)
            return outcome
        if command not in (0xF002, 0xF006):
            return outcome
        dialog = panel._active_dialogs.get(node)
        if dialog is not None:
            dialog.begin_reset_feedback(command)
            dialog.poll_checkbox.setChecked(False)
            dialog.poll_timer.stop()
            if hasattr(dialog, "sensor_configuration"):
                dialog.sensor_configuration.set_confirmed_mask(None)
            if hasattr(dialog, "temp_poll_checkbox"):
                dialog.temp_poll_checkbox.setChecked(False)
        self._sensor_unresolved.pop(node, None)
        self._sensor_readback_expected.pop(node, None)
        self._health_domain_pending.pop(node, None)
        self._domain_observers.pop(node, None)
        panel._last_commands.pop(node, None)
        panel._last_params_global.pop(node, None)
        self.discovery.discovered_nodes.pop(node, None)
        self._apply_scan_nodes(self.discovery.discovered_nodes)
        return replace(outcome, message=f"{outcome.message}; rescan required")

    def handle_node_selected(self, addr):
        self.selected_addr = addr
        info = self.discovery.discovered_nodes.get(addr)
        if info:
            self.window.select_participant_for_info(addr, info)
            self.window.statusBar().showMessage(f"Selected Node: 0x{addr:02X}")

    def handle_emulator_command(self, node_id, cmd_code, channel, param, motion_speed=None):
        if cmd_code in MOTION_COMMANDS:
            try:
                if self.discovery.discovered_nodes.get(node_id, {}).get("type_id") != 1:
                    raise ValueError("Motion DeviceType is not confirmed")
                motion_request(node_id, cmd_code, channel, param, motion_speed)
            except ValueError as exc:
                self.window.conductor_emulator_view.command_result_received.emit(node_id, f"NOT SENT: {exc}")
                return
        if (self.discovery.discovered_nodes.get(node_id, {}).get("type_id") == 0x04
                and cmd_code in (CMD_PHOTOMETER_SCAN_CHANNELS, CMD_SRV_PHOTOMETER_SET_GAIN)):
            reason = self._photometer_not_sent_reason()
            if reason:
                self.window.conductor_emulator_view.command_result_received.emit(
                    node_id, f"0x{cmd_code:04X}: NOT SENT — {reason}")
                self.window.statusBar().showMessage(reason)
                return
            self._photometer_pending = True
            asyncio.create_task(
                self._run_photometer_command(node_id, cmd_code, channel, param))
            return
        if self.discovery.discovered_nodes.get(node_id, {}).get("type_id") == 0x08:
            self._start_sensor_command(node_id, cmd_code, channel, param)
            return
        if self.discovery.discovered_nodes.get(node_id, {}).get("type_id") == 0x02:
            if self.window.conductor_emulator_view.mock_mode_enabled():
                self._thermo_result(node_id, cmd_code, channel,
                                    ThermoExchange(False, "Mock discovery only: command not sent"))
                return
            if node_id in self._thermo_pending:
                self._thermo_result(node_id, cmd_code, channel,
                                    ThermoExchange(False, "Exchange in progress; command not sent"))
                return
            self._thermo_pending.add(node_id)
            asyncio.create_task(self._run_thermo_command(node_id, cmd_code, channel, param))
            return
        is_heater = self.discovery.discovered_nodes.get(node_id, {}).get("type_id") == 0x07
        if is_heater:
            if self.window.conductor_emulator_view.mock_mode_enabled():
                self._heater_result(node_id, "Mock discovery only: commands are not sent.")
                return
            if node_id in self._heater_pending:
                self._heater_result(node_id, "Exchange in progress; command not sent.")
                return
            self._heater_pending.add(node_id)
        self._generic_pending += 1
        asyncio.create_task(self._run_command_guarded(node_id, cmd_code, channel, param, is_heater, motion_speed))

    def _photometer_not_sent_reason(self):
        if self.window.conductor_emulator_view.mock_mode_enabled():
            return "Mock discovery only: command not sent"
        if self._photometer_pending:
            return "Exchange in progress; command not sent"
        if any(task is not None and not task.done()
               for task in (self._scan_task, self._seq_poll_task)):
            return "Discovery in progress; command not sent"
        return ""

    async def _run_photometer_command(self, node, command, channel=0, param=0):
        self._photometer_pending = True
        view = self.window.photometer_view
        outcome = None
        message = ""
        try:
            workbench = self.window.can_workbench_view
            if not workbench.apply_current_config():
                raise ValueError("Invalid CAN configuration")
            config = workbench.service.config
            readiness_error = self._scan_readiness_error(
                workbench.service.get_adapter_snapshot(), config)
            if readiness_error:
                raise ValueError(readiness_error)

            if command == CMD_SRV_PHOTOMETER_SET_GAIN:
                outcome = PhotometerGainTransaction(node, channel, param)
            elif command == CMD_PHOTOMETER_SCAN:
                outcome = PhotometerScanTransaction(node, command, channel)
            else:
                outcome = PhotometerScanTransaction(node, command)

            logging.info(
                "Photometer command: TX 0x%04X to 0x%02X ch=%d data=%d on %s",
                command, node, channel, param, config.interface)
            result = await self._capture_panel_command(
                self.conductor_emulator.send_photometer_command, node, command, param,
                config.interface, node, command, channel, param, window_ms=1000)
            entries = self._record_active_command_frames(result.frames)
            if workbench.auto_file_logging_enabled():
                workbench.append_auto_file_entries(entries)
            self._emit_panel_exchange(node, result.frames)

            # Validate the complete capture; transport success alone is not DONE.
            outcome = (PhotometerGainTransaction(node, channel, param)
                       if command == CMD_SRV_PHOTOMETER_SET_GAIN
                       else PhotometerScanTransaction(
                           node, command,
                           channel if command == CMD_PHOTOMETER_SCAN else None))
            for raw in result.frames:
                outcome.feed(raw)
            if not result.ok:
                outcome.fail(f"Exchange failed: {result.error}")
            message = outcome.error or (
                outcome.message if outcome.terminal else
                "Capture window ended without DONE/NACK; executor completion unknown")
            if not result.ok:
                message = f"Exchange failed: {result.error}; {message}"
        except Exception as exc:
            logging.exception("Photometer exchange failed")
            message = str(exc)
            if outcome is not None:
                outcome.fail(message)
        finally:
            self._photometer_pending = False
            if command != CMD_SRV_PHOTOMETER_SET_GAIN and node == view.current_node_id:
                view.apply_scan(outcome)
            elif command == CMD_SRV_PHOTOMETER_SET_GAIN and node == view.current_node_id:
                view.exchange_label.setText(
                    f"0x{command:04X} ch{channel}: {message}")
                color = "#777777" if getattr(outcome, "ok", False) else "#B42318"
                view.exchange_label.setStyleSheet(f"color: {color};")
            self.window.conductor_emulator_view.command_result_received.emit(node, message)
            self.window.statusBar().showMessage(f"Photometer 0x{node:02X}: {message}")

    async def _set_all_photometer_gains(self, node, gain):
        """Apply one wiper code to every photometer channel (1..7)."""
        await self._apply_photometer_gains(
            node, {channel: gain for channel in range(1, 8)})

    async def _apply_photometer_mixer(self, node, gains):
        """Apply per-channel wiper codes coming from the node control panel."""
        await self._apply_photometer_gains(node, gains)

    async def _apply_photometer_gains(self, node, gains):
        """Sequentially write the requested 0xF401 wiper codes, one per channel."""
        view = self.window.photometer_view
        panel = self.window.conductor_emulator_view
        if panel.mock_mode_enabled():
            message = "Mock discovery only: commands are not sent."
            panel.command_result_received.emit(node, message)
            self.window.statusBar().showMessage(message)
            return
        if self._photometer_pending:
            message = "Exchange in progress; command not sent"
            panel.command_result_received.emit(node, message)
            self.window.statusBar().showMessage(message)
            return

        successes = []
        failures = []
        message = ""
        failed = False
        try:
            requested = {}
            for channel, code in dict(gains or {}).items():
                channel = int(channel)
                code = int(code)
                if not 1 <= channel <= 7:
                    raise ValueError(
                        f"Photometer channel must be 1..7, got {channel}")
                if not 0 <= code <= 0xFF:
                    raise ValueError("Photometer wiper code must be 0..255")
                requested[channel] = code
            if not requested:
                raise ValueError("Photometer mixer has no channels to write")
            workbench = self.window.can_workbench_view
            if not workbench.apply_current_config():
                raise ValueError("Invalid CAN configuration")
            config = workbench.service.config
            readiness_error = self._scan_readiness_error(
                workbench.service.get_adapter_snapshot(), config)
            if readiness_error:
                raise ValueError(readiness_error)

            self._photometer_pending = True
            for channel, code in sorted(requested.items()):
                result = await self._capture_panel_command(
                    self.conductor_emulator.send_photometer_command, node,
                    CMD_SRV_PHOTOMETER_SET_GAIN, code,
                    config.interface, node, CMD_SRV_PHOTOMETER_SET_GAIN, channel, code,
                    window_ms=1000)
                entries = self._record_active_command_frames(result.frames)
                if workbench.auto_file_logging_enabled():
                    workbench.append_auto_file_entries(entries)
                self._emit_panel_exchange(node, result.frames)
                outcome = PhotometerGainTransaction(node, channel, code)
                for raw in result.frames:
                    outcome.feed(raw)
                if not result.ok:
                    outcome.fail(f"Exchange failed: {result.error}")
                if outcome.ok:
                    successes.append(channel)
                else:
                    failures.append(
                        f"ch{channel}: {outcome.error or outcome.message}")
            failed = bool(failures)
            if failed:
                message = (f"wiper: {len(successes)} OK, "
                           f"{len(failures)} failed — " + "; ".join(failures))
            elif len(set(requested.values())) == 1:
                uniform = next(iter(requested.values()))
                message = (f"wiper 0x{uniform:02X} set on channels "
                           + ", ".join(str(channel) for channel in sorted(requested)))
            else:
                message = ("wiper set: " + ", ".join(
                    f"ch{channel}=0x{code:02X}"
                    for channel, code in sorted(requested.items())))
        except Exception as exc:
            logging.exception("Photometer gain sequence failed")
            failed = True
            message = str(exc)
        finally:
            self._photometer_pending = False
            if node == view.current_node_id:
                view.exchange_label.setText(
                    f"0x{CMD_SRV_PHOTOMETER_SET_GAIN:04X}: {message}")
                view.exchange_label.setStyleSheet(
                    f"color: {'#B42318' if failed else '#777777'};")
            panel.command_result_received.emit(node, message)
            self.window.statusBar().showMessage(f"Photometer 0x{node:02X}: {message}")

    def _start_sensor_command(self, node, command, resource, param):
        view = self.window.sensor_view
        reason = ""
        if self.window.conductor_emulator_view.mock_mode_enabled():
            reason = "Mock discovery only: command not sent"
        elif self._sensor_pending:
            reason = "Exchange in progress; command not sent"
        elif node in self._sensor_unresolved and command in (SEARCH, READ_STATE):
            reason = "Previous Sensor search has no terminal response; position command not sent"
        elif any(task is not None and not task.done() for task in (self._scan_task, self._seq_poll_task)):
            reason = "Discovery in progress; command not sent"
        if reason:
            self.window.statusBar().showMessage(reason)
            view.exchange_label.setText(reason)
            self.window.conductor_emulator_view.command_result_received.emit(
                node, f"0x{command:04X}: NOT SENT — {reason}")
            return
        try:
            transaction = SensorTransaction(node, command, resource, param)
        except ValueError as exc:
            view.exchange_label.setText(str(exc))
            self.window.conductor_emulator_view.command_result_received.emit(
                node, f"0x{command:04X}: NOT SENT — {exc}")
            return
        self._sensor_pending.add(node)
        view.update_identity(self.discovery.discovered_nodes[node])
        view.unresolved_search = node in self._sensor_unresolved
        view.begin_exchange(command)
        panel = self.window.conductor_emulator_view
        dialog = getattr(panel, "_active_dialogs", {}).get(node)
        capture_window_ms = (dialog.sensor_capture_seconds.value() * 1000
                             if dialog is not None and command == SEARCH else 30000)
        asyncio.create_task(self._run_sensor_command(transaction, capture_window_ms))

    async def _run_sensor_command(self, transaction, capture_window_ms=30000):
        node, command = transaction.node, transaction.command
        view = self.window.sensor_view
        outcome = transaction
        message = ""
        streamed_search_samples = 0
        try:
            workbench = self.window.can_workbench_view
            if not workbench.apply_current_config():
                raise ValueError("Invalid CAN configuration")
            config = workbench.service.config
            error = self._scan_readiness_error(workbench.service.get_adapter_snapshot(), config)
            if error:
                raise ValueError(error)

            def on_frame(raw):
                nonlocal streamed_search_samples
                # This callback runs on the Qt/asyncio loop, not the socket thread.
                entries = self._record_active_command_frames((raw,))
                if workbench.auto_file_logging_enabled():
                    workbench.append_auto_file_entries(entries)
                if command not in SERVICES:
                    self._emit_panel_exchange(node, (raw,), transaction.param if command == 0xF005 else None)
                previous_count = transaction.data_count
                if transaction.feed(raw) and not transaction.error:
                    if (command == SEARCH and transaction.data_count > previous_count
                            and transaction.snapshot is not None and view.current_node_id == node):
                        view.show_snapshot(transaction.snapshot)
                        streamed_search_samples = transaction.data_count
                    view.exchange_label.setText(f"0x{command:04X}: {transaction.message}")

            result = await self._capture_panel_command(
                self.conductor_emulator.send_sensor_command, node, command, transaction.param,
                config.interface, node, command, transaction.resource, transaction.param,
                window_ms=(capture_window_ms if command == SEARCH else
                           (SERVICE_WINDOW_MS if command in SERVICES else SENSOR_DOMAIN_WINDOW_MS)),
                on_frame=on_frame)
            if command in SERVICES:
                self._emit_panel_exchange(node, result.frames, transaction.param if command == 0xF005 else None)
            # Validate the complete capture as well; never rely on passive-monitor
            # scheduling or publish a successful result based on transport alone.
            outcome = SensorTransaction(node, command, transaction.resource, transaction.param)
            for raw in result.frames:
                previous_count = outcome.data_count
                outcome.feed(raw)
                if (command == SEARCH and not outcome.error
                        and outcome.data_count > previous_count
                        and outcome.data_count > streamed_search_samples
                        and outcome.snapshot is not None and view.current_node_id == node):
                    view.show_snapshot(outcome.snapshot)
            message = outcome.error or (outcome.message if outcome.terminal else
                       "Capture window ended without DONE/NACK; executor completion unknown")
            if not result.ok:
                message = f"Exchange failed: {result.error}; {message}"
                if command in SERVICES:
                    outcome.fail(message)
            if command == SEARCH and result.frames and not outcome.terminal:
                self._sensor_unresolved[node] = outcome
            if outcome.ok:
                if command == SET_MASK:
                    self._sensor_readback_expected[node] = transaction.param
                elif command == GET_MASK and node in self._sensor_readback_expected:
                    expected = self._sensor_readback_expected.pop(node)
                    if outcome.mask != expected:
                        message = f"RAM readback mismatch: requested 0x{expected:08X}, returned 0x{outcome.mask:08X}"
                    else:
                        message = f"DONE; RAM readback verified: 0x{outcome.mask:08X}"
                if outcome.snapshot is not None and command != SEARCH:
                    view.show_snapshot(outcome.snapshot)
                if command in SERVICES:
                    message = self._apply_common_service_effects(
                        node, command, outcome.service_result, transaction.param).message
        except Exception as exc:
            logging.exception("Sensor exchange failed")
            message = str(exc)
            if command in SERVICES:
                outcome.fail(message)
            # Preserve uncertainty if a search may already have been transmitted.
            if command == SEARCH and transaction.ack and not transaction.terminal:
                self._sensor_unresolved[node] = transaction
        finally:
            self._sensor_pending.discard(node)
            view.apply_result(outcome, f"0x{command:04X}: {message}", node in self._sensor_unresolved)
            dialog = getattr(self.window.conductor_emulator_view, "_active_dialogs", {}).get(node)
            if dialog is not None and hasattr(dialog, "sensor_configuration"):
                if command == SET_MASK or (command == GET_MASK and outcome.ok):
                    dialog.sensor_configuration.set_confirmed_mask(
                        outcome.mask if command == GET_MASK and outcome.ok else None)
            summary = (format_service_result(command, replace(outcome.service_result, message=message,
                       ok=outcome.ok and not outcome.error)) if command in SERVICES else message)
            reply_node = transaction.param if command == 0xF005 and outcome.ok else node
            self.window.conductor_emulator_view.command_result_received.emit(reply_node, summary)
            self.window.statusBar().showMessage(f"Sensors 0x{node:02X}: {message}")
        if outcome.ok and command == SET_MASK:
            # SET confirms application, while GET supplies independent readback.
            self._start_sensor_command(node, GET_MASK, 0, 0)

    def _handle_sensor_late_response(self, raw):
        """A late terminal response can close an unresolved timed-out search.

        Only consume the matching terminal here. Late DATA stays in the CAN
        log; duplicated passive/capture frames must not create a new snapshot.
        """
        decoded = decode_frame(raw)
        fields = decoded.id_fields
        if fields is None or fields.dst != CAN_ADDR_CONDUCTOR:
            return
        node = fields.src
        if node in self._sensor_pending or node not in self._sensor_unresolved:
            return
        if (not raw.is_extended_id or raw.dlc != 8 or fields.reserved
                or decoded.command_code != SEARCH):
            return
        if decoded.frame_type == "DONE" and raw.data[3:] == bytes(5):
            message = "Late SEARCH DONE: search closed; read fresh state before interpreting position"
        elif decoded.frame_type == "NACK" and raw.data[4:] == bytes(4):
            message = f"Late SEARCH NACK 0x{decoded.error_code:04X}: search closed"
        else:
            return
        self._sensor_unresolved.pop(node)
        view = self.window.sensor_view
        if view.current_node_id == node:
            view.unresolved_search = False
            view.exchange_label.setText(message)

    def _heater_result(self, node_id, message):
        self.window.conductor_emulator_view.command_result_received.emit(node_id, message)
        self.window.statusBar().showMessage(message)
        logging.info("Heater/Cooler 0x%02X: %s", node_id, message)

    async def _run_command_guarded(self, node_id, cmd_code, channel, param, is_heater, motion_speed=None):
        try:
            options = {"motion_speed": motion_speed} if cmd_code in MOTION_COMMANDS else {}
            await self._run_emulator_command(node_id, cmd_code, channel, param, **options)
        except Exception as exc:
            logging.exception("Executor command failed")
            if cmd_code in SERVICES:
                self._notify_diagnostic_result(node_id, cmd_code, param, ServiceResult(False, f"Exchange failed: {exc}"))
                message = format_service_result(cmd_code, ServiceResult(False, f"Exchange failed: {exc}"))
                self.window.conductor_emulator_view.command_result_received.emit(node_id, message)
                self.window.statusBar().showMessage(message)
            elif is_heater:
                self._heater_result(node_id, f"Command failed: {exc}")
        finally:
            self._generic_pending = max(0, self._generic_pending - 1)
            if is_heater:
                self._heater_pending.discard(node_id)

    def _notify_diagnostic_result(self, node, command, param, result):
        if command in (0xF020, 0xF021):
            self.window.conductor_emulator_view.diagnostic_exchange_completed.emit(node, command, param, result)

    async def _run_emulator_command(self, node_id, cmd_code, channel, param, motion_speed=None):
        if self.window.conductor_emulator_view.mock_mode_enabled():
            message = "Mock discovery only: commands are not sent."
            self.window.conductor_emulator_view.command_result_received.emit(node_id, message)
            self.window.statusBar().showMessage(message)
            self._notify_diagnostic_result(node_id, cmd_code, param, ServiceResult(False, message))
            return
        if not self.window.can_workbench_view.apply_current_config():
            self.window.statusBar().showMessage("Command failed: invalid CAN config.")
            self._notify_diagnostic_result(node_id, cmd_code, param, ServiceResult(False, "Invalid CAN config"))
            return

        config = self.window.can_workbench_view.service.config
        snapshot = self.window.can_workbench_view.service.get_adapter_snapshot()
        readiness_error = self._scan_readiness_error(snapshot, config)
        if readiness_error:
            self.window.statusBar().showMessage(f"Command failed: {readiness_error}")
            self._notify_diagnostic_result(node_id, cmd_code, param, ServiceResult(False, readiness_error))
            return

        self.window.statusBar().showMessage(
            f"Sending command 0x{cmd_code:04X} to 0x{node_id:02X} ch={channel} param={param}..."
        )
        logging.info(
            "Emulator Command: TX command 0x%04X to 0x%02X ch=%d param=%d on %s",
            cmd_code,
            node_id,
            channel,
            param,
            config.interface,
        )

        # Bind the interpretation of the in-flight response to this exact command.
        self.window.conductor_emulator_view.record_command(node_id, cmd_code)

        is_heater = self.discovery.discovered_nodes.get(node_id, {}).get("type_id") == 0x07
        heater_view = self.window.heater_cooler_view
        if is_heater and (cmd_code in HEATER_COMMANDS or cmd_code in (0xF002, 0xF005, 0xF006)):
            affected = channel if cmd_code in (0x0801, 0x0802, 0x0803, 0x0804, 0x0810) else None
            heater_view.invalidate_status(affected, "awaiting GET_STATUS")

        is_fluidics = self.discovery.discovered_nodes.get(node_id, {}).get("type_id") == 0x03
        fluidics_service = is_fluidics and cmd_code in SERVICES
        options = ({"window_ms": SERVICE_WINDOW_MS, "complete_response": True}
                   if cmd_code in SERVICES else {})
        if cmd_code in (0x0601, 0x0603, 0x0604):
            # Scanner: GPIO handshake/prep up to 6 s plus the read timeout;
            # 0603/0604 are a 3 s engine capture plus a processing margin.
            window_ms = scanner_window_ms(cmd_code, param)
            options = {"window_ms": window_ms, "complete_response": True}
        if cmd_code == 0xF007:
            for view in self.window.participant_views.values():
                view.begin_can_status(node_id)
        if cmd_code in MOTION_COMMANDS:
            options["motion_speed"] = motion_speed
        result = await self._capture_panel_command(
            self.conductor_emulator.send_command, node_id, cmd_code, param,
            config.interface, node_id, cmd_code, channel, param, **options)
        
        logged_entries = self._record_active_command_frames(result.frames)
        if is_fluidics:
            # The passive monitor owns live events. Use the capture only when
            # that monitor is absent, avoiding duplicate channel updates.
            for entry in logged_entries:
                self._handle_fluidics_frames(entry.decoded.id_fields, entry.decoded, entry.raw)
        monitor = getattr(self.window.can_workbench_view.service, "monitor", None)
        if (result.ok and cmd_code not in SERVICES and
                self.discovery.discovered_nodes.get(node_id, {}).get("type_id") in (5, 6)
                and not getattr(monitor, "is_running", False)):
            for raw in result.frames:
                decoded = decode_frame(raw)
                self._handle_scanner_frames(decoded.id_fields, decoded, raw)
                self._handle_lld_frames(decoded.id_fields, decoded, raw)
        if self.window.can_workbench_view.auto_file_logging_enabled():
            self.window.can_workbench_view.append_auto_file_entries(logged_entries)

        # Typed panels consume one ordered capture before their parsed summary.
        # Legacy panels retain Listen for responses to long-running commands;
        # without Listen they can still display the captured immediate response.
        if is_heater or cmd_code in SERVICES:
            self._emit_panel_exchange(node_id, result.frames, param if cmd_code == 0xF005 else None)
        else:
            self._emit_panel_exchange(node_id, tuple(entry.raw for entry in logged_entries),
                                      param if cmd_code == 0xF005 else None)

        if cmd_code in (0x0603, 0x0604):
            from domain.scanner import format_scanner_revision_capture, format_scanner_beep_capture
            from domain.observed_domain import ObservedDomainReply
            observer = ObservedDomainReply(node_id, (cmd_code,))
            revision_result = None
            for raw in result.frames:
                observed = observer.feed(decode_frame(raw))
                if observed is not None:
                    revision_result = observed
            if revision_result is not None:
                formatter = format_scanner_beep_capture if cmd_code == 0x0604 else format_scanner_revision_capture
                message = (formatter(revision_result.payload)
                           if revision_result.ok else revision_result.message)
                self.window.conductor_emulator_view.command_result_received.emit(node_id, message)
                self.window.statusBar().showMessage(message)
                return

        service_outcome = None
        if cmd_code in SERVICES:
            info = self.discovery.discovered_nodes.get(node_id, {})
            service_outcome = parse_service_exchange(result.frames, node_id, cmd_code, param,
                                                     device_type=info.get("type_id"),
                                                     channels=info.get("channels"))
            if not result.ok:
                service_outcome = replace(service_outcome, ok=False, message=f"Exchange failed: {result.error}")
            service_outcome = self._apply_common_service_effects(node_id, cmd_code, service_outcome, param)
            self._notify_diagnostic_result(node_id, cmd_code, param, service_outcome)
        if cmd_code == 0xF007:
            outcome = service_outcome
            for view in self.window.participant_views.values():
                view.apply_can_status(node_id, outcome)
            message = format_service_result(cmd_code, outcome)
            self.window.conductor_emulator_view.command_result_received.emit(node_id, message)
            self.window.statusBar().showMessage(message)
            return

        if service_outcome is not None and not result.ok:
            message = format_service_result(cmd_code, service_outcome)
            self.window.conductor_emulator_view.command_result_received.emit(node_id, message)
            self.window.statusBar().showMessage(message)
            return

        if not result.ok:
            message = f"Exchange failed: {result.error}"
            self.window.conductor_emulator_view.command_result_received.emit(node_id, message)
            self.window.statusBar().showMessage(message)
            return
        observer = self._domain_observers.get(node_id)
        if cmd_code not in SERVICES and observer is not None and observer.command == cmd_code:
            message = "Capture ended without DONE/NACK; executor completion unknown"
            self.window.conductor_emulator_view.command_result_received.emit(node_id, message)
            self.window.statusBar().showMessage(message)
            return

        if is_heater:
            if not result.ok:
                self._heater_result(node_id, f"Exchange failed: {result.error}")
                return
            if cmd_code in HEATER_COMMANDS:
                outcome = parse_heater_exchange(result.frames, node_id, cmd_code, channel)
                if outcome.status is not None and heater_view.current_node_id == node_id:
                    heater_view.update_status(outcome.status)
                self._heater_result(node_id, f"0x{cmd_code:04X}: {outcome.message}")
                return

        if is_fluidics:
            panel = self.window.conductor_emulator_view
            if not result.ok:
                message = f"Exchange failed: {result.error}"
            elif fluidics_service:
                outcome = service_outcome
                message = format_service_result(cmd_code, outcome)
            else:
                message = "Command sent; see ACK/NACK/DONE in the live CAN log."
                if not self.window.can_workbench_view.service.monitor.is_running:
                    message += " Monitor is off: delayed DONE is not observed."
            panel.command_result_received.emit(param if cmd_code == 0xF005 and outcome.ok else node_id, message)
            self.window.statusBar().showMessage(message)
            return

        if service_outcome is not None:
            message = format_service_result(cmd_code, service_outcome)
            self.window.conductor_emulator_view.command_result_received.emit(
                param if cmd_code == 0xF005 and service_outcome.ok else node_id, message)
            self.window.statusBar().showMessage(message)
        elif cmd_code in MOTION_COMMANDS:
            message = ("Запрос передан; результат смотрите по ACK/NACK/DONE в CAN-журнале."
                       if result.ok else f"Exchange failed: {result.error}")
            monitor = getattr(self.window.can_workbench_view.service, "monitor", None)
            if result.ok and not getattr(monitor, "is_running", False):
                message += " Listen выключен: поздний DONE не наблюдается."
            self.window.conductor_emulator_view.command_result_received.emit(node_id, message)
            self.window.statusBar().showMessage(message)
        else:
            self.window.statusBar().showMessage("Command sent.")

    def _thermo_result(self, node, command, channel, outcome):
        self.window.conductor_emulator_view.thermo_exchange_completed.emit(
            node, command, channel, outcome)

    async def _run_thermo_command(self, node, command, channel, param):
        outcome = ThermoExchange(False, "Exchange failed")
        try:
            workbench = self.window.can_workbench_view
            if not workbench.apply_current_config():
                raise ValueError("Invalid CAN configuration")
            config = workbench.service.config
            error = self._scan_readiness_error(workbench.service.get_adapter_snapshot(), config)
            if error:
                raise ValueError(error)
            if command == 0xF007:
                self.window.thermo_view.begin_can_status(node)
            result = await self._capture_panel_command(
                self.conductor_emulator.send_command, node, command, param,
                config.interface, node, command, channel, param,
                window_ms=(SERVICE_WINDOW_MS if command in SERVICES
                           else THERMO_MEASUREMENT_WINDOW_MS),
                complete_response=True)
            entries = self._record_active_command_frames(result.frames)
            if workbench.auto_file_logging_enabled():
                workbench.append_auto_file_entries(entries)
            # Panel order comes from the completed socket exchange, independently
            # of the passive monitor's asynchronously delivered frame queue.
            self._emit_panel_exchange(node, result.frames, param if command == 0xF005 else None)
            outcome = (parse_thermo_exchange(result.frames, node, command, channel, param)
                       if result.ok else ThermoExchange(False, result.error))
            view = self.window.thermo_view
            if view.current_node_id == node:
                view.apply_exchange(command, channel, outcome)
            outcome = self._apply_common_service_effects(node, command, outcome, param)
            self.window.statusBar().showMessage(f"Thermo 0x{node:02X}: {outcome.message}")
        except Exception as exc:
            logging.exception("Thermo exchange failed")
            outcome = ThermoExchange(False, str(exc))
            if self.window.thermo_view.current_node_id == node:
                self.window.thermo_view.apply_exchange(command, channel, outcome)
        finally:
            self._thermo_pending.discard(node)
            self._thermo_result(node, command, channel, outcome)

    def handle_can_frame_for_fluidics(self, entry):
        raw = entry.raw
        decoded = entry.decoded
        if not decoded or not decoded.id_fields:
            return

        self._observe_health_domain_transaction(decoded)

        fields = decoded.id_fields
        self._handle_sensor_late_response(raw)
        service_copy = self._passive_service_filter.consumes(decoded)
        participant_node = fields.dst if fields.src == CAN_ADDR_CONDUCTOR else fields.src
        if self.discovery.discovered_nodes.get(participant_node, {}).get("type_id") in (0x02, 0x04, 0x07, 0x08):
            # Passive traffic remains in CAN Workbench. Typed command panels
            # are populated by the active exchange, including when Listen is on.
            return
        is_heater_frame = self.discovery.discovered_nodes.get(participant_node, {}).get("type_id") == 0x07
        
        # Dispatch to visual console:
        # - device responses (ACK/DATA/DONE) -> shown in that device's panel (RX);
        # - directed requests from the Conductor (src=0x10), e.g. Host commands
        #   forwarded to a node -> shown in the destination node's panel (TX).
        if not service_copy and fields.src != CAN_ADDR_CONDUCTOR:
            self.window.conductor_emulator_view.device_log_received.emit(fields.src, decoded)

        elif (
            not service_copy and fields.msg_type == CAN_MSG_TYPE_COMMAND and fields.dst != CAN_ADDR_BROADCAST
        ):
            self.window.conductor_emulator_view.device_log_received.emit(
                fields.dst, decoded
            )

        # Dispatch per node
        if is_heater_frame:
            # Heater identity follows discovery, including reassigned addresses.
            # Its completed active exchange owns interpretation, not legacy
            # handlers that route other executors by their default NodeID.
            return
        if self.discovery.discovered_nodes.get(participant_node, {}).get("type_id") == 0x02:
            # Completed active exchanges own Thermo data; passive Listen is log-only.
            return
        self._handle_fluidics_frames(fields, decoded, raw)
        self._handle_scanner_frames(fields, decoded, raw)
        self._handle_lld_frames(fields, decoded, raw)

    def _handle_fluidics_frames(self, fields, decoded, raw):
        """Show wire facts for the discovered Fluidics node, never inferred GPIO."""
        view = self.window.fluidics_view
        if fields is None:
            return
        node = view.current_node_id
        if self.discovery.discovered_nodes.get(node, {}).get("type_id") != 0x03:
            return
        if not raw.is_extended_id or raw.dlc != 8 or fields.reserved:
            return
        request = fields.src == CAN_ADDR_CONDUCTOR and fields.dst == node
        response = fields.src == node and fields.dst == CAN_ADDR_CONDUCTOR
        if not (request or response):
            return
        cmd = decoded.command_code
        if cmd not in (0x0201, 0x0202, 0x0203, 0x0204, 0x0205, 0xF002, 0xF006):
            return
        if request and decoded.frame_type == "COMMAND":
            view.exchange_label.setText(f"0x{cmd:04X} requested; awaiting executor reply")
            # Neither an outgoing command nor ACK proves that GPIO changed.
            return
        if not response:
            return
        if decoded.frame_type == "NACK":
            view.exchange_label.setText(decoded.description)
            # NACK carries no channel. Preserve prior channel evidence.
            return
        if decoded.frame_type == "ACK":
            view.exchange_label.setText(f"0x{cmd:04X} ACK; execution not yet confirmed")
            return
        if decoded.frame_type != "DONE":
            return
        view.exchange_label.setText(f"0x{cmd:04X} DONE received")
        if cmd in (0xF002, 0xF006):
            view.invalidate_channels("reset; rescan required")
            return
        channel = raw.data[3]
        labels = {
            0x0201: "RUN completed (DONE)",
            0x0202: "START confirmed; current state unknown",
            0x0203: "STOP completed (DONE)",
            0x0204: "OPEN confirmed; current state unknown",
            0x0205: "CLOSE completed (DONE)",
        }
        view.update_channel_state(channel, False, labels[cmd])

    def _observe_domain_reply(self, view, type_id, commands, decoded):
        from domain.observed_domain import ObservedDomainReply
        node = view.current_node_id
        info = self.discovery.discovered_nodes.get(node, {})
        if info.get("type_id") != type_id:
            return None
        identity = (node, info.get("uid"))
        observer = self._domain_observers.get(node)
        if observer is None or observer.identity != identity:
            observer = ObservedDomainReply(node, commands, identity)
            self._domain_observers[node] = observer
        return observer.feed(decoded)

    def _handle_scanner_frames(self, fields, decoded, raw):
        view = self.window.scanner_view
        result = self._observe_domain_reply(view, 5, (0x0601, 0x0602), decoded)
        if (fields is not None and fields.src == CAN_ADDR_CONDUCTOR
                and fields.dst == view.current_node_id and decoded.frame_type == "COMMAND"
                and self.discovery.discovered_nodes.get(view.current_node_id, {}).get("type_id") == 5
                and decoded.command_code in (0x0601, 0x0602)):
            view.set_scan_state("Request sent; awaiting complete Scanner reply", False)
        if result is None:
            return
        if result.ok:
            view.show_barcode(result.payload.decode("ascii"))
            view.set_scan_state("Last complete barcode reply", False)
            if result.command == 0x0601:
                view.update_scan_stats(success=1)
        else:
            view.set_scan_state(result.message, False)
            view.update_scan_stats(timeout=1 if result.error_code == 0xE603 else 0,
                                   error=0 if result.error_code == 0xE603 else 1)

    def _handle_lld_frames(self, fields, decoded, raw):
        import struct
        view = self.window.lld_view
        result = self._observe_domain_reply(view, 6, (0x0701, 0x0702, 0x0703), decoded)
        if result is None:
            return
        if not result.ok:
            view.set_lld_state(result.message, False)
        elif result.command == 0x0701:
            f1, f2, difference, baseline, state = struct.unpack("<iiiiB", result.payload)
            view.update_f1(f1)
            view.update_f2(f2)
            view.update_f_diff(difference)
            view.update_baseline(baseline)
            view.set_lld_state_from_int(state)
        elif result.command == 0x0704:
            view.show_touch_event(struct.unpack_from("<i", result.payload)[0])
        else:
            view.set_lld_state(f"0x{result.command:04X} DONE; read 0x0701 for state", False)

async def main():
    app = QApplication(sys.argv)
    loop = QEventLoop(app)
    asyncio.set_event_loop(loop)

    logging.basicConfig(level=logging.INFO)
    logging.getLogger().setLevel(logging.INFO)

    controller = AppController()
    window = MainWindow(controller)
    controller.set_window(window)

    handler = LogHandler(window.console)
    handler.setFormatter(logging.Formatter('%(asctime)s [%(levelname)s] %(message)s', '%H:%M:%S'))
    logging.getLogger().addHandler(handler)

    logging.info("Analyzer Service Studio started.")

    from PySide6.QtCore import QTimer
    QTimer.singleShot(100, window.can_workbench_view.start_background_monitoring)

    window.show()

    with loop:
        await loop.run_forever()

if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        pass
