@echo off
setlocal
cd /d "%~dp0"
set "WINGET_OPTS=-e --source winget --accept-package-agreements --accept-source-agreements"

echo [1/6] Python 3.11 x64...
call :achar_python
if defined PYTHON goto python_ok
call :exigir_winget
if errorlevel 1 goto falha
winget install --id Python.Python.3.11 --architecture x64 %WINGET_OPTS%
call :achar_python
if defined PYTHON goto python_ok
echo Nao foi possivel instalar o Python 3.11 de 64 bits.
echo Instale manualmente por https://www.python.org/downloads/ e execute de novo.
goto falha
:python_ok
echo OK: %PYTHON%

echo.
echo [2/6] Microsoft Visual C++ Redistributable...
reg query "HKLM\SOFTWARE\Microsoft\VisualStudio\14.0\VC\Runtimes\x64" /v Installed >nul 2>nul
if not errorlevel 1 goto redist_ok
call :exigir_winget
if errorlevel 1 goto falha
winget install --id Microsoft.VCRedist.2015+.x64 %WINGET_OPTS%
reg query "HKLM\SOFTWARE\Microsoft\VisualStudio\14.0\VC\Runtimes\x64" /v Installed >nul 2>nul
if not errorlevel 1 goto redist_ok
echo Falha ao instalar o Visual C++ Redistributable.
goto falha
:redist_ok
echo OK

echo.
echo [3/6] Ambiente virtual .venv...
rem Um .venv copiado de outro computador nao funciona: nesse caso e recriado.
.venv\Scripts\python.exe -c "import sys; sys.exit(0 if sys.version_info[:2]==(3,11) else 1)" >nul 2>nul
if not errorlevel 1 goto venv_ok
"%PYTHON%" -m venv --clear .venv
if errorlevel 1 goto falha_venv
:venv_ok
set "VPY=.venv\Scripts\python.exe"
"%VPY%" -m pip install --upgrade pip setuptools wheel
if errorlevel 1 goto falha_venv
echo OK

echo.
echo [4/6] Compilador C++ (necessario para o insightface)...
"%VPY%" -c "import insightface" >nul 2>nul
if not errorlevel 1 goto compilador_ok
call :achar_compilador
if not errorlevel 1 goto compilador_ok
call :exigir_winget
if errorlevel 1 goto falha
echo Instalando o Visual Studio Build Tools. Sao varios GB e pode demorar.
winget install --id Microsoft.VisualStudio.2022.BuildTools %WINGET_OPTS% --override "--wait --passive --norestart --add Microsoft.VisualStudio.Workload.VCTools --includeRecommended"
call :achar_compilador
if not errorlevel 1 goto compilador_ok
echo Compilador C++ nao encontrado. Abra o "Visual Studio Installer", marque
echo "Desenvolvimento para desktop com C++", conclua, reinicie o PC e execute de novo.
goto falha
:compilador_ok
echo OK

echo.
echo [5/6] Dependencias Python...
"%VPY%" -m pip install -r requirements.txt
if errorlevel 1 goto falha_deps

set "MODO=GPU"
"%VPY%" -m pip uninstall -y onnxruntime onnxruntime-gpu onnxruntime-directml
"%VPY%" -m pip install onnxruntime-directml==1.24.4
if not errorlevel 1 goto onnx_ok
echo Nao foi possivel instalar onnxruntime-directml. Instalando versao CPU...
set "MODO=CPU"
"%VPY%" -m pip install onnxruntime
if errorlevel 1 goto falha_deps
:onnx_ok
"%VPY%" -c "import cv2, insightface, onnxruntime, pyvirtualcam, PySide6.QtWidgets"
if errorlevel 1 goto falha_deps
echo OK

echo.
echo [6/6] OBS Studio (somente para usar a camera virtual)...
if exist "%ProgramFiles%\obs-studio\bin\64bit\obs64.exe" goto obs_ok
where winget >nul 2>nul
if errorlevel 1 goto obs_pular
choice /c SN /m "Instalar o OBS Studio agora"
if errorlevel 2 goto obs_pular
winget install --id OBSProject.OBSStudio %WINGET_OPTS%
if errorlevel 1 goto obs_pular
echo Abra o OBS, clique em "Iniciar camera virtual", pare a camera e feche o OBS.
goto obs_fim
:obs_ok
echo OK
goto obs_fim
:obs_pular
echo OBS nao instalado. A pre-visualizacao funciona sem ele.
:obs_fim

if not exist models mkdir models
echo.
echo Instalacao concluida.
if not exist models\inswapper_128.onnx echo FALTA: copie o arquivo inswapper_128.onnx para a pasta models.
if "%MODO%"=="CPU" echo ATENCAO: sem GPU. No aplicativo, mude "Execucao" para "CPU".
echo Na primeira execucao o aplicativo baixa o pacote buffalo_l: precisa de internet.
echo Para abrir o aplicativo, execute LiveCamBR.bat.
pause
exit /b 0

:falha_venv
echo Falha ao preparar o ambiente virtual .venv. Feche o aplicativo e tente de novo.
goto falha
:falha_deps
echo Falha ao instalar as dependencias. Veja o erro acima.
:falha
pause
exit /b 1

rem ---------------------------------------------------------------------------
:achar_python
set "PYTHON="
for /f "delims=" %%p in ('py -3.11 -c "import sys; print(sys.executable)" 2^>nul') do call :testar_python "%%p"
call :testar_python "%LocalAppData%\Programs\Python\Python311\python.exe"
call :testar_python "%ProgramFiles%\Python311\python.exe"
exit /b 0

:testar_python
if defined PYTHON exit /b 0
if not exist "%~1" exit /b 0
"%~1" -c "import struct,sys; sys.exit(0 if sys.version_info[:2]==(3,11) and struct.calcsize('P')==8 else 1)" >nul 2>nul
if not errorlevel 1 set "PYTHON=%~1"
exit /b 0

:achar_compilador
set "VSWHERE=%ProgramFiles(x86)%\Microsoft Visual Studio\Installer\vswhere.exe"
if not exist "%VSWHERE%" exit /b 1
"%VSWHERE%" -products * -requires Microsoft.VisualStudio.Component.VC.Tools.x86.x64 -property installationPath | findstr /r "." >nul
exit /b %errorlevel%

:exigir_winget
where winget >nul 2>nul
if not errorlevel 1 exit /b 0
echo O winget nao foi encontrado. Instale o "Instalador de Aplicativo" pela
echo Microsoft Store e execute este arquivo de novo.
exit /b 1
