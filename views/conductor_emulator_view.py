import asyncio
import time
from application.thermo_poll_schedule import (
    ThermoPollSchedule, THERMO_POLL_PERIOD_MS, MONITOR_TICK_MS,
)
from PySide6.QtCore import Qt, Signal, QTimer
from PySide6.QtWidgets import (
    QCheckBox,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QPlainTextEdit,
    QPushButton,
    QSpinBox,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
    QComboBox,
    QDialog,
    QTextEdit,
    QTabWidget,
    QLineEdit,
)

from domain.dds240_decoder import CAN_ADDR_CONDUCTOR
from domain.thermo import serial_to_rom, validate_rom
from domain.sensor import GET_MASK, SET_MASK, SEARCH, READ_STATE, valid_installed_mask


COMMANDS_BY_DEVICE_TYPE = {
    0x01: [  # Step Motors
        ("Rotate (0x0101)", 0x0101, True, True, "Steps (e.g. 1000)"),
        ("Home (0x0102)", 0x0102, True, True, "Speed (Hz, e.g. 500)"),
        ("Start Continuous (0x0103)", 0x0103, True, True, "Speed (Hz/100, e.g. 10)"),
        ("Stop (0x0104)", 0x0104, True, False, ""),
    ],
    0x02: [  # Thermo
        ("Scan 1-Wire (0xF101)", 0xF101, False, False, ""),
        ("Get Phys ID (0xF102)", 0xF102, True, False, "Physical index after F101"),
        ("Read Map (0xF104)", 0xF104, True, False, "Channel"),
        ("Get All Temp (0x9010)", 0x9010, False, False, ""),
        ("Get Temp (0x9011)", 0x9011, True, False, "Channel"),
    ],
    0x03: [  # Fluidics
        ("Run Pump (0x0201)", 0x0201, True, True, "Duration (ms, e.g. 5000)"),
        ("Start Pump (0x0202)", 0x0202, True, True, "Safety Timeout (ms, e.g. 5000)"),
        ("Stop Pump (0x0203)", 0x0203, True, False, ""),
        ("Open Valve (0x0204)", 0x0204, True, True, "Safety Timeout (ms, e.g. 5000)"),
        ("Close Valve (0x0205)", 0x0205, True, False, ""),
    ],
    0x04: [  # Photometer
        ("Scan (0x0401)", 0x0401, True, False, ""),
        ("Calibrate (0x0402)", 0x0402, True, False, ""),
        ("Get Wavelength (0x0403)", 0x0403, True, False, ""),
    ],
    0x05: [  # Scanner
        ("Scan Request (0x0601)", 0x0601, False, True, "Timeout (sec, e.g. 10)"),
        ("Get Last Data (0x0602)", 0x0602, False, False, ""),
    ],
    0x07: [  # Heater/Cooler: ecosystem §3.2.6, zero-based channels.
        ("Set Power (0x0801)", 0x0801, True, True, "Peltier duty 0..100%"),
        ("Enable (0x0802)", 0x0802, True, False, ""),
        ("Disable (0x0803)", 0x0803, True, False, ""),
        ("Get Channel Status (0x0810)", 0x0810, True, False, ""),
        ("SAFE OFF — all channels (0x08FF)", 0x08FF, False, False, ""),
        ("Self-test (0x0804, not implemented)", 0x0804, True, False, ""),
    ],
    0x08: [  # Sensor: currently dispenser START only; common services below.
        ("Read Installed Mask (0x9022)", GET_MASK, False, False, "Read RAM configuration, not GPIO levels"),
        ("Set Installed Mask (0x9023)", SET_MASK, False, True, "Parameter: channel mask in decimal; pairs 2/3 and 5/6 must be whole"),
        ("Search Dispenser START (0x9024)", SEARCH, False, False, "Resource=0, START=0, position=0; observe ready/detection DATA"),
        ("Read Fresh Dispenser State (0x9025)", READ_STATE, False, False, "Fresh GPIO read; resource=0, START=0, position=0"),
    ],
}

SERVICE_COMMANDS = [
    ("Get Status (0xF007)", 0xF007, False, False, ""),
    ("Reboot (0xF002)", 0xF002, False, False, ""),
    ("Commit to Flash (0xF003)", 0xF003, False, False, ""),
    ("Get UID (0xF004)", 0xF004, False, False, ""),
    ("Set Node ID (0xF005)", 0xF005, False, True, "New ID (e.g. 49 for 0x31)"),
    ("Factory Reset (0xF006)", 0xF006, False, False, ""),
]

SECURITY_KEYS = {
    0xF002: 0x55AA,  # REBOOT
    0xF006: 0xDEAD,  # FACTORY_RESET
}


