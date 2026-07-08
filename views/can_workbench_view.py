from __future__ import annotations

import asyncio
from datetime import datetime
from pathlib import Path
import time

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QColor, QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QApplication,
    QAbstractItemView,
    QCheckBox,
    QFileDialog,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QSpinBox,
    QTabWidget,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from application.bus_log import BUS_LOG_HEADERS, BusLogEntry, row_values
from application.can_workbench_service import CanWorkbenchService
from domain.adapter_models import AdapterConfig
from domain.can_frame import FrameDirection
from infrastructure.privileged_runner import PrivilegedCommandRunner


FRAME_TABLE_HEADERS = BUS_LOG_HEADERS


class CopyableTableWidget(QTableWidget):
    def __init__(self, rows: int, columns: int):
        super().__init__(rows, columns)
        shortcut = QShortcut(QKeySequence.Copy, self)
        shortcut.activated.connect(self.copy_selection)

    def copy_selection(self):
        selected = self.selectedIndexes()
        if not selected:
            return

        selected_cells = {(index.row(), index.column()) for index in selected}
        rows = sorted({index.row() for index in selected})
        columns = sorted({index.column() for index in selected})
        lines = []
        for row in rows:
            values = []
            for column in columns:
                if (row, column) not in selected_cells:
                    values.append("")
                    continue
                item = self.item(row, column)
                values.append(item.text() if item is not None else "")
            lines.append("\t".join(values))
        QApplication.clipboard().setText("\n".join(lines))


