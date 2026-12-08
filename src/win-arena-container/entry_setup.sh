#!/bin/bash

echo "Starting WinArena VM..."

# -nodefaults in the base image removes the guest sound card. A null host
# backend still exposes a real Windows render endpoint for WASAPI/Live Captions;
# it needs neither a host sound device nor PulseAudio in a headless worker.
# Keep an explicitly supplied audio configuration intact.
if [[ " ${ARGUMENTS:-} " != *"-audiodev "* && " ${ARGUMENTS:-} " != *"-audio "* && " ${ARGUMENTS:-} " != *"-soundhw "* ]]; then
  export ARGUMENTS="${ARGUMENTS:-} -audiodev driver=none,id=waa_audio -device intel-hda,id=waa_hda -device hda-duplex,audiodev=waa_audio"
fi

# Start the VM script in the background
cd / # Fix for Azure ML Job not using the correct root path
bash /start_vm.sh &

# Wait for the VM to start up
while true; do
  # Send a GET request to the specified URL
  response=$(curl --write-out '%{http_code}' --silent --output /dev/null 20.20.20.21:5000/probe)

  # If the response code is 200 (HTTP OK), break the loop
  if [ $response -eq 200 ]; then
    break
  fi

  echo "Waiting for a response from the windows server. This might take a while..."

  # Wait for a while before the next attempt
  sleep 5
done

echo "VM is up and running, and the Windows Arena Server is ready to use!"

if [ -f /shared/on-logon.ps1 ]; then
  echo "Syncing dev WinArena server files into Windows C:\\oem..."
  python3 - <<'PY' || exit $?
import requests
import time

base = "http://20.20.20.21:5000"
script = r"""
$ErrorActionPreference = 'Stop'
New-Item -ItemType Directory -Path 'C:\oem\server' -Force | Out-Null
Copy-Item -Path '\\host.lan\Data\on-logon.ps1' -Destination 'C:\oem\on-logon.ps1' -Force
(Get-Content 'C:\oem\on-logon.ps1') -replace '^\$scriptFolder\s*=.*', '$scriptFolder = ''C:\oem''' | Set-Content 'C:\oem\on-logon.ps1'
# Copy other files first; main.py may trigger Flask's reloader.
Get-ChildItem -LiteralPath '\\host.lan\Data\server' -File | Where-Object { $_.Name -ne 'main.py' -and $_.Extension -in '.py', '.png', '.txt' } | Copy-Item -Destination 'C:\oem\server' -Recurse -Force
$source = '\\host.lan\Data\server\main.py'
$target = 'C:\oem\server\main.py'
Copy-Item -LiteralPath $source -Destination $target -Force
# Copy-Item can preserve timestamps; explicitly advance the mtime to wake
# a running development reloader watching the local copy.
[System.IO.File]::SetLastWriteTimeUtc($target, [DateTime]::UtcNow)
"""
command = ["powershell", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-Command", script]
for attempt in range(1, 6):
    try:
        response = requests.post(base + "/execute", json={"command": command}, timeout=(10, 120))
        response.raise_for_status()
        payload = response.json()
        if payload.get("status") != "success" or payload.get("returncode") != 0:
            raise SystemExit(f"Failed to sync dev files into C:\\oem: {payload}")
        break
    except (requests.RequestException, ValueError) as exc:
        if attempt == 5:
            raise SystemExit(f"Dev file sync failed after {attempt} attempts: {exc}")
        print(f"Windows server connection interrupted during dev file sync ({attempt}/5); retrying.", flush=True)
        time.sleep(5)

print("Synced dev WinArena server files into Windows C:\\oem.", flush=True)
PY
fi

# Fail before a task starts if the environment cannot provide an audio output
# endpoint. Merely enabling the captions preference would otherwise mask this.
python3 - <<'PY'
import requests
import time

command = ["powershell", "-NoProfile", "-NonInteractive", "-Command", r"""
$ErrorActionPreference = 'Stop'
Start-Service AudioEndpointBuilder
Start-Service Audiosrv
$endpoints = @(Get-PnpDevice -Class AudioEndpoint -PresentOnly -ErrorAction SilentlyContinue |
    Where-Object { $_.Status -eq 'OK' -and $_.InstanceId -like 'SWD\MMDEVAPI\{0.0.0.*' })
if ($endpoints.Count -lt 1) { throw 'No active Windows audio render endpoint' }
$endpoints | Select-Object FriendlyName, Status | ConvertTo-Json -Compress
"""]
last_error = ""
for attempt in range(12):
    try:
        response = requests.post("http://20.20.20.21:5000/execute",
                                 json={"command": command}, timeout=(5, 30))
        response.raise_for_status()
        payload = response.json()
        if payload.get("status") == "success" and payload.get("returncode") == 0:
            print("Windows audio render endpoint ready: " + payload.get("output", "").strip())
            break
        last_error = payload.get("error") or str(payload)
    except (requests.RequestException, ValueError) as exc:
        last_error = str(exc)
    time.sleep(5)
else:
    raise SystemExit("Windows audio preflight failed before task execution: " + last_error)
PY
