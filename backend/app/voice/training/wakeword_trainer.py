"""Train your OWN "Hey JARVIS" wake-word model - no non-commercial license attached.

Pipeline (all local):
  1. Synthesize thousands of positive clips ("hey jarvis") with freely-licensed multi-speaker
     Piper voices (VCTK 109 speakers, LibriTTS-R 904 speakers, ...), varying speed and timbre.
  2. Synthesize negatives: sound-alike phrases ("hey travis", "hey harvest") + ordinary sentences.
     Optionally add YOUR recordings of normal room audio (TV, music, talking) with --negatives-dir.
  3. Augment: background noise at random SNR, random gain, random timing.
  4. Compute openWakeWord's shared speech embeddings (Apache-2.0 feature models).
  5. Train a small neural network in pure NumPy and export it to ONNX (built node-by-node here).

The result (data/wakeword/hey_jarvis.onnx) is a normal openWakeWord model.
Honest note: the official models were trained on ~thousands of hours of negative audio. A model
trained on synthetic data only will have more false triggers; adding 30-60 min of your own room
audio via --negatives-dir and raising the threshold helps a lot.
"""

from __future__ import annotations

import json
import random
import time
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from app.core import paths

from ..audio import TARGET_SR, read_wav, resample
from ..wakeword import ensure_feature_models, wakeword_dir

CLIP_S = 2.0
CLIP = int(CLIP_S * TARGET_SR)
N_FRAMES, N_FEAT = 16, 96

POSITIVE_TEXTS = ["hey jarvis", "hey, jarvis", "hey jarvis.", "hey jarvis!", "hey jarvis?", "hay jarvis"]
CONFUSABLES = [
    "hey travis", "hey charvis", "hey davis", "hey harvest", "hey jarvie", "hey service", "hey jars",
    "a jar of this", "hey there", "hey you", "jarvis", "hey jealous", "hey nervous", "hey marvin",
    "hey carpets", "hey jasmine", "hey darling", "hey jaws", "harvest", "service", "hey arvis",
    "hey jack", "hey java", "pay jarvis", "they starve us",
]
WORDS = ("the a time what is weather today lights turn on off music play stop server status open close "
         "kitchen please thank you dinner morning evening good night computer phone message call later "
         "remember forget tomorrow meeting coffee window door garden car drive home work battery helmet "
         "temperature degrees cold warm minutes hours start finish again maybe really sure okay yes no").split()

TRAIN_VOICES = ["en_GB-vctk-medium", "en_US-libritts_r-medium", "en_GB-aru-medium",
                "en_GB-northern_english_male-medium", "en_US-bryce-medium", "en_US-kristin-medium",
                "en_US-john-medium", "en_US-norman-medium", "en_US-mike-medium", "en_US-hifi_tts_92-medium",
                "en_US-ljspeech-high", "en_GB-alba-medium", "en_GB-southern_english_female-low",
                "en_US-sam-medium", "en_US-kathleen-low"]
HOLDOUT_VOICES = ["en_US-joe-medium", "en_GB-cori-high"]  # never used in training -> honest test


@dataclass
class TrainConfig:
    positives: int = 1500
    negatives: int = 4000
    epochs: int = 60
    hidden: int = 64
    lr: float = 1e-3
    seed: int = 1234
    negatives_dir: Path | None = None
    out: Path | None = None


def _random_sentence(rng: random.Random) -> str:
    return " ".join(rng.choice(WORDS) for _ in range(rng.randint(2, 7)))


class _Synth:
    def __init__(self, voice_ids: list[str]) -> None:
        from ..tts import Speaker

        self.speakers = [Speaker(v) for v in voice_ids]

    def clip(self, text: str, rng: random.Random) -> np.ndarray:
        sp = rng.choice(self.speakers)
        spk = rng.randrange(sp.num_speakers) if sp.num_speakers > 1 else None
        res = sp.synthesize(text, speaker_id=spk, length_scale=rng.uniform(0.8, 1.3),
                            noise_scale=rng.uniform(0.4, 0.9), noise_w_scale=rng.uniform(0.5, 1.0))
        x, sr = read_wav(res.wav_bytes)
        # speed+pitch perturbation: pretend the audio had a slightly different sample rate
        fake_sr = int(sr * rng.uniform(0.9, 1.1))
        return resample(x, fake_sr)


