import sys, json, time, os
from shutil import copyfile
import numpy as np
from client_tools.connection3 import connection
from PyQt5 import QtGui, QtCore
from PyQt5.QtWidgets import QDialog, QFormLayout, QGridLayout, QGroupBox, QHBoxLayout, QLabel, QLineEdit, QSizePolicy, QVBoxLayout
from PyQt5.QtCore import QTimer, QDateTime
import data_analysis.imaging_tools as it
import warnings
from camera.client.live_plotter_client_beta import LivePlotter
from twisted.internet.defer import inlineCallbacks

from matplotlib.backends.backend_qt5agg import FigureCanvasQTAgg as FigureCanvas
from matplotlib.backends.backend_qt5agg import NavigationToolbar2QT as NavigationToolbar
from matplotlib.figure import Figure
import matplotlib.pyplot as plt
from influxdb.influxdb_write import write_influxdb
import cv2
#from client_tools.connection import connection

class MplCanvas(FigureCanvas):
    def __init__(self):
        fig, ax = plt.subplots(1)
        self.fig = fig
        self.fig.set_facecolor('k')
        self.ax = ax

        self.fig.set_tight_layout(True)

        FigureCanvas.__init__(self, self.fig)
        self.setMinimumSize(800, 520)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)

class CameraGui(QDialog):
    def set_vars(self):
        self.camera = 'horizontal_mot'
        self.display_key = self.camera + '_display'
        self.name = self.camera
        self.fluorescence_mode = True
        self.update_id = np.random.randint(0, 2**31 - 1)
        self.ROI = None
        self.no_lim = True
        self.camera_settings = {}
        self.latest_counts = None
        self.latest_file = ''
        self.latest_update = ''
        self.image_shape = ''
        self.client_full_sum = None
    
    def __init__(self):
        super(CameraGui, self).__init__(None)
        self.set_vars()
        self.connect_to_labrad()
        self.populate()
        self.Plotter = LivePlotter(self)
        

    def populate(self):
        self.setWindowTitle(self.name)
        self.canvas = MplCanvas()
        
        self.nav = NavigationToolbar(self.canvas, self)
        #select_cam = self.nav.addAction('&Select camera')
        #select_cam.addAction('horizontal mot')
        #select_cam.addAction('vertical mot (cavity)')
        self.nav.addAction('Launch live plotter', self.launch_plotter)
        self.settings_group = self.create_settings_panel()
          
        self.layout = QVBoxLayout()
        self.layout.setSpacing(0)
        self.layout.setContentsMargins(6, 6, 6, 6)
        
        self.layout.addWidget(self.nav)
        content = QHBoxLayout()
        content.addWidget(self.canvas, 1)
        content.addWidget(self.settings_group)
        self.layout.addLayout(content)

        self.setLayout(self.layout)
        self.resize(1240, 760)
        self.setMinimumSize(980, 620)

    def create_settings_panel(self):
        group = QGroupBox('Camera Settings')
        group.setFixedWidth(340)
        form = QFormLayout()
        form.setFieldGrowthPolicy(QFormLayout.AllNonFixedFieldsGrow)

        self.status_fields = {}
        for label, key in [
            ('Camera', 'camera_name'),
            ('Camera ID', 'camera_id'),
            ('Trigger source', 'TriggerSource'),
            ('Trigger mode', 'TriggerMode'),
            ('Trigger activation', 'TriggerActivation'),
            ('Acquisition mode', 'AcquisitionMode'),
            ('Exposure mode', 'ExposureMode'),
            ('Exposure time', 'ExposureTime'),
            ('Exposure auto', 'ExposureAuto'),
            ('Gain', 'Gain'),
            ('Gain auto', 'GainAuto'),
            ('Frame status', 'frame_status'),
            ('Frame ID', 'frame_id'),
            ('Packet size', 'GVSPPacketSize'),
            ('Packets missed', 'StatPacketMissed'),
            ('Packet errors', 'StatPacketErrors'),
            ('Packets resent', 'StatPacketResent'),
            ('Black level', 'BlackLevel'),
            ('Black level auto', 'BlackLevelAuto'),
            ('Gamma', 'Gamma'),
            ('Pixel format', 'PixelFormat'),
            ('Bandwidth mode', 'BandwidthControlMode'),
            ('Stream B/s', 'StreamBytesPerSecond'),
            ('Latest counts', 'latest_counts'),
            ('Server full sum', 'server_full_sum'),
            ('Client full sum', 'client_full_sum'),
            ('Last update', 'latest_update'),
            ('ROI', 'roi'),
            ('Image shape', 'image_shape'),
            ('File', 'latest_file'),
        ]:
            field = QLineEdit()
            field.setReadOnly(True)
            field.setMinimumWidth(190)
            self.status_fields[key] = field
            form.addRow(QLabel(label), field)

        group.setLayout(form)
        return group
        
    #Labrad connection:
    @inlineCallbacks    
    def connect_to_labrad(self):
        #self.cxn = connect(name=self.name)
        self.cxn = connection()
        yield self.cxn.connect(name = 'camera viewer')
        server = yield self.cxn.get_server('camera')
        yield server.signal__update(self.update_id)
        yield server.addListener(listener = self.receive_update, source=None, ID=self.update_id)
        print('connected')
        
    def receive_update(self, c, update_json):
        update = json.loads(update_json)
        for key, value in update.items():
            if key == self.display_key:
                if self.fluorescence_mode:
                    if not (('exc' in value[0]) or ('background' in value[0])):
                        print(value)
                        self.camera_settings = self.parse_camera_settings(value)
                        if 'gnd' in value[0]:
                            print(value[0])
                            str_end = '_fluorescence.png'
                            keyword = 'vertical_mot_fluor_'
                            split_str = value[0].partition(str_end)
                            parse_name = split_str[0].partition(keyword)
                            print(parse_name)
                            beginning = parse_name[0]
                            shot_num = int(parse_name[-1])
                            offset = 3
                            mod_shot = shot_num - offset
                            new_path = beginning + keyword + str(mod_shot) + str_end
                            print(new_path)
                            self.file_to_show = new_path#value[0]
                        else:
                            self.file_to_show = value[0]
                        print(self.file_to_show)
                        self.latest_file = self.file_to_show
                        self.latest_update = time.strftime('%H:%M:%S')
                        
                        if not self.wait_for_image_readable(self.file_to_show):
                            print('Image file was not ready: {}'.format(self.file_to_show))
                            return

                        self.show_window()
                        self.Plotter.show_window()
                        self.latest_counts = self.Plotter.title
                        self.update_status_fields()
                        self.update_title()
                        self.canvas.draw()
                        
                        try:
                            write_influxdb('mot_fluro',self.Plotter.title)
                        except:
                            print('InfluxDB server not happy.')
                            
                            
                            
                        

    def show_window(self):
        #try:
            if not self.no_lim:
                xlim = self.canvas.ax.get_xlim()
                ylim = self.canvas.ax.get_ylim()
            else:
                xlim = None
                ylim = None
            #self.canvas.ax.clear() #MOVED to after attempt to load fig
            it.fig_gui_window_ROI(self.file_to_show, self.canvas.ax, xlim, ylim)
            if not self.no_lim:
                self.canvas.ax.set_xlim(xlim)
                self.canvas.ax.set_ylim(ylim)
            else:
                self.no_lim = False
            print(self.canvas.ax.get_xlim())
            self.update_title()
            self.canvas.draw()
            print('redrawn')
        #except:
            #self.no_lim = True
            #print('Error loading file: not refreshed')

    def update_title(self):
        if hasattr(self.Plotter, 'title'):
            self.canvas.ax.set_title("{:.3e}".format(self.Plotter.title), color = 'w', y = .85, size = 42)

    def parse_camera_settings(self, value):
        if len(value) < 2:
            return {}
        try:
            return json.loads(value[1])
        except Exception:
            return {}

    def update_status_fields(self):
        values = dict(self.camera_settings)
        values['latest_counts'] = '' if self.latest_counts is None else '{:.6e}'.format(self.latest_counts)
        values['server_full_sum'] = self.format_count(values.get('server_full_sum'))
        values['client_full_sum'] = self.format_count(self.client_full_sum)
        values['latest_update'] = self.latest_update
        values['latest_file'] = self.latest_file
        values['image_shape'] = self.image_shape
        try:
            values['roi'] = str(self.Plotter.get_ROI())
        except Exception:
            values['roi'] = ''

        for key, field in self.status_fields.items():
            field.setText(str(values.get(key, '')))

    def format_count(self, value):
        if value in [None, '']:
            return ''
        try:
            return '{:.6e}'.format(float(value))
        except Exception:
            return str(value)

    def wait_for_image_readable(self, path, timeout=5.0):
        deadline = time.time() + timeout
        while time.time() < deadline:
            image = cv2.imread(path, 0)
            if image is not None:
                self.image_shape = '{} x {}'.format(image.shape[1], image.shape[0])
                self.client_full_sum = int(np.sum(image.astype(np.int64)))
                return True
            time.sleep(0.05)
        return False
        
    def launch_plotter(self):
        self.Plotter.show()
