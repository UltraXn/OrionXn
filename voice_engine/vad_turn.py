from __future__ import annotations

import contextlib
import hashlib
import logging
import os
import tempfile
import threading
import time
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, Optional, Set, Tuple

import numpy as np

import config
from voice_engine.audio_utils import (
    compute_whisper_log_mel_features,
    pcm_48k_stereo_to_16k_mono_float32,
)

logger = logging.getLogger("orionXn.voice_engine.vad_turn")

try:
    import onnxruntime as ort
except ImportError:
    ort = None  # type: ignore[assignment]

VOICE_MODEL_DIR = Path(getattr(config, "BASE_DIR", Path(__file__).resolve().parents[1])) / "models" / "voice"

SILERO_VAD_FILENAME = "silero_vad.onnx"
SILERO_VAD_URL = "https://github.com/snakers4/silero-vad/raw/v5.1.2/src/silero_vad/data/silero_vad.onnx"
SILERO_VAD_SHA256 = "2623a2953f6ff3d2c1e61740c6cdb7168133479b267dfef114a4a3cc5bdd788f"

SMART_TURN_FILENAME = "smart-turn-v3.2-cpu.onnx"
SMART_TURN_URL = "https://huggingface.co/pipecat-ai/smart-turn-v3/resolve/main/smart-turn-v3.2-cpu.onnx"
SMART_TURN_SHA256 = "2bb026316b14a660486a75b1733cd3fbab8c2fd0314dc9af7be49f8cca967e4f"


def _compute_file_sha256(file_path: Path) -> str:
    h = hashlib.sha256()
    with file_path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def _ensure_pinned_onnx_model(
    model_dir: Optional[Path],
    filename: str,
    url: str,
    expected_sha256: str,
    *,
    auto_download: bool = False,
) -> Optional[Path]:
    target_dir = Path(model_dir) if model_dir is not None else VOICE_MODEL_DIR
    target_path = target_dir / filename
    expected_lower = expected_sha256.lower()

    if target_path.exists():
        try:
            if _compute_file_sha256(target_path).lower() == expected_lower:
                return target_path
            logger.warning(f"Digest SHA-256 inválido para modelo ONNX existente: {target_path}")
        except OSError as e:
            logger.warning(f"No se pudo leer modelo ONNX {target_path}: {e}")

    if not auto_download:
        return None

    if not url.startswith("https://"):
        logger.error(f"URL insegura rechazada para descarga ONNX: {url}")
        return None

    target_dir.mkdir(parents=True, exist_ok=True)
    tmp_path: Optional[Path] = None
    try:
        fd, tmp_name = tempfile.mkstemp(prefix=f"{filename}.", suffix=".tmp", dir=str(target_dir))
        os.close(fd)
        tmp_path = Path(tmp_name)

        hasher = hashlib.sha256()
        with urllib.request.urlopen(url, timeout=15) as resp, tmp_path.open("wb") as out_fh:  # noqa: S310
            while True:
                chunk = resp.read(65536)
                if not chunk:
                    break
                hasher.update(chunk)
                out_fh.write(chunk)

        if hasher.hexdigest().lower() != expected_lower:
            logger.error(f"SHA-256 mismatch descargando {filename}; descartando temporal.")
            with contextlib.suppress(OSError):
                tmp_path.unlink(missing_ok=True)
            return None

        os.replace(tmp_path, target_path)
        tmp_path = None
        return target_path
    except Exception as e:
        logger.warning(f"Error descargando modelo ONNX {filename}: {e}")
        return None
    finally:
        if tmp_path is not None:
            with contextlib.suppress(OSError):
                tmp_path.unlink(missing_ok=True)


def ensure_silero_vad_model(model_dir: Optional[Path] = None, auto_download: bool = False) -> Optional[Path]:
    """Valida o descarga atómicamente el modelo pineado de Silero VAD v5.1.2."""
    return _ensure_pinned_onnx_model(
        model_dir,
        SILERO_VAD_FILENAME,
        SILERO_VAD_URL,
        SILERO_VAD_SHA256,
        auto_download=auto_download,
    )


def ensure_smart_turn_model(model_dir: Optional[Path] = None, auto_download: bool = False) -> Optional[Path]:
    """Valida o descarga atómicamente el modelo pineado de pipecat-ai/smart-turn v3.2."""
    return _ensure_pinned_onnx_model(
        model_dir,
        SMART_TURN_FILENAME,
        SMART_TURN_URL,
        SMART_TURN_SHA256,
        auto_download=auto_download,
    )


def _create_ort_session(model_path: Optional[Path]) -> Any:
    if ort is None or model_path is None:
        return None
    path = Path(model_path)
    if not path.is_file():
        return None
    try:
        opts = ort.SessionOptions()
        opts.intra_op_num_threads = 1
        opts.inter_op_num_threads = 1
        return ort.InferenceSession(str(path), sess_options=opts, providers=["CPUExecutionProvider"])
    except Exception as e:
        logger.warning(f"No se pudo inicializar sesión ONNX desde {path}: {e}")
        return None


