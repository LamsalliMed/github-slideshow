@echo off
rem A lancer une seule fois : clic droit, "Executer en tant qu'administrateur"
rem Autorise seulement les PC du reseau local a joindre le port 5000
netsh advfirewall firewall delete rule name="ClasseReseau" >nul 2>&1
netsh advfirewall firewall add rule name="ClasseReseau" dir=in action=allow protocol=TCP localport=5000 remoteip=localsubnet profile=private,domain
if errorlevel 1 echo ECHEC : faites un clic droit sur ce fichier, puis "Executer en tant qu'administrateur".
pause
