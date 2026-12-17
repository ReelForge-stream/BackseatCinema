// Back Seat Cinema: Wi-Fi and phone data (from Grown-ups). Uses api, toast and esc from app.js, HP_ICON from headphones.js.
'use strict';

const WF_ICON = {
  wifi: '<svg class="ln" viewBox="0 0 24 24" aria-hidden="true"><path d="M2 8.5a15 15 0 0 1 20 0"/><path d="M5 12a10 10 0 0 1 14 0"/><path d="M8.5 15.5a5 5 0 0 1 7 0"/><circle cx="12" cy="19" r="1.2"/></svg>',
  phone: '<svg class="ln" viewBox="0 0 24 24" aria-hidden="true"><rect x="6" y="2.5" width="12" height="19" rx="2.5"/><path d="M10.5 18.5h3"/></svg>',
  plus: '<svg class="ln" viewBox="0 0 24 24" aria-hidden="true"><path d="M12 5v14M5 12h14"/></svg>',
  lock: '<svg class="ln" viewBox="0 0 24 24" aria-hidden="true"><rect x="5" y="11" width="14" height="10" rx="2"/><path d="M8 11V8a4 4 0 0 1 8 0v3"/></svg>',
};
const GB = 1024 ** 3;
const gbText = (b) => `${(b / GB).toFixed(b >= 10 * GB ? 0 : 1)} GB`;

function bars(signal) {
  const on = (min) => (signal >= min ? 'currentColor' : 'var(--line)');
  return `<svg class="ln wf-bars" viewBox="0 0 24 24" aria-hidden="true"><path d="M2 8.5a15 15 0 0 1 20 0" style="stroke:${on(70)}"/><path d="M5 12a10 10 0 0 1 14 0" style="stroke:${on(40)}"/><path d="M8.5 15.5a5 5 0 0 1 7 0"/><circle cx="12" cy="19" r="1.2"/></svg>`;
}

