import asyncio
import time
from domain.common_services import SERVICES
from application.uart_diagnostics_service import UartDiagnosticsService
from domain.can_status import metric_name
from domain.executor_profiles import EXECUTOR_PROFILES
from domain.uart_diagnostics import UART_PROFILES
from domain.timing import POLL_PERIOD_MS
from views.executor_log import ExecutorLog, format_service_result
from views.sensor_configuration import SensorConfiguration
from application.thermo_poll_schedule import (
    ThermoPollSchedule, THERMO_POLL_PERIOD_MS, MONITOR_TICK_MS,
)
from PySide6.QtCore import Qt, Signal, QTimer
from PySide6.QtWidgets import (
    QCheckBox,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QPlainTextEdit,
    QPushButton,
    QSlider,
    QSpinBox,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
    QComboBox,
    QDialog,
    QTextEdit,
    QTabWidget,
    QLineEdit,
    QScrollArea,
)

from domain.dds240_decoder import CAN_ADDR_CONDUCTOR
from domain.photometer import (
    CMD_PHOTOMETER_SCAN,
    CMD_PHOTOMETER_SCAN_CHANNELS,
    CMD_SRV_PHOTOMETER_SET_GAIN,
    PHOTOMETER_WAVELENGTHS_NM,
)
from domain.thermo import serial_to_rom, validate_rom
from domain.sensor import GET_MASK, SET_MASK, SEARCH, READ_STATE, valid_installed_mask
from domain.motion import MOTION_COMMANDS, ROTATE, HOME, CONTINUOUS, STOP, motion_request


COMMANDS_BY_DEVICE_TYPE = {
    0x01: [  # Step Motors
        ("Переместить (0x0101)", 0x0101, True, True, "Steps and separate speed; direction selected below"),
        ("К программному нулю (0x0102)", 0x0102, True, True, "Absolute software coordinate0; no sensor homing"),
        ("Непрерывно (0x0103)", 0x0103, True, True, "STEP/s, multiple of100; uses current axis direction"),
        ("Stop (0x0104)", 0x0104, True, False, ""),
    ],
    0x02: [  # Thermo
        ("Scan 1-Wire (0xF101)", 0xF101, False, False, ""),
        ("Get Phys ID (0xF102)", 0xF102, True, False, "Physical index after F101"),
        ("Read Map (0xF104)", 0xF104, True, False, "Channel"),
        ("Get All Temp (0x9010)", 0x9010, False, False, ""),
        ("Get Temp (0x9011)", 0x9011, True, False, "Channel"),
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
        ("Scan channels (0x0404)", 0x0404, False, False,
         "Batch read of channels 1..7 at the current optical position"),
        ("Set gain (0xF401)", 0xF401, True, True,
         "Service plane: channel 1..7; wiper code 0..255; RAM only"),
    ],
    0x05: [  # Scanner
        ("Scan Request (0x0601)", 0x0601, False, True, "Timeout (sec; 0 = 4 s)"),
        ("Get Last Data (0x0602)", 0x0602, False, False, ""),
        ("Версия сканера / сырой RX (0x0603)", 0x0603, False, False, ""),
        ("Один короткий бип / сырой RX (0x0604)", 0x0604, False, False, ""),
    ],
    0x06: [  # LLD: read-only status and explicit control in the Conductor panel.
        ("Get LLD Status (0x0701)", 0x0701, False, False, "Read frequencies, baseline and state"),
        ("Arm LLD (0x0702)", 0x0702, False, False, "Starts measurement and resets baseline"),
        ("Disarm LLD (0x0703)", 0x0703, False, False, "Stops monitoring"),
    ],
    0x07: [  # Heater/Cooler: ecosystem §3.2.6, zero-based channels.
        ("Set Power (0x0801)", 0x0801, True, True, "Peltier duty 0..100%"),
        ("Enable (0x0802)", 0x0802, True, False, ""),
        ("Disable (0x0803)", 0x0803, True, False, ""),
        ("Get Channel Status (0x0810)", 0x0810, True, False, ""),
        ("SAFE OFF — all channels (0x08FF)", 0x08FF, False, False, ""),
        ("Self-test (0x0804, not implemented)", 0x0804, True, False, ""),
    ],
    0x08: [  # Sensor: currently dispenser START only; common services below.
        ("Read Installed Mask (0x9022)", GET_MASK, False, False, "Read RAM configuration, not GPIO levels"),
        ("Set Installed Mask (0x9023)", SET_MASK, False, True, "Parameter: channel mask in decimal; pairs 2/3 and 5/6 must be whole"),
        ("Search Dispenser START (0x9024)", SEARCH, False, False, "Resource=0, START=0, position=0; observe ready/detection DATA"),
        ("Read Fresh Dispenser State (0x9025)", READ_STATE, False, False, "Fresh GPIO read; resource=0, START=0, position=0"),
    ],
}

SERVICE_COMMANDS = [
    ("Get Device Info (0xF001)", 0xF001, False, False, ""),
    ("Get Status (0xF007)", 0xF007, False, False, ""),
    ("Reboot (0xF002)", 0xF002, False, False, ""),
    ("Commit to Flash (0xF003)", 0xF003, False, False, ""),
    ("Get UID (0xF004)", 0xF004, False, False, ""),
    ("Set Node ID (0xF005)", 0xF005, False, True, "New ID (e.g. 49 for 0x31)"),
    ("Factory Reset (0xF006)", 0xF006, False, False, ""),
]

# Common service commands go through the regular sender for every device type;
# the thermo exchange gate is only for temperature and channel-map commands.
SERVICE_COMMAND_CODES = {entry[1] for entry in SERVICE_COMMANDS}

SECURITY_KEYS = {
    0xF002: 0x55AA,  # REBOOT
    0xF006: 0xDEAD,  # FACTORY_RESET
}

# Conductor-side photometer scan cadence for the Control Panel Auto-poll.
PHOTOMETER_SCAN_PERIOD_MS = 500


def request_service_key(parent, command):
    """The common protected-command prompt; cancellation sends no command."""
    from PySide6.QtWidgets import QInputDialog
    key_default = SECURITY_KEYS[command]
    key, ok = QInputDialog.getInt(
        parent,
        "Protected Command",
        f"Enter security key for command 0x{command:04X} "
        f"(0x{key_default:04X} = {key_default}):",
        0, 0, 65535,
    )
    return key if ok else None


