@echo off
title ClasseReseau
cd /d "%~dp0"
if exist .venv\pret.txt goto demarrer

echo Premiere installation : Internet est necessaire, patientez...
py -3 --version >nul 2>&1
if errorlevel 1 (
  echo.
  echo Python est introuvable. Installez-le depuis https://www.python.org/downloads/
  pause
  exit /b 1
)
py -3 -m venv .venv
if errorlevel 1 goto echec
.venv\Scripts\python.exe -m pip install -r requirements.txt
if errorlevel 1 goto echec
echo ok> .venv\pret.txt

:demarrer
.venv\Scripts\python.exe app.py
pause
exit /b

:echec
echo.
echo L'installation a echoue. Verifiez la connexion Internet puis relancez.
pause
exit /b 1
