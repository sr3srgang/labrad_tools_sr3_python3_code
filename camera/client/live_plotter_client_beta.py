import datetime

import matplotlib.dates as mdates
import matplotlib.pyplot as plt
import numpy as np
from PyQt5.QtWidgets import QComboBox, QDialog, QGridLayout, QLabel, QSizePolicy, QSpinBox
from matplotlib.backends.backend_qt5agg import FigureCanvasQTAgg as FigureCanvas
from matplotlib.backends.backend_qt5agg import NavigationToolbar2QT as NavigationToolbar

import data_analysis.imaging_tools as it


class MplCanvas(FigureCanvas):
    def __init__(self):
        fig, ax = plt.subplots(1)
        self.fig = fig
        self.ax = ax
        self.fig.set_tight_layout(True)
        FigureCanvas.__init__(self, self.fig)
        self.setMinimumSize(640, 300)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)


class LivePlotter(QDialog):
    def set_class_vars(self):
        self.script = it.fig_plotter
        self.times = []
        self.live_data = []
        self.range_seconds = 60
        self.title = 0

    def __init__(self, parent):
        super(LivePlotter, self).__init__()
        self.parent = parent
        self.set_class_vars()
        self.populate()

    def populate(self):
        self.setWindowTitle('Live plotter')
        self.canvas = MplCanvas()
        self.nav = NavigationToolbar(self.canvas, self)
        self.nav.addAction('Reset', self.reset_opt)
        self.nav.addSeparator()
        self.nav.addAction('1 min', lambda: self.set_range(60))
        self.nav.addAction('5 min', lambda: self.set_range(5 * 60))
        self.nav.addAction('15 min', lambda: self.set_range(15 * 60))
        self.nav.addAction('All', lambda: self.set_range(None))
        self.nav.addSeparator()
        self.nav.addWidget(QLabel('Window: '))
        self.range_value = QSpinBox()
        self.range_value.setRange(1, 24 * 60)
        self.range_value.setValue(1)
        self.range_value.setMinimumWidth(70)
        self.nav.addWidget(self.range_value)
        self.range_unit = QComboBox()
        self.range_unit.addItems(['min', 'sec', 'hr'])
        self.nav.addWidget(self.range_unit)
        self.nav.addAction('Apply', self.apply_custom_range)

        self.layout = QGridLayout()
        self.layout.setSpacing(0)
        self.layout.setContentsMargins(0, 0, 0, 0)
        self.layout.addWidget(self.nav)
        self.layout.addWidget(self.canvas)
        self.setLayout(self.layout)

        self.resize(820, 430)
        self.setMinimumSize(700, 360)

    def reset_opt(self):
        self.times = []
        self.live_data = []
        self.title = 0
        self.redraw()

    def set_range(self, seconds):
        self.range_seconds = seconds
        if seconds is not None:
            self.update_range_controls(seconds)
        self.redraw()

    def update_range_controls(self, seconds):
        if seconds % 3600 == 0:
            self.range_value.setValue(max(1, seconds // 3600))
            self.range_unit.setCurrentText('hr')
        elif seconds % 60 == 0:
            self.range_value.setValue(max(1, seconds // 60))
            self.range_unit.setCurrentText('min')
        else:
            self.range_value.setValue(seconds)
            self.range_unit.setCurrentText('sec')

    def apply_custom_range(self):
        value = self.range_value.value()
        unit = self.range_unit.currentText()
        if unit == 'hr':
            seconds = value * 3600
        elif unit == 'min':
            seconds = value * 60
        else:
            seconds = value
        self.set_range(seconds)

    def live_plot(self):
        roi = self.get_ROI()
        this_shot = self.script(self.parent.file_to_show, roi)
        self.title = this_shot
        self.times.append(datetime.datetime.now())
        self.live_data.append(this_shot)
        self.trim_old_data()
        return this_shot

    def trim_old_data(self):
        if self.range_seconds is None or not self.times:
            return
        cutoff = datetime.datetime.now() - datetime.timedelta(seconds=self.range_seconds)
        keep = [i for i, t in enumerate(self.times) if t >= cutoff]
        self.times = [self.times[i] for i in keep]
        self.live_data = [self.live_data[i] for i in keep]

    def get_ROI(self):
        xlim = self.parent.canvas.ax.get_xlim()
        ylim = self.parent.canvas.ax.get_ylim()
        ROI_exact = [xlim[0], ylim[0], xlim[1] - xlim[0], ylim[1] - ylim[0]]
        return [int(x) for x in ROI_exact]

    def redraw(self):
        self.trim_old_data()
        self.canvas.ax.clear()
        self.canvas.ax.set_facecolor('white')
        self.canvas.ax.grid(True, alpha=0.25)
        self.canvas.ax.set_xlabel('Time')
        self.canvas.ax.set_ylabel('Counts')

        if self.times:
            self.canvas.ax.plot(self.times, self.live_data, 'o-', markersize=4)
            if self.range_seconds is not None:
                now = datetime.datetime.now()
                self.canvas.ax.set_xlim(now - datetime.timedelta(seconds=self.range_seconds), now)
            self.canvas.ax.xaxis.set_major_formatter(mdates.DateFormatter('%H:%M:%S'))
            self.canvas.fig.autofmt_xdate()
            latest = self.live_data[-1]
            self.canvas.ax.set_title('Latest: {:.3e}'.format(latest))
        else:
            self.canvas.ax.set_title('Waiting for frames')

        self.canvas.draw()

    def show_window(self):
        self.live_plot()
        self.redraw()
