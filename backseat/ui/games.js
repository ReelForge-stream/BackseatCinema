// Back Seat Games: the Games tab, who's playing, "Keep playing?", and Grown-ups → Car games.
// Loaded after app.js and shares its helpers (api, toast, esc, view, lib, render, main, STAR, PLAY).
'use strict';

let games = null; // GET /api/games
const DICE = '<svg viewBox="0 0 24 24" aria-hidden="true"><rect x="3.5" y="3.5" width="17" height="17" rx="4"/><circle cx="8.5" cy="8.5" r="1.4"/><circle cx="15.5" cy="15.5" r="1.4"/><circle cx="12" cy="12" r="1.4"/></svg>';
const playersText = (g) => (g.minPlayers === g.maxPlayers ? `${g.minPlayers} players` : `${g.minPlayers}–${g.maxPlayers} players`);

async function loadGames() {
  try {
    games = await api('/api/games');
  } catch {
    games = games || { games: [], players: [], unfinished: [], waiting: 0 };
  }
  return games;
}

function gameIcon(g) {
  return g.icon ? `<img src="${esc(g.icon)}" alt="">` : DICE;
}

function renderGames() {
  if (!games) {
    main.innerHTML = '';
    loadGames().then(() => view.name === 'games' && render());
    return;
  }
  const back = kidsOn() ? `<button class="chip" data-gback="1">${BACK} Shows</button>` : `<button class="chip" data-gback="1">📺 Shows</button>`;
  const keep = games.unfinished
    .map((m) => `<div class="g-keep" style="--gc:${esc(m.color)}">
        <span class="g-ic">${gameIcon(m)}</span>
        <span class="g-kt"><b>${esc(m.gameName)}</b><span>${esc(m.turn || `${m.moves} moves in`)} · ${m.seats.map((s) => esc(s.name)).join(', ')}</span></span>
        <button class="btn" data-resume="${esc(m.url)}">${PLAY} Keep playing</button>
      </div>`)
    .join('');
  const tiles = games.games
    .map((g) => `<button class="g-tile" data-game="${esc(g.id)}" style="--gc:${esc(g.color)}">
        <span class="g-ic">${gameIcon(g)}</span>
        <span class="g-name">${esc(g.name)}</span>
        <span class="g-meta">${playersText(g)}${g.minutes ? ` · ${g.minutes} min` : ''}</span>
        ${g.blurb ? `<span class="g-blurb">${esc(g.blurb)}</span>` : ''}
      </button>`)
    .join('');
  const empty = games.paired
    ? '<div class="empty small"><div><b>Games are on the way 🎲</b>They come from the game site next time the car is home.</div></div>'
    : '<div class="empty small"><div><b>No games yet 🎲</b>A grown-up connects the car to your family’s game site:<br>Grown-ups → Car games. Then the games come when the car is home.</div></div>';
  main.innerHTML = `
    <div class="chips">${back}<button class="chip on">🎲 Games</button></div>
    <div class="scroll">
      ${keep ? `<div class="kicker g-kick">KEEP PLAYING</div><div class="g-keeps">${keep}</div>` : ''}
      ${tiles ? `${keep ? '<div class="kicker g-kick">NEW GAME</div>' : ''}<div class="g-grid">${tiles}</div>` : empty}
    </div>`;
}