async function openWifi() {
  const el = document.createElement('div');
  el.className = 'sheet hp wf';
  el.setAttribute('role', 'dialog');
  el.setAttribute('aria-label', 'Wi-Fi and phone data');
  document.body.append(el);

  const st = { view: 'list', w: null, scan: null, scanning: false, pick: null, pw: '', show: false, kind: 'hotspot', keys: 'abc', shift: false, busy: false, forget: null };

  async function refresh() {
    try {
      st.w = await api('/api/wifi');
    } catch (e) {
      toast(e.message);
    }
  }
  async function scan() {
    st.scanning = true;
    draw();
    try {
      st.scan = (await api('/api/wifi/scan')).networks;
    } catch (e) {
      st.scan = [];
      toast(e.message);
    }
    st.scanning = false;
    draw();
  }

  function head(title, sub, back, backLabel) {
    return `<div class="hp-head"><button class="back" data-act="${back}">${HP_ICON.back} ${backLabel}</button>
      <div><h2>${title}</h2><div class="sub">${sub}</div></div></div>`;
  }

  function list() {
    const w = st.w;
    if (!w) return head('Wi-Fi and phone data', '', 'close', 'Grown-ups');
    const s = w.settings;
    const rows = w.networks
      .map((n) => {
        const home = n.kind === 'home';
        const forgetting = st.forget === n.ssid;
        return `<div class="wf-net ${n.connected ? 'on' : ''}">
          <span class="wf-ic ${home ? 'home' : 'phone'}">${home ? WF_ICON.wifi : WF_ICON.phone}</span>
          <div class="who"><div class="n">${esc(n.ssid)}</div>
            <div class="s">${n.connected ? '<b class="c-ok">Connected</b> · ' : ''}${home ? 'Downloads everything' : 'Fills the gaps, within the data limit'}</div></div>
          <button class="chip sm" data-act="kind" data-ssid="${esc(n.ssid)}" data-kind="${home ? 'hotspot' : 'home'}" aria-label="Change ${esc(n.ssid)} to ${home ? 'phone hotspot' : 'home Wi-Fi'}">${home ? 'Home Wi-Fi' : 'Phone hotspot'}</button>
          <button class="btn2 sm" data-act="forget" data-ssid="${esc(n.ssid)}">${forgetting ? 'Tap again' : 'Forget'}</button>
        </div>`;
      })
      .join('');
    const here = w.current
      ? `${esc(w.current.ssid)} (${w.where === 'home' ? 'home Wi-Fi' : 'phone data'})`
      : 'no Wi-Fi';
    const modes = [['never', 'Never'], ['ask', 'Ask first'], ['auto', 'Automatically']]
      .map(([id, label]) => `<button class="chip ${s.phoneData === id ? 'on' : ''}" role="radio" aria-checked="${s.phoneData === id}" data-act="mode" data-mode="${id}">${label}</button>`)
      .join('');
    const notes = {
      never: 'Downloads wait for home Wi-Fi.',
      ask: s.phoneDataOkUntil * 1000 > Date.now() ? 'A grown-up said yes for this trip.' : 'Grown-ups → “Allow phone data” says yes for a trip.',
      auto: 'Picks that missed the driveway come down by themselves, next-up first.',
    };
    const used = w.usedBytes;
    const pct = Math.min(100, (used / (s.dataLimitGb * GB)) * 100);
    return `${head('Wi-Fi and phone data', `Now on ${here}. The player joins the best network by itself.`, 'close', 'Grown-ups')}
      ${w.available ? '' : '<div class="hp-warn">The Wi-Fi settings aren’t answering. Run setup again on the Pi.</div>'}
      ${w.awayAddress ? '' : '<div class="hp-warn">ReelForge’s away address isn’t set, so phone data can’t be used. Run setup again on the Pi.</div>'}
      <div class="wf-cols">
        <section class="hp-panel col wf-left"><h3>Networks</h3>
          <div class="wf-list">${rows || '<div class="muted">No saved networks yet.</div>'}</div>
          <button class="wf-add" data-act="add">${WF_ICON.plus} Add a network</button>
        </section>
        <section class="hp-panel col">
          <h3>On a phone hotspot</h3>
          <div class="wf-q">Finish downloads using phone data</div>
          <div class="wf-modes" role="radiogroup" aria-label="Finish downloads using phone data">${modes}</div>
          <div class="muted">${notes[s.phoneData]}</div>
          <div class="wf-row"><div><b>Play a show that isn’t downloaded yet</b><span>It plays while it comes down</span></div>
            <button class="wf-sw ${s.playWhileDownloading ? 'on' : ''}" role="switch" aria-checked="${s.playWhileDownloading}" aria-label="Play a show that isn't downloaded yet" data-act="stream"><i></i></button></div>
          <div class="wf-row"><div><b>Phone data limit</b><span>Per day, all of it together</span></div>
            <button class="step" data-act="less" aria-label="Less">−</button><span class="val">${s.dataLimitGb} GB</span><button class="step" data-act="more" aria-label="More">+</button></div>
          <div class="wf-meter"><div class="r"><span>Phone data today</span><span>${gbText(used)} of ${s.dataLimitGb} GB</span></div>
            <div class="meter"><span style="width:${pct}%"></span></div>
            <div class="muted">About 0.75 GB for each hour of show.</div></div>
        </section>
      </div>`;
  }

  function keyboard() {
    const sets = {
      abc: ['1234567890', 'qwertyuiop', 'asdfghjkl', 'zxcvbnm'],
      sym: ['1234567890', '-_@#$%&*!?', "+=/\\:;'\".,", '()[]~^'],
    };
    const rows = sets[st.keys].map((r, i) => {
      const keys = [...r].map((c) => {
        const ch = st.keys === 'abc' && st.shift ? c.toUpperCase() : c;
        return `<button class="key" data-act="key" data-k="${esc(ch)}" aria-label="${esc(ch)}">${esc(ch)}</button>`;
      });
      if (i === 2 && st.keys === 'abc') keys.unshift(`<button class="key wide ${st.shift ? 'on' : ''}" data-act="shift" aria-label="Shift">⇧</button>`);
      if (i === 3) {
        keys.unshift(`<button class="key wide" data-act="keys" aria-label="Switch keys">${st.keys === 'abc' ? '?123' : 'abc'}</button>`);
        keys.push('<button class="key space" data-act="key" data-k=" " aria-label="Space">space</button>', '<button class="key wide" data-act="bksp" aria-label="Delete">⌫</button>');
      }
      return `<div class="krow">${keys.join('')}</div>`;
    });
    return `<div class="kb">${rows.join('')}</div>`;
  }

  function add() {
    const found = st.scan
      ? st.scan
          .map((n) => `<button class="wf-found ${st.pick && st.pick.ssid === n.ssid ? 'on' : ''}" data-act="pick" data-ssid="${esc(n.ssid)}">${bars(n.signal)}<span class="n">${esc(n.ssid)}</span>${n.secure ? WF_ICON.lock : '<span class="open">Open</span>'}</button>`)
          .join('') || '<div class="muted">No networks found. Is the hotspot on?</div>'
      : '<div class="muted">Looking for networks…</div>';
    const p = st.pick;
    const right = p
      ? `<div class="wf-pw"><label for="wfpw">Password for<br><b>${esc(p.ssid)}</b></label>
          <input id="wfpw" readonly value="${esc(st.show ? st.pw : '•'.repeat(st.pw.length))}" placeholder="${p.secure ? '' : 'No password needed'}">
          <button class="btn2" data-act="showpw">${st.show ? 'Hide' : 'Show'}</button></div>
        <div class="wf-kind"><span>This is a</span>
          <button class="chip ${st.kind === 'hotspot' ? 'on' : ''}" data-act="setkind" data-kind="hotspot">Phone hotspot</button>
          <button class="chip ${st.kind === 'home' ? 'on' : ''}" data-act="setkind" data-kind="home">Home Wi-Fi</button></div>
        ${p.secure ? keyboard() : '<div class="muted">This network has no password. Anyone nearby can use it, so only join one you trust.</div>'}
        <div class="hp-nav"><button class="btn2" data-act="list">Cancel</button><button class="btn go" data-act="join" ${st.busy ? 'disabled' : ''}>${st.busy ? 'Joining…' : 'Join and save'}</button></div>`
      : '<div class="muted wf-hint">Pick a network on the left.</div>';
    return `${head('Add a network', 'Turn your phone’s hotspot on first. iPhone: Settings → Personal Hotspot → Allow Others to Join.', 'list', 'Wi-Fi')}
      <div class="wf-cols">
        <section class="hp-panel col wf-scan"><div class="kicker">NETWORKS NEARBY <button class="link" data-act="rescan">${st.scanning ? 'Looking…' : 'Look again'}</button></div>${found}</section>
        <section class="hp-panel col">${right}</section>
      </div>`;
  }

  function draw() {
    el.innerHTML = st.view === 'add' ? add() : list();
  }

  async function setting(change) {
    try {
      await api('/api/admin/settings', change);
      await refresh();
    } catch (e) {
      toast(e.message);
    }
    draw();
  }

  el.addEventListener('click', async (ev) => {
    const b = ev.target.closest('button');
    if (!b || b.disabled) return;
    const act = b.dataset.act;
    const s = st.w && st.w.settings;
    try {
      if (act === 'close') return el.remove();
      if (act === 'list') {
        st.view = 'list';
        await refresh();
        return draw();
      }
      if (act === 'add') {
        Object.assign(st, { view: 'add', pick: null, pw: '', show: false, kind: 'hotspot' });
        draw();
        return scan();
      }
      if (act === 'rescan') return scan();
      if (act === 'pick') {
        const n = st.scan.find((x) => x.ssid === b.dataset.ssid);
        const known = st.w && st.w.networks.find((x) => x.ssid === n.ssid);
        Object.assign(st, { pick: n, pw: '', kind: known ? known.kind : 'hotspot' });
        return draw();
      }
      if (act === 'key') {
        st.pw = (st.pw + b.dataset.k).slice(0, 63);
        if (st.shift) st.shift = false;
        return draw();
      }
      if (act === 'bksp') {
        st.pw = st.pw.slice(0, -1);
        return draw();
      }
      if (act === 'shift') {
        st.shift = !st.shift;
        return draw();
      }
      if (act === 'keys') {
        st.keys = st.keys === 'abc' ? 'sym' : 'abc';
        return draw();
      }
      if (act === 'showpw') {
        st.show = !st.show;
        return draw();
      }
      if (act === 'setkind') {
        st.kind = b.dataset.kind;
        return draw();
      }
      if (act === 'join') {
        if (st.pick.secure && st.pw.length < 8) return toast('Wi-Fi passwords are at least 8 characters.');
        st.busy = true;
        draw();
        try {
          st.w = await api('/api/wifi/add', { ssid: st.pick.ssid, password: st.pw, kind: st.kind });
          toast(`Saved ${st.pick.ssid}.`);
          Object.assign(st, { view: 'list', pw: '', pick: null });
        } finally {
          st.busy = false;
          draw();
        }
        return;
      }
      if (act === 'forget') {
        if (st.forget !== b.dataset.ssid) {
          st.forget = b.dataset.ssid;
          setTimeout(() => {
            st.forget = null;
            if (st.view === 'list') draw();
          }, 4000);
          return draw();
        }
        st.w = await api('/api/wifi/forget', { ssid: b.dataset.ssid });
        st.forget = null;
        return draw();
      }
      if (act === 'kind') {
        st.w = await api('/api/wifi/kind', { ssid: b.dataset.ssid, kind: b.dataset.kind });
        return draw();
      }
      if (act === 'mode') return setting({ phoneData: b.dataset.mode });
      if (act === 'stream') return setting({ playWhileDownloading: !s.playWhileDownloading });
      if (act === 'less') return setting({ dataLimitGb: Math.max(1, s.dataLimitGb - 1) });
      if (act === 'more') return setting({ dataLimitGb: Math.min(50, s.dataLimitGb + 1) });
    } catch (e) {
      toast(e.message);
      draw();
    }
  });

  await refresh();
  draw();
}
