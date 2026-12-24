// Connection codes from `./jarvis app code`: JARVIS1-<base64url JSON {u: url, f: "sha256:<hex>"}>
'use strict';

function parseCode(code) {
  const s = String(code || '').trim().replace(/\s+/g, '');
  if (!s.startsWith('JARVIS1-')) throw new Error('That is not a JARVIS connection code (it starts with JARVIS1-).');
  let obj;
  try {
    obj = JSON.parse(Buffer.from(s.slice(8), 'base64url').toString('utf8'));
  } catch {
    throw new Error('The connection code is damaged. Copy it again from the server.');
  }
  const url = new URL(obj.u);
  if (url.protocol !== 'https:') throw new Error('The server must use HTTPS. Run ./jarvis app enable on it.');
  if (!/^sha256:[0-9a-f]{64}$/.test(obj.f || '')) throw new Error('The connection code has no valid certificate fingerprint.');
  return { url: url.origin, host: url.hostname, fingerprint: obj.f };
}

// Electron reports certificates as "sha256/<base64 of the DER hash>"; the server prints "sha256:<hex>".
function electronFingerprint(fp) {
  return 'sha256/' + Buffer.from(fp.slice(7), 'hex').toString('base64');
}

module.exports = { parseCode, electronFingerprint };