class SileroVadOnnx:
    """Detector de actividad vocal por ventana Silero v5.1.2 con estado por hablante y fallback RMS."""

    def __init__(self, model_path: Optional[Path] = None, session: Any = None):
        if session is not None:
            self._session = session
        else:
            target = Path(model_path) if model_path is not None else (VOICE_MODEL_DIR / SILERO_VAD_FILENAME)
            self._session = _create_ort_session(target)
        self.is_onnx_loaded: bool = self._session is not None
        self._lock = threading.Lock()
        self._states: Dict[int, np.ndarray] = {}
        self._contexts: Dict[int, np.ndarray] = {}

    @property
    def backend_name(self) -> str:
        return "silero_onnx" if self.is_onnx_loaded else "rms_fallback"

    @staticmethod
    def _rms_fallback_score(chunk: np.ndarray) -> float:
        if chunk.size == 0:
            return 0.0
        clean = np.nan_to_num(chunk, nan=0.0, posinf=1.0, neginf=-1.0)
        rms = float(np.sqrt(np.mean(np.square(clean))))
        if not np.isfinite(rms):
            return 0.0
        return min(1.0, rms / 0.05)

    def predict_chunk(self, uid: int, audio_512: np.ndarray) -> float:
        chunk = np.asarray(audio_512, dtype=np.float32).reshape(-1)
        if chunk.size < 512:
            chunk = np.pad(chunk, (0, 512 - chunk.size), mode="constant")
        elif chunk.size > 512:
            chunk = chunk[-512:]

        if not self.is_onnx_loaded or self._session is None:
            return self._rms_fallback_score(chunk)

        try:
            with self._lock:
                state = self._states.get(uid)
                if state is None:
                    state = np.zeros((2, 1, 128), dtype=np.float32)
                ctx = self._contexts.get(uid)
                if ctx is None:
                    ctx = np.zeros(64, dtype=np.float32)

                inp = np.concatenate([ctx, chunk])[None, :].astype(np.float32, copy=False)
                sr = np.array(16000, dtype=np.int64)
                outputs = self._session.run(None, {"input": inp, "state": state, "sr": sr})
                prob = float(np.asarray(outputs[0]).reshape(-1)[0])
                if len(outputs) > 1 and outputs[1] is not None:
                    self._states[uid] = np.asarray(outputs[1], dtype=np.float32)
                self._contexts[uid] = chunk[-64:].copy()
                return prob if np.isfinite(prob) else self._rms_fallback_score(chunk)
        except Exception as e:
            logger.warning(f"Error en inferencia Silero ONNX (fallback RMS): {e}")
            self.is_onnx_loaded = False
            return self._rms_fallback_score(chunk)

    def reset_user(self, uid: int) -> None:
        with self._lock:
            self._states.pop(uid, None)
            self._contexts.pop(uid, None)


class SmartTurnV3Onnx:
    """Clasificador semántico de fin de turno pipecat-ai/smart-turn v3.2 sobre ONNX."""

    def __init__(
        self,
        model_path: Optional[Path] = None,
        session: Any = None,
        threshold: float = 0.50,
    ):
        self.threshold = float(threshold)
        if session is not None:
            self._session = session
        else:
            target = Path(model_path) if model_path is not None else (VOICE_MODEL_DIR / SMART_TURN_FILENAME)
            self._session = _create_ort_session(target)
        self.is_onnx_loaded: bool = self._session is not None
        self._lock = threading.Lock()

    @property
    def backend_name(self) -> str:
        return "smart_turn_v3" if self.is_onnx_loaded else "silero_only"

    def predict_complete(self, audio_16k_f32: np.ndarray) -> Tuple[bool, float]:
        if not self.is_onnx_loaded or self._session is None:
            return True, 1.0
        try:
            feats = compute_whisper_log_mel_features(audio_16k_f32)
            with self._lock:
                outputs = self._session.run(None, {"input_features": feats})
            prob = float(np.asarray(outputs[0]).reshape(-1)[0])
            if not np.isfinite(prob):
                return True, 1.0
            return (prob > self.threshold), prob
        except Exception as e:
            logger.warning(f"Error en inferencia SmartTurn ONNX (fallback silero_only): {e}")
            self.is_onnx_loaded = False
            return True, 1.0


@dataclass
class VadFrameResult:
    chunk_evaluated: bool
    is_speech: bool
    probability: float
    rms_int16: float
    should_barge_in: bool
    keep_forwarding: bool
    pre_roll_pcm: bytes = b""


