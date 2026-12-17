// Back Seat Cinema: the headphones screens (from Grown-ups). Uses api, toast and esc from app.js.
// The Pi sees each Bluetooth transmitter as a USB sound card, never the headphones paired to it, so every
// headphone check is a chime on one transmitter that the kids answer with "I hear it".
'use strict';

const HP_ICON = {
  back: '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M15 5l-7 7 7 7"/></svg>',
  headset: '<svg class="ln" viewBox="0 0 24 24" aria-hidden="true"><path d="M4 15v-3a8 8 0 0 1 16 0v3"/><rect x="3" y="14" width="4.5" height="6.5" rx="1.8"/><rect x="16.5" y="14" width="4.5" height="6.5" rx="1.8"/></svg>',
  check: '<svg class="ln" viewBox="0 0 24 24" aria-hidden="true"><path d="M20 6 9 17l-5-5"/></svg>',
  cross: '<svg class="ln" viewBox="0 0 24 24" aria-hidden="true"><path d="M18 6 6 18M6 6l12 12"/></svg>',
  play: '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M7 4.5v15l12.5-7.5z"/></svg>',
  wave: '<svg class="ln" viewBox="0 0 24 24" aria-hidden="true"><path d="M11 5 6 9H3v6h3l5 4z"/><path d="M15.5 8.5a5 5 0 0 1 0 7"/><path d="M18.5 5.5a9 9 0 0 1 0 13"/></svg>',
  wrench: '<svg class="ln" viewBox="0 0 24 24" aria-hidden="true"><path d="M14.7 6.3a4 4 0 0 0-5.4 5.4L3 18l3 3 6.3-6.3a4 4 0 0 0 5.4-5.4l-2.6 2.6-2.4-.6-.6-2.4z"/></svg>',
  clock: '<svg class="ln" viewBox="0 0 24 24" aria-hidden="true"><circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/></svg>',
};

// Pictures for the pairing steps.
const HP_ART = {
  off: `<svg viewBox="0 0 230 230" aria-hidden="true">
    <g fill="none" stroke="#8a8fc2" stroke-width="7" stroke-linecap="round"><path d="M30 92v-10a30 30 0 0 1 60 0v10"/><path d="M140 92v-10a30 30 0 0 1 60 0v10"/><path d="M85 182v-10a30 30 0 0 1 60 0v10"/></g>
    <g fill="#3a3f8f"><rect x="22" y="86" width="20" height="30" rx="8"/><rect x="78" y="86" width="20" height="30" rx="8"/><rect x="132" y="86" width="20" height="30" rx="8"/><rect x="188" y="86" width="20" height="30" rx="8"/><rect x="77" y="176" width="20" height="30" rx="8"/><rect x="133" y="176" width="20" height="30" rx="8"/></g></svg>`,
  transmitter: `<svg viewBox="0 0 230 230" aria-hidden="true">
    <rect x="96" y="20" width="38" height="44" rx="4" fill="#8a8fc2"/>
    <rect x="70" y="60" width="90" height="140" rx="22" fill="#2a2e6e" stroke="#4a4f9f" stroke-width="3"/>
    <circle class="hp-ring" cx="115" cy="140" r="30" fill="none" stroke="#ffc83d" stroke-width="5"/>
    <circle cx="115" cy="140" r="20" fill="#ffc83d"/>
    <circle class="hp-bw" cx="115" cy="88" r="9" fill="#4cc2ff"/></svg>`,
  headphone: (c) => `<svg viewBox="0 0 230 230" aria-hidden="true">
    <path d="M45 140v-30a70 70 0 0 1 140 0v30" fill="none" stroke="${c}" stroke-width="14" stroke-linecap="round"/>
    <rect x="28" y="128" width="42" height="66" rx="16" fill="${c}"/><rect x="160" y="128" width="42" height="66" rx="16" fill="${c}"/>
    <circle class="hp-ring" cx="181" cy="210" r="14" fill="none" stroke="#ffc83d" stroke-width="4"/>
    <circle cx="181" cy="210" r="9" fill="#ffc83d"/>
    <circle class="hp-rb" cx="49" cy="210" r="8" fill="#ff6b6b"/></svg>`,
  wait: (c) => `<svg viewBox="0 0 230 230" aria-hidden="true">
    <rect x="20" y="70" width="70" height="110" rx="18" fill="#2a2e6e" stroke="#4a4f9f" stroke-width="3"/>
    <circle cx="55" cy="95" r="10" fill="#4cc2ff"/>
    <g fill="none" stroke="#4cc2ff" stroke-width="5" stroke-linecap="round"><path d="M104 108a18 18 0 0 1 0 34"/><path d="M116 96a34 34 0 0 1 0 58"/></g>
    <path d="M140 130v-16a36 36 0 0 1 72 0v16" fill="none" stroke="${c}" stroke-width="10" stroke-linecap="round"/>
    <rect x="131" y="122" width="24" height="40" rx="10" fill="${c}"/><rect x="197" y="122" width="24" height="40" rx="10" fill="${c}"/></svg>`,
  check: (c) => `<svg viewBox="0 0 230 230" aria-hidden="true">
    <path d="M45 140v-30a70 70 0 0 1 140 0v30" fill="none" stroke="${c}" stroke-width="14" stroke-linecap="round"/>
    <rect x="28" y="128" width="42" height="66" rx="16" fill="${c}"/><rect x="160" y="128" width="42" height="66" rx="16" fill="${c}"/>
    <g fill="#ffc83d"><circle cx="115" cy="76" r="9"/><rect x="121" y="34" width="6" height="44" rx="3"/><path d="M127 34c14 4 22 10 22 22-6-6-12-8-22-8z"/></g></svg>`,
};

