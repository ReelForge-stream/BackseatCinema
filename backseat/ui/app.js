// Back Seat Cinema: the show picker. Talks to the local server (backseat/web.py); mpv plays on top of it.
'use strict';

const $ = (s) => document.querySelector(s);
const main = $('#main');
const esc = (s) => String(s ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' })[c]);
const mins = (m) => (m < 60 ? `${m} min` : `${Math.floor(m / 60)} h${m % 60 ? ` ${m % 60} min` : ''}`);
const PLAY = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M7 4.5v15l12.5-7.5z"/></svg>';
const BACK = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M15 5l-7 7 7 7"/></svg>';
const STAR = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M12 2.5l2.9 6 6.6.8-4.9 4.5 1.3 6.5L12 17l-5.9 3.3 1.3-6.5L2.5 9.3l6.6-.8z"/></svg>';
const SWAP = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M7 7h11l-3-3M17 17H6l3 3"/></svg>';

let lib = null;
// kid: who's picking (a kid's id, or 'all' for everyone's shows). null until someone taps their star.
let view = { name: 'home', tab: 'all', show: null, kid: null };
let wasPlaying = false;
let seenTurn = null; // the last "turn passes" the screen has shown
let offeredResume = false; // "Keep watching?" once, when the screen comes on
// Back from a car game (games.js): straight to the Games tab, no "Keep watching?".
if (new URLSearchParams(location.search).get('view') === 'games') {
  view = { ...view, name: 'games' };
  offeredResume = true;
  history.replaceState(null, '', '/');
}

async function api(path, body) {
  const r = await fetch(path, body === undefined ? {} : { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });
  const data = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(data.error || 'Something went wrong');
  return data;
}

let toastTimer;
function toast(msg) {
  const t = $('#toast');
  t.textContent = msg;
  t.classList.add('on');
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => t.classList.remove('on'), 3500);
}

async function load() {
  loadBrightness();
  try {
    lib = await api('/api/library');
    if (seenTurn === null) seenTurn = lib.turn ? lib.turn.seq : 0;
  } catch (e) {
    toast(e.message);
  }
  if (view.name === 'games' || !offeredResume) await loadGames();
  render();
  if (lib && !offeredResume) {
    offeredResume = true;
    if (lib.playing && lib.playing.playing) return;
    // Whichever was going last: a show, or a car game.
    const g = games && games.resume;
    if (g && (!lib.resume || g.updatedAt > (lib.resume.at || 0))) showGameResume(g);
    else if (lib.resume) showResume(lib.resume);
  }
}

// ---------- after a stop: keep watching? ----------
function showResume(r) {
  const el = document.createElement('div');
  el.className = 'sheet resume';
  el.setAttribute('role', 'dialog');
  el.innerHTML = `
    <div class="kicker">WELCOME BACK</div>
    <h2>Keep watching ${esc(r.title)}?</h2>
    <p>${esc(r.label)}</p>
    <button class="big" data-go="1">${PLAY} Keep watching</button>
    <button class="big2" data-no="1">Pick something else</button>`;
  document.body.append(el);
  el.addEventListener('click', async (ev) => {
    const b = ev.target.closest('button');
    if (!b) return;
    el.remove();
    if (b.dataset.go) {
      try {
        await api('/api/play', { id: r.id, kid: r.kid || null });
        wasPlaying = true;
      } catch (e) {
        toast(e.message);
      }
    }
  });
}

