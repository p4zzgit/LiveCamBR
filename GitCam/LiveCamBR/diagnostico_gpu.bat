@echo off
cd /d "%~dp0"
echo ===== DIAGNOSTICO LIVECAMBR =====
if not exist .venv\Scripts\python.exe (
  echo Ambiente virtual nao encontrado. Execute instalar.bat primeiro.
  pause
  exit /b 1
)
.venv\Scripts\python.exe -c "import sys, onnxruntime as ort; print('Python:',sys.version); print('ONNX Runtime:',ort.__version__); print('Providers:',ort.get_available_providers())"
echo.
echo Se DmlExecutionProvider nao aparecer, a RTX 3060 nao esta sendo usada. Execute reinstalar_gpu.bat.
echo Envie uma foto desta janela para o suporte.
pause
