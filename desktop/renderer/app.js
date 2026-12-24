// JARVIS desktop app: window logic.
'use strict';

const $ = (s) => document.querySelector(s);
const $$ = (s) => [...document.querySelectorAll(s)];
const J = window.jarvis;

const state = {
  conv: '', convs: [], busy: false, chatId: null, view: 'chat',
  speak: localStorage.getItem('speak') === '1',
  autosend: localStorage.getItem('autosend') !== '0',
  mic: localStorage.getItem('mic') || '',
  statusTimer: null, devices: [], rooms: [],
};
const speaker = new Speaker();
const recorder = new Recorder();
let recording = false;

// ---------------- helpers ----------------
async function api(method, path, json) {
  const r = await J.api(method, path, json);
  if (!r.ok) {
    if (r.status === 401) { showConnect(r.error); }
    throw new Error(r.error);
  }
  return r.data;
}
const ago = (iso) => {
  if (!iso) return '';
  const d = new Date(/[zZ+]/.test(iso.slice(19)) ? iso : iso + 'Z');
  const s = (Date.now() - d) / 1000;
  if (s < 60) return 'just now';
  if (s < 3600) return `${Math.floor(s / 60)} min ago`;
  if (s < 86400) return `${Math.floor(s / 3600)} h ago`;
  return d.toLocaleDateString();
};
const mmss = (s) => `${Math.floor(s / 60)}:${String(Math.round(s % 60)).padStart(2, '0')}`;

// ---------------- connect ----------------
function showConnect(msg) {
  stopStatus();
  $('#main').classList.add('hidden');
  $('#connect').classList.remove('hidden');
  $('#c-err').textContent = msg || '';
}

$('#connect-form').addEventListener('submit', async (e) => {
  e.preventDefault();
  const btn = $('#c-btn');
  btn.disabled = true; btn.textContent = 'Connecting…'; $('#c-err').textContent = '';
  const r = await J.connect($('#c-code').value, $('#c-user').value.trim(), $('#c-pass').value);
  btn.disabled = false; btn.textContent = 'Connect';
  if (!r.ok) { $('#c-err').textContent = r.error; return; }
  $('#c-pass').value = '';
  start();
});

async function start() {
  const r = await J.getConnection();
  if (!r.ok || !r.data) return showConnect();
  $('#connect').classList.add('hidden');
  $('#main').classList.remove('hidden');
  $('#srv-line').textContent = `${r.data.username} @ ${new URL(r.data.url).host}`;
  $('#set-server').innerHTML = `<div><b>Server</b><span>${esc(r.data.url)}</span></div>` +
    `<div><b>User</b><span>${esc(r.data.username)}</span></div>` +
    `<div><b>Certificate</b><span>${esc(r.data.fingerprint)}</span></div>`;
  setSpeak(state.speak);
  $('#set-autosend').checked = state.autosend;
  newChat();
  loadConvs();
  loadTests();
  try { await api('GET', '/api/me'); } catch { /* handled in api() */ }
}

// ---------------- navigation ----------------
$$('.nav').forEach((b) => b.addEventListener('click', () => show(b.dataset.view)));
function show(view) {
  state.view = view;
  $$('.nav').forEach((b) => b.classList.toggle('active', b.dataset.view === view));
  $$('.view').forEach((v) => v.classList.toggle('hidden', v.id !== `view-${view}`));
  if (view === 'status') startStatus(); else stopStatus();
  if (view === 'tests') refreshTargets();
  if (view === 'settings') { listMics(); loadPc(); loadPcActivity(); }
  if (view === 'chat') $('#input').focus();
}

// ---------------- conversations ----------------
async function loadConvs() {
  try { state.convs = await api('GET', '/api/conversations'); } catch { return; }
  const list = $('#conv-list');
  list.innerHTML = '';
  if (!state.convs.length) list.innerHTML = '<div class="muted small pad">No chats yet</div>';
  for (const c of state.convs) {
    const el = document.createElement('div');
    el.className = 'conv' + (c.id === state.conv ? ' active' : '');
    el.title = `${c.title}\n${ago(c.updated_at)}`;
    el.innerHTML = `<span>${esc(c.title || 'Chat')}</span><button class="del" title="Delete chat">✕</button>`;
    el.addEventListener('click', () => openConv(c.id));
    el.querySelector('.del').addEventListener('click', async (ev) => {
      ev.stopPropagation();
      if (!confirm('Delete this chat?')) return;
      await api('DELETE', `/api/conversations/${encodeURIComponent(c.id)}`).catch(() => {});
      if (c.id === state.conv) newChat();
      loadConvs();
    });
    list.appendChild(el);
  }
}

