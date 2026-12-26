"""Fabrique ClasseReseau-portable.zip : l'application avec Python inclus.

Usage : python construire_portable.py dossier_de_sortie
Fonctionne sous Windows ou Linux. Internet est nécessaire.
"""
import io
import shutil
import subprocess
import sys
import tempfile
import urllib.request
import zipfile
from pathlib import Path

VERSION = "3.13"        # version de Python à inclure
# Python officiel pour Windows, en 32 bits : il marche sur tous les PC
ADRESSE = "https://api.nuget.org/v3-flatcontainer/pythonx86"
INUTILES = ("include", "libs", "Tools", "Lib/test", "Lib/idlelib", "Lib/tkinter",
            "Lib/turtledemo", "Lib/ensurepip", "Lib/site-packages", "Lib/venv")
FICHIERS = ("app.py", "lancer.bat", "pare-feu.bat", "README.md")
DOSSIERS = ("templates", "static", "exemples", "poste")


def lire(adresse):
    with urllib.request.urlopen(adresse) as reponse:
        return reponse.read()


def derniere_version():
    import json
    versions = json.loads(lire(f"{ADRESSE}/index.json"))["versions"]
    stables = [v for v in versions if v.startswith(VERSION + ".") and "-" not in v]
    return max(stables, key=lambda v: [int(n) for n in v.split(".")])


def construire(sortie):
    source = Path(__file__).resolve().parent
    version = derniere_version()
    with tempfile.TemporaryDirectory() as temporaire:
        racine = Path(temporaire) / "ClasseReseau"
        # 1. Python : dans le paquet officiel, il est rangé dans « tools »
        paquet = zipfile.ZipFile(io.BytesIO(
            lire(f"{ADRESSE}/{version}/pythonx86.{version}.nupkg")))
        for nom in paquet.namelist():
            if nom.startswith("tools/") and not nom.endswith("/"):
                reste = nom.removeprefix("tools/")
                if not reste.startswith(tuple(d + "/" for d in INUTILES)):
                    cible = racine / "python" / reste
                    cible.parent.mkdir(parents=True, exist_ok=True)
                    cible.write_bytes(paquet.read(nom))
        # 2. Flask et waitress, en version Windows 32 bits
        subprocess.run([sys.executable, "-m", "pip", "install", "--quiet",
                        "--target", str(racine / "python/Lib/site-packages"),
                        "--platform", "win32", "--python-version", VERSION,
                        "--only-binary", ":all:", "--no-compile",
                        "-r", str(source / "requirements.txt"), "colorama"], check=True)
        # 3. L'application
        for nom in FICHIERS:
            shutil.copy(source / nom, racine / nom)
        for nom in DOSSIERS:
            shutil.copytree(source / nom, racine / nom)
        # 4. Le ZIP
        sortie.mkdir(parents=True, exist_ok=True)
        archive = shutil.make_archive(str(sortie / "ClasseReseau-portable"), "zip",
                                      temporaire, "ClasseReseau")
    print(f"Python {version} inclus : {archive}")


if __name__ == "__main__":
    construire(Path(sys.argv[1] if len(sys.argv) > 1 else "."))