// ---------- shows still coming down ----------
const findItem = (id) => lib.movies.find((m) => m.id === id) || lib.shows.flatMap((s) => s.episodes.map((e) => ({ ...e, show: s.name }))).find((e) => e.id === id);
function comingLabel(x) {
  if (x.here) return '';
  if (x.canPlay) return x.pct > 0 ? `Coming · ${Math.round(x.pct * 100)}%` : 'Watch now';
  return 'Ready at home';
}
function comingSheet(id) {
  const x = findItem(id);
  if (!x) return;
  const name = x.show || x.title;
  const el = document.createElement('div');
  el.className = 'sheet coming';
  el.setAttribute('role', 'dialog');
  const text = x.canPlay
    ? x.pct > 0
      ? `It’s ${Math.round(x.pct * 100)}% here. Start now and the rest keeps coming while you watch.`
      : 'It plays while it comes down.'
    : x.why === 'data'
      ? 'There isn’t enough phone data left today, so it comes when you’re home.'
      : 'It comes next time the car is home.';
  el.innerHTML = `<div class="card">
      <div class="art">${art(x.poster)}</div>
      <div class="txt"><h2>${esc(name)} is ${x.canPlay ? 'almost here!' : 'still at home'}</h2><p>${text}</p>
        <div class="row">${x.canPlay ? `<button class="big" data-watch="1">${PLAY} Watch now</button><button class="big2" data-x="1">Pick something else</button>` : '<button class="big" data-x="1">OK</button>'}</div></div>
    </div>`;
  document.body.append(el);
  el.addEventListener('click', async (ev) => {
    const b = ev.target.closest('button');
    if (!b && ev.target !== el) return;
    el.remove();
    if (b && b.dataset.watch) {
      try {
        await api('/api/play', { id, kid: view.kid && view.kid !== 'all' ? view.kid : null });
        wasPlaying = true;
      } catch (e) {
        toast(e.message);
      }
    }
  });
}
function netChip() {
  const chip = $('#net');
  const n = lib && lib.net;
  const on = n && n.where === 'away' && n.reachable && view.name !== 'who';
  chip.hidden = !on;
  if (on) chip.innerHTML = `${WF_ICON.phone} On phone data${n.coming ? ` · ${n.coming} coming` : ''}`;
}

// ---------- kids ----------
const kidsOn = () => lib && lib.kids && lib.kids.length >= 2;
const kidById = (id) => (lib.kids || []).find((k) => k.id === id);
const pickedBy = (t, kid) => (t.kids || []).includes(kid);
function myTiles(kid) {
  return [...lib.shows.map((s) => ({ kind: 'show', x: s })), ...lib.movies.map((m) => ({ kind: 'movie', x: m }))].filter((t) => pickedBy(t.x, kid));
}
function dots(item) {
  if (!kidsOn()) return '';
  const ks = lib.kids.filter((k) => pickedBy(item, k.id));
  return ks.length ? `<span class="who-dots">${ks.map((k) => `<i style="background:${esc(k.color)}" title="${esc(k.name)}"></i>`).join('')}</span>` : '';
}

function header() {
  const avatar = $('.avatar');
  const sw = $('#switch');
  const k = view.kid && view.kid !== 'all' ? kidById(view.kid) : null;
  const t = lib && lib.turn;
  if (view.name === 'games') {
    $('h1').textContent = 'Games';
    $('#sub').textContent = 'Pick a game to play together';
    avatar.hidden = false;
    avatar.style.background = 'var(--mint)';
    sw.hidden = true;
    return;
  }
  if (view.name === 'who') {
    $('h1').textContent = 'Who’s picking?';
    $('#sub').textContent = 'Tap your star to see the shows you picked';
    avatar.hidden = true;
    sw.hidden = true;
    return;
  }
  avatar.hidden = false;
  avatar.style.background = k ? k.color : '';
  $('h1').textContent = k ? `${k.name}’s shows` : kidsOn() ? 'Everyone’s shows' : 'Back Seat Cinema';
  $('#sub').textContent =
    view.name === 'show' ? 'Pick an episode' : k && t && t.enabled && t.up === k.id ? 'It’s your turn to pick' : 'Tap a show to start';
  sw.hidden = !kidsOn();
  sw.innerHTML = `${SWAP} ${k ? `Not ${esc(k.name)}?` : 'Who’s picking?'}`;
}

function renderWho() {
  const t = lib.turn || {};
  const n = lib.kids.length;
  const total = lib.shows.length + lib.movies.length;
  const cards = lib.kids
    .map((k) => {
      const mine = myTiles(k.id);
      const up = t.enabled && t.up === k.id;
      const thumbs = mine
        .filter((x) => x.x.poster)
        .slice(0, n > 2 ? 2 : 3)
        .map((x) => `<img src="${esc(x.x.poster)}" alt="" loading="lazy">`)
        .join('');
      return `<button class="kid ${up ? 'up' : ''}" data-kid="${esc(k.id)}" style="--kc:${esc(k.color)}">
        ${up ? '<span class="yt">Your turn!</span>' : ''}
        <span class="star">${STAR}</span>
        <span class="kn">${esc(k.name)}</span>
        <span class="kc">${mine.length} ${mine.length === 1 ? 'show' : 'shows'} picked</span>
        <span class="thumbs">${thumbs}</span>
      </button>`;
    })
    .join('');
  const stars = lib.kids
    .slice(0, 3)
    .map((k) => `<span class="star sm" style="--kc:${esc(k.color)}">${STAR}</span>`)
    .join('');
  main.innerHTML = `
    <div class="who" style="grid-template-columns: repeat(${n}, minmax(0, 1fr)) minmax(0, 0.72fr)">
      ${cards}
      <button class="kid all" data-kid="all">
        <span class="stars">${stars}</span>
        <span class="kn">Everyone’s shows</span>
        <span class="kc">${total} ${total === 1 ? 'show' : 'shows'}</span>
        <span class="tip">Watching together? Pick from all of them.</span>
      </button>
    </div>
    <button class="games-entry" data-games="1">🎲 Play a game together</button>`;
}

