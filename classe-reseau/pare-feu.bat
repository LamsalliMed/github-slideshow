@echo off
rem Lance automatiquement par lancer.bat (droits administrateur necessaires).
rem Autorise seulement les PC du reseau local a joindre le port 5000.
netsh advfirewall firewall delete rule name="ClasseReseau" >nul 2>&1
netsh advfirewall firewall delete rule name="ClasseReseau2" >nul 2>&1
netsh advfirewall firewall add rule name="ClasseReseau2" dir=in action=allow protocol=TCP localport=5000 remoteip=localsubnet profile=any
if not errorlevel 1 goto fin
echo ECHEC : faites un clic droit sur ce fichier, puis "Executer en tant qu'administrateur".
pause
exit /b 1
:fin
if not "%1"=="auto" pause
