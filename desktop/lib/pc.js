// "Access to this computer": runs the pc_* tool requests that the JARVIS server sends down a chat.
// Everything is decided HERE, on the user's computer: the user's settings, the hard limits below
// and a native popup (not the chat window) before anything risky. The server can only ask.
'use strict';

const fs = require('node:fs');
const fsp = require('node:fs/promises');
const os = require('node:os');
const path = require('node:path');
const { spawn } = require('node:child_process');

const CATEGORY = {
  pc_list_folder: 'files', pc_find_files: 'files', pc_read_file: 'files', pc_write_file: 'files',
  pc_make_folder: 'files', pc_move: 'files', pc_delete: 'files', pc_open: 'apps', pc_control: 'controls',
  pc_run_command: 'commands',
};
const DEFAULTS = { enabled: false, files: true, apps: true, controls: true, commands: true, approval: 'risky' };
const MAX_READ = 200 * 1024;
const EXECUTABLE = /\.(exe|msi|bat|cmd|com|ps1|vbs|vbe|js|jse|wsf|scr|lnk|reg|jar|sh|command|app|pkg|dmg|appimage|deb|run)$/i;
const SECRET_FILE = /(^|[\\/])(id_(rsa|dsa|ecdsa|ed25519)[^\\/]*|\.env(\.[^\\/]*)?|\.netrc|\.git-credentials|\.npmrc|\.pypirc|[^\\/]*\.(pem|key|kdbx|pfx|p12|keychain|keychain-db))$/i;