// ---------- the turn passes: a show played to the end ----------
function showTurn(ended) {
  const next = kidById(ended.next);
  if (!next) return;
  const by = kidById(ended.by);
  document.querySelector('.sheet.turn')?.remove();
  const el = document.createElement('div');
  el.className = 'sheet turn';
  el.setAttribute('role', 'dialog');
  el.style.setProperty('--kc', next.color);
  const ep = ended.nextEpisode;
  el.innerHTML = `
    <div class="tl">
      <span class="star xl">${STAR}</span>
      ${by ? `<span class="by"><span class="star xs" style="--kc:${esc(by.color)}">${STAR}</span>${esc(by.name)} picked ${esc(ended.title)}</span>` : ''}
    </div>
    <div class="tr">
      <div class="kicker">${ended.episode ? `THAT ${esc(ended.title).toUpperCase()} EPISODE IS OVER` : `${esc(ended.title).toUpperCase()} IS OVER`}</div>
      <h2>${esc(next.name)}, it’s your turn to pick!</h2>
      <p>Turns swap after every episode or movie, so everybody gets a go.</p>
      <button class="big" data-mine="1">${STAR} Pick my show</button>
      ${ep ? `<button class="big2" data-together="${esc(ep.id)}">${PLAY} Watch ${esc(ep.show)} ${esc(ep.label)} together</button>` : ''}
      <button class="link" data-who="1">Someone else is picking</button>
    </div>`;
  document.body.append(el);
  el.addEventListener('click', async (ev) => {
    const b = ev.target.closest('button');
    if (!b) return;
    if (b.dataset.mine) view = { name: 'home', tab: 'all', show: null, kid: next.id };
    if (b.dataset.who) view = { ...view, name: 'who', show: null };
    if (b.dataset.together) {
      try {
        await api('/api/play', { id: b.dataset.together, kid: null });
        wasPlaying = true;
      } catch (e) {
        return toast(e.message);
      }
    }
    el.remove();
    render();
  });
}

function art(poster, emoji = '🎬') {
  return poster ? `<img src="${esc(poster)}" alt="" loading="lazy">` : emoji;
}
function bar(p) {
  return p > 0 ? `<div class="bar"><span style="width:${Math.round(p * 100)}%"></span></div>` : '';
}

