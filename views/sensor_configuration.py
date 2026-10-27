"""Equipment selection in the Conductor panel; confirmation comes from GET_MASK."""

from PySide6.QtCore import Signal
from PySide6.QtWidgets import (
    QCheckBox, QGroupBox, QHBoxLayout, QLabel, QPushButton,
    QScrollArea, QVBoxLayout, QWidget,
)

from domain.sensor import GET_MASK, SET_MASK


# Sensor device_mapping.h: paired channels are one installation choice.
EQUIPMENT = (
    ("Моющая станция — XS1", (1,)),
    ("Миксер: горизонтальная пара — XS2/XS3", (2, 3)),
    ("Миксер: вертикаль — XS4", (4,)),
    ("Дозатор: горизонтальная пара — XS5/XS6", (5, 6)),
    ("Дозатор: вертикаль — XS7", (7,)),
    ("Ротор образцов и реагентов — XS8", (8,)),
    ("Реакционный ротор: датчик 1 — XS9", (9,)),
    ("Реакционный ротор: датчик 2 — XS10", (10,)),
    ("Оптический датчик дозатора — XS11", (11,)),
    *((f"Резерв {channel - 11} — XS{channel}", (channel,))
      for channel in range(12, 19)),
    ("Уровень воды: геркон — XS19", (19,)),
    ("Уровень отходов: геркон — XS20", (20,)),
)


class SensorConfiguration(QGroupBox):
    command_requested = Signal(int, int)

    def __init__(self, parent=None):
        super().__init__("Комплектация платы датчиков", parent)
        self.confirmed_mask = None
        self._loading = False
        layout = QVBoxLayout(self)
        self.status = QLabel("Комплектация не прочитана. Нажмите «Прочитать с платы».")
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        content = QWidget()
        choices = QVBoxLayout(content)
        self.checkboxes = []
        for label, channels in EQUIPMENT:
            checkbox = QCheckBox(label)
            bits = sum(1 << (channel - 1) for channel in channels)
            checkbox.toggled.connect(self._selection_changed)
            choices.addWidget(checkbox)
            self.checkboxes.append((checkbox, bits))
        scroll.setWidget(content)
        scroll.setMinimumHeight(240)
        layout.addWidget(scroll)
        self.details = QLabel()
        layout.addWidget(self.details)
        row = QHBoxLayout()
        self.read_button = QPushButton("Прочитать с платы (0x9022)")
        self.apply_button = QPushButton("Применить (0x9023)")
        self.save_button = QPushButton("Сохранить в плате (0xF003)")
        self.read_button.clicked.connect(lambda: self.command_requested.emit(GET_MASK, 0))
        self.apply_button.clicked.connect(
            lambda: self.command_requested.emit(SET_MASK, self.selected_mask()))
        self.save_button.clicked.connect(lambda: self.command_requested.emit(0xF003, 0))
        row.addWidget(self.read_button)
        row.addWidget(self.apply_button)
        layout.addLayout(row)
        layout.addWidget(self.save_button)
        note = QLabel("«Применить» меняет комплектацию в RAM и проверяет её чтением.\n"
                      "«Сохранить в плате» сохраняет всю текущую конфигурацию, включая адрес.\n"
                      "Отметка означает наличие датчика, а не проверку его исправности.")
        note.setWordWrap(True)
        layout.addWidget(note)
        self.set_confirmed_mask(None)

    def selected_mask(self):
        return sum(bits for checkbox, bits in self.checkboxes if checkbox.isChecked())

    def set_confirmed_mask(self, mask):
        self.confirmed_mask = mask
        self._loading = True
        for checkbox, bits in self.checkboxes:
            checkbox.setEnabled(mask is not None)
            checkbox.setChecked(mask is not None and mask & bits == bits)
        self._loading = False
        self.status.setText("Комплектация не подтверждена. Прочитайте её с платы."
                            if mask is None else "Текущая комплектация RAM прочитана с платы.")
        self._selection_changed()

    def _selection_changed(self):
        if self._loading:
            return
        selected = self.selected_mask()
        known = self.confirmed_mask is not None
        dirty = known and selected != self.confirmed_mask
        self.apply_button.setEnabled(dirty)
        self.save_button.setEnabled(known and not dirty)
        self.details.setText(f"Выбрано: 0x{selected:05X}" if known else "Маска: —")
        if dirty:
            self.status.setText("Выбор изменён; на плату ещё не передан.")
        elif known:
            self.status.setText("Выбор совпадает с подтверждённой комплектацией RAM.")
