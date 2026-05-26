# Horizontal MOT Camera Supervisor Configs

These Supervisor configs add the horizontal MOT camera server and the NiceGUI
camera viewer to `C:\supervisor\conf.d` so they can be controlled from
Supervisor/Multivisor.

Both are configured with `autostart=false`, so adding them does not
automatically start the camera hardware or web UI. Start them from Multivisor
or with `supervisorctl` when needed.
