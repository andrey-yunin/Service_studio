"""Growing 180-second Photometer graph drawn with QPainter.

The X axis is a fixed 0..180 s cycle: the trace grows from the left edge to the
right one, and at 180 s the buffer resets and a new cycle starts with the
arriving sample. Only channels present in a received capture contribute a
point; a missing channel breaks its trace instead of being drawn at zero.
"""

from collections import deque

from PySide6.QtCore import QPointF, QRectF, QSize, Qt
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QSizePolicy, QWidget

from domain.photometer import PHOTOMETER_WAVELENGTHS_NM, raw_to_mv


GRAPH_WINDOW_SECONDS = 180
GRAPH_CHANNELS = tuple(range(1, 8))

# The Y axis follows the recent signal, not the whole 180 s cycle. After a gain
# step is wound back down the scale returns to the low values within a few
# samples instead of staying pinned to the old peak until the cycle reset.
GRAPH_AUTO_SCALE_SECONDS = 3
GRAPH_AUTO_SCALE_HEADROOM = 1.10

# Distinct by wavelength: violet -> blue -> green -> amber -> red.
CHANNEL_COLORS = {
    1: "#7B4FA0",  # 405 nm
    2: "#2F6FD0",  # 450 nm
    3: "#2E9B57",  # 510 nm
    4: "#8FA31E",  # 546 nm
    5: "#D08A1E",  # 578 nm
    6: "#C94C2B",  # 630 nm
    7: "#8E2A3A",  # 670 nm
}

BACKGROUND_COLOR = "#FCFCFD"
GRID_COLOR = "#E4E7EC"
AXIS_COLOR = "#98A2B3"
TEXT_COLOR = "#344054"


