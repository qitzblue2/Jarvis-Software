// Microphone recording (to 16 kHz WAV for the server) and spoken-reply playback.
'use strict';

class Recorder {
  constructor() { this.stream = null; this.ctx = null; this.chunks = []; this.rate = 48000; this.level = 0; }

  async start(deviceId) {
    this.stream = await navigator.mediaDevices.getUserMedia({
      audio: { deviceId: deviceId ? { exact: deviceId } : undefined, channelCount: 1,
               echoCancellation: true, noiseSuppression: true, autoGainControl: true },
    });
    this.ctx = new AudioContext();
    this.rate = this.ctx.sampleRate;
    const src = this.ctx.createMediaStreamSource(this.stream);
    const proc = this.ctx.createScriptProcessor(4096, 1, 1);
    this.chunks = [];
    proc.onaudioprocess = (e) => {
      const d = e.inputBuffer.getChannelData(0);
      this.chunks.push(new Float32Array(d));
      let sum = 0;
      for (let i = 0; i < d.length; i += 16) sum += d[i] * d[i];
      this.level = Math.sqrt(sum / (d.length / 16));
    };
    src.connect(proc);
    proc.connect(this.ctx.destination);
    this.proc = proc;
  }

  // Stops and returns a 16 kHz mono 16-bit WAV (Uint8Array) plus its length in seconds.
  async stop() {
    this.proc?.disconnect();
    this.stream?.getTracks().forEach((t) => t.stop());
    await this.ctx?.close();
    const n = this.chunks.reduce((a, c) => a + c.length, 0);
    const all = new Float32Array(n);
    let o = 0;
    for (const c of this.chunks) { all.set(c, o); o += c.length; }
    const pcm = downsample(all, this.rate, 16000);
    return { wav: encodeWav(pcm, 16000), seconds: pcm.length / 16000 };
  }
}

function downsample(input, from, to) {
  if (from === to) return floatTo16(input);
  const ratio = from / to;
  const out = new Int16Array(Math.floor(input.length / ratio));
  for (let i = 0; i < out.length; i++) {
    const start = Math.floor(i * ratio), end = Math.min(input.length, Math.floor((i + 1) * ratio));
    let sum = 0;
    for (let j = start; j < end; j++) sum += input[j];
    const v = Math.max(-1, Math.min(1, sum / Math.max(1, end - start)));
    out[i] = v < 0 ? v * 0x8000 : v * 0x7fff;
  }
  return out;
}

function floatTo16(f) {
  const out = new Int16Array(f.length);
  for (let i = 0; i < f.length; i++) { const v = Math.max(-1, Math.min(1, f[i])); out[i] = v < 0 ? v * 0x8000 : v * 0x7fff; }
  return out;
}

function encodeWav(pcm, rate) {
  const buf = new ArrayBuffer(44 + pcm.length * 2);
  const v = new DataView(buf);
  const w = (o, s) => { for (let i = 0; i < s.length; i++) v.setUint8(o + i, s.charCodeAt(i)); };
  w(0, 'RIFF'); v.setUint32(4, 36 + pcm.length * 2, true); w(8, 'WAVE'); w(12, 'fmt ');
  v.setUint32(16, 16, true); v.setUint16(20, 1, true); v.setUint16(22, 1, true); v.setUint32(24, rate, true);
  v.setUint32(28, rate * 2, true); v.setUint16(32, 2, true); v.setUint16(34, 16, true); w(36, 'data');
  v.setUint32(40, pcm.length * 2, true);
  new Int16Array(buf, 44).set(pcm);
  return new Uint8Array(buf);
}

// Speaks sentences one after another as they arrive, so JARVIS starts talking early.
class Speaker {
  constructor() { this.queue = []; this.playing = false; this.audio = null; this.gen = 0; }

  say(text) {
    const t = text.trim();
    if (!t) return;
    const gen = this.gen;
    const p = window.jarvis.speak(t);  // fetch audio immediately, play in order
    this.queue.push({ p, gen });
    this._next();
  }

  stop() {
    this.gen++;
    this.queue = [];
    if (this.audio) { this.audio.pause(); this.audio = null; }
    this.playing = false;
  }

  async _next() {
    if (this.playing || !this.queue.length) return;
    this.playing = true;
    const { p, gen } = this.queue.shift();
    try {
      const r = await p;
      if (r.ok && gen === this.gen) {
        const url = URL.createObjectURL(new Blob([r.data], { type: 'audio/wav' }));
        this.audio = new Audio(url);
        await new Promise((res) => { this.audio.onended = res; this.audio.onerror = res; this.audio.play().catch(res); });
        URL.revokeObjectURL(url);
      }
    } finally {
      this.playing = false;
      this._next();
    }
  }
}

// Splits streamed text into sentences for the speaker.
class Sentences {
  constructor(onSentence) { this.buf = ''; this.on = onSentence; }
  feed(t) {
    this.buf += t;
    let m;
    while ((m = this.buf.match(/^([\s\S]*?[.!?])(\s+)/))) {
      this.on(m[1]);
      this.buf = this.buf.slice(m[0].length);
    }
  }
  flush() { if (this.buf.trim()) this.on(this.buf); this.buf = ''; }
}

window.Recorder = Recorder;
window.Speaker = Speaker;
window.Sentences = Sentences;
window.encodeWav = encodeWav;
