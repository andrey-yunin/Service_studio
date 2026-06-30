from PySide6.QtCore import Qt, Signal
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
)


class ConductorEmulatorView(QWidget):
    system_scan_requested = Signal()

    def __init__(self):
        super().__init__()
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
        self.responders_table = QTableWidget(0, 7)
        self.responders_table.setHorizontalHeaderLabels(
            ["NodeID", "Role", "DeviceType", "FW", "Channels", "Status", "Last Seen"]
        )
        for column in range(6):
            self.responders_table.horizontalHeader().setSectionResizeMode(column, QHeaderView.ResizeToContents)
        self.responders_table.horizontalHeader().setSectionResizeMode(6, QHeaderView.Stretch)
        self.responders_table.setEditTriggers(QTableWidget.NoEditTriggers)
        responders_layout.addWidget(self.responders_table)
        layout.addWidget(responders)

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
