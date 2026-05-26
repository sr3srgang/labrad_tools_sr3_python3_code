"""
"labjack_labrad_1.py": A labjack to record RossRAD pulse sequence in real time.
Detailed role TBD.
"""
from ._device import Device as BaseDevice
from labjack_server.Labjack_class._ljm_aux import LabJackDeviceTypeEnum, LabJackConnectionTypeEnum
import json
from pathlib import Path

import numpy as np
import h5py

# labjack configuration for connection
# to be called by server.LabJackDeviceServer and then passed to devices._device.Device.initialize() 
# which will be called by server.LabJackDeviceServer as a DeviceServer.
DEVICE_CONFIG = {
    "device_type": LabJackDeviceTypeEnum.T7,
    "connection_type": LabJackConnectionTypeEnum.ETHERNET,
    "device_identifier": "192.168.1.120",
}



class Device(BaseDevice):
    DEBUG_MODE = True
    def print_debug(self, msg) -> None:
        """Print debug message if DEBUG_MODE is True."""
        if self.DEBUG_MODE:
            print(f"[DEBUG] {msg}")
            
    def __init__(self) -> None:
        super().__init__()
        
        # get device name from this script file name
        self.DEVICE_NAME = Path(__file__).name.rsplit(".", 1)[0]
        self.print_debug(f"DEVICE_NAME = {self.DEVICE_NAME}")
            
    def initialize(self, config) -> None:
        self.print_debug("initialize() called.")
        super().initialize(config)
        self.print_debug("_device.initialize() ran.")
        
        # >>>>> UNIT-SPECIFIC INITIALIZATION >>>>>
        
        self.print_debug(f"EXPERIMENT_DATA_PATH = {self.EXPERIMENT_DATA_PATH}")
        
        # configure labjack device
        
        # <<<<< UNIT-SPECIFIC INITIALIZATION <<<<<
        
        
    def test_method(self, *args, **kwargs) -> str:
        """Test method to check if the device is working."""
        msg = "Test method called!"
        msg += "\nArguments: " + str(args)
        msg += "\nKeyword arguments: " + str(kwargs)
        print(msg)
        return msg
    
    def test_labrad_client(self, *args, **kwargs):
        cxn = self.server.client
        msg = str(cxn)
        print(msg)
        return msg
    
    def _get_experiment_info(self) -> dict:
        """
        Get the experiment info of the current shot.
        """
        experiment_info = {}
        cxn = self.server.client
        conductor_server = getattr(cxn, 'conductor', None)
        if conductor_server is None:
            raise AttributeError("Conductor server is not found. Check if the server is running.")
        get_experiment_id = getattr(conductor_server, 'get_experiment_id', None)
        if get_experiment_id is None:
            raise AttributeError("get_experiment_id() method in conductor server is not found. Check if the server is running.")
        response_json = get_experiment_id()
        experiment_info = json.loads(response_json)
        return experiment_info
           
    def stream_pulse_sequence(self, channels: list[str], duration_s: float, sampling_rate_Hz: float) -> None:
        """
        Stream signals during the pulse sequence a shot and save it in the data folder.
        Recommended to be called via DeviceServer.call_in_thread():
        ```
        cxn.labjack_server.call(json.dumps({
        "labjack_labrad_1": { # device name
        "test_method": { # method name: 
            'args': [1, 2, 'test_arg'],
            'kwargs': {'test_key': 'test_value'},
            }, 
            }
        }))+
        ```
        """
        # >>>>> GET EXPERIMENT INFO >>>>>
        
        # get experiment info of the current shot
        experiment_info = self._get_experiment_info()
        self.print_debug(f"experiment_info = {experiment_info}")
        
        # <<<<< GET EXPERIMENT INFO <<<<<
        
        # >>>>> GET SEQUENCE INFO >>>>>
        # TBD
        # <<<<< GET SEQUENCE INFO <<<<<sss
        
        # >>>>> INFLUXDB UPLOAD PREPERATION >>>>>
        # TBD
        # <<<<< INFLUXDB UPLOAD PREPERATION <<<<<
        
        # >>>>> STREAM PULSE SEQUENCE >>>>>
        
        # start stream in
        stream_in = self.stream_in(scan_channels=channels, duration_s=duration_s, sampling_rate_Hz=sampling_rate_Hz,
                                   do_trigger=True, trigger_channel="DIO0")
        records = stream_in.records
        
        # self.print_debug(stream_in)
        
        # # dummy records for test
        # records = {
        #     'AIN0': {
        #         't': np.array([0, 0.5, 1.0]),
        #         'V': np.array([2.3, 1.2, 5.3]),
        #     },
        #     'AIN1': {
        #         't': np.array([0.25, 0.75, 1.25]),
        #         'V': np.array([-1.0, 0.38, -0.01]),
        #     },
        # }
        
        # <<<<< STREAM PULSE SEQUENCE <<<<<
        
        
        # >>>>> SAVE DATA >>>>>

        exp_rel_path = experiment_info["exp_rel_path"]
        shot_num = experiment_info["shot_num"]
        exp_path = Path(self.EXPERIMENT_DATA_PATH) / exp_rel_path
        fname = f"{shot_num}.{self.DEVICE_NAME}.hdf5"
        fpath = exp_path / fname
        
        with h5py.File(fpath, 'w') as hf:
            hf.attrs["device_name"] = self.DEVICE_NAME
            hf.attrs["device_info"] = json.dumps(self.device_info)
            
            for channel, data in records.items():
                grp = hf.create_group(channel)
                # grp.attrs["description"] = ""
                dsets = {}
                for key, array in data.items():
                    dset = grp.create_dataset(key, data=array)
                    dsets[key] = dset
                dsets["V"].attrs["unit"] = "volt"
                dsets["t"].attrs["unit"] = "second"
    
        # <<<<< SAVE DATA <<<<<
        
        
        
        
    
    # @setting(11)
    # def stream_pulse_sequence(self, c, request_json):
    #     """
    #     Stream signals during the pulse sequence a shot and save it in the data folder.
        
    #     """
    #     # Parse the JSON request
    #     request = json.loads(request_json)
    #     scan_channels, durations_s, sampling_rate = request["scan_channels"], request["durations_s"], request["sampling_rate"]
    #     self._stream_pulse_sequence(scan_channels=scan_channels, duration_s=durations_s, sampling_rate=sampling_rate)
    
    #     # get experiment info of the current shot
            
    