function tiles() {
  const mine = (x) => !view.kid || view.kid === 'all' || view.tab === 'everyone' || pickedBy(x, view.kid);
  const shows = lib.shows.filter(mine).map((s) => ({ kind: 'show', key: 's' + s.id, s }));
  const movies = lib.movies.filter(mine).map((m) => ({ kind: 'movie', key: 'm' + m.id, m }));
  let list = view.tab === 'shows' ? shows : view.tab === 'movies' ? movies : [...shows, ...movies];
  if (view.tab === 'all' || view.tab === 'everyone') {
    // Keep watching first, most recent first.
    const order = new Map(lib.keepWatching.map((k, i) => [(k.kind === 'show' ? 's' : 'm') + k.id, i]));
    list = [...list].sort((a, b) => (order.get(a.key) ?? 1e6) - (order.get(b.key) ?? 1e6) || 0);
  }
  const html = list
    .map((t) => {
      if (t.kind === 'show') {
        const s = t.s;
        const n = s.episodes.findIndex((e) => e.id === s.next);
        const e = s.episodes[n];
        const label = e && e.episode != null ? `Ep ${e.episode}` : `${s.episodes.length} episodes`;
        return `<button class="tile ${s.episodes.every((x) => !x.here && !x.canPlay) ? 'dim' : ''}" data-show="${esc(s.id)}"><div class="art">${art(s.poster, '📺')}${dots(s)}${s.progress > 0 ? '<span class="badge">Keep watching</span>' : ''}${bar(s.progress)}</div><div class="name">${esc(s.name)}</div><div class="meta">${esc(label)} · ${s.episodes.length} episodes</div></button>`;
      }
      const m = t.m;
      if (!m.here) {
        return `<button class="tile ${m.canPlay ? '' : 'dim'}" data-coming="${esc(m.id)}"><div class="art">${art(m.poster)}${dots(m)}<span class="badge ${m.canPlay ? '' : 'off'}">${comingLabel(m)}</span>${m.pct > 0 ? bar(m.pct) : ''}</div><div class="name">${esc(m.title)}</div><div class="meta">Movie · ${mins(m.minutes)}</div></button>`;
      }
      return `<button class="tile" data-play="${esc(m.id)}"><div class="art">${art(m.poster)}${dots(m)}${m.progress > 0 ? '<span class="badge">Keep watching</span>' : ''}${bar(m.progress)}</div><div class="name">${esc(m.title)}</div><div class="meta">Movie · ${mins(m.minutes)}${m.watched ? ' · ✓' : ''}</div></button>`;
    })
    .join('');
  return list.length ? html : '';
}

function render() {
  if (!lib) {
    main.innerHTML = '';
    return;
  }
  if (view.name === 'games') {
    header();
    netChip();
    return renderGames();
  }
  if (!kidsOn()) view.kid = null;
  else if (!view.kid || (view.kid !== 'all' && !kidById(view.kid))) view = { ...view, name: 'who', kid: null };
  header();
  netChip();
  if (view.name === 'who') return renderWho();
  if (view.name === 'show') return renderShow();

  const total = lib.shows.length + lib.movies.length;
  if (!total && !lib.dvd) {
    main.innerHTML = lib.driveMissing
      ? `<div class="empty"><div><b>The shows are asleep 💤</b>Ask a grown-up to check the shows’ USB drive is plugged in,<br>then turn the car off and on again.</div></div>`
      : `<div class="empty"><div><b>No shows yet 🚗</b>Pick shows at home on your Buddy (🚗 Road Trip).<br>They come into the car when it’s in the driveway.<br><button class="chip" data-games="1" style="margin-top:1.4rem">🎲 Play a game</button></div></div>`;
    return;
  }
  const kid = view.kid && view.kid !== 'all' ? view.kid : null;
  const chips = kid
    ? [['all', `⭐ My picks · ${myTiles(kid).length}`], ['shows', '📺 Shows'], ['movies', '🎬 Movies'], ['everyone', `Everyone’s · ${total}`]]
    : [['all', 'All'], ...(lib.shows.length ? [['shows', '📺 Shows']] : []), ...(lib.movies.length ? [['movies', '🎬 Movies']] : [])];
  const grid = tiles();
  main.innerHTML = `
    <div class="chips">
      ${chips.map(([id, label]) => `<button class="chip ${view.tab === id ? 'on' : ''}" data-tab="${id}">${label}</button>`).join('')}
      ${lib.dvd ? '<button class="chip dvd" data-dvd="1">💿 Play the DVD</button>' : ''}
      <button class="chip games" data-games="1">🎲 Games</button>
    </div>
    <div class="scroll">${grid ? `<div class="grid">${grid}</div>` : '<div class="empty small"><div>Nothing here yet. Try <b>Everyone’s</b>.</div></div>'}</div>`;
}

