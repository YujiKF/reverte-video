@echo off
REM Lancador do reverte-video (Windows): prepara tudo na primeira vez e depois so roda.
REM Argumentos extras sao repassados ao app.py (ex.: iniciar.bat --no-browser).
chcp 65001 >nul
setlocal
cd /d "%~dp0"

set "VENV=.venv"
set "STAMP=%VENV%\requirements.instalado.txt"
set "PY="

REM 1) Python 3.10+
py -3 -c "import sys; sys.exit(sys.version_info < (3, 10))" >nul 2>&1
if not errorlevel 1 set "PY=py -3"
if not defined PY (
    python -c "import sys; sys.exit(sys.version_info < (3, 10))" >nul 2>&1
    if not errorlevel 1 set "PY=python"
)
if not defined PY if not exist "%VENV%\Scripts\python.exe" goto :sem_python

REM 2) Ambiente virtual (so na primeira vez)
if exist "%VENV%\Scripts\python.exe" goto :tem_venv
echo Primeira execução: criando o ambiente (.venv)...
if exist "%VENV%" rmdir /s /q "%VENV%"
%PY% -m venv "%VENV%"
if errorlevel 1 goto :erro_venv
:tem_venv

REM 3) Dependencias (so na primeira vez ou quando requirements.txt mudar)
fc /b requirements.txt "%STAMP%" >nul 2>&1
if not errorlevel 1 goto :rodar
echo Instalando dependências (pode levar um minuto)...
"%VENV%\Scripts\python.exe" -m pip install --disable-pip-version-check -q -r requirements.txt
if errorlevel 1 goto :erro_pip
copy /y requirements.txt "%STAMP%" >nul

:rodar
REM 4) Roda o app
"%VENV%\Scripts\python.exe" app.py %*
set "RC=%errorlevel%"
if not "%RC%"=="0" (
    echo.
    echo O programa terminou com erro.
    pause
)
exit /b %RC%

:sem_python
echo.
echo Não encontrei o Python 3.10 ou mais novo.
echo Instale em https://www.python.org/downloads/
echo (marque a opção "Add python.exe to PATH" no instalador) e abra este arquivo de novo.
echo.
pause
exit /b 1

:erro_venv
echo.
echo Não consegui criar o ambiente virtual do Python.
echo Reinstale o Python em https://www.python.org/downloads/ e tente de novo.
echo.
pause
exit /b 1

:erro_pip
echo.
echo Não consegui instalar as dependências. Verifique sua conexão com a internet
echo e abra este arquivo de novo.
echo.
pause
exit /b 1
