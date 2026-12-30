# ClasseRéseau

Application web locale pour partager des fichiers avec les élèves et récupérer leurs travaux.
Elle se lance **sur le PC du professeur** (Windows 10 ou 11). Les élèves utilisent seulement leur navigateur.

## Démarrer (version portable, sans installer Python)

1. Copiez `ClasseReseau-portable.zip` sur le PC, ou sur une clé USB.
2. Clic droit sur le ZIP > **Extraire tout**. Ne lancez rien depuis l'intérieur du ZIP.
3. Dans le dossier `ClasseReseau`, double-clic sur `lancer.bat`.
   Si Windows affiche « Windows a protégé votre ordinateur » : **Informations complémentaires** > **Exécuter quand même**.
4. La première fois sur un PC, Windows demande une autorisation pour le pare-feu : cliquez sur **Oui**. Il faut un compte administrateur.
5. La page du professeur s'ouvre toute seule. Choisissez votre mot de passe.

Internet n'est pas nécessaire. Le dossier contient tout : pour changer de PC, déplacez le dossier `ClasseReseau` entier.

## Installer une nouvelle version

1. Fermez la fenêtre `lancer.bat`.
2. Copiez les dossiers `donnees` et `Travaux` ailleurs, comme sauvegarde.
3. Copiez les nouveaux fichiers par-dessus les anciens et acceptez de les remplacer. **Ne supprimez ni `donnees` ni `Travaux`.**
   Autre possibilité : extrayez la nouvelle version ailleurs et copiez-y vos dossiers `donnees` et `Travaux`.
   Avant la version 9, il n'y a que `donnees` : les travaux qu'il contient sont déplacés dans `Travaux` au démarrage.
4. Relancez `lancer.bat` : vos fichiers, devoirs et travaux sont conservés.

## Préparer les classes

Dans « Classes et notes », ouvrez une classe et collez la liste des élèves (un par ligne, depuis Excel par exemple).
Les élèves choisissent ensuite leur nom dans la liste. Un nom absent de la liste est accepté et ajouté.

Avec un fichier Excel (`.xlsx`, `.xls`) ou CSV : « Classes et notes » > la classe > « Lire le fichier ». Vérifiez les noms, puis « Ajouter ces élèves ». Si besoin, changez la feuille ou les colonnes.

## Couper Internet pour les élèves

Il faut installer une fois un petit programme sur **chaque PC élève** (pas sur le vôtre) :

1. Sur le PC élève, ouvrez l'adresse de l'application suivie de `/poste.zip`, par exemple `http://192.168.1.10:5000/poste.zip`.
2. Clic droit sur le ZIP > **Extraire tout**, puis double-clic sur `installer.bat` et **Oui** (compte administrateur).
3. Le poste apparaît dans « Postes et installation ».

Ensuite, le bouton « Couper Internet pour les élèves » agit sur tous les postes en quelques secondes.

- Le réseau de la salle et ClasseRéseau continuent de marcher.
- Si l'application est fermée, Internet revient après 2 minutes environ.
- **Essayez d'abord sur un seul poste**, et vérifiez qu'un site web ne s'ouvre plus.
- Le blocage utilise le pare-feu de Windows. Il ne marche pas si un antivirus le remplace, ou si l'école passe par un proxy situé dans le réseau local.
- Un élève administrateur de son PC peut retirer le blocage : donnez aux élèves un compte standard.
- Si l'adresse IP de votre PC change, l'application est cherchée par le nom du PC. Si cela ne suffit pas, réinstallez.
- Pour tout retirer d'un poste : `desinstaller.bat`.

## À chaque séance

1. Double-clic sur `lancer.bat`. Laissez la fenêtre noire ouverte.
2. Donnez aux élèves l'adresse affichée, par exemple `http://192.168.1.10:5000`.
3. **Partager** : choisissez les fichiers et la classe.
4. **Demander un travail** : créez un devoir, les élèves y déposent leurs fichiers.
5. **Récupérer** : « Voir les travaux », puis « Tout récupérer (ZIP) ».
   Les fichiers sont aussi rangés tout seuls à côté de `lancer.bat`, dans `Travaux` : un dossier par classe, puis un par devoir.
   Ne renommez pas et ne déplacez pas ces fichiers : faites une copie si vous voulez les modifier.
6. **Noter** : écrivez la note sur 20 et la remarque, puis « Enregistrer les notes ». Dans un binôme, chaque élève a sa note.
7. **Envoyer un message** : il s'affiche chez les élèves en 5 secondes environ. Pensez à l'effacer ensuite.
8. **Carnet de notes** : « Élèves et notes », puis « Carnet de notes (Excel) ».

Conseil : réservez une adresse IP fixe au PC du professeur pour que l'adresse ne change pas.

## Cours en direct

En haut de l'espace professeur, cliquez sur la classe dans « Cours en direct ».

- **Leçon** : préparez le titre, les objectifs, les étapes et « À retenir ». Pendant le cours, « Étape suivante » montre aux élèves où vous en êtes. « À retenir » s'affiche à la fin. Une même leçon sert pour plusieurs classes.
- **Minuteur** : si une étape contient « (15 min) », cette durée est proposée. Changer d'étape arrête le minuteur.
- **Questions** : un élève écrit une question ou lève la main. Répondez à lui seul, ou à toute la classe sans montrer son nom.
- **Sondage express** : « As-tu compris ? », vrai ou faux, A/B/C/D, ou votre propre question. Il n'est pas noté.
- **Tirage au sort** : choisit un élève connecté. Dans un binôme, c'est l'élève qui a donné son nom en premier.
- **Écran à projeter** : une page en grand pour le vidéoprojecteur, sans nom d'élève. N'y projetez pas l'espace professeur, qui montre les noms et les notes.