function renderShow() {
  const s = lib.shows.find((x) => x.id === view.show);
  if (!s) {
    view = { ...view, name: 'home' };
    return render();
  }
  const next = s.episodes.find((e) => e.id === s.next) || s.episodes[0];
  const nextLabel = next.episode != null ? `Episode ${next.episode}` : next.title;
  main.innerHTML = `
    <div class="show">
      <div class="poster"><div class="art">${art(s.poster, '📺')}</div></div>
      <div class="side">
        <button class="back" data-home="1">${BACK} ${view.kid && view.kid !== 'all' ? 'My shows' : 'All shows'}</button>
        <h2>${esc(s.name)}</h2>
        <button class="big" ${next.here ? `data-play="${esc(next.id)}"` : `data-coming="${esc(next.id)}"`}>${PLAY} ${s.progress > 0 ? 'Keep watching' : 'Play'} · ${esc(nextLabel)}</button>
        <div class="eps">
          ${s.episodes
            .map(
              (e) => `<button class="ep ${e.id === next.id ? 'next' : ''} ${!e.here && !e.canPlay ? 'dim' : ''}" ${e.here ? `data-play="${esc(e.id)}"` : `data-coming="${esc(e.id)}"`}>
                <span class="num">${e.episode ?? '•'}</span>
                <span class="t">${esc(e.title)}</span>
                <span class="m">${e.here ? mins(e.minutes) : esc(comingLabel(e))}</span>
                <span class="tick">${e.watched ? '✓' : ''}</span>
              </button>`,
            )
            .join('')}
        </div>
      </div>
    </div>`;
}

$('#switch').addEventListener('click', () => {
  view = { ...view, name: 'who', show: null };
  render();
});

main.addEventListener('click', async (ev) => {
  const b = ev.target.closest('button');
  if (!b) return;
  if (b.dataset.kid) {
    view = { name: 'home', tab: 'all', show: null, kid: b.dataset.kid };
    render();
  } else if (b.dataset.tab) {
    view = { ...view, name: 'home', tab: b.dataset.tab, show: null };
    render();
  } else if (b.dataset.show) {
    view = { ...view, name: 'show', show: b.dataset.show };
    render();
  } else if (b.dataset.home) {
    view = { ...view, name: 'home', show: null };
    render();
  } else if (b.dataset.coming) {
    comingSheet(b.dataset.coming);
  } else if (b.dataset.play) {
    try {
      await api('/api/play', { id: b.dataset.play, kid: view.kid && view.kid !== 'all' ? view.kid : null });
      wasPlaying = true;
    } catch (e) {
      toast(e.message);
    }
  } else if (b.dataset.dvd) {
    try {
      await api('/api/play-dvd', {});
      wasPlaying = true;
    } catch (e) {
      toast(e.message);
    }
  }
});

// ---------- Hold to use: the lock (3 seconds, grown-ups) and the power button (5 seconds) ----------
// A ring fills while the finger stays down; letting go early does nothing.
function holdButton(el, ms, done) {
  let timer;
  const start = () => {
    el.classList.add('holding');
    timer = setTimeout(() => {
      el.classList.remove('holding');
      done();
    }, ms);
  };
  const end = () => {
    el.classList.remove('holding');
    clearTimeout(timer);
  };
  el.addEventListener('pointerdown', start);
  ['pointerup', 'pointerleave', 'pointercancel'].forEach((t) => el.addEventListener(t, end));
}
const lock = $('#lock');
holdButton(lock, 3000, () => openAdmin());
// Restart and turn off: 5 seconds each, then a full-screen note while the Pi goes down.
function powerHold(id, path, title, text) {
  holdButton($(id), 5000, async () => {
    $('#bye-title').textContent = title;
    $('#bye-text').textContent = text;
    $('#bye').hidden = false;
    try {
      await api(path, {});
    } catch (e) {
      $('#bye').hidden = true;
      toast(e.message);
    }
  });
}
powerHold('#restart', '/api/system/reboot', 'Restarting…', 'Back in about a minute.');
powerHold('#power', '/api/system/power-off', 'Turning off…', 'Wait until the screen goes dark, then it’s safe to unplug.');

