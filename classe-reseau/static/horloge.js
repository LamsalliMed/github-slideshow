// Page à projeter : minuteur, chronomètre et montre.
// L'état est gardé dans le navigateur : recharger la page ne perd rien.
const $ = id => document.getElementById(id);
const DEPART = {
  mode: "minuteur", son: true,
  minuteur: { duree: 600000, reste: 600000, fin: null, sonne: false },   // en millisecondes
  chronometre: { cumul: 0, debut: null },
};
let etat;
try { etat = { ...DEPART, ...JSON.parse(localStorage.getItem("horloge")) }; } catch (e) { etat = DEPART; }
const sauver = () => localStorage.setItem("horloge", JSON.stringify(etat));

// ----- Calculs : on compare à l'heure du PC, donc rien ne se décale -----
const reste = () => etat.minuteur.fin ? Math.max(0, etat.minuteur.fin - Date.now()) : etat.minuteur.reste;
const ecoule = () => etat.chronometre.cumul + (etat.chronometre.debut ? Date.now() - etat.chronometre.debut : 0);
const enMarche = () => etat.mode === "minuteur" ? etat.minuteur.fin !== null && reste() > 0 : etat.chronometre.debut !== null;

function format(ms, dixiemes) {
  // Le minuteur arrondit vers le haut : il montre 0:00 seulement à la fin
  const s = dixiemes ? Math.floor(ms / 1000) : Math.ceil(ms / 1000);
  const h = Math.floor(s / 3600), base = `${deuxChiffres(Math.floor(s / 60) % 60)}:${deuxChiffres(s % 60)}`;
  return (h ? h + ":" : "") + base + (dixiemes ? "," + Math.floor(ms / 100) % 10 : "");
}

// ----- Actions -----
function basculer() {                         // Démarrer, Pause ou Reprendre
  const m = etat.minuteur, c = etat.chronometre;
  if (etat.mode === "minuteur") {
    if (enMarche()) { m.reste = reste(); m.fin = null; }
    else { if (!reste()) m.reste = m.duree; m.fin = Date.now() + m.reste; m.sonne = false; }
  } else if (etat.mode === "chronometre") {
    if (c.debut) { c.cumul = ecoule(); c.debut = null; } else c.debut = Date.now();
  }
  preparerSon(); sauver(); afficher();
}
function relancer() {                         // Repart du début, tout de suite
  if (etat.mode === "minuteur") etat.minuteur = { ...etat.minuteur, reste: etat.minuteur.duree, fin: Date.now() + etat.minuteur.duree, sonne: false };
  else if (etat.mode === "chronometre") etat.chronometre = { cumul: 0, debut: Date.now() };
  preparerSon(); sauver(); afficher();
}
function remettre() {                         // Revient au début, à l'arrêt
  if (etat.mode === "minuteur") etat.minuteur = { duree: etat.minuteur.duree, reste: etat.minuteur.duree, fin: null, sonne: false };
  else etat.chronometre = { cumul: 0, debut: null };
  sauver(); afficher();
}
function choisirDuree(minutes) {
  if (!(minutes > 0 && minutes <= 600)) return;
  etat.minuteur.duree = Math.round(minutes * 60000);
  remettre();
}

// ----- Sonnerie : trois bips à la fin du minuteur -----
let audio = null;
function preparerSon() {                      // le navigateur exige un clic avant tout son
  try { audio ??= new AudioContext(); audio.resume(); } catch (e) { /* pas de son sur ce PC */ }
}
function sonner() {
  if (!etat.son || !audio) return;
  for (let i = 0; i < 3; i++) {
    const bip = audio.createOscillator(), volume = audio.createGain(), t = audio.currentTime + i * 0.5;
    bip.frequency.value = 880; volume.gain.value = 0.3;
    bip.connect(volume).connect(audio.destination);
    bip.start(t); bip.stop(t + 0.25);
  }
}