Les questions et les sondages s'affichent pendant la journée seulement.
Les votes ne sont pas affichés avec les noms, mais ils sont enregistrés par élève dans `donnees/base.db`.

### Horloge à projeter

« Horloge et chronomètre » ouvre une page en grand pour le vidéoprojecteur :

- **Minuteur** et **Chronomètre** numériques, avec Démarrer / Pause / Reprendre, Relancer et Remettre au début.
- **Montre** à aiguilles. L'heure sur 24 heures reste toujours visible en haut.
- **Plein écran** : les boutons disparaissent quand la souris ne bouge plus, et l'écran reste allumé.
- Raccourcis : `Espace` pause ou reprise, `R` relancer, `F` plein écran.

Ce minuteur s'affiche seulement sur cette page. Celui de « Cours en direct » s'affiche aussi chez les élèves.
Sur l'écran de la leçon projetée, « Afficher la montre » garde une montre dans le coin.

## Quiz notés automatiquement

1. « Créer un quiz » : collez vos questions. Essayez avec `exemples/quiz_structure_ordinateur.txt`.
2. Vérifiez l'aperçu, puis « Ouvrir aux élèves ».
3. Suivez les notes en direct, avec le taux de réussite de chaque question.
4. « Fermer le quiz », puis « Publier la correction » si vous le souhaitez.

Laissez une ligne vide entre deux questions. Le signe devant les réponses donne le type :

| Type | Signe | Exemple |
|---|---|---|
| QCM (ou vrai/faux) | `*` bonne, `-` mauvaise | `* Le processeur` |
| Réponse à écrire | `=` réponse acceptée | `= 8` |
| Relier | `+` gauche `=>` droite | `+ Clavier => Entrée` |
| Remettre dans l'ordre | `>` étapes dans le bon ordre | `> Lire A` |

Les quatre types peuvent se trouver dans le même quiz : voir `exemples/quiz_algorithmique_4_types.txt`.

- **Réponse à écrire** : les majuscules, les accents et les espaces en trop ne comptent pas. Écrivez une ligne `=` par réponse possible. Si un élève donne une autre bonne réponse, cliquez sur « Accepter » dans les résultats : les notes sont recalculées.
- **Remettre dans l'ordre** : un seul ordre est accepté. Évitez les étapes que l'on peut échanger, comme « Lire A » et « Lire B ».
- Toutes les questions valent autant de points. Une question est juste seulement si elle est entièrement réussie.
- Un seul envoi par élève. « Nouvel essai » efface la note et permet de recommencer ; pour un binôme, faites-le pour les deux élèves.
- Avant de fermer le quiz, vérifiez que tous ont envoyé : les réponses non envoyées sont perdues.
- Après la première réponse, le quiz ne peut plus être modifié ni supprimé.
- La note s'affiche à l'élève une seule fois, juste après l'envoi.

## Bon à savoir

- L'espace professeur s'ouvre seulement sur le PC du professeur.
- Un élève n'a pas de mot de passe : il peut donc écrire le nom d'un autre. L'adresse IP du poste est notée à chaque dépôt pour vérifier.
- Les notes des devoirs ne sont pas montrées aux élèves : sans mot de passe, l'un pourrait voir celles d'un autre.
- La moyenne compte seulement les devoirs notés et les quiz faits, avec le même poids. Un travail non rendu ne compte pas comme un zéro.
- La liste des noms d'une classe est visible sur la page d'accueil, dans le réseau de la salle.
- Un nouveau dépôt n'écrase jamais l'ancien : il devient `_v2`, `_v3`, etc.
- Les élèves ne peuvent pas déposer de `.exe` ni de fichiers Office avec macros.
- Pour une application, le navigateur peut afficher un avertissement : l'élève choisit « Conserver ». L'installer peut demander un compte administrateur.
- Pour faire une sauvegarde, copiez `Travaux` (les travaux) et `donnees` (élèves, notes, quiz, fichiers partagés). Ils contiennent des noms et des notes : ne les publiez pas.

## « did not find executable at ... python.exe » ?

Vous avez lancé l'ancien dossier `classe-reseau`, préparé sur un autre PC. Extrayez `ClasseReseau-portable.zip`, copiez-y vos dossiers `donnees` et `Travaux` (s'il existe), puis lancez le `lancer.bat` du dossier `ClasseReseau`.

## Un élève n'arrive pas à ouvrir la page ?

1. La fenêtre `lancer.bat` est-elle ouverte ?
2. L'adresse commence-t-elle bien par `http://` et finit-elle par `:5000` ?
3. Les deux PC sont-ils sur le même réseau ? Vérifiez avec `ipconfig`. S'il y a plusieurs adresses, essayez celle de la carte reliée à la salle.
4. Clic droit sur `pare-feu.bat` > **Exécuter en tant qu'administrateur**, puis réessayez.
5. Un antivirus avec son propre pare-feu peut aussi bloquer le port 5000.

## Voir les écrans des élèves

L'application montre qui est connecté, mais pas les écrans. Pour cela, utilisez **Veyon** (gratuit) : <https://veyon.io>.
Prévenez les élèves et l'administration avant de l'utiliser.

## Pour les développeurs

- Lancer sans la version portable : `pip install -r requirements.txt`, puis `python app.py`
- Tests : `python -m unittest`
- Fabriquer le ZIP portable : `python construire_portable.py dossier_de_sortie`
