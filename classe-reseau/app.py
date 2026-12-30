"""ClasseRéseau : partager des fichiers et récupérer les travaux des élèves.

Ce programme tourne sur le PC du professeur (le serveur).
Les élèves ouvrent l'adresse affichée au démarrage dans leur navigateur.
"""
import csv
import hashlib
import io
import json
import os
import random
import re
import secrets
import shutil
import socket
import sqlite3
import tempfile
import threading
import time
import unicodedata
import webbrowser
import zipfile
from datetime import datetime, timedelta
from functools import wraps
from pathlib import Path

from flask import (Flask, abort, flash, g, redirect, render_template, request,
                   send_file, session, url_for)
import openpyxl
import xlrd
from werkzeug.security import check_password_hash, generate_password_hash

# ---------------------------------------------------------------
# 1. RÉGLAGES : les valeurs que le professeur peut modifier
# ---------------------------------------------------------------
PORT = 5000
TAILLE_MAX_ELEVE = 100 * 1024 * 1024          # 100 Mo par envoi d'élève
TAILLE_MAX_PROF = 2 * 1024 * 1024 * 1024      # 2 Go par envoi du professeur
DUREE_SESSION_ELEVE = 3 * 3600                # 3 h, puis il faut se réidentifier
PROF_SUR_CE_PC_SEULEMENT = True               # l'espace prof n'ouvre que sur ce PC
CLASSES_DE_DEPART = ["TC1", "TC2"]

# Types de fichiers qu'un élève peut déposer (pas de .exe ni de macros)
EXTENSIONS_ELEVE = {
    ".pdf", ".doc", ".docx", ".odt", ".rtf", ".txt", ".xls", ".xlsx", ".ods",
    ".csv", ".ppt", ".pptx", ".odp", ".py", ".alg", ".png", ".jpg", ".jpeg",
    ".zip",
}

# ---------------------------------------------------------------
# 2. DOSSIERS ET BASE DE DONNÉES
# ---------------------------------------------------------------
# Le dossier de l'application : celui où se trouve lancer.bat
DOSSIER = Path(os.environ.get("CLASSE_DOSSIER", Path(__file__).resolve().parent))
TRAVAUX = DOSSIER / "Travaux"               # travaux des élèves, faciles à trouver
DONNEES = DOSSIER / "donnees"               # base de données et fichiers partagés
PARTAGES = DONNEES / "partages"
ANCIENS_TRAVAUX = DONNEES / "travaux"       # rangement des versions 1 à 8
BASE = DONNEES / "base.db"
for dossier in (PARTAGES, TRAVAUX):
    dossier.mkdir(parents=True, exist_ok=True)

SCHEMA = """
CREATE TABLE IF NOT EXISTS reglages (cle TEXT PRIMARY KEY, valeur TEXT);
CREATE TABLE IF NOT EXISTS classes (nom TEXT PRIMARY KEY);
CREATE TABLE IF NOT EXISTS eleves (
    id INTEGER PRIMARY KEY, nom TEXT, classe TEXT, poste INTEGER,
    ip TEXT, vu REAL);
CREATE TABLE IF NOT EXISTS partages (
    id INTEGER PRIMARY KEY, nom TEXT, disque TEXT, taille INTEGER,
    classe TEXT, date TEXT);
CREATE TABLE IF NOT EXISTS devoirs (
    id INTEGER PRIMARY KEY, titre TEXT, consigne TEXT, classe TEXT,
    limite TEXT, ouvert INTEGER DEFAULT 1);
CREATE TABLE IF NOT EXISTS depots (
    id INTEGER PRIMARY KEY, devoir_id INTEGER, eleve_id INTEGER,
    original TEXT, chemin TEXT, poste INTEGER, ip TEXT, date TEXT,
    retard INTEGER);
CREATE TABLE IF NOT EXISTS notes (
    devoir_id INTEGER, eleve_id INTEGER, note REAL, remarque TEXT,
    PRIMARY KEY (devoir_id, eleve_id));
CREATE TABLE IF NOT EXISTS messages (
    id INTEGER PRIMARY KEY, texte TEXT, classe TEXT, date TEXT);
CREATE TABLE IF NOT EXISTS quiz (
    id INTEGER PRIMARY KEY, titre TEXT, classe TEXT, texte TEXT,
    melanger INTEGER, etat INTEGER DEFAULT 0);
CREATE TABLE IF NOT EXISTS essais (
    quiz_id INTEGER, eleve_id INTEGER, justes TEXT, note REAL,
    poste INTEGER, ip TEXT, date TEXT, PRIMARY KEY (quiz_id, eleve_id));
CREATE TABLE IF NOT EXISTS acceptees (
    quiz_id INTEGER, question INTEGER, texte TEXT);
CREATE TABLE IF NOT EXISTS lecons (
    id INTEGER PRIMARY KEY, titre TEXT, objectifs TEXT, etapes TEXT, retenir TEXT);
CREATE TABLE IF NOT EXISTS direct (
    classe TEXT PRIMARY KEY, lecon_id INTEGER, etape INTEGER DEFAULT 0, fin REAL);
CREATE TABLE IF NOT EXISTS questions (
    id INTEGER PRIMARY KEY, eleve_id INTEGER, classe TEXT, texte TEXT, date TEXT,
    reponse TEXT DEFAULT '', publique INTEGER DEFAULT 0, traitee INTEGER DEFAULT 0);
CREATE TABLE IF NOT EXISTS sondages (
    id INTEGER PRIMARY KEY, classe TEXT, question TEXT, choix TEXT, date TEXT,
    ouvert INTEGER DEFAULT 1, montrer INTEGER DEFAULT 0);
CREATE TABLE IF NOT EXISTS votes (
    sondage_id INTEGER, eleve_id INTEGER, choix INTEGER,
    PRIMARY KEY (sondage_id, eleve_id));
"""
# Les quatre états d'un quiz
BROUILLON, OUVERT, FERME, CORRIGE = 0, 1, 2, 3
# Colonnes ajoutées après la version 1 : (table, colonne, type)
NOUVELLES_COLONNES = [("eleves", "binome_id", "INTEGER"),
                      ("depots", "binome_id", "INTEGER"),
                      ("essais", "ecrits", "TEXT")]


def cle(nom):
    """Forme simplifiée d'un nom, pour comparer « ÉLÈVE  Ali » et « élève ali »."""
    return " ".join((nom or "").split()).casefold()


def ranger_anciens_travaux():
    """Déplace les travaux des anciennes versions vers le dossier Travaux."""
    if not ANCIENS_TRAVAUX.is_dir():
        return
    for ancien in [f for f in ANCIENS_TRAVAUX.rglob("*") if f.is_file()]:
        nouveau = TRAVAUX / ancien.relative_to(ANCIENS_TRAVAUX)
        if nouveau.exists():                # on n'écrase jamais un travail
            continue
        try:
            nouveau.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(ancien, nouveau)
        except OSError:                     # fichier ouvert : au prochain démarrage
            continue
    # Supprime seulement les dossiers devenus vides, du plus profond au plus haut
    for d in sorted(ANCIENS_TRAVAUX.rglob("*"), reverse=True) + [ANCIENS_TRAVAUX]:
        try:
            d.rmdir()
        except OSError:
            pass


def fichier_du_depot(chemin):
    """Retrouve un travail, même s'il est resté à l'ancien endroit."""
    ancien = ANCIENS_TRAVAUX / chemin
    return ancien if ancien.is_file() else TRAVAUX / chemin


def ouvrir_base():
    base = sqlite3.connect(BASE, timeout=15)
    base.row_factory = sqlite3.Row      # permet d'écrire ligne["nom"]
    base.create_function("cle", 1, cle)  # utilisable dans les requêtes SQL
    return base


def preparer_base():
    """Crée les tables et les classes au tout premier démarrage."""
    base = ouvrir_base()
    with base:
        base.executescript(SCHEMA)
        # Mise à jour d'une base plus ancienne, sans perdre les données
        for table, colonne, genre in NOUVELLES_COLONNES:
            presentes = [c["name"] for c in base.execute(f"PRAGMA table_info({table})")]
            if colonne not in presentes:
                base.execute(f"ALTER TABLE {table} ADD COLUMN {colonne} {genre}")
        # INSERT OR IGNORE : la clé secrète n'est créée qu'une seule fois
        nouveau = base.execute("INSERT OR IGNORE INTO reglages VALUES ('secret', ?)",
                               (secrets.token_hex(32),)).rowcount
        if nouveau:
            base.executemany("INSERT OR IGNORE INTO classes VALUES (?)",
                             [(c,) for c in CLASSES_DE_DEPART])
        secret = base.execute(
            "SELECT valeur FROM reglages WHERE cle='secret'").fetchone()[0]
    base.close()
    return secret


ranger_anciens_travaux()
app = Flask(__name__)
app.secret_key = preparer_base()            # sert à signer les cookies
app.config["SESSION_COOKIE_SAMESITE"] = "Lax"

# Internet des postes élèves. Gardé en mémoire seulement : quand l'application
# redémarre, Internet est toujours ouvert.
internet = {"coupe": False}
postes = {}                                 # nom du PC -> dernières nouvelles

verrou_fichiers = threading.Lock()          # évite deux fichiers de même nom


def bd():
    """Donne la connexion à la base pour la requête en cours."""
    if "bd" not in g:
        g.bd = ouvrir_base()
    return g.bd


@app.teardown_appcontext
def fermer_base(_erreur):
    base = g.pop("bd", None)
    if base is not None:
        base.close()