// Commands that are refused outright, even if the user would click Allow: they wreck disks, boot,
// security or the firewall, or need admin rights (do those yourself).
const DENY_COMMANDS = [
  [/\bformat(-volume)?\s+[a-z]:|\b(format-volume|diskpart|mkfs|fdisk|parted|wipefs|clear-disk|initialize-disk)\b/i, 'disk formatting/partitioning'],
  [/\bdd\b[^|]*\bof=\/dev\//i, 'writing to a raw disk'],
  [/\brm\s+(-[a-z]*\s+)*(-[a-z]*r[a-z]*|--recursive)\b[^|;&]*\s(\/|~|\$HOME|\/\*|[a-z]:\\?)(\s|$)/i, 'deleting a whole drive or home folder'],
  [/remove-item\b[^|;&]*-recurse[^|;&]*\s(['"]?[a-z]:\\?['"]?|~|\$home|\$env:userprofile)(\s|$)/i, 'deleting a whole drive or home folder'],
  [/\b(bcdedit|bootrec|efibootmgr|grub-install|update-grub)\b/i, 'boot configuration'],
  [/\b(vssadmin\s+delete|wbadmin\s+delete|cipher\s+\/w)/i, 'deleting backups or wiping free space'],
  [/\b(netsh\s+(adv)?firewall|set-netfirewall|new-netfirewallrule|ufw|iptables|nft\s|pfctl)\b/i, 'firewall changes'],
  [/\bset-mppreference\b|\bdisable(realtime|behavior)monitoring|\bsetenforce\b|\bspctl\s+--master-disable\b|\bcsrutil\b/i, 'turning off security protection'],
  [/\breg(\.exe)?\s+(delete|add)\s+hklm|remove-item\b[^|;&]*hklm:/i, 'changing system-wide registry'],
  [/\b(sudo|runas|doas|pkexec)\b|\bsu\s+-|-verb\s+runas/i, 'admin rights (run admin commands yourself)'],
  [/\b(iwr|irm|invoke-webrequest|invoke-restmethod|curl|wget)\b[^|]*\|\s*(iex|invoke-expression|sh|bash|zsh|python)\b/i, 'downloading and running a script'],
  [/:\(\)\s*\{\s*:\|:&\s*\};:/, 'fork bomb'],
];

function createPc(env) {
  // env: { platform, home, folders: {desktop,...}, appData, localAppData, userData, settings(),
  //        confirm(title, detail) -> Promise<bool>, log(entry), electron: {shell, clipboard, Notification,
  //        desktopCapturer, screen}, exec(file, args, opts) (optional, for tests) }
  const P = env.platform; // 'win32' | 'darwin' | 'linux'
  const pathMod = P === 'win32' ? path.win32 : path.posix;
  const ci = P !== 'linux'; // Windows and macOS file systems ignore case
  const norm = (p) => { const n = pathMod.normalize(p).replace(/[\\/]+$/, ''); return ci ? n.toLowerCase() : n; };
  const under = (p, dir) => { const a = norm(p); const b = norm(dir); return a === b || a.startsWith(b + pathMod.sep); };
  const home = env.home;

  const H = (...x) => pathMod.join(home, ...x);
  const secretDirs = [
    H('.ssh'), H('.aws'), H('.gnupg'), H('.kube'), H('.docker'), H('.azure'), H('.password-store'),
    H('.config', 'gcloud'), env.userData,
  ];
  if (P === 'win32') {
    const ad = env.appData || H('AppData', 'Roaming'); const lad = env.localAppData || H('AppData', 'Local');
    secretDirs.push(pathMod.join(ad, 'Microsoft', 'Credentials'), pathMod.join(ad, 'Microsoft', 'Protect'),
      pathMod.join(lad, 'Microsoft', 'Credentials'), pathMod.join(lad, 'Google', 'Chrome', 'User Data'),
      pathMod.join(lad, 'Microsoft', 'Edge', 'User Data'), pathMod.join(lad, 'BraveSoftware'),
      pathMod.join(ad, 'Mozilla', 'Firefox', 'Profiles'), pathMod.join(ad, 'Opera Software'));
  } else if (P === 'darwin') {
    secretDirs.push(H('Library', 'Keychains'), H('Library', 'Cookies'), H('Library', 'Application Support', 'Google', 'Chrome'),
      H('Library', 'Application Support', 'Firefox'), H('Library', 'Application Support', 'Microsoft Edge'),
      H('Library', 'Application Support', 'BraveSoftware'));
  } else {
    secretDirs.push(H('.config', 'google-chrome'), H('.config', 'chromium'), H('.mozilla'),
      H('.local', 'share', 'keyrings'), H('.config', 'BraveSoftware'), H('.config', 'microsoft-edge'));
  }
  const systemDirs = P === 'win32'
    ? ['C:\\Windows', 'C:\\Program Files', 'C:\\Program Files (x86)', 'C:\\ProgramData', 'C:\\$Recycle.Bin', 'C:\\Recovery', 'C:\\Boot']
    : P === 'darwin'
      ? ['/System', '/Library', '/Applications', '/usr', '/bin', '/sbin', '/etc', '/private', '/var', '/Volumes', '/cores']
      : ['/usr', '/bin', '/sbin', '/etc', '/boot', '/lib', '/lib32', '/lib64', '/var', '/proc', '/sys', '/dev', '/opt', '/root', '/snap', '/run'];
  const keepDirs = [home, ...Object.values(env.folders || {})]; // never delete/move these themselves

  // ---------- paths ----------
  function resolve(input) {
    let p = String(input || '').trim().replace(/^["']|["']$/g, '');
    if (!p) throw new Error('no path given');
    p = p.replace(/^~(?=$|[\\/])/, home).replace(/%userprofile%|\$env:userprofile|\$home\b/ig, home);
    if (P !== 'win32') p = p.replace(/\\/g, '/');
    if (!pathMod.isAbsolute(p)) {
      const [first, ...rest] = p.split(/[\\/]/);
      const known = Object.entries(env.folders || {}).find(([k]) => k.toLowerCase() === first.toLowerCase());
      p = known ? pathMod.join(known[1], ...rest) : pathMod.join(home, p);
    }
    return pathMod.resolve(p);
  }

  function check(p, mode) { // mode: read | write | remove
    if (secretDirs.some((d) => d && under(p, d)) || SECRET_FILE.test(p)) {
      throw new Error(`${p} holds passwords or keys, so JARVIS isn't allowed to touch it`);
    }
    if (mode !== 'read') {
      if (systemDirs.some((d) => under(p, d))) throw new Error(`${p} is a system folder; JARVIS only changes your own files`);
      if (norm(p) === norm(pathMod.parse(p).root)) {
        throw new Error('JARVIS won\'t change the root of a drive');
      }
    }
    if (mode === 'remove' && keepDirs.some((d) => d && norm(d) === norm(p))) {
      throw new Error(`${p} is one of your main folders; JARVIS won't move or delete it`);
    }
    return p;
  }

  const exists = (p) => fs.existsSync(p);
  const size = (n) => (n < 1024 ? `${n} B` : n < 1048576 ? `${(n / 1024).toFixed(1)} KB` : `${(n / 1048576).toFixed(1)} MB`);

  // ---------- approval ----------
  async function approve(risky, title, detail) {
    const s = env.settings();
    if (!risky && s.approval !== 'all') return true;
    return env.confirm(title, detail);
  }
  const declined = { ok: false, message: 'the user declined this on their computer (nothing was done)' };

  // ---------- run a program without a shell ----------
  function exec(file, args, { timeout = 15000, input, cwd } = {}) {
    if (env.exec) return env.exec(file, args, { timeout, input, cwd });
    return new Promise((res) => {
      let out = ''; let done = false;
      const child = spawn(file, args, { cwd: cwd || home, windowsHide: true, timeout, env: process.env });
      const add = (d) => { if (out.length < 65536) out += d.toString(); };
      child.stdout.on('data', add); child.stderr.on('data', add);
      child.on('error', (e) => { if (!done) { done = true; res({ code: -1, out: e.message }); } });
      child.on('close', (code, sig) => { if (!done) { done = true; res({ code: sig ? -1 : code, out, killed: !!sig }); } });
      if (input !== undefined) child.stdin.end(input); else child.stdin.end();
    });
  }
  const ps = (script, opts) => exec('powershell.exe', ['-NoProfile', '-NonInteractive', '-ExecutionPolicy', 'Bypass', '-Command', script], opts);

  // ---------- files ----------
  async function listFolder({ path: p }) {
    const dir = check(resolve(p), 'read');
    const entries = await fsp.readdir(dir, { withFileTypes: true });
    const rows = [];
    for (const e of entries.slice(0, 300)) {
      if (e.isDirectory()) { rows.push(`[folder] ${e.name}`); continue; }
      let s = ''; try { s = size((await fsp.stat(pathMod.join(dir, e.name))).size); } catch { /* unreadable */ }
      rows.push(`${e.name}${s ? ` (${s})` : ''}`);
    }
    const more = entries.length > 300 ? `\n…and ${entries.length - 300} more` : '';
    return { ok: true, message: `${dir} has ${entries.length} item(s):\n${rows.join('\n')}${more}`, data: { path: dir, count: entries.length } };
  }

  async function findFiles({ name, folder }) {
    const root = check(resolve(folder || home), 'read');
    const q = name.toLowerCase().replace(/^\*|\*$/g, '');
    const skip = /^(node_modules|\.git|\$recycle\.bin|appdata|library|\.cache|\.npm|\.venv|venv|__pycache__|windows|program files.*|system volume information)$/i;
    const found = []; const queue = [[root, 0]]; let seen = 0; const t0 = Date.now();
    while (queue.length && found.length < 40 && seen < 60000 && Date.now() - t0 < 20000) {
      const [dir, depth] = queue.shift();
      let entries; try { entries = await fsp.readdir(dir, { withFileTypes: true }); } catch { continue; }
      for (const e of entries) {
        seen++;
        const full = pathMod.join(dir, e.name);
        if (secretDirs.some((d) => d && under(full, d))) continue;
        if (e.name.toLowerCase().includes(q)) found.push(e.isDirectory() ? `[folder] ${full}` : full);
        if (e.isDirectory() && depth < 8 && !e.name.startsWith('.') && !skip.test(e.name)) queue.push([full, depth + 1]);
      }
    }
    const partial = queue.length ? ' (searched the most likely places; say a folder to search deeper)' : '';
    if (!found.length) return { ok: true, message: `nothing named like "${name}" under ${root}${partial}`, data: { count: 0 } };
    return { ok: true, message: `found ${found.length} under ${root}${partial}:\n${found.join('\n')}`, data: { count: found.length } };
  }

  async function readFile({ path: p }) {
    const f = check(resolve(p), 'read');
    const st = await fsp.stat(f);
    if (st.isDirectory()) return listFolder({ path: f });
    if (st.size > MAX_READ) return { ok: false, message: `${f} is ${size(st.size)}; JARVIS reads text files up to ${size(MAX_READ)}` };
    const buf = await fsp.readFile(f);
    if (buf.includes(0)) return { ok: false, message: `${f} isn't a text file (JARVIS can read text files, not ${pathMod.extname(f) || 'binary'} files)` };
    return { ok: true, message: `contents of ${f}:\n${buf.toString('utf8')}`, data: { path: f } };
  }

  async function writeFile({ path: p, content, overwrite }) {
    const f = check(resolve(p), 'write');
    const there = exists(f);
    if (there && (await fsp.stat(f)).isDirectory()) return { ok: false, message: `${f} is a folder` };
    if (there && !overwrite) return { ok: false, message: `${f} already exists (ask to overwrite it, or pick another name)` };
    if (EXECUTABLE.test(f) && !(await env.confirm('JARVIS wants to create a program/script file', `${f}\n\n${content.slice(0, 1500)}`))) return declined;
    if (!(await approve(there, there ? 'JARVIS wants to overwrite a file' : 'JARVIS wants to create a file',
      `${f}${there ? '\n\nThe current contents will be replaced.' : ''}\n\n${content.slice(0, 600)}${content.length > 600 ? '…' : ''}`))) return declined;
    await fsp.mkdir(pathMod.dirname(f), { recursive: true });
    await fsp.writeFile(f, content, 'utf8');
    return { ok: true, message: `${there ? 'overwrote' : 'created'} ${f} (${size(Buffer.byteLength(content))})`, data: { path: f } };
  }

  async function makeFolder({ path: p }) {
    const d = check(resolve(p), 'write');
    if (exists(d)) return { ok: true, message: `${d} already exists`, data: { path: d } };
    if (!(await approve(false, 'JARVIS wants to create a folder', d))) return declined;
    await fsp.mkdir(d, { recursive: true });
    return { ok: true, message: `created folder ${d}`, data: { path: d } };
  }

  async function move({ source, destination, copy_only: copyOnly }) {
    const src = check(resolve(source), copyOnly ? 'read' : 'remove');
    let dst = check(resolve(destination), 'write');
    if (!exists(src)) return { ok: false, message: `${src} doesn't exist` };
    if (exists(dst) && (await fsp.stat(dst)).isDirectory()) dst = check(pathMod.join(dst, pathMod.basename(src)), 'write');
    if (exists(dst)) return { ok: false, message: `${dst} already exists (nothing was overwritten)` };
    if (!(await approve(false, `JARVIS wants to ${copyOnly ? 'copy' : 'move'} something`, `${src}\n→ ${dst}`))) return declined;
    await fsp.mkdir(pathMod.dirname(dst), { recursive: true });
    if (copyOnly) await fsp.cp(src, dst, { recursive: true, errorOnExist: true, force: false });
    else {
      try { await fsp.rename(src, dst); } catch (e) {
        if (e.code !== 'EXDEV') throw e; // other drive: copy, then remove the original
        await fsp.cp(src, dst, { recursive: true, errorOnExist: true, force: false });
        await fsp.rm(src, { recursive: true });
      }
    }
    return { ok: true, message: `${copyOnly ? 'copied' : 'moved'} ${src} → ${dst}`, data: { path: dst } };
  }

  async function del({ path: p }) {
    const f = check(resolve(p), 'remove');
    if (!exists(f)) return { ok: false, message: `${f} doesn't exist` };
    const st = await fsp.stat(f);
    let what = st.isDirectory() ? 'folder' : `file, ${size(st.size)}`;
    if (st.isDirectory()) { try { what = `folder with ${(await fsp.readdir(f)).length} item(s)`; } catch { /* keep */ } }
    if (!(await approve(true, 'JARVIS wants to delete something', `${f}\n(${what})\n\nIt goes to the ${P === 'darwin' ? 'Trash' : 'Recycle Bin'}, so you can get it back.`))) return declined;
    await env.electron.shell.trashItem(f);
    return { ok: true, message: `moved ${f} to the ${P === 'darwin' ? 'Trash' : 'Recycle Bin'}`, data: { path: f } };
  }

  // ---------- apps ----------
  let appCache = null;
  async function listApps() {
    if (appCache && Date.now() - appCache.t < 300000) return appCache.list;
    let list = [];
    if (P === 'win32') {
      const r = await ps('Get-StartApps | Select-Object Name,AppID | ConvertTo-Json -Compress', { timeout: 20000 });
      try { list = [].concat(JSON.parse(r.out)).map((a) => ({ name: a.Name, id: a.AppID })); } catch { list = []; }
    } else if (P === 'darwin') {
      for (const d of ['/Applications', '/System/Applications', '/System/Applications/Utilities', H('Applications')]) {
        try { for (const n of fs.readdirSync(d)) if (n.endsWith('.app')) list.push({ name: n.slice(0, -4), id: pathMod.join(d, n) }); } catch { /* missing */ }
      }
    } else {
      for (const d of ['/usr/share/applications', '/var/lib/flatpak/exports/share/applications', H('.local', 'share', 'applications')]) {
        let files = []; try { files = fs.readdirSync(d).filter((n) => n.endsWith('.desktop')); } catch { continue; }
        for (const n of files) {
          let nm = n.slice(0, -8);
          try { const m = /^Name=(.+)$/m.exec(fs.readFileSync(pathMod.join(d, n), 'utf8')); if (m) nm = m[1]; } catch { /* keep */ }
          list.push({ name: nm, id: n.slice(0, -8) });
        }
      }
    }
    appCache = { t: Date.now(), list };
    return list;
  }

  function bestApp(list, q) {
    const s = q.toLowerCase().replace(/\b(the|app|application|program)\b/g, '').trim();
    if (!s) return null;
    const score = (n) => { const x = n.toLowerCase(); return x === s ? 3 : x.startsWith(s) ? 2 : x.includes(s) ? 1 : 0; };
    return list.map((a) => [score(a.name), a]).filter(([sc]) => sc > 0).sort((a, b) => b[0] - a[0] || a[1].name.length - b[1].name.length)[0]?.[1] || null;
  }

  async function open({ target }) {
    const t = target.trim();
    if (/^(https?:\/\/|www\.)/i.test(t) || /^[\w-]+(\.[\w-]+)+(\/\S*)?$/.test(t) && !/\.(txt|md|pdf|docx?|xlsx?|png|jpe?g|csv|json)$/i.test(t) && !exists(resolve(t))) {
      const url = /^https?:\/\//i.test(t) ? t : `https://${t}`;
      if (!/^https?:\/\/[^\s"'<>]+$/i.test(url)) return { ok: false, message: 'that isn\'t a web address I can open' };
      if (!(await approve(false, 'JARVIS wants to open a website', url))) return declined;
      await env.electron.shell.openExternal(url);
      return { ok: true, message: `opened ${url} in your browser` };
    }
    const looksPath = /[\\/]/.test(t) || /^~/.test(t) || /\.\w{1,5}$/.test(t) || Object.keys(env.folders || {}).some((k) => k.toLowerCase() === t.toLowerCase());
    if (looksPath) {
      const f = check(resolve(t), 'read');
      if (!exists(f)) return { ok: false, message: `${f} doesn't exist` };
      if (!(await approve(EXECUTABLE.test(f), EXECUTABLE.test(f) ? 'JARVIS wants to run a program file' : 'JARVIS wants to open something', f))) return declined;
      const err = await env.electron.shell.openPath(f);
      return err ? { ok: false, message: `couldn't open ${f}: ${err}` } : { ok: true, message: `opened ${f}`, data: { path: f } };
    }
    const a = bestApp(await listApps(), t);
    if (!a) return { ok: false, message: `I couldn't find an app called "${t}" on this computer` };
    if (!(await approve(false, 'JARVIS wants to open an app', a.name))) return declined;
    let r;
    if (P === 'win32') r = await exec('explorer.exe', [`shell:AppsFolder\\${a.id}`], { timeout: 10000 });
    else if (P === 'darwin') r = await exec('open', ['-a', a.id], { timeout: 10000 });
    else { r = await exec('gtk-launch', [a.id], { timeout: 10000 }); if (r.code === -1) r = await exec('gio', ['launch', a.id], { timeout: 10000 }); }
    // explorer.exe returns 1 even when it worked
    if (r.code !== 0 && !(P === 'win32' && r.code === 1)) return { ok: false, message: `couldn't start ${a.name}: ${r.out.trim().slice(0, 300)}` };
    return { ok: true, message: `started ${a.name}` };
  }

  // ---------- controls ----------
  const VK = { volume_up: 175, volume_down: 174, mute: 173, play_pause: 179, next_track: 176, previous_track: 177 };
  async function keys(code, times = 1) {
    return ps(`$w = New-Object -ComObject WScript.Shell; 1..${times} | ForEach-Object { $w.SendKeys([char]${code}) }`, { timeout: 15000 });
  }

  async function control({ action, value }) {
    const E = env.electron;
    if (action === 'system_info') {
      let disk = '';
      try { const s = fs.statfsSync(home); disk = `, disk: ${size(s.bavail * s.bsize)} free of ${size(s.blocks * s.bsize)}`; } catch { /* old OS */ }
      const cpus = os.cpus();
      const up = os.uptime();
      return { ok: true, message: `${os.hostname()}: ${env.osName || os.type()} ${os.release()}, CPU ${cpus[0]?.model?.trim() || '?'} (${cpus.length} threads), ` +
        `memory ${size(os.totalmem() - os.freemem())} used of ${size(os.totalmem())}${disk}, up ${Math.floor(up / 3600)} h ${Math.floor((up % 3600) / 60)} min` };
    }
    if (action === 'clipboard_read') {
      const t = E.clipboard.readText();
      return { ok: true, message: t ? `clipboard text:\n${t.slice(0, 5000)}` : 'the clipboard has no text' };
    }
    if (action === 'clipboard_write') {
      if (!value) return { ok: false, message: 'no text given' };
      if (!(await approve(false, 'JARVIS wants to copy text to your clipboard', value.slice(0, 600)))) return declined;
      E.clipboard.writeText(value);
      return { ok: true, message: 'copied to the clipboard' };
    }
    if (action === 'notify') {
      if (!E.Notification.isSupported()) return { ok: false, message: 'notifications aren\'t available on this computer' };
      new E.Notification({ title: 'JARVIS', body: value || 'Hello' }).show();
      return { ok: true, message: 'notification shown' };
    }
    if (!(await approve(false, 'JARVIS wants to control your computer', `${action.replace(/_/g, ' ')} ${value}`.trim()))) return declined;
    if (action === 'screenshot') {
      const d = E.screen.getPrimaryDisplay();
      const sz = { width: Math.round(d.size.width * d.scaleFactor), height: Math.round(d.size.height * d.scaleFactor) };
      const src = (await E.desktopCapturer.getSources({ types: ['screen'], thumbnailSize: sz }))[0];
      if (!src || src.thumbnail.isEmpty()) return { ok: false, message: 'couldn\'t capture the screen' + (P === 'darwin' ? ' (allow Screen Recording for JARVIS in System Settings → Privacy)' : '') };
      const dir = pathMod.join(env.folders?.pictures || H('Pictures'), 'JARVIS screenshots');
      await fsp.mkdir(dir, { recursive: true });
      const f = pathMod.join(dir, `screenshot-${new Date().toISOString().replace(/[:.]/g, '-').slice(0, 19)}.png`);
      await fsp.writeFile(f, src.thumbnail.toPNG());
      return { ok: true, message: `screenshot saved to ${f} (JARVIS can't see images, only save them)`, data: { path: f } };
    }
    if (action === 'lock_screen') {
      const r = P === 'win32' ? await exec('rundll32.exe', ['user32.dll,LockWorkStation'])
        : P === 'darwin' ? await exec('pmset', ['displaysleepnow']) : await exec('loginctl', ['lock-session']);
      return r.code === 0 ? { ok: true, message: 'locked the screen' } : { ok: false, message: `couldn't lock: ${r.out.trim().slice(0, 200)}` };
    }
    const vol = Math.max(0, Math.min(100, parseInt(value, 10)));
    if (action === 'volume_set' && Number.isNaN(vol)) return { ok: false, message: 'give a volume from 0 to 100' };
    if (P === 'win32') {
      if (action === 'volume_set') {
        const r1 = await keys(VK.volume_down, 50); const r2 = vol >= 2 ? await keys(VK.volume_up, Math.round(vol / 2)) : r1;
        return r1.code === 0 && r2.code === 0 ? { ok: true, message: `volume set to about ${vol}%` } : { ok: false, message: 'couldn\'t change the volume' };
      }
      const r = await keys(VK[action], action.startsWith('volume') ? 5 : 1);
      return r.code === 0 ? { ok: true, message: `pressed ${action.replace(/_/g, ' ')}${action.startsWith('volume') ? ' (about 10%)' : ''}` } : { ok: false, message: r.out.trim().slice(0, 200) };
    }
    if (P === 'darwin') {
      const script = { volume_up: 'set volume output volume ((output volume of (get volume settings)) + 10)',
        volume_down: 'set volume output volume ((output volume of (get volume settings)) - 10)',
        volume_set: `set volume output volume ${vol}`, mute: 'set volume output muted (not (output muted of (get volume settings)))' }[action];
      if (!script) return { ok: false, message: `${action.replace(/_/g, ' ')} isn't supported on macOS yet` };
      const r = await exec('osascript', ['-e', script]);
      return r.code === 0 ? { ok: true, message: `${action.replace(/_/g, ' ')} done` } : { ok: false, message: r.out.trim().slice(0, 200) };
    }
    const cmd = { volume_up: ['pactl', ['set-sink-volume', '@DEFAULT_SINK@', '+10%']], volume_down: ['pactl', ['set-sink-volume', '@DEFAULT_SINK@', '-10%']],
      volume_set: ['pactl', ['set-sink-volume', '@DEFAULT_SINK@', `${vol}%`]], mute: ['pactl', ['set-sink-mute', '@DEFAULT_SINK@', 'toggle']],
      play_pause: ['playerctl', ['play-pause']], next_track: ['playerctl', ['next']], previous_track: ['playerctl', ['previous']] }[action];
    const r = await exec(cmd[0], cmd[1]);
    return r.code === 0 ? { ok: true, message: `${action.replace(/_/g, ' ')} done` } : { ok: false, message: `couldn't: ${r.out.trim().slice(0, 200) || cmd[0] + ' is not installed'}` };
  }

  // ---------- commands ----------
  async function runCommand({ command, reason }) {
    const c = command.trim();
    for (const [re, why] of DENY_COMMANDS) if (re.test(c)) return { ok: false, message: `refused on the user's computer: ${why} is never allowed from JARVIS` };
    const shellName = P === 'win32' ? 'PowerShell' : (process.env.SHELL || '/bin/bash');
    // Commands ALWAYS ask, whatever the approval setting.
    if (!(await env.confirm('JARVIS wants to run a command', `${c}\n\n${reason ? `Why: ${reason}\n` : ''}Runs in ${shellName} as you (not as admin), in ${home}. Stops after 60 seconds.`))) return declined;
    const r = P === 'win32'
      ? await ps(`[Console]::OutputEncoding=[Text.Encoding]::UTF8; ${c}`, { timeout: 60000 })
      : await exec(process.env.SHELL || '/bin/bash', ['-lc', c], { timeout: 60000 });
    const out = r.out.trim();
    const tail = out.length > 4000 ? `…${out.slice(-4000)}` : out;
    if (r.killed) return { ok: false, message: `stopped after 60 seconds. Output so far:\n${tail}`, data: { exit_code: -1 } };
    return { ok: r.code === 0, message: `exit code ${r.code}${tail ? `. Output:\n${tail}` : ' (no output)'}`, data: { exit_code: r.code } };
  }

  const HANDLERS = { pc_list_folder: listFolder, pc_find_files: findFiles, pc_read_file: readFile, pc_write_file: writeFile,
    pc_make_folder: makeFolder, pc_move: move, pc_delete: del, pc_open: open, pc_control: control, pc_run_command: runCommand };

  async function run(tool, args) {
    const s = env.settings();
    const t0 = Date.now();
    let res;
    try {
      if (!HANDLERS[tool]) res = { ok: false, message: `unknown tool ${tool}` };
      else if (!s.enabled) res = { ok: false, message: 'access to this computer is turned off in the JARVIS app' };
      else if (!s[CATEGORY[tool]]) res = { ok: false, message: `${CATEGORY[tool]} access is turned off in the JARVIS app` };
      else res = await HANDLERS[tool](args || {});
    } catch (e) {
      res = { ok: false, message: e.code === 'ENOENT' ? `not found: ${e.path || ''}` : e.code === 'EACCES' || e.code === 'EPERM' ? `no permission: ${e.path || e.message}` : e.message };
    }
    res.data = res.data || {};
    try { env.log({ t: new Date().toISOString(), tool, args: brief(args), ok: res.ok, message: res.message.slice(0, 300), ms: Date.now() - t0 }); } catch { /* logging must not break */ }
    return res;
  }

  return { run, resolve, check, bestApp, DENY_COMMANDS };
}

function brief(args) {
  const out = {};
  for (const [k, v] of Object.entries(args || {})) out[k] = typeof v === 'string' && v.length > 200 ? `${v.slice(0, 200)}…` : v;
  return out;
}

module.exports = { createPc, CATEGORY, DEFAULTS, DENY_COMMANDS };
