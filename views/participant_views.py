from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QFormLayout,
    QGridLayout,
    QGroupBox,
    QLabel,
    QProgressBar,
    QVBoxLayout,
    QWidget,
)


class ParticipantView(QWidget):
    def __init__(self, role: str, default_node_id: int, device_type: int, channel_labels: list[str]):
        super().__init__()
        self.role = role
        self.default_node_id = default_node_id
        self.device_type = device_type
        self.channel_labels = channel_labels
        self.online = False
        self._build_ui()
        self.set_online(False)

    def _build_ui(self):
        layout = QVBoxLayout(self)

        identity = QGroupBox("Identity")
        identity_layout = QFormLayout(identity)
        self.online_label = QLabel()
        identity_layout.addRow("Scan", self.online_label)
        self.node_id_label = QLabel("------")
        identity_layout.addRow("NodeID", self.node_id_label)
        self.device_type_label = QLabel("------")
        identity_layout.addRow("DeviceType", self.device_type_label)
        self.fw_label = QLabel("------")
        identity_layout.addRow("Firmware", self.fw_label)
        self.channels_label = QLabel(str(len(self.channel_labels)))
        identity_layout.addRow("Channels", self.channels_label)
        layout.addWidget(identity)

        channel_group = QGroupBox("Channel State")
        channel_layout = QGridLayout(channel_group)
        self.channel_cells = []
        for index, label in enumerate(self.channel_labels):
            cell = ChannelCell(label)
            channel_layout.addWidget(cell, index // 4, index % 4)
            self.channel_cells.append(cell)
        layout.addWidget(channel_group)
        layout.addStretch()

    def set_online(self, online: bool):
        self.online = online
        color = "#1F8F3A" if online else "#777777"
        text = "seen" if online else "not seen"
        self.online_label.setText(f"● {text}")
        self.online_label.setStyleSheet(f"color: {color}; font-weight: bold;")
        if not online:
            self.clear_identity()

    def clear_identity(self):
        self.node_id_label.setText("------")
        self.device_type_label.setText("------")
        self.fw_label.setText("------")
        self.channels_label.setText(str(len(self.channel_labels)))

    def update_identity(self, info: dict):
        self.set_online(True)
        addr = info.get("addr")
        self.node_id_label.setText(f"0x{addr:02X}" if isinstance(addr, int) else "------")
        type_id = info.get("type_id")
        self.device_type_label.setText(f"0x{type_id:02X}" if isinstance(type_id, int) else "------")
        self.fw_label.setText(info.get("fw_version", "not decoded"))


class ChannelCell(QGroupBox):
    def __init__(self, label: str):
        super().__init__(label)
        layout = QVBoxLayout(self)
        self.state_label = QLabel("not scanned")
        self.state_label.setAlignment(Qt.AlignCenter)
        self.level = QProgressBar()
        self.level.setRange(0, 100)
        self.level.setValue(0)
        self.level.setTextVisible(False)
        self.level.setFixedHeight(5)
        layout.addWidget(self.state_label)
        layout.addWidget(self.level)


class ThermoParticipantView(ParticipantView):
    def __init__(self):
        super().__init__("Thermo", 0x40, 0x02, [f"Sensor {index}" for index in range(8)])

    def update_temps(self, temps: list):
        for index, temp in enumerate(temps):
            if index >= len(self.channel_cells):
                break
            cell = self.channel_cells[index]
            cell.state_label.setText(f"{temp:.1f} C")
            cell.level.setValue(max(0, min(100, int(temp))))


class StepMotorsView(ParticipantView):
    def __init__(self):
        super().__init__("Step Motors", 0x20, 0x01, [f"Axis {index}" for index in range(8)])


class FluidicsView(ParticipantView):
    def __init__(self):
        labels = [f"Pump {index}" for index in range(13)] + [f"Valve {index}" for index in range(3)]
        super().__init__("Fluidics", 0x30, 0x03, labels)


class PhotometerView(ParticipantView):
    def __init__(self):
        labels = ["340", "405", "450", "510", "546", "578", "630", "670"]
        super().__init__("Photometer", 0x50, 0x04, [f"{wavelength} nm" for wavelength in labels])
