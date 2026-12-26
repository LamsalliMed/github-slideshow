# Installe (ou retire avec -Retirer) le programme du poste eleve.
param([switch]$Retirer)
$ErrorActionPreference = 'Stop'
$tache = 'ClasseReseauPoste'
# Dossier protege : un eleve sans droits administrateur ne peut pas le modifier
$cible = Join-Path $env:ProgramFiles 'ClasseReseauPoste'

if (Get-ScheduledTask -TaskName $tache -ErrorAction SilentlyContinue) {
    Stop-ScheduledTask -TaskName $tache
    Unregister-ScheduledTask -TaskName $tache -Confirm:$false
}
if ($Retirer) {
    netsh advfirewall firewall delete rule name="ClasseReseau-Internet" | Out-Null
    if (Test-Path $cible) { Remove-Item $cible -Recurse -Force }
    Write-Host 'Programme retire. Internet est retabli sur ce poste.'
    exit 0
}

New-Item -ItemType Directory -Path $cible -Force | Out-Null
Copy-Item (Join-Path $PSScriptRoot 'agent.ps1'), (Join-Path $PSScriptRoot 'adresse.txt') $cible -Force
$action = New-ScheduledTaskAction -Execute "$env:SystemRoot\System32\WindowsPowerShell\v1.0\powershell.exe" `
    -Argument "-NoProfile -ExecutionPolicy Bypass -File `"$cible\agent.ps1`""
$options = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries `
    -ExecutionTimeLimit ([TimeSpan]::Zero) -RestartCount 99 -RestartInterval (New-TimeSpan -Minutes 1)
Register-ScheduledTask -TaskName $tache -Action $action -Settings $options `
    -Trigger (New-ScheduledTaskTrigger -AtStartup) -User 'SYSTEM' -RunLevel Highest | Out-Null
Start-ScheduledTask -TaskName $tache
Write-Host 'Installation terminee. Ce poste apparait chez le professeur dans quelques secondes.'
