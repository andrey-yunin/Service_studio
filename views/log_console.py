from PySide6.QtWidgets import QPlainTextEdit, QVBoxLayout, QWidget, QLabel
from PySide6.QtGui import QTextCursor, QColor
import logging

class LogHandler(logging.Handler):
    def __init__(self, widget):
        super().__init__()
        self.widget = widget

    def emit(self, record):
        msg = self.format(record)
        self.widget.append_log(msg, record.levelno)

class LogConsole(QWidget):
    def __init__(self):
        super().__init__()
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        
        self.label = QLabel("Diagnostic Console")
        self.label.setStyleSheet("font-weight: bold; background-color: #333; color: white; padding: 2px;")
        
        self.editor = QPlainTextEdit()
        self.editor.setReadOnly(True)
        self.editor.setStyleSheet("""
            QPlainTextEdit {
                background-color: #1e1e1e;
                color: #d4d4d4;
                font-family: 'Consolas', 'Monaco', monospace;
                font-size: 10pt;
                border: none;
            }
        """)
        
        layout.addWidget(self.label)
        layout.addWidget(self.editor)

    def append_log(self, message, level):
        # В будущем можно добавить раскраску уровней (Error - red, etc.)
        self.editor.appendPlainText(message)
        self.editor.moveCursor(QTextCursor.End)
