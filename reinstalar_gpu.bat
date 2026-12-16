@echo off
cd /d "%~dp0"
.venv\Scripts\python.exe -c "" >nul 2>nul
if errorlevel 1 (
  echo Execute instalar.bat primeiro.
  pause
  exit /b 1
)
.venv\Scripts\python.exe -m pip uninstall -y onnxruntime onnxruntime-gpu onnxruntime-directml
.venv\Scripts\python.exe -m pip install --no-cache-dir onnxruntime-directml==1.24.4
.venv\Scripts\python.exe -c "import onnxruntime as ort; print('Providers:',ort.get_available_providers())"
echo.
echo DmlExecutionProvider deve aparecer na lista para usar a GPU.
echo Se nao aparecer, atualize o driver da placa de video.
pause