// ----- Affichage -----
function ecrire(id, texte) { if ($(id).textContent !== texte) $(id).textContent = texte; }
function afficher() {
  const maintenant = new Date(), m = etat.minuteur, montre = etat.mode === "montre";
  if (m.fin && !reste() && !m.sonne) { m.sonne = true; m.reste = 0; m.fin = null; sauver(); sonner(); }
  document.querySelectorAll("[data-mode]").forEach(b => b.setAttribute("aria-pressed", b.dataset.mode === etat.mode));
  $("chiffres").hidden = $("actions").hidden = montre;
  $("montre").hidden = !montre;
  $("durees").hidden = etat.mode !== "minuteur";
  const fini = etat.mode === "minuteur" && !reste();
  document.body.classList.toggle("fini", fini);
  if (etat.mode === "minuteur") ecrire("chiffres", format(reste(), false));
  if (etat.mode === "chronometre") ecrire("chiffres", format(ecoule(), true));
  // Plus il y a de caractères, plus ils sont petits : tout tient dans la largeur
  const texte = $("chiffres").textContent, chiffres = texte.replace(/\D/g, "").length;
  $("chiffres").style.fontSize = `min(${Math.min(27, 90 / (chiffres * 0.67 + (texte.length - chiffres) * 0.33))}vw, 52vh)`;
  if (montre) reglerMontre($("montre"), maintenant);
  ecrire("heure", heure24(maintenant));
  const commence = etat.mode === "minuteur" ? reste() < m.duree && !fini : ecoule() > 0;
  ecrire("basculer", enMarche() ? "Pause" : commence ? "Reprendre" : "Démarrer");
  ecrire("info", fini ? "Temps écoulé !" : !montre && !enMarche() && commence ? "En pause" : "");
}

dessinerMontre($("montre"));
document.querySelectorAll("[data-mode]").forEach(b => b.addEventListener("click", () => { etat.mode = b.dataset.mode; sauver(); afficher(); }));
document.querySelectorAll("[data-minutes]").forEach(b => b.addEventListener("click", () => choisirDuree(+b.dataset.minutes)));
$("autre").addEventListener("submit", e => { e.preventDefault(); choisirDuree((+$("min").value || 0) + (+$("sec").value || 0) / 60); });
$("basculer").addEventListener("click", basculer);
$("relancer").addEventListener("click", relancer);
$("remettre").addEventListener("click", remettre);
$("son").checked = etat.son;
$("son").addEventListener("change", () => { etat.son = $("son").checked; preparerSon(); sauver(); });

// ----- Plein écran, écran toujours allumé, raccourcis -----
function pleinEcran() { document.fullscreenElement ? document.exitFullscreen() : document.documentElement.requestFullscreen().catch(() => {}); }
$("plein").addEventListener("click", pleinEcran);
async function garderAllume() {
  try { if (document.visibilityState === "visible") await navigator.wakeLock.request("screen"); } catch (e) { /* non disponible */ }
}
document.addEventListener("visibilitychange", garderAllume);
document.addEventListener("click", garderAllume, { once: true });
garderAllume();
document.addEventListener("keydown", e => {
  if (e.target.matches("input[type=number]") || e.ctrlKey || e.altKey || e.metaKey) return;
  const touche = e.key.toLowerCase();
  if (touche === " " && !e.target.matches("button, input, a")) { e.preventDefault(); basculer(); }
  if (touche === "r") relancer();
  if (touche === "f") pleinEcran();
});
// En plein écran, les boutons disparaissent si la souris ne bouge plus
let repos;
function reveiller() {
  document.body.classList.remove("repos"); clearTimeout(repos);
  repos = setTimeout(() => { if (document.fullscreenElement) document.body.classList.add("repos"); }, 3000);
}
for (const type of ["mousemove", "keydown", "touchstart"]) document.addEventListener(type, reveiller);
document.addEventListener("fullscreenchange", reveiller);
afficher();
setInterval(afficher, 100);
