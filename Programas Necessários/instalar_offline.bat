@echo off
setlocal
cd /d "%~dp0"
set "APP=%~dp0..\LiveCamBR"
set "PKG=%~dp0bibliotecas_python"
if not exist "%APP%\requirements.txt" (
  echo Coloque esta pasta ao lado da pasta LiveCamBR.
  goto falha
)
set "PY=%LocalAppData%\Programs\Python\Python311\python.exe"
if not exist "%PY%" set "PY=%ProgramFiles%\Python311\python.exe"
if not exist "%PY%" (
  echo Instale primeiro o python-3.11.9-amd64.exe desta pasta.
  goto falha
)
"%PY%" -m venv --clear "%APP%\.venv"
if errorlevel 1 goto falha
set "VPY=%APP%\.venv\Scripts\python.exe"
"%VPY%" -m pip install --no-index --find-links "%PKG%" --upgrade pip setuptools wheel
if errorlevel 1 goto falha
"%VPY%" -m pip install --no-index --find-links "%PKG%" -r "%APP%\requirements.txt" onnxruntime-directml==1.24.4
if errorlevel 1 goto falha
if not exist "%APP%\models" mkdir "%APP%\models"
if not exist "%APP%\models\inswapper_128.onnx" copy "%~dp0modelos\inswapper_128.onnx" "%APP%\models\"
if errorlevel 1 goto falha
xcopy /y /i /d "%~dp0modelos\buffalo_l\*.onnx" "%USERPROFILE%\.insightface\models\buffalo_l\"
if errorlevel 1 goto falha
"%VPY%" -c "import cv2, insightface, onnxruntime, pyvirtualcam, PySide6.QtWidgets; print(onnxruntime.get_available_providers())"
if errorlevel 1 goto falha
echo.
echo Instalacao concluida. Execute LiveCamBR.bat na pasta LiveCamBR.
pause
exit /b 0
:falha
echo Falha na instalacao. Veja o erro acima.
pause
exit /b 1
