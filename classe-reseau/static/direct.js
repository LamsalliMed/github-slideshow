// Partie commune aux pages « en direct » : élève, professeur et vidéoprojecteur

// ----- Minuteur : <p id="chrono" data-reste="600"> -----
let finChrono = null;
function reglerChrono(reste) {
  // On compte à partir du temps restant : l'heure du PC de l'élève peut être fausse
  finChrono = reste === null || reste === "" ? null : performance.now() + reste * 1000;
  afficherChrono();
}
function afficherChrono() {
  const zone = document.getElementById("chrono");
  if (!zone) return;
  zone.hidden = finChrono === null;
  if (finChrono === null) return;
  const s = Math.max(0, Math.ceil((finChrono - performance.now()) / 1000));
  zone.textContent = s ? `Temps restant : ${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}` : "Temps écoulé !";
  zone.classList.toggle("fini", s === 0);
}
const chrono = document.getElementById("chrono");
if (chrono) { reglerChrono(chrono.dataset.reste); setInterval(afficherChrono, 500); }

// ----- Zone #direct : leçon, sondage et réponses -----
let sourceDirect = null;
function afficherDirect(infos) {
  reglerChrono(infos.reste);
  if (infos.html !== sourceDirect) {         // on ne redessine que si ça a changé
    sourceDirect = infos.html;
    document.getElementById("direct").innerHTML = infos.html;
  }
}
