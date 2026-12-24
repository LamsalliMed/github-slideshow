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

    def eleve(self, nom, tc="TC1", poste=5):
        c = classe.app.test_client()
        c.environ_base.update(LAN)
        r = c.post("/", data={"nom": nom, "classe": tc, "poste": poste})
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


if __name__ == "__main__":
    unittest.main()