# ---------------------------------------------------------------
# 3. PETITES FONCTIONS UTILES
# ---------------------------------------------------------------
def nettoyer(texte, longueur=50):
    """Transforme un texte en nom de fichier accepté par Windows."""
    texte = re.sub(r"[^\w\-]+", "_", texte).strip("_")[:longueur].strip("_")
    if re.fullmatch(r"(?i)con|prn|aux|nul|com\d|lpt\d", texte):
        texte = "_" + texte                 # noms interdits par Windows
    return texte or "sans_nom"


def nom_simple(nom):
    """Garde seulement le nom du fichier, sans le chemin."""
    nom = re.split(r"[\\/]", nom or "")[-1]
    return re.sub(r"[\x00-\x1f\x7f]", "", nom).strip()[:200]


def adresse_locale():
    """Trouve l'adresse IP de ce PC dans le réseau (rien n'est envoyé)."""
    prise = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        prise.connect(("10.255.255.255", 1))
        return prise.getsockname()[0]
    except OSError:
        return "127.0.0.1"
    finally:
        prise.close()


def sur_ce_pc():
    return request.remote_addr in ("127.0.0.1", "::1", adresse_locale())


def liste_classes():
    return [c["nom"] for c in bd().execute("SELECT nom FROM classes ORDER BY nom")]


def classe_choisie():
    """Lit la classe du formulaire. '' veut dire : toutes les classes."""
    classe = request.form.get("classe", "")
    if classe and classe not in liste_classes():
        abort(400)
    return classe


def trouver_ou_creer(nom, classe):
    """Donne le numéro de l'élève ; il est ajouté s'il n'existe pas encore."""
    ligne = bd().execute("SELECT id FROM eleves WHERE cle(nom)=cle(?) AND classe=?",
                         (nom, classe)).fetchone()
    if ligne:
        return ligne["id"]
    return bd().execute("INSERT INTO eleves (nom, classe) VALUES (?,?)",
                        (nom, classe)).lastrowid


def lire_nom(champ):
    return " ".join(request.form.get(champ, "").split())[:80]


def messages_pour(classe):
    return [dict(m) for m in bd().execute(
        "SELECT * FROM messages WHERE classe IN ('', ?) ORDER BY id DESC LIMIT 5",
        (classe,))]


def etat_classe(classe):
    """Petit texte qui change dès qu'un fichier ou un devoir est modifié."""
    p = bd().execute("SELECT COUNT(*), MAX(id) FROM partages WHERE classe IN ('', ?)",
                     (classe,)).fetchone()
    d = bd().execute("SELECT group_concat(id) FROM devoirs "
                     "WHERE ouvert=1 AND classe IN ('', ?)", (classe,)).fetchone()
    q = bd().execute("SELECT group_concat(id || ':' || etat) FROM quiz "
                     "WHERE etat IN (1, 3) AND classe IN ('', ?)", (classe,)).fetchone()
    return f"{p[0]}-{p[1]}-{d[0]}-{q[0]}"


@app.template_filter("taille")
def afficher_taille(octets):
    for unite in ("o", "Ko", "Mo"):
        if octets < 1024:
            return f"{octets:.0f} {unite}"
        octets /= 1024
    return f"{octets:.1f} Go"


@app.template_filter("date")
def afficher_date(texte):
    return datetime.fromisoformat(texte).strftime("%d/%m/%Y à %H:%M") if texte else "—"


# ---------------------------------------------------------------
# 4. CONTRÔLE D'ACCÈS
# ---------------------------------------------------------------
@app.before_request
def controler():
    # La limite est fixée AVANT de lire les fichiers envoyés
    if session.get("prof") and request.path.startswith("/prof"):
        request.max_content_length = TAILLE_MAX_PROF
    else:
        request.max_content_length = TAILLE_MAX_ELEVE
    if (PROF_SUR_CE_PC_SEULEMENT and request.path.startswith("/prof")
            and not sur_ce_pc()):
        abort(403)


def prof_requis(fonction):
    """Décorateur : la page est réservée au professeur."""
    @wraps(fonction)
    def verifier(*args, **kwargs):
        if not session.get("prof"):
            return redirect(url_for("prof_connexion"))
        return fonction(*args, **kwargs)
    return verifier


def eleve_requis(fonction):
    """Décorateur : la page demande un élève identifié."""
    @wraps(fonction)
    def verifier(*args, **kwargs):
        g.eleve = None
        if time.time() - session.get("debut", 0) < DUREE_SESSION_ELEVE:
            g.eleve = bd().execute(
                """SELECT e.*, b.nom AS binome FROM eleves e
                   LEFT JOIN eleves b ON b.id = e.binome_id WHERE e.id=?""",
                (session.get("eleve"),)).fetchone()
        if g.eleve is None:
            return redirect(url_for("accueil"))
        if time.time() - (g.eleve["vu"] or 0) > 20:     # évite d'écrire trop souvent
            with bd():
                bd().execute("UPDATE eleves SET vu=? WHERE id=?",
                             (time.time(), g.eleve["id"]))
        return fonction(*args, **kwargs)
    return verifier


# ---------------------------------------------------------------
# 5. ESPACE ÉLÈVE
# ---------------------------------------------------------------
@app.route("/", methods=["GET", "POST"])
def accueil():
    if request.method == "POST":
        nom, binome = lire_nom("nom"), lire_nom("binome")
        poste = request.form.get("poste", type=int)
        classe = classe_choisie()
        if not nom or not classe or not poste or not 1 <= poste <= 99:
            flash("Remplis ton nom, ta classe et ton numéro de poste.", "erreur")
            return redirect(url_for("accueil"))
        if cle(nom) == cle(binome):
            flash("Ton binôme doit être un autre élève.", "erreur")
            return redirect(url_for("accueil"))
        with bd():
            numero = trouver_ou_creer(nom, classe)
            numero_binome = trouver_ou_creer(binome, classe) if binome else None
            bd().execute("UPDATE eleves SET poste=?, ip=?, vu=?, binome_id=? WHERE id=?",
                         (poste, request.remote_addr, time.time(), numero_binome, numero))
        session["eleve"] = numero
        session["debut"] = time.time()
        return redirect(url_for("eleve"))
    noms = {classe: [] for classe in liste_classes()}
    for e in bd().execute("SELECT nom, classe FROM eleves ORDER BY nom"):
        noms.setdefault(e["classe"], []).append(e["nom"])
    return render_template("accueil.html", classes=liste_classes(), noms=noms)


@app.get("/eleve")
@eleve_requis
def eleve():
    classe = g.eleve["classe"]
    return render_template(
        "eleve.html", eleve=g.eleve,
        messages=messages_pour(classe), etat=etat_classe(classe),
        direct=etat_direct(classe, g.eleve["id"]), internet_coupe=internet["coupe"],
        quiz=bd().execute(
            """SELECT quiz.*, EXISTS (SELECT 1 FROM essais WHERE quiz_id = quiz.id
                 AND eleve_id=?) AS fait
               FROM quiz WHERE etat IN (1, 3) AND classe IN ('', ?) ORDER BY id DESC""",
            (g.eleve["id"], classe)).fetchall(),
        partages=bd().execute(
            "SELECT * FROM partages WHERE classe IN ('', ?) ORDER BY id DESC", (classe,)),
        devoirs=bd().execute(
            "SELECT * FROM devoirs WHERE ouvert=1 AND classe IN ('', ?) ORDER BY id DESC",
            (classe,)).fetchall(),
        depots=bd().execute(
            """SELECT depots.*, devoirs.titre FROM depots
               JOIN devoirs ON devoirs.id = devoir_id
               WHERE ? IN (eleve_id, depots.binome_id)
               ORDER BY depots.id DESC""", (g.eleve["id"],)).fetchall(),
        extensions=",".join(sorted(EXTENSIONS_ELEVE)))


@app.get("/signal")
@eleve_requis
def signal():
    """Appelé toutes les 5 s par la page élève : « je suis connecté ».

    La réponse contient les messages du professeur et l'état de la classe.
    """
    classe = g.eleve["classe"]
    return {"messages": [m["texte"] for m in messages_pour(classe)],
            "internet_coupe": internet["coupe"],
            "etat": etat_classe(classe), **etat_direct(classe, g.eleve["id"])}


@app.get("/fichier/<int:numero>")
@eleve_requis
def telecharger(numero):
    fichier = bd().execute(
        "SELECT * FROM partages WHERE id=? AND classe IN ('', ?)",
        (numero, g.eleve["classe"])).fetchone() or abort(404)
    return send_file(PARTAGES / fichier["disque"], as_attachment=True,
                     download_name=fichier["nom"])


