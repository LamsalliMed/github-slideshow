# ClasseReseau - programme du poste eleve
# Toutes les 5 secondes, il demande au PC du professeur s'il faut couper Internet.
# Il ne sait faire que deux choses : couper Internet, ou le retablir.
# Le reseau de la salle (adresses privees) n'est jamais coupe.
param([int]$Pause = 5, [int]$Patience = 120)

$regle = 'ClasseReseau-Internet'
# Toutes les adresses d'Internet, sans les adresses privees des reseaux locaux
$plages = '1.0.0.0-9.255.255.255,11.0.0.0-126.255.255.255,128.0.0.0-169.253.255.255,' +
          '169.255.0.0-172.15.255.255,172.32.0.0-192.167.255.255,192.169.0.0-223.255.255.255'
$adresses = @(Get-Content (Join-Path $PSScriptRoot 'adresse.txt') | Where-Object { $_.Trim() })

function Test-Coupe {
    # Lit la vraie regle dans le pare-feu de Windows
    try {
        $pareFeu = New-Object -ComObject HNetCfg.FwPolicy2
        return ($null -ne $pareFeu.Rules.Item($regle))
    } catch { return $false }
}

function Test-PareFeu {
    # Le pare-feu est-il active pour le reseau utilise en ce moment ?
    try {
        $pareFeu = New-Object -ComObject HNetCfg.FwPolicy2
        foreach ($profil in 1, 2, 4) {
            if (($pareFeu.CurrentProfileTypes -band $profil) -and -not $pareFeu.FirewallEnabled($profil)) { return $false }
        }
        return $true
    } catch { return $false }
}

function Set-Internet([bool]$couper) {
    netsh advfirewall firewall delete rule name="$regle" | Out-Null
    if ($couper) {
        netsh advfirewall firewall add rule name="$regle" dir=out action=block profile=any remoteip="$plages" | Out-Null
        netsh advfirewall firewall add rule name="$regle" dir=out action=block profile=any remoteip="2000::/3" | Out-Null
    }
}

function Get-Ordre([string]$adresse, [bool]$coupe, [bool]$pareFeu) {
    # Renvoie 'couper', 'ouvrir', ou rien si le professeur ne repond pas
    try {
        $nom = [Uri]::EscapeDataString([Environment]::MachineName)
        $requete = [Net.HttpWebRequest]::Create("http://$adresse/poste/etat?nom=$nom&coupe=$([int]$coupe)&parefeu=$([int]$pareFeu)")
        $requete.Proxy = $null
        $requete.Timeout = 4000
        $reponse = $requete.GetResponse()
        try { $texte = (New-Object IO.StreamReader($reponse.GetResponseStream())).ReadToEnd() }
        finally { $reponse.Close() }
        if ($texte -eq 'couper' -or $texte -eq 'ouvrir') { return $texte }
    } catch { }
    return $null
}

$coupe = Test-Coupe
$pareFeu = Test-PareFeu
$dernierContact = Get-Date
$tour = 0
while ($true) {
    $ordre = $null
    foreach ($adresse in $adresses) {
        $ordre = Get-Ordre $adresse $coupe $pareFeu
        if ($ordre) { break }
    }
    if ($ordre) { $dernierContact = Get-Date }
    # Securite : sans nouvelles du professeur, Internet est retabli
    elseif (((Get-Date) - $dernierContact).TotalSeconds -ge $Patience) { $ordre = 'ouvrir' }

    if ($ordre -and (($ordre -eq 'couper') -ne $coupe)) {
        Set-Internet ($ordre -eq 'couper')
        $coupe = Test-Coupe
    }
    $tour++
    if ($tour % 12 -eq 0) { $coupe = Test-Coupe; $pareFeu = Test-PareFeu }
    Start-Sleep -Seconds $Pause
}
