// JARVIS desktop app: main process. All network traffic to the JARVIS server goes through here,
// over HTTPS pinned to the server's certificate fingerprint (from the connection code).
'use strict';

const { app, BrowserWindow, ipcMain, session, safeStorage, shell, Menu, dialog, clipboard, Notification, desktopCapturer, screen } = require('electron');
const os = require('node:os');
const fs = require('node:fs');
const path = require('node:path');
const { parseCode, electronFingerprint } = require('./lib/code');
const { createPc, DEFAULTS: PC_DEFAULTS, CATEGORY: PC_CATEGORY } = require('./lib/pc');

const CONFIG = () => path.join(app.getPath('userData'), 'connection.json');
let win = null;
let conn = null; // { url, host, fingerprint, username, token }
let ses = null;
const streams = new Map(); // chat id -> AbortController

// ---------- saved connection (the login token is encrypted with the OS keychain when available) ----------
function loadConn() {
  try {
    const raw = JSON.parse(fs.readFileSync(CONFIG(), 'utf8'));
    let token = '';
    if (raw.tokenEnc && safeStorage.isEncryptionAvailable()) {
      token = safeStorage.decryptString(Buffer.from(raw.tokenEnc, 'base64'));
    } else if (raw.token) {
      token = raw.token;
    }
    return { url: raw.url, host: raw.host, fingerprint: raw.fingerprint, username: raw.username, token };
  } catch {
    return null;
  }
}

function saveConn(c) {
  const out = { url: c.url, host: c.host, fingerprint: c.fingerprint, username: c.username };
  if (safeStorage.isEncryptionAvailable()) out.tokenEnc = safeStorage.encryptString(c.token).toString('base64');
  else out.token = c.token; // no keychain (some Linux desktops): file is still private to your user
  fs.mkdirSync(path.dirname(CONFIG()), { recursive: true });
  fs.writeFileSync(CONFIG(), JSON.stringify(out, null, 2), { mode: 0o600 });
}

// ---------- pinned HTTPS ----------
// Each server+certificate pair gets its own in-memory network session whose only trusted
// certificate is the paired one. (A separate session also means a mistyped code can't leave a
// cached "bad certificate" verdict behind for the correct one.)
const sessions = new Map();
function pin(host, fingerprint) {
  if (!host) { ses = null; return; }
  const key = `${host}|${fingerprint}`;
  if (!sessions.has(key)) {
    const efp = electronFingerprint(fingerprint);
    const s = session.fromPartition(`jarvis-${host}-${fingerprint.slice(7, 23)}`);
    s.setCertificateVerifyProc((req, cb) => {
      if (req.hostname === host) return cb(req.certificate.fingerprint === efp ? 0 : -2);
      cb(-3); // any other host: normal checks (the app doesn't talk to other hosts)
    });
    sessions.set(key, s);
  }
  ses = sessions.get(key);
}

function setupSession() {
  const allowMedia = (perm) => perm === 'media' || perm === 'audioCapture';
  session.defaultSession.setPermissionRequestHandler((_wc, perm, cb) => cb(allowMedia(perm)));
  session.defaultSession.setPermissionCheckHandler((_wc, perm) => allowMedia(perm));
}

function friendly(err) {
  const m = String((err && (err.cause?.message || err.message)) || err);
  if (/CERT|ERR_FAILED|SSL/i.test(m)) {
    return 'The server\'s certificate does not match the connection code. If you reinstalled the server, get a new code with ./jarvis app code. (Otherwise someone may be in between.)';
  }
  if (/TIMED_OUT|ADDRESS_UNREACHABLE|CONNECTION_REFUSED|NAME_NOT_RESOLVED|INTERNET_DISCONNECTED|CONNECTION_RESET/i.test(m)) {
    return 'Can\'t reach the JARVIS server. Is it running (./start.sh), did you run ./jarvis app enable, and is the port open in the firewall?';
  }
  return m;
}