class DeviceControlPanelDialog(QDialog):
    def __init__(self, node_id, info, parent_view):
        super().__init__(parent_view)
        self.node_id = node_id
        self.info = info
        self.parent_view = parent_view
        self._executor_log = ExecutorLog(node_id, device_type=info.get("type_id"),
                                         channels=info.get("channels"))
        
        self.setWindowTitle(f"Control Panel: Node 0x{node_id:02X} ({info.get('role', 'Unknown')})")
        self.setMinimumWidth(400)
        self._thermo_busy = False
        self._poll_clock_ms = lambda: int(time.monotonic() * 1000)
        self._thermo_schedule = ThermoPollSchedule(self._poll_clock_ms())
        self._thermo_poll_inflight = False
        self._thermo_waiter = None
        self._thermo_waiter_key = None
        self._thermo_requested_param = 0
        self._map_task = None
        self._closed = False
        self._detect_task = None
        self._last_scan_count = 0
        self._last_detect_rom = None
        self._detect_roms: list[str] = []
        self._reset_identity_pending = False
        self._reset_expected_uid = None
        self._uart_diagnostics = UartDiagnosticsService(
            self.parent_view.emulator_command_requested.emit, self._show_uart_diagnostics)
        self._photometer_poll_checks = {}
        self._photometer_poll_command = None
        self.photometer_poll_timer = QTimer(self)
        self.photometer_poll_timer.setInterval(PHOTOMETER_SCAN_PERIOD_MS)
        self.photometer_poll_timer.timeout.connect(self._emit_photometer_poll)
        self._build_ui()
        self.parent_view.device_log_received.connect(self._on_device_log)
        self.parent_view.command_result_received.connect(self._on_command_result)
        self.parent_view.diagnostic_exchange_completed.connect(self._on_diagnostic_exchange)
        if info.get("type_id") == 0x02:
            self.parent_view.thermo_exchange_completed.connect(self._on_thermo_exchange)

    def _on_command_result(self, node_id, message):
        if node_id == self.node_id:
            self._append_log(message)
        
    def _on_device_log(self, node_id, decoded):
        if node_id != self.node_id:
            return

        self._executor_log.node = self.node_id
        text = self._executor_log.format(decoded)
        if text is not None:
            self.console.append(text)
            service = self._executor_log.service
            if (decoded.frame_type == "NACK" and service is not None
                    and decoded.command_code == service.command
                    and service.terminal and service.error_code is not None):
                # Use the common validated response, never infer rejection from
                # log text or from a failed transport. Keep it visible across polls.
                reason = ("Ключ не принят" if service.error_code == 0x0004
                          else "Команда отклонена платой")
                self.service_rejection_label.setText(
                    f"Последний отказ: {reason}. Команда 0x{service.command:04X}, "
                    f"NACK 0x{service.error_code:04X}.\n{service.message}")
                self.service_rejection.show()

    def begin_reset_feedback(self, command):
        """DONE accepts reset; rediscovery separately confirms identity availability."""
        self.invalidate_tmc_diagnostics()
        self._reset_identity_pending = True
        self._reset_expected_uid = self.info.get("uid")
        action = "Перезагрузка" if command == 0xF002 else "Заводской сброс"
        self.reset_feedback_label.setText(
            f"{action}: получен DONE 0x{command:04X}.\n"
            "Плата должна перезапуститься. Доступность после команды ещё не подтверждена.\n"
            "Выполните повторный Scan для проверки NodeID и UID.")
        self.reset_feedback.setStyleSheet(
            "background-color: #fff4d6; color: #704700; border: 1px solid #b57a00;")
        self.reset_feedback.show()

    def update_reset_feedback(self, nodes):
        """Return a freshly discovered matching identity; never infer it from NodeID."""
        if not self._reset_identity_pending:
            return None
        if not self._reset_expected_uid:
            if self.node_id in nodes:
                self.reset_feedback_label.setText(
                    "Узел снова обнаружен, но UID до reset неизвестен.\n"
                    "Соответствие прежней плате не подтверждено.")
            return None
        matches = [(node, info) for node, info in nodes.items()
                   if info.get("uid") == self._reset_expected_uid
                   and info.get("type_id") == self.info.get("type_id")]
        if len(matches) != 1:
            return None
        node, info = matches[0]
        self._reset_identity_pending = False
        self.reset_feedback_label.setText(
            f"Плата снова обнаружена: NodeID 0x{node:02X}, UID совпадает.\n"
            "Доступность подтверждена ответом идентификации после команды reset.")
        self.reset_feedback.setStyleSheet(
            "background-color: #e8f5ee; color: #155c36; border: 1px solid #27804d;")
        return node, info

    def _build_ui(self):
        layout = QVBoxLayout(self)
        
        header = QLabel(
            f"<b>Device Type:</b> {_hex_u8_or_text(self.info.get('type_id'), 'Unknown')} | "
            f"<b>FW:</b> {self.info.get('fw_version')} | "
            f"<b>Channels:</b> {self.info.get('channels')}"
        )
        layout.addWidget(header)

        self.service_rejection = QWidget()
        self.service_rejection.setStyleSheet(
            "background-color: #fff0f0; color: #8b1111; "
            "border: 1px solid #c13a3a; border-radius: 4px;")
        rejection_layout = QHBoxLayout(self.service_rejection)
        self.service_rejection_label = QLabel()
        self.service_rejection_label.setTextFormat(Qt.PlainText)
        self.service_rejection_label.setWordWrap(True)
        self.service_rejection_label.setStyleSheet("border: none; font-weight: bold;")
        rejection_layout.addWidget(self.service_rejection_label, 1)
        dismiss_rejection = QPushButton("Скрыть")
        dismiss_rejection.clicked.connect(self.service_rejection.hide)
        rejection_layout.addWidget(dismiss_rejection)
        self.service_rejection.hide()
        layout.addWidget(self.service_rejection)

        self.reset_feedback = QWidget()
        reset_layout = QHBoxLayout(self.reset_feedback)
        self.reset_feedback_label = QLabel()
        self.reset_feedback_label.setTextFormat(Qt.PlainText)
        self.reset_feedback_label.setWordWrap(True)
        reset_layout.addWidget(self.reset_feedback_label, 1)
        self.reset_scan_button = QPushButton("Повторный Scan")
        self.reset_scan_button.clicked.connect(self.parent_view.system_scan_requested.emit)
        reset_layout.addWidget(self.reset_scan_button)
        self.reset_feedback.hide()
        layout.addWidget(self.reset_feedback)
        
        main_hlayout = QHBoxLayout()
        
        # Left side: Commands
        left_layout = QVBoxLayout()
        commands_group = QGroupBox("Commands")
        cmds_vlayout = QVBoxLayout(commands_group)
        
        # Right side: Configuration
        right_layout = QVBoxLayout()
        config_group = QGroupBox("Configuration")
        config_vlayout = QVBoxLayout(config_group)
        
        heater = self.info.get("type_id") == 0x07
        sensor = self.info.get("type_id") == 0x08
        last_ch, last_param = self.parent_view._last_params_global.get(
            self.node_id, (0, 5000 if self.info.get("type_id") == 3 else 0))
        
        motion = self.info.get("type_id") == 1
        config_vlayout.addWidget(QLabel("Выход по таблице прошивки:" if motion else "Channel:"))
        self.ch_spin = QSpinBox(config_group)
        profile = EXECUTOR_PROFILES.get(self.info.get("type_id"))
        max_ch = 0 if sensor else profile.channels - 1 if profile else 0
        self.ch_spin.setRange(0, max_ch)
        self.ch_spin.setValue(last_ch)
        if motion:
            self.motion_output = QComboBox()
            for motor_id in range(8):
                self.motion_output.addItem(f"Выход {motor_id + 1} — motor_id {motor_id}", motor_id)
            self.motion_output.setToolTip("Номер выхода в таблице прошивки. Соответствие маркировке разъёмов платы требует сверки.")
            self.motion_output.setCurrentIndex(self.ch_spin.value())
            self.motion_output.currentIndexChanged.connect(self.ch_spin.setValue)
            self.ch_spin.valueChanged.connect(self.motion_output.setCurrentIndex)
            config_vlayout.addWidget(self.motion_output)
            self.ch_spin.hide()
        else:
            config_vlayout.addWidget(self.ch_spin)
        
        config_vlayout.addWidget(QLabel("Новый NodeID для F005:" if motion else "Parameter:"))
        self.param_spin = QSpinBox()
        self.param_spin.setRange(0, 1000000)
        self.param_spin.setSingleStep(500)
        self.param_spin.setValue(last_param)
        if self.info.get("type_id") == 5:
            self.param_spin.setRange(0, 65535)
            self.param_spin.setSingleStep(1)
            if self.node_id not in self.parent_view._last_params_global:
                self.param_spin.setValue(4)
        config_vlayout.addWidget(self.param_spin)
        if self.info.get("type_id") == 0x04:
            self.ch_spin.valueChanged.connect(self._on_photometer_channel_changed)
        if motion:
            self.param_spin.setSingleStep(1)
            self.motion_steps = QSpinBox()
            self.motion_steps.setRange(0, 0x7FFFFFFF)
            self.motion_steps.setValue(100)
            self.motion_direction = QComboBox()
            self.motion_direction.addItem("Положительное (+шаги)", 1)
            self.motion_direction.addItem("Обратное (−шаги)", -1)
            self.motion_rotate_speed = QSpinBox()
            self.motion_rotate_speed.setRange(4, 1020)
            self.motion_rotate_speed.setSingleStep(4)
            self.motion_rotate_speed.setValue(200)
            self.motion_home_speed = QSpinBox()
            self.motion_home_speed.setRange(1, 20000)
            self.motion_home_speed.setValue(200)
            self.motion_continuous_speed = QSpinBox()
            self.motion_continuous_speed.setRange(100, 20000)
            self.motion_continuous_speed.setSingleStep(100)
            self.motion_continuous_speed.setValue(200)
            for label, widget in (
                    ("ROTATE: число импульсов STEP", self.motion_steps),
                    ("ROTATE: направление", self.motion_direction),
                    ("ROTATE: скорость STEP/с (кратно 4)", self.motion_rotate_speed),
                    ("Программный ноль: скорость STEP/с", self.motion_home_speed),
                    ("Непрерывно: скорость STEP/с (кратно 100)", self.motion_continuous_speed)):
                config_vlayout.addWidget(QLabel(label))
                config_vlayout.addWidget(widget)
            help_text = QLabel(
                "Направление выбирается для ROTATE. Непрерывное вращение использует текущее направление оси.\n"
                "Программный ноль — координата 0 в памяти, без поиска датчика.\n"
                "ACK — приём. DONE для ROTATE — окончание, для непрерывного вращения — запуск режима.\n"
                "Контролируйте CAN и STOP.")
            help_text.setWordWrap(True)
            config_vlayout.addWidget(help_text)
            self.tmc_diagnostics_button = QPushButton("Прочитать диагностику TMC / UART")
            self.uart_diagnostics_button = self.tmc_diagnostics_button
            self.uart_diagnostics_button.clicked.connect(self._read_uart_diagnostics)
            config_vlayout.addWidget(self.tmc_diagnostics_button)
            self.tmc_diagnostics_label = QLabel("Диагностика TMC ещё не запрашивалась.")
            self.tmc_diagnostics_label.setWordWrap(True)
            self.tmc_diagnostics_label.setTextFormat(Qt.PlainText)
            self.tmc_diagnostics_label.setTextInteractionFlags(Qt.TextSelectableByMouse)
            config_vlayout.addWidget(self.tmc_diagnostics_label)
        if sensor:
            self.ch_spin.setEnabled(False)
            self.ch_spin.setToolTip("Current position commands address dispenser resource 0, START/0.")
            self.param_spin.setRange(0, 0xFFFFF)
            self.param_spin.setSingleStep(1)
            sensor_help = QLabel(
                "Комплектация выбирается в списке оборудования ниже.\n"
                "Parameter: new NodeID (F005), decimal.\n"
                "GET mask, SEARCH, READ and F007 have no numeric parameter.\n"
                "SEARCH / READ: dispenser START only; GPIO 00 means found.\n"
                "Move the test strip manually; no Motion commands are sent.")
            sensor_help.setWordWrap(True)
            config_vlayout.addWidget(sensor_help)
            config_vlayout.addWidget(QLabel("Search capture window:"))
            self.sensor_capture_seconds = QSpinBox()
            self.sensor_capture_seconds.setRange(1, 300)
            self.sensor_capture_seconds.setValue(30)
            self.sensor_capture_seconds.setSuffix(" s")
            self.sensor_capture_seconds.setToolTip("Host capture window; expiry does not cancel MCU search.")
            config_vlayout.addWidget(self.sensor_capture_seconds)
        if heater:
            config_vlayout.addWidget(QLabel(
                "0: Sample disk SSR\n1/2: Reagent Peltier\n3: Scanner glass SSR\n"
                "Set Power: 0..100%, Peltier only.\n"
                "Read Get Channel Status after each change.\n"
                "Feedback is shunt voltage, not temperature."
            ))
            self.param_spin.setSingleStep(1)
        
        config_vlayout.addStretch()
        if sensor:
            self.sensor_configuration = SensorConfiguration()
            self.sensor_configuration.command_requested.connect(self._send_sensor_configuration)
            right_layout.addWidget(self.sensor_configuration)
        right_layout.addWidget(config_group)

        if self.info.get("type_id") == 0x04:
            right_layout.addWidget(self._build_photometer_mixer_group())

        if self.info.get("type_id") == 0x02:
            right_layout.addWidget(self._build_thermo_map_group())
            right_layout.addWidget(self._build_thermo_poll_group())
        right_layout.addStretch()
        
        type_id = self.info.get("type_id")
        cmd_list = COMMANDS_BY_DEVICE_TYPE.get(type_id, [])
        
        if not cmd_list:
            cmds_vlayout.addWidget(QLabel("No commands for this device."))
        else:
            for label_text, cmd_code, needs_ch, needs_param, placeholder in cmd_list:
                if sensor and cmd_code in (GET_MASK, SET_MASK):
                    continue
                btn = QPushButton(label_text)
                btn.setToolTip(placeholder)
                if heater and cmd_code == 0x0801:
                    btn.setEnabled(self.ch_spin.value() in (1, 2))
                    self.ch_spin.valueChanged.connect(
                        lambda ch, button=btn: button.setEnabled(ch in (1, 2)))
                if heater and cmd_code == 0x0804:
                    btn.setToolTip("Current firmware returns NACK UNKNOWN_CMD; protocol test only.")
                if type_id == 1 and cmd_code == 0x0102:
                    btn.setToolTip("Current firmware returns NACK INVALID_PARAM; protocol test only.")
                    btn.setEnabled(False)
                btn.clicked.connect(self._make_sender(cmd_code, needs_ch, needs_param))
                if type_id == 0x04 and cmd_code in (
                        CMD_PHOTOMETER_SCAN, CMD_PHOTOMETER_SCAN_CHANNELS):
                    # Conductor Action panel: every photometer scan button keeps
                    # its single-shot behaviour and gains an off-by-default
                    # Auto-poll sibling, like Get Status (F007).
                    row_layout = QHBoxLayout()
                    row_layout.addWidget(btn)
                    poll_check = QCheckBox("Auto-poll")
                    if cmd_code == CMD_PHOTOMETER_SCAN:
                        poll_check.setToolTip(
                            f"Repeat SCAN (0x0401) for the selected channel every "
                            f"{PHOTOMETER_SCAN_PERIOD_MS} ms; off by default")
                    else:
                        poll_check.setToolTip(
                            f"Repeat SCAN_CHANNELS (0x0404) every "
                            f"{PHOTOMETER_SCAN_PERIOD_MS} ms; off by default")
                    poll_check.toggled.connect(
                        lambda checked, command=cmd_code:
                        self._on_photometer_poll_toggled(command, checked))
                    row_layout.addWidget(poll_check)
                    cmds_vlayout.addLayout(row_layout)
                    self._photometer_poll_checks[cmd_code] = poll_check
                else:
                    cmds_vlayout.addWidget(btn)
                
        cmds_vlayout.addStretch()
        left_layout.addWidget(commands_group)
        
        service_group = QGroupBox("Service Commands")
        service_vlayout = QVBoxLayout(service_group)
        for label_text, cmd_code, needs_ch, needs_param, placeholder in SERVICE_COMMANDS:
            btn = QPushButton(label_text)
            profile = EXECUTOR_PROFILES.get(type_id)
            if cmd_code == 0xF005 and profile is not None:
                placeholder = (f"New Node ID: {profile.address_base}–{profile.address_last} "
                               f"(0x{profile.address_base:02X}–0x{profile.address_last:02X}). Enter a decimal value.")
            btn.setToolTip(placeholder)
            btn.clicked.connect(self._make_sender(cmd_code, needs_ch, needs_param))
            
            if cmd_code == 0xF007:
                row_layout = QHBoxLayout()
                row_layout.addWidget(btn)
                self.poll_checkbox = QCheckBox("Auto-poll (10 s)" if type_id == 0x02 else "Auto-poll")
                self.poll_checkbox.toggled.connect(self._on_poll_toggled)
                row_layout.addWidget(self.poll_checkbox)
                service_vlayout.addLayout(row_layout)
            else:
                service_vlayout.addWidget(btn)
        # All UART profiles use the same application workflow and the existing log.
        # Motion retains its existing control; other profiles need no extra panel.
        if type_id in UART_PROFILES and not hasattr(self, "uart_diagnostics_button"):
            self.uart_diagnostics_button = QPushButton("Диагностика UART (RX/TX)")
            self.uart_diagnostics_button.setToolTip(
                "Прочитать сохранённые RX/TX-байты и ошибки UART. Результат — в Device Log. "
                "Чтение не запускает сканирование.")
            self.uart_diagnostics_button.clicked.connect(self._read_uart_diagnostics)
            service_vlayout.addWidget(self.uart_diagnostics_button)
        left_layout.addWidget(service_group)
        
        main_hlayout.addLayout(left_layout)
        main_hlayout.addLayout(right_layout)
        if sensor or motion:
            content = QWidget()
            content.setLayout(main_hlayout)
            scroll = QScrollArea()
            scroll.setWidgetResizable(True)
            scroll.setWidget(content)
            scroll.setMinimumHeight(420)
            layout.addWidget(scroll, 1)
            self.resize(850, 780)
        else:
            layout.addLayout(main_hlayout)
        
        self.console = QTextEdit()
        self.console.setReadOnly(True)
        self.console.setMinimumHeight(120)
        if sensor or motion:
            self.console.setMaximumHeight(160)
        self.console.setStyleSheet("font-family: monospace; font-size: 11px;")
        layout.addWidget(QLabel("Device Log (Responses):"))
        layout.addWidget(self.console)
        
        close_btn = QPushButton("Close")
        close_btn.clicked.connect(self.accept)
        layout.addWidget(close_btn, alignment=Qt.AlignRight)
        
        self.poll_timer = QTimer(self)
        self.poll_timer.setInterval(POLL_PERIOD_MS)
        self.poll_timer.timeout.connect(self._make_sender(0xF007, False, False))
        if type_id == 0x02:
            self._on_thermo_mode_changed(False)
        if getattr(self.parent_view, "health_poll_check", None) is not None and self.parent_view.health_poll_check.isChecked():
            self.poll_checkbox.setEnabled(False)

    def _send_sensor_configuration(self, command, mask):
        if command == SET_MASK:
            self.param_spin.setValue(mask)
        if command in (GET_MASK, SET_MASK):
            self.sensor_configuration.set_confirmed_mask(None)
        self._make_sender(command, False, command == SET_MASK)()

    def _on_poll_toggled(self, checked):
        monitor = getattr(self.parent_view, "health_poll_check", None)
        if checked and monitor is not None and monitor.isChecked():
            self.poll_checkbox.setChecked(False)
            return
        if self.info.get("type_id") == 0x02 and not self.thermo_bench_mode.isChecked():
            self.poll_checkbox.setChecked(False)
            self.poll_timer.stop()
            return
        if checked:
            self.poll_timer.start()
        else:
            self.poll_timer.stop()

    def accept(self):
        self._stop_thermo_work()
        self.poll_timer.stop()
        self._stop_photometer_poll()
        super().accept()

    def closeEvent(self, event):
        self._stop_thermo_work()
        self.poll_timer.stop()
        self._stop_photometer_poll()
        super().closeEvent(event)

    def reject(self):
        self._stop_thermo_work()
        self.poll_timer.stop()
        self._stop_photometer_poll()
        super().reject()

    def _append_log(self, text: str):
        import time
        t = time.strftime("%H:%M:%S")
        self.console.append(f"[{t}] {text}")

    # ------------------------------------------------------------------
    # Photometer Auto-poll (Action panel)
    #
    # The Conductor emulator owns all photometer commands: 0x0401 scans one
    # channel selected in Configuration, 0x0404 scans channels 1..7. Each
    # button keeps its single send; its Auto-poll checkbox repeats the same
    # command every 500 ms (off by default). Only one of the two may poll.
    # ------------------------------------------------------------------
    def _on_photometer_poll_toggled(self, command: int, checked: bool) -> None:
        checkbox = self._photometer_poll_checks.get(command)
        if checkbox is None:
            return
        if checked:
            for other_command, other_checkbox in self._photometer_poll_checks.items():
                if other_command != command and other_checkbox.isChecked():
                    other_checkbox.blockSignals(True)
                    other_checkbox.setChecked(False)
                    other_checkbox.blockSignals(False)
            self._photometer_poll_command = command
            self.photometer_poll_timer.start()
            self._emit_photometer_poll()
            return
        if self._photometer_poll_command == command:
            self._stop_photometer_poll()

    def _stop_photometer_poll(self) -> None:
        self.photometer_poll_timer.stop()
        self._photometer_poll_command = None
        for checkbox in self._photometer_poll_checks.values():
            if checkbox.isChecked():
                checkbox.blockSignals(True)
                checkbox.setChecked(False)
                checkbox.blockSignals(False)

    def _emit_photometer_poll(self) -> None:
        command = self._photometer_poll_command
        if command is None:
            return
        self._make_sender(
            command, command == CMD_PHOTOMETER_SCAN, False)()

    def _on_photometer_channel_changed(self, _value) -> None:
        # Switching the channel while SCAN (0x0401) Auto-poll is active sends
        # the new wavelength immediately instead of waiting for the next tick.
        if (self._photometer_poll_command == CMD_PHOTOMETER_SCAN
                and self.photometer_poll_timer.isActive()):
            self._emit_photometer_poll()

    # ------------------------------------------------------------------
    # Photometer mixer (service plane, 0xF401)
    #
    # The wiper of each MCP41100 is a device setpoint, not a Conductor
    # recipe step. On the bench the Conductor is emulated by this panel, so
    # the sliders talk to the executor directly through 0xF401: one channel
    # per write, RAM only. A reset returns every channel to 0x80, and each
    # write invalidates that channel calibration in the executor.
    # ------------------------------------------------------------------
    PHOTOMETER_MIXER_DEFAULT = 0x80

    def _build_photometer_mixer_group(self) -> QGroupBox:
        """Build the 7-channel MCP41100 wiper mixer for the Photometer node."""
        group = QGroupBox("Photometer mixer — MCP41100 wiper (0xF401)")
        layout = QGridLayout(group)
        layout.addWidget(QLabel("CH"), 0, 0)
        layout.addWidget(QLabel("nm"), 0, 1)
        layout.addWidget(QLabel("Wiper 0..255"), 0, 2, 1, 2)
        layout.addWidget(QLabel("Value"), 0, 4)

        self._photometer_gain_widgets = {}
        for row, channel in enumerate(range(1, len(PHOTOMETER_WAVELENGTHS_NM)), start=1):
            slider = QSlider(Qt.Horizontal)
            slider.setRange(0, 255)
            slider.setValue(self.PHOTOMETER_MIXER_DEFAULT)
            spin = QSpinBox()
            spin.setRange(0, 255)
            spin.setValue(self.PHOTOMETER_MIXER_DEFAULT)
            # Two-way binding without feedback loops: each widget blocks the
            # other one while it copies the value.
            slider.valueChanged.connect(spin.setValue)
            spin.valueChanged.connect(slider.setValue)
            # Send only when the user finishes the gesture: dragging a slider
            # would otherwise flood CAN with intermediate wiper writes.
            slider.sliderReleased.connect(
                lambda ch=channel: self._send_photometer_gain(ch))
            spin.editingFinished.connect(
                lambda ch=channel: self._send_photometer_gain(ch))
            layout.addWidget(QLabel(str(channel)), row, 0)
            layout.addWidget(QLabel(str(PHOTOMETER_WAVELENGTHS_NM[channel])), row, 1)
            layout.addWidget(slider, row, 2, 1, 2)
            layout.addWidget(spin, row, 4)
            self._photometer_gain_widgets[channel] = (slider, spin)

        channel_count = len(PHOTOMETER_WAVELENGTHS_NM)
        button_row = channel_count
        self.photometer_apply_all_button = QPushButton("Apply all")
        self.photometer_apply_all_button.setToolTip(
            "Send every channel's current wiper value (0xF401), one write per channel.")
        self.photometer_apply_all_button.clicked.connect(
            self._send_photometer_gain_all)
        self.photometer_reset_button = QPushButton("Reset 0x80")
        self.photometer_reset_button.setToolTip(
            "Set every channel back to the power-on wiper 0x80.")
        self.photometer_reset_button.clicked.connect(self._reset_photometer_gain)
        button_layout = QHBoxLayout()
        button_layout.addWidget(self.photometer_apply_all_button)
        button_layout.addWidget(self.photometer_reset_button)
        layout.addLayout(button_layout, button_row, 0, 1, 5)

        hint = QLabel(
            "Service plane, not a recipe: the Conductor never sends 0xF401. "
            "340 nm has no photodiode and is skipped. RAM only — reset returns 0x80. "
            "Writing a wiper invalidates that channel calibration.")
        hint.setWordWrap(True)
        layout.addWidget(hint, button_row + 1, 0, 1, 5)
        return group

    def _send_photometer_gain(self, channel: int) -> None:
        """Send one wiper write for `channel` through the normal command path."""
        _slider, spin = self._photometer_gain_widgets[channel]
        value = spin.value()
        self._append_log(
            f"REQUEST cmd=0x{CMD_SRV_PHOTOMETER_SET_GAIN:04X} ch={channel} "
            f"wiper={value} (0x{value:02X})")
        self.parent_view.record_command(self.node_id, CMD_SRV_PHOTOMETER_SET_GAIN)
        self.parent_view.emulator_command_requested.emit(
            self.node_id, CMD_SRV_PHOTOMETER_SET_GAIN, channel, value)

    def _send_photometer_gain_all(self) -> None:
        """Send one wiper write per channel, sequentially, with the current values."""
        gains = {
            channel: spin.value()
            for channel, (_slider, spin) in self._photometer_gain_widgets.items()
        }
        self.parent_view.record_command(self.node_id, CMD_SRV_PHOTOMETER_SET_GAIN)
        self.parent_view.photometer_mixer_requested.emit(self.node_id, gains)

    def _reset_photometer_gain(self) -> None:
        """Restore the power-on wiper 0x80 on every channel and apply it."""
        for slider, spin in self._photometer_gain_widgets.values():
            for widget in (slider, spin):
                widget.blockSignals(True)
                widget.setValue(self.PHOTOMETER_MIXER_DEFAULT)
                widget.blockSignals(False)
        self._send_photometer_gain_all()

    def _build_thermo_poll_group(self):
        group = QGroupBox("Thermo polling — STM32H723 Conductor cadence")
        layout = QVBoxLayout(group)
        self.thermo_bench_mode = QCheckBox("Bench override (not Conductor behaviour)")
        self.thermo_bench_mode.toggled.connect(self._on_thermo_mode_changed)
        self.temp_poll_checkbox = QCheckBox("Poll GET_ALL temperatures")
        self.temp_poll_interval = QSpinBox()
        self.temp_poll_interval.setRange(20, 10000)
        self.temp_poll_interval.setValue(THERMO_POLL_PERIOD_MS)
        self.temp_poll_interval.setSuffix(" ms")
        self.expected_dds = QCheckBox("DDS-240 profile: expect channels 0–3")
        self.expected_dds.setChecked(True)
        self.thermo_summary = QLabel("No temperature reply yet")
        self.thermo_summary.setWordWrap(True)
        self.temp_poll_timer = QTimer(self)
        self.temp_poll_timer.timeout.connect(self._poll_temperatures)
        self.temp_poll_checkbox.toggled.connect(self._on_temperature_poll_toggled)
        self.temp_poll_interval.valueChanged.connect(self._on_temperature_period_changed)
        layout.addWidget(self.thermo_bench_mode)
        layout.addWidget(self.temp_poll_checkbox)
        layout.addWidget(self.temp_poll_interval)
        layout.addWidget(self.expected_dds)
        layout.addWidget(self.thermo_summary)
        layout.addWidget(QLabel("Conductor: 2000 ms after DONE; busy: retry every 100 ms.\n"
                               "F007 is manual; automatic F007 requires Bench override.\n"
                               "Polling stops on close.\n"
                               "Reply time is not the measurement timestamp."))
        return group

    def _on_thermo_mode_changed(self, bench):
        self.temp_poll_checkbox.setChecked(False)
        self.poll_checkbox.setChecked(False)
        self.temp_poll_interval.setEnabled(bench)
        self.thermo_bench_mode.setEnabled(not self._thermo_busy)
        if not bench:
            self.temp_poll_interval.setValue(THERMO_POLL_PERIOD_MS)
        monitor = getattr(self.parent_view, "health_poll_check", None)
        self.poll_checkbox.setEnabled(bench and not (monitor is not None and monitor.isChecked()))
        self.poll_checkbox.setText("Bench F007 (10 s)")

    def _on_temperature_period_changed(self, period_ms):
        self._thermo_schedule.period_ms = period_ms
        if self.temp_poll_timer.isActive() and self.thermo_bench_mode.isChecked():
            self.temp_poll_timer.setInterval(min(period_ms, MONITOR_TICK_MS))

    def _on_temperature_poll_toggled(self, enabled):
        if enabled and not self._closed:
            self._thermo_schedule.last_cycle_ms = self._poll_clock_ms()
            self.temp_poll_timer.start(min(self.temp_poll_interval.value(), MONITOR_TICK_MS))
        else:
            self.temp_poll_timer.stop()

    def _poll_temperatures(self):
        if self._closed or not self.temp_poll_checkbox.isChecked():
            return
        blocked = self._thermo_busy or self._thermo_workflow_active()
        gate = getattr(self.parent_view, "thermo_poll_allowed", None)
        if gate is not None:
            blocked = blocked or not gate(self.node_id)
        if self._thermo_schedule.start_if_due(self._poll_clock_ms(), blocked):
            self._thermo_poll_inflight = True
            if not self._send_thermo(0x9010, 0, 0):
                self._thermo_schedule.finish(self._poll_clock_ms(), False)
                self._thermo_poll_inflight = False

    def _thermo_workflow_active(self):
        return any(task is not None and not task.done()
                   for task in (self._detect_task, self._map_task))

    def _send_thermo(self, command, channel, param):
        if self._thermo_busy or self._closed:
            return False
        self._thermo_busy = True
        self.thermo_bench_mode.setEnabled(False)
        self._thermo_requested_param = param
        self._append_log(f"REQUEST cmd=0x{command:04X} ch={channel} param={param}")
        self.parent_view.record_command(self.node_id, command)
        self.parent_view.emulator_command_requested.emit(
            self.node_id, command, channel, param)
        return True

    def _on_thermo_exchange(self, node, command, channel, outcome):
        readdressed = (command == 0xF005 and outcome.ok
                       and node == getattr(self, "_node_before_readdress", None))
        if (node != self.node_id and not readdressed) or self._closed:
            return
        self._thermo_busy = False
        self.thermo_bench_mode.setEnabled(True)
        if self._thermo_poll_inflight and command == 0x9010:
            self._thermo_schedule.finish(self._poll_clock_ms(), outcome.ok)
            self._thermo_poll_inflight = False
        detail = outcome.message
        if outcome.serial is not None:
            full = serial_to_rom(outcome.serial).hex().upper()
            self._last_detect_rom = full
            self.rom_input.setText(full)
            detail += f" | ID={outcome.serial.hex().upper()} | ROM={full} (family/CRC reconstructed)"
        if outcome.scan_count is not None:
            self._last_scan_count = outcome.scan_count
            detail += f" | found={outcome.scan_count}"
        if outcome.ack_ms is not None:
            detail += f" | ACK {outcome.ack_ms:.1f} ms"
        if outcome.done_ms is not None:
            detail += f" | complete {outcome.done_ms:.1f} ms"
        if command in (0x9010, 0x9011):
            values = ", ".join(f"ch{ch}={value:.1f} C" for ch, value in outcome.temperatures.items())
            if command == 0x9010 and outcome.ok and self.expected_dds.isChecked():
                missing = sorted(set(range(4)) - outcome.temperatures.keys())
                detail += f" | missing required: {missing}" if missing else " | channels 0–3 present"
            detail += " | " + values if values else ""
            self.thermo_summary.setText(detail)
        if command in SERVICES:
            self._append_log(format_service_result(command, outcome))
        else:
            self._append_log(f"0x{command:04X} ch={channel}: {detail}")
        if self._thermo_waiter is not None and not self._thermo_waiter.done():
            if self._thermo_waiter_key == (command, channel):
                self._thermo_waiter.set_result(outcome)
        if outcome.ok and command in (0xF002, 0xF005, 0xF006):
            self.temp_poll_checkbox.setChecked(False)
            self.poll_checkbox.setChecked(False)
            if command == 0xF005:
                old_node = self.node_id
                self.node_id = self._thermo_requested_param
                self.info = dict(self.info, addr=self.node_id)
                if self.parent_view._active_dialogs.get(old_node) is self:
                    self.parent_view._active_dialogs.pop(old_node)
                    self.parent_view._active_dialogs[self.node_id] = self
                self.setWindowTitle(f"Control Panel: Node 0x{self.node_id:02X} (Thermo)")

    async def _await_thermo(self, command, channel, param):
        if self._thermo_busy:
            raise RuntimeError("Wait for the current exchange to complete")
        self._thermo_waiter = asyncio.get_running_loop().create_future()
        self._thermo_waiter_key = (command, channel)
        try:
            if not self._send_thermo(command, channel, param):
                raise RuntimeError("Command not sent")
            outcome = await self._thermo_waiter
            if not outcome.ok:
                raise RuntimeError(outcome.message)
            return outcome
        finally:
            self._thermo_waiter = None
            self._thermo_waiter_key = None

    async def _run_write_map(self, channel, rom):
        try:
            first = self._as_signed32(int.from_bytes(rom[:4], "little"))
            second = self._as_signed32(int.from_bytes(rom[4:], "little"))
            await self._await_thermo(0xF103, channel, first)
            await self._await_thermo(0xF105, channel, second)
            if rom != b"\xff" * 8:
                await self._await_thermo(0xF104, channel, 0)
            self._append_log("Map applied in RAM. Use Commit to Flash explicitly to save.")
        except Exception as exc:
            self._append_log(f"Write Map stopped: {exc}")

    def _stop_thermo_work(self):
        self._closed = True
        self._uart_diagnostics.invalidate()
        if hasattr(self, "temp_poll_timer"):
            self.temp_poll_timer.stop()
        for task in (self._detect_task, self._map_task):
            if task is not None and not task.done():
                task.cancel()

    def _build_thermo_map_group(self) -> QGroupBox:
        group = QGroupBox("1-Wire Mapping (F103+F105)")
        layout = QVBoxLayout(group)

        layout.addWidget(QLabel("ROM (8 bytes hex, e.g. 28102B1A47240B7F):"))
        self.rom_input = QLineEdit()
        self.rom_input.setPlaceholderText("28102B1A47240B7F")
        layout.addWidget(self.rom_input)

        buttons = QHBoxLayout()
        write_btn = QPushButton("Write Map")
        write_btn.clicked.connect(self._write_rom_map)
        clear_btn = QPushButton("Clear Channel")
        clear_btn.clicked.connect(lambda: self._write_rom_map(clear=True))
        buttons.addWidget(write_btn)
        buttons.addWidget(clear_btn)
        layout.addLayout(buttons)

        detect_btn = QPushButton("Detect All (F101 + F102)")
        detect_btn.clicked.connect(self._on_detect_all_clicked)
        self.detect_all_btn = detect_btn
        layout.addWidget(detect_btn)

        self.detected_list = QPlainTextEdit()
        self.detected_list.setReadOnly(True)
        self.detected_list.setPlaceholderText("Physical sensors: press Detect All")
        self.detected_list.setMaximumHeight(110)
        layout.addWidget(self.detected_list)
        return group

    def _on_detect_all_clicked(self):
        loop = asyncio.get_event_loop()
        if not loop.is_running():
            return
        if self._thermo_workflow_active() or self._thermo_busy:
            self._append_log("Wait for the current operation to complete")
            return
        self._detect_task = asyncio.create_task(self._run_detect_all())

    async def _run_detect_all(self):
        self._detect_roms = []
        busy = [w for w in (self.detect_all_btn, self.rom_input)]
        for w in busy:
            w.setEnabled(False)
        self._append_log("Detect All: F101 scan...")
        try:
            count = await self._await_command(0xF101, 0, 0)
            for i in range(count):
                await self._await_command(0xF102, i, 0)
                self._detect_roms.append(self._last_detect_rom)
            lines = "\n".join(
                f"{i}: {r}" for i, r in enumerate(self._detect_roms)
            ) or "no sensors"
            self.detected_list.setPlainText(f"{count} sensor(s)\n{lines}")
            self._append_log(
                f"Detect All: {count} sensor(s) -> "
                + "; ".join(f"idx{i}={r}" for i, r in enumerate(self._detect_roms))
            )
        except asyncio.TimeoutError:
            self._append_log("Detect All: timeout waiting for response")
        except Exception as exc:
            self._append_log(f"Detect All: error {exc}")
        finally:
            for w in busy:
                w.setEnabled(True)

    async def _await_command(self, cmd, ch, param):
        outcome = await self._await_thermo(cmd, ch, param)
        return outcome.scan_count if cmd == 0xF101 else None

    def _write_rom_map(self, clear: bool = False):
        map_ch = self.ch_spin.value()
        if clear:
            rom = b"\xFF" * 8
            self._append_log(f"TX: 1-Wire map channel {map_ch} -> cleared (FF..FF)")
        else:
            text = self.rom_input.text().strip().replace(" ", "").replace("0x", "").replace(",", "")
            try:
                rom = bytes.fromhex(text)
            except ValueError:
                self._append_log("ERROR: ROM must be 8 hex bytes, e.g. 28102B1A47240B7F")
                return
            if len(rom) != 8:
                self._append_log(f"ERROR: ROM length must be 8 bytes, got {len(rom)}")
                return
            self._append_log(f"TX: 1-Wire map channel {map_ch} -> {rom.hex().upper()}")

        if self._thermo_busy or self._thermo_workflow_active():
            self._append_log("Wait for the current operation to complete")
            return
        try:
            validate_rom(rom)
            self._map_task = asyncio.get_running_loop().create_task(
                self._run_write_map(map_ch, rom))
        except (ValueError, RuntimeError) as exc:
            self._append_log(f"Write Map: {exc}")

    @staticmethod
    def _as_signed32(value: int) -> int:
        if value >= 2**31:
            return value - 2**32
        return value

    def _make_sender(self, cmd_code, needs_ch, needs_param):
        def sender():
            ch = self.ch_spin.value() if needs_ch else 0
            if self.info.get("type_id") == 1 and cmd_code in MOTION_COMMANDS:
                self._send_motion(cmd_code, ch)
                return

            # Prompt for the security key only on commands that actually require it.
            if cmd_code in SECURITY_KEYS:
                key = request_service_key(self, cmd_code)
                if key is None:
                    return
                param = key
            else:
                param = self.param_spin.value() if needs_param else 0

            if self.info.get("type_id") == 0x08 and cmd_code == SET_MASK:
                if not valid_installed_mask(param):
                    self._append_log("ERROR: Invalid installed mask; use channels 1..20 and whole pairs 2/3, 5/6.")
                    return

            if self.info.get("type_id") == 0x07:
                if self.parent_view.mock_mode_enabled():
                    self._append_log("Mock discovery only: commands are not sent.")
                    return
                if cmd_code == 0x0801 and (ch not in (1, 2) or not 0 <= param <= 100):
                    self._append_log("ERROR: Set Power requires Peltier channel 1/2 and duty 0..100%.")
                    return
            
            # Migrated executors use their assigned family ranges.
            if cmd_code == 0xF005:
                profile = EXECUTOR_PROFILES.get(self.info.get("type_id"))
                if profile is None:
                    self._append_log("ERROR: Unknown DeviceType; NodeID range not confirmed")
                    return
                minimum, maximum = profile.address_base, profile.address_last
                if not (minimum <= param <= maximum) or param == CAN_ADDR_CONDUCTOR:
                    self._append_log(f"ERROR: Invalid Node ID {param} (0x{param:X}). Allowed: 0x{minimum:02X}..0x{maximum:02X} ({minimum}..{maximum} decimal).")
                    return
            
            if (self.info.get("type_id") == 0x02
                    and cmd_code not in SERVICE_COMMAND_CODES):
                if self._thermo_workflow_active() or not self._send_thermo(cmd_code, ch, param):
                    self._append_log("Exchange in progress; command not queued")
                return

            fields = [f"cmd=0x{cmd_code:04X}"]
            if needs_ch:
                fields.append(f"ch={ch}")
            if needs_param:
                fields.append(f"param={param}")
            self._append_log("REQUEST " + " ".join(fields))
            self.parent_view.record_command(self.node_id, cmd_code)
            
            self.parent_view._last_params_global[self.node_id] = (self.ch_spin.value(), self.param_spin.value())
            self.parent_view.emulator_command_requested.emit(self.node_id, cmd_code, ch, param)
        return sender

    def invalidate_tmc_diagnostics(self):
        self._uart_diagnostics.invalidate()
        if hasattr(self, "uart_diagnostics_button"):
            self.uart_diagnostics_button.setEnabled(True)
        if hasattr(self, "tmc_diagnostics_label"):
            self.tmc_diagnostics_label.setText("Состояние платы изменилось. Запросите диагностику заново.")

    def _read_uart_diagnostics(self):
        self._uart_diagnostics.start(
            self.node_id, self.info.get("type_id"), self.ch_spin.value(),
            mock=self.parent_view.mock_mode_enabled())

    def _read_tmc_diagnostics(self):
        self._read_uart_diagnostics()

    def _show_uart_diagnostics(self, state):
        if self._closed:
            return
        if hasattr(self, "uart_diagnostics_button"):
            self.uart_diagnostics_button.setEnabled(not state.busy)
        if hasattr(self, "tmc_diagnostics_label"):
            self.tmc_diagnostics_label.setText(state.message)
        if not state.busy or not hasattr(self, "tmc_diagnostics_label"):
            self._append_log(state.message)

    def _on_diagnostic_exchange(self, node, command, param, outcome):
        if not self._closed:
            self._uart_diagnostics.accept(node, command, param, outcome)

    def _send_motion(self, command, motor_id):
        if self.parent_view.mock_mode_enabled():
            self._append_log("Mock discovery only: commands are not sent.")
            return
        if command == HOME:
            self._append_log(
                "NOT SENT: HOME (0x0102) is not supported by current firmware "
                "(NACK INVALID_PARAM); protocol test only."
            )
            return
        speed = None
        if command == ROTATE:
            param = self.motion_steps.value() * self.motion_direction.currentData()
            speed = self.motion_rotate_speed.value()
        elif command == CONTINUOUS:
            param = self.motion_continuous_speed.value()
        else:
            param = 0
        try:
            payload = motion_request(self.node_id, command, motor_id, param, speed)
        except ValueError as exc:
            self._append_log(f"NOT SENT: {exc}")
            return
        self._append_log(f"REQUEST cmd=0x{command:04X} motor_id={motor_id} data={payload.hex(' ').upper()}")
        self.parent_view.record_command(self.node_id, command)
        self.parent_view._last_params_global[self.node_id] = (motor_id, self.param_spin.value())
        self.parent_view.motion_command_requested.emit(self.node_id, command, motor_id, param, speed)


