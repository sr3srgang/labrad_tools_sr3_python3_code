# Oven Controller Supervisor Config

Copy `oven_controller.conf` into `C:\supervisor\conf.d`:

```powershell
Copy-Item C:\Users\Ye-Lab\labrad_tools\oven\supervisor_conf\oven_controller.conf C:\supervisor\conf.d\
```

Reload Supervisor:

```powershell
C:\Users\Ye-Lab\AppData\Local\Programs\Python\Python312\Scripts\supervisorctl.exe -c C:\supervisor\supervisord.conf reread
C:\Users\Ye-Lab\AppData\Local\Programs\Python\Python312\Scripts\supervisorctl.exe -c C:\supervisor\supervisord.conf update
C:\Users\Ye-Lab\AppData\Local\Programs\Python\Python312\Scripts\supervisorctl.exe -c C:\supervisor\supervisord.conf status
```