async function call(method, p, { json, body, headers, signal } = {}) {
  if (!conn || !ses) throw new Error('Not connected');
  const h = { ...(headers || {}) };
  if (conn.token) h.Authorization = `Bearer ${conn.token}`;
  let b = body;
  if (json !== undefined) {
    h['Content-Type'] = 'application/json';
    b = JSON.stringify(json);
  }
  try {
    return await ses.fetch(conn.url + p, { method, headers: h, body: b, signal, cache: 'no-store' });
  } catch (err) {
    if (err.name === 'AbortError') throw err;
    throw new Error(friendly(err));
  }
}

async function errorText(res) {
  try {
    const j = await res.json();
    return typeof j.detail === 'string' ? j.detail : JSON.stringify(j.detail || j);
  } catch {
    return `${res.status} ${res.statusText}`;
  }
}

// ---------- access to this computer ----------
const PC_SETTINGS = () => path.join(app.getPath('userData'), 'pc-settings.json');
const PC_LOG = () => path.join(app.getPath('userData'), 'pc-activity.log');
let pcSettings = { ...PC_DEFAULTS };
let pc = null;

function loadPcSettings() {
  try { pcSettings = { ...PC_DEFAULTS, ...JSON.parse(fs.readFileSync(PC_SETTINGS(), 'utf8')) }; } catch { pcSettings = { ...PC_DEFAULTS }; }
}

function savePcSettings() {
  fs.mkdirSync(path.dirname(PC_SETTINGS()), { recursive: true });
  fs.writeFileSync(PC_SETTINGS(), JSON.stringify(pcSettings, null, 2), { mode: 0o600 });
}

function osName() {
  if (process.platform === 'win32') return Number(os.release().split('.')[2]) >= 22000 ? 'Windows 11' : 'Windows 10';
  if (process.platform === 'darwin') return `macOS ${os.release()}`;
  return 'Linux';
}

function pcFolders() {
  const out = {};
  for (const k of ['desktop', 'documents', 'downloads', 'pictures', 'music', 'videos']) {
    let p = '';
    try { p = app.getPath(k); } catch { /* not on this OS */ }
    // Linux without xdg-user-dirs reports the home folder itself for these: use the usual names
    if (!p || path.resolve(p) === path.resolve(os.homedir())) p = path.join(os.homedir(), k[0].toUpperCase() + k.slice(1));
    out[k] = p;
  }
  return out;
}

// The approval popup is a native dialog from this (main) process, so nothing shown in the chat
// window, including text the model wrote, can click it or fake it.
async function pcConfirm(title, detail) {
  if (!win || win.isDestroyed()) return false;
  if (win.isMinimized()) win.restore();
  win.show(); win.focus(); win.flashFrame(true);
  const ctl = new AbortController();
  const timer = setTimeout(() => ctl.abort(), 120000);
  try {
    const r = await dialog.showMessageBox(win, {
      type: 'warning', title: 'JARVIS', message: title, detail: `${detail}\n\n(No answer in 2 minutes = Deny.)`,
      buttons: ['Allow', 'Deny'], defaultId: 1, cancelId: 1, noLink: true, signal: ctl.signal,
    });
    return r.response === 0;
  } catch {
    return false;
  } finally {
    clearTimeout(timer);
    win.flashFrame(false);
  }
}

function pcLog(entry) {
  const f = PC_LOG();
  try { if (fs.statSync(f).size > 1024 * 1024) fs.renameSync(f, `${f}.old`); } catch { /* new file */ }
  fs.appendFileSync(f, `${JSON.stringify(entry)}\n`, { mode: 0o600 });
}

function setupPc() {
  loadPcSettings();
  pc = createPc({
    platform: process.platform, home: os.homedir(), folders: pcFolders(), osName: osName(),
    appData: process.env.APPDATA, localAppData: process.env.LOCALAPPDATA, userData: app.getPath('userData'),
    settings: () => pcSettings, confirm: pcConfirm, log: pcLog,
    electron: { shell, clipboard, Notification, desktopCapturer, screen },
  });
}

