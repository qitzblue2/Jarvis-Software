import numpy as np
import pytest

from app.voice import voices
from app.voice.audio import Endpointer, read_wav, resample, to_wav_bytes


def test_curated_voices_exclude_restricted_licenses():
    bad = ("alan", "ryan", "semaine", "hfc_", "l2arctic", "lessac")
    assert not any(b in v.id for v in voices.CURATED for b in bad)
    assert all("NC" not in v.license and "reserved" not in v.license.lower() for v in voices.CURATED)


def test_download_refuses_non_curated(jarvis_env):
    with pytest.raises(ValueError):
        voices.download("en_GB-alan-low")


def test_default_voice_is_curated():
    from app.core.config import Settings

    assert Settings().voice_name in voices.BY_ID


def test_wav_roundtrip_and_resample():
    x = (np.sin(np.linspace(0, 100, 22050)) * 8000).astype(np.int16)
    y, sr = read_wav(to_wav_bytes(x, 22050))
    assert sr == 22050 and np.array_equal(x, y)
    assert len(resample(y, 22050, 16000)) == 16000


def test_endpointer_detects_end_of_speech():
    rng = np.random.default_rng(0)
    sr, ep = 16000, Endpointer()
    quiet = lambda n: (rng.standard_normal(n) * 30).astype(np.int16)  # noqa: E731
    loud = lambda n: (rng.standard_normal(n) * 6000).astype(np.int16)  # noqa: E731
    stream = np.concatenate([quiet(sr), loud(sr), quiet(sr * 2)])
    done_at = None
    for i in range(0, len(stream), ep.frame):
        if ep.push(stream[i:i + ep.frame]):
            done_at = i / sr
            break
    assert done_at is not None and 2.4 < done_at < 3.0


def test_endpointer_has_max_length():
    ep = Endpointer(max_s=1.0)
    loud = (np.random.default_rng(1).standard_normal(16000 * 3) * 6000).astype(np.int16)
    n = 0
    for i in range(0, len(loud), ep.frame):
        n += 1
        if ep.push(loud[i:i + ep.frame]):
            break
    assert n <= 34


def test_raw_audio_not_kept_by_default():
    from app.core.config import Settings

    assert Settings().keep_raw_audio is False


def test_exported_wakeword_model_loads_in_openwakeword(jarvis_env):
    pytest.importorskip("onnx")
    pytest.importorskip("openwakeword")
    import onnxruntime as ort

    from app.voice.training.wakeword_trainer import MLP, N_FEAT, N_FRAMES, export_onnx

    rng = np.random.default_rng(0)
    m = MLP(N_FRAMES * N_FEAT, 8, rng)
    out = jarvis_env / "ww.onnx"
    export_onnx(m, np.zeros(N_FRAMES * N_FEAT), np.ones(N_FRAMES * N_FEAT), out)
    sess = ort.InferenceSession(str(out), providers=["CPUExecutionProvider"])
    assert sess.get_inputs()[0].shape == [1, 16, 96] and sess.get_outputs()[0].shape == [1, 1]
    x = rng.standard_normal((1, 16, 96)).astype(np.float32)
    p = sess.run(None, {"input": x})[0][0, 0]
    ref = m.forward(x.reshape(1, -1))[0][0, 0]
    assert abs(p - ref) < 1e-4


def test_mlp_learns_separable_data():
    from app.voice.training.wakeword_trainer import MLP

    rng = np.random.default_rng(0)
    X = np.concatenate([rng.normal(1, 0.5, (200, 10)), rng.normal(-1, 0.5, (200, 10))]).astype(np.float32)
    y = np.concatenate([np.ones(200), np.zeros(200)]).astype(np.float32)
    m = MLP(10, 8, rng)
    for _ in range(200):
        m.step(X, y, np.ones(400, np.float32), 1e-2)
    assert ((m.forward(X)[0][:, 0] > 0.5) == (y == 1)).mean() > 0.97


@pytest.mark.slow
def test_tts_stt_roundtrip(jarvis_env):
    """Downloads a ~60 MB voice and a ~140 MB Whisper model on first run."""
    from app.voice.stt import Transcriber
    from app.voice.tts import Speaker

    try:
        sp = Speaker("en_GB-northern_english_male-medium")
        t = Transcriber("base.en")
    except Exception as exc:
        pytest.skip(f"models unavailable: {exc}")
    res = sp.synthesize("Turn on the workshop lights.")
    x, sr = read_wav(res.wav_bytes)
    text = t.transcribe(x, sr).text.lower()
    assert "workshop" in text and "lights" in text
    assert not list((jarvis_env / "data").rglob("*.wav")), "no audio may be written to disk"