@app.post("/deposer/<int:numero>")
@eleve_requis
def deposer(numero):
    devoir = bd().execute(
        "SELECT * FROM devoirs WHERE id=? AND ouvert=1 AND classe IN ('', ?)",
        (numero, g.eleve["classe"])).fetchone()
    if devoir is None:
        flash("Ce devoir est fermé : dépôt impossible.", "erreur")
        return redirect(url_for("eleve"))

    fichiers = [f for f in request.files.getlist("fichiers") if f.filename]
    if not fichiers:
        flash("Choisis d'abord un fichier.", "erreur")
        return redirect(url_for("eleve"))
    # On vérifie TOUS les fichiers avant d'en enregistrer un seul
    for f in fichiers:
        if Path(nom_simple(f.filename)).suffix.lower() not in EXTENSIONS_ELEVE:
            flash(f"Type de fichier refusé : {nom_simple(f.filename)}. "
                  "Rien n'a été envoyé.", "erreur")
            return redirect(url_for("eleve"))

    maintenant = datetime.now().isoformat(timespec="minutes")
    retard = bool(devoir["limite"]) and maintenant > devoir["limite"]
    dossier = (TRAVAUX / nettoyer(g.eleve["classe"], 30)
               / f"{devoir['id']:03d}_{nettoyer(devoir['titre'], 40)}")
    dossier.mkdir(parents=True, exist_ok=True)
    for f in fichiers:
        original = nom_simple(f.filename)
        auteurs = nettoyer(g.eleve["nom"], 30)
        if g.eleve["binome"]:
            auteurs += "_et_" + nettoyer(g.eleve["binome"], 30)
        debut = (f"PC{g.eleve['poste']:02d}_{auteurs}"
                 f"_{nettoyer(Path(original).stem, 40)}")
        extension = Path(original).suffix.lower()
        with verrou_fichiers:               # on réserve un nom libre
            chemin, essai = dossier / (debut + extension), 2
            # Un ancien travail n'est jamais écrasé
            while fichier_du_depot(chemin.relative_to(TRAVAUX)).exists():
                chemin = dossier / f"{debut}_v{essai}{extension}"
                essai += 1
            chemin.touch()
        try:
            f.save(chemin)
        except OSError:                     # disque plein, par exemple
            chemin.unlink(missing_ok=True)
            raise
        with bd():
            bd().execute(
                """INSERT INTO depots (devoir_id, eleve_id, original, chemin,
                   poste, ip, date, retard, binome_id) VALUES (?,?,?,?,?,?,?,?,?)""",
                (devoir["id"], g.eleve["id"], original,
                 chemin.relative_to(TRAVAUX).as_posix(), g.eleve["poste"],
                 request.remote_addr, maintenant, retard, g.eleve["binome_id"]))
    flash(f"Travail bien reçu : {len(fichiers)} fichier(s)."
          + (" Attention, il est en retard." if retard else ""), "ok")
    return redirect(url_for("eleve"))


@app.post("/quitter")
def quitter():
    session.pop("eleve", None)
    return redirect(url_for("accueil"))


# ---------------------------------------------------------------
# 6. ESPACE PROFESSEUR
# ---------------------------------------------------------------
@app.route("/prof/connexion", methods=["GET", "POST"])
def prof_connexion():
    ligne = bd().execute("SELECT valeur FROM reglages WHERE cle='passe'").fetchone()
    # Le mot de passe se choisit la première fois, uniquement sur ce PC
    if ligne is None and not sur_ce_pc():
        abort(403)
    if request.method == "POST":
        passe = request.form.get("passe", "")
        if ligne is None:
            if len(passe) < 8:
                flash("Choisissez au moins 8 caractères.", "erreur")
                return redirect(url_for("prof_connexion"))
            with bd():
                # On garde une empreinte, jamais le mot de passe lui-même
                bd().execute("INSERT INTO reglages VALUES ('passe', ?)",
                             (generate_password_hash(passe),))
        elif not check_password_hash(ligne["valeur"], passe):
            time.sleep(1)                   # ralentit les essais au hasard
            flash("Mot de passe incorrect.", "erreur")
            return redirect(url_for("prof_connexion"))
        session.clear()
        session["prof"] = True
        return redirect(url_for("prof"))
    return render_template("connexion.html", premiere_fois=ligne is None)


@app.post("/prof/quitter")
def prof_quitter():
    session.clear()
    return redirect(url_for("prof_connexion"))


@app.get("/prof")
@prof_requis
def prof():
    return render_template(
        "prof.html", classes=liste_classes(),
        coupe=internet["coupe"], postes=postes_allumes(),
        attente=dict(bd().execute(
            """SELECT classe, COUNT(*) FROM questions WHERE traitee=0 AND date LIKE ?
               GROUP BY classe""", (aujourdhui(),)).fetchall()),
        adresse=f"http://{adresse_locale()}:{PORT}", dossier=TRAVAUX,
        connectes=bd().execute(
            """SELECT e.*, b.nom AS binome FROM eleves e
               LEFT JOIN eleves b ON b.id = e.binome_id
               WHERE e.vu>? ORDER BY e.poste, e.nom""", (time.time() - 60,)).fetchall(),
        messages=bd().execute("SELECT * FROM messages ORDER BY id DESC").fetchall(),
        quiz=bd().execute(
            """SELECT quiz.*, (SELECT COUNT(*) FROM essais WHERE quiz_id = quiz.id) AS faits
               FROM quiz ORDER BY id DESC""").fetchall(),
        partages=bd().execute("SELECT * FROM partages ORDER BY id DESC").fetchall(),
        devoirs=bd().execute(
            """SELECT devoirs.*, (SELECT COUNT(*) FROM eleves WHERE EXISTS
                 (SELECT 1 FROM depots WHERE devoir_id = devoirs.id
                  AND eleves.id IN (eleve_id, depots.binome_id))) AS rendus
               FROM devoirs ORDER BY devoirs.id DESC""").fetchall())


@app.post("/prof/partager")
@prof_requis
def partager():
    classe = classe_choisie()
    nombre = 0
    for f in request.files.getlist("fichiers"):
        nom = nom_simple(f.filename)
        if not nom:
            continue
        disque = secrets.token_hex(16)      # nom unique sur le disque
        f.save(PARTAGES / disque)
        with bd():
            bd().execute(
                "INSERT INTO partages (nom, disque, taille, classe, date) VALUES (?,?,?,?,?)",
                (nom, disque, (PARTAGES / disque).stat().st_size, classe,
                 datetime.now().isoformat(timespec="minutes")))
        nombre += 1
    flash(f"{nombre} fichier(s) partagé(s)." if nombre else "Choisissez un fichier.",
          "ok" if nombre else "erreur")
    return redirect(url_for("prof"))


@app.post("/prof/retirer/<int:numero>")
@prof_requis
def retirer(numero):
    f = bd().execute("SELECT * FROM partages WHERE id=?", (numero,)).fetchone() or abort(404)
    try:
        (PARTAGES / f["disque"]).unlink(missing_ok=True)
    except PermissionError:                 # Windows : téléchargement en cours
        flash("Un élève télécharge ce fichier. Réessayez dans un instant.", "erreur")
        return redirect(url_for("prof"))
    with bd():
        bd().execute("DELETE FROM partages WHERE id=?", (numero,))
    flash("Fichier retiré du partage.", "ok")
    return redirect(url_for("prof"))


@app.post("/prof/devoir")
@prof_requis
def creer_devoir():
    titre = " ".join(request.form.get("titre", "").split())[:80]
    limite = request.form.get("limite", "")
    try:
        if limite:
            limite = datetime.fromisoformat(limite).isoformat(timespec="minutes")
    except ValueError:
        abort(400)
    if not titre:
        flash("Donnez un titre au devoir.", "erreur")
        return redirect(url_for("prof"))
    with bd():
        bd().execute("INSERT INTO devoirs (titre, consigne, classe, limite) VALUES (?,?,?,?)",
                     (titre, request.form.get("consigne", "").strip()[:2000],
                      classe_choisie(), limite))
    flash("Devoir créé : les élèves peuvent déposer leur travail.", "ok")
    return redirect(url_for("prof"))


def lire_devoir(numero):
    return bd().execute("SELECT * FROM devoirs WHERE id=?", (numero,)).fetchone() or abort(404)


@app.get("/prof/devoir/<int:numero>")
@prof_requis
def voir_devoir(numero):
    devoir = lire_devoir(numero)
    # Une ligne par élève : dans un binôme, chacun a sa propre note
    travaux = {}
    for d in bd().execute(
            """SELECT depots.*, e.id AS qui, e.nom, e.classe, notes.note, notes.remarque
               FROM depots JOIN eleves e ON e.id IN (depots.eleve_id, depots.binome_id)
               LEFT JOIN notes ON notes.devoir_id = depots.devoir_id
                    AND notes.eleve_id = e.id
               WHERE depots.devoir_id=? ORDER BY e.classe, e.nom, depots.id""", (numero,)):
        travaux.setdefault(d["qui"], []).append(d)
    notes = [t[0]["note"] for t in travaux.values() if t[0]["note"] is not None]
    concernes = bd().execute(
        "SELECT * FROM eleves WHERE ?='' OR classe=? ORDER BY classe, nom",
        (devoir["classe"], devoir["classe"]))
    return render_template(
        "devoir.html", devoir=devoir, travaux=travaux,
        moyenne=sum(notes) / len(notes) if notes else None,
        manquants=[e for e in concernes if e["id"] not in travaux])


@app.post("/prof/devoir/<int:numero>/notes")
@prof_requis
def noter(numero):
    lire_devoir(numero)
    with bd():                              # tout est enregistré, ou rien
        for champ, valeur in request.form.items():
            if not re.fullmatch(r"note_\d+", champ):
                continue
            eleve_id = int(champ[5:])
            remarque = request.form.get(f"remarque_{eleve_id}", "").strip()[:300]
            try:
                note = float(valeur.replace(",", ".")) if valeur.strip() else None
            except ValueError:
                abort(400)
            if note is not None and not 0 <= note <= 20:
                abort(400)
            bd().execute("INSERT OR REPLACE INTO notes VALUES (?,?,?,?)",
                         (numero, eleve_id, note, remarque))
    flash("Notes enregistrées.", "ok")
    return redirect(url_for("voir_devoir", numero=numero))


@app.post("/prof/devoir/<int:numero>/ouvrir-fermer")
@prof_requis
def ouvrir_fermer(numero):
    lire_devoir(numero)
    with bd():
        bd().execute("UPDATE devoirs SET ouvert = 1 - ouvert WHERE id=?", (numero,))
    return redirect(url_for("voir_devoir", numero=numero))


