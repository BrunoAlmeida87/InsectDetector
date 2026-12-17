@echo off
setlocal
cd /d "%~dp0"
echo Insect Detector - instalacao para Windows x64
if exist ".venv\Scripts\python.exe" goto pacotes
py -3.12 -m venv .venv
if not errorlevel 1 goto pacotes
python -c "import sys,struct; sys.exit(not ((3,11) <= sys.version_info[:2] <= (3,13) and struct.calcsize('P')==8))"
if errorlevel 1 goto python
python -m venv .venv
if errorlevel 1 goto falha
:pacotes
set "PY=.venv\Scripts\python.exe"
set "OPTS="
if exist "wheels\*.whl" set "OPTS=--no-index --find-links=wheels"
"%PY%" -m pip install --only-binary=:all: %OPTS% -r requirements.txt
if errorlevel 1 goto falha
"%PY%" -m pip check
if errorlevel 1 goto falha
"%PY%" -c "import cv2,av,psutil; from insect.ui import Window"
if errorlevel 1 goto falha
echo Instalacao concluida. Abra iniciar.bat.
pause
exit /b 0
:python
echo Instale o Python 3.12 de 64 bits com o launcher py ou adicione-o ao PATH.
:falha
echo Falha na instalacao. Verifique as mensagens acima.
pause
exit /b 1
