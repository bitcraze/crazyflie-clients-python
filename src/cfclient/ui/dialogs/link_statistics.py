"""Live statistics from the existing cflib link, with no additional radio traffic."""
from collections import deque
from functools import partial
from threading import Lock
from time import monotonic

import pyqtgraph as pg
from PyQt6.QtCore import QTimer
from PyQt6.QtWidgets import QDialog, QDialogButtonBox, QGridLayout, QLabel, QVBoxLayout


class LinkStatisticsDialog(QDialog):
    # Name, label, multiplier and unit. cflib reports RSSI as a positive magnitude.
    metrics = (
        ('link_quality', 'Link quality', 1, '%'),
        ('latency', 'Round-trip latency (p95)', 1, 'ms'),
        ('uplink_rssi', 'Uplink RSSI', -1, 'dBm'),
        ('uplink_rate', 'Uplink rate', 1, 'packets/s'),
        ('downlink_rate', 'Downlink rate', 1, 'packets/s'),
        ('uplink_congestion', 'Uplink congestion', 100, '%'),
        ('downlink_congestion', 'Downlink congestion', 100, '%'),
    )

    def __init__(self, statistics, parent=None):
        super().__init__(parent)
        self.setWindowTitle('Link statistics')
        self.resize(500, 420)
        self._statistics = statistics
        self._connected = False
        self._callbacks = []
        self._lock = Lock()
        self._history = deque(maxlen=241)
        self._timer = QTimer(self)
        self._timer.setInterval(250)
        self._timer.timeout.connect(self._refresh)

        layout = QVBoxLayout(self)
        self._status = QLabel('Disconnected')
        layout.addWidget(self._status)
        grid = QGridLayout()
        layout.addLayout(grid)
        self._labels = {}
        for row, (name, title, _, _) in enumerate(self.metrics):
            grid.addWidget(QLabel(title), row, 0)
            self._labels[name] = QLabel('—')
            grid.addWidget(self._labels[name], row, 1)

        graph = pg.PlotWidget()
        graph.setLabel('left', 'Link quality', units='%')
        graph.setLabel('bottom', 'Time', units='s')
        graph.setRange(xRange=(-60, 0), yRange=(-2, 102), padding=0)
        graph.setMouseEnabled(x=False, y=False)
        graph.showGrid(x=True, y=True, alpha=0.25)
        self._curve = graph.plot(pen=pg.mkPen('#19ad96', width=2))
        layout.addWidget(graph)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def set_connected(self, connected):
        if self._connected == connected:
            return
        self._connected = connected
        if self.isVisible():
            self._update_subscription()

    def showEvent(self, event):
        super().showEvent(event)
        self._update_subscription()

    def hideEvent(self, event):
        self._stop()
        super().hideEvent(event)

    def _stop(self):
        self._timer.stop()
        for caller, callback in self._callbacks:
            caller.remove_callback(callback)
        self._callbacks.clear()
        self._history.clear()
        self._curve.clear()
        for label in self._labels.values():
            label.setText('—')

    def _update_subscription(self):
        self._stop()
        if not self._connected:
            self._status.setText('Disconnected')
            return
        self._status.setText('Waiting for link statistics…')
        # Each connection gets a fresh buffer. Late callbacks can only update the old one.
        self._latest = {}
        for name, _, _, _ in self.metrics:
            caller = getattr(self._statistics, name + '_updated')
            callback = partial(self._record, self._latest, name)
            caller.add_callback(callback)
            self._callbacks.append((caller, callback))
        self._timer.start()

    def _record(self, buffer, name, value):
        # cflib callbacks run on worker threads. Only the Qt timer touches widgets.
        with self._lock:
            buffer[name] = (monotonic(), value)

    def _refresh(self):
        now = monotonic()
        with self._lock:
            values = {key: value for key, (stamp, value) in self._latest.items() if now - stamp < 3}
        status = 'Live' if values else 'Waiting for link statistics…'
        if values and len(values) < len(self.metrics):
            status += ' · Unavailable values shown as —'
        self._status.setText(status)
        for name, _, scale, unit in self.metrics:
            text = f'{values[name] * scale:.1f} {unit}' if name in values else '—'
            self._labels[name].setText(text)
        self._history.append((now, values.get('link_quality', float('nan'))))
        times, quality = zip(*self._history)
        self._curve.setData([t - now for t in times], list(quality), connect='finite')