// ---------- Screen brightness: the sun button (kids can use it; no holding) ----------
// The server dims the screen itself when it can (a backlight, or an HDMI monitor over DDC/CI). When it can't,
// `dim` says how dark a layer to put over the picture; mpv's controls draw the same layer over a show.
const SUN = (size) => `<svg viewBox="0 0 24 24" style="width:${size};height:${size}" aria-hidden="true"><circle cx="12" cy="12" r="4.5"/><path d="M12 2v2.5M12 19.5V22M4.9 4.9l1.8 1.8M17.3 17.3l1.8 1.8M2 12h2.5M19.5 12H22M4.9 19.1l1.8-1.8M17.3 6.7l1.8-1.8"/></svg>`;
let bright = { level: 5, mode: 'software', dim: 0 };
function showDim() {
  $('#dimmer').style.opacity = bright.dim || 0;
}
async function loadBrightness() {
  try {
    bright = await api('/api/display');
    showDim();
  } catch {
    /* server restarting */
  }
}
async function setBrightness(level) {
  bright = { ...bright, level, dim: bright.mode === 'software' ? [0.6, 0.45, 0.3, 0.15, 0][level - 1] : 0 };
  showDim();
  try {
    bright = await api('/api/display', { level });
    showDim();
  } catch (e) {
    toast(e.message);
  }
}
function openBrightness() {
  const btn = $('#bright');
  if (document.querySelector('.bright')) return;
  const scrim = document.createElement('div');
  scrim.className = 'bright-scrim';
  const el = document.createElement('div');
  el.className = 'bright';
  el.setAttribute('role', 'dialog');
  el.setAttribute('aria-label', 'Screen brightness');
  // Under the sun button, its little arrow pointing at it.
  const r = btn.getBoundingClientRect();
  const rem = parseFloat(getComputedStyle(document.documentElement).fontSize);
  const right = Math.max(rem, window.innerWidth - r.right - 6 * rem);
  el.style.right = `${right}px`;
  el.style.setProperty('--tip', `${window.innerWidth - right - (r.left + r.width / 2) - 0.75 * rem}px`);
  const close = () => {
    scrim.remove();
    el.remove();
    btn.setAttribute('aria-expanded', 'false');
  };
  const draw = () => {
    const lv = bright.level;
    el.innerHTML = `
      <div class="bhead"><h2>Screen brightness</h2><button class="close" data-x="1" aria-label="Close">✕</button></div>
      <div class="levels">${[1, 2, 3, 4, 5]
        .map((n) => `<button class="lvl ${n === lv ? 'on' : n < lv ? 'lit' : ''}" data-lv="${n}" aria-pressed="${n === lv}" aria-label="Brightness ${n} of 5">${SUN(1.6 + n * 0.35 + 'rem')}${n}</button>`)
        .join('')}</div>
      <div class="shortcuts">
        <button data-lv="1"><svg viewBox="0 0 24 24" stroke="#a78bfa" aria-hidden="true"><path d="M19 14.5A8 8 0 1 1 9.5 5a6.5 6.5 0 0 0 9.5 9.5z"/></svg>Night drive</button>
        <button data-lv="5"><svg viewBox="0 0 24 24" stroke="#ffc83d" aria-hidden="true"><circle cx="12" cy="12" r="4"/><path d="M12 2v2M12 20v2M4.9 4.9l1.4 1.4M17.7 17.7l1.4 1.4M2 12h2M20 12h2M4.9 19.1l1.4-1.4M17.7 6.3l1.4-1.4"/></svg>Sunny day</button>
      </div>
      <div class="note">${bright.mode === 'software' ? 'This screen can only be dimmed, not made brighter. ' : ''}Also in the player: tap the show, then the sun.</div>`;
  };
  draw();
  document.body.append(scrim, el);
  btn.setAttribute('aria-expanded', 'true');
  scrim.addEventListener('click', close);
  el.addEventListener('click', async (ev) => {
    const b = ev.target.closest('button');
    if (!b) return;
    if (b.dataset.x) return close();
    if (b.dataset.lv) {
      await setBrightness(Number(b.dataset.lv));
      draw();
    }
  });
}
$('#bright').addEventListener('click', () => loadBrightness().then(openBrightness));

const gb = (n) => `${(n / 1e9).toFixed(n >= 1e10 ? 0 : 1)} GB`;
function ago(t) {
  const s = Date.now() / 1000 - t;
  if (s < 90) return 'just now';
  if (s < 5400) return `${Math.round(s / 60)} minutes ago`;
  if (s < 129600) return `${Math.round(s / 3600)} hours ago`;
  return `${Math.round(s / 86400)} days ago`;
}

function netText(a) {
  const n = a.net || {};
  if (n.where === 'home') return `On home Wi-Fi${n.ssid ? ` (${esc(n.ssid)})` : ''}${n.reachable ? '' : ', but ReelForge isn’t answering'}.`;
  if (n.where === 'away') return `On ${esc(n.ssid)}, a phone hotspot${n.reachable ? '' : ' (no internet right now)'}.`;
  return 'No Wi-Fi. Shows on the player still play.';
}

function hpSummary(au) {
  if (!au) return '';
  if (!au.soundServer) return 'The sound system isn’t answering.';
  const found = au.transmitters.filter((t) => t.found).length;
  const all = au.transmitters.length;
  return `${found} of ${all} transmitters plugged in${au.combined ? '' : ', and the “all headphones” output is missing'}.`;
}