function pcInfo() {
  if (!pcSettings.enabled) return null;
  const allow = Object.values(PC_CATEGORY).filter((c, i, a) => a.indexOf(c) === i && pcSettings[c]);
  if (!allow.length) return null;
  const os_ = { win32: 'windows', darwin: 'macos' }[process.platform] || 'linux';
  return { os: os_, os_name: osName(), home: os.homedir(), folders: pcFolders(), allow };
}

async function servePcRequest(d) {
  const res = PC_CATEGORY[d.tool] ? await pc.run(d.tool, d.args) : { ok: false, message: 'unknown tool', data: {} };
  try {
    await call('POST', '/api/pc/result', { json: { link: d.link, id: d.id, ok: !!res.ok, message: String(res.message).slice(0, 20000), data: res.data || {} } });
  } catch { /* the chat may have ended; the server then reports a timeout */ }
  return res;
}

// ---------- IPC for the window ----------
function handle(name, fn) {
  ipcMain.handle(name, async (_e, ...args) => {
    try {
      return { ok: true, data: await fn(...args) };
    } catch (err) {
      return { ok: false, error: err.message || String(err), status: err.status };
    }
  });
}

handle('conn:get', async () => (conn ? { url: conn.url, username: conn.username, fingerprint: conn.fingerprint } : null));

handle('conn:connect', async ({ code, username, password }) => {
  const c = parseCode(code);
  pin(c.host, c.fingerprint);
  conn = { ...c, username: '', token: '' };
  const health = await call('GET', '/api/health');
  if (!health.ok) throw new Error('The server answered, but not like a JARVIS server.');
  const res = await call('POST', '/api/login', { json: { username, password } });
  if (!res.ok) {
    const msg = await errorText(res);
    conn = null;
    throw new Error(res.status === 401 ? 'Wrong username or password.' : msg);
  }
  const j = await res.json();
  conn = { ...c, username: j.username, token: j.token };
  saveConn(conn);
  return { url: conn.url, username: conn.username };
});

handle('conn:logout', async () => {
  conn = null;
  pin(null);
  try { fs.unlinkSync(CONFIG()); } catch { /* already gone */ }
  return true;
});

// Generic JSON API call: returns parsed JSON or throws with the server's message.
handle('api', async (method, p, json) => {
  const res = await call(method, p, json === undefined ? {} : { json });
  if (res.status === 401) {
    const e = new Error('Your login expired. Please connect again.');
    e.status = 401;
    throw e;
  }
  if (!res.ok) throw new Error(await errorText(res));
  return res.json();
});

handle('voice:transcribe', async (wavBytes) => {
  const res = await call('POST', '/api/voice/transcribe', { body: Buffer.from(wavBytes), headers: { 'Content-Type': 'audio/wav' } });
  if (!res.ok) throw new Error(await errorText(res));
  return res.json();
});

handle('voice:speak', async (text) => {
  const res = await call('POST', '/api/voice/speak', { json: { text } });
  if (!res.ok) throw new Error(await errorText(res));
  return new Uint8Array(await res.arrayBuffer());
});