@app.get("/prof/depot/<int:numero>")
@prof_requis
def ouvrir_depot(numero):
    d = bd().execute("SELECT * FROM depots WHERE id=?", (numero,)).fetchone() or abort(404)
    chemin = fichier_du_depot(d["chemin"])
    if not chemin.is_file():
        abort(404)
    return send_file(chemin, as_attachment=True)


@app.get("/prof/devoir/<int:numero>/zip")
@prof_requis
def zip_devoir(numero):
    devoir = lire_devoir(numero)
    archive = tempfile.TemporaryFile()      # supprimé tout seul à la fermeture
    absents = []
    with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED) as z:
        for d in bd().execute("SELECT chemin FROM depots WHERE devoir_id=?", (numero,)):
            chemin = fichier_du_depot(d["chemin"])
            if chemin.is_file():
                # Dans le ZIP : un dossier par classe, puis les fichiers
                z.write(chemin, f"{chemin.parent.parent.name}/{chemin.name}")
            else:
                absents.append(d["chemin"])
        if absents:
            z.writestr("FICHIERS_MANQUANTS.txt", "\n".join(absents))
    archive.seek(0)
    return send_file(archive, mimetype="application/zip", as_attachment=True,
                     download_name=f"{nettoyer(devoir['titre'])}.zip")


@app.post("/prof/ouvrir-travaux")
@prof_requis
def ouvrir_travaux():
    """Ouvre le dossier Travaux dans l'Explorateur, sur le PC du professeur."""
    TRAVAUX.mkdir(exist_ok=True)
    try:
        if not sur_ce_pc():
            raise OSError
        os.startfile(TRAVAUX)               # existe seulement sous Windows
        flash("Le dossier Travaux est ouvert dans l'Explorateur de fichiers.", "ok")
    except (OSError, AttributeError):
        flash(f"Les travaux sont dans : {TRAVAUX}", "ok")
    return redirect(url_for("prof"))


@app.post("/prof/message")
@prof_requis
def envoyer_message():
    texte = request.form.get("texte", "").strip()[:500]
    if texte:
        with bd():
            bd().execute("INSERT INTO messages (texte, classe, date) VALUES (?,?,?)",
                         (texte, classe_choisie(),
                          datetime.now().isoformat(timespec="minutes")))
        flash("Message envoyé : il s'affiche chez les élèves en 5 secondes environ.", "ok")
    return redirect(url_for("prof"))


@app.post("/prof/message/<int:numero>/effacer")
@prof_requis
def effacer_message(numero):
    with bd():
        bd().execute("DELETE FROM messages WHERE id=?", (numero,))
    return redirect(url_for("prof"))


# ----- Classes, listes d'élèves et carnet de notes -----
@app.post("/prof/classe")
@prof_requis
def ajouter_classe():
    nom = lire_nom("nom")[:30]
    if nom:
        with bd():
            bd().execute("INSERT OR IGNORE INTO classes VALUES (?)", (nom,))
        flash(f"Classe {nom} ajoutée.", "ok")
    return redirect(url_for("prof"))


def classe_demandee():
    """Lit la classe dans l'adresse : /prof/classe?nom=TC1"""
    nom = request.args.get("nom", "")
    return nom if nom in liste_classes() else abort(404)


@app.get("/prof/classe")
@prof_requis
def voir_classe():
    classe = classe_demandee()
    return render_template("classe.html", classe=classe, eleves=bd().execute(
        "SELECT * FROM eleves WHERE classe=? ORDER BY nom", (classe,)).fetchall())


@app.post("/prof/classe/eleves")
@prof_requis
def importer_eleves():
    classe = classe_demandee()
    # Un élève par ligne ; un copier-coller depuis Excel fonctionne aussi
    noms = [n for ligne in request.form.get("liste", "").splitlines()
            if (n := " ".join(ligne.split())[:80])]
    avant = bd().execute("SELECT COUNT(*) FROM eleves").fetchone()[0]
    with bd():
        for nom in noms:
            trouver_ou_creer(nom, classe)
    apres = bd().execute("SELECT COUNT(*) FROM eleves").fetchone()[0]
    deja = len(noms) - (apres - avant)
    flash(f"{apres - avant} élève(s) ajouté(s)."
          + (f" {deja} nom(s) déjà dans la liste." if deja else ""), "ok")
    return redirect(url_for("voir_classe", nom=classe))


# Titres de colonnes reconnus, en français et en arabe
TITRES = {
    "complet": ("nom et prénom", "nom et prénoms", "nom prénom", "prénom et nom", "nom complet",
                "élève", "élèves", "nom de l'élève", "الاسم الكامل", "الاسم والنسب",
                "الاسم و النسب", "النسب والاسم", "النسب و الاسم"),
    "nom": ("nom", "noms", "nom de famille", "النسب", "الاسم العائلي"),
    "prenom": ("prénom", "prénoms", "الاسم", "الاسم الشخصي"),
}


def en_texte(cellule):
    return "" if cellule is None else " ".join(str(cellule).split())[:200]


def lire_feuilles(nom, contenu):
    """Lit un fichier Excel ou CSV : liste de (nom de feuille, lignes)."""
    extension = Path(nom).suffix.lower()
    try:
        if extension in (".xlsx", ".xlsm"):
            classeur = openpyxl.load_workbook(io.BytesIO(contenu), data_only=True)
            brut = [(f.title, f.iter_rows(max_row=2000, max_col=40, values_only=True))
                    for f in classeur.worksheets]
        elif extension == ".xls":
            classeur = xlrd.open_workbook(file_contents=contenu)
            brut = [(f.name, [f.row_values(i, 0, 40) for i in range(min(f.nrows, 2000))])
                    for f in classeur.sheets()]
        elif extension in (".csv", ".txt"):
            if contenu.startswith((b"\xff\xfe", b"\xfe\xff")):
                texte = contenu.decode("utf-16")
            else:
                try:
                    texte = contenu.decode("utf-8-sig")
                except UnicodeDecodeError:  # CSV enregistré par Excel sous Windows
                    texte = contenu.decode("cp1252", errors="replace")
            texte = re.sub(r"^sep=.\r?\n", "", texte)
            debut = texte[:5000]
            separateur = max(";\t,", key=debut.count)      # le plus fréquent
            brut = [("CSV", list(csv.reader(io.StringIO(texte), delimiter=separateur))[:2000])]
        else:
            raise ValueError("Choisissez un fichier Excel (.xlsx, .xls) ou CSV.")
        feuilles = [(titre, [[en_texte(c) for c in ligne[:40]] for ligne in lignes])
                    for titre, lignes in brut]
    except ValueError as e:
        if str(e).startswith("Choisissez"):
            raise
        raise ValueError("Ce fichier est illisible.") from e
    except Exception as e:                  # fichier abîmé ou protégé par mot de passe
        raise ValueError("Ce fichier est illisible. Est-il protégé par un mot de passe ?") from e
    for _, lignes in feuilles:              # lignes vides à la fin de la feuille
        while lignes and not any(lignes[-1]):
            lignes.pop()
    return [(titre, lignes) for titre, lignes in feuilles if lignes]


def deviner_colonnes(lignes):
    """Trouve la première ligne d'élèves et les colonnes du nom et du prénom."""
    titres = {genre: {simplifier(t) for t in liste} for genre, liste in TITRES.items()}
    for i, ligne in enumerate(lignes[:40]):
        place = {}
        for colonne, cellule in enumerate(ligne):
            for genre, connus in titres.items():
                if simplifier(cellule) in connus:
                    place.setdefault(genre, colonne)
        if "nom" in place and "prenom" in place:
            return {"debut": i + 1, "nom": place["nom"], "prenom": place["prenom"]}
        if place:
            seule = place.get("complet", place.get("nom", place.get("prenom")))
            return {"debut": i + 1, "nom": seule, "prenom": -1}
    # Pas de titres : on prend la colonne qui contient le plus de textes sans chiffre
    def nombre_de_noms(colonne):
        return sum(1 for x in lignes if colonne < len(x)
                   and re.search(r"[^\W\d_]{2}", x[colonne]) and not re.search(r"\d", x[colonne]))
    largeur = max(map(len, lignes))
    return {"debut": 0, "nom": max(range(largeur), key=nombre_de_noms), "prenom": -1}


@app.post("/prof/classe/fichier")
@prof_requis
def importer_fichier():
    """Lit le fichier et affiche une vérification : rien n'est encore ajouté."""
    classe = classe_demandee()
    f = request.files.get("fichier")
    try:
        if f is None or not f.filename:
            raise ValueError("Choisissez un fichier Excel (.xlsx, .xls) ou CSV.")
        contenu = f.read(20 * 1024 * 1024 + 1)
        if len(contenu) > 20 * 1024 * 1024:
            raise ValueError("Ce fichier est trop gros pour une liste d'élèves.")
        feuilles = [{"titre": titre, "lignes": lignes, **deviner_colonnes(lignes)}
                    for titre, lignes in lire_feuilles(f.filename, contenu)]
        if not feuilles:
            raise ValueError("Ce fichier est vide.")
    except ValueError as e:
        flash(str(e), "erreur")
        return redirect(url_for("voir_classe", nom=classe))
    return render_template("importer.html", classe=classe, feuilles=feuilles,
                           fichier=nom_simple(f.filename))


