import cv2, time
import numpy as np
import os
import shutil
import sys, json

LOCAL_DISPLAY_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'display_cache')
from labrad import connect
from client_tools.connection3 import connection
from PyQt5.QtGui import QPixmap
from PyQt5.QtWidgets import QMainWindow, QApplication, QLabel, QToolBar, QMenu, QLineEdit, QPushButton
from PyQt5.QtCore import QTimer, QDateTime, QObject, QThread, pyqtSignal, pyqtSlot
import data_analysis.imaging_tools as it
import warnings
from twisted.internet.defer import inlineCallbacks
from queue import Queue

try:
    from vmbpy import FrameStatus
    from vmbpy import VmbSystem as Vimba
    USING_VMBPY = True
except ImportError:
    try:
        from vimba import Vimba
        FrameStatus = None
        USING_VMBPY = False
    except Exception as exc:
        raise RuntimeError(
            "Could not load the Allied Vision camera SDK. Install the Vimba X "
            "VmbPy wheel from 'C:\\Program Files\\Allied Vision\\Vimba X\\api\\python' "
            "or set VIMBA_HOME for a legacy Vimba installation."
        ) from exc

class Stream(QObject):
    image_saved = pyqtSignal(str, object)

    def __init__(self, cam, cam_name, cxn):
        super(Stream, self).__init__()
        self.cam = cam
        self.cam_name = cam_name
        self.paths = Queue()
        self.cxn = cxn
        self.complete_frames = 0
        self.incomplete_frames = 0
        self.archive_warnings = 0

    def replace_pending_paths(self, paths):
        self.paths = Queue()
        for path in paths:
            self.paths.put_nowait(path)
        
    @pyqtSlot()
    def start_stream(self):
        with Vimba.get_instance() as vimba:
            cam = self.cam
            with cam:
                try:
                    self.configure_stream(cam)
                    handler = self.vmbpy_handler if USING_VMBPY else self.handler
                    cam.start_streaming(handler, buffer_count=10)
                    while True:
                        time.sleep(1)
                finally:
                    cam.stop_streaming()

    def configure_stream(self, cam):
        for stream in cam.get_streams():
            self.run_stream_command(stream, 'GVSPAdjustPacketSize', wait=True)
            self.set_stream_feature(stream, 'StreamBufferHandlingMode', 'NewestOnly')
            self.print_stream_feature(stream, 'GVSPPacketSize')
            self.print_stream_feature(stream, 'GVSPHostReceiveBufferSize')

    def run_stream_command(self, stream, feature_name, wait=False):
        try:
            command = getattr(stream, feature_name)
            command.run()
            if wait:
                deadline = time.time() + 5.0
                while not command.is_done() and time.time() < deadline:
                    time.sleep(0.05)
            print('{} command run'.format(feature_name))
        except Exception as exc:
            print('Could not run {}: {}'.format(feature_name, exc))

    def set_stream_feature(self, stream, feature_name, value):
        try:
            getattr(stream, feature_name).set(value)
            print('{} set to {}'.format(feature_name, value))
        except Exception as exc:
            print('Could not set {} to {}: {}'.format(feature_name, value, exc))

    def print_stream_feature(self, stream, feature_name):
        try:
            print('{}: {}'.format(feature_name, self.feature_value_to_text(getattr(stream, feature_name).get())))
        except Exception as exc:
            print('Could not read {}: {}'.format(feature_name, exc))
                    
    def vmbpy_handler(self, cam, stream, frame):
        self.handle_frame(cam, frame)

    def handler(self, cam, frame):
        self.handle_frame(cam, frame)

    def handle_frame(self, cam, frame):
        frame_status = self.feature_value_to_text(frame.get_status()) if hasattr(frame, 'get_status') else 'n/a'
        if FrameStatus is not None and frame.get_status() != FrameStatus.Complete:
            self.incomplete_frames += 1
            if self.incomplete_frames <= 5 or self.incomplete_frames % 20 == 0:
                print('Skipping incomplete frame {}: {}'.format(self.incomplete_frames, frame_status))
            cam.queue_frame(frame)
            return
        if not self.paths.empty():
            self.complete_frames += 1
            queue_size = self.paths.qsize()
            '''
            if self.paths.qsize() > 10:
                print("QUEUE OVERFULL!! DUMPING")
                while not self.paths.empty():
                    print("Dumping " + self.paths.get_nowait())
            '''
            this_path = self.paths.get_nowait()
            image = frame.as_opencv_image()
            settings = self.get_camera_settings(cam)
            settings.update(self.get_stream_settings(cam))
            settings['frame_status'] = frame_status
            settings['frame_id'] = self.feature_value_to_text(frame.get_id()) if hasattr(frame, 'get_id') else 'n/a'
            settings['frame_timestamp'] = self.feature_value_to_text(frame.get_timestamp()) if hasattr(frame, 'get_timestamp') else 'n/a'
            settings['server_full_sum'] = int(np.sum(image.astype(np.int64)))
            # Always save to local display cache (C: drive, same machine as NiceGUI client)
            os.makedirs(LOCAL_DISPLAY_DIR, exist_ok=True)
            local_path = os.path.join(LOCAL_DISPLAY_DIR, self.cam_name + '.png')
            local_temp_path = local_path + '.tmp.png'
            if cv2.imwrite(local_temp_path, image):
                os.replace(local_temp_path, local_path)
            else:
                print('WARNING: local display write failed for {}'.format(local_path))
            display_path = local_path
            # Best-effort save to data archive path (H: network share)
            try:
                os.makedirs(os.path.dirname(this_path), exist_ok=True)
                if os.path.exists(this_path):
                    os.chmod(this_path, 0o666)
                    os.remove(this_path)
                if cv2.imwrite(this_path, image):
                    display_path = this_path  # prefer archive path when it works
                else:
                    self.archive_warnings += 1
                    if self.archive_warnings <= 5 or self.archive_warnings % 20 == 0:
                        print('WARNING: archive write failed for {}, displaying from local cache'.format(this_path))
            except Exception as e:
                self.archive_warnings += 1
                if self.archive_warnings <= 5 or self.archive_warnings % 20 == 0:
                    print('WARNING: archive save error {}: {}'.format(self.archive_warnings, e))
            if self.complete_frames <= 5 or self.complete_frames % 20 == 0:
                print(
                    '{} frame {} status={} queue={} sum={:.6e}'.format(
                        self.cam_name,
                        settings.get('frame_id', self.complete_frames),
                        frame_status,
                        queue_size,
                        settings['server_full_sum'],
                    )
                )
            self.image_saved.emit(display_path, settings)
            #self.cxn.camera._send_update({self.cam + '_display': [this_path]})
        cam.queue_frame(frame)

    def get_camera_settings(self, cam):
        settings = {
            'camera_name': self.cam_name,
            'camera_id': cam.get_id(),
        }
        for feature_name in [
            'TriggerSource',
            'TriggerActivation',
            'TriggerSelector',
            'TriggerMode',
            'AcquisitionMode',
            'ExposureMode',
            'ExposureTime',
            'ExposureAuto',
            'Gain',
            'GainAuto',
            'BlackLevel',
            'Gamma',
            'BlackLevelAuto',
            'PixelFormat',
            'StreamBytesPerSecond',
            'BandwidthControlMode',
        ]:
            try:
                settings[feature_name] = self.feature_value_to_text(getattr(cam, feature_name).get())
            except Exception:
                settings[feature_name] = 'n/a'
        return settings

    def get_stream_settings(self, cam):
        settings = {}
        try:
            stream = cam.get_streams()[0]
        except Exception:
            return settings

        for feature_name in [
            'GVSPPacketSize',
            'GVSPHostReceiveBufferSize',
            'StatPacketReceived',
            'StatPacketMissed',
            'StatPacketErrors',
            'StatPacketRequested',
            'StatPacketResent',
            'FramePacketStatisticsCounter',
        ]:
            try:
                settings[feature_name] = self.feature_value_to_text(getattr(stream, feature_name).get())
            except Exception:
                settings[feature_name] = 'n/a'
        return settings

    def feature_value_to_text(self, value):
        if hasattr(value, 'get_name'):
            try:
                return value.get_name()
            except Exception:
                pass
        return str(value)


        