def _noise(n: int, rng: np.random.Generator) -> np.ndarray:
    kind = rng.integers(3)
    w = rng.standard_normal(n).astype(np.float32)
    if kind == 1:  # pink-ish
        w = np.cumsum(w)
        w -= np.convolve(w, np.ones(400) / 400, mode="same")
    elif kind == 2:  # hum
        t = np.arange(n) / TARGET_SR
        w = np.sin(2 * np.pi * rng.choice([50, 60]) * t) + 0.3 * w
    return w / (np.abs(w).max() + 1e-6)


def _place(speech: np.ndarray, rng: np.random.Generator, positive: bool, bg: list[np.ndarray]) -> np.ndarray:
    out = np.zeros(CLIP, dtype=np.float32)
    s = speech.astype(np.float32)[: CLIP - 1600]
    if positive:  # wake word should END near the end of the 2 s window (what the detector sees live)
        end = CLIP - int(rng.uniform(0.05, 0.35) * TARGET_SR)
        start = max(0, end - len(s))
    else:
        start = int(rng.integers(0, max(1, CLIP - len(s))))
    out[start:start + len(s)] = s[: CLIP - start]
    gain = 10 ** (rng.uniform(-12, 3) / 20)
    out *= gain
    if bg and rng.random() < 0.5:
        b = bg[int(rng.integers(len(bg)))]
        if len(b) > CLIP:
            off = int(rng.integers(0, len(b) - CLIP))
            noise = b[off:off + CLIP].astype(np.float32) / 32768.0
        else:
            noise = np.resize(b, CLIP).astype(np.float32) / 32768.0
    else:
        noise = _noise(CLIP, rng)
    sig_rms = np.sqrt(np.mean(out ** 2)) + 1e-6
    snr = rng.uniform(5, 30)
    noise *= sig_rms / (np.sqrt(np.mean(noise ** 2)) + 1e-6) / (10 ** (snr / 20))
    y = out + noise
    peak = np.abs(y).max()
    if peak > 32000:
        y *= 32000 / peak
    return y.astype(np.int16)


def _load_background(d: Path | None) -> list[np.ndarray]:
    if not d:
        return []
    clips = []
    for f in sorted(d.glob("*.wav")):
        x, sr = read_wav(f)
        clips.append(resample(x, sr))
    if not clips:
        raise FileNotFoundError(f"no .wav files in {d}")
    return clips


def _embed(clips: np.ndarray) -> np.ndarray:
    from openwakeword.utils import AudioFeatures

    mel, emb = ensure_feature_models()
    feats = AudioFeatures(melspec_model_path=mel, embedding_model_path=emb, inference_framework="onnx")
    e = feats.embed_clips(clips, batch_size=64)
    if e.shape[1] < N_FRAMES:
        raise RuntimeError(f"clips too short for {N_FRAMES} feature frames")
    return e[:, -N_FRAMES:, :].astype(np.float32)


# ---------------- tiny MLP in numpy ----------------