def request_service_key(parent, command):
    """The common protected-command prompt; cancellation sends no command."""
    from PySide6.QtWidgets import QInputDialog
    key_default = SECURITY_KEYS[command]
    key, ok = QInputDialog.getInt(
        parent,
        "Protected Command",
        f"Enter security key for command 0x{command:04X} "
        f"(0x{key_default:04X} = {key_default}):",
        0, 0, 65535,
    )
    return key if ok else None


ERROR_NAMES = {
    0x0001: "UNKNOWN_CMD",
    0x0002: "INVALID_DEVICE_ID",
    0x0003: "DEVICE_BUSY",
    0x0004: "INVALID_KEY",
    0x0005: "FLASH_WRITE",
    0x0006: "INVALID_PARAM",
    0xE400: "THERMO_SENSOR_FAILURE",
    0xE401: "THERMO_SENSOR_NOT_FOUND",
    0xE402: "THERMO_COMM",
    0xE403: "THERMO_CONVERSION_TIMEOUT",
    0xE404: "THERMO_CALIBRATION",
}

METRIC_NAMES = {
    1: "RX_TOTAL", 2: "TX_TOTAL", 3: "RX_Q_OVF", 4: "TX_Q_OVF",
    5: "DISPATCH_OVF", 6: "DROP_NOT_EXT", 7: "DROP_WRONG_DST",
    8: "DROP_WRONG_TYPE", 9: "DROP_WRONG_DLC", 10: "TX_MB_TOUT",
    11: "TX_HAL_ERR", 12: "ERR_CB", 13: "ERR_WARN", 14: "ERR_PASSIVE",
    15: "BUS_OFF", 16: "LAST_HAL_ERR", 17: "LAST_ESR", 18: "APP_Q_OVF",
}