function newChat() {
  state.conv = '';
  speaker.stop();
  $('#messages').innerHTML = `<div class="empty"><h2>J.A.R.V.I.S.</h2>
    <p class="muted">Ask anything, or try one of these. Click 🎤 to talk.</p>
    <div class="chips">${['What can you do?', 'Set a timer for 10 minutes', 'What time is it?',
      'Remember that my car is parked on level 2', 'How is the server doing?', 'Explain black holes in two sentences']
      .map((t) => `<button>${esc(t)}</button>`).join('')}</div></div>`;
  $$('.chips button').forEach((b) => b.addEventListener('click', () => send(b.textContent)));
  $$('.conv').forEach((c) => c.classList.remove('active'));
  show('chat');
}
$('#new-chat').addEventListener('click', newChat);

async function openConv(id) {
  show('chat');
  speaker.stop();
  let msgs;
  try { msgs = await api('GET', `/api/conversations/${encodeURIComponent(id)}`); } catch (e) { return; }
  state.conv = id;
  $('#messages').innerHTML = '';
  for (const m of msgs) addMsg(m.role === 'user' ? 'user' : 'jarvis', m.content, m.route ? { route: m.route } : null);
  loadConvs();
}

// ---------------- chat ----------------
function addMsg(who, text, meta) {
  const empty = $('#messages .empty');
  if (empty) empty.remove();
  const el = document.createElement('div');
  el.className = `msg ${who}`;
  el.innerHTML = `<div class="who">${who === 'user' ? 'You' : 'J'}</div>
    <div class="body"><div class="text"></div><div class="tools"></div><div class="meta"></div></div>`;
  const t = el.querySelector('.text');
  if (who === 'user') t.textContent = text; else t.innerHTML = renderMarkdown(text || '');
  if (meta) el.querySelector('.meta').textContent = meta.route || '';
  $('#messages').appendChild(el);
  scrollDown();
  return el;
}
const scrollDown = () => { const m = $('#messages'); m.scrollTop = m.scrollHeight; };

async function send(textArg) {
  const text = (textArg ?? $('#input').value).trim();
  if (!text || state.busy) return;
  $('#input').value = ''; autosize();
  speaker.stop();
  state.busy = true;
  $('#send').textContent = 'Stop';
  addMsg('user', text);
  const el = addMsg('jarvis', '');
  const tEl = el.querySelector('.text'), toolsEl = el.querySelector('.tools'), metaEl = el.querySelector('.meta');
  tEl.classList.add('typing');
  let full = '';
  const sentences = new Sentences((s) => state.speak && speaker.say(s));
  const id = Math.random().toString(36).slice(2);
  state.chatId = id;
  const t0 = performance.now();

  await new Promise((resolve) => {
    const off = J.onChatEvent(({ id: eid, ev }) => {
      if (eid !== id) return;
      if (ev.type === 'start') {
        if (!state.conv) { state.conv = ev.conversation_id; setTimeout(loadConvs, 300); }
      } else if (ev.type === 'text') {
        full += ev.text;
        tEl.innerHTML = renderMarkdown(full);
        sentences.feed(ev.text);
        scrollDown();
      } else if (ev.type === 'error') {
        full += (full ? '\n\n' : '') + ev.text;
        tEl.innerHTML = `<span class="c-bad">${esc(ev.text)}</span>`;
      } else if (ev.type === 'pc_request') {
        toolsEl.insertAdjacentHTML('beforeend', `<div class="tool working" data-pc="${esc(ev.data.tool)}">🖥 on your computer: ${esc(pcLabel(ev.data))} …</div>`);
        scrollDown();
      } else if (ev.type === 'tool') {
        const s = ev.data.status;
        toolsEl.querySelector(`.working[data-pc="${CSS.escape(ev.data.tool)}"]`)?.remove();
        const first = ev.text.split('\n')[0];
        const short = first.length > 220 ? first.slice(0, 220) + '…' : first + (ev.text.includes('\n') ? ' …' : '');
        const icon = ev.data.tool.startsWith('pc_') ? '🖥' : '⚙';
        toolsEl.insertAdjacentHTML('beforeend', `<div class="tool ${esc(s)}" title="${esc(ev.text.slice(0, 2000))}">${icon} ${esc(ev.data.tool)}: ${esc(short)}</div>`);
      } else if (ev.type === 'action' && ev.text === 'stop') {
        speaker.stop();
      } else if (ev.type === 'done') {
        const d = ev.data || {}, l = d.llm || {};
        const bits = [d.route === 'fast' ? '⚡ instant' : d.route === 'llm' ? `🧠 ${l.tokens || '?'} tokens` : d.route,
          `${((d.ms || (performance.now() - t0)) / 1000).toFixed(1)} s`, l.tok_s ? `${l.tok_s} tok/s` : ''].filter(Boolean);
        metaEl.innerHTML = esc(bits.join(' · ')) + ' <button class="copy">Copy</button>' +
          ' <button class="say">🔊</button>';
        metaEl.querySelector('.copy').addEventListener('click', () => navigator.clipboard.writeText(full));
        metaEl.querySelector('.say').addEventListener('click', () => { speaker.stop(); new Sentences((s) => speaker.say(s)).feed(full + ' '); });
        if (!full && d.route === 'fast') tEl.textContent = '(stopped)';
      } else if (ev.type === 'end') {
        off();
        resolve();
      }
    });
    J.chat(id, text, state.conv);
  });
  sentences.flush();
  tEl.classList.remove('typing');
  state.busy = false; state.chatId = null;
  $('#send').textContent = 'Send';
  $('#input').focus();
}

