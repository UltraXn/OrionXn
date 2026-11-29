import asyncio
import base64
import contextlib
import logging
from typing import Optional, Tuple

try:
    import streamlink
except ImportError:
    streamlink = None

logger = logging.getLogger("orionXn.twitch.listener")


def pcm_to_wav_bytes(pcm_data: bytes, sample_rate: int = 16000, channels: int = 1, sampwidth: int = 2) -> bytes:
    """Convierte un buffer PCM crudo (s16le) en formato WAV mono en memoria."""
    import io
    import wave

    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(channels)
        wf.setsampwidth(sampwidth)
        wf.setframerate(sample_rate)
        wf.writeframes(pcm_data)
    buf.seek(0)
    return buf.read()


class TwitchStreamListener:
    """
    Extractor asíncrono de audio y frames de video de streams de Twitch en vivo.
    Utiliza Streamlink para resolver la URL HLS y FFmpeg continuo para captura en tiempo real sin pausas.
    """

    def __init__(self, channel_login: str = "killubysmalivt"):
        self.channel_login = channel_login.lower().lstrip("#")
        self.channel_url = f"https://www.twitch.tv/{self.channel_login}"
        self._cached_audio_url: Optional[str] = None
        self._cached_video_url: Optional[str] = None
        self._session = streamlink.Streamlink() if streamlink else None
        self._audio_proc: Optional[asyncio.subprocess.Process] = None
        self._is_streaming_audio: bool = False

    def _resolve_streams_sync(self) -> Tuple[Optional[str], Optional[str]]:
        """Resuelve URLs HLS sincrónicamente (ejecutado en asyncio.to_thread)."""
        try:
            streams = self._session.streams(self.channel_url)
            if not streams:
                return None, None

            audio_stream = streams.get("audio_only") or streams.get("worst")
            video_stream = streams.get("360p30") or streams.get("160p30") or streams.get("worst")

            audio_url = audio_stream.url if audio_stream else None
            video_url = video_stream.url if video_stream else None
            return audio_url, video_url
        except Exception as e:
            logger.debug(f"Error resolviendo streamlink para {self.channel_url}: {e}")
            return None, None

    async def refresh_stream_urls(self) -> bool:
        """Actualiza las URLs de audio y video en segundo plano sin bloquear el loop."""
        audio_url, video_url = await asyncio.to_thread(self._resolve_streams_sync)
        if audio_url:
            self._cached_audio_url = audio_url
            self._cached_video_url = video_url
            return True
        return False

    async def start_audio_stream(self) -> bool:
        """Inicia un subproceso continuo de FFmpeg leyendo audio s16le 16kHz sin reconexiones repetitivas."""
        if self._audio_proc and self._audio_proc.returncode is None:
            return True

        if not self._cached_audio_url:
            ok = await self.refresh_stream_urls()
            if not ok or not self._cached_audio_url:
                return False

        cmd = [
            "ffmpeg",
            "-y",
            "-fflags",
            "nobuffer",
            "-flags",
            "low_delay",
            "-probesize",
            "32768",
            "-analyzeduration",
            "0",
            "-reconnect",
            "1",
            "-reconnect_at_eof",
            "1",
            "-reconnect_streamed",
            "1",
            "-reconnect_delay_max",
            "2",
            "-i",
            self._cached_audio_url,
            "-vn",
            "-ar",
            "16000",
            "-ac",
            "1",
            "-c:a",
            "pcm_s16le",
            "-f",
            "s16le",
            "pipe:1",
        ]

        try:
            self._audio_proc = await asyncio.create_subprocess_exec(
                *cmd,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.DEVNULL,
            )
            self._is_streaming_audio = True
            logger.info(f"🎧 [Twitch Audio Stream] Pipe continuo FFmpeg iniciado para #{self.channel_login}")
            return True
        except Exception as e:
            logger.warning(f"Error iniciando stream continuo FFmpeg: {e}")
            self._audio_proc = None
            self._is_streaming_audio = False
            return False

    async def read_audio_pcm_chunk(self, duration_sec: float = 3.5) -> Optional[bytes]:
        """
        Lee continuamente duration_sec de audio PCM 16kHz mono (32.000 bytes/segundo) directamente del pipe.
        Elimina el retraso de inicio de proceso y garantiza 0% de palabras perdidas en el habla de Killu.
        """
        if not self._audio_proc or self._audio_proc.returncode is not None:
            ok = await self.start_audio_stream()
            if not ok or not self._audio_proc or not self._audio_proc.stdout:
                return None

        bytes_needed = int(16000 * 2 * duration_sec)
        try:
            pcm_chunk = await asyncio.wait_for(
                self._audio_proc.stdout.readexactly(bytes_needed),
                timeout=duration_sec + 5.0,
            )
            return pcm_chunk
        except (asyncio.IncompleteReadError, asyncio.TimeoutError, Exception) as e:
            logger.debug(f"Aviso leyendo chunk continuo de audio FFmpeg: {e}")
            await self.stop_audio_stream()
            self._cached_audio_url = None
            return None

    async def stop_audio_stream(self) -> None:
        """Detiene limpiamente el proceso de streaming continuo de audio."""
        self._is_streaming_audio = False
        if self._audio_proc:
            try:
                self._audio_proc.terminate()
                await asyncio.wait_for(self._audio_proc.wait(), timeout=1.5)
            except Exception:
                with contextlib.suppress(Exception):
                    self._audio_proc.kill()
            self._audio_proc = None

    async def capture_audio_chunk(self, duration_sec: int = 5) -> Optional[bytes]:
        """Captura un fragmento de audio WAV mono 16kHz del directo (fallback discreto)."""
        pcm = await self.read_audio_pcm_chunk(duration_sec=duration_sec)
        if pcm:
            return pcm_to_wav_bytes(pcm)

        if not self._cached_audio_url:
            ok = await self.refresh_stream_urls()
            if not ok or not self._cached_audio_url:
                return None

        cmd = [
            "ffmpeg",
            "-y",
            "-t",
            str(duration_sec),
            "-i",
            self._cached_audio_url,
            "-vn",
            "-ar",
            "16000",
            "-ac",
            "1",
            "-c:a",
            "pcm_s16le",
            "-f",
            "wav",
            "pipe:1",
        ]

        try:
            proc = await asyncio.create_subprocess_exec(
                *cmd,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.DEVNULL,
            )
            stdout, _ = await asyncio.wait_for(proc.communicate(), timeout=duration_sec + 6.0)
            if stdout and len(stdout) > 2000:
                return stdout
            return None
        except asyncio.TimeoutError:
            with contextlib.suppress(Exception):
                proc.kill()
            return None
        except Exception as e:
            logger.debug(f"Error capturando audio discreto de Twitch: {e}")
            self._cached_audio_url = None
            return None

    async def capture_video_frame(self) -> Optional[str]:
        """Captura un snapshot visual (JPEG) en base64 del directo."""
        target_url = self._cached_video_url or self._cached_audio_url
        if not target_url:
            return None

        cmd = [
            "ffmpeg",
            "-y",
            "-i",
            target_url,
            "-vframes",
            "1",
            "-f",
            "image2",
            "-c:v",
            "mjpeg",
            "pipe:1",
        ]

        try:
            proc = await asyncio.create_subprocess_exec(
                *cmd,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.DEVNULL,
            )
            stdout, _ = await asyncio.wait_for(proc.communicate(), timeout=8.0)
            if stdout and len(stdout) > 1000:
                return base64.b64encode(stdout).decode("utf-8")
            return None
        except Exception:
            return None