@app.post("/prof/eleve/<int:numero>/retirer")
@prof_requis
def retirer_eleve(numero):
    e = bd().execute("SELECT * FROM eleves WHERE id=?", (numero,)).fetchone() or abort(404)
    if bd().execute("""SELECT 1 FROM depots WHERE ? IN (eleve_id, binome_id)
                       UNION SELECT 1 FROM essais WHERE eleve_id=?""",
                    (numero, numero)).fetchone():
        flash(f"{e['nom']} a déjà rendu un travail ou un quiz : impossible de le retirer.", "erreur")
    else:
        with bd():
            bd().execute("UPDATE eleves SET binome_id=NULL WHERE binome_id=?", (numero,))
            bd().execute("DELETE FROM questions WHERE eleve_id=?", (numero,))
            bd().execute("DELETE FROM votes WHERE eleve_id=?", (numero,))
            bd().execute("DELETE FROM eleves WHERE id=?", (numero,))
        flash(f"{e['nom']} retiré de la liste.", "ok")
    return redirect(url_for("voir_classe", nom=e["classe"]))


def pour_excel(texte):
    """Empêche Excel de prendre un nom comme « =A1 » pour une formule."""
    return "'" + texte if texte.startswith(("=", "+", "-", "@")) else texte


def virgule(nombre):
    return f"{nombre:.2f}".rstrip("0").rstrip(".").replace(".", ",")


@app.get("/prof/classe/notes")
@prof_requis
def exporter_notes():
    """Carnet de notes : une ligne par élève, une colonne par devoir ou quiz."""
    classe = classe_demandee()
    devoirs = bd().execute("SELECT * FROM devoirs WHERE classe IN ('', ?) ORDER BY id",
                           (classe,)).fetchall()
    notes = {(n["devoir_id"], n["eleve_id"]): n["note"]
             for n in bd().execute("SELECT * FROM notes WHERE note IS NOT NULL")}
    # Un quiz reste hors du carnet tant qu'il est en brouillon
    liste_quiz = bd().execute(
        "SELECT * FROM quiz WHERE etat > 0 AND classe IN ('', ?) ORDER BY id",
        (classe,)).fetchall()
    essais = {(n["quiz_id"], n["eleve_id"]): n["note"]
              for n in bd().execute("SELECT * FROM essais")}
    rendus = set()
    for d in bd().execute("SELECT devoir_id, eleve_id, binome_id FROM depots"):
        rendus |= {(d["devoir_id"], d["eleve_id"]), (d["devoir_id"], d["binome_id"])}

    texte = io.StringIO()
    tableau = csv.writer(texte, delimiter=";")    # « ; » : séparateur d'Excel en français
    tableau.writerow(["Élève"] + [pour_excel(d["titre"]) for d in devoirs]
                     + ["Quiz : " + q["titre"] for q in liste_quiz] + ["Moyenne"])
    for e in bd().execute("SELECT * FROM eleves WHERE classe=? ORDER BY nom", (classe,)):
        ligne, valeurs = [pour_excel(e["nom"])], []
        for d in devoirs:
            repere = (d["id"], e["id"])
            if repere in notes:
                valeurs.append(notes[repere])
                ligne.append(virgule(notes[repere]))
            else:
                ligne.append("À noter" if repere in rendus else "Non rendu")
        for q in liste_quiz:
            note = essais.get((q["id"], e["id"]))
            if note is None:
                ligne.append("Non fait")
            else:
                valeurs.append(note)
                ligne.append(virgule(note))
        ligne.append(virgule(sum(valeurs) / len(valeurs)) if valeurs else "")
        tableau.writerow(ligne)
    # « utf-8-sig » : pour qu'Excel affiche bien les accents et l'arabe
    return send_file(io.BytesIO(texte.getvalue().encode("utf-8-sig")), mimetype="text/csv",
                     as_attachment=True, download_name=f"Notes_{nettoyer(classe)}.csv")


# ---------------------------------------------------------------
# 7. QUIZ
# ---------------------------------------------------------------
# Le signe placé devant une réponse indique le type de la question
SIGNES = {"*": "qcm", "-": "qcm", "–": "qcm", "•": "qcm",
          "=": "ecrite", "+": "relier", ">": "ordre"}


def signe(ligne):
    """Donne le type annoncé par le premier caractère de la ligne, ou None."""
    ligne = ligne.strip()
    return SIGNES.get(ligne[0]) if len(ligne) > 1 else None


def lire_questions(texte):
    """Transforme le texte du professeur en liste de questions.

    Une ligne vide sépare deux questions. Signes placés devant les réponses :
      * bonne réponse, - mauvaise réponse      -> QCM
      = réponse acceptée                       -> réponse à écrire
      + gauche => droite                       -> éléments à relier
      > étape (écrites dans le bon ordre)      -> étapes à remettre dans l'ordre
    En cas d'erreur, ValueError explique le problème.
    """
    questions = []
    blocs = re.split(r"\n[ \t]*\n", texte.replace("\r\n", "\n").strip("\n"))
    for numero, bloc in enumerate((b for b in blocs if b.strip()), start=1):
        try:
            questions.append(lire_une_question(bloc.rstrip().split("\n")))
        except ValueError as e:
            raise ValueError(f"Question {numero} : {e}") from None
    if not questions:
        raise ValueError("Écrivez au moins une question.")
    return questions


def lire_une_question(lignes):
    genre = signe(lignes[-1])               # la dernière ligne donne le type
    if genre is None:
        raise ValueError("la dernière ligne doit être une réponse, avec un signe devant "
                         "(* - = + ou >). Laissez une ligne vide entre deux questions.")
    if genre == "qcm":                      # les réponses suivent la première ligne * ou -
        debut = next(i for i, x in enumerate(lignes) if signe(x) == "qcm")
        for ligne in lignes[debut:]:
            if signe(ligne) != "qcm":
                raise ValueError(f"la ligne « {ligne.strip()[:60]} » doit commencer par * ou -. "
                                 "Laissez une ligne vide entre deux questions.")
    else:                                   # on remonte tant que le signe est le même
        debut = len(lignes)
        while debut and signe(lignes[debut - 1]) == genre:
            debut -= 1
    enonce = "\n".join(x.rstrip() for x in lignes[:debut])
    reponses = [x.strip()[1:].strip() for x in lignes[debut:]]
    if not enonce.strip():
        raise ValueError("il manque l'énoncé.")
    question = {"type": genre, "enonce": enonce}

    if genre == "qcm":
        choix = [{"texte": texte, "juste": ligne.strip()[0] == "*"}
                 for ligne, texte in zip(lignes[debut:], reponses)]
        justes = sum(c["juste"] for c in choix)
        if len(choix) < 2:
            raise ValueError("il faut au moins deux réponses (* ou -).")
        if justes == 0:
            raise ValueError("marquez la bonne réponse avec *.")
        question.update(choix=choix, plusieurs=justes > 1)
    elif genre == "ecrite":
        question["acceptees"] = reponses
    elif genre == "relier":
        paires = [[p.strip() for p in re.split(r"=>|->|→", r, maxsplit=1)] for r in reponses]
        for paire, r in zip(paires, reponses):
            if len(paire) != 2 or not all(paire):
                raise ValueError(f"écrivez « {r[:60]} » sous la forme : + gauche => droite")
        if len({droite for _, droite in paires}) < 2:
            raise ValueError("il faut au moins deux éléments différents à droite.")
        question["paires"] = paires
    else:
        if len(set(reponses)) < 2:
            raise ValueError("il faut au moins deux étapes différentes.")
        question["etapes"] = reponses
    return question


def questions_pour(quiz, eleve_id):
    """Questions dans l'ordre de cet élève.

    Le hasard part toujours du même nombre pour un élève : il retrouve donc
    le même ordre s'il recharge la page, mais son voisin en a un autre.
    """
    questions = lire_questions(quiz["texte"])
    for i, q in enumerate(questions):
        q["numero"] = i
        # Ici on mélange toujours, sinon l'ordre affiché donnerait la réponse
        hasard = random.Random(f"{quiz['id']}-{eleve_id}-{i}")
        if q["type"] == "relier":
            q["droites"] = sorted({droite for _, droite in q["paires"]})
            hasard.shuffle(q["droites"])
        elif q["type"] == "ordre":
            q["melange"] = list(q["etapes"])
            while q["melange"] == q["etapes"]:
                hasard.shuffle(q["melange"])
    if quiz["melanger"]:
        hasard = random.Random(f"{quiz['id']}-{eleve_id}")
        hasard.shuffle(questions)
        for q in questions:
            if q["type"] == "qcm":
                hasard.shuffle(q["choix"])
    return questions


def simplifier(texte):
    """« Mémoire  VIVE. » devient « memoire vive » : on ne juge pas la forme."""
    texte = unicodedata.normalize("NFKD", cle(texte))
    texte = "".join(c for c in texte if not unicodedata.combining(c))  # sans accents
    texte = re.sub(r"(?<=\d),(?=\d)", ".", texte.replace("’", "'"))    # 3,5 = 3.5
    return texte.rstrip(" .") or texte


def est_juste(q, reponses, ajoutees=()):
    """Corrige une question. reponses : ce que l'élève a envoyé pour elle."""
    if q["type"] == "ecrite":
        return simplifier(" ".join(reponses)) in {
            simplifier(r) for r in (*q["acceptees"], *ajoutees)}
    if q["type"] == "qcm":                  # il faut toutes les bonnes, et elles seules
        return set(reponses) == {str(i) for i, c in enumerate(q["choix"]) if c["juste"]}
    # Relier et ordre : l'élève envoie des numéros de la liste mélangée
    liste = q["droites"] if q["type"] == "relier" else q["melange"]
    numeros = {str(i): texte for i, texte in enumerate(liste)}
    donnees = [numeros.get(r) for r in reponses]
    if q["type"] == "relier":
        return donnees == [droite for _, droite in q["paires"]]
    return len(set(reponses)) == len(reponses) and donnees == q["etapes"]


