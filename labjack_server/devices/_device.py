"""
The base class for LabJack devices defined in the devices/ folder.
The associated DeviceServer-inherited server instace is defined in server.py and
is assigned in this instance as self.server, dynamically assigned in DeviceServer._initialize_device().
Example usage:
    labrad client initiated in the device server instance can nbe called via self.server.client (as a ThreadedServer).
    ```
    cxn = self.server.client
    ```
"""
from labrad.server import setting

from labjack_server.Labjack_class.labjack_device import LabJackDevice
from labjack_server.Labjack_class._ljm_aux import LabJackDeviceTypeEnum, LabJackConnectionTypeEnum

import json
from enum import Enum

class Device(LabJackDevice):
    autostart = False  # Don't auto-connect before config
    DEVICE_NAME = None # to be set as script file names in the device-specific classes:  
    
    EXPERIMENT_DATA_PATH = "H:\data\data" # in suki
    

    def __init__(self):
        # Don't call LabJackDevice.__init__ yet!
        self._initialized = False

    def initialize(self, config: dict) -> None:
        device_type = config.get('device_type', LabJackDeviceTypeEnum.T7)
        connection_type = config.get('connection_type', LabJackConnectionTypeEnum.ETHERNET)
        device_identifier = config['device_identifier']

        # Proper initialization of the parent class now that we have config
        super(Device, self).__init__(device_type, connection_type, device_identifier)
        self._initialized = True
        
    @property
    def device_info(self):
        """Return a dictionary of device info."""
        keys = ["device_type", "connection_type", "device_identifier", "serial_number", "IP_address", "port", "max_bytes_per_MB"]
        device_info = {}
        for key in keys:
            val = getattr(self, key, None)
            # Convert enum to string name (e.g., T7 or ETHERNET)
            if isinstance(val, Enum):
                val = val.name
            device_info[key] = val
        print("Device info:", device_info)
        return device_info    
    @property
    def device_info_json(self): return json.dumps(self.device_info)

    def get_info(self) -> dict:
        """Return device info."""
        # device_info_json = json.dumps(self.device_info)
        return self.device_info
    
    def get_info_json(self) -> str:
        """Return device info as JSON."""
        return self.device_info_json
    
    def print_hello(self) -> None:
        """Print hello message."""
        print("Hello from LabJackDevice!")