class MLP:
    def __init__(self, n_in: int, hidden: int, rng: np.random.Generator) -> None:
        self.W1 = (rng.standard_normal((n_in, hidden)) * np.sqrt(2 / n_in)).astype(np.float32)
        self.b1 = np.zeros(hidden, np.float32)
        self.W2 = (rng.standard_normal((hidden, 1)) * np.sqrt(1 / hidden)).astype(np.float32)
        self.b2 = np.zeros(1, np.float32)
        self.params = [self.W1, self.b1, self.W2, self.b2]
        self.m = [np.zeros_like(p) for p in self.params]
        self.v = [np.zeros_like(p) for p in self.params]
        self.t = 0

    def forward(self, x: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        h = np.maximum(0, x @ self.W1 + self.b1)
        z = h @ self.W2 + self.b2
        return 1 / (1 + np.exp(-np.clip(z, -30, 30))), h

    def step(self, x: np.ndarray, y: np.ndarray, w: np.ndarray, lr: float, l2: float = 1e-3) -> float:
        p, h = self.forward(x)
        p = p[:, 0]
        loss = float(-np.mean(w * (y * np.log(p + 1e-7) + (1 - y) * np.log(1 - p + 1e-7))))
        dz = (w * (p - y) / len(y))[:, None].astype(np.float32)
        gW2 = h.T @ dz + l2 * self.W2
        gb2 = dz.sum(0)
        dh = (dz @ self.W2.T) * (h > 0)
        gW1 = x.T @ dh + l2 * self.W1
        gb1 = dh.sum(0)
        self.t += 1
        for i, g in enumerate([gW1, gb1, gW2, gb2]):
            self.m[i] = 0.9 * self.m[i] + 0.1 * g
            self.v[i] = 0.999 * self.v[i] + 0.001 * g * g
            mh = self.m[i] / (1 - 0.9 ** self.t)
            vh = self.v[i] / (1 - 0.999 ** self.t)
            self.params[i] -= (lr * mh / (np.sqrt(vh) + 1e-8)).astype(np.float32)
        return loss


def export_onnx(model: MLP, mean: np.ndarray, std: np.ndarray, out: Path) -> None:
    """Build the ONNX graph by hand: input [1,16,96] -> normalize -> MLP -> sigmoid -> [1,1]."""
    import onnx
    from onnx import TensorProto, helper, numpy_helper

    inits = [
        numpy_helper.from_array(mean.astype(np.float32), "mean"),
        numpy_helper.from_array(std.astype(np.float32), "std"),
        numpy_helper.from_array(model.W1, "W1"), numpy_helper.from_array(model.b1, "b1"),
        numpy_helper.from_array(model.W2, "W2"), numpy_helper.from_array(model.b2, "b2"),
    ]
    nodes = [
        helper.make_node("Flatten", ["input"], ["flat"], axis=1),
        helper.make_node("Sub", ["flat", "mean"], ["centered"]),
        helper.make_node("Div", ["centered", "std"], ["normed"]),
        helper.make_node("Gemm", ["normed", "W1", "b1"], ["h_pre"]),
        helper.make_node("Relu", ["h_pre"], ["h"]),
        helper.make_node("Gemm", ["h", "W2", "b2"], ["logit"]),
        helper.make_node("Sigmoid", ["logit"], ["output"]),
    ]
    graph = helper.make_graph(
        nodes, "jarvis_hey_jarvis",
        [helper.make_tensor_value_info("input", TensorProto.FLOAT, [1, N_FRAMES, N_FEAT])],
        [helper.make_tensor_value_info("output", TensorProto.FLOAT, [1, 1])],
        inits,
    )
    m = helper.make_model(graph, producer_name="jarvis-wakeword-trainer",
                          opset_imports=[helper.make_opsetid("", 13)])
    m.ir_version = 8
    onnx.checker.check_model(m)
    out.parent.mkdir(parents=True, exist_ok=True)
    onnx.save(m, str(out))


def _metrics(p: np.ndarray, y: np.ndarray, thr: float) -> dict[str, float]:
    pos, neg = y == 1, y == 0
    return {"recall": float((p[pos] >= thr).mean()) if pos.any() else float("nan"),
            "false_accept_rate": float((p[neg] >= thr).mean()) if neg.any() else float("nan")}


def train(cfg: TrainConfig, log=print) -> dict:  # noqa: ANN001
    t_start = time.time()
    rng_py, rng = random.Random(cfg.seed), np.random.default_rng(cfg.seed)
    bg = _load_background(cfg.negatives_dir)
    log(f"Loading {len(TRAIN_VOICES)} training voices (downloads on first run)…")
    synth = _Synth(TRAIN_VOICES)

    def make(n: int, positive: bool, s: _Synth, label: str) -> tuple[np.ndarray, list[str]]:
        out = np.zeros((n, CLIP), np.int16)
        kinds: list[str] = []
        for i in range(n):
            if positive:
                text, kind = rng_py.choice(POSITIVE_TEXTS), "positive"
            else:
                r = rng_py.random()
                kind = "confusable" if r < 0.4 else ("background" if r < 0.48 else "speech")
                text = rng_py.choice(CONFUSABLES) if kind == "confusable" else _random_sentence(rng_py)
            if kind == "background":
                out[i] = _place(np.zeros(1, np.int16), rng, False, bg)
            else:
                out[i] = _place(s.clip(text, rng_py), rng, positive, bg)
            kinds.append(kind)
            if (i + 1) % 250 == 0:
                log(f"  {label}: {i + 1}/{n}")
        return out, kinds

    log(f"Synthesizing {cfg.positives} positive and {cfg.negatives} negative clips…")
    Xp, _ = make(cfg.positives, True, synth, "positives")
    Xn, _ = make(cfg.negatives, False, synth, "negatives")
    log("Computing speech embeddings…")
    Fp, Fn = _embed(Xp), _embed(Xn)
    X = np.concatenate([Fp, Fn]).reshape(len(Fp) + len(Fn), -1)
    y = np.concatenate([np.ones(len(Fp)), np.zeros(len(Fn))]).astype(np.float32)
    idx = rng.permutation(len(y))
    X, y = X[idx], y[idx]
    n_val = len(y) // 5
    Xv, yv, Xt, yt = X[:n_val], y[:n_val], X[n_val:], y[n_val:]
    mean, std = Xt.mean(0), Xt.std(0) + 1e-5
    norm = lambda a: (a - mean) / std  # noqa: E731
    model = MLP(X.shape[1], cfg.hidden, rng)
    # Penalize false accepts more than misses: a wake word that triggers on TV is worse.
    w_pos, w_neg = 1.0, 2.0 * yt.sum() / max(1.0, (1 - yt).sum())
    weights = np.where(yt == 1, w_pos, w_neg).astype(np.float32)
    log(f"Training ({cfg.epochs} epochs)…")
    Xtn, Xvn = norm(Xt).astype(np.float32), norm(Xv).astype(np.float32)
    best, best_params = -1e9, [p.copy() for p in model.params]
    for ep in range(cfg.epochs):
        order = rng.permutation(len(yt))
        losses = [model.step(Xtn[order[i:i + 128]], yt[order[i:i + 128]], weights[order[i:i + 128]], cfg.lr)
                  for i in range(0, len(yt), 128)]
        if (ep + 1) % 5 == 0:
            m = _metrics(model.forward(Xvn)[0][:, 0], yv, 0.5)
            score = m["recall"] - 5 * m["false_accept_rate"]
            if score > best:
                best, best_params = score, [p.copy() for p in model.params]
            log(f"  epoch {ep + 1:>3}: loss {np.mean(losses):.4f}  val recall {m['recall']:.3f}  "
                f"val false-accept {m['false_accept_rate']:.4f}")
    for p, b in zip(model.params, best_params, strict=True):
        p[...] = b  # keep the best checkpoint, not the last
    out = cfg.out or wakeword_dir() / "hey_jarvis.onnx"
    export_onnx(model, mean, std, out)

    log("Testing on voices never seen in training…")
    hold = _Synth(HOLDOUT_VOICES)
    hp_clips, _ = make(150, True, hold, "holdout positives")
    hn_clips, hn_kinds = make(400, False, hold, "holdout negatives")
    Hp = _embed(hp_clips).reshape(len(hp_clips), -1)
    Hn = _embed(hn_clips).reshape(len(hn_clips), -1)
    kinds = np.array(hn_kinds)
    import onnxruntime as ort

    sess = ort.InferenceSession(str(out), providers=["CPUExecutionProvider"])
    def run(a: np.ndarray) -> np.ndarray:
        return np.array([sess.run(None, {"input": r.reshape(1, N_FRAMES, N_FEAT)})[0][0, 0] for r in a])
    ph, pn = run(Hp), run(Hn)
    report = {
        "model": str(out), "trained_at": time.strftime("%Y-%m-%d %H:%M:%S"), "seconds": round(time.time() - t_start),
        "train_clips": {"positive": cfg.positives, "negative": cfg.negatives,
                        "own_background_files": len(bg)},
        "validation_at_0.5": _metrics(model.forward(norm(Xv).astype(np.float32))[0][:, 0], yv, 0.5),
        "holdout_voices": HOLDOUT_VOICES,
        "holdout": {str(t): {"recall": round(float((ph >= t).mean()), 3),
                             **{f"false_accept_{k}": round(float((pn[kinds == k] >= t).mean()), 3)
                                for k in ("confusable", "speech", "background") if (kinds == k).any()}}
                    for t in (0.3, 0.5, 0.7, 0.9)},
        "license": "Yours. Trained from CC-BY/CC-BY-SA/public-domain voices; feature models Apache-2.0.",
    }
    report_path = out.with_suffix(".report.json")
    report_path.write_text(json.dumps(report, indent=2))
    log(f"✓ Saved {out}\n  report: {report_path}")
    return report


def default_paths() -> Path:
    return paths.data_dir() / "wakeword"
