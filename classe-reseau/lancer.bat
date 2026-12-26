@echo off
title ClasseReseau
cd /d "%~dp0"
if not exist app.py goto zip

rem 1. Python est-il fourni dans ce dossier (version portable) ?
set "PY=python\python.exe"
if exist "%PY%" goto parefeu

rem 2. Sinon : code source seul, on utilise le Python de ce PC
set "PY=.venv\Scripts\python.exe"
if exist .venv\pret.txt goto parefeu
py -3 --version >nul 2>&1
if errorlevel 1 goto sanspython
echo Premiere installation : Internet est necessaire, patientez...
py -3 -m venv .venv
if errorlevel 1 goto echec
"%PY%" -m pip install -r requirements.txt
if errorlevel 1 goto echec
echo ok> .venv\pret.txt

:parefeu
rem 3. Ce PC laisse-t-il deja entrer les eleves ?
netsh advfirewall firewall show rule name="ClasseReseau2" >nul 2>&1
if not errorlevel 1 goto demarrer
echo.
echo  Premiere utilisation sur ce PC.
echo  Windows doit autoriser les PC des eleves a se connecter.
echo  Cliquez sur Oui dans la fenetre qui va s'ouvrir.
echo.
set "PAREFEU=%~dp0pare-feu.bat"
powershell -NoProfile -Command "try { Start-Process -FilePath $env:PAREFEU -ArgumentList 'auto' -Verb RunAs -Wait } catch { exit 1 }"
if errorlevel 1 echo  Autorisation refusee : l'application marche sur ce PC, mais les eleves ne pourront peut-etre pas se connecter.

:demarrer
"%PY%" -I app.py
pause
exit /b

:zip
echo.
echo  Le dossier n'est pas complet.
echo  Faites un clic droit sur le fichier ZIP, puis "Extraire tout",
echo  et relancez lancer.bat depuis le dossier extrait.
pause
exit /b 1

:sanspython
echo.
echo  Le dossier "python" est absent : ce n'est pas la version portable.
echo  Utilisez ClasseReseau-portable.zip, qui contient tout.
pause
exit /b 1

:echec
echo.
echo  L'installation a echoue. Verifiez la connexion Internet puis relancez.
pause
exit /b 1