class VadTurnDetector:
    """Coordina frames PCM de Discord, Silero VAD v5 y latch sostenido de barge-in por hablante."""

    def __init__(
        self,
        vad: Optional[SileroVadOnnx] = None,
        speech_threshold: float = 0.5,
        barge_in_enabled: bool = True,
        barge_in_prob: float = 0.65,
        barge_in_rms_floor: int = 450,
        barge_in_frames: int = 5,
        pre_roll_max_bytes: int = 48_000,
    ):
        self.vad = vad if vad is not None else SileroVadOnnx()
        self.speech_threshold = float(speech_threshold)
        self.barge_in_enabled = bool(barge_in_enabled)
        self.barge_in_prob = float(barge_in_prob)
        self.barge_in_rms_floor = int(barge_in_rms_floor)
        self.barge_in_frames = int(barge_in_frames)
        self.pre_roll_max_bytes = int(pre_roll_max_bytes)

        self._lock = threading.Lock()
        self._pcm_16k_tails: Dict[int, np.ndarray] = {}
        self._raw_pre_roll: Dict[int, bytearray] = {}
        self._barge_in_streaks: Dict[int, int] = {}
        self._barge_in_active_uids: Set[int] = set()

    def upgrade_vad(self, new_vad: SileroVadOnnx) -> None:
        with self._lock:
            self.vad = new_vad
            self._pcm_16k_tails.clear()

    def reset_user(self, uid: int) -> None:
        with self._lock:
            self._pcm_16k_tails.pop(uid, None)
            self._raw_pre_roll.pop(uid, None)
            self._barge_in_streaks.pop(uid, None)
            self._barge_in_active_uids.discard(uid)
            self.vad.reset_user(uid)

    def _append_pre_roll(self, uid: int, pcm_48k_stereo: bytes) -> bytearray:
        ring = self._raw_pre_roll.get(uid)
        if ring is None:
            ring = bytearray()
            self._raw_pre_roll[uid] = ring
        ring.extend(pcm_48k_stereo)
        excess = len(ring) - self.pre_roll_max_bytes
        if excess > 0:
            del ring[:excess]
        return ring

    def ingest_packet(
        self,
        uid: int,
        pcm_48k_stereo: bytes,
        is_bot_playing: bool = False,
        now: Optional[float] = None,
    ) -> VadFrameResult:
        _ = now if now is not None else time.time()
        f32_pkt = pcm_48k_stereo_to_16k_mono_float32(pcm_48k_stereo)
        pkt_rms = float(np.sqrt(np.mean(np.square(f32_pkt))) * 32767.0) if f32_pkt.size > 0 else 0.0

        with self._lock:
            ring = self._append_pre_roll(uid, pcm_48k_stereo)
            if not is_bot_playing:
                self._barge_in_active_uids.discard(uid)
                self._barge_in_streaks[uid] = 0

            prev_tail = self._pcm_16k_tails.get(uid)
            combined = f32_pkt if prev_tail is None or prev_tail.size == 0 else np.concatenate([prev_tail, f32_pkt])

            if combined.size < 512:
                self._pcm_16k_tails[uid] = combined
                return VadFrameResult(
                    chunk_evaluated=False,
                    is_speech=False,
                    probability=0.0,
                    rms_int16=pkt_rms,
                    should_barge_in=False,
                    keep_forwarding=(uid in self._barge_in_active_uids),
                    pre_roll_pcm=b"",
                )

            pos = 0
            any_speech = False
            max_prob = 0.0
            max_chunk_rms = 0.0
            should_barge_in = False
            pre_roll_pcm = b""
            streak = self._barge_in_streaks.get(uid, 0)

            while pos + 512 <= combined.size:
                chunk = combined[pos : pos + 512]
                pos += 512
                prob = self.vad.predict_chunk(uid, chunk)
                chunk_rms = float(np.sqrt(np.mean(np.square(chunk))) * 32767.0)
                if prob > max_prob:
                    max_prob = prob
                if chunk_rms > max_chunk_rms:
                    max_chunk_rms = chunk_rms
                if prob >= self.speech_threshold:
                    any_speech = True

                if is_bot_playing and self.barge_in_enabled and uid not in self._barge_in_active_uids:
                    if prob >= self.barge_in_prob and chunk_rms >= self.barge_in_rms_floor:
                        streak += 1
                        if streak >= self.barge_in_frames:
                            self._barge_in_active_uids.add(uid)
                            should_barge_in = True
                            pre_roll_pcm = bytes(ring[-self.pre_roll_max_bytes :])
                            ring.clear()
                    else:
                        streak = 0

            self._pcm_16k_tails[uid] = combined[pos:].copy()
            self._barge_in_streaks[uid] = streak
            return VadFrameResult(
                chunk_evaluated=True,
                is_speech=any_speech,
                probability=max_prob,
                rms_int16=max_chunk_rms if max_chunk_rms > 0.0 else pkt_rms,
                should_barge_in=should_barge_in,
                keep_forwarding=(uid in self._barge_in_active_uids),
                pre_roll_pcm=pre_roll_pcm,
            )
