
from pathlib import Path
import importlib
from device_server.server import DeviceServer

class LabJackDeviceServer(DeviceServer):
    name = 'labjack_server'
    autostart = False

    def initServer(self):
        super().initServer()
        devices_path = Path(__file__).parent / 'devices'
        device_modules = [
            f.stem for f in devices_path.glob("*.py")
            if not f.name.startswith('_')
        ]
        
        config_map = {}
        for dev_name in device_modules:
            module_path = '{}.devices.{}'.format(self.name, dev_name)
            module = importlib.import_module(module_path)
            config_map[dev_name] = module.DEVICE_CONFIG
        self._initialize_devices(request=config_map)

if __name__ == "__main__":
    from labrad import util
    util.runServer(LabJackDeviceServer())
