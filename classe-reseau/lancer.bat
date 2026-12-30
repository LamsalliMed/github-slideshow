@echo off
title ClasseReseau
cd /d "%~dp0"
if not exist app.py goto zip

rem Un Python n'est utilise que s'il marche vraiment sur CE PC.
set "ESSAI=import flask, waitress, openpyxl, xlrd"

rem 1. Version portable : Python est fourni dans ce dossier
set "PY=python\python.exe"
if not exist "%PY%" goto source
"%PY%" -I -c "%ESSAI%"
if %errorlevel%==0 goto parefeu
goto abime

rem 2. Code source seul : on utilise le Python de ce PC
:source
set "PY=.venv\Scripts\python.exe"
if not exist "%PY%" goto installer
"%PY%" -I -c "%ESSAI%" >nul 2>&1
if %errorlevel%==0 goto parefeu
rem Le dossier .venv vient d'un autre PC, ou il est ancien : on le refait
:installer
py -3 --version >nul 2>&1
if errorlevel 1 goto sanspython
echo Preparation sur ce PC : Internet est necessaire, patientez...
py -3 -m venv --clear .venv
if errorlevel 1 goto echec
"%PY%" -m pip install -r requirements.txt
if errorlevel 1 goto echec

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
echo  Ce dossier est l'ANCIENNE version : elle ne marche pas sur ce PC.
echo.
echo  1. Prenez ClasseReseau-portable.zip (il contient tout).
echo  2. Clic droit sur le ZIP, puis "Extraire tout".
echo  3. Copiez vos dossiers "donnees" et "Travaux" d'ici vers ClasseReseau.
echo  4. Lancez lancer.bat depuis le dossier ClasseReseau.
echo.
pause
exit /b 1

:abime
echo.
echo  Le dossier "python" est incomplet (copie interrompue ou antivirus).
echo  Refaites "Extraire tout" depuis ClasseReseau-portable.zip.
pause
exit /b 1

:echec
echo.
echo  L'installation a echoue. Verifiez la connexion Internet puis relancez.
pause
exit /b 1