// ---------- who's playing ----------
function seatSheet(g) {
  const st = { order: [], bots: games.players.length < g.minPlayers ? g.minPlayers - games.players.length : 0, level: 'normal' };
  if (view.kid && view.kid !== 'all' && games.players.some((p) => p.id === view.kid)) st.order.push(view.kid);
  const el = document.createElement('div');
  el.className = 'sheet g-seats';
  el.setAttribute('role', 'dialog');
  document.body.append(el);
  const draw = () => {
    const n = st.order.length + (g.bots ? st.bots : 0);
    const ok = st.order.length >= 1 && n >= g.minPlayers && n <= g.maxPlayers;
    const why = !st.order.length ? 'Tap who’s playing.' : n < g.minPlayers ? `${g.name} needs ${g.minPlayers} players. Add a robot?` : n > g.maxPlayers ? `${g.name} is for up to ${g.maxPlayers}.` : `${n} players. The first one tapped goes first.`;
    el.innerHTML = `
      <div class="head"><h2>${esc(g.name)}: who’s playing?</h2><button class="close" data-x="1" aria-label="Close">✕</button></div>
      <div class="g-people">${games.players
        .map((p) => {
          const i = st.order.indexOf(p.id);
          return `<button class="g-person ${i >= 0 ? 'on' : ''}" data-p="${esc(p.id)}" style="--kc:${esc(p.color)}">
            <span class="star">${STAR}</span><span class="kn">${esc(p.name)}</span>${i >= 0 ? `<span class="g-num">${i + 1}</span>` : ''}</button>`;
        })
        .join('') || '<div class="muted">No kids on the player yet. Robots can still play.</div>'}</div>
      ${g.bots ? `<div class="g-bots">
        <span>🤖 Robots</span>
        <button class="step" data-bot="-1" aria-label="One robot fewer">−</button><span class="val">${st.bots}</span><button class="step" data-bot="1" aria-label="One more robot">+</button>
        ${['easy', 'normal', 'hard'].map((l) => `<button class="chip ${st.level === l ? 'on' : ''}" data-level="${l}">${l[0].toUpperCase() + l.slice(1)}</button>`).join('')}
      </div>` : ''}
      <div class="g-go"><span class="muted">${esc(why)}</span><button class="big" data-start="1" ${ok ? '' : 'disabled'}>${PLAY} Start ${esc(g.name)}</button></div>`;
  };
  draw();
  el.addEventListener('click', async (ev) => {
    const b = ev.target.closest('button');
    if (!b || b.disabled) return;
    if (b.dataset.x) return el.remove();
    if (b.dataset.p) {
      const i = st.order.indexOf(b.dataset.p);
      if (i >= 0) st.order.splice(i, 1);
      else st.order.push(b.dataset.p);
    }
    if (b.dataset.bot) st.bots = Math.max(0, Math.min(g.maxPlayers - 1, st.bots + Number(b.dataset.bot)));
    if (b.dataset.level) st.level = b.dataset.level;
    if (b.dataset.start) {
      const seats = [...st.order.map((kid) => ({ kid })), ...Array.from({ length: st.bots }, (_, i) => ({ bot: true, level: st.level, name: ['Robo', 'Beep', 'Bolt', 'Sprocket', 'Gizmo'][i] }))];
      try {
        b.disabled = true;
        const m = await api('/api/games/new', { game: g.id, seats, options: {} });
        location.href = m.url;
      } catch (e) {
        toast(e.message);
        b.disabled = false;
      }
      return;
    }
    draw();
  });
}

// ---------- after the car turns on: keep playing? ----------
function showGameResume(m) {
  const el = document.createElement('div');
  el.className = 'sheet resume';
  el.setAttribute('role', 'dialog');
  el.innerHTML = `
    <div class="kicker">WELCOME BACK</div>
    <h2>Keep playing ${esc(m.gameName)}?</h2>
    <p>${esc(m.turn || '')}${m.turn ? ' · ' : ''}${m.seats.map((s) => esc(s.name)).join(', ')}</p>
    <button class="big" data-go="1">${PLAY} Keep playing</button>
    <button class="big2" data-no="1">Not now</button>`;
  document.body.append(el);
  el.addEventListener('click', (ev) => {
    const b = ev.target.closest('button');
    if (!b) return;
    el.remove();
    if (b.dataset.go) location.href = m.url;
  });
}

main.addEventListener('click', (ev) => {
  const b = ev.target.closest('button');
  if (!b) return;
  if (b.dataset.games) {
    view = { ...view, name: 'games', show: null };
    loadGames().then(render);
  } else if (b.dataset.gback) {
    view = { ...view, name: kidsOn() && !view.kid ? 'who' : 'home', tab: 'all' };
    render();
  } else if (b.dataset.game) {
    const g = games && games.games.find((x) => x.id === b.dataset.game);
    if (g) seatSheet(g);
  } else if (b.dataset.resume) {
    location.href = b.dataset.resume;
  }
});