def note_sur_20(justes):
    return round(20 * justes.count("1") / len(justes), 2)


def reponses_ajoutees(numero):
    """Réponses écrites que le professeur a acceptées après coup."""
    ajoutees = {}
    for r in bd().execute("SELECT * FROM acceptees WHERE quiz_id=?", (numero,)):
        ajoutees.setdefault(r["question"], []).append(r["texte"])
    return ajoutees


def empreinte(quiz):
    """Change si le professeur modifie le quiz pendant qu'une page est ouverte."""
    return hashlib.sha256(f"{quiz['texte']}{quiz['melanger']}".encode()).hexdigest()[:16]


def quiz_de_la_classe(numero, etat):
    return bd().execute("SELECT * FROM quiz WHERE id=? AND etat=? AND classe IN ('', ?)",
                        (numero, etat, g.eleve["classe"])).fetchone()


# ----- Côté élève -----
@app.route("/quiz/<int:numero>", methods=["GET", "POST"])
@eleve_requis
def faire_quiz(numero):
    quiz = quiz_de_la_classe(numero, OUVERT)
    if quiz is None:
        flash("Ce quiz est fermé.", "erreur")
        return redirect(url_for("eleve"))
    # Avec un binôme, le résultat compte pour les deux élèves
    auteurs = [n for n in (g.eleve["id"], g.eleve["binome_id"]) if n]
    for auteur in auteurs:
        if bd().execute("SELECT 1 FROM essais WHERE quiz_id=? AND eleve_id=?",
                        (numero, auteur)).fetchone():
            flash("Ce quiz a déjà été envoyé par toi ou ton binôme.", "erreur")
            return redirect(url_for("eleve"))
    questions = questions_pour(quiz, g.eleve["id"])
    if request.method == "GET":
        return render_template("quiz_eleve.html", quiz=quiz, questions=questions,
                               eleve=g.eleve, empreinte=empreinte(quiz))

    if request.form.get("empreinte") != empreinte(quiz):
        flash("Le professeur a modifié le quiz : recommence avec la nouvelle version.", "erreur")
        return redirect(url_for("faire_quiz", numero=numero))
    justes, ecrits = ["0"] * len(questions), {}
    ajoutees = reponses_ajoutees(numero)
    for q in questions:
        reponses = request.form.getlist(f"q{q['numero']}")
        if q["type"] == "ecrite":           # gardée pour que le professeur la relise
            reponses = [" ".join(" ".join(reponses).split())[:200]]
            ecrits[q["numero"]] = reponses[0]
        if est_juste(q, reponses, ajoutees.get(q["numero"], ())):
            justes[q["numero"]] = "1"
    note = note_sur_20(justes)
    try:
        with bd():
            for auteur in auteurs:
                bd().execute("INSERT INTO essais VALUES (?,?,?,?,?,?,?,?)",
                             (numero, auteur, "".join(justes), note, g.eleve["poste"],
                              request.remote_addr,
                              datetime.now().isoformat(timespec="minutes"),
                              json.dumps(ecrits, ensure_ascii=False)))
    except sqlite3.IntegrityError:          # double clic : le premier envoi compte
        return redirect(url_for("eleve"))
    flash(f"Quiz envoyé : {justes.count('1')} bonne(s) réponse(s) sur {len(questions)}, "
          f"soit {virgule(note)} / 20.", "ok")
    return redirect(url_for("eleve"))


@app.get("/quiz/<int:numero>/correction")
@eleve_requis
def correction(numero):
    quiz = quiz_de_la_classe(numero, CORRIGE) or abort(404)
    questions, ajoutees = lire_questions(quiz["texte"]), reponses_ajoutees(numero)
    for i, q in enumerate(questions):
        if q["type"] == "ecrite":
            q["acceptees"] += ajoutees.get(i, [])
    return render_template("correction.html", quiz=quiz, questions=questions)


# ----- Côté professeur -----
def lire_quiz(numero):
    return bd().execute("SELECT * FROM quiz WHERE id=?", (numero,)).fetchone() or abort(404)


def nombre_essais(numero):
    return bd().execute("SELECT COUNT(*) FROM essais WHERE quiz_id=?", (numero,)).fetchone()[0]


@app.route("/prof/quiz/nouveau", methods=["GET", "POST"])
@app.route("/prof/quiz/<int:numero>/modifier", methods=["GET", "POST"])
@prof_requis
def ecrire_quiz(numero=None):
    quiz = dict(lire_quiz(numero)) if numero else {
        "titre": "", "classe": "", "texte": "", "melanger": 1}
    if numero and nombre_essais(numero):
        flash("Des élèves ont déjà répondu : ce quiz ne peut plus être modifié.", "erreur")
        return redirect(url_for("voir_quiz", numero=numero))
    probleme = None
    if request.method == "POST":
        quiz.update(titre=lire_nom("titre"), classe=classe_choisie(),
                    texte=request.form.get("texte", "")[:100000],
                    melanger=int("melanger" in request.form))
        try:
            if not quiz["titre"]:
                raise ValueError("Donnez un titre au quiz.")
            lire_questions(quiz["texte"])
        except ValueError as e:
            probleme = str(e)               # on réaffiche la page sans perdre le texte
        else:
            valeurs = (quiz["titre"], quiz["classe"], quiz["texte"], quiz["melanger"])
            with bd():
                if numero:
                    bd().execute("UPDATE quiz SET titre=?, classe=?, texte=?, melanger=? "
                                 "WHERE id=?", (*valeurs, numero))
                else:
                    numero = bd().execute(
                        "INSERT INTO quiz (titre, classe, texte, melanger) VALUES (?,?,?,?)",
                        valeurs).lastrowid
            flash("Quiz enregistré. Vérifiez-le ci-dessous.", "ok")
            return redirect(url_for("voir_quiz", numero=numero))
    return render_template("quiz_ecrire.html", quiz=quiz, numero=numero,
                           probleme=probleme, classes=liste_classes())


@app.get("/prof/quiz/<int:numero>")
@prof_requis
def voir_quiz(numero):
    quiz = lire_quiz(numero)
    questions = lire_questions(quiz["texte"])
    essais = bd().execute(
        """SELECT essais.*, nom, classe FROM essais JOIN eleves ON eleves.id = eleve_id
           WHERE quiz_id=? ORDER BY classe, nom""", (numero,)).fetchall()
    ajoutees = reponses_ajoutees(numero)
    for i, q in enumerate(questions):       # pourcentage de réussite par question
        q["reussite"] = (round(100 * sum(e["justes"][i] == "1" for e in essais) / len(essais))
                         if essais else None)
        if q["type"] == "ecrite":
            q["acceptees"] += ajoutees.get(i, [])
            # Réponses comptées fausses, regroupées : {forme simple: [texte, nombre]}
            q["refusees"] = {}
            for e in essais:
                ecrit = json.loads(e["ecrits"] or "{}").get(str(i), "")
                if ecrit and e["justes"][i] == "0":
                    q["refusees"].setdefault(simplifier(ecrit), [ecrit, 0])[1] += 1
    faits = {e["eleve_id"] for e in essais}
    concernes = bd().execute(
        "SELECT * FROM eleves WHERE ?='' OR classe=? ORDER BY classe, nom",
        (quiz["classe"], quiz["classe"]))
    return render_template(
        "quiz_prof.html", quiz=quiz, questions=questions, essais=essais,
        moyenne=sum(e["note"] for e in essais) / len(essais) if essais else None,
        manquants=[e for e in concernes if e["id"] not in faits])


@app.post("/prof/quiz/<int:numero>/etat")
@prof_requis
def changer_etat(numero):
    lire_quiz(numero)
    etat = request.form.get("etat", type=int)
    if etat not in (OUVERT, FERME, CORRIGE):
        abort(400)
    with bd():
        bd().execute("UPDATE quiz SET etat=? WHERE id=?", (etat, numero))
    return redirect(url_for("voir_quiz", numero=numero))


@app.post("/prof/quiz/<int:numero>/accepter/<int:question>")
@prof_requis
def accepter_reponse(numero, question):
    """Compte juste une réponse écrite imprévue, puis recalcule les notes."""
    questions = lire_questions(lire_quiz(numero)["texte"])
    texte = request.form.get("texte", "").strip()[:200]
    if question >= len(questions) or questions[question]["type"] != "ecrite" or not texte:
        abort(400)
    corriges = 0
    with bd():
        bd().execute("INSERT INTO acceptees VALUES (?,?,?)", (numero, question, texte))
        for e in bd().execute("SELECT * FROM essais WHERE quiz_id=?", (numero,)).fetchall():
            ecrit = json.loads(e["ecrits"] or "{}").get(str(question), "")
            if e["justes"][question] == "0" and simplifier(ecrit) == simplifier(texte):
                justes = e["justes"][:question] + "1" + e["justes"][question + 1:]
                bd().execute("UPDATE essais SET justes=?, note=? WHERE quiz_id=? AND eleve_id=?",
                             (justes, note_sur_20(justes), numero, e["eleve_id"]))
                corriges += 1
    flash(f"Réponse « {texte} » acceptée : {corriges} note(s) recalculée(s).", "ok")
    return redirect(url_for("voir_quiz", numero=numero))