async function openAdmin() {
  let a;
  let ga = null; // car games
  try {
    a = await api('/api/admin');
    ga = await api('/api/admin/games').catch(() => null);
  } catch (e) {
    return toast(e.message);
  }
  const el = document.createElement('div');
  el.className = 'sheet';
  el.setAttribute('role', 'dialog');
  document.body.append(el);
  let poll;
  const close = () => {
    clearInterval(poll);
    el.remove();
    load();
  };
  const draw = () => {
    const s = a.settings;
    const last = a.lastSync;
    const lastText = !last
      ? 'Hasn’t synced yet.'
      : last.ok === false && last.error
        ? `Last try ${ago(last.at)}: ${esc(last.error)}`
        : `Last sync ${ago(last.at)}: ${last.downloaded.length} new, ${last.deleted.length} removed${last.failed.length ? `, ${last.failed.length} failed` : ''}${last.pendingOnServer ? `, ${last.pendingOnServer} still getting ready in ReelForge` : ''}.`;
    const used = a.totalBytes - a.freeBytes;
    el.innerHTML = `
      <div class="head"><h2>Grown-ups</h2><button class="close" data-x="1" aria-label="Close">✕</button></div>
      <div class="cards">
        <div class="box">
          <h3>🎧 Headphones</h3>
          <div>${hpSummary(a.audio)}</div>
          <div class="muted">${earlyText(-s.audioDelayMs)} for lip sync.</div>
          <div class="row"><button class="btn" data-hp="home">Set up headphones</button><button class="btn2" data-hp="lipsync">Lip-sync check</button></div>
        </div>
        <div class="box">
          <h3>🎚️ Sound mixer</h3>
          <div>${mixSummary(s, a.audio)}</div>
          <div class="muted">Extra gain for quiet shows and quiet headphones, up to +30 dB.</div>
          <div class="row"><button class="btn" data-mixer="1">Open the mixer</button></div>
        </div>
        <div class="box">
          <h3>🔊 Loudest allowed</h3>
          <div class="muted">The most the headphones get, whatever the kids pick on screen.</div>
          <div class="row"><button class="step" data-vol="-5">−</button><span class="val">${s.maxVolume}%</span><button class="step" data-vol="5">+</button></div>
        </div>
        <div class="box">
          <h3>🚗 Shows from ReelForge</h3>
          <div>${a.shows} ${a.shows === 1 ? "video" : "videos"} on the player (${gb(a.usedBytes)}).</div>
          <div class="muted">${lastText}</div>
          <div class="row"><button class="btn" data-sync="1" ${a.syncing ? 'disabled' : ''}>${a.syncing ? 'Syncing…' : 'Sync now'}</button><button class="btn2" data-turns="1" aria-pressed="${s.turns}">Take turns: ${s.turns ? 'On' : 'Off'}</button></div>
        </div>
        <div class="box">
          <h3>📶 Wi-Fi</h3>
          <div>${netText(a)}</div>
          <div class="muted">${a.settings.phoneData === 'never' ? 'Phone data: never used.' : `Phone data today: ${gb(a.phoneBytesToday)} of ${a.settings.dataLimitGb} GB.`}</div>
          <div class="row"><button class="btn" data-wifi="1">Wi-Fi settings</button>${
            a.settings.phoneData === 'ask'
              ? a.settings.phoneDataOkUntil * 1000 > Date.now()
                ? '<button class="btn2" data-allow="0">Stop using phone data</button>'
                : '<button class="btn2" data-allow="1">Allow phone data for this trip</button>'
              : ''
          }</div>
        </div>
        <div class="box">
          <h3>💾 Storage</h3>
          <div class="meter"><span style="width:${Math.round((used / a.totalBytes) * 100)}%"></span></div>
          <div class="muted">${gb(a.freeBytes)} free of ${gb(a.totalBytes)}. Player “${esc(a.name)}”, version ${esc(a.version)}.</div>
        </div>
        ${gamesBox(ga)}
      </div>`;
  };
  draw();
  const refresh = async () => {
    try {
      a = await api('/api/admin');
      ga = await api('/api/admin/games').catch(() => ga);
      draw();
    } catch {
      /* keep what's shown */
    }
  };
  poll = setInterval(refresh, 3000);
  el.addEventListener('click', async (ev) => {
    const b = ev.target.closest('button');
    if (!b) return;
    try {
      if (b.dataset.x) return close();
      if (b.dataset.hp) return openHeadphones(b.dataset.hp);
      if (b.dataset.mixer) return openMixer(refresh);
      if (b.dataset.wifi) return openWifi();
      if (b.dataset.pair) return openPair(refresh);
      if (b.dataset.unpair) {
        if (!b.dataset.sure) {
          b.dataset.sure = '1';
          b.textContent = 'Tap again to disconnect';
          return;
        }
        await api('/api/admin/games/unpair', {});
        ga = await api('/api/admin/games');
      }
      if (b.dataset.allow) a.settings = await api('/api/admin/settings', { allowPhoneData: b.dataset.allow === '1' });
      if (b.dataset.turns) a.settings = await api('/api/admin/settings', { turns: !a.settings.turns });
      if (b.dataset.vol) a.settings = await api('/api/admin/settings', { maxVolume: a.settings.maxVolume + Number(b.dataset.vol) });
      if (b.dataset.sync) {
        await api('/api/admin/sync', {});
        a.syncing = true;
      }
      draw();
    } catch (e) {
      toast(e.message);
    }
  });
}

