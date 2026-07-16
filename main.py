import sys
import asyncio
import logging
from PySide6.QtWidgets import QApplication
from qasync import QEventLoop

from application.conductor_emulator_service import ConductorEmulatorService
from application.host_emulator_service import HostEmulatorService
from domain.adapter_models import AdapterCanState
from core.discovery import DiscoveryManager
from views.main_window import MainWindow
from views.log_console import LogHandler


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
        self._scanner_data_buf = bytearray()

    def set_window(self, window):
        self.window = window
        self.window.discovery.node_selected.connect(self.handle_node_selected)
        self.window.conductor_emulator_view.system_scan_requested.connect(self.handle_scan)
        self.window.conductor_emulator_view.emulator_command_requested.connect(self.handle_emulator_command)
        self.window.can_workbench_view.service.add_frame_listener(self.handle_can_frame_for_fluidics)

        # Host emulator connections
        self.window.host_emulator_view.connect_requested.connect(self.handle_host_connect)
        self.window.host_emulator_view.disconnect_requested.connect(self.handle_host_disconnect)
        self.window.host_emulator_view.command_requested.connect(self.handle_host_command)
        self.host_emulator.log_received.connect(self.window.host_emulator_view.append_log)
        self.host_emulator.state_changed.connect(self.window.host_emulator_view.set_connected_state)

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
        asyncio.create_task(self._run_emulator_command(node_id, cmd_code, channel, param))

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

        result = await self.conductor_emulator.send_command(config.interface, node_id, cmd_code, channel, param)
        
        logged_entries = self._record_active_command_frames(result.frames)
        if result.ok and self.window.can_workbench_view.auto_file_logging_enabled():
            self.window.can_workbench_view.append_auto_file_entries(logged_entries)

        self.window.statusBar().showMessage("Command sent.")

    def handle_can_frame_for_fluidics(self, entry):
        raw = entry.raw
        decoded = entry.decoded
        if not decoded or not decoded.id_fields:
            return

        fields = decoded.id_fields
        
        # Dispatch to visual console if this is a response from the device
        if fields.src != 0x10:
            self.window.conductor_emulator_view.device_log_received.emit(fields.src, decoded)
            
            # Dispatch health metrics to the specific ParticipantView tab
            if getattr(decoded, 'subtype_label', None) == 'DATA' and len(decoded.payload) == 6:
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
                        if view.current_node_id == fields.src:
                            view.update_stats(m_name, value)

        # Dispatch per node
        self._handle_fluidics_frames(fields, decoded, raw)
        self._handle_scanner_frames(fields, decoded, raw)

    def _handle_fluidics_frames(self, fields, decoded, raw):
        if fields.dst != 0x30 and fields.src != 0x30:
            return

        logging.info(
            "Fluidics Frame Intercepted: src=0x%02X dst=0x%02X type=%s cmd=0x%04X data=%s",
            fields.src,
            fields.dst,
            decoded.frame_type,
            decoded.command_code or 0,
            raw.data.hex(),
        )

        if fields.dst == 0x30 and decoded.frame_type == "COMMAND":
            import struct
            cmd = decoded.command_code
            if cmd in (0x0201, 0x0202, 0x0203, 0x0204, 0x0205):
                if len(raw.data) >= 3:
                    channel = raw.data[2]
                    if cmd == 0x0201:
                        duration = struct.unpack_from("<I", raw.data, 3)[0] if len(raw.data) >= 7 else 0
                        self.window.fluidics_view.update_channel_state(channel, True, f"Running ({duration}ms)")
                    elif cmd == 0x0202:
                        self.window.fluidics_view.update_channel_state(channel, True, "Running (ON)")
                    elif cmd == 0x0203:
                        self.window.fluidics_view.update_channel_state(channel, False, "Stopped")
                    elif cmd == 0x0204:
                        self.window.fluidics_view.update_channel_state(channel, True, "Open")
                    elif cmd == 0x0205:
                        self.window.fluidics_view.update_channel_state(channel, False, "Closed")

        elif fields.src == 0x30 and decoded.frame_type == "DONE":
            cmd = decoded.command_code
            if cmd in (0x0201, 0x0202, 0x0203, 0x0204, 0x0205):
                if len(raw.data) >= 4:
                    channel = raw.data[3]
                    if cmd in (0x0201, 0x0203):
                        self.window.fluidics_view.update_channel_state(channel, False, "Stopped")
                    elif cmd == 0x0202:
                        self.window.fluidics_view.update_channel_state(channel, True, "Running (ON)")
                    elif cmd == 0x0204:
                        self.window.fluidics_view.update_channel_state(channel, True, "Open")
                    elif cmd == 0x0205:
                        self.window.fluidics_view.update_channel_state(channel, False, "Closed")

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
