// Back Seat Games: what a car game's page uses to talk to the player (docs/CAR_GAMES.md).
//
//   const g = await BackseatGames.start();      // { matchId, seats, options, state, ... }; state is null for a new game
//   BackseatGames.save(state, "Milo's turn");   // after every move (turning the car off loses nothing)
//   await BackseatGames.cover(seat, note);      // "It's Milo's turn!" until Milo taps (skipped for bots and solo games)
//   await BackseatGames.finish({ places: [2, 1, 3], stats: [...], endReason: "Milo got home first" });
//   BackseatGames.menu();                       // the corner button: keep playing, save for later, end the game
//   BackseatGames.exit();                       // back to the Games tab
//
// Opened without ?match= (a developer's browser), it plays locally: two players and a robot, saved in localStorage.
(function () {
  'use strict';
  const STAR = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M12 2.5l2.9 6 6.6.8-4.9 4.5 1.3 6.5L12 17l-5.9 3.3 1.3-6.5L2.5 9.3l6.6-.8z"/></svg>';
  const esc = (s) => String(s ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' })[c]);
  const params = new URLSearchParams(location.search);
  const matchId = params.get('match');
  const local = !matchId;
  let match = null;
  let lastCovered = null;
  let saving = Promise.resolve();
  let pendingSave = null;

  const css = `
@font-face { font-family: Fredoka; src: url(/ui/fonts/fredoka-latin-600-normal.woff2) format('woff2'); font-weight: 600; }
@font-face { font-family: Fredoka; src: url(/ui/fonts/fredoka-latin-700-normal.woff2) format('woff2'); font-weight: 700; }
@font-face { font-family: Nunito; src: url(/ui/fonts/nunito-latin-700-normal.woff2) format('woff2'); font-weight: 700; }
@font-face { font-family: Nunito; src: url(/ui/fonts/nunito-latin-800-normal.woff2) format('woff2'); font-weight: 800; }
:root { --bg: #14163a; --card: #1f2257; --card2: #2a2e6e; --line: #3a3f8f; --ink: #fff; --ink2: #c9ccf2; --sun: #ffc83d; --mint: #3ddc97; --sky: #4cc2ff; --coral: #ff7a59; }
html, body { margin: 0; height: 100%; background: var(--bg); color: var(--ink); font-family: Nunito, system-ui, sans-serif; font-weight: 700; overflow: hidden; user-select: none; -webkit-user-select: none; }
button { font: inherit; color: inherit; border: 0; cursor: pointer; touch-action: manipulation; }
h1, h2, h3, .bsg-f { font-family: Fredoka, Nunito, sans-serif; font-weight: 700; margin: 0; }
.bsg-btn { height: 4.6rem; padding: 0 2.2rem; border-radius: 2.3rem; background: var(--sun); color: var(--bg); font-family: Fredoka, sans-serif; font-weight: 700; font-size: 1.7rem; }
.bsg-btn:disabled { opacity: .45; }
.bsg-btn2 { height: 4.2rem; padding: 0 1.8rem; border-radius: 2.1rem; background: var(--card2); font-family: Fredoka, sans-serif; font-weight: 600; font-size: 1.4rem; }
.bsg-home { position: fixed; top: 1rem; left: 1rem; width: 3.6rem; height: 3.6rem; border-radius: 50%; background: var(--card); display: grid; place-items: center; z-index: 40; }
.bsg-home svg { width: 1.7rem; height: 1.7rem; fill: none; stroke: var(--ink2); stroke-width: 2.4; stroke-linecap: round; stroke-linejoin: round; }
.bsg-layer { position: fixed; inset: 0; z-index: 50; display: flex; flex-direction: column; align-items: center; justify-content: center; gap: 1.3rem; text-align: center; padding: 2rem; }
.bsg-cover { color: var(--bg); }
.bsg-cover .star svg { width: 9rem; height: 9rem; fill: #fff; stroke: var(--bg); stroke-width: 1.2; }
.bsg-cover h2 { font-size: 4.4rem; }
.bsg-cover p { margin: 0; font-size: 1.6rem; max-width: 46rem; }
.bsg-cover button { height: 5.4rem; padding: 0 3.4rem; border-radius: 2.7rem; background: var(--bg); color: #fff; font-family: Fredoka, sans-serif; font-weight: 700; font-size: 2rem; margin-top: .6rem; }
.bsg-dim { background: rgba(11, 13, 38, .95); }
.bsg-dim h2 { font-size: 3rem; }
.bsg-dim p { margin: 0; color: var(--ink2); font-size: 1.4rem; max-width: 44rem; }
.bsg-row { display: flex; gap: 1rem; flex-wrap: wrap; justify-content: center; }
.bsg-podium { display: flex; gap: 1rem; flex-wrap: wrap; justify-content: center; }
.bsg-podium div { min-width: 10rem; padding: 1rem 1.4rem; border-radius: 1.2rem; background: var(--card); font-size: 1.3rem; }
.bsg-podium b { display: block; font-family: Fredoka, sans-serif; font-size: 1.8rem; }
.bsg-end .star svg { width: 8rem; height: 8rem; }
.bsg-toast { position: fixed; left: 50%; bottom: 1.5rem; transform: translateX(-50%); background: var(--coral); color: var(--bg); padding: .8rem 1.4rem; border-radius: 1.2rem; z-index: 60; font-size: 1.2rem; }
`;
  function addStyle() {
    if (document.getElementById('bsg-style')) return;
    const st = document.createElement('style');
    st.id = 'bsg-style';
    st.textContent = css;
    document.head.prepend(st);
    document.addEventListener('contextmenu', (e) => e.preventDefault());
  }

  async function api(path, body) {
    const r = await fetch(path, body === undefined ? {} : { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });
    const data = await r.json().catch(() => ({}));
    if (!r.ok) throw new Error(data.error || 'Something went wrong');
    return data;
  }

  function toast(msg) {
    const t = document.createElement('div');
    t.className = 'bsg-toast';
    t.textContent = msg;
    host().append(t);
    setTimeout(() => t.remove(), 4000);
  }

  // The SDK's own layers live in their own box beside <body>, not inside it: games redraw document.body.innerHTML
  // on every move, which would wipe the menu button and any open layer.
  function host() {
    let h = document.getElementById('bsg-host');
    if (!h) { h = document.createElement('div'); h.id = 'bsg-host'; document.documentElement.append(h); }
    return h;
  }
  function layer(cls, html) {
    const el = document.createElement('div');
    el.className = `bsg-layer ${cls}`;
    el.setAttribute('role', 'dialog');
    el.innerHTML = html;
    host().append(el);
    return el;
  }

  const LOCAL_KEY = 'bsg-local-' + location.pathname;
  function localMatch() {
    const saved = (() => { try { return JSON.parse(localStorage.getItem(LOCAL_KEY)); } catch { return null; } })();
    if (saved && !params.has('new')) return saved;
    const names = (params.get('players') || 'Milo,Ava').split(',').map((s) => s.trim()).filter(Boolean);
    const colors = ['#4cc2ff', '#ff8fc7', '#3ddc97', '#ffc83d', '#c3a6ff', '#ffab6b'];
    const seats = names.map((name, i) => ({ seat: i, bot: false, kid: `k${i}`, name, color: colors[i % colors.length] }));
    const bots = Number(params.get('bots') ?? 1);
    for (let i = 0; i < bots; i++) seats.push({ seat: seats.length, bot: true, level: 'normal', name: `Robot ${i + 1}`, color: '#9aa0d6' });
    return { matchId: 'local', game: 'local', seats, options: {}, state: null, startedAt: Date.now() / 1000, moves: 0, local: true };
  }

  const BackseatGames = {
    local,
    /** The game to play: seats ({seat, name, color, bot, level, kid}), options, and the saved state (null when new). */
    async start() {
      addStyle();
      if (local) {
        match = localMatch();
      } else {
        try {
          match = await api(`/api/games/match/${encodeURIComponent(matchId)}`);
        } catch (e) {
          layer('bsg-dim', `<h2>That game isn’t here any more</h2><p>${esc(e.message)}</p><button class="bsg-btn" data-x>Back to games</button>`)
            .addEventListener('click', () => BackseatGames.exit());
          throw e;
        }
      }
      if (!document.querySelector('.bsg-home')) {
        const b = document.createElement('button');
        b.className = 'bsg-home';
        b.setAttribute('aria-label', 'Menu');
        b.innerHTML = '<svg viewBox="0 0 24 24"><path d="M4 7h16M4 12h16M4 17h16"/></svg>';
        b.addEventListener('click', () => BackseatGames.menu());
        host().append(b);
      }
      return match;
    },

    /** Saves after a move. Saves go one at a time, and only the newest waiting one is sent. */
    save(state, turn) {
      if (!match) return Promise.resolve();
      match.state = state;
      if (local) {
        localStorage.setItem(LOCAL_KEY, JSON.stringify(match));
        return Promise.resolve();
      }
      const first = !pendingSave;
      pendingSave = { state, turn: turn || null };
      if (!first) return saving;
      saving = saving.then(async () => {
        const body = pendingSave;
        pendingSave = null;
        try {
          await api(`/api/games/match/${encodeURIComponent(match.matchId)}/save`, body);
        } catch (e) {
          toast(`Couldn’t save: ${e.message}`);
        }
      });
      return saving;
    },

    /** "It's Milo's turn!" in Milo's colour until Milo taps. Skipped for robots, when only one kid plays, and when the
     * same kid just had the screen. note: one line under it ("Ava drew a purple card."). */
    cover(seat, note, { force = false } = {}) {
      const s = typeof seat === 'number' ? match.seats[seat] : seat;
      const humans = match.seats.filter((x) => !x.bot).length;
      if (!s || s.bot || (!force && (humans < 2 || lastCovered === s.seat))) {
        if (s && !s.bot) lastCovered = s.seat;
        return Promise.resolve();
      }
      lastCovered = s.seat;
      return new Promise((resolve) => {
        const el = layer('bsg-cover', `<span class="star">${STAR}</span><h2>It’s ${esc(s.name)}’s turn!</h2>
          <p>${esc(note || `Pass the screen to ${s.name}. Only ${s.name} taps the button.`)}</p>
          <button data-go>I’m ${esc(s.name)} · start my turn</button>`);
        el.style.background = s.color;
        el.querySelector('[data-go]').addEventListener('click', () => { el.remove(); resolve(); });
      });
    },

    /** Forget who had the screen, so the next cover() shows even for the same kid (after a robot's turn, say). */
    resetCover() { lastCovered = null; },

    /** The game is over. places: 1 for the winner, one number per seat (ties share). Shows the result card. */
    async finish({ places, stats, endReason, rounds, title } = {}) {
      await saving;
      let sent = null;
      if (!local) {
        try {
          sent = await api(`/api/games/match/${encodeURIComponent(match.matchId)}/finish`, { places, stats, endReason, rounds });
        } catch (e) {
          toast(`Couldn’t save the result: ${e.message}`);
        }
      } else {
        localStorage.removeItem(LOCAL_KEY);
        console.log('[car game] finished', { places, stats, endReason, rounds });
      }
      const order = match.seats.map((s, i) => ({ ...s, place: places[i] })).sort((a, b) => a.place - b.place);
      const winners = order.filter((s) => s.place === 1);
      const head = title || (winners.length > 1 ? `${winners.map((w) => w.name).join(' and ')} win!` : `${winners[0].name} wins!`);
      const el = layer('bsg-dim bsg-end', `<span class="star">${STAR}</span><h2>${esc(head)}</h2>
        ${endReason ? `<p>${esc(endReason)}</p>` : ''}
        <div class="bsg-podium">${order.map((s) => `<div style="border-bottom:.35rem solid ${esc(s.color)}"><b>${s.place}${['st', 'nd', 'rd'][s.place - 1] || 'th'}</b>${esc(s.name)}</div>`).join('')}</div>
        <p>Saved in the car. It goes to the game site next time the car has internet.</p>
        <div class="bsg-row"><button class="bsg-btn" data-again>Play again</button><button class="bsg-btn2" data-x>Back to games</button></div>`);
      el.querySelector('.star svg').style.fill = winners[0].color;
      el.addEventListener('click', async (ev) => {
        const b = ev.target.closest('button');
        if (!b) return;
        if ('x' in b.dataset) return BackseatGames.exit();
        if (local) return location.reload();
        try {
          const seats = match.seats.map((s) => (s.bot ? { bot: true, level: s.level, name: s.name } : { kid: s.kid }));
          const m = await api('/api/games/new', { game: match.game, seats, options: match.options });
          location.href = m.url;
        } catch (e) {
          toast(e.message);
        }
      });
      return sent;
    },

    /** The corner menu: keep playing, save for later (back to the Games tab), or end it (nothing is sent). */
    menu() {
      if (document.querySelector('.bsg-menu')) return;
      const el = layer('bsg-dim bsg-menu', `<h2>Take a break?</h2><p>The game is saved after every move. You can come back to it from the Games tab.</p>
        <div class="bsg-row"><button class="bsg-btn" data-stay>Keep playing</button><button class="bsg-btn2" data-later>Save it for later</button></div>
        <button class="bsg-btn2" data-end style="background:transparent;color:var(--coral)">End this game</button>`);
      el.addEventListener('click', async (ev) => {
        const b = ev.target.closest('button');
        if (!b) return;
        if ('stay' in b.dataset) return el.remove();
        if ('later' in b.dataset) {
          await saving;
          return BackseatGames.exit();
        }
        if ('end' in b.dataset) {
          if ('sure' in b.dataset) {
            await saving;
            if (local) localStorage.removeItem(LOCAL_KEY);
            else await api(`/api/games/match/${encodeURIComponent(match.matchId)}/quit`, {}).catch(() => {});
            return BackseatGames.exit();
          }
          b.dataset.sure = '';
          b.textContent = 'Tap again to end it (it won’t count)';
        }
      });
    },

    exit() {
      if (local) return location.reload();
      location.href = '/?view=games';
    },

    /** A robot's pause, so the kids can see what it does. */
    wait(ms) { return new Promise((r) => setTimeout(r, ms)); },
    toast,
    esc,
  };
  window.BackseatGames = BackseatGames;
})();