$('#send').addEventListener('click', () => {
  if (state.busy && state.chatId) { J.stopChat(state.chatId); speaker.stop(); } else send();
});
$('#input').addEventListener('keydown', (e) => {
  if (e.key === 'Enter' && !e.shiftKey) { e.preventDefault(); send(); }
});
function autosize() {
  const i = $('#input');
  i.style.height = 'auto';
  i.style.height = Math.min(200, i.scrollHeight + 2) + 'px';
  i.style.overflowY = i.scrollHeight > 200 ? 'auto' : 'hidden';
}
$('#input').addEventListener('input', autosize);

function setSpeak(on) {
  state.speak = on;
  localStorage.setItem('speak', on ? '1' : '0');
  $('#speak-toggle').classList.toggle('on', on);
  $('#speak-toggle').textContent = on ? '🔊' : '🔇';
  $('#set-speak').checked = on;
  if (!on) speaker.stop();
}
$('#speak-toggle').addEventListener('click', () => setSpeak(!state.speak));
$('#set-speak').addEventListener('change', (e) => setSpeak(e.target.checked));
$('#set-autosend').addEventListener('change', (e) => { state.autosend = e.target.checked; localStorage.setItem('autosend', e.target.checked ? '1' : '0'); });

// ---------------- voice input ----------------
async function toggleMic() {
  if (!recording) {
    speaker.stop();
    try { await recorder.start(state.mic); } catch (e) {
      $('#mic-status').textContent = `Microphone not available: ${e.message}`; return;
    }
    recording = true;
    $('#mic').classList.add('rec');
    const tick = () => {
      if (!recording) return;
      const bars = '▁▂▃▄▅▆▇█'[Math.min(7, Math.floor(recorder.level * 40))];
      $('#mic-status').textContent = `● Listening ${bars}  (click 🎤 again when you're done)`;
      requestAnimationFrame(tick);
    };
    tick();
    return;
  }
  recording = false;
  $('#mic').classList.remove('rec');
  const { wav, seconds } = await recorder.stop();
  if (seconds < 0.4) { $('#mic-status').textContent = 'Too short. Click 🎤, speak, then click again.'; return; }
  $('#mic-status').textContent = `Transcribing ${seconds.toFixed(1)} s…`;
  const r = await J.transcribe(wav);
  if (!r.ok) { $('#mic-status').textContent = `Couldn't transcribe: ${r.error}`; return; }
  const text = r.data.text.trim();
  if (!text) { $('#mic-status').textContent = "I didn't catch that. Try again a bit closer to the mic."; return; }
  $('#mic-status').textContent = '';
  if (state.autosend) send(text); else { $('#input').value = text; autosize(); $('#input').focus(); }
}
$('#mic').addEventListener('click', toggleMic);
document.addEventListener('keydown', (e) => {
  if (e.code === 'Space' && !e.repeat && state.view === 'chat' && document.activeElement === $('#input') &&
      !$('#input').value && !recording) { e.preventDefault(); toggleMic(); }
});
document.addEventListener('keyup', (e) => { if (e.code === 'Space' && recording && state.view === 'chat') toggleMic(); });

