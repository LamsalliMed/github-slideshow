// Montre à aiguilles : dessinée une fois, puis les aiguilles tournent.
function dessinerMontre(zone) {
  let traits = "", chiffres = "";
  for (let i = 0; i < 60; i++)
    traits += `<line x1="100" y1="6" x2="100" y2="${i % 5 ? 10 : 16}" stroke-width="${i % 5 ? 1 : 3}" transform="rotate(${i * 6} 100 100)"/>`;
  for (let h = 1; h <= 12; h++) {
    const angle = h * Math.PI / 6;
    chiffres += `<text x="${100 + 72 * Math.sin(angle)}" y="${100 - 72 * Math.cos(angle)}">${h}</text>`;
  }
  zone.innerHTML = `<svg viewBox="0 0 200 200" role="img" aria-label="Montre à aiguilles">
    <circle cx="100" cy="100" r="97" fill="#fff" stroke="#0b6b5d" stroke-width="5"/>
    <g stroke="#17303b">${traits}</g>
    <g fill="#17303b" font-size="17" font-weight="600" text-anchor="middle" dominant-baseline="central">${chiffres}</g>
    <g stroke-linecap="round">
      <line class="heures" x1="100" y1="108" x2="100" y2="54" stroke="#17303b" stroke-width="7"/>
      <line class="minutes" x1="100" y1="110" x2="100" y2="30" stroke="#17303b" stroke-width="4.5"/>
      <line class="secondes" x1="100" y1="116" x2="100" y2="22" stroke="#c22f2f" stroke-width="1.8"/>
    </g><circle cx="100" cy="100" r="5" fill="#c22f2f"/></svg>`;
}

function reglerMontre(zone, date) {
  const s = date.getSeconds(), m = date.getMinutes() + s / 60, h = date.getHours() % 12 + m / 60;
  // 360° = 12 heures, donc 30° par heure ; et 6° par minute ou par seconde
  for (const [aiguille, angle] of [["heures", h * 30], ["minutes", m * 6], ["secondes", s * 6]])
    zone.querySelector("." + aiguille).setAttribute("transform", `rotate(${angle} 100 100)`);
}

const deuxChiffres = n => String(n).padStart(2, "0");
const heure24 = d => [d.getHours(), d.getMinutes(), d.getSeconds()].map(deuxChiffres).join(":");
