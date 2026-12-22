import csv
import time
from datetime import datetime

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QApplication,
    QComboBox,
    QFileDialog,
    QFormLayout,
    QGridLayout,
    QGroupBox,
    QLabel,
    QMenu,
    QProgressBar,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
    QHBoxLayout,
    QWidget,
    QTableWidget,
    QTableWidgetItem,
    QHeaderView,
    QTextEdit,
)
from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QFont, QColor, QAction, QKeySequence
from domain.can_status import metric_name
from domain.heater_cooler import CHANNEL_NAMES, STATE_NAMES, HeaterStatus
from domain.photometer import (
    CMD_PHOTOMETER_SCAN,
    COLOR_ERROR,
    COLOR_UNKNOWN,
    PHOTOMETER_WAVELENGTHS_NM,
    calibration_badge,
    raw_to_mv,
    scan_status_color,
    scan_status_name,
)
from views.photometer_graph import PhotometerGraph


class ParticipantView(QWidget):
    poll_status_requested = Signal(int)

    def __init__(self, role: str, default_node_id: int, device_type: int, channel_labels: list[str]):
        super().__init__()
        self.role = role
        self.default_node_id = default_node_id
        self.current_node_id = default_node_id
        self.device_type = device_type
        self.channel_labels = channel_labels
        self.online = False
        self._build_ui()
        self.set_online(False)

    def _build_ui(self):
        main_layout = QHBoxLayout(self)

        left_layout = QVBoxLayout()
        left_layout.addWidget(self._build_identity_group())
        left_layout.addWidget(self._build_channel_group())
        left_layout.addStretch()

        right_layout = QVBoxLayout()
        right_layout.addWidget(self._build_stats_group())

        main_layout.addLayout(left_layout, stretch=2)
        main_layout.addLayout(right_layout, stretch=1)

    def _build_identity_group(self) -> QGroupBox:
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
        self.channels_label = QLabel("------")
        identity_layout.addRow("Channels", self.channels_label)
        self.identity_uid_label = QLabel("—")
        self.identity_uid_label.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.identity_uid_label.setWordWrap(True)
        identity_layout.addRow("UID", self.identity_uid_label)
        return identity

    def _build_channel_group(self) -> QGroupBox:
        channel_group = QGroupBox("Channel State")
        channel_layout = QGridLayout(channel_group)
        self.channel_cells = []
        for index, label in enumerate(self.channel_labels):
            cell = ChannelCell(label)
            channel_layout.addWidget(cell, index // 4, index % 4)
            self.channel_cells.append(cell)
        return channel_group

    def _build_stats_group(self) -> QGroupBox:
        stats_group = QGroupBox("Health Statistics")
        stats_layout = QVBoxLayout(stats_group)

        self.stats_table = QTableWidget()
        self.stats_table.setColumnCount(2)
        self.stats_table.setHorizontalHeaderLabels(["Metric Name", "Value"])
        self.stats_table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        self.stats_table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.stats_status_label = QLabel("No F007 snapshot")
        self.stats_status_label.setWordWrap(True)
        stats_layout.addWidget(self.stats_status_label)
        note = QLabel("F007: received board counters accumulated since its restart; "
                      "not totals of the Studio session. RX and TX count CAN frames.")
        note.setWordWrap(True)
        stats_layout.addWidget(note)
        stats_layout.addWidget(self.stats_table)

        return stats_group
        
    def update_stats(self, metric_name: str, value: int):
        for row in range(self.stats_table.rowCount()):
            if self.stats_table.item(row, 0).text() == metric_name:
                self.stats_table.item(row, 1).setText(str(value))
                return
        row = self.stats_table.rowCount()
        self.stats_table.insertRow(row)
        self.stats_table.setItem(row, 0, QTableWidgetItem(metric_name))
        self.stats_table.setItem(row, 1, QTableWidgetItem(str(value)))

    def begin_can_status(self, node):
        if node == self.current_node_id:
            self.stats_table.setRowCount(0)
            self.stats_status_label.setText("F007: awaiting complete response")

    def apply_can_status(self, node, result):
        """Replace this node's snapshot; never merge separate exchanges."""
        if node != self.current_node_id:
            return
        self.stats_table.setRowCount(0)
        self.stats_status_label.setText(f"F007: {result.message}")
        if result.ok:
            for metric, value in result.metrics:
                self.update_stats(metric_name(metric), value)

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
        self.channels_label.setText("------")
        self.identity_uid_label.setText("—")
        self.current_node_id = self.default_node_id
        self._stats_identity = None
        self.stats_table.setRowCount(0)
        self.stats_status_label.setText("No F007 snapshot")
        for cell in getattr(self, "channel_cells", ()):
            cell.state_label.setText("No channel reply")
            cell.state_label.setStyleSheet("")
            cell.level.setValue(0)
            cell.level.setStyleSheet("")

    def update_identity(self, info: dict):
        identity = (info.get("addr"), info.get("uid"))
        if identity != self._stats_identity:
            if self._stats_identity is not None:
                self.clear_identity()
            self.stats_table.setRowCount(0)
            self.stats_status_label.setText("No F007 snapshot")
            self._stats_identity = identity
        self.set_online(True)
        addr = info.get("addr")
        if isinstance(addr, int):
            self.current_node_id = addr
            self.node_id_label.setText(f"0x{addr:02X}")
        else:
            self.node_id_label.setText("------")
            
        type_id = info.get("type_id")
        self.device_type_label.setText(f"0x{type_id:02X}" if isinstance(type_id, int) else "------")
        self.fw_label.setText(str(info.get("fw_version", "not decoded")))
        self.identity_uid_label.setText(str(info.get("uid") or "—"))

        channels = info.get("channels")
        if isinstance(channels, int):
            self.channels_label.setText(str(channels))
        else:
            self.channels_label.setText(str(channels) if channels is not None else "not decoded")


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
    TEMP_OK_COLOR = "#1F8F3A"
    TEMP_EMPTY_COLOR = "#777777"
    TEMP_ERR_COLOR = "#B42318"

    def __init__(self):
        self._map_widgets = {}
        self._roms = [None] * 8
        super().__init__("Thermo", 0x40, 0x02, [f"Sensor {index}" for index in range(8)])

    def _build_ui(self):
        main_layout = QHBoxLayout(self)

        left_layout = QVBoxLayout()
        left_layout.addWidget(self._build_identity_group())
        left_layout.addWidget(self._build_onewire_group())
        left_layout.addWidget(self._build_channels_table())
        left_layout.addStretch()

        right_layout = QVBoxLayout()
        right_layout.addWidget(self._build_stats_group())

        main_layout.addLayout(left_layout, stretch=2)
        main_layout.addLayout(right_layout, stretch=1)

    def _build_onewire_group(self) -> QGroupBox:
        group = QGroupBox("1-Wire Bus")
        layout = QVBoxLayout(group)

        self.scan_count_label = QLabel("not scanned")
        self.scan_count_label.setAlignment(Qt.AlignCenter)
        self.scan_count_label.setStyleSheet("font-weight: bold;")
        layout.addWidget(self.scan_count_label)
        return group

    def _build_channels_table(self) -> QGroupBox:
        group = QGroupBox("Sensor Channels")
        layout = QVBoxLayout(group)
        table = QTableWidget(0, 2)
        table.setHorizontalHeaderLabels(["Channel", "ROM / Temperature"])
        table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        table.setEditTriggers(QTableWidget.NoEditTriggers)
        table.verticalHeader().setVisible(False)
        for ch in range(8):
            table.insertRow(ch)
            ch_item = QTableWidgetItem(str(ch))
            ch_item.setForeground(Qt.gray)
            table.setItem(ch, 0, ch_item)
            cell_item = QTableWidgetItem("--")
            cell_item.setForeground(Qt.gray)
            table.setItem(ch, 1, cell_item)
            self._map_widgets[ch] = cell_item
        self._channels_table = table
        self._install_table_copy(table)
        layout.addWidget(table)
        self.last_response_label = QLabel("No temperature exchange yet")
        self.last_response_label.setWordWrap(True)
        layout.addWidget(self.last_response_label)
        return group

    def _install_table_copy(self, table: QTableWidget):
        copy_menu_copy = QAction("Copy Table", table)
        copy_menu_copy.setShortcut(QKeySequence.Copy)
        copy_menu_copy.triggered.connect(lambda: self._copy_table(table))
        table.addAction(copy_menu_copy)
        table.setContextMenuPolicy(Qt.CustomContextMenu)
        table.customContextMenuRequested.connect(
            lambda pos: self._show_table_copy_menu(table, pos)
        )

    def _show_table_copy_menu(self, table: QTableWidget, pos):
        menu = QMenu(table)
        copy_selected = menu.addAction("Copy Selected")
        copy_selected.triggered.connect(lambda: self._copy_table(table, selected_only=True))
        menu.addSeparator()
        copy_all = menu.addAction("Copy Table")
        copy_all.triggered.connect(lambda: self._copy_table(table))
        menu.exec(table.viewport().mapToGlobal(pos))

    @staticmethod
    def _copy_table(table: QTableWidget, selected_only: bool = False):
        lines = []
        if selected_only and table.selectedItems():
            rows: dict[int, dict[int, str]] = {}
            for item in table.selectedItems():
                rows.setdefault(item.row(), {})[item.column()] = item.text()
            for row in sorted(rows):
                col = rows[row]
                lines.append(f"{col.get(0, '')}\t{col.get(1, '')}")
        else:
            for row in range(table.rowCount()):
                col0 = table.item(row, 0)
                col1 = table.item(row, 1)
                lines.append(
                    f"{col0.text() if col0 else ''}\t{col1.text() if col1 else ''}"
                )
        QApplication.clipboard().setText("\n".join(lines))

    def set_scan_count(self, count):
        if count is None:
            self.scan_count_label.setText("not scanned")
            self.scan_count_label.setStyleSheet("font-weight: bold; color: #777777;")
            return
        self.scan_count_label.setText(f"{count} sensor(s) on the bus")
        self.scan_count_label.setStyleSheet(
            f"font-weight: bold; color: {self.TEMP_OK_COLOR if count > 0 else self.TEMP_EMPTY_COLOR};"
        )

    def set_channel_rom(self, channel: int, rom_hex):
        if not 0 <= channel < 8:
            return
        self._roms[channel] = rom_hex
        item = self._map_widgets[channel]
        if rom_hex:
            item.setText(rom_hex)
            item.setForeground(Qt.black)
        else:
            item.setText("--")
            item.setForeground(Qt.gray)

    def set_channel_unmapped(self, channel: int):
        if not 0 <= channel < 8:
            return
        self._roms[channel] = None
        item = self._map_widgets[channel]
        item.setText("not mapped")
        item.setForeground(QColor(self.TEMP_EMPTY_COLOR))

    @staticmethod
    def _rom_prefix(rom_hex):
        return f"{rom_hex}  " if rom_hex else ""

    def set_temp(self, channel: int, value):
        if not 0 <= channel < 8:
            return
        item = self._map_widgets[channel]
        prefix = self._rom_prefix(self._roms[channel])
        if value is None:
            item.setText(f"{prefix}--")
            item.setForeground(Qt.gray)
            return
        item.setText(f"{prefix}{value:.1f} C")
        item.setForeground(QColor(self.TEMP_OK_COLOR))

    def update_temps(self, temps: list):
        for channel, value in enumerate(temps):
            self.set_temp(channel, value)

    def set_channel_failure(self, channel: int):
        if not 0 <= channel < 8:
            return
        item = self._map_widgets[channel]
        item.setText(f"{self._rom_prefix(self._roms[channel])}NACK / no data")
        item.setForeground(QColor(self.TEMP_ERR_COLOR))

    def apply_exchange(self, command, channel, outcome):
        """Publish a complete exchange; omitted channels must lose their green value."""
        if command == 0x9010:
            for ch in range(8):
                if outcome.ok and ch in outcome.temperatures:
                    self.set_temp(ch, outcome.temperatures[ch])
                else:
                    self.set_channel_failure(ch)
                    self._map_widgets[ch].setText(
                        f"{self._rom_prefix(self._roms[ch])}"
                        + ("not returned" if outcome.ok else outcome.message))
                    if outcome.ok:
                        self._map_widgets[ch].setForeground(QColor(self.TEMP_EMPTY_COLOR))
        elif command == 0x9011:
            if outcome.ok:
                self.set_temp(channel, outcome.temperatures[channel])
            elif outcome.error_code == 0xE401:
                self.set_channel_unmapped(channel)
            else:
                self.set_channel_failure(channel)
        elif command == 0xF104:
            if outcome.ok:
                self.set_channel_rom(channel, outcome.serial.hex().upper())
            elif outcome.error_code == 0xE401:
                self.set_channel_unmapped(channel)
        elif command == 0xF101 and outcome.ok:
            self.set_scan_count(outcome.scan_count)
        elif command == 0xF105 and outcome.ok:
            self.set_temp(channel, None)
            self._roms[channel] = None
            self._map_widgets[channel].setText("map changed; read F104 / new measurement")
        elif command in (0xF002, 0xF006) and outcome.ok:
            for ch in range(8):
                self.set_temp(ch, None)
                if command == 0xF006:
                    self.set_channel_unmapped(ch)
        elif command == 0xF007:
            self.apply_can_status(self.current_node_id, outcome)

        if command in (0x9010, 0x9011):
            from datetime import datetime
            self.last_response_label.setText(
                f"Last temperature exchange: {datetime.now().strftime('%H:%M:%S')} — "
                f"{outcome.message}. Displayed values are last replies, not live measurements.")

    def clear_identity(self):
        super().clear_identity()
        self.set_scan_count(None)
        self.last_response_label.setText("No temperature exchange yet")
        for ch in range(8):
            self.set_channel_rom(ch, None)


class StepMotorsView(ParticipantView):
    def __init__(self):
        super().__init__("Step Motors", 0x20, 0x01, [f"Axis {index}" for index in range(8)])


class FluidicsView(ParticipantView):
    def __init__(self):
        labels = [f"Pump {index}" for index in range(13)] + [f"Valve {index}" for index in range(3)]
        super().__init__("Fluidics", 0x30, 0x03, labels)

    def _build_channel_group(self):
        group = super()._build_channel_group()
        note = QLabel("Last command replies, not live output telemetry. START/OPEN may "
                      "auto-off without another DONE. Verify physical outputs on the bench.")
        note.setWordWrap(True)
        group.layout().addWidget(note, 4, 0, 1, 4)
        self.exchange_label = QLabel("No Fluidics command reply yet")
        self.exchange_label.setWordWrap(True)
        group.layout().addWidget(self.exchange_label, 5, 0, 1, 4)
        return group

    def invalidate_channels(self, reason):
        for channel in range(len(self.channel_cells)):
            self.update_channel_state(channel, False, f"State unknown: {reason}")

    def update_identity(self, info):
        if info.get("addr") != self.current_node_id:
            self.invalidate_channels("NodeID changed")
            self.stats_table.setRowCount(0)
        super().update_identity(info)

    def update_channel_state(self, channel: int, active: bool, text: str):
        if 0 <= channel < len(self.channel_cells):
            cell = self.channel_cells[channel]
            cell.state_label.setText(text)
            if active:
                cell.state_label.setStyleSheet("color: #1F8F3A; font-weight: bold;")
                cell.level.setValue(100)
                cell.level.setStyleSheet("QProgressBar::chunk { background-color: #1F8F3A; }")
            else:
                cell.state_label.setStyleSheet("color: #777777; font-weight: normal;")
                cell.level.setValue(0)
                cell.level.setStyleSheet("")

    def clear_identity(self):
        super().clear_identity()
        self.exchange_label.setText("No Fluidics command reply yet")
        for cell in self.channel_cells:
            cell.state_label.setText("not scanned")
            cell.state_label.setStyleSheet("")
            cell.level.setValue(0)
            cell.level.setStyleSheet("")


class HeaterCoolerView(ParticipantView):
    """Last confirmed per-channel status; commands never fabricate output state."""

    def __init__(self):
        super().__init__("Heater/Cooler", 0x80, 0x07, list(CHANNEL_NAMES))

    def update_status(self, status: HeaterStatus):
        cell = self.channel_cells[status.channel]
        feedback = "unavailable" if status.feedback_mv is None else f"{status.feedback_mv} mV"
        output = ("ON" if status.duty == 100 else "OFF") if status.channel in (0, 3) else f"{status.duty}%"
        cell.state_label.setText(
            f"{STATE_NAMES[status.state]}\nOutput: {output}\n"
            f"Feedback: {feedback}\nFault: {status.fault_text}\nLast GET_STATUS"
        )
        color = "#B42318" if status.faults else "#1F8F3A" if status.state == 1 else "#777777"
        cell.state_label.setStyleSheet(f"color: {color};")
        cell.level.setValue(status.duty)

    def invalidate_status(self, channel=None, reason="not read"):
        channels = range(4) if channel is None else (channel,)
        for index in channels:
            cell = self.channel_cells[index]
            cell.state_label.setText(f"Status unknown\n{reason}")
            cell.state_label.setStyleSheet("color: #777777;")
            cell.level.setValue(0)

    def update_identity(self, info):
        if info.get("addr") != self.current_node_id:
            self.invalidate_status()
            self.stats_table.setRowCount(0)
        super().update_identity(info)

    def clear_identity(self):
        super().clear_identity()
        self.invalidate_status()
        self.stats_table.setRowCount(0)


class PhotometerView(ParticipantView):
    """Observe Photometer command results; all commands are sent from the Conductor emulator."""

    ACTIVE_CHANNELS = range(1, 8)

    def __init__(self):
        super().__init__(
            "Photometer", 0x50, 0x04,
            [f"{wavelength} nm" for wavelength in PHOTOMETER_WAVELENGTHS_NM])

    def _build_ui(self):
        main_layout = QHBoxLayout(self)

        left_layout = QVBoxLayout()
        left_layout.addWidget(self._build_identity_group())
        left_layout.addWidget(self._build_channel_group())
        left_layout.addWidget(self._build_display_group())
        left_layout.addStretch()

        right_layout = QVBoxLayout()
        right_layout.addWidget(self._build_graph_group(), stretch=3)
        right_layout.addWidget(self._build_stats_group(), stretch=1)

        main_layout.addLayout(left_layout, stretch=2)
        main_layout.addLayout(right_layout, stretch=5)
        self._configure_channel_cells()

    def _build_channel_group(self) -> QGroupBox:
        """Compact, equal-width channel cells; the graph gets the width back."""
        group = super()._build_channel_group()
        layout = group.layout()
        for column in range(4):
            layout.setColumnStretch(column, 1)
        for cell in self.channel_cells:
            cell.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
            cell.setFixedHeight(72)
            cell.state_label.setWordWrap(False)
            cell.state_label.setFixedHeight(34)
            cell.state_label.setSizePolicy(
                QSizePolicy.Preferred, QSizePolicy.Fixed)
            cell.state_label.setMinimumWidth(0)
            cell.layout().setContentsMargins(4, 3, 4, 3)
            cell.layout().setSpacing(2)
        return group

    def _build_display_group(self) -> QGroupBox:
        group = QGroupBox("Display")
        layout = QGridLayout(group)

        self.unit_selector = QComboBox()
        self.unit_selector.addItem("Raw", "raw")
        self.unit_selector.addItem("mV", "mV")
        self.unit_selector.currentIndexChanged.connect(self._select_unit)
        self.export_button = QPushButton("Export CSV")
        self.export_button.clicked.connect(self.export_csv)
        layout.addWidget(QLabel("Graph unit"), 0, 0)
        layout.addWidget(self.unit_selector, 0, 1)
        layout.addWidget(self.export_button, 0, 2, 1, 2)

        self.exchange_label = QLabel("No scan received")
        self.exchange_label.setWordWrap(True)
        self.exchange_label.setStyleSheet(f"color: {COLOR_UNKNOWN};")
        layout.addWidget(self.exchange_label, 1, 0, 1, 4)

        # Executor tabs only observe command execution. Scans and gain belong to
        # the Conductor emulator node Control Panel (Action / Photometer mixer).
        hint = QLabel(
            "Observation only: scans (0x0401/0x0404) and gain (0xF401) are sent "
            "from the Conductor emulator node Control Panel.")
        hint.setWordWrap(True)
        layout.addWidget(hint, 2, 0, 1, 4)
        return group

    def _build_graph_group(self) -> QGroupBox:
        group = QGroupBox("Photometry — 180 s cycle")
        layout = QVBoxLayout(group)
        self.graph = PhotometerGraph()
        layout.addWidget(self.graph)
        note = QLabel(
            "Missing channels break their trace; no zero is substituted. "
            "CAL_RECOMMENDED / CAL_REQUIRED keep their live value and show a CAL badge.")
        note.setWordWrap(True)
        layout.addWidget(note)
        return group

    def _configure_channel_cells(self):
        no_diode = self.channel_cells[0]
        no_diode.setTitle("340 nm")
        no_diode.setEnabled(False)
        no_diode.setToolTip(
            "340 nm has no photodiode on this board; "
            "the channel is masked in SCAN_CHANNELS.")
        no_diode.state_label.setText("no diode")
        no_diode.state_label.setStyleSheet(f"color: {COLOR_UNKNOWN};")
        no_diode.level.setValue(0)
        no_diode.level.setStyleSheet("")
        for channel in self.ACTIVE_CHANNELS:
            cell = self.channel_cells[channel]
            cell.setEnabled(True)
            cell.setTitle(f"{PHOTOMETER_WAVELENGTHS_NM[channel]} nm")

    def _select_unit(self, _index):
        self.graph.set_unit(self.unit_selector.currentData())

    def _apply_reading(self, cell, reading):
        status = reading.scan_status
        color = scan_status_color(status)
        badge = calibration_badge(status)
        prefix = f"{badge} " if badge else ""
        cell.state_label.setText(
            f"{prefix}Raw {reading.raw}\n"
            f"{reading.mv:.0f} mV · 0x{reading.gain_code:02X}")
        cell.state_label.setStyleSheet(f"color: {color}; font-weight: bold;")
        cell.setToolTip(
            f"{scan_status_name(status)}\n"
            f"Raw {reading.raw}\n"
            f"{reading.mv:.2f} mV\n"
            f"Gain 0x{reading.gain_code:02X} ({reading.gain_code})")
        cell.level.setValue(max(0, min(100, round(reading.raw * 100 / 65535))))
        cell.level.setStyleSheet(f"QProgressBar::chunk {{ background-color: {color}; }}")

    def _set_channel_unknown(self, cell, text, color, tooltip=""):
        cell.state_label.setText(text)
        cell.state_label.setStyleSheet(f"color: {color};")
        cell.setToolTip(tooltip)
        cell.level.setValue(0)
        cell.level.setStyleSheet("")

    def apply_scan(self, transaction):
        """Publish one complete SCAN/SCAN_CHANNELS capture; missing channels stay unknown."""
        if transaction is None:
            self.exchange_label.setText("Photometer scan failed")
            self.exchange_label.setStyleSheet(f"color: {COLOR_ERROR};")
            return
        readings = getattr(transaction, "readings", None) or {}
        error = getattr(transaction, "error", "") or ""
        message = getattr(transaction, "message", "") or ""
        command = getattr(transaction, "command", 0)
        # Single-channel SCAN (0x0401) is observed on its own wavelength; a
        # batch SCAN_CHANNELS (0x0404) returns the graph to all seven channels.
        if command == CMD_PHOTOMETER_SCAN:
            channel = getattr(transaction, "channel", None)
            if channel in self.graph.CHANNELS:
                self.graph.set_visible_channels((channel,))
        elif transaction is not None:
            self.graph.set_visible_channels(self.ACTIVE_CHANNELS)
        no_data_failure = (not readings
                           and (error or not getattr(transaction, "ok", False)))

        for channel in self.ACTIVE_CHANNELS:
            reading = readings.get(channel)
            cell = self.channel_cells[channel]
            if reading is None:
                if no_data_failure:
                    detail = error or message or "scan failed"
                    self._set_channel_unknown(
                        cell, "no data", COLOR_ERROR, detail)
                else:
                    self._set_channel_unknown(
                        cell, "not returned", COLOR_UNKNOWN,
                        "No value inferred for this channel.")
            else:
                self._apply_reading(cell, reading)

        # A failed/omitted channel stays a gap. The empty sample still moves the
        # time axis, so a failed scan is visible instead of freezing the graph.
        graph_values = {
            channel: reading.raw
            for channel, reading in readings.items()
            if reading.scan_status <= 4
        }
        timestamp = max(
            (reading.received_at for reading in readings.values()
             if reading.received_at),
            default=time.time())
        self.graph.append_sample(timestamp, graph_values)

        self.exchange_label.setText(
            f"0x{getattr(transaction, 'command', 0):04X}: "
            f"{error or message or 'no scan result'}")
        self.exchange_label.setStyleSheet(
            f"color: {COLOR_ERROR if error else COLOR_UNKNOWN};")

    def export_csv(self, path=None):
        """Export the graph buffer; missing channel cells remain empty."""
        if path is None:
            path, _ = QFileDialog.getSaveFileName(
                self, "Export Photometer CSV", "photometer.csv",
                "CSV files (*.csv);;All files (*)")
            if not path:
                return None
        channels = tuple(self.ACTIVE_CHANNELS)
        with open(path, "w", newline="", encoding="utf-8") as handle:
            writer = csv.writer(handle)
            writer.writerow(
                ["timestamp_iso", *[f"ch{channel}_raw" for channel in channels],
                 *[f"ch{channel}_mv" for channel in channels]])
            for timestamp, values in self.graph.samples():
                timestamp_iso = (
                    datetime.fromtimestamp(timestamp).isoformat(timespec="milliseconds")
                    if timestamp > 0 else "")
                raws = [str(int(values[channel])) if channel in values else ""
                        for channel in channels]
                mvs = [f"{raw_to_mv(values[channel]):.2f}" if channel in values else ""
                       for channel in channels]
                writer.writerow([timestamp_iso, *raws, *mvs])
        return path

    def clear_identity(self):
        self.graph.clear()
        self.graph.set_visible_channels(self.ACTIVE_CHANNELS)
        super().clear_identity()
        self._configure_channel_cells()
        for channel in self.ACTIVE_CHANNELS:
            self._set_channel_unknown(
                self.channel_cells[channel], "not scanned", COLOR_UNKNOWN)
        self.exchange_label.setText("No scan received")
        self.exchange_label.setStyleSheet(f"color: {COLOR_UNKNOWN};")



class ScannerView(ParticipantView):
    def __init__(self):
        self.scan_state_label = QLabel("IDLE")
        self.barcode_display = QTextEdit()
        self.scan_success_label = QLabel("0")
        self.scan_timeout_label = QLabel("0")
        self.scan_error_label = QLabel("0")
        super().__init__("Scanner", 0x60, 0x05, ["Scanner"])
        self._build_scanner_ui()

    def _build_scanner_ui(self):
        group = QGroupBox("Scanner State")
        layout = QVBoxLayout(group)
        self.scan_state_label.setAlignment(Qt.AlignCenter)
        self.scan_state_label.setStyleSheet(
            "font-size: 14px; font-weight: bold; padding: 6px;"
            "border: 1px solid #D0D5DD; border-radius: 4px;"
        )
        layout.addWidget(self.scan_state_label)
        note = QLabel("Last complete replies, not live scanner telemetry. Commands: Conductor Emulator → Control Panel.")
        note.setWordWrap(True)
        layout.addWidget(note)

        barcode_group = QGroupBox("Last Barcode")
        barcode_layout = QVBoxLayout(barcode_group)
        self.barcode_display.setReadOnly(True)
        self.barcode_display.setMaximumHeight(80)
        self.barcode_display.setFont(QFont("monospace", 14))
        self.barcode_display.setPlaceholderText("no barcode scanned")
        barcode_layout.addWidget(self.barcode_display)
        layout.addWidget(barcode_group)

        stats_group = QGroupBox("Completed scan replies observed by Studio")
        stats_layout = QFormLayout(stats_group)
        stats_layout.addRow("Successful scans", self.scan_success_label)
        stats_layout.addRow("Timeouts", self.scan_timeout_label)
        stats_layout.addRow("Errors", self.scan_error_label)
        layout.addWidget(stats_group)

        self.layout().addWidget(group)

    def set_scan_state(self, state_text: str, is_active: bool):
        self.scan_state_label.setText(state_text)
        color = "#1F8F3A" if is_active else "#777777"
        self.scan_state_label.setStyleSheet(
            f"font-size: 14px; font-weight: bold; padding: 6px;"
            f"color: {color};"
            f"border: 1px solid #D0D5DD; border-radius: 4px;"
        )

    def show_barcode(self, text: str):
        self.barcode_display.setText(text)

    def clear_identity(self):
        super().clear_identity()
        self.set_scan_state("No scanner state received", False)
        self.barcode_display.clear()
        self.scan_success_label.setText("0")
        self.scan_timeout_label.setText("0")
        self.scan_error_label.setText("0")

    def update_scan_stats(self, success: int = 0, timeout: int = 0, error: int = 0):
        if success:
            cur = int(self.scan_success_label.text())
            self.scan_success_label.setText(str(cur + success))
        if timeout:
            cur = int(self.scan_timeout_label.text())
            self.scan_timeout_label.setText(str(cur + timeout))
        if error:
            cur = int(self.scan_error_label.text())
            self.scan_error_label.setText(str(cur + error))


LLD_STATE_NAMES = {
    0: "IDLE",
    1: "ARMED",
    2: "TRIGGERED",
    3: "ERROR",
}


class LldView(ParticipantView):
    def __init__(self):
        self.state_label = QLabel("IDLE")
        self.f1_label = QLabel("0 Hz")
        self.f2_label = QLabel("0 Hz")
        self.f_diff_label = QLabel("0 Hz")
        self.baseline_label = QLabel("0 Hz")
        self.touch_count_label = QLabel("0")
        super().__init__("LLD", 0x70, 0x06, ["Sensor"])
        self._build_lld_ui()

    def _build_lld_ui(self):
        group = QGroupBox("LLD State")
        layout = QVBoxLayout(group)

        self.state_label.setAlignment(Qt.AlignCenter)
        self.state_label.setStyleSheet(
            "font-size: 14px; font-weight: bold; padding: 6px;"
            "border: 1px solid #D0D5DD; border-radius: 4px;"
        )
        layout.addWidget(self.state_label)
        note = QLabel("Frequencies/state come from complete 0x0701 replies; a complete 0x0704 reports a touch. "
                      "No response is displayed as unknown, not zero.")
        note.setWordWrap(True)
        layout.addWidget(note)

        form = QFormLayout()
        form.addRow("F1 (игла)", self.f1_label)
        form.addRow("F2 (опора)", self.f2_label)
        form.addRow("F_diff", self.f_diff_label)
        form.addRow("Baseline", self.baseline_label)
        form.addRow("Touch events observed by Studio", self.touch_count_label)
        layout.addLayout(form)

        self.layout().addWidget(group)

    def set_lld_state(self, state_text: str, is_active: bool = False):
        self.state_label.setText(state_text)
        color = "#1F8F3A" if is_active else "#777777"
        self.state_label.setStyleSheet(
            f"font-size: 14px; font-weight: bold; padding: 6px;"
            f"color: {color};"
            f"border: 1px solid #D0D5DD; border-radius: 4px;"
        )

    def set_lld_state_from_int(self, state: int):
        name = LLD_STATE_NAMES.get(state, "UNKNOWN")
        self.set_lld_state(name, is_active=(state in (1, 2)))

    def update_f1(self, value_hz: int):
        self.f1_label.setText(f"{value_hz} Hz")

    def update_f2(self, value_hz: int):
        self.f2_label.setText(f"{value_hz} Hz")

    def update_f_diff(self, value_hz: int):
        self.f_diff_label.setText(f"{value_hz} Hz")

    def update_baseline(self, value_hz: int):
        self.baseline_label.setText(f"{value_hz} Hz")

    def show_touch_event(self, f_diff_hz: int):
        self.touch_count_label.setText(str(int(self.touch_count_label.text()) + 1))
        self.f_diff_label.setText(f"{f_diff_hz} Hz")
        self.set_lld_state("TRIGGERED", False)

    def clear_identity(self):
        super().clear_identity()
        self.set_lld_state("No LLD state received", False)
        for label in (self.f1_label, self.f2_label, self.f_diff_label, self.baseline_label):
            label.setText("—")
        self.touch_count_label.setText("0")
