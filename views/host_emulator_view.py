from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QGroupBox, QLabel,
    QComboBox, QPushButton, QTextEdit, QSplitter, QLineEdit, QSpinBox
)
import serial.tools.list_ports


class HostEmulatorView(QWidget):
    connect_requested = Signal(str, int)  # port, baudrate
    disconnect_requested = Signal()
    command_requested = Signal(int, bytes)  # command_code, params

    def __init__(self):
        super().__init__()
        self.is_connected = False
        self._build_ui()
        self.refresh_ports()

    def _build_ui(self):
        layout = QVBoxLayout(self)

        # Connection panel
        conn_group = QGroupBox("Host Emulator (USB VCP Connection)")
        conn_layout = QHBoxLayout(conn_group)

        conn_layout.addWidget(QLabel("COM Port:"))
        self.port_combo = QComboBox()
        self.port_combo.setMinimumWidth(150)
        conn_layout.addWidget(self.port_combo)

        self.refresh_btn = QPushButton("Refresh")
        self.refresh_btn.clicked.connect(self.refresh_ports)
        conn_layout.addWidget(self.refresh_btn)

        conn_layout.addWidget(QLabel("Baudrate:"))
        self.baud_combo = QComboBox()
        self.baud_combo.addItems(["9600", "19200", "38400", "57600", "115200"])
        self.baud_combo.setCurrentText("9600")
        conn_layout.addWidget(self.baud_combo)

        self.connect_btn = QPushButton("Connect")
        self.connect_btn.clicked.connect(self._on_connect_clicked)
        conn_layout.addWidget(self.connect_btn)

        conn_layout.addStretch()
        layout.addWidget(conn_group)

        # Mode label
        self.mode_label = QLabel("Role: Studio emulates PC Host -> USB -> real H723 Conductor")
        layout.addWidget(self.mode_label)

        # Connection status indicator
        self.status_label = QLabel("Status: Disconnected")
        self.status_label.setAlignment(Qt.AlignCenter)
        self.status_label.setMinimumHeight(34)
        self._apply_status_style()
        layout.addWidget(self.status_label)

        # Splitter for Commands (Left) and Log (Right)
        splitter = QSplitter(Qt.Horizontal)

        # 1. Commands Panel (Left)
        cmd_group = QGroupBox("Service & System Commands")
        cmd_layout = QVBoxLayout(cmd_group)

        # System Commands Group
        sys_group = QGroupBox("System Commands")
        sys_vlayout = QVBoxLayout(sys_group)

        self.btn_get_status = QPushButton("GET_STATUS (0x1000)")
        self.btn_get_status.clicked.connect(lambda: self.command_requested.emit(0x1000, b""))
        sys_vlayout.addWidget(self.btn_get_status)

        self.btn_get_version = QPushButton("GET_VERSION (0x1003)")
        self.btn_get_version.clicked.connect(lambda: self.command_requested.emit(0x1003, b""))
        sys_vlayout.addWidget(self.btn_get_version)

        self.btn_get_datetime = QPushButton("GET_DATETIME (0x1005)")
        self.btn_get_datetime.clicked.connect(lambda: self.command_requested.emit(0x1005, b""))
        sys_vlayout.addWidget(self.btn_get_datetime)

        self.btn_sensor_all_temps = QPushButton("SENSOR_GET_ALL_TEMPS (0x9010)")
        self.btn_sensor_all_temps.clicked.connect(lambda: self.command_requested.emit(0x9010, b""))
        sys_vlayout.addWidget(self.btn_sensor_all_temps)

        # Single sensor request: one byte of sensor id
        temp_layout = QHBoxLayout()
        self.btn_sensor_temp = QPushButton("SENSOR_GET_TEMP (0x9011)")
        self.btn_sensor_temp.clicked.connect(self._on_sensor_temp_clicked)
        temp_layout.addWidget(self.btn_sensor_temp)

        temp_layout.addWidget(QLabel("Sensor ID:"))
        self.sensor_id_spin = QSpinBox()
        self.sensor_id_spin.setRange(1, 8)
        self.sensor_id_spin.setValue(1)
        temp_layout.addWidget(self.sensor_id_spin)
        sys_vlayout.addLayout(temp_layout)

        # INIT Command with Mask Parameter
        init_layout = QHBoxLayout()
        self.btn_init = QPushButton("INIT (0x1002)")
        self.btn_init.clicked.connect(self._on_init_clicked)
        init_layout.addWidget(self.btn_init)
        
        init_layout.addWidget(QLabel("Mask (Hex):"))
        self.init_mask_spin = QSpinBox()
        self.init_mask_spin.setRange(0, 255)
        self.init_mask_spin.setValue(0x01)
        self.init_mask_spin.setDisplayIntegerBase(16)
        init_layout.addWidget(self.init_mask_spin)
        sys_vlayout.addLayout(init_layout)

        cmd_layout.addWidget(sys_group)

        # Custom Command Group
        custom_group = QGroupBox("Custom Command")
        custom_vlayout = QVBoxLayout(custom_group)

        custom_vlayout.addWidget(QLabel("Command Code (Hex, e.g. 1010 or 2000):"))
        self.custom_cmd_input = QLineEdit()
        self.custom_cmd_input.setPlaceholderText("1000")
        custom_vlayout.addWidget(self.custom_cmd_input)

        custom_vlayout.addWidget(QLabel("Parameters (Hex bytes, e.g. 01 03 E8):"))
        self.custom_params_input = QLineEdit()
        self.custom_params_input.setPlaceholderText("e.g. 01 02")
        custom_vlayout.addWidget(self.custom_params_input)

        self.btn_send_custom = QPushButton("Send Custom Command")
        self.btn_send_custom.clicked.connect(self._on_custom_send_clicked)
        custom_vlayout.addWidget(self.btn_send_custom)

        cmd_layout.addWidget(custom_group)
        cmd_layout.addStretch()

        splitter.addWidget(cmd_group)

        # 2. Exchange Monitor Log (Right)
        log_group = QGroupBox("Exchange Monitor (Binary Protocol CM>)")
        log_layout = QVBoxLayout(log_group)

        self.log_text = QTextEdit()
        self.log_text.setReadOnly(True)
        self.log_text.setStyleSheet(
            "QTextEdit {"
            "background-color: #1E1E1E;"
            "color: #D4D4D4;"
            "font-family: monospace;"
            "font-size: 12px;"
            "}"
        )
        log_layout.addWidget(self.log_text)

        btn_layout = QHBoxLayout()
        self.clear_btn = QPushButton("Clear View")
        self.clear_btn.clicked.connect(self.log_text.clear)
        btn_layout.addWidget(self.clear_btn)
        btn_layout.addStretch()
        log_layout.addLayout(btn_layout)

        splitter.addWidget(log_group)

        # Set sizes (30% left panel, 70% right panel)
        splitter.setSizes([350, 750])
        layout.addWidget(splitter)

        # Disable command buttons by default until connected
        self._set_commands_enabled(False)

    def refresh_ports(self):
        self.port_combo.clear()
        ports = serial.tools.list_ports.comports()
        for port in sorted(ports):
            self.port_combo.addItem(port.device, f"{port.device} ({port.description})")
        if self.port_combo.count() == 0:
            self.port_combo.addItem("No COM ports found")

    def set_connected_state(self, connected: bool):
        self.is_connected = connected
        if connected:
            self.connect_btn.setText("Disconnect")
            self.status_label.setText("Status: Connected")
            self.port_combo.setEnabled(False)
            self.refresh_btn.setEnabled(False)
            self.baud_combo.setEnabled(False)
        else:
            self.connect_btn.setText("Connect")
            self.status_label.setText("Status: Disconnected")
            self.port_combo.setEnabled(True)
            self.refresh_btn.setEnabled(True)
            self.baud_combo.setEnabled(True)
        self._apply_status_style()
        self._set_commands_enabled(connected)

    def _set_commands_enabled(self, enabled: bool):
        self.btn_get_status.setEnabled(enabled)
        self.btn_get_version.setEnabled(enabled)
        self.btn_get_datetime.setEnabled(enabled)
        self.btn_sensor_all_temps.setEnabled(enabled)
        self.btn_init.setEnabled(enabled)
        self.init_mask_spin.setEnabled(enabled)
        self.custom_cmd_input.setEnabled(enabled)
        self.custom_params_input.setEnabled(enabled)
        self.btn_send_custom.setEnabled(enabled)

    def _on_connect_clicked(self):
        if self.is_connected:
            self.disconnect_requested.emit()
        else:
            port = self.port_combo.currentText()
            if port == "No COM ports found" or not port:
                return
            actual_port = port.split()[0]
            try:
                baudrate = int(self.baud_combo.currentText())
            except ValueError:
                baudrate = 9600
            self.connect_requested.emit(actual_port, baudrate)

    def _on_sensor_temp_clicked(self):
        sensor_id = self.sensor_id_spin.value()
        self.command_requested.emit(0x9011, bytes([sensor_id]))

    def _on_init_clicked(self):
        mask = self.init_mask_spin.value()
        self.command_requested.emit(0x1002, bytes([mask]))

    def _on_custom_send_clicked(self):
        cmd_text = self.custom_cmd_input.text().strip()
        params_text = self.custom_params_input.text().strip()

        if cmd_text.lower().startswith("0x"):
            cmd_text = cmd_text[2:]

        if not cmd_text:
            self.append_log("Command Code cannot be empty.", "ERROR")
            return

        try:
            cmd_code = int(cmd_text, 16)
        except ValueError:
            self.append_log(f"Invalid Command Code hex format: '{cmd_text}'", "ERROR")
            return

        clean_params = params_text.replace(" ", "")
        if clean_params.lower().startswith("0x"):
            clean_params = clean_params[2:]

        try:
            params = bytes.fromhex(clean_params) if clean_params else b""
        except ValueError:
            self.append_log(f"Invalid Parameters hex format: '{params_text}'", "ERROR")
            return

        self.command_requested.emit(cmd_code, params)

    def append_log(self, text: str, direction: str = ""):
        if direction == "TX":
            prefix = "<span style='color: #569CD6; font-weight: bold;'>TX &gt;&gt;</span> "
        elif direction == "RX":
            prefix = "<span style='color: #4EC9B0; font-weight: bold;'>RX &lt;&lt;</span> "
        elif direction == "ERROR":
            prefix = "<span style='color: #F44336; font-weight: bold;'>ERROR:</span> "
        else:
            prefix = "<span style='color: #858585; font-weight: bold;'>INFO:</span> "

        formatted_text = f"{prefix}{text}"
        self.log_text.append(formatted_text)

    def _apply_status_style(self):
        bg = "#E8F5E9" if self.is_connected else "#F2F4F7"
        color = "#2E7D32" if self.is_connected else "#344054"
        border = "#C8E6C9" if self.is_connected else "#D0D5DD"
        self.status_label.setStyleSheet(
            f"QLabel {{"
            f"background-color: {bg};"
            f"color: {color};"
            f"border: 1px solid {border};"
            f"border-radius: 4px;"
            f"font-weight: 700;"
            f"padding: 6px 10px;"
            f"}}"
        )
