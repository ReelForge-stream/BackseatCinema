// Back Seat Cinema: the sound mixer (from Grown-ups). Uses api, toast and esc from app.js.
// Input: "Show sound", extra gain on the show itself, through a limiter (mpv), so every headphone gets it.
// Outputs: each Bluetooth transmitter's own extra gain (PipeWire), for one pair that's still too quiet.
// 0 to +30 dB in steps of 5.
'use strict';

const MX_STEPS = [30, 25, 20, 15, 10, 5, 0];
const mxTone = (db) => (db >= 25 ? '#ff8a80' : db >= 15 ? '#ffc83d' : '#3ddc97');
const mxSign = (db) => (db > 0 ? `+${db}` : '0');

function mixSummary(s, au) {
  const parts = [`Show ${mxSign(s.mixShowDb)} dB`];
  for (const t of (au && au.transmitters) || []) parts.push(`${esc(t.id)} ${mxSign((s.mixOutDb || {})[t.id] || 0)} dB`);
  return parts.join(' · ');
}

async function openMixer(onClose) {
  let au;
  try {
    au = await api('/api/audio');
  } catch (e) {
    return toast(e.message);
  }
  const el = document.createElement('div');
  el.className = 'sheet hp mixer';
  el.setAttribute('role', 'dialog');
  el.setAttribute('aria-label', 'Sound mixer');
  document.body.append(el);
  const close = () => {
    el.remove();
    if (onClose) onClose();
  };

  const strip = (o) => `
    <section class="mx-strip ${o.input ? 'input' : ''}">
      <div>
        <div class="tag">${o.input ? 'INPUT' : 'OUTPUT'}</div>
        <h3>${esc(o.name)}</h3>
        <div class="mx-who">${o.dots.map((c) => `<span class="mx-dot" style="background:${c}"></span>`).join('')}${esc(o.sub)}</div>
      </div>
      <div class="mx-read" style="color:${o.db > 0 ? mxTone(o.db) : '#fff'}">${mxSign(o.db)}<small> dB</small></div>
      <div class="mx-steps" role="radiogroup" aria-label="${esc(o.name)} boost">${MX_STEPS.map((db) => {
        const on = db === o.db;
        const lit = db > 0 && db <= o.db;
        return `<button class="mx-step ${on ? 'on' : ''} ${lit ? 'lit' : ''}" role="radio" aria-checked="${on}" data-k="${o.key}" data-db="${db}"><span>${mxSign(db)}</span><i style="${lit ? `background:${mxTone(db)}` : on ? 'background:#c9ccf2' : ''}"></i></button>`;
      }).join('')}</div>
      <div class="mx-pm">
        <button data-k="${o.key}" data-db="${Math.max(0, o.db - 5)}" aria-label="${esc(o.name)}: 5 dB quieter">−</button>
        <button class="up" data-k="${o.key}" data-db="${Math.min(30, o.db + 5)}" aria-label="${esc(o.name)}: 5 dB louder">+</button>
      </div>
      ${o.input
        ? '<div class="mx-lim"><span class="mx-dot" style="background:#3ddc97"></span>Anti-crackle limiter on</div>'
        : `<button class="mx-test" data-test="${o.key}" ${o.found ? '' : 'disabled'}>${HP_ICON.wave}${o.found ? 'Play test chime' : 'Not plugged in'}</button>`}
    </section>`;

  const draw = () => {
    const s = au.settings;
    const out = s.mixOutDb || {};
    const tx = au.transmitters || [];
    const strips = [{ key: 'show', input: true, name: 'Show sound', sub: 'Goes to every headphone', dots: [], db: s.mixShowDb }].concat(
      tx.map((t) => ({ key: t.id, name: t.name, sub: t.headphones.map((h) => h.name).join(' & '), dots: t.headphones.map((h) => h.color), db: out[t.id] || 0, found: t.found })),
    );
    const totals = tx.flatMap((t) => t.headphones.map((h) => ({ name: h.name, color: h.color, db: s.mixShowDb + (out[t.id] || 0) })));
    el.style.setProperty('--strips', strips.length);
    el.innerHTML = `
      <div class="hp-head">
        <button class="btn back" data-x="1">${HP_ICON.back}Done</button>
        <div><h2>Sound mixer</h2><div class="sub muted">Make quiet shows and quiet headphones louder · up to +30 dB in 5 dB steps</div></div>
      </div>
      <div class="mx">
        ${strips.map(strip).join('')}
        <section class="mx-side">
          <h3>What each headphone gets</h3>
          ${totals.map((o) => `<div class="mx-tot"><span class="mx-dot" style="background:${o.color}"></span><span>${esc(o.name)}</span><span style="color:${o.db > 0 ? mxTone(o.db) : '#fff'}">${mxSign(o.db)} dB</span></div>`).join('')}
          <div class="mx-note"><b>Show sound</b> lifts quiet movies for everyone; the limiter keeps loud bits clean. <b>Transmitter</b> boost is for one pair that’s still too quiet.</div>
          <div class="mx-warn">Above +20 dB, try it on your own ears first. Loudest allowed still applies.</div>
          <button class="btn2" data-reset="1">Reset all to 0 dB</button>
        </section>
      </div>`;
  };
  draw();

  el.addEventListener('click', async (ev) => {
    const b = ev.target.closest('button');
    if (!b || b.disabled) return;
    try {
      if (b.dataset.x) return close();
      if (b.dataset.test) {
        await api('/api/audio/test', { id: b.dataset.test });
        return toast(`Chime playing on Transmitter ${b.dataset.test}`);
      }
      if (b.dataset.reset) {
        const outDb = {};
        for (const t of au.transmitters || []) outDb[t.id] = 0;
        au = await api('/api/audio/mixer', { showDb: 0, outDb });
      } else if (b.dataset.k) {
        const db = Number(b.dataset.db);
        au = await api('/api/audio/mixer', b.dataset.k === 'show' ? { showDb: db } : { outDb: { [b.dataset.k]: db } });
      }
      draw();
    } catch (e) {
      toast(e.message);
    }
  });
}