// ---------- Keep up to date: back from a show, new downloads, a DVD going in ----------
setInterval(async () => {
  try {
    const st = await api('/api/status');
    const t = st.turn;
    if (lib && t && t.enabled && t.ended && seenTurn !== null && t.ended.seq > seenTurn) {
      seenTurn = t.ended.seq;
      await load();
      showTurn(t.ended);
    } else if (wasPlaying && !st.playing) load();
    wasPlaying = st.playing;
  } catch {
    /* server restarting */
  }
}, 2000);
setInterval(() => {
  if (!wasPlaying) load();
}, 30000);
document.addEventListener('contextmenu', (e) => e.preventDefault());
load();

// ---------- Drag to scroll ----------
// Many portable touchscreens tell the Pi they're a mouse, so a finger dragging a list is a mouse drag and nothing
// scrolls (the episodes of a long season were stuck). For a mouse-like pointer we scroll the list ourselves, with a
// little glide after letting go. A drag is never a tap, so scrolling can't start a show. Real touch scrolls natively.
(() => {
  const LISTS = '.scroll, .eps, .hp-try, .sheet, .wf-list, .wf-scan';
  const START = 10; // px before a press becomes a drag
  let drag = null;
  let dragged = false;
  let gliding = 0;

  document.addEventListener('pointerdown', (e) => {
    dragged = false;
    cancelAnimationFrame(gliding);
    if (e.pointerType === 'touch') return;
    const el = e.target.closest(LISTS);
    if (!el || el.scrollHeight <= el.clientHeight + 1) return;
    drag = { el, id: e.pointerId, y: e.clientY, top: el.scrollTop, lastY: e.clientY, lastT: performance.now(), v: 0 };
  }, true);

  document.addEventListener('pointermove', (e) => {
    if (!drag || e.pointerId !== drag.id) return;
    const dy = e.clientY - drag.y;
    if (!dragged && Math.abs(dy) < START) return;
    dragged = true;
    drag.el.scrollTop = drag.top - dy;
    const now = performance.now();
    drag.v = (drag.lastY - e.clientY) / Math.max(1, now - drag.lastT); // px per ms
    drag.lastY = e.clientY;
    drag.lastT = now;
  }, true);

  const end = (e) => {
    if (!drag || e.pointerId !== drag.id) return;
    const { el, lastT } = drag;
    let v = performance.now() - lastT > 100 ? 0 : drag.v * 16; // px per frame; a held finger doesn't glide
    drag = null;
    if (!dragged || Math.abs(v) < 1) return;
    const step = () => {
      el.scrollTop += v;
      v *= 0.94;
      if (Math.abs(v) > 0.5) gliding = requestAnimationFrame(step);
    };
    gliding = requestAnimationFrame(step);
  };
  document.addEventListener('pointerup', end, true);
  document.addEventListener('pointercancel', end, true);

  // The click a drag ends with isn't a tap on whatever was under the finger.
  document.addEventListener('click', (e) => {
    if (!dragged) return;
    dragged = false;
    e.preventDefault();
    e.stopPropagation();
  }, true);
})();