async function listMics() {
  try {
    const devs = (await navigator.mediaDevices.enumerateDevices()).filter((d) => d.kind === 'audioinput');
    $('#set-mic').innerHTML = '<option value="">System default</option>' +
      devs.map((d) => `<option value="${esc(d.deviceId)}">${esc(d.label || 'Microphone')}</option>`).join('');
    $('#set-mic').value = state.mic;
  } catch { /* no devices */ }
}
$('#set-mic').addEventListener('change', (e) => { state.mic = e.target.value; localStorage.setItem('mic', state.mic); });

// ---------------- tests ----------------
let testDefs = [];
async function loadTests() {
  try { testDefs = await api('GET', '/api/tests'); } catch { return; }
  $('#tests').innerHTML = testDefs.map((t) => `<div class="card test" id="test-${t.name}">
    <div class="head"><h4>${esc(t.title)}</h4><span class="pill">not run</span><button data-t="${t.name}">Run</button></div>
    <div class="muted small">${esc(t.description)}</div><div class="summary"></div><details class="hidden"><summary>details</summary><div class="d"></div></details>
    </div>`).join('');
  $$('#tests button[data-t]').forEach((b) => b.addEventListener('click', () => runTest(b.dataset.t)));
}

async function runTest(name, body) {
  const card = $(`#test-${name}`);
  const pill = card.querySelector('.pill');
  pill.className = 'pill running'; pill.textContent = 'running…';
  card.querySelector('button').disabled = true;
  let r;
  try { r = await api('POST', `/api/tests/${name}`, body || {}); } catch (e) { r = { status: 'fail', summary: e.message, details: [], ms: 0 }; }
  card.querySelector('button').disabled = false;
  pill.className = `pill ${r.status}`;
  pill.textContent = { pass: 'PASS', warn: 'CHECK', fail: 'FAIL' }[r.status] || r.status;
  card.querySelector('.summary').textContent = `${r.summary}  (${(r.ms / 1000).toFixed(1)} s)`;
  const det = card.querySelector('details');
  det.classList.toggle('hidden', !r.details.length);
  det.querySelector('.d').innerHTML = r.details.map((d) => `<div>${esc(d)}</div>`).join('');
  if (r.status !== 'pass') det.open = true;
  return r;
}

$('#run-all').addEventListener('click', async () => {
  const btn = $('#run-all');
  btn.disabled = true;
  const counts = { pass: 0, warn: 0, fail: 0 };
  for (const t of testDefs) {
    $('#tests-summary').textContent = `Running ${t.title}…`;
    const r = await runTest(t.name);
    counts[r.status] = (counts[r.status] || 0) + 1;
  }
  $('#tests-summary').innerHTML = `<span class="c-ok">${counts.pass} passed</span> · ` +
    `<span class="c-warn">${counts.warn} to check</span> · <span class="c-bad">${counts.fail} failed</span>`;
  btn.disabled = false;
});