// Streaming chat: events are pushed to the window as they arrive.
handle('chat:send', async ({ id, text, conversationId }) => {
  const ctl = new AbortController();
  streams.set(id, ctl);
  const send = (ev) => win && !win.isDestroyed() && win.webContents.send('chat:event', { id, ev });
  try {
    const res = await call('POST', '/api/chat', { json: { text, conversation_id: conversationId || '', pc: pcInfo() }, signal: ctl.signal });
    if (!res.ok) throw new Error(res.status === 401 ? 'Your login expired. Please connect again.' : await errorText(res));
    const reader = res.body.getReader();
    const dec = new TextDecoder();
    let buf = '';
    for (;;) {
      const { value, done } = await reader.read();
      if (done) break;
      buf += dec.decode(value, { stream: true });
      let i;
      while ((i = buf.indexOf('\n')) >= 0) {
        const line = buf.slice(0, i).trim();
        buf = buf.slice(i + 1);
        if (!line) continue;
        const ev = JSON.parse(line);
        if (ev.type === 'pc_request') {
          send({ type: 'pc_request', text: '', data: { tool: ev.data.tool, args: ev.data.args } });
          servePcRequest(ev.data); // runs alongside the stream; the result goes back to the server
          continue;
        }
        send(ev);
      }
    }
  } catch (err) {
    if (err.name !== 'AbortError') send({ type: 'error', text: err.message, data: {} });
  } finally {
    streams.delete(id);
    send({ type: 'end' });
  }
  return true;
});

handle('chat:stop', async (id) => {
  streams.get(id)?.abort();
  return true;
});

handle('pc:get', async () => ({ ...pcSettings, platform: process.platform }));

handle('pc:set', async (next) => {
  const turningOn = next.enabled && !pcSettings.enabled;
  if (turningOn) {
    const r = await dialog.showMessageBox(win, {
      type: 'warning', title: 'JARVIS', message: 'Give JARVIS access to this computer?',
      detail: 'While you chat from this app, JARVIS can work with your files, open apps and websites, control volume, media, '
        + 'clipboard and screenshots, and (after you approve each one) run commands.\n\n'
        + 'It always asks before deleting, overwriting or running a command. Passwords, keys and browser data are off limits. '
        + 'Voice from your Raspberry Pis can never use this computer. You can turn this off at any time.',
      buttons: ['Turn on', 'Cancel'], defaultId: 1, cancelId: 1, noLink: true,
    });
    if (r.response !== 0) return { ...pcSettings, platform: process.platform };
  }
  for (const k of ['enabled', 'files', 'apps', 'controls', 'commands']) if (k in next) pcSettings[k] = !!next[k];
  if (next.approval === 'all' || next.approval === 'risky') pcSettings.approval = next.approval;
  savePcSettings();
  return { ...pcSettings, platform: process.platform };
});

handle('pc:activity', async () => {
  try {
    return fs.readFileSync(PC_LOG(), 'utf8').trim().split('\n').slice(-100).reverse().map((l) => JSON.parse(l));
  } catch { return []; }
});

handle('open:external', async (url) => {
  if (/^https:\/\/(github\.com|docs\.)/.test(url)) await shell.openExternal(url);
  return true;
});

// ---------- window ----------
function createWindow() {
  win = new BrowserWindow({
    width: 1200, height: 800, minWidth: 820, minHeight: 560,
    backgroundColor: '#0b1118', title: 'JARVIS',
    icon: path.join(__dirname, 'build', 'icon.png'),
    webPreferences: {
      preload: path.join(__dirname, 'preload.js'),
      contextIsolation: true, nodeIntegration: false, sandbox: true,
    },
  });
  win.webContents.setWindowOpenHandler(() => ({ action: 'deny' }));
  win.webContents.on('will-navigate', (e) => e.preventDefault());
  win.loadFile(path.join(__dirname, 'renderer', 'index.html'));
}

app.whenReady().then(() => {
  Menu.setApplicationMenu(process.platform === 'darwin' ? Menu.buildFromTemplate([
    { role: 'appMenu' }, { role: 'editMenu' }, { role: 'viewMenu' }, { role: 'windowMenu' },
  ]) : null);
  setupSession();
  setupPc();
  conn = loadConn();
  if (conn) pin(conn.host, conn.fingerprint);
  createWindow();
  app.on('activate', () => { if (BrowserWindow.getAllWindows().length === 0) createWindow(); });
});

app.on('window-all-closed', () => { if (process.platform !== 'darwin') app.quit(); });
