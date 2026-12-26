@echo off
title ClasseReseau - poste eleve
if not exist "%~dp0installer.ps1" goto zip
net session >nul 2>&1
if not errorlevel 1 goto admin
rem Demande les droits administrateur, puis relance ce fichier
set "MOI=%~f0"
powershell -NoProfile -Command "Start-Process -FilePath $env:MOI -Verb RunAs"
exit /b
:admin
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0installer.ps1" -Retirer
if errorlevel 1 echo ECHEC : lisez le message ci-dessus.
pause
exit /b
:zip
echo Faites d'abord un clic droit sur le ZIP, puis "Extraire tout".
pause
