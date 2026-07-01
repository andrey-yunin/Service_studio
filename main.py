import sys
import asyncio
import logging
from PySide6.QtWidgets import QApplication
from qasync import QEventLoop

from application.conductor_emulator_service import ConductorEmulatorService
from domain.adapter_models import AdapterCanState
from core.transport import CanTransport
from core.transaction import TransactionManager
from core.discovery import DiscoveryManager
from views.main_window import MainWindow
from views.log_console import LogHandler

DEVICE_TYPE_STEP_MOTORS = 0x01
DEVICE_TYPE_THERMO = 0x02
DEVICE_TYPE_FLUIDICS = 0x03
DEVICE_TYPE_PHOTOMETER = 0x04


class AppController:
    """
    Controller that connects UI events with application logic.
    """
    def __init__(self, transport, tm, discovery):
        self.transport = transport
        self.tm = tm
        self.discovery = discovery
        self.conductor_emulator = ConductorEmulatorService()
        self.window = None
        self._scan_task = None

    def set_window(self, window):
        self.window = window
        self.window.discovery.node_selected.connect(self.handle_node_selected)
        self.window.conductor_emulator_view.system_scan_requested.connect(self.handle_scan)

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
            if info.get("type_id") == DEVICE_TYPE_THERMO:
                import random
                temps = [random.uniform(20.0, 45.0) for _ in range(8)]
                self.window.thermo_view.update_temps(temps)
                
            self.window.statusBar().showMessage(f"Selected Node: 0x{addr:02X}")

async def can_reader_task(transport, tm):
    while True:
        if transport.bus:
            try:
                msg = transport.bus.recv(0.01)
                if msg:
                    await tm.process_incoming(msg)
            except Exception as e:
                logging.error(f"CAN Receive Error: {e}")
        await asyncio.sleep(0.001)

async def main():
    app = QApplication(sys.argv)
    loop = QEventLoop(app)
    asyncio.set_event_loop(loop)

    # Core setup
    transport = CanTransport(interface='virtual', channel='vcan0')
    transport.connect()
    
    tm = TransactionManager(transport)
    discovery = DiscoveryManager(tm)
    
    # Controller
    controller = AppController(transport, tm, discovery)
    
    # UI
    window = MainWindow(controller)
    controller.set_window(window)
    
    # GUI console logging
    handler = LogHandler(window.console)
    handler.setFormatter(logging.Formatter('%(asctime)s [%(levelname)s] %(message)s', '%H:%M:%S'))
    logging.getLogger().addHandler(handler)
    logging.getLogger().setLevel(logging.INFO)
    
    logging.info("Analyzer Service Studio started.")

    # Background tasks
    asyncio.create_task(can_reader_task(transport, tm))

    window.show()

    with loop:
        await loop.run_forever()

if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        pass
