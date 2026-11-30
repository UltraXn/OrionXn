from __future__ import annotations

from functools import lru_cache

import numpy as np

_STEREO_16K_GROUP_BYTES = 12  # 3 stereo 16-bit frames (3 * 2 channels * 2 bytes)
_MAX_INT16 = 32767.0
_PCM_SCALE = 32768.0


def pcm_48k_stereo_to_16k_mono_float32(pcm_bytes: bytes) -> np.ndarray:
    """Convierte PCM s16le 48kHz estéreo a float32 16kHz mono en [-1.0, 1.0]."""
    if not pcm_bytes:
        return np.empty(0, dtype=np.float32)
    usable = len(pcm_bytes) - (len(pcm_bytes) % _STEREO_16K_GROUP_BYTES)
    if usable <= 0:
        return np.empty(0, dtype=np.float32)
    raw = np.frombuffer(pcm_bytes[:usable], dtype="<i2").astype(np.float32)
    mono_16k = raw.reshape(-1, 3, 2).mean(axis=(1, 2)) / _PCM_SCALE
    return mono_16k.astype(np.float32, copy=False)


def pcm_48k_stereo_to_16k_mono_int16(pcm_bytes: bytes) -> bytes:
    """Convierte PCM s16le 48kHz estéreo a bytes PCM s16le 16kHz mono."""
    mono_f32 = pcm_48k_stereo_to_16k_mono_float32(pcm_bytes)
    if mono_f32.size == 0:
        return b""
    clipped = np.clip(mono_f32, -1.0, 1.0) * _MAX_INT16
    return clipped.astype("<i2").tobytes()


def truncate_audio_to_last_n_seconds(
    audio_array: np.ndarray,
    n_seconds: int = 8,
    sample_rate: int = 16000,
) -> np.ndarray:
    """Conserva los últimos n_seconds a la derecha o aplica zero-padding al inicio (izquierda)."""
    target_len = max(1, int(n_seconds * sample_rate))
    arr = np.asarray(audio_array, dtype=np.float32).reshape(-1)
    if arr.size == 0:
        return np.zeros(target_len, dtype=np.float32)
    if arr.size >= target_len:
        return arr[-target_len:].astype(np.float32, copy=False)
    pad_len = target_len - arr.size
    return np.pad(arr, (pad_len, 0), mode="constant", constant_values=0.0).astype(np.float32, copy=False)


def _hz_to_slaney_mel(freqs: np.ndarray) -> np.ndarray:
    f_sp = 200.0 / 3.0
    min_log_hz = 1000.0
    min_log_mel = min_log_hz / f_sp
    logstep = np.log(6.4) / 27.0
    linear = freqs / f_sp
    safe_freqs = np.maximum(freqs, min_log_hz)
    logarithmic = min_log_mel + np.log(safe_freqs / min_log_hz) / logstep
    return np.where(freqs >= min_log_hz, logarithmic, linear)


def _slaney_mel_to_hz(mels: np.ndarray) -> np.ndarray:
    f_sp = 200.0 / 3.0
    min_log_hz = 1000.0
    min_log_mel = min_log_hz / f_sp
    logstep = np.log(6.4) / 27.0
    linear = f_sp * mels
    logarithmic = min_log_hz * np.exp(logstep * np.maximum(mels - min_log_mel, 0.0))
    return np.where(mels >= min_log_mel, logarithmic, linear)


@lru_cache(maxsize=4)
def build_slaney_mel_filterbank(
    num_fft_bins: int = 201,
    num_mels: int = 80,
    sample_rate: int = 16000,
    f_min: float = 0.0,
    f_max: float = 8000.0,
) -> np.ndarray:
    """Construye banco de filtros Mel Slaney (área normalizada) compatible con WhisperFeatureExtractor."""
    mel_min = _hz_to_slaney_mel(np.asarray(f_min, dtype=np.float64))
    mel_max = _hz_to_slaney_mel(np.asarray(f_max, dtype=np.float64))
    mel_pts = np.linspace(mel_min, mel_max, num_mels + 2, dtype=np.float64)
    filter_freqs = _slaney_mel_to_hz(mel_pts)

    fft_freqs = np.linspace(0.0, float(sample_rate) / 2.0, num_fft_bins, dtype=np.float64)
    f_diff = np.diff(filter_freqs)
    slopes = filter_freqs[None, :] - fft_freqs[:, None]
    down_slopes = (-slopes[:, :-2]) / f_diff[:-1][None, :]
    up_slopes = slopes[:, 2:] / f_diff[1:][None, :]

    fb = np.maximum(0.0, np.minimum(down_slopes, up_slopes))
    enorm = 2.0 / (filter_freqs[2 : num_mels + 2] - filter_freqs[:num_mels])
    fb *= enorm[None, :]
    out = fb.astype(np.float32)
    out.setflags(write=False)
    return out


@lru_cache(maxsize=2)
def _periodic_hann_window(n_fft: int) -> np.ndarray:
    win = np.hanning(n_fft + 1)[:-1].astype(np.float64)
    win.setflags(write=False)
    return win


def compute_whisper_log_mel_features(audio_16k: np.ndarray, chunk_seconds: int = 8) -> np.ndarray:
    """Extrae tensores log-mel (1, 80, 800) float32 compatibles con pipecat-ai/smart-turn v3.2."""
    arr = np.asarray(audio_16k, dtype=np.float32).reshape(-1)
    if arr.size > 0:
        arr = np.nan_to_num(arr, nan=0.0, posinf=1.0, neginf=-1.0)
        peak = float(np.max(np.abs(arr)))
        if peak > 1.0:
            arr = arr / peak

    padded = truncate_audio_to_last_n_seconds(arr, n_seconds=chunk_seconds, sample_rate=16000)
    mean = float(np.mean(padded))
    var = float(np.var(padded))
    normed = ((padded - mean) / np.sqrt(var + 1e-7)).astype(np.float64, copy=False)

    n_fft = 400
    hop_length = 160
    reflected = np.pad(normed, (n_fft // 2, n_fft // 2), mode="reflect")
    frames = np.lib.stride_tricks.sliding_window_view(reflected, n_fft)[::hop_length]
    windowed = frames * _periodic_hann_window(n_fft)[None, :]

    spectrum = np.fft.rfft(windowed, axis=-1)
    power_spec = (np.abs(spectrum) ** 2).T[:, :-1]  # (201, 800)

    filterbank = build_slaney_mel_filterbank(
        num_fft_bins=n_fft // 2 + 1,
        num_mels=80,
        sample_rate=16000,
        f_min=0.0,
        f_max=8000.0,
    ).astype(np.float64, copy=False)

    mel_spec = filterbank.T @ power_spec
    log_spec = np.log10(np.maximum(mel_spec, 1e-10))
    log_spec = np.maximum(log_spec, log_spec.max() - 8.0)
    log_spec = (log_spec + 4.0) / 4.0
    return log_spec[None, :, :].astype(np.float32)
