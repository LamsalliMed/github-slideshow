"""Tests automatiques. Commande : python -m unittest"""
import io
import os
import tempfile
import unittest
import zipfile

os.environ["CLASSE_DONNEES"] = tempfile.mkdtemp()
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


if __name__ == "__main__":
    unittest.main()