class DeviceControlPanelDialog(QDialog):
    def __init__(self, node_id, info, parent_view):
        super().__init__(parent_view)
        self.node_id = node_id
        self.info = info
        self.parent_view = parent_view
        
        self.setWindowTitle(f"Control Panel: Node 0x{node_id:02X} ({info.get('role', 'Unknown')})")
        self.setMinimumWidth(400)
        self._thermo_busy = False
        self._poll_clock_ms = lambda: int(time.monotonic() * 1000)
        self._thermo_schedule = ThermoPollSchedule(self._poll_clock_ms())
        self._thermo_poll_inflight = False
        self._thermo_waiter = None
        self._thermo_waiter_key = None
        self._thermo_requested_param = 0
        self._map_task = None
        self._closed = False
        self._detect_task = None
        self._last_scan_count = 0
        self._last_detect_rom = None
        self._detect_roms: list[str] = []
        self._build_ui()
        self.parent_view.device_log_received.connect(self._on_device_log)
        self.parent_view.command_result_received.connect(self._on_command_result)
        if info.get("type_id") == 0x02:
            self.parent_view.thermo_exchange_completed.connect(self._on_thermo_exchange)

    def _on_command_result(self, node_id, message):
        if node_id == self.node_id:
            self._append_log(message)
        
    def _on_device_log(self, node_id, decoded):
        if node_id != self.node_id:
            return

        import time
        import struct
        t = time.strftime("%H:%M:%S")
        # Directed requests from the Conductor (src=0x10) are routed here with the
        # destination node id; show them as TX so Host commands are visible on the bus.
        request_from_conductor = (
            getattr(getattr(decoded, "id_fields", None), "src", None)
            == CAN_ADDR_CONDUCTOR
        )
        prefix = "TX" if request_from_conductor else "RX"
        text = f"[{t}] {prefix}: {decoded.description}"
        payload = getattr(decoded, "payload", b"") or b""
        if self.info.get("type_id") in (0x02, 0x08) or request_from_conductor or not payload:
            self.console.append(text)
            return

        cmd = self.parent_view.last_cmd_for(node_id)
        subtype_label = getattr(decoded, "subtype_label", None)
        frame_type = getattr(decoded, "frame_type", "")

        if frame_type == "NACK" and len(payload) >= 2:
            error_code = int.from_bytes(payload[0:2], "little")
            error_name = ERROR_NAMES.get(error_code, f"0x{error_code:04X}")
            text += f" | NACK {error_name}"

        elif subtype_label == "DONE" and payload:
            text += f" | result={payload[0]}"

        elif subtype_label == "DATA":
            data = payload
            if self.info.get("type_id") == 0x07:
                # Heater DATA is interpreted from the completed exchange only.
                text += f" data={data.hex().upper()}"
            elif cmd == 0xF007:
                if len(data) >= 6:
                    metric_id, value = struct.unpack("<HI", data[:6])
                    m_name = METRIC_NAMES.get(metric_id, f"0x{metric_id:04X}")
                    text += f" | Status Metric: {m_name} = {value}"
            elif cmd == 0x9011 and len(data) >= 2:
                raw_t = struct.unpack("<h", data[:2])[0]
                text += f" | Temp: {raw_t / 10.0:.1f} C"
            elif cmd == 0x9010 and len(data) >= 3:
                ch = data[0]
                raw_t = struct.unpack("<h", data[1:3])[0]
                text += f" | Channel {ch}: {raw_t / 10.0:.1f} C"
            elif cmd == 0xF101 and len(data) >= 1:
                self._last_scan_count = data[0]
                text += f" | Scan: {data[0]} sensor(s)"
            else:
                text += f" data={data.hex().upper()}"
        else:
            text += f" data={payload.hex().upper()}"

        self.console.append(text)
        
    def _build_ui(self):
        layout = QVBoxLayout(self)
        
        header = QLabel(
            f"<b>Device Type:</b> {_hex_u8_or_text(self.info.get('type_id'), 'Unknown')} | "
            f"<b>FW:</b> {self.info.get('fw_version')} | "
            f"<b>Channels:</b> {self.info.get('channels')}"
        )
        layout.addWidget(header)
        
        main_hlayout = QHBoxLayout()
        
        # Left side: Commands
        left_layout = QVBoxLayout()
        commands_group = QGroupBox("Commands")
        cmds_vlayout = QVBoxLayout(commands_group)
        
        # Right side: Configuration
        right_layout = QVBoxLayout()
        config_group = QGroupBox("Configuration")
        config_vlayout = QVBoxLayout(config_group)
        
        heater = self.info.get("type_id") == 0x07
        sensor = self.info.get("type_id") == 0x08
        last_ch, last_param = self.parent_view._last_params_global.get(
            self.node_id, (0, 0) if heater or sensor or self.info.get("type_id") == 0x02 else (1, 5000))
        
        config_vlayout.addWidget(QLabel("Channel:"))
        self.ch_spin = QSpinBox()
        max_ch = 0 if sensor else 3 if heater else 7 if self.info.get("type_id") == 0x02 else 15
        self.ch_spin.setRange(0, max_ch)
        self.ch_spin.setValue(last_ch)
        config_vlayout.addWidget(self.ch_spin)
        
        config_vlayout.addWidget(QLabel("Parameter:"))
        self.param_spin = QSpinBox()
        self.param_spin.setRange(0, 1000000)
        self.param_spin.setSingleStep(500)
        self.param_spin.setValue(last_param)
        config_vlayout.addWidget(self.param_spin)
        if sensor:
            self.ch_spin.setEnabled(False)
            self.ch_spin.setToolTip("Current position commands address dispenser resource 0, START/0.")
            self.param_spin.setRange(0, 0xFFFFF)
            self.param_spin.setSingleStep(1)
            sensor_help = QLabel(
                "Parameter: installed mask (SET) or new NodeID (F005), decimal.\n"
                "Example mask: channels 2/3/5/6 = 54 (0x36).\n"
                "Pairs 2/3 and 5/6 must each be enabled/disabled together.\n"
                "GET mask, SEARCH, READ and F007 have no numeric parameter.\n"
                "SEARCH / READ: dispenser START only; GPIO 00 means found.\n"
                "Move the test strip manually; no Motion commands are sent.")
            sensor_help.setWordWrap(True)
            config_vlayout.addWidget(sensor_help)
            config_vlayout.addWidget(QLabel("Search capture window:"))
            self.sensor_capture_seconds = QSpinBox()
            self.sensor_capture_seconds.setRange(1, 300)
            self.sensor_capture_seconds.setValue(30)
            self.sensor_capture_seconds.setSuffix(" s")
            self.sensor_capture_seconds.setToolTip("Host capture window; expiry does not cancel MCU search.")
            config_vlayout.addWidget(self.sensor_capture_seconds)
        if heater:
            config_vlayout.addWidget(QLabel(
                "0: Sample disk SSR\n1/2: Reagent Peltier\n3: Scanner glass SSR\n"
                "Set Power: 0..100%, Peltier only.\n"
                "Read Get Channel Status after each change.\n"
                "Feedback is shunt voltage, not temperature."
            ))
            self.param_spin.setSingleStep(1)
        
        config_vlayout.addStretch()
        right_layout.addWidget(config_group)

        if self.info.get("type_id") == 0x02:
            right_layout.addWidget(self._build_thermo_map_group())
            right_layout.addWidget(self._build_thermo_poll_group())
        right_layout.addStretch()
        
        type_id = self.info.get("type_id")
        cmd_list = COMMANDS_BY_DEVICE_TYPE.get(type_id, [])
        
        if not cmd_list:
            cmds_vlayout.addWidget(QLabel("No commands for this device."))
        else:
            for label_text, cmd_code, needs_ch, needs_param, placeholder in cmd_list:
                btn = QPushButton(label_text)
                btn.setToolTip(placeholder)
                if heater and cmd_code == 0x0801:
                    btn.setEnabled(self.ch_spin.value() in (1, 2))
                    self.ch_spin.valueChanged.connect(
                        lambda ch, button=btn: button.setEnabled(ch in (1, 2)))
                if heater and cmd_code == 0x0804:
                    btn.setToolTip("Current firmware returns NACK UNKNOWN_CMD; protocol test only.")
                btn.clicked.connect(self._make_sender(cmd_code, needs_ch, needs_param))
                cmds_vlayout.addWidget(btn)
                
        cmds_vlayout.addStretch()
        left_layout.addWidget(commands_group)
        
        service_group = QGroupBox("Service Commands")
        service_vlayout = QVBoxLayout(service_group)
        for label_text, cmd_code, needs_ch, needs_param, placeholder in SERVICE_COMMANDS:
            btn = QPushButton(label_text)
            if self.info.get("type_id") == 0x02 and cmd_code == 0xF005:
                placeholder = "New Node ID: 64–79 (0x40–0x4F). Enter a decimal value."
            if self.info.get("type_id") == 0x03 and cmd_code == 0xF005:
                placeholder = "New Node ID: 48–63 (0x30–0x3F). Enter a decimal value."
            if self.info.get("type_id") == 0x08 and cmd_code == 0xF005:
                placeholder = "New Sensor Node ID: 144–159 (0x90–0x9F). Enter a decimal value."
            if heater and cmd_code == 0xF005:
                placeholder = "New Node ID: 128–143 (0x80–0x8F). Enter a decimal value; e.g. 129 for 0x81."
            btn.setToolTip(placeholder)
            btn.clicked.connect(self._make_sender(cmd_code, needs_ch, needs_param))
            
            if cmd_code == 0xF007:
                row_layout = QHBoxLayout()
                row_layout.addWidget(btn)
                self.poll_checkbox = QCheckBox("Auto-poll (10 s)" if type_id == 0x02 else "Auto-poll")
                self.poll_checkbox.toggled.connect(self._on_poll_toggled)
                row_layout.addWidget(self.poll_checkbox)
                service_vlayout.addLayout(row_layout)
            else:
                service_vlayout.addWidget(btn)
        left_layout.addWidget(service_group)
        
        main_hlayout.addLayout(left_layout)
        main_hlayout.addLayout(right_layout)
        layout.addLayout(main_hlayout)
        
        self.console = QTextEdit()
        self.console.setReadOnly(True)
        self.console.setMinimumHeight(120)
        self.console.setStyleSheet("font-family: monospace; font-size: 11px;")
        layout.addWidget(QLabel("Device Log (Responses):"))
        layout.addWidget(self.console)
        
        close_btn = QPushButton("Close")
        close_btn.clicked.connect(self.accept)
        layout.addWidget(close_btn, alignment=Qt.AlignRight)
        
        self.poll_timer = QTimer(self)
        self.poll_timer.setInterval(10000 if type_id == 0x02 else 1000)
        self.poll_timer.timeout.connect(self._make_sender(0xF007, False, False))
        if type_id == 0x02:
            self._on_thermo_mode_changed(False)

    def _on_poll_toggled(self, checked):
        if self.info.get("type_id") == 0x02 and not self.thermo_bench_mode.isChecked():
            self.poll_checkbox.setChecked(False)
            self.poll_timer.stop()
            return
        if checked:
            self.poll_timer.start()
        else:
            self.poll_timer.stop()

    def accept(self):
        self._stop_thermo_work()
        self.poll_timer.stop()
        super().accept()

    def reject(self):
        self._stop_thermo_work()
        self.poll_timer.stop()
        super().reject()

    def _append_log(self, text: str):
        import time
        t = time.strftime("%H:%M:%S")
        self.console.append(f"[{t}] {text}")

    def _build_thermo_poll_group(self):
        group = QGroupBox("Thermo polling — STM32H723 Conductor cadence")
        layout = QVBoxLayout(group)
        self.thermo_bench_mode = QCheckBox("Bench override (not Conductor behaviour)")
        self.thermo_bench_mode.toggled.connect(self._on_thermo_mode_changed)
        self.temp_poll_checkbox = QCheckBox("Poll GET_ALL temperatures")
        self.temp_poll_interval = QSpinBox()
        self.temp_poll_interval.setRange(20, 10000)
        self.temp_poll_interval.setValue(THERMO_POLL_PERIOD_MS)
        self.temp_poll_interval.setSuffix(" ms")
        self.expected_dds = QCheckBox("DDS-240 profile: expect channels 0–3")
        self.expected_dds.setChecked(True)
        self.thermo_summary = QLabel("No temperature reply yet")
        self.thermo_summary.setWordWrap(True)
        self.temp_poll_timer = QTimer(self)
        self.temp_poll_timer.timeout.connect(self._poll_temperatures)
        self.temp_poll_checkbox.toggled.connect(self._on_temperature_poll_toggled)
        self.temp_poll_interval.valueChanged.connect(self._on_temperature_period_changed)
        layout.addWidget(self.thermo_bench_mode)
        layout.addWidget(self.temp_poll_checkbox)
        layout.addWidget(self.temp_poll_interval)
        layout.addWidget(self.expected_dds)
        layout.addWidget(self.thermo_summary)
        layout.addWidget(QLabel("Conductor: 2000 ms after DONE; busy: retry every 100 ms.\n"
                               "F007 is manual; automatic F007 requires Bench override.\n"
                               "Polling stops on close.\n"
                               "Reply time is not the measurement timestamp."))
        return group

    def _on_thermo_mode_changed(self, bench):
        self.temp_poll_checkbox.setChecked(False)
        self.poll_checkbox.setChecked(False)
        self.temp_poll_interval.setEnabled(bench)
        self.thermo_bench_mode.setEnabled(not self._thermo_busy)
        if not bench:
            self.temp_poll_interval.setValue(THERMO_POLL_PERIOD_MS)
        self.poll_checkbox.setEnabled(bench)
        self.poll_checkbox.setText("Bench F007 (10 s)")

    def _on_temperature_period_changed(self, period_ms):
        self._thermo_schedule.period_ms = period_ms
        if self.temp_poll_timer.isActive() and self.thermo_bench_mode.isChecked():
            self.temp_poll_timer.setInterval(min(period_ms, MONITOR_TICK_MS))

    def _on_temperature_poll_toggled(self, enabled):
        if enabled and not self._closed:
            self._thermo_schedule.last_cycle_ms = self._poll_clock_ms()
            self.temp_poll_timer.start(min(self.temp_poll_interval.value(), MONITOR_TICK_MS))
        else:
            self.temp_poll_timer.stop()

    def _poll_temperatures(self):
        if self._closed or not self.temp_poll_checkbox.isChecked():
            return
        blocked = self._thermo_busy or self._thermo_workflow_active()
        gate = getattr(self.parent_view, "thermo_poll_allowed", None)
        if gate is not None:
            blocked = blocked or not gate(self.node_id)
        if self._thermo_schedule.start_if_due(self._poll_clock_ms(), blocked):
            self._thermo_poll_inflight = True
            if not self._send_thermo(0x9010, 0, 0):
                self._thermo_schedule.finish(self._poll_clock_ms(), False)
                self._thermo_poll_inflight = False

    def _thermo_workflow_active(self):
        return any(task is not None and not task.done()
                   for task in (self._detect_task, self._map_task))

    def _send_thermo(self, command, channel, param):
        if self._thermo_busy or self._closed:
            return False
        self._thermo_busy = True
        self.thermo_bench_mode.setEnabled(False)
        self._thermo_requested_param = param
        self.parent_view.emulator_command_requested.emit(
            self.node_id, command, channel, param)
        return True

    def _on_thermo_exchange(self, node, command, channel, outcome):
        if node != self.node_id or self._closed:
            return
        self._thermo_busy = False
        self.thermo_bench_mode.setEnabled(True)
        if self._thermo_poll_inflight and command == 0x9010:
            self._thermo_schedule.finish(self._poll_clock_ms(), outcome.ok)
            self._thermo_poll_inflight = False
        detail = outcome.message
        if outcome.serial is not None:
            full = serial_to_rom(outcome.serial).hex().upper()
            self._last_detect_rom = full
            self.rom_input.setText(full)
            detail += f" | ID={outcome.serial.hex().upper()} | ROM={full} (family/CRC reconstructed)"
        if outcome.scan_count is not None:
            self._last_scan_count = outcome.scan_count
            detail += f" | found={outcome.scan_count}"
        if outcome.uid is not None:
            detail += f" | UID={outcome.uid.hex().upper()}"
        if outcome.metrics:
            detail += " | " + "; ".join(f"{METRIC_NAMES.get(k, k)}={v}" for k, v in outcome.metrics)
        if outcome.ack_ms is not None:
            detail += f" | ACK {outcome.ack_ms:.1f} ms"
        if outcome.done_ms is not None:
            detail += f" | complete {outcome.done_ms:.1f} ms"
        if command in (0x9010, 0x9011):
            values = ", ".join(f"ch{ch}={value:.1f} C" for ch, value in outcome.temperatures.items())
            if command == 0x9010 and outcome.ok and self.expected_dds.isChecked():
                missing = sorted(set(range(4)) - outcome.temperatures.keys())
                detail += f" | missing required: {missing}" if missing else " | channels 0–3 present"
            detail += " | " + values if values else ""
            self.thermo_summary.setText(detail)
        self._append_log(f"0x{command:04X} ch={channel}: {detail}")
        if self._thermo_waiter is not None and not self._thermo_waiter.done():
            if self._thermo_waiter_key == (command, channel):
                self._thermo_waiter.set_result(outcome)
        if outcome.ok and command in (0xF002, 0xF005, 0xF006):
            self.temp_poll_checkbox.setChecked(False)
            self.poll_checkbox.setChecked(False)
            if command == 0xF005:
                old_node = self.node_id
                self.node_id = self._thermo_requested_param
                self.info = dict(self.info, addr=self.node_id)
                if self.parent_view._active_dialogs.get(old_node) is self:
                    self.parent_view._active_dialogs.pop(old_node)
                    self.parent_view._active_dialogs[self.node_id] = self
                self.setWindowTitle(f"Control Panel: Node 0x{self.node_id:02X} (Thermo)")

    async def _await_thermo(self, command, channel, param):
        if self._thermo_busy:
            raise RuntimeError("Wait for the current exchange to complete")
        self._thermo_waiter = asyncio.get_running_loop().create_future()
        self._thermo_waiter_key = (command, channel)
        try:
            if not self._send_thermo(command, channel, param):
                raise RuntimeError("Command not sent")
            outcome = await self._thermo_waiter
            if not outcome.ok:
                raise RuntimeError(outcome.message)
            return outcome
        finally:
            self._thermo_waiter = None
            self._thermo_waiter_key = None

    async def _run_write_map(self, channel, rom):
        try:
            first = self._as_signed32(int.from_bytes(rom[:4], "little"))
            second = self._as_signed32(int.from_bytes(rom[4:], "little"))
            await self._await_thermo(0xF103, channel, first)
            await self._await_thermo(0xF105, channel, second)
            if rom != b"\xff" * 8:
                await self._await_thermo(0xF104, channel, 0)
            self._append_log("Map applied in RAM. Use Commit to Flash explicitly to save.")
        except Exception as exc:
            self._append_log(f"Write Map stopped: {exc}")

    def _stop_thermo_work(self):
        self._closed = True
        if hasattr(self, "temp_poll_timer"):
            self.temp_poll_timer.stop()
        for task in (self._detect_task, self._map_task):
            if task is not None and not task.done():
                task.cancel()

    def _build_thermo_map_group(self) -> QGroupBox:
        group = QGroupBox("1-Wire Mapping (F103+F105)")
        layout = QVBoxLayout(group)

        layout.addWidget(QLabel("ROM (8 bytes hex, e.g. 28102B1A47240B7F):"))
        self.rom_input = QLineEdit()
        self.rom_input.setPlaceholderText("28102B1A47240B7F")
        layout.addWidget(self.rom_input)

        buttons = QHBoxLayout()
        write_btn = QPushButton("Write Map")
        write_btn.clicked.connect(self._write_rom_map)
        clear_btn = QPushButton("Clear Channel")
        clear_btn.clicked.connect(lambda: self._write_rom_map(clear=True))
        buttons.addWidget(write_btn)
        buttons.addWidget(clear_btn)
        layout.addLayout(buttons)

        detect_btn = QPushButton("Detect All (F101 + F102)")
        detect_btn.clicked.connect(self._on_detect_all_clicked)
        self.detect_all_btn = detect_btn
        layout.addWidget(detect_btn)

        self.detected_list = QPlainTextEdit()
        self.detected_list.setReadOnly(True)
        self.detected_list.setPlaceholderText("Physical sensors: press Detect All")
        self.detected_list.setMaximumHeight(110)
        layout.addWidget(self.detected_list)
        return group

    def _on_detect_all_clicked(self):
        loop = asyncio.get_event_loop()
        if not loop.is_running():
            return
        if self._thermo_workflow_active() or self._thermo_busy:
            self._append_log("Wait for the current operation to complete")
            return
        self._detect_task = asyncio.create_task(self._run_detect_all())

    async def _run_detect_all(self):
        self._detect_roms = []
        busy = [w for w in (self.detect_all_btn, self.rom_input)]
        for w in busy:
            w.setEnabled(False)
        self._append_log("Detect All: F101 scan...")
        try:
            count = await self._await_command(0xF101, 0, 0)
            for i in range(count):
                await self._await_command(0xF102, i, 0)
                self._detect_roms.append(self._last_detect_rom)
            lines = "\n".join(
                f"{i}: {r}" for i, r in enumerate(self._detect_roms)
            ) or "no sensors"
            self.detected_list.setPlainText(f"{count} sensor(s)\n{lines}")
            self._append_log(
                f"Detect All: {count} sensor(s) -> "
                + "; ".join(f"idx{i}={r}" for i, r in enumerate(self._detect_roms))
            )
        except asyncio.TimeoutError:
            self._append_log("Detect All: timeout waiting for response")
        except Exception as exc:
            self._append_log(f"Detect All: error {exc}")
        finally:
            for w in busy:
                w.setEnabled(True)

    async def _await_command(self, cmd, ch, param):
        outcome = await self._await_thermo(cmd, ch, param)
        return outcome.scan_count if cmd == 0xF101 else None

    def _write_rom_map(self, clear: bool = False):
        map_ch = self.ch_spin.value()
        if clear:
            rom = b"\xFF" * 8
            self._append_log(f"TX: 1-Wire map channel {map_ch} -> cleared (FF..FF)")
        else:
            text = self.rom_input.text().strip().replace(" ", "").replace("0x", "").replace(",", "")
            try:
                rom = bytes.fromhex(text)
            except ValueError:
                self._append_log("ERROR: ROM must be 8 hex bytes, e.g. 28102B1A47240B7F")
                return
            if len(rom) != 8:
                self._append_log(f"ERROR: ROM length must be 8 bytes, got {len(rom)}")
                return
            self._append_log(f"TX: 1-Wire map channel {map_ch} -> {rom.hex().upper()}")

        if self._thermo_busy or self._thermo_workflow_active():
            self._append_log("Wait for the current operation to complete")
            return
        try:
            validate_rom(rom)
            self._map_task = asyncio.get_running_loop().create_task(
                self._run_write_map(map_ch, rom))
        except (ValueError, RuntimeError) as exc:
            self._append_log(f"Write Map: {exc}")

    @staticmethod
    def _as_signed32(value: int) -> int:
        if value >= 2**31:
            return value - 2**32
        return value

    def _make_sender(self, cmd_code, needs_ch, needs_param):
        def sender():
            ch = self.ch_spin.value() if needs_ch else 0

            # Prompt for the security key only on commands that actually require it.
            if cmd_code in SECURITY_KEYS:
                key = request_service_key(self, cmd_code)
                if key is None:
                    return
                param = key
            else:
                param = self.param_spin.value() if needs_param else 0

            if self.info.get("type_id") == 0x08 and cmd_code == SET_MASK:
                if not valid_installed_mask(param):
                    self._append_log("ERROR: Invalid installed mask; use channels 1..20 and whole pairs 2/3, 5/6.")
                    return

            if self.info.get("type_id") == 0x07:
                if self.parent_view.mock_mode_enabled():
                    self._append_log("Mock discovery only: commands are not sent.")
                    return
                if cmd_code == 0x0801 and (ch not in (1, 2) or not 0 <= param <= 100):
                    self._append_log("ERROR: Set Power requires Peltier channel 1/2 and duty 0..100%.")
                    return
            
            # Migrated executors use their assigned family ranges.
            if cmd_code == 0xF005:
                minimum, maximum = {0x07: (0x80, 0x8F), 0x02: (0x40, 0x4F),
                                    0x03: (0x30, 0x3F), 0x08: (0x90, 0x9F)}.get(
                    self.info.get("type_id"), (0x11, 0x7F))
                if not (minimum <= param <= maximum) or param == CAN_ADDR_CONDUCTOR:
                    self._append_log(f"ERROR: Invalid Node ID {param} (0x{param:X}). Allowed: 0x{minimum:02X}..0x{maximum:02X} ({minimum}..{maximum} decimal).")
                    return
            
            if self.info.get("type_id") == 0x02:
                if self._thermo_workflow_active() or not self._send_thermo(cmd_code, ch, param):
                    self._append_log("Exchange in progress; command not queued")
                return

            self._append_log(f"TX: cmd=0x{cmd_code:04X} ch={ch} param={param}")
            self.parent_view.record_command(self.node_id, cmd_code)
            
            self.parent_view._last_params_global[self.node_id] = (self.ch_spin.value(), self.param_spin.value())
            self.parent_view.emulator_command_requested.emit(self.node_id, cmd_code, ch, param)
        return sender