// ---------- Grown-ups → Car games ----------
function gamesBox(a) {
  if (!a) return '';
  const last = a.lastSync;
  const lastText = !last ? '' : last.ok ? `Last sync ${ago(last.at)}: ${last.sent} sent${last.downloaded.length ? `, ${last.downloaded.length} games updated` : ''}.` : `Last try ${ago(last.at)}: ${esc(last.error)}`;
  const failed = a.waiting.filter((w) => w.error);
  return `<div class="box">
    <h3>🎲 Car games</h3>
    <div>${a.paired ? `Connected to ${esc(a.family || 'your family')}’s game site. ${a.games} ${a.games === 1 ? 'game' : 'games'} in the car.` : 'Not connected to a game site yet.'}</div>
    <div class="muted">${a.waiting.length ? `${a.waiting.length} finished ${a.waiting.length === 1 ? 'game' : 'games'} waiting for internet.` : a.paired ? 'Every finished game has been sent.' : 'Kids get XP and badges for car games once the car is connected.'} ${lastText}</div>
    ${failed.length ? `<div class="muted">The site didn’t take ${failed.length}: ${esc(failed[0].error)}</div>` : ''}
    <div class="row">${a.paired ? '<button class="btn2" data-unpair="1">Disconnect</button>' : '<button class="btn" data-pair="1">Connect to the game site</button>'}</div>
  </div>`;
}

function openPair(after) {
  const st = { url: '', code: '', field: 'code', keys: 'abc', busy: false };
  const el = document.createElement('div');
  el.className = 'sheet g-pair';
  el.setAttribute('role', 'dialog');
  document.body.append(el);
  api('/api/admin/games').then((a) => { st.url = a.url || ''; if (!st.url) st.field = 'url'; draw(); }).catch(() => {});
  const keyboard = () => {
    const sets = st.field === 'code' ? ['1234567890', 'QWERTYUIOP', 'ASDFGHJKL', 'ZXCVBNM'] : st.keys === 'abc' ? ['1234567890', 'qwertyuiop', 'asdfghjkl', 'zxcvbnm'] : ['1234567890', '-_./:', '', ''];
    return `<div class="kb">${sets
      .map((r, i) => {
        const keys = [...r].map((c) => `<button class="key" data-k="${esc(c)}">${esc(c)}</button>`);
        if (i === 3) {
          if (st.field === 'url') keys.unshift(`<button class="key wide" data-keys="1">${st.keys === 'abc' ? '.?123' : 'abc'}</button>`);
          keys.push('<button class="key wide" data-bk="1" aria-label="Delete">⌫</button>');
        }
        return keys.length ? `<div class="krow">${keys.join('')}</div>` : '';
      })
      .join('')}</div>`;
  };
  const draw = () => {
    el.innerHTML = `
      <div class="head"><h2>Connect to the game site</h2><button class="close" data-x="1" aria-label="Close">✕</button></div>
      <p class="muted">On the game site, open <b>Family</b> → <b>Car screens</b> → <b>Add a car</b>. Type the code it shows. It works for 10 minutes.</p>
      <div class="g-fields">
        <button class="g-field ${st.field === 'url' ? 'on' : ''}" data-field="url"><span>Game site</span><b>${esc(st.url) || '<i>games.example.com</i>'}</b></button>
        <button class="g-field ${st.field === 'code' ? 'on' : ''}" data-field="code"><span>Code</span><b class="code">${esc(st.code) || '<i>ABC123</i>'}</b></button>
      </div>
      ${keyboard()}
      <div class="hp-nav"><button class="btn2" data-x="1">Cancel</button><button class="btn go" data-go="1" ${st.busy || !st.url || st.code.length < 6 ? 'disabled' : ''}>${st.busy ? 'Connecting…' : 'Connect'}</button></div>`;
  };
  draw();
  el.addEventListener('click', async (ev) => {
    const b = ev.target.closest('button');
    if (!b || b.disabled) return;
    if (b.dataset.x) return el.remove();
    if (b.dataset.field) st.field = b.dataset.field;
    if (b.dataset.keys) st.keys = st.keys === 'abc' ? 'sym' : 'abc';
    if (b.dataset.k) {
      if (st.field === 'code') st.code = (st.code + b.dataset.k).slice(0, 8);
      else st.url = (st.url + b.dataset.k).slice(0, 120);
    }
    if (b.dataset.bk) {
      if (st.field === 'code') st.code = st.code.slice(0, -1);
      else st.url = st.url.slice(0, -1);
    }
    if (b.dataset.go) {
      st.busy = true;
      draw();
      try {
        const r = await api('/api/admin/games/pair', { url: st.url, code: st.code });
        toast(`Connected to ${r.family || 'the game site'}. Games are coming down now.`);
        el.remove();
        if (after) after();
        return;
      } catch (e) {
        toast(e.message);
      }
      st.busy = false;
    }
    draw();
  });
}
