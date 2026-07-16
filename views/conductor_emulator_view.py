from PySide6.QtCore import Qt, Signal, QTimer
from PySide6.QtWidgets import (
    QCheckBox,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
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
)


COMMANDS_BY_DEVICE_TYPE = {
    0x01: [  # Step Motors
        ("Rotate (0x0101)", 0x0101, True, True, "Steps (e.g. 1000)"),
        ("Home (0x0102)", 0x0102, True, True, "Speed (Hz, e.g. 500)"),
        ("Start Continuous (0x0103)", 0x0103, True, True, "Speed (Hz/100, e.g. 10)"),
        ("Stop (0x0104)", 0x0104, True, False, ""),
    ],
    0x02: [  # Thermo
        ("Get All Temp (0x9010)", 0x9010, False, False, ""),
        ("Get Temp (0x9011)", 0x9011, True, False, ""),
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
    ]
}

SERVICE_COMMANDS = [
    ("Get Status (0xF007)", 0xF007, False, False, ""),
    ("Reboot (0xF002)", 0xF002, False, False, ""),
    ("Commit to Flash (0xF003)", 0xF003, False, False, ""),
    ("Get UID (0xF004)", 0xF004, False, False, ""),
    ("Set Node ID (0xF005)", 0xF005, False, True, "New ID (e.g. 49 for 0x31)"),
    ("Factory Reset (0xF006)", 0xF006, False, False, ""),
]


class DeviceControlPanelDialog(QDialog):
    def __init__(self, node_id, info, parent_view):
        super().__init__(parent_view)
        self.node_id = node_id
        self.info = info
        self.parent_view = parent_view
        
        self.setWindowTitle(f"Control Panel: Node 0x{node_id:02X} ({info.get('role', 'Unknown')})")
        self.setMinimumWidth(400)
        self._build_ui()
        self.parent_view.device_log_received.connect(self._on_device_log)
        
    def _on_device_log(self, node_id, decoded):
        if node_id != self.node_id:
            return
        
        # Only log frames sent from this node to conductor emulator
        import time
        t = time.strftime("%H:%M:%S")
        text = f"[{t}] RX: {decoded.description}"
        if decoded.payload:
            text += f" data={decoded.payload.hex().upper()}"
            
            # If it's a GET_STATUS (DATA) response, decode it nicely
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
                m_name = METRIC_NAMES.get(metric_id, f"0x{metric_id:04X}")
                text += f" | Status Metric: {m_name} = {value}"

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
        
        last_ch, last_param = self.parent_view._last_params_global.get(self.node_id, (1, 5000))
        
        config_vlayout.addWidget(QLabel("Channel:"))
        self.ch_spin = QSpinBox()
        self.ch_spin.setRange(0, 15)
        self.ch_spin.setValue(last_ch)
        config_vlayout.addWidget(self.ch_spin)
        
        config_vlayout.addWidget(QLabel("Parameter:"))
        self.param_spin = QSpinBox()
        self.param_spin.setRange(0, 1000000)
        self.param_spin.setSingleStep(500)
        self.param_spin.setValue(last_param)
        config_vlayout.addWidget(self.param_spin)
        
        config_vlayout.addStretch()
        right_layout.addWidget(config_group)
        right_layout.addStretch()
        
        type_id = self.info.get("type_id")
        cmd_list = COMMANDS_BY_DEVICE_TYPE.get(type_id, [])
        
        if not cmd_list:
            cmds_vlayout.addWidget(QLabel("No commands for this device."))
        else:
            for label_text, cmd_code, needs_ch, needs_param, placeholder in cmd_list:
                btn = QPushButton(label_text)
                btn.clicked.connect(self._make_sender(cmd_code, needs_ch, needs_param))
                cmds_vlayout.addWidget(btn)
                
        cmds_vlayout.addStretch()
        left_layout.addWidget(commands_group)
        
        service_group = QGroupBox("Service Commands")
        service_vlayout = QVBoxLayout(service_group)
        for label_text, cmd_code, needs_ch, needs_param, placeholder in SERVICE_COMMANDS:
            btn = QPushButton(label_text)
            btn.clicked.connect(self._make_sender(cmd_code, needs_ch, needs_param))
            
            if cmd_code == 0xF007:
                row_layout = QHBoxLayout()
                row_layout.addWidget(btn)
                self.poll_checkbox = QCheckBox("Auto-poll")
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
        self.poll_timer.setInterval(1000)
        self.poll_timer.timeout.connect(self._make_sender(0xF007, False, False))

    def _on_poll_toggled(self, checked):
        if checked:
            self.poll_timer.start()
        else:
            self.poll_timer.stop()

    def accept(self):
        self.poll_timer.stop()
        super().accept()

    def reject(self):
        self.poll_timer.stop()
        super().reject()

    def _make_sender(self, cmd_code, needs_ch, needs_param):
        def sender():
            ch = self.ch_spin.value() if needs_ch else 0
            
            # Prompt for security key on protected commands
            if cmd_code in (0xF002, 0xF003, 0xF006):
                from PySide6.QtWidgets import QInputDialog
                key, ok = QInputDialog.getInt(
                    self, 
                    "Protected Command", 
                    f"Enter security key (0x55AA = 21930) for command 0x{cmd_code:04X}:", 
                    0, 0, 65535
                )
                if not ok:
                    return
                param = key
            else:
                param = self.param_spin.value() if needs_param else 0
            
            # Validate Node ID addressing range (0x11 to 0x7F)
            if cmd_code == 0xF005:
                if not (0x11 <= param <= 0x7F):
                    import time
                    t = time.strftime("%H:%M:%S")
                    self.console.append(f"[{t}] ERROR: Invalid Node ID {param} (0x{param:X}). Must be between 17 (0x11) and 127 (0x7F).")
                    return
            
            import time
            t = time.strftime("%H:%M:%S")
            self.console.append(f"[{t}] TX: cmd=0x{cmd_code:04X} ch={ch} param={param}")
            
            self.parent_view._last_params_global[self.node_id] = (self.ch_spin.value(), self.param_spin.value())
            self.parent_view.emulator_command_requested.emit(self.node_id, cmd_code, ch, param)
        return sender


class ConductorEmulatorView(QWidget):
    system_scan_requested = Signal()
    emulator_command_requested = Signal(int, int, int, int)  # target_addr, cmd_code, channel, param
    device_log_received = Signal(int, object) # node_id, decoded_frame

    def __init__(self):
        super().__init__()
        self._last_params_global = {}  # node_id -> (ch, param)
        self._active_dialogs = {}      # node_id -> dialog
        self._build_ui()

    def _build_ui(self):
        layout = QVBoxLayout(self)

        controls = QGroupBox("Conductor Emulator")
        controls_layout = QHBoxLayout(controls)

        self.scan_btn = QPushButton("System Scan")
        self.scan_btn.clicked.connect(self.system_scan_requested.emit)
        controls_layout.addWidget(self.scan_btn)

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
        dialog.finished.connect(lambda: self._active_dialogs.pop(node_id, None))
        
        self._active_dialogs[node_id] = dialog
        dialog.show()

    def set_scanning(self, is_scanning: bool):
        self.scan_btn.setEnabled(not is_scanning)
        self.scan_btn.setText("Scanning..." if is_scanning else "System Scan")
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