class Camera(QMainWindow):
    
    def __init__(self, cam_name, cam_id):
        super(Camera, self).__init__()
        self.cam_name = cam_name
        #Used to set camera to whatever gain should be when it comes online:
        self.gain_name = cam_name + '_gain'
        self.at_init = True
        self.default_gain = 40
        
        self.update_gain_name = 'update_' + cam_name + '_gain'
        self.cam_id = cam_id
        self.update_id = np.random.randint(0, 2**31 - 1)
        self.path_update_count = 0
        self.connect_to_labrad()
        self.init_camera()
        
        #Starting async thread for camera stream
        self.stream = self.start_streaming()
            
    #Labrad connection:
    @inlineCallbacks    
    def connect_to_labrad(self):
        #self.cxn = connect(name=self.name)
        self.cxn = connection()
        yield self.cxn.connect(name = 'camera')
        print('connected to labrad')
        server = yield self.cxn.get_server('camera')
        self.server = server
        print('got camera server')
        yield server.signal__update(self.update_id)
        yield server.addListener(listener = self.receive_update, source=None, ID=self.update_id)
        print('connected!')
        
    def receive_update(self, c, update_json):
        update = json.loads(update_json)
        for key, value in update.items():
            if key == self.cam_name:
                self.path_update_count += 1
                if self.path_update_count <= 5 or self.path_update_count % 20 == 0:
                    print('{} queued {} path(s)'.format(self.cam_name, len(value)))
                self.stream.replace_pending_paths(value)
            '''
            #Rough draft for setting gain:
            
            if key == self.update_gain_name:
                print('UPDATE')
                print(key, value)
                self.set_gain(int(value))
            if key == self.gain_name:
                if self.at_init:
                    print(key, value)
                    if value is None:
                        value = 40
                    self.set_gain(int(value))
                    self.at_init = False
            '''
            if key == 'reset':
                print('RESET CALLED')
                self.stream.paths = Queue()

    def init_camera(self):
        with Vimba.get_instance() as vimba:
            all_cam = vimba.get_all_cameras()
            print(all_cam)
            found_cam = False
            for cam in all_cam:
                if cam.get_id() == self.cam_id:
                    found_cam = True
                    break
            if not found_cam:
                raise ValueError('Camera not found!!')
            self.this_camera = cam
            print(self.this_camera.get_id())
            
            with cam:
                self.set_camera_feature(cam, 'GainAuto', 'Off')
                self.set_camera_feature(cam, 'Gain', 30.0)
                self.set_camera_feature(cam, 'ExposureAuto', 'Off')
                self.set_camera_feature(cam, 'BlackLevelAuto', 'Off')
                self.set_camera_feature(cam, 'BlackLevel', 0.0)
                self.set_camera_feature(cam, 'Gamma', 1.0)
                self.set_camera_feature(cam, 'BandwidthControlMode', 'StreamBytesPerSecond')
                self.set_camera_feature(cam, 'StreamBytesPerSecond', 10000000)
                cam.TriggerSource.set('Line1')
                cam.TriggerActivation.set('RisingEdge')
                cam.TriggerSelector.set('FrameStart')
                cam.TriggerMode.set('On')
                cam.AcquisitionMode.set('Continuous')
                cam.ExposureMode.set('TriggerWidth')

    def set_camera_feature(self, cam, feature_name, value):
        try:
            getattr(cam, feature_name).set(value)
            print('{} set to {}'.format(feature_name, value))
        except Exception as exc:
            print('Could not set {} to {}: {}'.format(feature_name, value, exc))

    def start_streaming(self):
        stream = Stream(self.this_camera, self.cam_name, self.cxn)
        self.thread = QThread(self)
        stream.moveToThread(self.thread)
        stream.image_saved.connect(self.notify_image_saved)
        self.thread.started.connect(stream.start_stream)
        self.thread.start()
        return stream

    @inlineCallbacks
    def notify_image_saved(self, path, settings):
        yield self.server.record(self.cam_name + '_display', [path, json.dumps(settings)])
        
    def set_gain(self, gain_val):
        with Vimba.get_instance() as vimba:
            with self.this_camera as cam:
                cam.Gain.set(gain_val)