function pairSteps(t, p) {
  return [
    { short: 'Turn the other headphones off', title: 'Turn the other headphones off', art: HP_ART.off, next: 'They’re off',
      body: 'Hold each other headphone’s power button for 3 seconds until its light goes out. Then only the one you’re pairing can connect.',
      tip: 'Pairing two at once is how headphones end up on the wrong transmitter.' },
    { short: `${t.name}: pairing mode`, title: `Put ${t.name} in pairing mode`, art: HP_ART.transmitter, next: 'It’s flashing',
      body: `Hold the button on ${t.name} for 2 seconds, until its light flashes blue and white quickly.`,
      tip: 'Its light stays solid blue when headphones are connected.' },
    { short: 'Headphones: pairing mode', title: `Put the ${p.name} headphones in pairing mode`, art: HP_ART.headphone(p.color), next: 'It’s flashing red and blue',
      body: `With the ${p.name} headphones off, hold the power button for about 8 seconds. Let go when the light flashes red and blue.`,
      tip: 'Keep holding past the point where they turn on. Pairing mode is the red and blue flashing, not the slow blue one.' },
    { short: 'Wait for them to connect', title: 'Wait for them to find each other', art: HP_ART.wait(p.color), next: 'The light is solid blue',
      body: 'Keep the headphones close to the transmitter. In a few seconds the transmitter’s light stops flashing and stays solid blue.',
      tip: 'Still flashing after 30 seconds? Go back a step and try again.' },
    { short: 'Check you can hear it', title: 'Check you can hear it', art: HP_ART.check(p.color), next: 'Done',
      body: `A chime is playing on ${t.name} only. Put the ${p.name} headphones on.`,
      tip: 'Now turn the other headphones back on. They reconnect to their own transmitter by themselves.' },
  ];
}

