from PySide6.QtWidgets import (
    QWidget, QVBoxLayout, QGridLayout, QLabel, 
    QPushButton, QGroupBox, QLineEdit
)
from PySide6.QtCore import Qt

class BaseNodeView(QWidget):
    def __init__(self):
        super().__init__()
        layout = QVBoxLayout(self)
        
        # 1. Identity Group
        id_group = QGroupBox("Device Identity")
        id_layout = QGridLayout(id_group)
        
        id_layout.addWidget(QLabel("Node Address:"), 0, 0)
        self.addr_val = QLabel("0x00")
        id_layout.addWidget(self.addr_val, 0, 1)
        
        id_layout.addWidget(QLabel("Device Type:"), 1, 0)
        self.type_val = QLabel("Unknown")
        id_layout.addWidget(self.type_val, 1, 1)
        
        id_layout.addWidget(QLabel("Firmware:"), 2, 0)
        self.fw_val = QLabel("v0.0")
        id_layout.addWidget(self.fw_val, 2, 1)
        
        id_layout.addWidget(QLabel("Unique UID:"), 3, 0)
        self.uid_val = QLineEdit("00:00:00:00:00:00:00:00:00:00:00:00")
        self.uid_val.setReadOnly(True)
        id_layout.addWidget(self.uid_val, 3, 1)
        
        layout.addWidget(id_group)
        
        # 2. Service Commands Group
        srv_group = QGroupBox("Universal Service Commands")
        srv_layout = QVBoxLayout(srv_group)
        
        self.reboot_btn = QPushButton("Reboot Device (0xDEAD)")
        self.flash_btn = QPushButton("Commit to Flash")
        self.reset_btn = QPushButton("Factory Reset (0xFACE)")
        
        # Стилизация опасных кнопок
        self.reboot_btn.setStyleSheet("color: #ffaa00; font-weight: bold;")
        self.reset_btn.setStyleSheet("color: #ff5500; font-weight: bold;")
        
        srv_layout.addWidget(self.reboot_btn)
        srv_layout.addWidget(self.flash_btn)
        srv_layout.addWidget(self.reset_btn)
        
        layout.addWidget(srv_group)
        layout.addStretch() # Прижать всё вверх

    def update_info(self, info):
        self.addr_val.setText(f"0x{info.get('addr', 0):02X}")
        self.type_val.setText(f"0x{info.get('type_id', 0):02X}")
        self.fw_val.setText(info.get('fw_version', "Unknown"))
        if 'uid' in info:
            self.uid_val.setText(info['uid'])