class CanWorkbenchView(QWidget):
    def __init__(self):
        super().__init__()
        helper_path = Path(__file__).resolve().parents[1] / "scripts" / "init_can.sh"
        logs_dir = Path(__file__).resolve().parents[1] / "logs"
        logs_dir.mkdir(exist_ok=True)
        self.auto_log_path = logs_dir / "can_bus_log_auto.md"
        self.service = CanWorkbenchService(
            AdapterConfig(),
            privileged_runner=PrivilegedCommandRunner(helper_path),
        )
        self.service.add_frame_listener(self._append_frame)
        self._session_history_available = False
        self._auto_file_session_started = False
        self.log_table_active = False

        self._build_ui()
        self._refresh_setup_preview()
        self._refresh_session_label()
        self._handle_auto_file_log_toggled(self.auto_file_log_check.isChecked())

    def start_background_monitoring(self):
        # If CAN interface is already up, start background monitoring immediately
        import logging
        snapshot = self.service.get_adapter_snapshot()
        logging.info(
            "Startup CAN adapter check: interface=%s exists=%s is_up=%s can_state=%s",
            snapshot.config.interface,
            snapshot.state.exists,
            snapshot.state.is_up,
            snapshot.state.can_state
        )
        if snapshot.state.is_up:
            asyncio.create_task(self._start_monitoring_task_bg())

    def _build_ui(self):
        layout = QVBoxLayout(self)

        top_layout = QHBoxLayout()
        top_layout.addWidget(self._build_adapter_group(), 2)
        top_layout.addWidget(self._build_health_group(), 3)
        layout.addLayout(top_layout)

        layout.addWidget(self._build_monitor_group(), 5)

    def _build_adapter_group(self):
        group = QGroupBox("CAN Adapter")
        layout = QVBoxLayout(group)

        form = QFormLayout()
        self.interface_edit = QLineEdit("can0")
        self.interface_edit.editingFinished.connect(self._apply_config_from_inputs)
        form.addRow("Interface", self.interface_edit)

        self.bitrate_spin = QSpinBox()
        self.bitrate_spin.setRange(10_000, 5_000_000)
        self.bitrate_spin.setSingleStep(100_000)
        self.bitrate_spin.setValue(1_000_000)
        self.bitrate_spin.valueChanged.connect(self._apply_config_from_inputs)
        form.addRow("Bitrate", self.bitrate_spin)

        self.restart_spin = QSpinBox()
        self.restart_spin.setRange(0, 10_000)
        self.restart_spin.setValue(100)
        self.restart_spin.valueChanged.connect(self._apply_config_from_inputs)
        form.addRow("Restart ms", self.restart_spin)

        self.loopback_check = QCheckBox("Loopback")
        self.loopback_check.stateChanged.connect(self._apply_config_from_inputs)
        form.addRow("Mode", self.loopback_check)
        layout.addLayout(form)

        button_row = QHBoxLayout()
        self.refresh_btn = QPushButton("Refresh")
        self.refresh_btn.clicked.connect(self.refresh_adapter)
        self.bring_up_btn = QPushButton("Bring Up Link")
        self.bring_up_btn.clicked.connect(self.configure_adapter)
        self.down_link_btn = QPushButton("Bring Down Link")
        self.down_link_btn.clicked.connect(self.shutdown_adapter)
        button_row.addWidget(self.refresh_btn)
        button_row.addWidget(self.bring_up_btn)
        button_row.addWidget(self.down_link_btn)
        layout.addLayout(button_row)

        self.adapter_info_tabs = QTabWidget()
        self.command_preview = QPlainTextEdit()
        self.command_preview.setReadOnly(True)
        self.command_preview.setMaximumHeight(90)
        self.adapter_info_tabs.addTab(self.command_preview, "Setup preview")

        self.default_settings_view = QPlainTextEdit()
        self.default_settings_view.setReadOnly(True)
        self.default_settings_view.setMaximumHeight(90)
        self.default_settings_view.setPlainText("\n".join(self.service.get_default_adapter_settings()))
        self.adapter_info_tabs.addTab(self.default_settings_view, "Default settings")
        layout.addWidget(self.adapter_info_tabs)

        return group

    def _build_health_group(self):
        group = QGroupBox("Bus Health")
        layout = QVBoxLayout(group)

        self.state_label = QLabel("state: unknown")
        self.state_label.setTextInteractionFlags(Qt.TextSelectableByMouse)
        layout.addWidget(self.state_label)

        self.stats_label = QLabel("statistics: not loaded")
        self.stats_label.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.stats_label.setAlignment(Qt.AlignTop)
        layout.addWidget(self.stats_label)

        button_row = QHBoxLayout()
        self.baseline_btn = QPushButton("Set Baseline")
        self.baseline_btn.clicked.connect(self.set_baseline)
        self.clear_baseline_btn = QPushButton("Clear Baseline")
        self.clear_baseline_btn.clicked.connect(self.clear_baseline)
        button_row.addWidget(self.baseline_btn)
        button_row.addWidget(self.clear_baseline_btn)
        layout.addLayout(button_row)

        auto_row = QHBoxLayout()
        self.auto_refresh_check = QCheckBox("Auto Refresh")
        self.auto_refresh_check.toggled.connect(self._toggle_auto_refresh)
        auto_row.addWidget(self.auto_refresh_check)
        auto_row.addStretch()
        layout.addLayout(auto_row)

        self.auto_refresh_timer = QTimer(self)
        self.auto_refresh_timer.setInterval(2000)
        self.auto_refresh_timer.timeout.connect(self._auto_refresh_adapter)

        return group

    def _build_monitor_group(self):
        group = QGroupBox("Bus Monitor")
        layout = QVBoxLayout(group)

        button_row = QHBoxLayout()
        self.start_btn = QPushButton("Start Listen")
        self.start_btn.clicked.connect(self.start_monitoring)
        self.stop_btn = QPushButton("Stop")
        self.stop_btn.clicked.connect(self.stop_monitoring)
        self.stop_btn.setEnabled(False)
        self.clear_btn = QPushButton("Clear View")
        self.clear_btn.clicked.connect(self.clear_log)
        self.save_btn = QPushButton("Save Log")
        self.save_btn.clicked.connect(self.save_log)
        self.auto_file_log_check = QCheckBox("Auto File Log")
        self.auto_file_log_check.setChecked(True)
        self.auto_file_log_check.toggled.connect(self._handle_auto_file_log_toggled)
        self.pause_check = QCheckBox("Pause View")
        self.pause_check.toggled.connect(self._handle_pause_toggled)
        self.autoscroll_check = QCheckBox("Autoscroll")
        self.autoscroll_check.setChecked(True)

        button_row.addWidget(self.start_btn)
        button_row.addWidget(self.stop_btn)
        button_row.addWidget(self.clear_btn)
        button_row.addWidget(self.save_btn)
        button_row.addWidget(self.auto_file_log_check)
        button_row.addWidget(self.pause_check)
        button_row.addWidget(self.autoscroll_check)
        button_row.addStretch()
        layout.addLayout(button_row)

        filter_row = QHBoxLayout()
        self.filter_rx_check = QCheckBox("RX")
        self.filter_rx_check.setChecked(True)
        self.filter_tx_check = QCheckBox("TX")
        self.filter_tx_check.setChecked(True)
        self.filter_extended_check = QCheckBox("Extended only")
        self.filter_format_check = QCheckBox("Format issue")
        self.filter_command_check = QCheckBox("Command only")
        for checkbox in (
            self.filter_rx_check,
            self.filter_tx_check,
            self.filter_extended_check,
            self.filter_format_check,
            self.filter_command_check,
        ):
            checkbox.toggled.connect(self._refresh_frame_table)
            filter_row.addWidget(checkbox)
        filter_row.addStretch()
        layout.addLayout(filter_row)

        self.capture_state_label = QLabel("Capture: stopped")
        layout.addWidget(self.capture_state_label)
        self.session_state_label = QLabel("Session: not started")
        self.session_state_label.setTextInteractionFlags(Qt.TextSelectableByMouse)
        layout.addWidget(self.session_state_label)

        self.frame_table = CopyableTableWidget(0, len(FRAME_TABLE_HEADERS))
        self.frame_table.setHorizontalHeaderLabels(FRAME_TABLE_HEADERS)
        for column in range(len(FRAME_TABLE_HEADERS) - 1):
            self.frame_table.horizontalHeader().setSectionResizeMode(column, QHeaderView.ResizeToContents)
        self.frame_table.horizontalHeader().setSectionResizeMode(len(FRAME_TABLE_HEADERS) - 1, QHeaderView.Stretch)
        self.frame_table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.frame_table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.frame_table.setWordWrap(False)
        layout.addWidget(self.frame_table)

        return group

    def _apply_config_from_inputs(self, *_, show_error: bool = True) -> bool:
        try:
            self.service.config = AdapterConfig(
                interface=self.interface_edit.text().strip(),
                bitrate=self.bitrate_spin.value(),
                restart_ms=self.restart_spin.value(),
                loopback=self.loopback_check.isChecked(),
            ).validated()
        except ValueError as exc:
            if show_error:
                QMessageBox.warning(self, "Invalid CAN config", str(exc))
            return False

        self._refresh_setup_preview()
        return True

    def apply_current_config(self, show_error: bool = True) -> bool:
        return self._apply_config_from_inputs(show_error=show_error)

    def auto_file_logging_enabled(self) -> bool:
        return self.auto_file_log_check.isChecked()

    def refresh_session_status(self):
        self._refresh_session_label()

    def append_auto_file_entries(self, entries: tuple[BusLogEntry, ...]):
        for entry in entries:
            self._append_auto_file_frame_if_enabled(entry)

    def _refresh_setup_preview(self):
        lines = [
            "Bring Up Link:",
            *self.service.get_setup_commands(),
            "",
            "Bring Down Link:",
            *self.service.get_down_commands(),
        ]
        self.command_preview.setPlainText("\n".join(lines))

    def refresh_adapter(self):
        if not self._apply_config_from_inputs():
            return
        snapshot = self.service.get_adapter_snapshot()
        self._set_adapter_snapshot(snapshot)

    def _set_adapter_snapshot(self, snapshot):
        state = snapshot.state
        self.state_label.setText(
            "\n".join(
                [
                    f"interface: {state.interface}",
                    f"exists: {state.exists}",
                    f"up: {state.is_up}",
                    f"lower_up: {state.lower_up}",
                    f"operstate: {state.operstate}",
                    f"can state: {state.can_state.value}",
                    f"bitrate: {state.bitrate}",
                    f"restart-ms: {state.restart_ms}",
                ]
            )
        )
        self.stats_label.setText(self._format_stats(snapshot.stats, snapshot.stats_delta))

    def _toggle_auto_refresh(self, enabled: bool):
        if enabled:
            self.auto_refresh_timer.start()
        else:
            self.auto_refresh_timer.stop()

    def _auto_refresh_adapter(self):
        if not self._apply_config_from_inputs(show_error=False):
            return
        self._set_adapter_snapshot(self.service.get_adapter_snapshot())

    def configure_adapter(self):
        if not self._apply_config_from_inputs():
            return
        self.bring_up_btn.setEnabled(False)
        self.down_link_btn.setEnabled(False)
        asyncio.create_task(self._configure_adapter_task())

    async def _configure_adapter_task(self):
        try:
            result = await self.service.configure_adapter()
            if result.ok:
                QMessageBox.information(self, "CAN setup", "CAN adapter configured.")
                asyncio.create_task(self._start_monitoring_task_bg())
            else:
                QMessageBox.warning(
                    self,
                    "CAN setup failed",
                    f"{result.display_command}\n\n{result.stderr or result.stdout}",
                )
            self.refresh_adapter()
            self._refresh_session_label()
        finally:
            self.bring_up_btn.setEnabled(True)
            self.down_link_btn.setEnabled(True)

    def shutdown_adapter(self):
        if not self._apply_config_from_inputs():
            return
        self.bring_up_btn.setEnabled(False)
        self.down_link_btn.setEnabled(False)
        asyncio.create_task(self._shutdown_adapter_task())

    async def _shutdown_adapter_task(self):
        try:
            await self.service.stop_monitoring()
            result = await self.service.shutdown_adapter()
            if result.ok:
                QMessageBox.information(self, "CAN link", "CAN link brought down.")
            else:
                QMessageBox.warning(
                    self,
                    "Bring down link failed",
                    f"{result.display_command}\n\n{result.stderr or result.stdout}",
                )
            self.refresh_adapter()
            self._refresh_session_label()
        finally:
            self.bring_up_btn.setEnabled(True)
            self.down_link_btn.setEnabled(True)

    def set_baseline(self):
        if not self._apply_config_from_inputs():
            return
        self.service.set_statistics_baseline()
        self.refresh_adapter()

    def clear_baseline(self):
        self.service.clear_statistics_baseline()
        self.refresh_adapter()

    def start_monitoring(self):
        if not self._apply_config_from_inputs():
            return
        self.start_btn.setEnabled(False)
        self.stop_btn.setEnabled(True)
        self.log_table_active = True

        if not self.service.monitor.is_running:
            asyncio.create_task(self._start_monitoring_task())
        else:
            self._session_history_available = True
            self._refresh_session_label()
            self._refresh_frame_table()
            self.capture_state_label.setText(f"Capture: listening on {self.service.config.interface}")

    async def _start_monitoring_task(self):
        try:
            await self.service.start_monitoring()
            self._session_history_available = True
            self._refresh_session_label()
            self._refresh_frame_table()
            self.capture_state_label.setText(f"Capture: listening on {self.service.config.interface}")
        except Exception as exc:
            self.start_btn.setEnabled(True)
            self.stop_btn.setEnabled(False)
            self.log_table_active = False
            self.capture_state_label.setText("Capture: monitor failed")
            QMessageBox.warning(self, "Monitor failed", str(exc))

    async def _start_monitoring_task_bg(self):
        import logging
        try:
            await self.service.start_monitoring()
            self._session_history_available = True
            self._refresh_session_label()
            self.capture_state_label.setText(f"Capture: background monitoring active on {self.service.config.interface}")
            logging.info("Background CAN monitor started successfully on %s", self.service.config.interface)
        except Exception as exc:
            self.capture_state_label.setText("Capture: background monitor failed")
            logging.exception("Background CAN monitor failed to start:")

    def stop_monitoring(self):
        self.stop_btn.setEnabled(False)
        self.start_btn.setEnabled(True)
        self.log_table_active = False
        self.capture_state_label.setText("Capture: logging paused, background monitoring active")

    def clear_log(self):
        self.service.clear_view()
        self._session_history_available = self.service.monitor.is_running
        self.frame_table.setRowCount(0)
        self._refresh_session_label()
        self._append_auto_file_checkpoint_if_enabled("clear view")

    def save_log(self):
        path, selected_filter = QFileDialog.getSaveFileName(
            self,
            "Save CAN log",
            "can_bus_log.md",
            "Markdown (*.md);;JSON (*.json)",
        )
        if not path:
            return

        target = Path(path)
        use_json = selected_filter.startswith("JSON") or target.suffix.lower() == ".json"
        if use_json:
            if not target.suffix:
                target = target.with_suffix(".json")
            self.service.export_log_json(target)
            return

        if not target.suffix:
            target = target.with_suffix(".md")
        self.service.export_log_markdown(target)

    def _append_frame(self, entry: BusLogEntry):
        if self.service.monitor.is_running:
            self._session_history_available = True
        self._refresh_session_label()
        self._append_auto_file_frame_if_enabled(entry)
        if not entry.visible_in_live:
            return
        if not self.log_table_active:
            return
        if self.pause_check.isChecked() or not self._entry_matches_filters(entry):
            return

        self._insert_frame_entry(entry)

    def _handle_pause_toggled(self, paused: bool):
        if paused:
            self.capture_state_label.setText("Capture: view paused, logging continues")
            return

        self._refresh_frame_table()
        if self.service.monitor.is_running:
            self.capture_state_label.setText(f"Capture: listening on {self.service.config.interface}")
        else:
            self.capture_state_label.setText("Capture: stopped")

    def _handle_auto_file_log_toggled(self, enabled: bool):
        self.save_btn.setEnabled(not enabled)
        if enabled:
            self._append_auto_file_session_if_needed()

    def _refresh_frame_table(self):
        self.frame_table.setRowCount(0)
        if not self._session_history_available:
            return
        for entry in self.service.visible_session_entries():
            if entry.visible_in_live and self._entry_matches_filters(entry):
                self._insert_frame_entry(entry)

    def _insert_frame_entry(self, entry: BusLogEntry):
        row = self.frame_table.rowCount()
        self.frame_table.insertRow(row)
        values = row_values(entry)
        for column, value in enumerate(values):
            item = QTableWidgetItem(value)
            self._style_frame_item(item, entry)
            self.frame_table.setItem(row, column, item)
        if self.autoscroll_check.isChecked():
            self.frame_table.scrollToBottom()

    def _entry_matches_filters(self, entry: BusLogEntry) -> bool:
        raw = entry.raw
        decoded = entry.decoded
        if raw.direction == FrameDirection.RX and not self.filter_rx_check.isChecked():
            return False
        if raw.direction == FrameDirection.TX and not self.filter_tx_check.isChecked():
            return False
        if self.filter_extended_check.isChecked() and not raw.is_extended_id:
            return False
        if self.filter_format_check.isChecked() and not self._is_format_issue(entry):
            return False
        if self.filter_command_check.isChecked() and decoded.frame_type != "COMMAND":
            return False
        return True

    def _style_frame_item(self, item: QTableWidgetItem, entry: BusLogEntry):
        if entry.raw.direction == FrameDirection.TX:
            font = item.font()
            font.setBold(True)
            item.setFont(font)
            item.setBackground(QColor("#24506F"))
            item.setForeground(QColor("#FFFFFF"))
            return

        if self._is_format_issue(entry):
            item.setBackground(QColor("#FFF3CD"))
            item.setForeground(QColor("#3A2A00"))

    def _is_format_issue(self, entry: BusLogEntry) -> bool:
        return entry.decoded.frame_type == "format issue" or not entry.decoded.valid_dlc

    def _format_stats(self, stats, delta):
        rows = [
            ("bus-errors", stats.bus_errors, delta.bus_errors if delta else None),
            ("arbit-lost", stats.arbitration_lost, delta.arbitration_lost if delta else None),
            ("error-warn", stats.error_warning, delta.error_warning if delta else None),
            ("error-pass", stats.error_passive, delta.error_passive if delta else None),
            ("bus-off", stats.bus_off, delta.bus_off if delta else None),
            ("rx errors", stats.rx_errors, delta.rx_errors if delta else None),
            ("tx errors", stats.tx_errors, delta.tx_errors if delta else None),
            ("rx dropped", stats.rx_dropped, delta.rx_dropped if delta else None),
            ("tx dropped", stats.tx_dropped, delta.tx_dropped if delta else None),
            ("rx packets", stats.rx_packets, delta.rx_packets if delta else None),
            ("tx packets", stats.tx_packets, delta.tx_packets if delta else None),
        ]

        lines = []
        for name, value, delta_value in rows:
            suffix = f" ({delta_value:+d})" if delta_value is not None else ""
            lines.append(f"{name}: {value}{suffix}")
        return "\n".join(lines)

    def _rotate_auto_log_if_needed(self):
        if not self.auto_log_path.exists():
            return
        max_age = 3 * 24 * 60 * 60
        age = time.time() - self.auto_log_path.stat().st_mtime
        if age > max_age:
            import logging
            archive_name = f"can_bus_log_auto_{datetime.now():%Y%m%d}.md"
            archive_path = self.auto_log_path.parent / archive_name
            self.auto_log_path.rename(archive_path)
            self._auto_file_session_started = False
            logging.info("Auto-log rotated: %s -> %s", self.auto_log_path.name, archive_name)

    def _append_auto_file_session_if_needed(self):
        if not self.auto_file_log_check.isChecked() or self._auto_file_session_started:
            return
        self._rotate_auto_log_if_needed()
        self.service.append_auto_log_session(self.auto_log_path)
        self._auto_file_session_started = True

    def _append_auto_file_frame_if_enabled(self, entry: BusLogEntry):
        if not self.auto_file_log_check.isChecked():
            return
        self._append_auto_file_session_if_needed()
        self.service.append_auto_log_frame(self.auto_log_path, entry)

    def _append_auto_file_checkpoint_if_enabled(self, label: str):
        if not self.auto_file_log_check.isChecked():
            return
        self._append_auto_file_session_if_needed()
        self.service.append_auto_log_checkpoint(self.auto_log_path, label)

    def _refresh_session_label(self):
        session = self.service.current_session_summary()
        if not session:
            self.session_state_label.setText("Session: not started")
            return

        ended = f", ended {session['ended_at']}" if session.get("ended_at") else ""
        self.session_state_label.setText(
            "Session: "
            f"#{session['session_id']} "
            f"{session['started_at']} "
            f"{session['interface']} "
            f"{session['bitrate']} bit/s, "
            f"{session['frame_count']} frame(s)"
            f"{ended}"
        )
