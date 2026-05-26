$ErrorActionPreference = 'SilentlyContinue'

$Root = Split-Path -Parent $MyInvocation.MyCommand.Path
$LogDir = Join-Path $Root 'logs'
New-Item -ItemType Directory -Path $LogDir -Force | Out-Null
$Log = Join-Path $LogDir 'cavity_clock_watchdog.log'

function Write-WatchLog($Message) {
    $Stamp = Get-Date -Format 'yyyy-MM-dd HH:mm:ss'
    Add-Content -Path $Log -Value "$Stamp $Message"
}

Write-WatchLog 'watchdog started; waiting for /api/cavity-clock/state'

while ($true) {
    $Found = $false
    foreach ($Port in 8082..8105) {
        try {
            $State = Invoke-RestMethod -Uri "http://127.0.0.1:$Port/api/cavity-clock/state" -TimeoutSec 2
            if ($null -ne $State -and $null -ne $State.connected) {
                $Found = $true
                if ($State.last_error -and $State.last_error.Trim().Length -gt 0) {
                    Write-WatchLog "error detected on port $Port`: $($State.message)"
                    Write-WatchLog $State.last_error

                    $Line = netstat -ano | Select-String ":$Port" | Select-String 'LISTENING' | Select-Object -First 1
                    if ($Line) {
                        $PidText = ($Line.ToString().Trim() -split '\s+')[-1]
                        Write-WatchLog "stopping Cavity Clock Viewer pid $PidText on port $Port"
                        Stop-Process -Id ([int]$PidText) -Force
                        Write-WatchLog 'stopped viewer after error'
                    } else {
                        Write-WatchLog "could not find listening PID for port $Port"
                    }
                    exit 0
                }
                break
            }
        } catch {
        }
    }
    Start-Sleep -Seconds 2
}