class PhotometerGraph(QWidget):
    WINDOW_SECONDS = GRAPH_WINDOW_SECONDS
    AUTO_SCALE_SECONDS = GRAPH_AUTO_SCALE_SECONDS
    AUTO_SCALE_HEADROOM = GRAPH_AUTO_SCALE_HEADROOM
    CHANNELS = GRAPH_CHANNELS

    def __init__(self, parent=None):
        super().__init__(parent)
        self._samples: deque[tuple[float, dict[int, float]]] = deque(maxlen=4096)
        self._cycle_start: float | None = None
        self._visible_channels = tuple(self.CHANNELS)
        self._unit = "raw"
        self.setMinimumSize(360, 190)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)

    def sizeHint(self):
        return QSize(760, 280)

    def append_sample(self, timestamp, readings):
        """Store raw values for one capture; absent channels stay absent."""
        values = {}
        for channel in self.CHANNELS:
            if channel not in readings:
                continue
            reading = readings[channel]
            raw = getattr(reading, "raw", reading)
            if raw is None:
                continue
            try:
                values[channel] = float(raw)
            except (TypeError, ValueError):
                continue
        timestamp = float(timestamp)
        if self._cycle_start is None:
            self._cycle_start = timestamp
        elif timestamp - self._cycle_start >= self.WINDOW_SECONDS:
            self._samples.clear()
            self._cycle_start = timestamp
        self._samples.append((timestamp, values))
        self.update()

    def clear(self):
        self._samples.clear()
        self._cycle_start = None
        self.update()

    def cycle_start(self):
        return self._cycle_start

    def set_visible_channels(self, channels):
        selected = set(channels)
        visible = tuple(channel for channel in self.CHANNELS if channel in selected)
        if not visible:
            raise ValueError("Photometer graph needs at least one channel")
        self._visible_channels = visible
        self.update()

    def visible_channels(self):
        return self._visible_channels

    def set_unit(self, unit):
        if unit not in ("raw", "mV"):
            raise ValueError("Photometer graph unit must be raw or mV")
        self._unit = unit
        self.update()

    def unit(self):
        return self._unit

    def samples(self):
        return tuple((timestamp, dict(values)) for timestamp, values in self._samples)

    def sample_count(self):
        return len(self._samples)

    def _convert(self, raw):
        return raw_to_mv(raw) if self._unit == "mV" else raw

    def _plot_rect(self):
        return QRectF(66, 18, max(20, self.width() - 206),
                      max(20, self.height() - 50))

    def _full_scale(self):
        return 5120.0 if self._unit == "mV" else 65535.0

    def y_max(self):
        """Current auto-scaled Y ceiling for the visible channels.

        Only samples from the last ``AUTO_SCALE_SECONDS`` are considered, so
        winding a channel gain back down also lowers the scale. The 10 %
        headroom keeps the live trace just below the top of the plot.
        """
        if not self._samples:
            return self._full_scale()
        cutoff = self._samples[-1][0] - self.AUTO_SCALE_SECONDS
        peak = 0.0
        found = False
        for timestamp, values in self._samples:
            if timestamp < cutoff:
                continue
            for channel in self._visible_channels:
                if channel not in values:
                    continue
                peak = max(peak, self._convert(values[channel]))
                found = True
        if not found or peak <= 0:
            return self._full_scale()
        return peak * self.AUTO_SCALE_HEADROOM

    def _format_value(self, value):
        return f"{value:.1f}" if self._unit == "mV" else f"{value:.0f}"

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.fillRect(self.rect(), QColor(BACKGROUND_COLOR))
        plot = self._plot_rect()

        if self._samples:
            start = self._cycle_start if self._cycle_start is not None else self._samples[0][0]
        else:
            start = 0.0
        end = start + self.WINDOW_SECONDS
        y_max = self.y_max()

        self._draw_grid(painter, plot, y_max)
        if not self._samples:
            painter.setPen(QColor(TEXT_COLOR))
            painter.drawText(plot, Qt.AlignCenter, "No samples")
        else:
            self._draw_series(painter, plot, start, end, y_max)
        self._draw_legend(painter, plot)
        painter.end()

    def _draw_grid(self, painter, plot, y_max):
        painter.setFont(self.font())
        painter.setPen(QPen(QColor(GRID_COLOR), 1))
        divisions = 5
        for index in range(divisions + 1):
            y = plot.bottom() - index / divisions * plot.height()
            painter.setPen(QPen(QColor(GRID_COLOR), 1))
            painter.drawLine(QPointF(plot.left(), y), QPointF(plot.right(), y))
            painter.setPen(QColor(TEXT_COLOR))
            value = y_max * index / divisions
            painter.drawText(QRectF(4, y - 8, 56, 16),
                             Qt.AlignRight | Qt.AlignVCenter,
                             self._format_value(value))

        for offset in range(0, self.WINDOW_SECONDS + 1, 30):
            x = plot.left() + offset / self.WINDOW_SECONDS * plot.width()
            painter.setPen(QPen(QColor(GRID_COLOR), 1))
            painter.drawLine(QPointF(x, plot.top()), QPointF(x, plot.bottom()))
            painter.setPen(QColor(TEXT_COLOR))
            painter.drawText(QRectF(x - 24, plot.bottom() + 4, 48, 18),
                             Qt.AlignHCenter | Qt.AlignTop, str(offset))

        painter.setPen(QPen(QColor(AXIS_COLOR), 1))
        painter.drawLine(QPointF(plot.left(), plot.bottom()),
                         QPointF(plot.right(), plot.bottom()))
        painter.drawLine(QPointF(plot.left(), plot.top()),
                         QPointF(plot.left(), plot.bottom()))
        painter.setPen(QColor(TEXT_COLOR))
        painter.drawText(QRectF(4, 0, 60, 16), Qt.AlignLeft | Qt.AlignVCenter,
                         "mV" if self._unit == "mV" else "raw")

    def _draw_series(self, painter, plot, start, end, y_max):
        span = max(y_max, 1e-9)
        for channel in self._visible_channels:
            painter.setPen(QPen(QColor(CHANNEL_COLORS[channel]), 1.8))
            path = None
            for timestamp, values in self._samples:
                if not start <= timestamp <= end:
                    continue
                raw = values.get(channel)
                if raw is None:
                    if path is not None:
                        painter.drawPath(path)
                        path = None
                    continue
                x = plot.left() + (timestamp - start) / self.WINDOW_SECONDS * plot.width()
                value = self._convert(raw)
                if value > y_max:
                    # The auto-scale has moved below an older peak; break the
                    # trace instead of drawing a misleading flat plateau at
                    # the top of the plot.
                    if path is not None:
                        painter.drawPath(path)
                        path = None
                    continue
                y = plot.bottom() - value / span * plot.height()
                if path is None:
                    path = QPainterPath()
                    path.moveTo(x, y)
                else:
                    path.lineTo(x, y)
            if path is not None:
                if path.elementCount() == 1:
                    point = path.elementAt(0)
                    painter.drawEllipse(QPointF(point.x, point.y), 2.0, 2.0)
                else:
                    painter.drawPath(path)

    def _draw_legend(self, painter, plot):
        x = plot.right() + 12
        y = plot.top() + 2
        for channel in self._visible_channels:
            painter.setPen(QPen(QColor(CHANNEL_COLORS[channel]), 2))
            painter.drawLine(QPointF(x, y + 7), QPointF(x + 18, y + 7))
            painter.setPen(QColor(TEXT_COLOR))
            wavelength = PHOTOMETER_WAVELENGTHS_NM[channel]
            painter.drawText(QRectF(x + 24, y, 100, 15),
                             Qt.AlignLeft | Qt.AlignVCenter,
                             f"ch{channel} {wavelength} nm")
            y += 18
