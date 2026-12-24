"""ClasseRéseau : partager des fichiers et récupérer les travaux des élèves.

Ce programme tourne sur le PC du professeur (le serveur).
Les élèves ouvrent l'adresse affichée au démarrage dans leur navigateur.
"""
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
"""


def ouvrir_base():
    base = sqlite3.connect(BASE, timeout=15)
    base.row_factory = sqlite3.Row      # permet d'écrire ligne["nom"]
    return base


def preparer_base():
    """Crée les tables et les classes au tout premier démarrage."""
    base = ouvrir_base()
    with base:
        base.executescript(SCHEMA)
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
            g.eleve = bd().execute("SELECT * FROM eleves WHERE id=?",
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
        nom = " ".join(request.form.get("nom", "").split())[:80]
        poste = request.form.get("poste", type=int)
        classe = classe_choisie()
        if not nom or not classe or not poste or not 1 <= poste <= 99:
            flash("Remplis ton nom, ta classe et ton numéro de poste.", "erreur")
            return redirect(url_for("accueil"))
        with bd():
            ligne = bd().execute(
                "SELECT id FROM eleves WHERE nom=? COLLATE NOCASE AND classe=?",
                (nom, classe)).fetchone()
            if ligne:
                numero = ligne["id"]
                bd().execute("UPDATE eleves SET poste=?, ip=? WHERE id=?",
                             (poste, request.remote_addr, numero))
            else:
                numero = bd().execute(
                    "INSERT INTO eleves (nom, classe, poste, ip, vu) VALUES (?,?,?,?,?)",
                    (nom, classe, poste, request.remote_addr, time.time())).lastrowid
        session["eleve"] = numero
        session["debut"] = time.time()
        return redirect(url_for("eleve"))
    return render_template("accueil.html", classes=liste_classes())


@app.get("/eleve")
@eleve_requis
def eleve():
    classe = g.eleve["classe"]
    return render_template(
        "eleve.html", eleve=g.eleve,
        partages=bd().execute(
            "SELECT * FROM partages WHERE classe IN ('', ?) ORDER BY id DESC", (classe,)),
        devoirs=bd().execute(
            "SELECT * FROM devoirs WHERE ouvert=1 AND classe IN ('', ?) ORDER BY id DESC",
            (classe,)).fetchall(),
        depots=bd().execute(
            """SELECT depots.*, devoirs.titre FROM depots
               JOIN devoirs ON devoirs.id = devoir_id
               WHERE eleve_id=? ORDER BY depots.id DESC""", (g.eleve["id"],)).fetchall(),
        extensions=",".join(sorted(EXTENSIONS_ELEVE)))


@app.get("/signal")
@eleve_requis
def signal():
    """Appelé toutes les 20 s par la page élève : « je suis connecté »."""
    return "", 204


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
        debut = (f"PC{g.eleve['poste']:02d}_{nettoyer(g.eleve['nom'])}"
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
                   poste, ip, date, retard) VALUES (?,?,?,?,?,?,?,?)""",
                (devoir["id"], g.eleve["id"], original,
                 chemin.relative_to(TRAVAUX).as_posix(), g.eleve["poste"],
                 request.remote_addr, maintenant, retard))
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
        connectes=bd().execute("SELECT * FROM eleves WHERE vu>? ORDER BY poste, nom",
                               (time.time() - 60,)).fetchall(),
        partages=bd().execute("SELECT * FROM partages ORDER BY id DESC").fetchall(),
        devoirs=bd().execute(
            """SELECT devoirs.*, COUNT(DISTINCT eleve_id) AS rendus FROM devoirs
               LEFT JOIN depots ON devoir_id = devoirs.id
               GROUP BY devoirs.id ORDER BY devoirs.id DESC""").fetchall())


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
    return render_template(
        "devoir.html", devoir=devoir,
        depots=bd().execute(
            """SELECT depots.*, eleves.nom, eleves.classe FROM depots
               JOIN eleves ON eleves.id = eleve_id WHERE devoir_id=?
               ORDER BY eleves.classe, eleves.nom, depots.id""", (numero,)).fetchall(),
        manquants=bd().execute(
            """SELECT * FROM eleves WHERE (?='' OR classe=?) AND id NOT IN
               (SELECT eleve_id FROM depots WHERE devoir_id=?) ORDER BY classe, nom""",
            (devoir["classe"], devoir["classe"], numero)).fetchall())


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


@app.post("/prof/classe")
@prof_requis
def ajouter_classe():
    nom = " ".join(request.form.get("nom", "").split())[:30]
    if nom:
        with bd():
            bd().execute("INSERT OR IGNORE INTO classes VALUES (?)", (nom,))
        flash(f"Classe {nom} ajoutée.", "ok")
    return redirect(url_for("prof"))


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
