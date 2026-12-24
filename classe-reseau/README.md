# ClasseRéseau

Application web locale pour partager des fichiers avec les élèves et récupérer leurs travaux.
Elle s'installe **uniquement sur le PC du professeur** (Windows 10 ou 11).

## Installation (une seule fois)

1. Installez Python depuis <https://www.python.org/downloads/>.
2. Copiez le dossier `classe-reseau` sur le PC du professeur, par exemple dans `Documents`.
3. Vérifiez que le réseau de Windows est en profil **Privé** : Paramètres > Réseau et Internet > propriétés de la connexion.
4. Clic droit sur `pare-feu.bat` > **Exécuter en tant qu'administrateur**.
5. Double-clic sur `lancer.bat`. Internet est nécessaire la première fois seulement.
6. Ouvrez <http://localhost:5000/prof> et choisissez votre mot de passe.

## Installer une nouvelle version

1. Fermez la fenêtre `lancer.bat`.
2. Copiez le dossier `donnees` ailleurs, comme sauvegarde.
3. Copiez les nouveaux fichiers par-dessus les anciens et acceptez de les remplacer. **Ne supprimez pas `donnees`.**
4. Relancez `lancer.bat` : vos fichiers, devoirs et travaux sont conservés.

## Préparer les classes

Dans « Classes et notes », ouvrez une classe et collez la liste des élèves (un par ligne, depuis Excel par exemple).
Les élèves choisissent ensuite leur nom dans la liste. Un nom absent de la liste est accepté et ajouté.

## À chaque séance

1. Double-clic sur `lancer.bat`. Laissez la fenêtre noire ouverte.
2. Donnez aux élèves l'adresse affichée, par exemple `http://192.168.1.10:5000`.
3. **Partager** : choisissez les fichiers et la classe.
4. **Demander un travail** : créez un devoir, les élèves y déposent leurs fichiers.
5. **Récupérer** : « Voir les travaux », puis « Tout récupérer (ZIP) ».
6. **Noter** : écrivez la note sur 20 et la remarque, puis « Enregistrer les notes ». Dans un binôme, chaque élève a sa note.
7. **Envoyer un message** : il s'affiche chez les élèves en 10 secondes environ. Pensez à l'effacer ensuite.
8. **Carnet de notes** : « Élèves et notes », puis « Carnet de notes (Excel) ».

Conseil : réservez une adresse IP fixe au PC du professeur pour que l'adresse ne change pas.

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
- Tout est dans le dossier `donnees` : copiez-le pour faire une sauvegarde. Il contient les noms et les notes des élèves, ne le publiez pas.

## Un élève n'arrive pas à ouvrir la page ?

1. La fenêtre `lancer.bat` est-elle ouverte ?
2. L'adresse commence-t-elle bien par `http://` et finit-elle par `:5000` ?
3. Les deux PC sont-ils sur le même réseau ? Vérifiez avec `ipconfig`. S'il y a plusieurs adresses, essayez celle de la carte reliée à la salle.
4. `pare-feu.bat` a-t-il été lancé en administrateur, et le réseau est-il en profil Privé ?

## Voir les écrans des élèves

L'application montre qui est connecté, mais pas les écrans. Pour cela, utilisez **Veyon** (gratuit) : <https://veyon.io>.
Prévenez les élèves et l'administration avant de l'utiliser.

## Tests

`.venv\Scripts\python.exe -m unittest`
