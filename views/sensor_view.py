"""Read-only Sensor participant view; commands belong to Conductor Emulator."""

from datetime import datetime

from PySide6.QtCore import Qt
from PySide6.QtGui import QBrush, QColor
from PySide6.QtWidgets import (
    QFormLayout, QGroupBox, QHBoxLayout, QLabel,
    QTableWidget, QTableWidgetItem, QHeaderView, QVBoxLayout,
    QScrollArea, QWidget, QComboBox,
)

from domain.sensor import SET_MASK, SEARCH, READ_STATE, SENSOR_RESOURCES
from domain.dds240_decoder import CAN_SENSOR_RESOURCE_DISPENSER_DISC
from views.participant_views import ParticipantView


CHANNEL_LABELS = (
    "Wash station", "Mixer horizontal 1", "Mixer horizontal 2", "Mixer vertical",
    "Dispenser horizontal 1", "Dispenser horizontal 2", "Dispenser vertical",
    "Sample/reagent rotor", "Reaction rotor 1", "Reaction rotor 2", "Dispenser",
    *("Reserve" for _ in range(7)), "Water level / reed", "Waste level / reed",
)


class SensorView(ParticipantView):
    def __init__(self):
        self.confirmed_mask = None
        self.exchange_busy = False
        self.unresolved_search = False
        self._resource_snapshots = {}
        self._resource_history = {}
        super().__init__("Sensors", 0x90, 0x08, [])

    def _build_ui(self):
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        content = QWidget()
        layout = QHBoxLayout(content)
        scroll.setWidget(content)
        outer.addWidget(scroll)
        left = QVBoxLayout()
        identity = self._build_identity_group()
        self.uid_label = self.identity_uid_label
        left.addWidget(identity)

        group = QGroupBox("Installed channels — RAM configuration")
        form = QVBoxLayout(group)
        self.mask_label = QLabel("Confirmed mask: —")
        form.addWidget(self.mask_label)
        self.channel_table = QTableWidget(20, 3)
        self.channel_table.setHorizontalHeaderLabels(
            ["Channel", "Assignment", "Confirmed / GPIO"])
        self.channel_table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeToContents)
        self.channel_table.setEditTriggers(QTableWidget.NoEditTriggers)
        for row, name in enumerate(CHANNEL_LABELS):
            self.channel_table.setItem(row, 0, QTableWidgetItem(str(row + 1)))
            self.channel_table.setItem(row, 1, QTableWidgetItem(name))
            self.channel_table.setItem(row, 2, QTableWidgetItem("— / —"))
        form.addWidget(self.channel_table)
        left.addWidget(group)

        right = QVBoxLayout()
        group = QGroupBox("Состояния механизмов")
        resource_layout = QVBoxLayout(group)
        self.resource_selector = QComboBox()
        for resource, profile in SENSOR_RESOURCES.items():
            self.resource_selector.addItem(profile.label, resource)
        resource_layout.addWidget(self.resource_selector)
        self.resource_inputs_label = QLabel()
        resource_layout.addWidget(self.resource_inputs_label)
        self.resource_availability_label = QLabel()
        self.resource_availability_label.setWordWrap(True)
        resource_layout.addWidget(self.resource_availability_label)
        form = QFormLayout()
        resource_layout.addLayout(form)
        self.pair_caption = QLabel()
        self.pair_label = QLabel("—")
        self.found_label = QLabel("—")
        self.source_label = QLabel("No snapshot received")
        self.source_label.setWordWrap(True)
        form.addRow(self.pair_caption, self.pair_label)
        form.addRow("START found", self.found_label)
        form.addRow("Snapshot source", self.source_label)
        self.snapshot_time_label = QLabel("—")
        form.addRow("Получено Studio", self.snapshot_time_label)
        self.state_table = QTableWidget()
        self.state_table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.state_table.setSelectionMode(QTableWidget.NoSelection)
        self.state_table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeToContents)
        self.state_table.verticalHeader().setVisible(False)
        resource_layout.addWidget(self.state_table)
        note = QLabel("Журнал полученных CAN-состояний; подсвечена последняя запись.\n"
                      "Время — приём кадра в Studio. Чтение и поиск: Conductor Emulator → Test.")
        note.setWordWrap(True)
        note.setMinimumHeight(90)
        note.setToolTip("Only channels 5/6 have a GPIO read command in the current firmware. "
                        "Other channel levels remain unknown; installed does not mean healthy.")
        resource_layout.addWidget(note)
        right.addWidget(group)

        self.exchange_label = QLabel("No exchange")
        self.exchange_label.setWordWrap(True)
        right.addWidget(self.exchange_label)
        right.addWidget(self._build_stats_group())
        layout.addLayout(left, 3)
        layout.addLayout(right, 2)
        self.resource_selector.currentIndexChanged.connect(self._render_resource)
        self._render_resource()

    def _render_resource(self):
        resource = self.resource_selector.currentData()
        profile = SENSOR_RESOURCES[resource]
        channels = profile.channels
        supported = profile.read_implemented
        self.resource_inputs_label.setText(
            "Входы позиционирования: " + ", ".join(f"XS{channel}" for channel in channels))
        self.resource_availability_label.setText(
            "Доступно чтение START. WORK ещё не реализован."
            if supported else "Чтение этого ресурса не реализовано. Условие START не определено.")
        self.pair_caption.setText(
            "Сырые GPIO (" + ", ".join(f"bit{bit}=XS{channel}"
                                      for bit, channel in enumerate(channels)) + ")")
        snapshot = self._resource_snapshots.get(resource)
        self.pair_label.setText(
            f"{snapshot.pair_state:0{len(channels)}b} (0x{snapshot.pair_state:02X})"
            if snapshot is not None else "—")
        self.found_label.setText(
            ("1 — yes" if snapshot.found else "0 — no") if snapshot is not None else "—")
        self.source_label.setText(snapshot.source if snapshot is not None else "No snapshot received")
        self.snapshot_time_label.setText(
            datetime.fromtimestamp(snapshot.received_at).astimezone().strftime("%d.%m.%Y %H:%M:%S.%f")[:-3]
            if snapshot is not None and snapshot.received_at is not None else "—")
        history = self._resource_history.get(resource, [])
        self.state_table.setColumnCount(len(channels) + 5)
        self.state_table.setHorizontalHeaderLabels(
            ["№", "Приём Studio", "GPIO"] + [f"XS{channel}" for channel in channels]
            + ["START", "Источник"])
        self.state_table.setRowCount(len(history))
        for row, sample in enumerate(history):
            state = sample.pair_state
            timestamp = (datetime.fromtimestamp(sample.received_at).astimezone()
                         .strftime("%d.%m.%Y %H:%M:%S.%f")[:-3]
                         if sample.received_at is not None else "—")
            values = [str(row + 1), timestamp, f"{state:0{len(channels)}b}"]
            for bit in range(len(channels)):
                high = bool(state & (1 << bit))
                values.append(("Перекрыт (1)" if high else "Открыт (0)") if supported
                              else ("HIGH (1)" if high else "LOW (0)"))
            values.append(("Найден" if sample.found else "Не найден") if supported else "—")
            values.append(sample.source)
            for column, value in enumerate(values):
                item = QTableWidgetItem(value)
                if row == len(history) - 1:
                    item.setBackground(QBrush(QColor("#dcecff")))
                    item.setForeground(QBrush(QColor("#12385a")))
                self.state_table.setItem(row, column, item)
        self.state_table.resizeRowsToContents()
        self.state_table.setMinimumHeight(180)
        self.state_table.setMaximumHeight(280)
        if history:
            self.state_table.scrollToBottom()

    def update_identity(self, info):
        if info.get("addr") != self.current_node_id:
            self.invalidate_readings()
        super().update_identity(info)
        self.uid_label.setText(str(info.get('uid') or '—'))

    def clear_identity(self):
        super().clear_identity()
        self.invalidate_readings()

    def invalidate_readings(self):
        self._resource_snapshots.clear()
        self._resource_history.clear()
        self.confirmed_mask = None
        self.mask_label.setText("Confirmed mask: —")
        self.pair_label.setText("—")
        self.found_label.setText("—")
        self.source_label.setText("No snapshot received")
        self.uid_label.setText("—")
        self.stats_table.setRowCount(0)
        for row in range(20):
            self.channel_table.item(row, 2).setText("— / —")
        self._render_resource()

    def begin_exchange(self, command):
        self.exchange_busy = True
        if command == 0xF007:
            self.begin_can_status(self.current_node_id)
        if command in (SEARCH, READ_STATE):
            self._resource_snapshots.pop(CAN_SENSOR_RESOURCE_DISPENSER_DISC, None)
            self._render_resource()
            if self.resource_selector.currentData() == CAN_SENSOR_RESOURCE_DISPENSER_DISC:
                self.source_label.setText("Awaiting snapshot")
            for row in (4, 5):
                self._channel_state(row, "—")
        self.exchange_label.setText(f"0x{command:04X}: awaiting response")

    def _channel_state(self, row, gpio):
        installed = "—" if self.confirmed_mask is None else "installed" if self.confirmed_mask & (1 << row) else "not installed"
        self.channel_table.item(row, 2).setText(f"{installed} / {gpio}")

    def show_snapshot(self, snapshot):
        profile = SENSOR_RESOURCES.get(snapshot.resource)
        if profile is None or not profile.read_implemented:
            return
        self._resource_snapshots[snapshot.resource] = snapshot
        self._resource_history.setdefault(snapshot.resource, []).append(snapshot)
        self._render_resource()
        for bit, channel in enumerate(profile.channels):
            row = channel - 1
            self._channel_state(row, "HIGH" if snapshot.pair_state & (1 << bit) else "LOW")

    def apply_result(self, transaction, message, unresolved=False):
        self.exchange_busy = False
        self.unresolved_search = unresolved
        if transaction.command == 0xF007:
            self.apply_can_status(transaction.node, transaction.service_result)
        if transaction.ok:
            if transaction.mask is not None:
                self.confirmed_mask = transaction.mask
                self.mask_label.setText(f"Confirmed mask: 0x{transaction.mask:08X} (RAM)")
                for row in range(20):
                    self._channel_state(row, "—")
            if transaction.command == SET_MASK:
                self._resource_snapshots.clear()
                self._resource_history.clear()
                self._render_resource()
                # SET has no DATA; readback is requested separately before confirming the mask.
                self.confirmed_mask = None
                self.mask_label.setText("SET DONE — read mask to verify RAM; Flash unchanged")
                for row in range(20):
                    self._channel_state(row, "—")
            if transaction.uid is not None:
                self.uid_label.setText(transaction.uid.hex().upper())
            if transaction.command in (0xF002, 0xF006):
                self.invalidate_readings()
        self.exchange_label.setText(message)
