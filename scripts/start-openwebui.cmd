@echo off
rem Open WebUI on http://localhost:8080 - reachable from this machine only.
rem Double-click to start; close the window to stop. First-run setup: see README.md.
rem
rem Accounts, chats, settings and the secret key are stored OUTSIDE the repository,
rem in %LOCALAPPDATA%\open-webui (override with OPEN_WEBUI_HOME).

setlocal
if not defined OPEN_WEBUI_HOME set "OPEN_WEBUI_HOME=%LOCALAPPDATA%\open-webui"
if not exist "%OPEN_WEBUI_HOME%" mkdir "%OPEN_WEBUI_HOME%"
rem open-webui writes .webui_secret_key to the working directory.
cd /d "%OPEN_WEBUI_HOME%"
if not defined DATA_DIR set "DATA_DIR=%OPEN_WEBUI_HOME%\data"

rem Model server, read on FIRST start only; change it later in Admin Settings > Connections.
rem SSH tunnel: http://127.0.0.1:11435    Tailscale: http://gpu-pod:11434
if not defined OLLAMA_BASE_URL set "OLLAMA_BASE_URL=http://127.0.0.1:11435"

rem Opt out of third-party library telemetry.
set "SCARF_NO_ANALYTICS=true"
set "DO_NOT_TRACK=true"
set "ANONYMIZED_TELEMETRY=false"

set "OPEN_WEBUI_EXE=%USERPROFILE%\.local\bin\open-webui.exe"
if not exist "%OPEN_WEBUI_EXE%" (
  echo Open WebUI is not installed. Install it with:
  echo     uv tool install --python 3.12 open-webui
  pause
  exit /b 1
)

rem 127.0.0.1 instead of the default 0.0.0.0: not reachable from the local network.
"%OPEN_WEBUI_EXE%" serve --host 127.0.0.1 --port 8080