const HP_PROBLEMS = [
  { id: 'silent', label: 'One headphone is silent', dot: 'var(--coral)', steps: [
    ['Charge it, then turn it back on.', 'A flat battery is the most common cause.'],
    ['Turn it off and on again.', 'It reconnects to its own transmitter by itself in a few seconds.'],
    ['Play the test sound on its transmitter.', '', 'home', 'Test sound'],
    ['Still nothing? Pair it again.', '', 'pair', 'Pair again'] ] },
  { id: 'none', label: 'No sound in any headphone', dot: 'var(--coral)', steps: [
    ['Turn up the volume on the headphones themselves.', 'Their + button, on the ear cup.'],
    ['Restart the sound system.', 'Takes a few seconds. A show that’s playing may stop.', 'restart', 'Restart sound'],
    ['Unplug both transmitters, wait 5 seconds, plug them back in.', ''],
    ['Restart the Pi.', 'Takes about a minute.', 'reboot', 'Restart Pi'] ] },
  { id: 'crackle', label: 'Sound cuts out or crackles', dot: 'var(--sun)', steps: [
    ['Use the black USB ports for the transmitters.', 'The blue (USB 3) ports give off radio noise that breaks up Bluetooth. Keep the DVD drive on blue.'],
    ['Move the transmitters away from the Pi.', 'A short USB extension cable, out from behind the screen’s metal.'],
    ['Charge headphones that are low.', 'Low batteries drop out first.'],
    ['Pair it again if one keeps dropping.', '', 'pair', 'Pair again'] ] },
  { id: 'lips', label: 'Voices don’t match lips', dot: 'var(--sky)', steps: [
    ['Run the lip-sync check.', 'A flash and a beep: nudge until they land together.', 'lipsync', 'Check lip sync'],
    ['Bluetooth sound always arrives a little late.', 'The Pi plays sound early to make up for it.'],
    ['Pick what looks right for most headphones.', 'Every headphone gets the same timing.'] ] },
  { id: 'quiet', label: 'Too quiet, even turned up', dot: 'var(--sky)', steps: [
    ['Raise “Loudest allowed” on the grown-ups screen.', '', 'grownups', 'Open'],
    ['Turn up the headphones’ own volume.', 'Their + button, on the ear cup.'],
    ['Check the headphones’ kid limit.', 'Holding both volume buttons for 5 seconds switches them between 85 dB and 95 dB. 85 dB is the safer limit for kids.'] ] },
  { id: 'missing', label: 'A transmitter isn’t found', dot: 'var(--coral)', steps: [
    ['Unplug it and plug it into a black USB port.', 'Its light should come on.'],
    ['No light? Try the other black port.', ''],
    ['Restart the sound system.', '', 'restart', 'Restart sound'],
    ['Still missing? Restart the Pi.', '', 'reboot', 'Restart Pi'] ] },
];

// Which headphones heard the last chime, kept while the screen is on.
const HP = { heard: {}, testing: null };