async function refreshTargets() {
  try {
    const s = await api('GET', '/api/status');
    $('#dev-select').innerHTML = s.devices.length ? s.devices.map((d) =>
      `<option value="${esc(d.id)}">${esc(d.id)}${d.simulated ? ' (simulator)' : ''}${d.online ? '' : ' - offline'}</option>`).join('')
      : '<option value="">no devices paired</option>';
    const cur = $('#room-select').value;
    $('#room-select').innerHTML = '<option value="">all rooms</option>' +
      s.satellites.map((x) => `<option value="${esc(x.id)}">${esc(x.name)}</option>`).join('');
    $('#room-select').value = cur;
  } catch { /* shown elsewhere */ }
}
$('#dev-test').addEventListener('click', async () => {
  const dev = $('#dev-select').value;
  if (!dev) return;
  $('#dev-out').textContent = 'sending…';
  const r = await runTest('devices', { device: dev });
  $('#dev-out').textContent = `${r.summary}\n${r.details.slice(-2).join('\n')}`;
});
$('#say-btn').addEventListener('click', async () => {
  $('#say-out').textContent = 'sending…';
  try {
    const r = await api('POST', '/api/say', { text: $('#say-text').value, room: $('#room-select').value });
    $('#say-out').textContent = r.ok ? `Spoken in: ${r.rooms.join(', ')}` : 'No room was online to speak it.';
  } catch (e) { $('#say-out').textContent = e.message; }
});
$('#mic-test').addEventListener('click', async () => {
  const b = $('#mic-test');
  b.disabled = true;
  try {
    await recorder.start(state.mic);
    for (let i = 4; i > 0; i--) { $('#mic-out').textContent = `Recording… speak now (${i})`; await new Promise((r) => setTimeout(r, 1000)); }
    const { wav } = await recorder.stop();
    $('#mic-out').textContent = 'Transcribing…';
    const t0 = performance.now();
    const r = await J.transcribe(wav);
    $('#mic-out').textContent = r.ok ? `Heard: "${r.data.text || '(nothing)'}"  (${((performance.now() - t0) / 1000).toFixed(1)} s)` : r.error;
  } catch (e) { $('#mic-out').textContent = `Microphone not available: ${e.message}`; }
  b.disabled = false;
});
$('#tts-btn').addEventListener('click', async () => {
  $('#tts-out').textContent = 'synthesizing…';
  const t0 = performance.now();
  const r = await J.speak($('#tts-text').value);
  if (!r.ok) { $('#tts-out').textContent = r.error; return; }
  $('#tts-out').textContent = `Playing (${((performance.now() - t0) / 1000).toFixed(1)} s to make, ${(r.data.length / 1024).toFixed(0)} KB)`;
  const url = URL.createObjectURL(new Blob([r.data], { type: 'audio/wav' }));
  const a = new Audio(url); a.onended = () => URL.revokeObjectURL(url); a.play();
});

// ---------------- status ----------------
function startStatus() { stopStatus(); refreshStatus(); state.statusTimer = setInterval(refreshStatus, 4000); }
function stopStatus() { if (state.statusTimer) clearInterval(state.statusTimer); state.statusTimer = null; }

async function refreshStatus() {
  let s;
  try { s = await api('GET', '/api/status'); } catch (e) { $('#status-time').textContent = e.message; return; }
  const dot = (v) => `<span class="dot ${v === true ? 'on' : v === false ? 'off' : 'mid'}"></span>`;
  const card = (ok, label, val) => `<div class="card stat">${dot(ok)}<span class="label">${label}</span><span class="val">${val}</span></div>`;
  $('#status-cards').innerHTML = [
    card(s.llm.ok, 'AI model', esc(s.llm.ok ? s.model : (s.llm.error || 'offline'))),
    card(s.database.ok, 'Database', esc(s.database.kind)),
    card(s.mqtt.configured ? s.mqtt.connected : null, 'Devices link', s.mqtt.configured ? (s.mqtt.connected ? 'connected' : 'offline') : 'not set up'),
    card(s.voice.available ? true : s.voice.loaded ? false : null, 'Voice', s.voice.available ? 'ready' : s.voice.loaded ? esc(s.voice.error || 'unavailable') : 'loading…'),
    card(s.satellite_server.listening, 'Room speaker link', s.satellite_server.listening ? `port ${s.satellite_server.port}` : esc(s.satellite_server.error || 'off')),
  ].join('');
  $('#st-rooms').innerHTML = s.satellites.length ? s.satellites.map((x) =>
    `<div class="li">${dot(true)}<span class="grow">${esc(x.name)}</span><span class="muted">${esc(x.state)}${x.muted ? ' · muted' : ''}</span></div>`).join('')
    : '<div class="muted small">No Raspberry Pi connected. See docs/SATELLITE.md</div>';
  $('#st-devices').innerHTML = s.devices.length ? s.devices.map((d) =>
    `<div class="li">${dot(d.online)}<span class="grow">${esc(d.id)}${d.simulated ? ' <span class="muted">(sim)</span>' : ''}</span>` +
    `<span class="muted small">${esc(Object.entries(d.telemetry || {}).slice(0, 3).map(([k, v]) => `${k} ${v}`).join(' · '))}</span></div>`).join('')
    : '<div class="muted small">No devices paired</div>';
  $('#st-timers').innerHTML = s.timers.length ? s.timers.map((t) =>
    `<div class="li"><span class="grow">⏱ ${esc(t.label || 'timer')}</span><b>${mmss(t.remaining_s)}</b></div>`).join('')
    : '<div class="muted small">No timers running</div>';
  $('#status-time').textContent = `updated ${new Date().toLocaleTimeString()}`;
  try {
    const notes = await api('GET', '/api/notes');
    $('#st-notes').innerHTML = notes.length ? notes.map((n) =>
      `<div class="li"><span class="muted">#${n.id}</span><span class="grow">${esc(n.text)}</span><button data-n="${n.id}">Forget</button></div>`).join('')
      : '<div class="muted small">Nothing saved. Say "remember that…"</div>';
    $$('#st-notes button[data-n]').forEach((b) => b.addEventListener('click', async () => {
      if (!confirm('Forget this note?')) return;
      await api('DELETE', `/api/notes/${b.dataset.n}`).catch(() => {});
      refreshStatus();
    }));
    const audit = await api('GET', '/api/audit?limit=25');
    $('#st-audit tbody').innerHTML = audit.map((a) => `<tr><td>${esc(new Date(a.ts + (/[zZ+]/.test(a.ts.slice(19)) ? '' : 'Z')).toLocaleTimeString())}</td>` +
      `<td>${esc(a.source)}</td><td>${esc(a.tool)}</td><td>${esc(a.decision)}</td><td>${a.ok === true ? '✓' : a.ok === false ? '✗' : ''} ${esc(a.message || '')}</td></tr>`).join('');
  } catch { /* partial status is fine */ }
}

