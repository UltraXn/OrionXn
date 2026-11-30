from __future__ import annotations

import asyncio
import contextlib
import io
import logging
import threading
from dataclasses import dataclass
from typing import Any, Callable, Optional

import discord

try:
    import edge_tts
except ImportError:
    edge_tts = None  # type: ignore[assignment]

logger = logging.getLogger("orionXn.voice_engine.tts_stream")


class BufferedAudioPipeStream(io.BufferedIOBase):
    """Stream binario thread-safe productor(async)->consumidor(FFmpeg reader thread)."""

    def __init__(self) -> None:
        self._cond = threading.Condition()
        self._buf = bytearray()
        self._finished = False
        self._closed = False

    @property
    def closed(self) -> bool:
        return self._closed

    def readable(self) -> bool:
        return True

    def writable(self) -> bool:
        return False

    def seekable(self) -> bool:
        return False

    def write_chunk(self, data: bytes) -> None:
        if not data:
            return
        with self._cond:
            if self._closed or self._finished:
                return
            self._buf.extend(data)
            self._cond.notify_all()

    def finish(self) -> None:
        with self._cond:
            self._finished = True
            self._cond.notify_all()

    def close(self) -> None:
        with self._cond:
            self._closed = True
            self._finished = True
            self._buf.clear()
            self._cond.notify_all()

    def read(self, size: Optional[int] = -1) -> bytes:
        req_size = -1 if size is None else int(size)
        if req_size == 0:
            return b""
        with self._cond:
            if self._closed:
                return b""
            if req_size < 0:
                while not self._finished and not self._closed:
                    self._cond.wait()
                if self._closed or not self._buf:
                    return b""
                out = bytes(self._buf)
                self._buf.clear()
                return out

            while not self._buf and not self._finished and not self._closed:
                self._cond.wait()
            if self._closed or not self._buf:
                return b""
            take = min(req_size, len(self._buf))
            out = bytes(self._buf[:take])
            del self._buf[:take]
            return out

    def read1(self, size: Optional[int] = -1) -> bytes:
        return self.read(size)


class ManagedFFmpegPCMAudio(discord.FFmpegPCMAudio):
    """Subclase de FFmpegPCMAudio que cierra handles snapshoteados y pipe writer sin ResourceWarning."""

    def __init__(
        self,
        source: BufferedAudioPipeStream | io.BufferedIOBase,
        *,
        before_options: str = "-f mp3",
        pipe: bool = True,
        **kwargs: Any,
    ) -> None:
        self._pipe_stream = source
        super().__init__(source, pipe=pipe, before_options=before_options, **kwargs)

    def cleanup(self) -> None:
        pipe_stream = getattr(self, "_pipe_stream", None)
        if pipe_stream is not None:
            with contextlib.suppress(Exception):
                pipe_stream.close()

        writer_thread = getattr(self, "_pipe_writer_thread", None)
        reader_thread = getattr(self, "_pipe_reader_thread", None)
        handles = (
            getattr(self, "_stdout", None),
            getattr(self, "_stdin", None),
            getattr(self, "_stderr", None),
        )
        try:
            super().cleanup()
        finally:
            for th in (writer_thread, reader_thread):
                if th is not None and th is not discord.utils.MISSING:
                    with contextlib.suppress(Exception):
                        th.join(timeout=0.5)
            for h in handles:
                if h is not None and h is not discord.utils.MISSING:
                    with contextlib.suppress(Exception):
                        h.close()


@dataclass
class StreamPlaybackSpec:
    """Especificación lazy de audio en streaming para construirse en _worker_loop."""

    pipe_stream: BufferedAudioPipeStream
    producer_task: Optional[asyncio.Task[Any]] = None

    def build_source(self) -> ManagedFFmpegPCMAudio:
        return ManagedFFmpegPCMAudio(self.pipe_stream, pipe=True, before_options="-f mp3")

    def close(self) -> None:
        task = self.producer_task
        if task is not None and not task.done():
            with contextlib.suppress(RuntimeError):
                if task is not asyncio.current_task():
                    task.cancel()
        self.pipe_stream.close()


@dataclass
class QueueAudioItem:
    """Elemento tipado único en GuildVoiceManager.queue."""

    payload: Any
    turn_id: int
    cleanup: bool = False
    on_first_play: Optional[Callable[[], None]] = None
    on_abort: Optional[Callable[[str], None]] = None


def _consume_producer_task_exception(task: asyncio.Task[Any]) -> None:
    if task.cancelled():
        return
    with contextlib.suppress(Exception):
        exc = task.exception()
        if exc is not None:
            logger.warning(f"Error en streaming productor EdgeTTS: {exc}")


async def synthesize_tts_stream_source(
    text: str,
    voice: str,
    rate: str = "+0%",
    pitch: str = "+0Hz",
    communicate_factory: Optional[Callable[..., Any]] = None,
) -> Optional[StreamPlaybackSpec]:
    """Inicia streaming EdgeTTS aguardando al primer chunk de audio antes de devolver StreamPlaybackSpec."""
    factory = communicate_factory or edge_tts.Communicate if edge_tts is not None or communicate_factory else None
    if factory is None:
        logger.error("edge-tts no está instalado.")
        return None

    pipe = BufferedAudioPipeStream()
    try:
        comm = factory(text, voice, rate=rate, pitch=pitch)
        stream_iter = comm.stream().__aiter__()
        first_audio: Optional[bytes] = None
        async for chunk in stream_iter:
            if chunk.get("type") == "audio" and chunk.get("data"):
                first_audio = chunk["data"]
                break

        if not first_audio:
            pipe.close()
            return None

        pipe.write_chunk(first_audio)

        async def _pump_remaining_audio() -> None:
            try:
                async for next_chunk in stream_iter:
                    if next_chunk.get("type") == "audio":
                        if data := next_chunk.get("data"):
                            pipe.write_chunk(data)
            finally:
                pipe.finish()

        producer_task = asyncio.create_task(_pump_remaining_audio())
        producer_task.add_done_callback(_consume_producer_task_exception)
        return StreamPlaybackSpec(pipe_stream=pipe, producer_task=producer_task)
    except Exception as e:
        logger.warning(f"Fallo iniciando streaming TTS: {e}")
        pipe.close()
        return None