class ConductorEmulatorView(QWidget):
    health_poll_toggled = Signal(bool)
    diagnostic_exchange_completed = Signal(int, int, int, object)
    command_result_received = Signal(int, str)
    thermo_exchange_completed = Signal(int, int, int, object)
    system_scan_requested = Signal()
    sequential_poll_requested = Signal()
    emulator_command_requested = Signal(int, int, int, int)  # target_addr, cmd_code, channel, param
    photometer_mixer_requested = Signal(int, object)  # target_addr, {channel: wiper_code}
    motion_command_requested = Signal(int, int, int, int, object)  # extra ROTATE speed, or None
    device_log_received = Signal(int, object) # node_id, decoded_frame

    def __init__(self):
        super().__init__()
        self._last_params_global = {}  # node_id -> (ch, param)
        self._active_dialogs = {}      # node_id -> dialog
        self._last_commands = {}       # node_id -> last command code sent
        self._build_ui()

    def record_command(self, node_id: int, cmd_code: int):
        self._last_commands[node_id] = cmd_code

    def last_cmd_for(self, node_id: int):
        return self._last_commands.get(node_id)

    def _build_ui(self):
        layout = QVBoxLayout(self)

        controls = QGroupBox("Conductor Emulator")
        controls_layout = QHBoxLayout(controls)

        self.scan_btn = QPushButton("System Scan")
        self.scan_btn.clicked.connect(self.system_scan_requested.emit)
        controls_layout.addWidget(self.scan_btn)

        self.seq_poll_btn = QPushButton("Sequential Poll")
        self.seq_poll_btn.setToolTip(
            "128 allocated addresses: 0x20–0x9F, 16 instances per family. "
            "DeviceType is read from F001."
        )
        self.seq_poll_btn.clicked.connect(self.sequential_poll_requested.emit)
        controls_layout.addWidget(self.seq_poll_btn)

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

        health_group = QGroupBox("Фоновый контроль плат — F007")
        health_layout = QVBoxLayout(health_group)
        self.health_poll_check = QCheckBox("Опрос всех плат: каждой раз в 10 с")
        self.health_poll_check.setToolTip(
            "Адресные запросы из inventory, разнесённые по времени. "
            "10 с — предложенный профиль экосистемы. Автовосстановление не выполняется.")
        self.health_poll_check.toggled.connect(self._on_health_poll_toggled)
        health_layout.addWidget(self.health_poll_check)
        self.health_label = QLabel("Остановлен")
        health_layout.addWidget(self.health_label)
        self.health_table = QTableWidget(0, 8)
        self.health_table.setHorizontalHeaderLabels([
            "NodeID", "Плата", "Проверка", "Полный ответ, с назад",
            "Ошибок подряд", "Метрик получено", "Следующий запрос, с", "Результат / ожидание"])
        self.health_table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.health_table.setSelectionBehavior(QTableWidget.SelectRows)
        self.health_table.setSelectionMode(QTableWidget.SingleSelection)
        self.health_table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeToContents)
        health_layout.addWidget(self.health_table)
        self.health_metrics_label = QLabel("Выберите плату для просмотра полученных метрик")
        health_layout.addWidget(self.health_metrics_label)
        self.health_metrics_table = QTableWidget(0, 3)
        self.health_metrics_table.setHorizontalHeaderLabels(["Metric ID", "Метрика", "Значение"])
        self.health_metrics_table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.health_metrics_table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeToContents)
        self.health_metrics_table.setMaximumHeight(160)
        self.health_table.itemSelectionChanged.connect(self._render_health_metrics)
        self._health_snapshot = None
        health_layout.addWidget(self.health_metrics_table)
        layout.addWidget(health_group)

    def _on_health_poll_toggled(self, enabled):
        for dialog in self._active_dialogs.values():
            if enabled:
                dialog.poll_checkbox.setChecked(False)
            allowed = (dialog.info.get("type_id") != 2 or dialog.thermo_bench_mode.isChecked())
            dialog.poll_checkbox.setEnabled(not enabled and allowed)
        self.health_poll_toggled.emit(enabled)

    def render_health(self, monitor, now_ms):
        self._health_snapshot = monitor
        self.health_table.horizontalHeaderItem(3).setText(
            "Полный ответ, с назад" if monitor.enabled else "Возраст при остановке, с")
        mode = "Работает" if monitor.enabled else "Остановлен"
        self.health_label.setText(
            f"{mode}; клиентов: {len(monitor.clients)}; период платы: 10 с; "
            f"интервал запросов: {monitor.spacing_ms / 1000:.2f} с")
        self.health_table.setRowCount(len(monitor.clients))
        for row, client in enumerate(monitor.clients.values()):
            result = client.result
            detail = client.deferred or (result.message if result else "Ещё не проверена")
            values = [f"0x{client.node:02X}", client.role, client.state.value,
                      "—" if client.last_success_ms is None else f"{(now_ms - client.last_success_ms) / 1000:.1f}",
                      str(client.failures), "—" if result is None else str(len(result.metrics)),
                      f"{max(0, client.next_due_ms - now_ms) / 1000:.1f}" if monitor.enabled else "—", detail]
            for column, value in enumerate(values):
                item = self.health_table.item(row, column)
                if item is None:
                    self.health_table.setItem(row, column, QTableWidgetItem(value))
                elif item.text() != value:
                    item.setText(value)
        self._render_health_metrics()

    def _render_health_metrics(self):
        monitor = self._health_snapshot
        row = self.health_table.currentRow()
        clients = list(monitor.clients.values()) if monitor is not None else []
        client = clients[row] if 0 <= row < len(clients) else None
        result = client.result if client is not None else None
        metrics = result.metrics if result is not None else ()
        self.health_metrics_label.setText(
            f"0x{client.node:02X}: последний результат — {result.message}"
            if result is not None else "Полученных метрик пока нет")
        self.health_metrics_table.setRowCount(len(metrics))
        for row, (key, value) in enumerate(metrics):
            for column, text in enumerate((f"0x{key:04X}", metric_name(key), str(value))):
                item = self.health_metrics_table.item(row, column)
                if item is None:
                    self.health_metrics_table.setItem(row, column, QTableWidgetItem(text))
                elif item.text() != text:
                    item.setText(text)

    def _on_test_clicked(self, node_id: int, info: dict):
        if node_id in self._active_dialogs:
            self._active_dialogs[node_id].raise_()
            self._active_dialogs[node_id].activateWindow()
            return
            
        dialog = DeviceControlPanelDialog(node_id, info, self)
        dialog.setAttribute(Qt.WA_DeleteOnClose)
        dialog.finished.connect(lambda: self._active_dialogs.pop(dialog.node_id, None))
        
        self._active_dialogs[node_id] = dialog
        dialog.show()

    def set_scanning(self, is_scanning: bool, mode: str = "scan"):
        self.scan_btn.setEnabled(not is_scanning)
        self.seq_poll_btn.setEnabled(not is_scanning)
        self.scan_btn.setText("Scanning..." if is_scanning and mode == "scan" else "System Scan")
        self.seq_poll_btn.setText("Polling..." if is_scanning and mode == "poll" else "Sequential Poll")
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
        for old_node, dialog in tuple(self._active_dialogs.items()):
            identity = dialog.update_reset_feedback(nodes)
            if identity is not None:
                node, info = identity
                if node == old_node or node not in self._active_dialogs:
                    self._active_dialogs.pop(old_node, None)
                    dialog.node_id, dialog.info = node, info
                    dialog.setWindowTitle(
                        f"Control Panel: Node 0x{node:02X} ({info.get('role', 'Unknown')})")
                    self._active_dialogs[node] = dialog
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