async function openHeadphones(start = 'home') {
  const el = document.createElement('div');
  el.className = 'sheet hp';
  el.setAttribute('role', 'dialog');
  el.setAttribute('aria-label', 'Headphones');
  document.body.append(el);

  const st = { view: start, audio: null, pair: { t: 0, p: 0, step: 0 }, fix: 'silent', early: 180, busy: '', confirmReboot: false };
  let lip = null;
  let testTimer;

  const tx = () => (st.audio ? st.audio.transmitters : []);
  async function refresh() {
    try {
      st.audio = await api('/api/audio');
      st.early = -st.audio.settings.audioDelayMs;
    } catch (e) {
      toast(e.message);
    }
  }
  function close() {
    stopLip();
    clearTimeout(testTimer);
    HP.testing = null;
    el.remove();
  }
  function go(view) {
    if (st.view === 'lipsync' && view !== 'lipsync') stopLip();
    st.view = view;
    draw();
    if (view === 'lipsync') startLip();
  }

  // ---------- views ----------
  function head(title, sub, backTo, backLabel) {
    return `<div class="hp-head"><button class="back" data-act="${backTo}">${HP_ICON.back} ${backLabel}</button>
      <div><h2>${title}</h2><div class="sub">${sub}</div></div></div>`;
  }
  function phoneStatus(t, p) {
    const h = HP.heard[p.name];
    if (h === true) return ['Heard the test sound', 'c-ok'];
    if (HP.testing === t.id) return ['Listening…', 'c-sun'];
    if (h === false) return ['Didn’t hear the last test', 'c-bad'];
    return ['Not checked yet', 'c-dim'];
  }
  function home() {
    const a = st.audio;
    let warn = '';
    if (a && !a.soundServer) warn = `<div class="hp-warn">The sound system isn’t answering. <button class="btn" data-act="restart" ${st.busy ? 'disabled' : ''}>${st.busy === 'restart' ? 'Restarting…' : 'Restart sound'}</button></div>`;
    else if (a && !a.combined) warn = `<div class="hp-warn">The “all headphones” output is missing, so shows play to only one place. <button class="btn" data-act="restart" ${st.busy ? 'disabled' : ''}>${st.busy === 'restart' ? 'Restarting…' : 'Restart sound'}</button></div>`;
    const cards = tx().map((t, i) => {
      const testing = HP.testing === t.id;
      const phones = t.headphones.map((p, j) => {
        const [s, cls] = phoneStatus(t, p);
        const right = testing && HP.heard[p.name] !== true
          ? `<button class="btn" data-act="heard" data-p="${esc(p.name)}">I hear it</button>`
          : HP.heard[p.name] === true ? `<span class="hp-ok">${HP_ICON.check}</span>` : '';
        return `<div class="hp-phone"><span class="hp-sw" style="background:${esc(p.color)}">${HP_ICON.headset}</span>
          <div class="who"><div class="n">${esc(p.name)} headphones</div><div class="s ${cls}">${s}</div></div>${right}</div>`;
      }).join('');
      const note = testing
        ? `<div class="hp-note sun">${HP_ICON.wave}<span>A chime is playing on ${esc(t.name)} only. Tap “I hear it” on each headphone that hears it.</span></div>`
        : t.found
          ? '<div class="hp-note"><i class="dot"></i><span>Its light should be solid blue. Flashing blue and white means it’s looking for headphones.</span></div>'
          : '<div class="hp-note bad"><i class="dot"></i><span>Plug it into a black USB port. Its light should come on.</span></div>';
      const actions = testing
        ? `<button class="btn" data-act="test" data-again="1" data-t="${i}">${HP_ICON.play} Play again</button><button class="btn2" data-act="done">Done testing</button>`
        : `<button class="btn" data-act="test" data-t="${i}" ${t.found ? '' : 'disabled'}>${HP_ICON.play} Play test sound</button><button class="btn2" data-act="pair" data-t="${i}">Pair a headphone</button>`;
      return `<section class="hp-card">
        <div class="hp-title"><h3>${esc(t.name)}</h3><span class="pill ${t.found ? 'ok' : 'bad'}"><i></i>${t.found ? 'Plugged in' : 'Not found'}</span></div>
        <div class="muted">${t.found ? esc(t.description || 'USB sound') : 'The Pi can’t see it'}</div>
        ${phones}${note}<div class="hp-actions">${actions}</div></section>`;
    }).join('');
    return `${head('Headphones', 'The Pi can see each transmitter, not each headphone. A test sound checks the headphones.', 'close', 'Grown-ups')}
      ${warn}
      <div class="hp-cards">${cards || '<div class="muted">Looking for transmitters…</div>'}</div>
      <div class="hp-links">
        <button data-act="fix">${HP_ICON.wrench}<b>Fix a sound problem</b><span>Silent, crackly, too quiet…</span></button>
        <button data-act="lipsync">${HP_ICON.clock}<b>Lip sync</b><span>${earlyText(st.early)} · Check it</span></button>
      </div>`;
  }

  function pair() {
    const t = tx()[st.pair.t];
    if (!t) return home();
    const p = t.headphones[st.pair.p];
    const steps = pairSteps(t, p);
    const i = st.pair.step;
    const cur = steps[i];
    const last = i === steps.length - 1;
    const list = steps.map((s, k) => `<li class="${k < i ? 'done' : k === i ? 'cur' : ''}"><span class="d">${k < i ? HP_ICON.check : k + 1}</span>${esc(s.short)}</li>`).join('');
    const who = i === 0 || i === 2
      ? `<div class="hp-which">${t.headphones.map((h, j) => `<button class="chip ${j === st.pair.p ? 'on' : ''}" data-act="pick" data-p="${j}"><span class="hp-mini" style="background:${esc(h.color)}"></span>${esc(h.name)}</button>`).join('')}</div>`
      : '';
    return `${head('Pair a headphone', `${esc(p.name)} headphones to ${esc(t.name)} · one headphone at a time`, 'home', 'Headphones')}
      <div class="hp-pair">
        <ol class="hp-steps">${list}<li class="hp-help">Won’t pair? While the transmitter’s light flashes, press its button twice to clear old pairings, then pair both again.</li></ol>
        <section class="hp-panel">
          <div class="hp-art">${cur.art}</div>
          <div class="hp-text">
            <div class="kicker">STEP ${i + 1} OF ${steps.length}</div>
            <h3>${esc(cur.title)}</h3>
            ${who}
            <p>${esc(cur.body)}</p>
            <div class="tip">${esc(cur.tip)}</div>
            ${last ? `<div class="hp-actions"><button class="btn2" data-act="test" data-t="${st.pair.t}">${HP_ICON.play} Play the chime again</button><button class="btn2" data-act="nosound">No sound</button></div>` : ''}
            <div class="hp-nav">
              ${i > 0 ? '<button class="btn2" data-act="pback">Back</button>' : ''}
              ${last ? '<button class="btn go ok" data-act="pdone">I hear it · All done</button>' : `<button class="btn go" data-act="pnext">${esc(cur.next)}</button>`}
            </div>
          </div>
        </section>
      </div>`;
  }

  function fix() {
    const cur = HP_PROBLEMS.find((x) => x.id === st.fix) || HP_PROBLEMS[0];
    const a = st.audio;
    const checks = a
      ? [
          ...tx().map((t) => [t.found, t.name, t.found ? 'Plugged in' : 'Not found']),
          [a.combined, 'Sound going to', a.combined ? 'All headphones' : 'Missing'],
          [true, 'Loudest allowed', `${a.settings.maxVolume}%`],
        ]
      : [];
    const problems = HP_PROBLEMS.map((x) => `<button class="hp-prob ${x.id === cur.id ? 'on' : ''}" data-act="prob" data-id="${x.id}" aria-pressed="${x.id === cur.id}"><i style="background:${x.dot}"></i>${esc(x.label)}</button>`).join('');
    const steps = cur.steps.map(([text, note, act, label], k) => {
      let btn = '';
      if (act === 'reboot') btn = `<button class="btn" data-act="reboot" ${st.busy ? 'disabled' : ''}>${st.confirmReboot ? 'Tap again to restart' : label}</button>`;
      else if (act === 'restart') btn = `<button class="btn" data-act="restart" ${st.busy ? 'disabled' : ''}>${st.busy === 'restart' ? 'Restarting…' : label}</button>`;
      else if (act === 'pair') btn = `<button class="btn" data-act="pair" data-t="0">${label}</button>`;
      else if (act) btn = `<button class="btn" data-act="${act}">${label}</button>`;
      return `<li><span class="d">${k + 1}</span><div class="w"><div class="t">${esc(text)}</div>${note ? `<div class="m">${esc(note)}</div>` : ''}</div>${btn}</li>`;
    }).join('');
    return `${head('Fix a sound problem', 'Pick what’s happening', 'home', 'Headphones')}
      <div class="hp-fix">
        <div class="hp-left">${problems}
          <div class="hp-sees"><div class="kicker">WHAT THE PI SEES RIGHT NOW</div>
            ${checks.map(([ok, l, v]) => `<div class="r ${ok ? 'c-ok' : 'c-bad'}">${ok ? HP_ICON.check : HP_ICON.cross}<span>${esc(l)}</span><b>${esc(v)}</b></div>`).join('')}
          </div>
        </div>
        <section class="hp-panel col"><h3>${esc(cur.label)}</h3><div class="kicker">TRY THESE, IN ORDER</div><ol class="hp-try">${steps}</ol></section>
      </div>`;
  }

  function lipsync() {
    const pct = Math.max(0, Math.min(100, (st.early / 500) * 100));
    return `${head('Lip-sync check', 'Put headphones on. Watch the circle and listen.', 'home', 'Headphones')}
      <div class="hp-lip">
        <section class="hp-panel stage"><div class="hp-flash" role="img" aria-label="A circle that flashes with each beep"></div>
          <div class="muted">A beep plays on every flash.<br>Everyone wearing headphones hears it.</div></section>
        <section class="hp-panel col">
          <h3>Does the beep land on the flash?</h3>
          <div class="hp-two">
            <button data-act="later"><b>Beep comes after</b><span>Plays sound 20 ms earlier</span></button>
            <button data-act="sooner"><b>Beep comes before</b><span>Plays sound 20 ms later</span></button>
          </div>
          <div class="hp-dial"><div class="r"><span>Sound plays early by</span><b>${st.early} ms</b></div>
            <div class="track"><span style="width:${pct}%"></span><i style="left:${pct}%"></i></div>
            <div class="r small"><span>0 ms</span><span>250 ms</span><span>500 ms</span></div></div>
          <div class="muted">Tip: keep your eyes on the circle and one hand on the buttons. Then try it with a show and nudge again if needed.</div>
          <div class="hp-nav"><button class="btn2" data-act="reset">Reset to 180 ms</button><button class="btn go" data-act="save">Save</button></div>
        </section>
      </div>`;
  }

  function draw() {
    const v = { home, pair, fix, lipsync }[st.view] || home;
    el.innerHTML = v();
  }

  // ---------- the lip-sync beep: played early by the offset, like mpv's audio delay ----------
  function startLip() {
    stopLip();
    const AC = window.AudioContext || window.webkitAudioContext;
    if (!AC) return toast('This browser can’t play the test beep.');
    const ctx = new AC({ latencyHint: 'interactive' });
    ctx.resume();
    lip = { ctx, beeps: [], next: ctx.currentTime + 0.6, raf: 0 };
    const beep = (t) => {
      const o = ctx.createOscillator();
      const g = ctx.createGain();
      o.frequency.value = 1000;
      g.gain.setValueAtTime(0, t);
      g.gain.linearRampToValueAtTime(0.3, t + 0.004);
      g.gain.setValueAtTime(0.3, t + 0.07);
      g.gain.linearRampToValueAtTime(0, t + 0.09);
      o.connect(g).connect(ctx.destination);
      o.start(t);
      o.stop(t + 0.1);
    };
    const frame = () => {
      if (!lip) return;
      while (lip.next < ctx.currentTime + 1.5) {
        beep(lip.next);
        lip.beeps.push(lip.next);
        lip.next += 1;
      }
      lip.beeps = lip.beeps.filter((b) => b > ctx.currentTime - 2);
      let on = false;
      const ts = ctx.getOutputTimestamp ? ctx.getOutputTimestamp() : null;
      if (ts && ts.performanceTime) {
        const now = performance.now();
        // A beep leaves the Pi at out; the flash shows "early" ms later, as a show's picture does.
        on = lip.beeps.some((b) => {
          const flashAt = ts.performanceTime + (b - ts.contextTime) * 1000 + st.early;
          return now >= flashAt && now < flashAt + 120;
        });
      }
      const f = el.querySelector('.hp-flash');
      if (f) f.classList.toggle('on', on);
      lip.raf = requestAnimationFrame(frame);
    };
    lip.raf = requestAnimationFrame(frame);
  }
  function stopLip() {
    if (!lip) return;
    cancelAnimationFrame(lip.raf);
    lip.ctx.close().catch(() => {});
    lip = null;
  }

  // ---------- taps ----------
  el.addEventListener('click', async (ev) => {
    const b = ev.target.closest('button');
    if (!b || b.disabled) return;
    const act = b.dataset.act;
    try {
      if (act === 'close') return close();
      if (act === 'home') {
        await refresh();
        return go('home');
      }
      if (act === 'grownups') return close();
      if (act === 'fix') return go('fix');
      if (act === 'lipsync') return go('lipsync');
      if (act === 'prob') {
        st.fix = b.dataset.id;
        return draw();
      }
      if (act === 'test') {
        const t = tx()[Number(b.dataset.t)];
        await api('/api/audio/test', { id: t.id });
        if (st.view === 'home') {
          HP.testing = t.id;
          // A new test starts everyone over; "Play again" keeps who already heard it.
          t.headphones.forEach((p) => {
            if (!b.dataset.again || HP.heard[p.name] !== true) HP.heard[p.name] = false;
          });
          clearTimeout(testTimer);
          testTimer = setTimeout(() => {
            HP.testing = null;
            if (st.view === 'home') draw();
          }, 30000);
        }
        return draw();
      }
      if (act === 'heard') {
        HP.heard[b.dataset.p] = true;
        return draw();
      }
      if (act === 'done') {
        HP.testing = null;
        clearTimeout(testTimer);
        return draw();
      }
      if (act === 'pair') {
        const ti = Number(b.dataset.t) || 0;
        const t = tx()[ti];
        const missing = t ? t.headphones.findIndex((p) => HP.heard[p.name] !== true) : 0;
        st.pair = { t: ti, p: Math.max(0, missing), step: 0 };
        HP.testing = null;
        return go('pair');
      }
      if (act === 'pick') {
        st.pair.p = Number(b.dataset.p);
        return draw();
      }
      if (act === 'pback') {
        st.pair.step = Math.max(0, st.pair.step - 1);
        return draw();
      }
      if (act === 'pnext') {
        st.pair.step += 1;
        draw();
        if (st.pair.step === 4) await api('/api/audio/test', { id: tx()[st.pair.t].id });
        return;
      }
      if (act === 'pdone') {
        HP.heard[tx()[st.pair.t].headphones[st.pair.p].name] = true;
        await refresh();
        return go('home');
      }
      if (act === 'nosound') {
        st.fix = 'silent';
        return go('fix');
      }
      if (act === 'restart') {
        st.busy = 'restart';
        draw();
        try {
          const r = await api('/api/audio/restart', {});
          toast(r.combined ? 'Sound restarted.' : 'Sound restarted, but the “all headphones” output didn’t come back. Restart the Pi.');
        } finally {
          st.busy = '';
          await refresh();
          draw();
        }
        return;
      }
      if (act === 'reboot') {
        if (!st.confirmReboot) {
          st.confirmReboot = true;
          draw();
          setTimeout(() => {
            st.confirmReboot = false;
            if (st.view === 'fix') draw();
          }, 4000);
          return;
        }
        st.busy = 'reboot';
        draw();
        await api('/api/system/reboot', {});
        return toast('Restarting the Pi…');
      }
      if (act === 'later' || act === 'sooner' || act === 'reset') {
        st.early = act === 'reset' ? 180 : Math.max(-200, Math.min(800, st.early + (act === 'later' ? 20 : -20)));
        return draw();
      }
      if (act === 'save') {
        const s = await api('/api/admin/settings', { audioDelayMs: -st.early });
        st.early = -s.audioDelayMs;
        toast(`Saved: sound plays ${earlyText(st.early).toLowerCase()}.`);
        await refresh();
        return go('home');
      }
    } catch (e) {
      st.busy = '';
      toast(e.message);
      draw();
    }
  });

  await refresh();
  go(start);
}

function earlyText(ms) {
  return ms >= 0 ? `Sound ${ms} ms early` : `Sound ${-ms} ms late`;
}