// ---------------- settings ----------------
$('#logout').addEventListener('click', async () => {
  if (!confirm('Disconnect from this server? You will need the connection code and your password again.')) return;
  await J.logout();
  showConnect();
});

start();

// ---------- access to this computer ----------
function pcLabel(d) {
  const a = d.args || {};
  return ({ pc_run_command: `run "${a.command}"`, pc_open: `open ${a.target}`, pc_read_file: `read ${a.path}`,
    pc_list_folder: `look in ${a.path}`, pc_find_files: `search for "${a.name}"`, pc_write_file: `write ${a.path}`,
    pc_make_folder: `create ${a.path}`, pc_move: `${a.copy_only ? 'copy' : 'move'} ${a.source} → ${a.destination}`,
    pc_delete: `delete ${a.path}`, pc_control: `${(a.action || '').replace(/_/g, ' ')} ${a.value || ''}` }[d.tool] || d.tool);
}

function showPc(s) {
  $('#pc-enabled').checked = s.enabled;
  for (const k of ['files', 'apps', 'controls', 'commands']) { $(`#pc-${k}`).checked = s[k]; $(`#pc-${k}`).disabled = !s.enabled; }
  $(`#pc-approval-${s.approval}`).checked = true;
  $('#pc-opts').classList.toggle('dim', !s.enabled);
  $('#pc-badge').textContent = s.enabled ? '🖥 PC access on' : '🖥 PC access off';
  $('#pc-badge').classList.toggle('on', s.enabled);
}

async function loadPc() {
  const r = await J.getPcSettings();
  if (r.ok) showPc(r.data);
}

async function savePc() {
  const r = await J.setPcSettings({
    enabled: $('#pc-enabled').checked, files: $('#pc-files').checked, apps: $('#pc-apps').checked,
    controls: $('#pc-controls').checked, commands: $('#pc-commands').checked,
    approval: $('#pc-approval-all').checked ? 'all' : 'risky',
  });
  if (r.ok) showPc(r.data);
  loadPcActivity();
}

async function loadPcActivity() {
  const r = await J.pcActivity();
  const box = $('#pc-activity');
  if (!r.ok || !r.data.length) { box.innerHTML = '<div class="muted small">Nothing yet.</div>'; return; }
  box.innerHTML = r.data.slice(0, 40).map((e) => `<div class="act ${e.ok ? 'ok' : 'bad'}"><span class="muted">${esc(new Date(e.t).toLocaleString())}</span> ` +
    `${e.ok ? '✓' : '✗'} <b>${esc(pcLabel({ tool: e.tool, args: e.args }))}</b> <span class="muted">${esc(e.message.split('\n')[0].slice(0, 160))}</span></div>`).join('');
}

for (const id of ['pc-enabled', 'pc-files', 'pc-apps', 'pc-controls', 'pc-commands', 'pc-approval-risky', 'pc-approval-all']) {
  $(`#${id}`).addEventListener('change', savePc);
}
$('#pc-badge').addEventListener('click', () => show('settings'));
loadPc();