@app.post("/prof/quiz/<int:numero>/nouvel-essai/<int:eleve_id>")
@prof_requis
def nouvel_essai(numero, eleve_id):
    with bd():
        bd().execute("DELETE FROM essais WHERE quiz_id=? AND eleve_id=?", (numero, eleve_id))
    flash("Cet élève peut refaire le quiz.", "ok")
    return redirect(url_for("voir_quiz", numero=numero))


@app.post("/prof/quiz/<int:numero>/supprimer")
@prof_requis
def supprimer_quiz(numero):
    lire_quiz(numero)
    if nombre_essais(numero):
        flash("Des élèves ont déjà répondu : ce quiz ne peut pas être supprimé.", "erreur")
        return redirect(url_for("voir_quiz", numero=numero))
    with bd():
        bd().execute("DELETE FROM quiz WHERE id=?", (numero,))
    flash("Quiz supprimé.", "ok")
    return redirect(url_for("prof"))


# ---------------------------------------------------------------
# 8. COURS EN DIRECT : leçon, minuteur, questions, sondage, tirage
# ---------------------------------------------------------------
SONDAGES_PRETS = {
    "compris": ("As-tu compris ?",
                ["J'ai compris", "J'ai encore un doute", "Je n'ai pas compris"]),
    "vraifaux": ("Vrai ou faux ?", ["Vrai", "Faux"]),
    "abcd": ("Quelle est la bonne réponse ?", ["A", "B", "C", "D"]),
}
QUESTIONS_EN_ATTENTE_MAX = 3                # par élève, pour éviter les abus


def aujourdhui():
    """Modèle pour LIKE : toutes les heures de la journée."""
    return datetime.now().strftime("%Y-%m-%d") + "%"


def lignes(texte):
    return [x.strip() for x in (texte or "").splitlines() if x.strip()]


def lire_direct(classe):
    """Leçon en cours dans la classe : contenu, étape actuelle, minuteur."""
    d = bd().execute(
        """SELECT direct.*, titre, objectifs, etapes, retenir FROM direct
           LEFT JOIN lecons ON lecons.id = lecon_id WHERE classe=?""", (classe,)).fetchone()
    resultat = {"lecon": None, "reste": None}
    if d is None:
        return resultat
    if d["titre"] is not None:
        etapes = lignes(d["etapes"])
        resultat["lecon"] = {
            "titre": d["titre"], "objectifs": lignes(d["objectifs"]), "etapes": etapes,
            "retenir": d["retenir"], "etape": min(d["etape"], len(etapes))}
    # Après la fin, « Temps écoulé » reste affiché pendant 2 minutes
    if d["fin"] and d["fin"] - time.time() > -120:
        resultat["reste"] = max(0, round(d["fin"] - time.time()))
    return resultat


def modifier_direct(classe, **valeurs):
    with bd():
        bd().execute("INSERT OR IGNORE INTO direct (classe) VALUES (?)", (classe,))
        for colonne, valeur in valeurs.items():     # noms écrits dans ce programme
            bd().execute(f"UPDATE direct SET {colonne}=? WHERE classe=?", (valeur, classe))


def dernier_sondage(classe):
    """Dernier sondage du jour, avec le nombre de votes pour chaque choix."""
    s = bd().execute("SELECT * FROM sondages WHERE classe=? AND date LIKE ? "
                     "ORDER BY id DESC LIMIT 1", (classe, aujourdhui())).fetchone()
    if s is None:
        return None
    compte = dict(bd().execute("SELECT choix, COUNT(*) FROM votes WHERE sondage_id=? "
                               "GROUP BY choix", (s["id"],)).fetchall())
    total = sum(compte.values())
    return {**dict(s), "total": total, "resultats": [
        {"texte": texte, "votes": compte.get(i, 0),
         "part": round(100 * compte.get(i, 0) / total) if total else 0}
        for i, texte in enumerate(json.loads(s["choix"]))]}


def etat_direct(classe, eleve_id=None):
    """Ce que voit la classe. Sans eleve_id : version pour le vidéoprojecteur."""
    direct, sondage = lire_direct(classe), dernier_sondage(classe)
    mon_vote = None
    if sondage and eleve_id:
        vote = bd().execute("SELECT choix FROM votes WHERE sondage_id=? AND eleve_id=?",
                            (sondage["id"], eleve_id)).fetchone()
        mon_vote = vote["choix"] if vote else None
    questions = bd().execute(
        """SELECT * FROM questions WHERE classe=? AND date LIKE ?
           AND (publique=1 OR eleve_id=?) ORDER BY id DESC LIMIT 10""",
        (classe, aujourdhui(), eleve_id)).fetchall()
    return {"reste": direct["reste"], "html": render_template(
        "direct.html", lecon=direct["lecon"], sondage=sondage, mon_vote=mon_vote,
        questions=questions, eleve_id=eleve_id)}


# ----- Côté élève : ces pages répondent un court message -----
@app.post("/question")
@eleve_requis
def poser_question():
    """Un texte vide veut dire : l'élève lève la main."""
    texte = request.form.get("texte", "").strip()[:300]
    attente = [q["texte"] for q in bd().execute(
        "SELECT texte FROM questions WHERE eleve_id=? AND traitee=0 AND date LIKE ?",
        (g.eleve["id"], aujourdhui()))]
    if not texte and "" in attente:
        return {"message": "Ta main est déjà levée."}
    if len(attente) >= QUESTIONS_EN_ATTENTE_MAX:
        return {"message": "Attends d'abord la réponse à tes questions."}
    with bd():
        bd().execute("INSERT INTO questions (eleve_id, classe, texte, date) VALUES (?,?,?,?)",
                     (g.eleve["id"], g.eleve["classe"], texte,
                      datetime.now().isoformat(timespec="minutes")))
    return {"message": "Question envoyée au professeur." if texte else "Le professeur est prévenu."}


@app.post("/question/<int:numero>/annuler")
@eleve_requis
def annuler_question(numero):
    with bd():
        bd().execute("DELETE FROM questions WHERE id=? AND eleve_id=? AND traitee=0",
                     (numero, g.eleve["id"]))
    return {"message": ""}


@app.post("/voter/<int:numero>")
@eleve_requis
def voter(numero):
    s = bd().execute("SELECT * FROM sondages WHERE id=? AND classe=? AND ouvert=1",
                     (numero, g.eleve["classe"])).fetchone()
    choix = request.form.get("choix", type=int)
    if s is None:
        return {"message": "Ce sondage est terminé."}
    if choix is None or not 0 <= choix < len(json.loads(s["choix"])):
        abort(400)
    with bd():                              # voter de nouveau remplace le premier vote
        bd().execute("INSERT OR REPLACE INTO votes VALUES (?,?,?)",
                     (numero, g.eleve["id"], choix))
    return {"message": "Réponse enregistrée. Tu peux encore la changer."}


# ----- Côté professeur -----
def retour_cours(classe):
    return redirect(url_for("cours", nom=classe))


@app.get("/prof/cours")
@prof_requis
def cours():
    classe = classe_demandee()
    direct = lire_direct(classe)
    lecon, duree = direct["lecon"], None
    if lecon and lecon["etape"] < len(lecon["etapes"]):
        # « Activité (15 min) » : la durée est proposée pour le minuteur
        trouve = re.search(r"\((\d{1,3})\s*min\w*\)", lecon["etapes"][lecon["etape"]])
        duree = int(trouve[1]) if trouve else None
    return render_template(
        "cours.html", classe=classe, classes=liste_classes(), lecon=lecon,
        coupe=internet["coupe"], postes=postes_allumes(),
        reste=direct["reste"], duree=duree, sondage=dernier_sondage(classe),
        prets=SONDAGES_PRETS, tirage=session.pop("tirage", None),
        lecons=bd().execute("SELECT * FROM lecons ORDER BY titre").fetchall(),
        questions=bd().execute(
            """SELECT questions.*, nom, poste FROM questions
               JOIN eleves ON eleves.id = eleve_id
               WHERE questions.classe=? AND traitee=0 AND date LIKE ? ORDER BY questions.id""",
            (classe, aujourdhui())).fetchall())


@app.post("/prof/cours/lecon")
@prof_requis
def conduire_lecon():
    """Commencer une leçon, changer d'étape ou arrêter."""
    classe, action = classe_demandee(), request.form.get("action")
    if action == "commencer":
        numero = request.form.get("lecon", type=int)
        lire_lecon(numero)
        modifier_direct(classe, lecon_id=numero, etape=0, fin=None)
    elif action == "arreter":
        modifier_direct(classe, lecon_id=None, etape=0, fin=None)
    else:
        etape = request.form.get("etape", type=int)
        lecon = lire_direct(classe)["lecon"]
        if lecon is None or etape is None or not 0 <= etape <= len(lecon["etapes"]):
            abort(400)
        modifier_direct(classe, etape=etape, fin=None)
    return retour_cours(classe)


@app.post("/prof/cours/minuteur")
@prof_requis
def regler_minuteur():
    classe = classe_demandee()
    minutes = request.form.get("minutes", type=int)
    if minutes is None or not 0 <= minutes <= 180:
        abort(400)
    modifier_direct(classe, fin=time.time() + 60 * minutes if minutes else None)
    return retour_cours(classe)


@app.post("/prof/cours/question/<int:numero>")
@prof_requis
def repondre_question(numero):
    q = bd().execute("SELECT * FROM questions WHERE id=?", (numero,)).fetchone() or abort(404)
    reponse = request.form.get("reponse", "").strip()[:1000]
    # Une réponse à toute la classe est affichée sans le nom de l'élève
    publique = int(request.form.get("pour") == "classe" and bool(q["texte"] and reponse))
    with bd():
        bd().execute("UPDATE questions SET reponse=?, publique=?, traitee=1 WHERE id=?",
                     (reponse, publique, numero))
    return retour_cours(q["classe"])


