import sys
import asyncio
import logging
from PySide6.QtWidgets import QApplication
from qasync import QEventLoop

from application.conductor_emulator_service import ConductorEmulatorService
from application.host_emulator_service import HostEmulatorService
from domain.adapter_models import AdapterCanState
from core.discovery import DiscoveryManager
from domain.heater_cooler import HEATER_COMMANDS, parse_heater_exchange
from domain.thermo import ThermoExchange, parse_thermo_exchange
from domain.fluidics import parse_fluidics_service
from domain.sensor import SensorTransaction, SEARCH, READ_STATE, SET_MASK, GET_MASK
from views.main_window import MainWindow
from views.log_console import LogHandler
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
        self._scanner_data_buf = bytearray()
        self._lld_status_buf = bytearray()
        self._heater_pending = set()
        self._thermo_pending = set()
        self._sensor_pending = set()
        self._sensor_unresolved = {}
        self._sensor_readback_expected = {}

    def set_window(self, window):
        self.window = window
        self.window.conductor_emulator_view.thermo_poll_allowed = self._thermo_poll_allowed
        self.window.discovery.node_selected.connect(self.handle_node_selected)
        self.window.conductor_emulator_view.system_scan_requested.connect(self.handle_scan)
        self.window.conductor_emulator_view.sequential_poll_requested.connect(self.handle_sequential_poll)
        self.window.conductor_emulator_view.emulator_command_requested.connect(self.handle_emulator_command)
        self.window.can_workbench_view.service.add_frame_listener(self.handle_can_frame_for_fluidics)

        # Host emulator connections
        self.window.host_emulator_view.connect_requested.connect(self.handle_host_connect)
        self.window.host_emulator_view.disconnect_requested.connect(self.handle_host_disconnect)
        self.window.host_emulator_view.command_requested.connect(self.handle_host_command)
        self.host_emulator.log_received.connect(self.window.host_emulator_view.append_log)
        self.host_emulator.state_changed.connect(self.window.host_emulator_view.set_connected_state)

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
            entries.append(
                self.window.can_workbench_view.service.record_frame(
                    raw,
                    notify_listeners=False,
                    visible_in_live=True,
                )
            )
        return tuple(entries)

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

    def handle_node_selected(self, addr):
        self.selected_addr = addr
        info = self.discovery.discovered_nodes.get(addr)
        if info:
            self.window.select_participant_for_info(addr, info)
            self.window.statusBar().showMessage(f"Selected Node: 0x{addr:02X}")

    def handle_emulator_command(self, node_id, cmd_code, channel, param):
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
        asyncio.create_task(self._run_command_guarded(node_id, cmd_code, channel, param, is_heater))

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
        try:
            workbench = self.window.can_workbench_view
            if not workbench.apply_current_config():
                raise ValueError("Invalid CAN configuration")
            config = workbench.service.config
            error = self._scan_readiness_error(workbench.service.get_adapter_snapshot(), config)
            if error:
                raise ValueError(error)

            def on_frame(raw):
                # This callback runs on the Qt/asyncio loop, not the socket thread.
                entries = self._record_active_command_frames((raw,))
                if workbench.auto_file_logging_enabled():
                    workbench.append_auto_file_entries(entries)
                self._emit_panel_exchange(node, (raw,), transaction.param if command == 0xF005 else None)
                if transaction.feed(raw) and not transaction.error:
                    if command == SEARCH and transaction.snapshot is not None and view.current_node_id == node:
                        view.show_snapshot(transaction.snapshot)
                    view.exchange_label.setText(f"0x{command:04X}: {transaction.message}")

            result = await self.conductor_emulator.send_sensor_command(
                config.interface, node, command, transaction.resource, transaction.param,
                window_ms=capture_window_ms if command == SEARCH else 1500,
                on_frame=on_frame)
            # Validate the complete capture as well; never rely on passive-monitor
            # scheduling or publish a successful result based on transport alone.
            outcome = SensorTransaction(node, command, transaction.resource, transaction.param)
            for raw in result.frames:
                outcome.feed(raw)
            message = outcome.error or (outcome.message if outcome.terminal else
                       "Capture window ended without DONE/NACK; executor completion unknown")
            if not result.ok:
                message = f"Exchange failed: {result.error}; {message}"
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
                if outcome.snapshot is not None:
                    view.show_snapshot(outcome.snapshot)
                if command == 0xF001:
                    self.discovery.discovered_nodes[node] = outcome.identity
                    self._apply_scan_nodes(self.discovery.discovered_nodes)
                elif command == 0xF005:
                    info = dict(self.discovery.discovered_nodes.pop(node), addr=transaction.param)
                    self.discovery.discovered_nodes[transaction.param] = info
                    panel = self.window.conductor_emulator_view
                    dialog = panel._active_dialogs.pop(node, None)
                    if dialog is not None:
                        dialog.node_id, dialog.info = transaction.param, info
                        dialog.setWindowTitle(f"Control Panel: Node 0x{transaction.param:02X} (Sensors)")
                        panel._active_dialogs[transaction.param] = dialog
                    self._apply_scan_nodes(self.discovery.discovered_nodes)
                elif command in (0xF002, 0xF006):
                    self._sensor_unresolved.pop(node, None)
                    self.discovery.discovered_nodes.pop(node, None)
                    self._apply_scan_nodes(self.discovery.discovered_nodes)
                    message += "; rescan required"
        except Exception as exc:
            logging.exception("Sensor exchange failed")
            message = str(exc)
            # Preserve uncertainty if a search may already have been transmitted.
            if command == SEARCH and transaction.ack and not transaction.terminal:
                self._sensor_unresolved[node] = transaction
        finally:
            self._sensor_pending.discard(node)
            view.apply_result(outcome, f"0x{command:04X}: {message}", node in self._sensor_unresolved)
            self.window.conductor_emulator_view.command_result_received.emit(node, message)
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

    async def _run_command_guarded(self, node_id, cmd_code, channel, param, is_heater):
        try:
            await self._run_emulator_command(node_id, cmd_code, channel, param)
        except Exception as exc:
            logging.exception("Executor command failed")
            if is_heater:
                self._heater_result(node_id, f"Command failed: {exc}")
        finally:
            if is_heater:
                self._heater_pending.discard(node_id)

    async def _run_emulator_command(self, node_id, cmd_code, channel, param):
        if not self.window.can_workbench_view.apply_current_config():
            self.window.statusBar().showMessage("Command failed: invalid CAN config.")
            return

        config = self.window.can_workbench_view.service.config
        snapshot = self.window.can_workbench_view.service.get_adapter_snapshot()
        readiness_error = self._scan_readiness_error(snapshot, config)
        if readiness_error:
            self.window.statusBar().showMessage(f"Command failed: {readiness_error}")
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
        fluidics_service = is_fluidics and 0xF001 <= cmd_code <= 0xF007
        options = {"window_ms": 1000, "complete_response": True} if fluidics_service else {}
        result = await self.conductor_emulator.send_command(
            config.interface, node_id, cmd_code, channel, param, **options)
        
        logged_entries = self._record_active_command_frames(result.frames)
        if is_fluidics:
            # The passive monitor owns live events. Use the capture only when
            # that monitor is absent, avoiding duplicate channel updates.
            for entry in logged_entries:
                self._handle_fluidics_frames(entry.decoded.id_fields, entry.decoded, entry.raw)
        if self.window.can_workbench_view.auto_file_logging_enabled():
            self.window.can_workbench_view.append_auto_file_entries(logged_entries)

        # Typed panels consume one ordered capture before their parsed summary.
        # Legacy panels retain Listen for responses to long-running commands;
        # without Listen they can still display the captured immediate response.
        if is_heater:
            self._emit_panel_exchange(node_id, result.frames, param if cmd_code == 0xF005 else None)
        else:
            self._emit_panel_exchange(node_id, tuple(entry.raw for entry in logged_entries),
                                      param if cmd_code == 0xF005 else None)

        if is_heater:
            if not result.ok:
                self._heater_result(node_id, f"Exchange failed: {result.error}")
                return
            if cmd_code in HEATER_COMMANDS or cmd_code == 0xF007:
                outcome = parse_heater_exchange(result.frames, node_id, cmd_code, channel)
                if outcome.status is not None and heater_view.current_node_id == node_id:
                    heater_view.update_status(outcome.status)
                if outcome.ok and outcome.metrics and heater_view.current_node_id == node_id:
                    from views.conductor_emulator_view import METRIC_NAMES
                    for metric, value in outcome.metrics:
                        name = METRIC_NAMES.get(metric, f"0x{metric:04X}")
                        heater_view.update_stats(name, value)
                        self._heater_result(node_id, f"F007: {name} = {value}")
                self._heater_result(node_id, f"0x{cmd_code:04X}: {outcome.message}")
                return

        if is_fluidics:
            panel = self.window.conductor_emulator_view
            if not result.ok:
                message = f"Exchange failed: {result.error}"
            elif fluidics_service:
                outcome = parse_fluidics_service(result.frames, node_id, cmd_code, param)
                message = f"0x{cmd_code:04X}: {outcome.message}"
                if outcome.uid is not None:
                    message += f" | UID={outcome.uid.hex().upper()}"
                if outcome.ok and outcome.metrics:
                    from views.conductor_emulator_view import METRIC_NAMES
                    for metric, value in outcome.metrics:
                        self.window.fluidics_view.update_stats(METRIC_NAMES.get(metric, str(metric)), value)
                if outcome.ok and cmd_code == 0xF005:
                    info = dict(self.discovery.discovered_nodes.pop(node_id))
                    info["addr"] = param
                    self.discovery.discovered_nodes[param] = info
                    dialog = panel._active_dialogs.pop(node_id, None)
                    if dialog is not None:
                        dialog.node_id = param
                        dialog.info = info
                        dialog.setWindowTitle(f"Control Panel: Node 0x{param:02X} (Fluidics)")
                        panel._active_dialogs[param] = dialog
                    self._apply_scan_nodes(self.discovery.discovered_nodes)
                    node_id = param
                if outcome.ok and cmd_code in (0xF002, 0xF006):
                    self.window.fluidics_view.invalidate_channels("reset outcome; rescan required")
            else:
                message = "Command sent; see ACK/NACK/DONE in the live CAN log."
                if not self.window.can_workbench_view.service.monitor.is_running:
                    message += " Monitor is off: delayed DONE is not observed."
            panel.command_result_received.emit(node_id, message)
            self.window.statusBar().showMessage(message)
            return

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
            result = await self.conductor_emulator.send_command(
                config.interface, node, command, channel, param,
                window_ms=2000, complete_response=True)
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
            if outcome.ok and command == 0xF005:
                info = self.discovery.discovered_nodes.pop(node, None)
                if info:
                    info = dict(info, addr=param)
                    self.discovery.discovered_nodes[param] = info
                    self._apply_scan_nodes(self.discovery.discovered_nodes)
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

        fields = decoded.id_fields
        self._handle_sensor_late_response(raw)
        participant_node = fields.dst if fields.src == CAN_ADDR_CONDUCTOR else fields.src
        if self.discovery.discovered_nodes.get(participant_node, {}).get("type_id") in (0x02, 0x07, 0x08):
            # Passive traffic remains in CAN Workbench. Typed command panels
            # are populated by the active exchange, including when Listen is on.
            return
        is_heater_frame = self.discovery.discovered_nodes.get(participant_node, {}).get("type_id") == 0x07
        
        # Dispatch to visual console:
        # - device responses (ACK/DATA/DONE) -> shown in that device's panel (RX);
        # - directed requests from the Conductor (src=0x10), e.g. Host commands
        #   forwarded to a node -> shown in the destination node's panel (TX).
        if fields.src != CAN_ADDR_CONDUCTOR:
            self.window.conductor_emulator_view.device_log_received.emit(fields.src, decoded)

            # F007 health-status DATA is only meaningful right after a GET_STATUS poll.
            last_cmd = self.window.conductor_emulator_view.last_cmd_for(fields.src)
            if (not is_heater_frame
                    and self.discovery.discovered_nodes.get(participant_node, {}).get("type_id") not in (0x02, 0x03)
                    and last_cmd == 0xF007
                    and getattr(decoded, 'subtype_label', None) == 'DATA'
                    and len(decoded.payload) == 6):
                import struct
                metric_id, value = struct.unpack('<HI', decoded.payload)
                METRIC_NAMES = {
                    1: "RX_TOTAL", 2: "TX_TOTAL", 3: "RX_Q_OVF", 4: "TX_Q_OVF",
                    5: "DISPATCH_OVF", 6: "DROP_NOT_EXT", 7: "DROP_WRONG_DST",
                    8: "DROP_WRONG_TYPE", 9: "DROP_WRONG_DLC", 10: "TX_MB_TOUT",
                    11: "TX_HAL_ERR", 12: "ERR_CB", 13: "ERR_WARN", 14: "ERR_PASSIVE",
                    15: "BUS_OFF", 16: "LAST_HAL_ERR", 17: "LAST_ESR", 18: "APP_Q_OVF"
                }
                if metric_id in METRIC_NAMES:
                    m_name = METRIC_NAMES[metric_id]
                    for view in self.window.participant_views.values():
                        if view.current_node_id == fields.src and view.device_type != 0x07:
                            view.update_stats(m_name, value)
        elif (
            fields.msg_type == CAN_MSG_TYPE_COMMAND and fields.dst != CAN_ADDR_BROADCAST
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

    def _handle_scanner_frames(self, fields, decoded, raw):
        SCANNER_NODE = 0x60

        if fields.dst != SCANNER_NODE and fields.src != SCANNER_NODE:
            return

        logging.info(
            "Scanner Frame Intercepted: src=0x%02X dst=0x%02X type=%s cmd=0x%04X data=%s",
            fields.src,
            fields.dst,
            decoded.frame_type,
            decoded.command_code or 0,
            raw.data.hex(),
        )

        # COMMAND sent TO scanner node
        if fields.dst == SCANNER_NODE and decoded.frame_type == "COMMAND":
            cmd = decoded.command_code
            if cmd == 0x0601:
                self.window.scanner_view.set_scan_state("SCANNING", True)
                self._scanner_data_buf = bytearray()
            elif cmd == 0x0602:
                pass

        # ACK from scanner
        elif fields.src == SCANNER_NODE and decoded.frame_type == "ACK":
            pass

        # DATA from scanner (barcode fragments)
        elif fields.src == SCANNER_NODE and getattr(decoded, 'subtype_label', None) == 'DATA':
            if decoded.payload:
                self._scanner_data_buf.extend(decoded.payload)

        # DONE from scanner
        elif fields.src == SCANNER_NODE and decoded.frame_type == "DONE":
            cmd = decoded.command_code
            if cmd == 0x0601:
                if self._scanner_data_buf:
                    try:
                        barcode_text = self._scanner_data_buf.decode('ascii', errors='replace').strip('\x00')
                        self.window.scanner_view.show_barcode(barcode_text)
                        self.window.scanner_view.update_scan_stats(success=1)
                    except Exception:
                        self.window.scanner_view.show_barcode(self._scanner_data_buf.hex())
                        self.window.scanner_view.update_scan_stats(success=1)
                self.window.scanner_view.set_scan_state("DATA_READY", False)
                self._scanner_data_buf = bytearray()
            elif cmd == 0x0602:
                if self._scanner_data_buf:
                    try:
                        barcode_text = self._scanner_data_buf.decode('ascii', errors='replace').strip('\x00')
                        self.window.scanner_view.show_barcode(barcode_text)
                    except Exception:
                        self.window.scanner_view.show_barcode(self._scanner_data_buf.hex())
                self.window.scanner_view.set_scan_state("IDLE", False)
                self._scanner_data_buf = bytearray()

        # NACK from scanner
        elif fields.src == SCANNER_NODE and decoded.frame_type == "NACK":
            error_code = getattr(decoded, 'error_code', None)
            cmd = decoded.command_code
            self.window.scanner_view.set_scan_state("ERROR", False)
            if error_code == 0xE600:
                self.window.scanner_view.show_barcode("NACK: NO_DATA")
                self.window.scanner_view.update_scan_stats(error=1)
            elif error_code == 0xE603:
                self.window.scanner_view.show_barcode("NACK: TIMEOUT")
                self.window.scanner_view.update_scan_stats(timeout=1)
            elif error_code == 0xE601:
                self.window.scanner_view.show_barcode("NACK: HARDWARE ERROR")
                self.window.scanner_view.update_scan_stats(error=1)
            elif error_code == 0xE602:
                self.window.scanner_view.show_barcode("NACK: COMM ERROR")
                self.window.scanner_view.update_scan_stats(error=1)
            else:
                self.window.scanner_view.show_barcode(f"NACK: 0x{error_code:04X}" if error_code else "NACK")
                self.window.scanner_view.update_scan_stats(error=1)
            self._scanner_data_buf = bytearray()

    def _handle_lld_frames(self, fields, decoded, raw):
        LLD_NODE = 0x70

        if fields.dst != LLD_NODE and fields.src != LLD_NODE:
            return

        # COMMAND sent TO lld node
        if fields.dst == LLD_NODE and decoded.frame_type == "COMMAND":
            cmd = decoded.command_code
            if cmd == 0x0701:
                self._lld_status_buf = bytearray()
            elif cmd == 0x0702:
                self.window.lld_view.set_lld_state("ARMED", True)
            elif cmd == 0x0703:
                self.window.lld_view.set_lld_state("IDLE", False)

        # ACK from lld
        elif fields.src == LLD_NODE and decoded.frame_type == "ACK":
            pass

        # DATA from lld (GET_STATUS fragments or TOUCH_EVENT payload)
        elif fields.src == LLD_NODE and getattr(decoded, 'subtype_label', None) == 'DATA':
            if decoded.payload:
                self._lld_status_buf.extend(decoded.payload)

        # DONE from lld — correlation via cmd_code
        elif fields.src == LLD_NODE and decoded.frame_type == "DONE":
            import struct
            cmd = decoded.command_code
            payload = self._lld_status_buf
            if cmd == 0x0704:
                f_diff = struct.unpack_from("<i", payload, 0)[0] if len(payload) >= 4 else 0
                self.window.lld_view.show_touch_event(f_diff)
            elif cmd == 0x0701:
                # DATA-контракт 0x0701 (17 Б): f1_hz(4) + f2_hz(4) + f_diff_hz(4) +
                #                               baseline_hz(4) + state(1), все int32 LE
                if len(payload) >= 17:
                    f1 = struct.unpack_from("<i", payload, 0)[0]
                    f2 = struct.unpack_from("<i", payload, 4)[0]
                    f_diff = struct.unpack_from("<i", payload, 8)[0]
                    baseline = struct.unpack_from("<i", payload, 12)[0]
                    state = payload[16]
                else:
                    f1 = f2 = f_diff = baseline = 0
                    state = 0
                self.window.lld_view.update_f1(f1)
                self.window.lld_view.update_f2(f2)
                self.window.lld_view.update_f_diff(f_diff)
                self.window.lld_view.update_baseline(baseline)
                self.window.lld_view.set_lld_state_from_int(state)
            self._lld_status_buf = bytearray()

        # NACK from lld
        elif fields.src == LLD_NODE and decoded.frame_type == "NACK":
            error_code = getattr(decoded, 'error_code', None)
            if error_code == 0xE702:
                self.window.lld_view.set_lld_state("BUSY", True)
            elif error_code == 0xE700:
                self.window.lld_view.set_lld_state("NO_DATA", False)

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
