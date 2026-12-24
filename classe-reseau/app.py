"""ClasseRéseau : partager des fichiers et récupérer les travaux des élèves.

Ce programme tourne sur le PC du professeur (le serveur).
Les élèves ouvrent l'adresse affichée au démarrage dans leur navigateur.
"""
import csv
import io
import os
import re
import secrets
import socket
import sqlite3
import tempfile
import threading
import time
import zipfile
from datetime import datetime, timedelta
from functools import wraps
from pathlib import Path

from flask import (Flask, abort, flash, g, redirect, render_template, request,
                   send_file, session, url_for)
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
DONNEES = Path(os.environ.get("CLASSE_DONNEES",
                              Path(__file__).resolve().parent / "donnees"))
PARTAGES = DONNEES / "partages"
TRAVAUX = DONNEES / "travaux"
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
"""
# Colonnes ajoutées dans la version 2 : (table, colonne)
NOUVELLES_COLONNES = [("eleves", "binome_id"), ("depots", "binome_id")]


def cle(nom):
    """Forme simplifiée d'un nom, pour comparer « ÉLÈVE  Ali » et « élève ali »."""
    return " ".join((nom or "").split()).casefold()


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
        # Mise à jour d'une base de la version 1, sans perdre les données
        for table, colonne in NOUVELLES_COLONNES:
            presentes = [c["name"] for c in base.execute(f"PRAGMA table_info({table})")]
            if colonne not in presentes:
                base.execute(f"ALTER TABLE {table} ADD COLUMN {colonne} INTEGER")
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


app = Flask(__name__)
app.secret_key = preparer_base()            # sert à signer les cookies
app.config["SESSION_COOKIE_SAMESITE"] = "Lax"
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
    return f"{p[0]}-{p[1]}-{d[0]}"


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
    """Appelé toutes les 10 s par la page élève : « je suis connecté ».

    La réponse contient les messages du professeur et l'état de la classe.
    """
    classe = g.eleve["classe"]
    return {"messages": [m["texte"] for m in messages_pour(classe)],
            "etat": etat_classe(classe)}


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
            while chemin.exists():          # un ancien travail n'est jamais écrasé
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
        adresse=f"http://{adresse_locale()}:{PORT}", dossier=TRAVAUX,
        connectes=bd().execute(
            """SELECT e.*, b.nom AS binome FROM eleves e
               LEFT JOIN eleves b ON b.id = e.binome_id
               WHERE e.vu>? ORDER BY e.poste, e.nom""", (time.time() - 60,)).fetchall(),
        messages=bd().execute("SELECT * FROM messages ORDER BY id DESC").fetchall(),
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
    chemin = TRAVAUX / d["chemin"]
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
            chemin = TRAVAUX / d["chemin"]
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


@app.post("/prof/message")
@prof_requis
def envoyer_message():
    texte = request.form.get("texte", "").strip()[:500]
    if texte:
        with bd():
            bd().execute("INSERT INTO messages (texte, classe, date) VALUES (?,?,?)",
                         (texte, classe_choisie(),
                          datetime.now().isoformat(timespec="minutes")))
        flash("Message envoyé : il s'affiche chez les élèves en 10 secondes environ.", "ok")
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
    noms = [" ".join(ligne.split())[:80]
            for ligne in request.form.get("liste", "").splitlines()]
    avant = bd().execute("SELECT COUNT(*) FROM eleves").fetchone()[0]
    with bd():
        for nom in filter(None, noms):
            trouver_ou_creer(nom, classe)
    apres = bd().execute("SELECT COUNT(*) FROM eleves").fetchone()[0]
    flash(f"{apres - avant} élève(s) ajouté(s).", "ok")
    return redirect(url_for("voir_classe", nom=classe))


@app.post("/prof/eleve/<int:numero>/retirer")
@prof_requis
def retirer_eleve(numero):
    e = bd().execute("SELECT * FROM eleves WHERE id=?", (numero,)).fetchone() or abort(404)
    if bd().execute("SELECT 1 FROM depots WHERE ? IN (eleve_id, binome_id)",
                    (numero,)).fetchone():
        flash(f"{e['nom']} a déjà rendu un travail : impossible de le retirer.", "erreur")
    else:
        with bd():
            bd().execute("UPDATE eleves SET binome_id=NULL WHERE binome_id=?", (numero,))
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
    """Carnet de notes : une ligne par élève, une colonne par devoir."""
    classe = classe_demandee()
    devoirs = bd().execute("SELECT * FROM devoirs WHERE classe IN ('', ?) ORDER BY id",
                           (classe,)).fetchall()
    notes = {(n["devoir_id"], n["eleve_id"]): n["note"]
             for n in bd().execute("SELECT * FROM notes WHERE note IS NOT NULL")}
    rendus = set()
    for d in bd().execute("SELECT devoir_id, eleve_id, binome_id FROM depots"):
        rendus |= {(d["devoir_id"], d["eleve_id"]), (d["devoir_id"], d["binome_id"])}

    texte = io.StringIO()
    tableau = csv.writer(texte, delimiter=";")    # « ; » : séparateur d'Excel en français
    tableau.writerow(["Élève"] + [pour_excel(d["titre"]) for d in devoirs] + ["Moyenne"])
    for e in bd().execute("SELECT * FROM eleves WHERE classe=? ORDER BY nom", (classe,)):
        ligne, valeurs = [pour_excel(e["nom"])], []
        for d in devoirs:
            repere = (d["id"], e["id"])
            if repere in notes:
                valeurs.append(notes[repere])
                ligne.append(virgule(notes[repere]))
            else:
                ligne.append("À noter" if repere in rendus else "Non rendu")
        ligne.append(virgule(sum(valeurs) / len(valeurs)) if valeurs else "")
        tableau.writerow(ligne)
    # « utf-8-sig » : pour qu'Excel affiche bien les accents et l'arabe
    return send_file(io.BytesIO(texte.getvalue().encode("utf-8-sig")), mimetype="text/csv",
                     as_attachment=True, download_name=f"Notes_{nettoyer(classe)}.csv")


# ---------------------------------------------------------------
# 7. MESSAGES D'ERREUR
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
# 8. DÉMARRAGE DU SERVEUR
# ---------------------------------------------------------------
if __name__ == "__main__":
    from waitress import serve
    print("\n  ClasseRéseau est en marche.")
    print(f"  Professeur (sur ce PC) : http://localhost:{PORT}/prof")
    print(f"  Élèves                 : http://{adresse_locale()}:{PORT}")
    print("  Pour arrêter : fermez cette fenêtre.\n")
    # threads=24 : assez pour 20 postes en même temps
    serve(app, host="0.0.0.0", port=PORT, threads=24,
          max_request_body_size=TAILLE_MAX_PROF)
