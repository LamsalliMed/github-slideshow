"""Tests automatiques. Commande : python -m unittest"""
import io
import os
import re
import tempfile
import unittest
import zipfile
from pathlib import Path

os.environ["CLASSE_DOSSIER"] = tempfile.mkdtemp()
import app as classe  # noqa: E402

LAN = {"REMOTE_ADDR": "192.168.77.5"}


class TestClasse(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.prof = classe.app.test_client()
        cls.prof.post("/prof/connexion", data={"passe": "motdepasse"})

    def eleve(self, nom, tc="TC1", poste=5, binome=""):
        c = classe.app.test_client()
        c.environ_base.update(LAN)
        r = c.post("/", data={"nom": nom, "classe": tc, "poste": poste,
                              "binome": binome})
        self.assertEqual(r.location, "/eleve")
        return c

    def devoir(self, titre, **plus):
        self.prof.post("/prof/devoir", data={"titre": titre, **plus})
        with classe.app.app_context():
            return classe.bd().execute("SELECT MAX(id) FROM devoirs").fetchone()[0]

    def deposer(self, c, d, nom, contenu=b"abc"):
        r = c.post(f"/deposer/{d}", data={"fichiers": (io.BytesIO(contenu), nom)},
                   follow_redirects=True)
        return r.get_data(as_text=True)

    def noms_zip(self, d):
        r = self.prof.get(f"/prof/devoir/{d}/zip")
        return zipfile.ZipFile(io.BytesIO(r.data)).namelist()

    def test_partage_par_classe(self):
        self.prof.post("/prof/partager", data={
            "classe": "TC1", "fichiers": (io.BytesIO(b"MZ"), "Séance é.exe")})
        with classe.app.app_context():
            n = classe.bd().execute("SELECT MAX(id) FROM partages").fetchone()[0]
        r = self.eleve("A").get(f"/fichier/{n}")
        self.assertEqual(r.data, b"MZ")
        self.assertIn("attachment", r.headers["Content-Disposition"])
        self.assertEqual(self.eleve("B", "TC2").get(f"/fichier/{n}").status_code, 404)

    def test_depot_sans_ecraser(self):
        d = self.devoir("TP: Word/1")
        c = self.eleve("Élève Un")
        self.assertIn("bien reçu", self.deposer(c, d, "tp.docx", b"1"))
        self.deposer(c, d, "tp.docx", b"2")
        self.assertEqual(self.noms_zip(d), ["TC1/PC05_Élève_Un_tp.docx",
                                            "TC1/PC05_Élève_Un_tp_v2.docx"])

    def test_nom_arabe_et_chemin_dangereux(self):
        d = self.devoir("Arabe")
        self.deposer(self.eleve("محمد"), d, "..\\..\\x.pdf")
        self.assertEqual(self.noms_zip(d), ["TC1/PC05_محمد_x.pdf"])

    def test_types_refuses(self):
        d = self.devoir("Types")
        for nom in ("jeu.exe", "a.docm", "sans"):
            self.assertIn("refusé", self.deposer(self.eleve("C"), d, nom))
        self.assertEqual(self.noms_zip(d), [])

    def test_retard_ferme_et_autre_classe(self):
        d = self.devoir("Vieux", limite="2020-01-01T10:00", classe="TC1")
        c = self.eleve("D")
        self.assertIn("en retard", self.deposer(c, d, "a.pdf"))
        self.assertIn("fermé", self.deposer(self.eleve("E", "TC2"), d, "a.pdf"))
        self.prof.post(f"/prof/devoir/{d}/ouvrir-fermer")
        self.assertIn("fermé", self.deposer(c, d, "a.pdf"))

    def test_acces_prof(self):
        c = self.eleve("F")
        for page in ("/prof", "/prof/connexion", "/prof/devoir/1/zip"):
            self.assertEqual(c.get(page).status_code, 403)
        local = classe.app.test_client()
        self.assertEqual(local.get("/prof").location, "/prof/connexion")
        local.post("/prof/connexion", data={"passe": "mauvais mot"})
        self.assertEqual(local.get("/prof").status_code, 302)

    def test_trop_gros(self):
        d, ancien = self.devoir("Gros"), classe.TAILLE_MAX_ELEVE
        classe.TAILLE_MAX_ELEVE = 1000
        try:
            self.assertIn("trop volumineux",
                          self.deposer(self.eleve("G"), d, "a.pdf", b"x" * 5000))
        finally:
            classe.TAILLE_MAX_ELEVE = ancien

    def numero(self, nom):
        with classe.app.app_context():
            return classe.bd().execute("SELECT id FROM eleves WHERE nom=?", (nom,)).fetchone()[0]

    def test_liste_binome_et_notes(self):
        self.prof.post("/prof/classe", data={"nom": "TC9"})
        self.prof.post("/prof/classe/eleves?nom=TC9", data={
            "liste": "Élodie\tUn\r\n\r\n=Deux\r\nTrois\r\nélodie un"})
        d = self.devoir("Binôme", classe="TC9")
        c = self.eleve("ÉLODIE UN", "TC9", binome="=Deux")      # majuscules acceptées
        self.deposer(c, d, "a.pdf")
        self.assertEqual(self.noms_zip(d), ["TC9/PC05_Élodie_Un_et_Deux_a.pdf"])
        un, deux = self.numero("Élodie Un"), self.numero("=Deux")
        self.prof.post(f"/prof/devoir/{d}/notes", data={
            f"note_{un}": "15.5", f"remarque_{un}": "Bien", f"note_{deux}": ""})
        page = self.prof.get(f"/prof/devoir/{d}").get_data(as_text=True)
        self.assertIn("N'ont pas encore rendu (1)", page)
        self.assertIn("15,50 / 20", page)
        lignes = self.prof.get("/prof/classe/notes?nom=TC9").data.decode("utf-8-sig").splitlines()
        self.assertTrue(lignes[0].endswith(";Binôme;Moyenne"))
        self.assertTrue(any(x.startswith("Élodie Un;") and x.endswith(";15,5;15,5") for x in lignes))
        self.assertTrue(any(x.startswith("'=Deux;") and x.endswith(";À noter;") for x in lignes))
        self.assertTrue(any(x.startswith("Trois;") and x.endswith(";Non rendu;") for x in lignes))
        # Une note impossible est refusée et l'ancienne reste
        r = self.prof.post(f"/prof/devoir/{d}/notes", data={f"note_{un}": "25"})
        self.assertEqual(r.status_code, 400)
        r = self.prof.post(f"/prof/devoir/{d}/notes", data={f"note_{un}": "nan"})
        self.assertEqual(r.status_code, 400)
        # Les notes ne sont pas montrées aux élèves
        self.assertNotIn("15,5", c.get("/eleve").get_data(as_text=True))
        # On ne retire pas un élève qui a rendu un travail
        self.prof.post(f"/prof/eleve/{deux}/retirer")
        self.assertEqual(self.numero("=Deux"), deux)

    def test_message_par_classe(self):
        a, b = self.eleve("M1", "TC1"), self.eleve("M2", "TC2")
        etat = a.get("/signal").json["etat"]
        self.prof.post("/prof/message", data={"texte": "Encore 5 min", "classe": "TC1"})
        self.assertIn("Encore 5 min", a.get("/signal").json["messages"])
        self.assertNotIn("Encore 5 min", b.get("/signal").json["messages"])
        self.devoir("Nouveau", classe="TC1")
        self.assertNotEqual(a.get("/signal").json["etat"], etat)

    # ----- Quiz -----
    TEXTE = ("Affiche ?\n  print(1)\n* 1\n- 2\n\n\n<b>Entrées</b> ?\n*clavier\n* souris\n- écran\n")

    def quiz(self, titre, etat=1, **plus):
        r = self.prof.post("/prof/quiz/nouveau", data={
            "titre": titre, "texte": self.TEXTE, "melanger": "on", **plus})
        n = int(r.location.rsplit("/", 1)[1])
        if etat:
            self.prof.post(f"/prof/quiz/{n}/etat", data={"etat": etat})
        return n

    def repondre(self, c, n, bonnes):
        """Coche les réponses dont le texte est dans « bonnes »."""
        page = c.get(f"/quiz/{n}").get_data(as_text=True)
        donnees = {"empreinte": re.search(r'name="empreinte" value="(\w+)"', page)[1]}
        for nom, valeur, texte in re.findall(r'name="(q\d+)" value="(\d+)"> (.*?)</label>', page):
            if texte in bonnes:
                donnees.setdefault(nom, []).append(valeur)
        return c.post(f"/quiz/{n}", data=donnees, follow_redirects=True).get_data(as_text=True)

    def test_lire_questions(self):
        q = classe.lire_questions(self.TEXTE.replace("\n", "\r\n"))
        self.assertEqual(q[0]["enonce"], "Affiche ?\n  print(1)")
        self.assertEqual([x["plusieurs"] for x in q], [False, True])
        for faux in ("", "Q ?", "Q ?\n* a", "Q ?\n- a\n- b", "* a\n- b", "Q\n* a\n- b\nQ2\n* c\n- d"):
            with self.assertRaises(ValueError, msg=faux):
                classe.lire_questions(faux)
        exemple = Path(classe.__file__).parent / "exemples/quiz_structure_ordinateur.txt"
        self.assertEqual(len(classe.lire_questions(exemple.read_text(encoding="utf-8"))), 10)

    def test_quiz_note_et_carnet(self):
        self.prof.post("/prof/classe", data={"nom": "TCQ"})
        n = self.quiz("Mémoire", classe="TCQ")
        # L'ordre change selon l'élève : la correction doit rester juste pour tous
        for i in range(8):
            page = self.repondre(self.eleve(f"Q{i}", "TCQ"), n, {"1", "clavier", "souris"})
            self.assertIn("soit 20 / 20", page)
        moitie = self.eleve("Qm", "TCQ", binome="Qb")
        self.assertIn("soit 10 / 20", self.repondre(moitie, n, {"1", "clavier"}))
        self.assertIn("déjà été envoyé",
                      moitie.get(f"/quiz/{n}", follow_redirects=True).get_data(as_text=True))
        lignes = self.prof.get("/prof/classe/notes?nom=TCQ").data.decode("utf-8-sig").splitlines()
        self.assertTrue(lignes[0].endswith(";Quiz : Mémoire;Moyenne"))
        self.assertTrue(any(x.startswith("Qb;") and x.endswith(";10;10") for x in lignes))
        # Quiz commencé : ni modifiable, ni supprimable
        self.prof.post(f"/prof/quiz/{n}/supprimer")
        self.assertEqual(self.prof.get(f"/prof/quiz/{n}/modifier").status_code, 302)
        self.assertEqual(self.prof.get(f"/prof/quiz/{n}").status_code, 200)
        self.prof.post(f"/prof/quiz/{n}/nouvel-essai/{self.numero('Q0')}")
        self.assertIn("soit 0 / 20", self.repondre(self.eleve("Q0", "TCQ"), n, set()))

    def test_quiz_acces(self):
        n = self.quiz("Secret", etat=0, classe="TC1")
        c = self.eleve("Curieux")
        self.assertEqual(c.get(f"/quiz/{n}").status_code, 302)               # brouillon
        self.assertEqual(c.get(f"/quiz/{n}/correction").status_code, 404)
        self.prof.post(f"/prof/quiz/{n}/etat", data={"etat": 1})
        page = c.get(f"/quiz/{n}").get_data(as_text=True)
        self.assertNotIn("juste", page)                     # rien ne trahit la réponse
        self.assertIn("&lt;b&gt;", page)
        self.assertEqual(self.eleve("X", "TC2").get(f"/quiz/{n}").status_code, 302)
        self.assertEqual(c.get(f"/quiz/{n}/correction").status_code, 404)
        # Le quiz change pendant que la page est ouverte
        self.prof.post(f"/prof/quiz/{n}/modifier", data={"titre": "S", "texte": "A\n* b\n- c"})
        r = c.post(f"/quiz/{n}", data={"empreinte": "ancienne"}, follow_redirects=True)
        self.assertIn("a modifié le quiz", r.get_data(as_text=True))
        self.prof.post(f"/prof/quiz/{n}/etat", data={"etat": 3})
        self.assertIn("juste", c.get(f"/quiz/{n}/correction").get_data(as_text=True))

    def test_quiz_mal_ecrit(self):
        r = self.prof.post("/prof/quiz/nouveau", data={"titre": "T", "texte": "Ma question\n- a\n- b"})
        page = r.get_data(as_text=True)
        self.assertIn("marquez la bonne réponse", page)
        self.assertIn("Ma question\n- a", page)             # le texte n'est pas perdu

    QUATRE = ("Affiche ?\nx = 5\nprint(x)\n= Mémoire vive\n= 3,5\n\n"
              "Relie\n+ a => A\n+ b -> B\n+ aa => A\n\n"
              "Ordre\n> un\n> deux\n> trois\n\nQCM\n* oui\n- non")

    def test_types_lecture(self):
        q = classe.lire_questions(self.QUATRE)
        self.assertEqual([x["type"] for x in q], ["ecrite", "relier", "ordre", "qcm"])
        self.assertEqual(q[0]["enonce"], "Affiche ?\nx = 5\nprint(x)")
        self.assertEqual(q[1]["paires"], [["a", "A"], ["b", "B"], ["aa", "A"]])
        for faux in ("Q\n+ a", "Q\n+ a => A", "Q\n> seul", "= 5", "Q\n= 5\nautre", "Q\n="):
            with self.assertRaises(ValueError, msg=faux):
                classe.lire_questions(faux)
        exemple = Path(classe.__file__).parent / "exemples/quiz_algorithmique_4_types.txt"
        self.assertEqual({x["type"] for x in classe.lire_questions(
            exemple.read_text(encoding="utf-8"))}, {"qcm", "ecrite", "relier", "ordre"})

    def test_types_correction(self):
        q = classe.lire_questions(self.QUATRE)[0]
        for bon in ("memoire  VIVE.", "3.5", "Mémoire vive"):
            self.assertTrue(classe.est_juste(q, [bon]), bon)
        for mauvais in ("", "vive", "35", "."):
            self.assertFalse(classe.est_juste(q, [mauvais]), mauvais)
        # L'ordre affiché ne doit jamais donner la réponse, même sans mélange
        for eleve in range(50):
            _, relier, ordre, _ = classe.questions_pour(
                {"id": 1, "texte": self.QUATRE, "melanger": 0}, eleve)
            self.assertNotEqual(ordre["melange"], ordre["etapes"])
            place = {t: str(i) for i, t in enumerate(ordre["melange"])}
            bon = [place[t] for t in ordre["etapes"]]
            self.assertTrue(classe.est_juste(ordre, bon))
            self.assertFalse(classe.est_juste(ordre, ["0", "1", "2"]))
            self.assertFalse(classe.est_juste(ordre, bon[:2]))
            d = {t: str(i) for i, t in enumerate(relier["droites"])}
            self.assertTrue(classe.est_juste(relier, [d["A"], d["B"], d["A"]]))
            self.assertFalse(classe.est_juste(relier, [d["A"], d["A"], d["A"]]))
            self.assertFalse(classe.est_juste(relier, ["", "x", "9"]))

    def test_accepter_une_reponse(self):
        n = self.quiz("Écrit", classe="TC1", texte="Q1 ?\n= RAM\n\nQ2 ?\n= CPU")
        def envoyer(nom, r1):
            c = self.eleve(nom)
            page = c.get(f"/quiz/{n}").get_data(as_text=True)
            self.assertNotIn("RAM", page)
            e = re.search(r'name="empreinte" value="(\w+)"', page)[1]
            return c.post(f"/quiz/{n}", data={"empreinte": e, "q0": r1, "q1": "cpu"},
                          follow_redirects=True).get_data(as_text=True)
        self.assertIn("soit 10 / 20", envoyer("Ecrit1", "Mémoire vive"))
        self.assertIn("soit 10 / 20", envoyer("Ecrit2", "disque"))
        self.assertIn("Mémoire vive", self.prof.get(f"/prof/quiz/{n}").get_data(as_text=True))
        r = self.prof.post(f"/prof/quiz/{n}/accepter/0", data={"texte": "Mémoire vive"},
                           follow_redirects=True).get_data(as_text=True)
        self.assertIn("1 note(s) recalculée(s)", r)
        self.assertIn("20,00", r)
        self.assertIn("soit 20 / 20", envoyer("Ecrit3", "memoire vive"))   # vaut pour la suite

    # ----- Cours en direct -----
    def cours(self, page, tc="TCD", **donnees):
        return self.prof.post(f"/prof/cours/{page}?nom={tc}", data=donnees, follow_redirects=True)

    def test_lecon_et_minuteur(self):
        self.prof.post("/prof/classe", data={"nom": "TCD"})
        self.prof.post("/prof/lecon/nouvelle?nom=TCD", data={
            "titre": "La <RAM>", "objectifs": "définir", "etapes": "Rappel\nActivité (12 min)",
            "retenir": "secret final"})
        with classe.app.app_context():
            n = classe.bd().execute("SELECT MAX(id) FROM lecons").fetchone()[0]
        c, autre = self.eleve("L1", "TCD"), self.eleve("L2", "TC2")
        self.cours("lecon", action="commencer", lecon=n)
        infos = c.get("/signal").json
        self.assertIn("La &lt;RAM&gt;", infos["html"])
        self.assertNotIn("secret final", infos["html"])
        self.assertIsNone(infos["reste"])
        self.assertNotIn("RAM", autre.get("/signal").json["html"])
        page = self.cours("lecon", etape=1).get_data(as_text=True)
        self.assertIn("Durée de l&#39;étape : 12 min", page)
        self.cours("minuteur", minutes=12)
        self.assertAlmostEqual(c.get("/signal").json["reste"], 720, delta=3)
        self.cours("lecon", etape=2)
        self.assertIn("secret final", c.get("/signal").json["html"])
        self.assertEqual(self.cours("lecon", etape=9).status_code, 400)
        self.assertEqual(self.prof.get("/prof/projeter?nom=TCD").status_code, 200)
        self.prof.post(f"/prof/lecon/{n}/supprimer?nom=TCD")
        self.assertNotIn("RAM", c.get("/signal").json["html"])

    def test_questions(self):
        a, b = self.eleve("Curieuse", "TC1"), self.eleve("Voisin", "TC1")
        a.post("/question", data={"texte": "C'est quoi un octet ?"})
        a.post("/question", data={"texte": ""})
        self.assertIn("déjà levée", a.post("/question", data={"texte": ""}).json["message"])
        a.post("/question", data={"texte": "privée"})
        self.assertIn("Attends", a.post("/question", data={"texte": "trop"}).json["message"])
        self.assertNotIn("octet", b.get("/signal").json["html"])
        with classe.app.app_context():
            q = {x["texte"]: x["id"] for x in classe.bd().execute("SELECT * FROM questions")}
        octet = "C'est quoi un octet ?"
        b.post(f"/question/{q['privée']}/annuler")          # pas la sienne : sans effet
        self.prof.post(f"/prof/cours/question/{q['privée']}", data={"pour": "eleve", "reponse": "rep1"})
        self.prof.post(f"/prof/cours/question/{q[octet]}",
                       data={"pour": "classe", "reponse": "8 bits"})
        self.assertIn("rep1", a.get("/signal").json["html"])
        vu_par_b = b.get("/signal").json["html"]
        self.assertIn("8 bits", vu_par_b)
        self.assertNotIn("rep1", vu_par_b)
        self.assertNotIn("Curieuse", vu_par_b)              # le nom reste caché
        a.post(f"/question/{q['']}/annuler")
        self.assertNotIn("Main levée", a.get("/signal").json["html"])

    def test_sondage_et_tirage(self):
        self.prof.post("/prof/classe", data={"nom": "TCS"})
        eleves = [self.eleve(f"S{i}", "TCS") for i in range(3)]
        self.cours("sondage", tc="TCS", pret="compris")
        with classe.app.app_context():
            n = classe.bd().execute("SELECT MAX(id) FROM sondages").fetchone()[0]
        for c, choix in zip(eleves, (0, 0, 2)):
            c.post(f"/voter/{n}", data={"choix": choix})
        eleves[1].post(f"/voter/{n}", data={"choix": 1})    # change d'avis
        self.assertEqual(eleves[0].post(f"/voter/{n}", data={"choix": 7}).status_code, 400)
        self.assertIn("terminé", self.eleve("Z", "TC2").post(f"/voter/{n}", data={"choix": 0}).json["message"])
        self.assertNotIn("33 %", eleves[0].get("/signal").json["html"])
        self.prof.post(f"/prof/cours/sondage/{n}", data={"action": "montrer"})
        self.assertEqual(eleves[0].get("/signal").json["html"].count("1 (33 %)"), 3)
        self.assertIn("terminé", eleves[0].post(f"/voter/{n}", data={"choix": 0}).json["message"])
        # Trois tirages : chaque élève passe une fois
        noms = {re.search(r'class="tirage" role="status">(\w+)<',
                          self.cours("tirage", tc="TCS").get_data(as_text=True))[1] for _ in range(3)}
        self.assertEqual(noms, {"S0", "S1", "S2"})

    # ----- Internet et import de fichiers -----
    def test_internet(self):
        poste = classe.app.test_client()
        poste.environ_base.update(LAN)
        demander = lambda coupe: poste.get(f"/poste/etat?nom=PC-01<b>&coupe={coupe}&parefeu=1").get_data(as_text=True)
        self.assertEqual(demander(0), "ouvrir")
        self.assertEqual(poste.post("/prof/internet", data={"action": "couper"}).status_code, 403)
        self.prof.post("/prof/internet", data={"action": "couper"})
        self.assertEqual(demander(0), "couper")
        self.assertIn("0 poste(s) sur 1", self.prof.get("/prof").get_data(as_text=True))
        demander(1)
        self.assertIn("1 poste(s) sur 1", self.prof.get("/prof").get_data(as_text=True))
        self.assertIn("PC-01b", self.prof.get("/prof/postes").get_data(as_text=True))
        self.assertTrue(self.eleve("Net").get("/signal").json["internet_coupe"])
        self.prof.post("/prof/internet", data={"action": "ouvrir"})
        self.assertEqual(demander(1), "ouvrir")
        z = zipfile.ZipFile(io.BytesIO(poste.get("/poste.zip").data))
        self.assertIn("poste-eleve/installer.bat", z.namelist())
        self.assertIn(b":5000", z.read("poste-eleve/adresse.txt"))

    def test_lire_fichiers(self):
        def noms(fichier, contenu):
            (_, lignes), *_ = classe.lire_feuilles(fichier, contenu)
            c = classe.deviner_colonnes(lignes)
            return [" ".join(x for x in (l[c["nom"]], l[c["prenom"]] if c["prenom"] >= 0 else "") if x)
                    for l in lignes[c["debut"]:]]
        attendu = ["ALAMI Élodie", "BENALI Omar"]
        csv_fr = "N°;Nom;Prénom\r\n1;ALAMI;Élodie\r\n2;BENALI;Omar\r\n"
        for codage in ("utf-8", "utf-8-sig", "cp1252", "utf-16"):
            self.assertEqual(noms("a.csv", csv_fr.encode(codage)), attendu, codage)
        self.assertEqual(noms("a.CSV", csv_fr.replace(";", ",").encode()), attendu)
        self.assertEqual(noms("a.txt", "ALAMI Élodie\nBENALI Omar".encode()), attendu)
        self.assertEqual(noms("a.csv", "1;ALAMI Élodie\n2;BENALI Omar".encode()), attendu)
        classeur = classe.openpyxl.Workbook()
        for ligne in (["Lycée Exemple 2026"], [], ["ر.ت", "الرمز", "النسب", "الإسم"],
                      [1, "J1", "العلوي", "محمد"], [2, "J2", "بنعلي", "سلمى"]):
            classeur.active.append(ligne)
        memoire = io.BytesIO()
        classeur.save(memoire)
        self.assertEqual(noms("liste.xlsx", memoire.getvalue()), ["العلوي محمد", "بنعلي سلمى"])
        for nom, contenu in (("a.xlsx", b"abc"), ("a.xls", b"abc"), ("a.pdf", b"%PDF")):
            with self.assertRaises(ValueError):
                classe.lire_feuilles(nom, contenu)

    def test_importer_fichier(self):
        self.prof.post("/prof/classe", data={"nom": "TCI"})
        envoyer = lambda nom, contenu: self.prof.post(
            "/prof/classe/fichier?nom=TCI", follow_redirects=True,
            data={"fichier": (io.BytesIO(contenu), nom)}).get_data(as_text=True)
        self.assertIn("Rien n'est encore enregistré", envoyer("a.csv", b"Nom;Pr\xe9nom\nX;</script>"))
        self.assertNotIn("X;</script>", envoyer("a.csv", b"Nom\nX;</script>"))
        self.assertIn("illisible", envoyer("a.xlsx", b"abc"))
        self.assertIn("vide", envoyer("a.csv", b""))
        r = self.prof.post("/prof/classe/eleves?nom=TCI", data={"liste": "Un\nDeux\nun"},
                           follow_redirects=True).get_data(as_text=True)
        self.assertIn("2 élève(s) ajouté(s). 1 nom(s) déjà", r)

    def test_horloge(self):
        self.assertIn("Chronomètre", self.prof.get("/prof/horloge").get_data(as_text=True))
        self.assertEqual(self.eleve("H").get("/prof/horloge").status_code, 403)

    def test_dossier_des_travaux(self):
        d = self.devoir("Rangement")
        c = self.eleve("Range")
        self.deposer(c, d, "a.pdf", b"nouveau")
        rel = f"TC1/{d:03d}_Rangement/PC05_Range_a.pdf"
        dossier = Path(os.environ["CLASSE_DOSSIER"])
        self.assertEqual((dossier / "Travaux" / rel).read_bytes(), b"nouveau")
        # Un fichier d'une ancienne version : déplacé, sans jamais écraser
        for nom, contenu in (("vieux.pdf", b"vieux"), ("PC05_Range_a.pdf", b"conflit")):
            f = dossier / "donnees/travaux" / Path(rel).with_name(nom)
            f.parent.mkdir(parents=True, exist_ok=True)
            f.write_bytes(contenu)
        classe.ranger_anciens_travaux()
        self.assertEqual((dossier / "Travaux" / rel).with_name("vieux.pdf").read_bytes(), b"vieux")
        self.assertEqual((dossier / "Travaux" / rel).read_bytes(), b"nouveau")
        self.assertEqual((dossier / "donnees/travaux" / rel).read_bytes(), b"conflit")
        (dossier / "donnees/travaux" / rel).unlink()
        classe.ranger_anciens_travaux()
        self.assertFalse((dossier / "donnees/travaux").exists())


if __name__ == "__main__":
    unittest.main()