class ConductorEmulatorView(QWidget):
    command_result_received = Signal(int, str)
    thermo_exchange_completed = Signal(int, int, int, object)
    system_scan_requested = Signal()
    sequential_poll_requested = Signal()
    emulator_command_requested = Signal(int, int, int, int)  # target_addr, cmd_code, channel, param
    device_log_received = Signal(int, object) # node_id, decoded_frame

    def __init__(self):
        super().__init__()
        self._last_params_global = {}  # node_id -> (ch, param)
        self._active_dialogs = {}      # node_id -> dialog
        self._last_commands = {}       # node_id -> last command code sent
        self._build_ui()

    def record_command(self, node_id: int, cmd_code: int):
        self._last_commands[node_id] = cmd_code

    def last_cmd_for(self, node_id: int):
        return self._last_commands.get(node_id)

    def _build_ui(self):
        layout = QVBoxLayout(self)

        controls = QGroupBox("Conductor Emulator")
        controls_layout = QHBoxLayout(controls)

        self.scan_btn = QPushButton("System Scan")
        self.scan_btn.clicked.connect(self.system_scan_requested.emit)
        controls_layout.addWidget(self.scan_btn)

        self.seq_poll_btn = QPushButton("Sequential Poll")
        self.seq_poll_btn.setToolTip(
            "76 addresses: 0x20–0x29, 0x30–0x3F, 0x40–0x49, "
            "0x50–0x59, 0x60–0x69, 0x70–0x79, 0x80–0x89. "
            "Use System Scan for addresses outside these ranges."
        )
        self.seq_poll_btn.clicked.connect(self.sequential_poll_requested.emit)
        controls_layout.addWidget(self.seq_poll_btn)

        controls_layout.addWidget(QLabel("Emulated sender"))
        self.sender_label = QLabel("Conductor-compatible 0x10")
        controls_layout.addWidget(self.sender_label)

        controls_layout.addWidget(QLabel("Window ms"))
        self.window_spin = QSpinBox()
        self.window_spin.setRange(100, 10000)
        self.window_spin.setSingleStep(100)
        self.window_spin.setValue(1000)
        controls_layout.addWidget(self.window_spin)

        self.mock_mode_check = QCheckBox("Mock mode")
        controls_layout.addWidget(self.mock_mode_check)

        controls_layout.addStretch()
        layout.addWidget(controls)

        self.mode_label = QLabel("Bench mode: Studio emulates Conductor over CAN adapter")
        layout.addWidget(self.mode_label)

        self.status_label = QLabel("Last scan: not run")
        self.status_label.setAlignment(Qt.AlignCenter)
        self.status_label.setMinimumHeight(34)
        self.status_label.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self._apply_result_style()
        layout.addWidget(self.status_label)

        responders = QGroupBox("System Responders")
        responders_layout = QVBoxLayout(responders)
        self.responders_table = QTableWidget(0, 8)
        self.responders_table.setHorizontalHeaderLabels(
            ["NodeID", "Role", "DeviceType", "FW", "Channels", "Status", "Last Seen", "Action"]
        )
        for column in (0, 1, 2, 3, 4, 5, 6, 7):
            self.responders_table.horizontalHeader().setSectionResizeMode(column, QHeaderView.ResizeToContents)
        self.responders_table.setEditTriggers(QTableWidget.NoEditTriggers)
        responders_layout.addWidget(self.responders_table)
        layout.addWidget(responders)

    def _on_test_clicked(self, node_id: int, info: dict):
        if node_id in self._active_dialogs:
            self._active_dialogs[node_id].raise_()
            self._active_dialogs[node_id].activateWindow()
            return
            
        dialog = DeviceControlPanelDialog(node_id, info, self)
        dialog.setAttribute(Qt.WA_DeleteOnClose)
        dialog.finished.connect(lambda: self._active_dialogs.pop(dialog.node_id, None))
        
        self._active_dialogs[node_id] = dialog
        dialog.show()

    def set_scanning(self, is_scanning: bool, mode: str = "scan"):
        self.scan_btn.setEnabled(not is_scanning)
        self.seq_poll_btn.setEnabled(not is_scanning)
        self.scan_btn.setText("Scanning..." if is_scanning and mode == "scan" else "System Scan")
        self.seq_poll_btn.setText("Polling..." if is_scanning and mode == "poll" else "Sequential Poll")
        if is_scanning:
            self.set_status("waiting for responses")

    def mock_mode_enabled(self) -> bool:
        return self.mock_mode_check.isChecked()

    def response_window_ms(self) -> int:
        return self.window_spin.value()

    def set_status(self, text: str):
        self.status_label.setText(f"Last scan: {text}")
        self._apply_result_style()

    def clear_responders(self):
        self.responders_table.setRowCount(0)

    def update_responders(self, nodes: dict[int, dict]):
        self.responders_table.setRowCount(0)
        for row, (node_id, info) in enumerate(sorted(nodes.items())):
            self.responders_table.insertRow(row)
            values = [
                f"0x{node_id:02X}",
                info.get("role", "no local label"),
                _hex_u8_or_text(info.get("type_id"), "not decoded"),
                info.get("fw_version", "not decoded"),
                str(info.get("channels", "not decoded")),
                info.get("status", "not decoded"),
                info.get("last_seen", "not recorded"),
            ]
            for column, value in enumerate(values):
                self.responders_table.setItem(row, column, QTableWidgetItem(value))
                
            # Populate Action Button in Column 7
            test_btn = QPushButton("Control Panel")
            test_btn.clicked.connect(lambda checked=False, nid=node_id, i=info: self._on_test_clicked(nid, i))
            self.responders_table.setCellWidget(row, 7, test_btn)

        count = self.responders_table.rowCount()
        self.set_status(f"{count} responder(s)")

    def _apply_result_style(self):
        self.status_label.setStyleSheet(
            "QLabel {"
            "background-color: #F2F4F7;"
            "color: #344054;"
            "border: 1px solid #D0D5DD;"
            "border-radius: 4px;"
            "font-weight: 700;"
            "padding: 6px 10px;"
            "}"
        )


def _hex_u8_or_text(value, fallback: str) -> str:
    if isinstance(value, int):
        return f"0x{value:02X}"
    return fallback if value is None else str(value)