@app.post("/prof/cours/sondage")
@prof_requis
def lancer_sondage():
    classe = classe_demandee()
    question, choix = SONDAGES_PRETS.get(request.form.get("pret"), (None, None))
    if question is None:
        question = request.form.get("question", "").strip()[:200]
        choix = [c[:100] for c in lignes(request.form.get("choix", ""))][:8]
        if not question or len(choix) < 2:
            flash("Écrivez une question et au moins deux choix, un par ligne.", "erreur")
            return retour_cours(classe)
    with bd():
        bd().execute("UPDATE sondages SET ouvert=0 WHERE classe=?", (classe,))
        bd().execute("INSERT INTO sondages (classe, question, choix, date) VALUES (?,?,?,?)",
                     (classe, question, json.dumps(choix, ensure_ascii=False),
                      datetime.now().isoformat(timespec="minutes")))
    return retour_cours(classe)


@app.post("/prof/cours/sondage/<int:numero>")
@prof_requis
def changer_sondage(numero):
    s = bd().execute("SELECT * FROM sondages WHERE id=?", (numero,)).fetchone() or abort(404)
    # « montrer » ferme le vote et affiche les résultats ; « fermer » cache tout
    montrer = int(request.form.get("action") == "montrer")
    with bd():
        bd().execute("UPDATE sondages SET ouvert=0, montrer=? WHERE id=?", (montrer, numero))
    return retour_cours(s["classe"])


@app.post("/prof/cours/tirage")
@prof_requis
def tirer_au_sort():
    """Choisit un élève connecté. Chacun passe une fois avant de recommencer."""
    classe = classe_demandee()
    presents = {e["id"]: e["nom"] for e in bd().execute(
        "SELECT id, nom FROM eleves WHERE classe=? AND vu>?", (classe, time.time() - 60))}
    if not presents:
        flash("Aucun élève de cette classe n'est connecté.", "erreur")
        return retour_cours(classe)
    deja = session.get("deja_tires", [])
    restants = [n for n in presents if n not in deja]
    if not restants:                        # tout le monde est passé : on recommence
        deja, restants = [n for n in deja if n not in presents], list(presents)
    choisi = random.choice(restants)
    session["deja_tires"] = (deja + [choisi])[-200:]
    session["tirage"] = presents[choisi]
    return retour_cours(classe)


@app.get("/prof/projeter")
@prof_requis
def projeter():
    classe = classe_demandee()
    return render_template("projeter.html", classe=classe, direct=etat_direct(classe),
                           adresse=f"http://{adresse_locale()}:{PORT}")


@app.get("/prof/horloge")
@prof_requis
def horloge():
    """Minuteur, chronomètre et montre à projeter (tout se passe dans la page)."""
    return render_template("horloge.html")


@app.get("/prof/projeter/etat")
@prof_requis
def etat_projection():
    return etat_direct(classe_demandee())


# ----- Préparation des leçons -----
def lire_lecon(numero):
    return bd().execute("SELECT * FROM lecons WHERE id=?", (numero,)).fetchone() or abort(404)


@app.route("/prof/lecon/nouvelle", methods=["GET", "POST"])
@app.route("/prof/lecon/<int:numero>", methods=["GET", "POST"])
@prof_requis
def ecrire_lecon(numero=None):
    classe = classe_demandee()              # pour revenir au bon cours
    lecon = lire_lecon(numero) if numero else {
        "titre": "", "objectifs": "", "retenir": "",
        "etapes": "Rappel des prérequis (5 min)\nActivité (15 min)\nCours (20 min)\n"
                  "Exercice (10 min)\nÉvaluation (5 min)"}
    if request.method == "POST":
        valeurs = [lire_nom("titre")] + [request.form.get(c, "").strip()[:5000]
                                         for c in ("objectifs", "etapes", "retenir")]
        if valeurs[0] and lignes(valeurs[2]):
            with bd():
                if numero:
                    bd().execute("UPDATE lecons SET titre=?, objectifs=?, etapes=?, retenir=? "
                                 "WHERE id=?", (*valeurs, numero))
                else:
                    bd().execute("INSERT INTO lecons (titre, objectifs, etapes, retenir) "
                                 "VALUES (?,?,?,?)", valeurs)
            flash("Leçon enregistrée.", "ok")
            return retour_cours(classe)
        flash("Donnez un titre et au moins une étape.", "erreur")
        lecon = dict(zip(("titre", "objectifs", "etapes", "retenir"), valeurs))
    return render_template("lecon.html", lecon=lecon, numero=numero, classe=classe)


@app.post("/prof/lecon/<int:numero>/supprimer")
@prof_requis
def supprimer_lecon(numero):
    lire_lecon(numero)
    with bd():
        bd().execute("UPDATE direct SET lecon_id=NULL, etape=0 WHERE lecon_id=?", (numero,))
        bd().execute("DELETE FROM lecons WHERE id=?", (numero,))
    flash("Leçon supprimée.", "ok")
    return retour_cours(classe_demandee())


# ---------------------------------------------------------------
# 9. INTERNET DES POSTES ÉLÈVES
# ---------------------------------------------------------------
# Un petit programme (dossier « poste ») est installé sur chaque PC élève.
# Il appelle /poste/etat toutes les 5 secondes et règle le pare-feu de Windows.
def postes_allumes():
    """Postes équipés qui ont donné des nouvelles depuis moins de 30 secondes."""
    return sorted(({"nom": nom, **p} for nom, p in list(postes.items())
                   if time.time() - p["vu"] < 30), key=lambda p: p["nom"])


@app.get("/poste/etat")
def etat_poste():
    nom = re.sub(r"[^\w\-]", "", request.args.get("nom", ""))[:40]
    if nom and (nom in postes or len(postes) < 200):
        postes[nom] = {"vu": time.time(), "ip": request.remote_addr,
                       "coupe": request.args.get("coupe") == "1",
                       "parefeu": request.args.get("parefeu") == "1"}
    return ("couper" if internet["coupe"] else "ouvrir"), {"Content-Type": "text/plain"}


@app.get("/poste.zip")
def telecharger_poste():
    """Le programme des postes, avec l'adresse de ce PC déjà écrite dedans."""
    archive = io.BytesIO()
    with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED) as z:
        for fichier in sorted((Path(__file__).resolve().parent / "poste").iterdir()):
            z.write(fichier, f"poste-eleve/{fichier.name}")
        # L'adresse IP, puis le nom du PC au cas où l'adresse changerait
        z.writestr("poste-eleve/adresse.txt",
                   f"{adresse_locale()}:{PORT}\r\n{socket.gethostname()}:{PORT}\r\n")
    archive.seek(0)
    return send_file(archive, mimetype="application/zip", as_attachment=True,
                     download_name="poste-eleve.zip")


@app.post("/prof/internet")
@prof_requis
def regler_internet():
    internet["coupe"] = request.form.get("action") == "couper"
    if request.form.get("retour") in liste_classes():
        return retour_cours(request.form["retour"])
    return redirect(url_for("voir_postes") if request.form.get("retour") == "/postes"
                    else url_for("prof"))


@app.get("/prof/postes")
@prof_requis
def voir_postes():
    return render_template("postes.html", coupe=internet["coupe"], postes=postes_allumes(),
                           adresse=f"http://{adresse_locale()}:{PORT}/poste.zip")


# ---------------------------------------------------------------
# 10. MESSAGES D'ERREUR
# ---------------------------------------------------------------
@app.errorhandler(400)
@app.errorhandler(403)
@app.errorhandler(404)
@app.errorhandler(413)
@app.errorhandler(500)
def erreur(e):
    textes = {
        400: "Le formulaire n'est pas correct.",
        403: "L'espace professeur s'ouvre seulement sur le PC du professeur.",
        404: "Cette page ou ce fichier n'existe pas.",
        413: "Le fichier est trop volumineux.",
        500: "Une erreur s'est produite. Le travail n'a peut-être pas été enregistré : "
             "préviens le professeur.",
    }
    return render_template("erreur.html", texte=textes[e.code]), e.code


# ---------------------------------------------------------------
# 11. DÉMARRAGE DU SERVEUR
# ---------------------------------------------------------------
def deja_en_marche():
    """Vrai si un programme répond déjà sur notre port."""
    with socket.socket() as prise:
        prise.settimeout(1)
        return prise.connect_ex(("127.0.0.1", PORT)) == 0


def ouvrir_navigateur():
    if not os.environ.get("CLASSE_SANS_NAVIGATEUR"):
        webbrowser.open(f"http://localhost:{PORT}/prof")


if __name__ == "__main__":
    from waitress import serve
    if deja_en_marche():
        print(f"\n  Le port {PORT} est déjà utilisé : ClasseRéseau est sûrement déjà ouvert.")
        print("  Regardez dans votre navigateur ou dans les autres fenêtres.\n")
        ouvrir_navigateur()
        raise SystemExit
    print("\n  ClasseRéseau est en marche.")
    print(f"  Professeur (sur ce PC) : http://localhost:{PORT}/prof")
    print(f"  Élèves                 : http://{adresse_locale()}:{PORT}")
    print("  Pour arrêter : fermez cette fenêtre.\n", flush=True)
    threading.Timer(1.5, ouvrir_navigateur).start()     # le serveur démarre d'abord
    # threads=24 : assez pour 20 postes en même temps
    serve(app, host="0.0.0.0", port=PORT, threads=24,
          max_request_body_size=TAILLE_MAX_PROF)
