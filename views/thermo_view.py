from PySide6.QtWidgets import (
    QWidget, QVBoxLayout, QGridLayout, QLabel, 
    QGroupBox, QProgressBar, QPushButton
)
from PySide6.QtCore import Qt

class SensorCell(QGroupBox):
    """Ячейка одного датчика (Канал)"""
    def __init__(self, channel_id):
        super().__init__(f"Channel {channel_id}")
        self.layout = QVBoxLayout(self)
        
        self.temp_label = QLabel("25.0 °C")
        self.temp_label.setStyleSheet("font-size: 14pt; font-weight: bold; color: #00ff00;")
        self.temp_label.setAlignment(Qt.AlignCenter)
        
        self.rom_id = QLabel("ID: --")
        self.rom_id.setStyleSheet("font-size: 8pt; color: #888;")
        
        self.bar = QProgressBar()
        self.bar.setRange(0, 100)
        self.bar.setValue(25)
        self.bar.setTextVisible(False)
        self.bar.setFixedHeight(5)
        
        self.layout.addWidget(self.temp_label)
        self.layout.addWidget(self.rom_id)
        self.layout.addWidget(self.bar)

    def set_temp(self, temp):
        self.temp_label.setText(f"{temp:.1f} °C")
        self.bar.setValue(int(temp))
        # Эффект "Warm Finger" - подсвечиваем, если температура растет выше порога
        if temp > 35:
            self.setStyleSheet("SensorCell { border: 2px solid orange; background-color: #332200; }")
        else:
            self.setStyleSheet("")

class ThermoView(QWidget):
    def __init__(self):
        super().__init__()
        layout = QVBoxLayout(self)
        
        grid_group = QGroupBox("1-Wire Sensors Matrix (8 Channels)")
        self.grid_layout = QGridLayout(grid_group)
        
        self.cells = []
        for i in range(8):
            cell = SensorCell(i)
            self.grid_layout.addWidget(cell, i // 4, i % 4)
            self.cells.append(cell)
            
        layout.addWidget(grid_group)
        
        # Service tools
        tools_group = QGroupBox("Service Tools")
        tools_layout = QVBoxLayout(tools_group)
        tools_layout.addWidget(QPushButton("Scan 1-Wire Bus (0xF101)"))
        tools_layout.addWidget(QPushButton("Auto-Map ROM IDs (Warm Finger)"))
        
        layout.addWidget(tools_group)
        layout.addStretch()

    def update_temps(self, temps: list):
        for i, temp in enumerate(temps):
            if i < len(self.cells):
                self.cells[i].set_temp(temp)
