"""Read-only Sensor participant view; commands belong to Conductor Emulator."""

from PySide6.QtWidgets import (
    QFormLayout, QGroupBox, QHBoxLayout, QLabel,
    QTableWidget, QTableWidgetItem, QHeaderView, QVBoxLayout,
    QScrollArea, QWidget,
)

from domain.sensor import SET_MASK, SEARCH, READ_STATE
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
        self.uid_label = QLabel("UID: —")
        self.uid_label.setWordWrap(True)
        identity.layout().addRow(self.uid_label)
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
        group = QGroupBox("Dispenser START — channels 5/6")
        form = QFormLayout(group)
        self.pair_label = QLabel("—")
        self.found_label = QLabel("—")
        self.source_label = QLabel("No snapshot received")
        self.source_label.setWordWrap(True)
        form.addRow("Raw pair (bit1=6, bit0=5)", self.pair_label)
        form.addRow("START found", self.found_label)
        form.addRow("Snapshot source", self.source_label)
        note = QLabel("GPIO 00 → START found. WORK is pending.\n"
                      "Commands and search settings: Conductor Emulator → Test.\n"
                      "Displayed GPIO values are received snapshots.")
        note.setWordWrap(True)
        note.setMinimumHeight(90)
        note.setToolTip("Only channels 5/6 have a GPIO read command in the current firmware. "
                        "Other channel levels remain unknown; installed does not mean healthy.")
        form.addRow(note)
        right.addWidget(group)

        self.exchange_label = QLabel("No exchange")
        self.exchange_label.setWordWrap(True)
        right.addWidget(self.exchange_label)
        right.addWidget(self._build_stats_group())
        layout.addLayout(left, 3)
        layout.addLayout(right, 2)

    def update_identity(self, info):
        if info.get("addr") != self.current_node_id:
            self.invalidate_readings()
        super().update_identity(info)
        self.uid_label.setText(f"UID: {info.get('uid', '—')}")

    def clear_identity(self):
        super().clear_identity()
        self.invalidate_readings()

    def invalidate_readings(self):
        self.confirmed_mask = None
        self.mask_label.setText("Confirmed mask: —")
        self.pair_label.setText("—")
        self.found_label.setText("—")
        self.source_label.setText("No snapshot received")
        self.uid_label.setText("UID: —")
        self.stats_table.setRowCount(0)
        for row in range(20):
            self.channel_table.item(row, 2).setText("— / —")

    def begin_exchange(self, command):
        self.exchange_busy = True
        if command in (SEARCH, READ_STATE):
            self.pair_label.setText("—")
            self.found_label.setText("—")
            self.source_label.setText("Awaiting snapshot")
            for row in (4, 5):
                self._channel_state(row, "—")
        self.exchange_label.setText(f"0x{command:04X}: awaiting response")

    def _channel_state(self, row, gpio):
        installed = "—" if self.confirmed_mask is None else "installed" if self.confirmed_mask & (1 << row) else "not installed"
        self.channel_table.item(row, 2).setText(f"{installed} / {gpio}")

    def show_snapshot(self, snapshot):
        self.pair_label.setText(f"{snapshot.pair_state:02b} (0x{snapshot.pair_state:02X})")
        self.found_label.setText("1 — yes" if snapshot.found else "0 — no")
        self.source_label.setText(snapshot.source)
        for row, bit in ((4, 0), (5, 1)):
            self._channel_state(row, "HIGH" if snapshot.pair_state & (1 << bit) else "LOW")

    def apply_result(self, transaction, message, unresolved=False):
        self.exchange_busy = False
        self.unresolved_search = unresolved
        if transaction.ok:
            if transaction.mask is not None:
                self.confirmed_mask = transaction.mask
                self.mask_label.setText(f"Confirmed mask: 0x{transaction.mask:08X} (RAM)")
                for row in range(20):
                    self._channel_state(row, "—")
            if transaction.command == SET_MASK:
                # SET has no DATA; readback is requested separately before confirming the mask.
                self.confirmed_mask = None
                self.mask_label.setText("SET DONE — read mask to verify RAM; Flash unchanged")
                for row in range(20):
                    self._channel_state(row, "—")
            if transaction.uid is not None:
                self.uid_label.setText(f"UID: {transaction.uid.hex().upper()}")
            if transaction.metrics:
                from views.conductor_emulator_view import METRIC_NAMES
                for metric, value in transaction.metrics.items():
                    self.update_stats(METRIC_NAMES.get(metric, str(metric)), value)
            if transaction.command in (0xF002, 0xF006):
                self.invalidate_readings()
        self.exchange_label.setText(message)
