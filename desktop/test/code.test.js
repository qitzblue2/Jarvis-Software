'use strict';
const test = require('node:test');
const assert = require('node:assert');
const { parseCode, electronFingerprint } = require('../lib/code');

const fp = 'sha256:' + 'ab'.repeat(32);
const make = (o) => 'JARVIS1-' + Buffer.from(JSON.stringify(o)).toString('base64url');

test('parses a code from ./jarvis app code', () => {
  const c = parseCode(make({ u: 'https://51.79.124.195:8000', f: fp }));
  assert.deepStrictEqual(c, { url: 'https://51.79.124.195:8000', host: '51.79.124.195', fingerprint: fp });
});

test('tolerates spaces and line breaks from copy/paste', () => {
  const code = make({ u: 'https://10.0.0.2:8000', f: fp });
  assert.strictEqual(parseCode(' ' + code.slice(0, 20) + '\n' + code.slice(20) + ' ').host, '10.0.0.2');
});

test('refuses plain http, bad fingerprints and junk', () => {
  assert.throws(() => parseCode(make({ u: 'http://1.2.3.4:8000', f: fp })), /HTTPS/);
  assert.throws(() => parseCode(make({ u: 'https://1.2.3.4:8000', f: 'sha256:xyz' })), /fingerprint/);
  assert.throws(() => parseCode('hello'), /not a JARVIS/);
  assert.throws(() => parseCode('JARVIS1-%%%'), /damaged/);
});

test('converts the fingerprint to the form Electron reports', () => {
  assert.strictEqual(electronFingerprint('sha256:' + '00'.repeat(32)), 'sha256/' + Buffer.alloc(32).toString('base64'));
});
