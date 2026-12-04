"""LiveTranscriber: one Gemini Live session used only for input transcription, with reconnect.

`connect(model=..., config=...)` must return an async context manager yielding a session with
`send_realtime_input(audio=Blob)`, `receive()` (an async iterator that ends after each
turn_complete, like google.genai's AsyncSession) and `close()`. In production it is
`client.aio.live.connect`; tests inject fakes.
"""
import asyncio
import logging
from collections import deque
from collections.abc import Awaitable, Callable

from google.genai import types

log = logging.getLogger(__name__)

SYSTEM_INSTRUCTION = "You are a silent transcriber. Never respond."
MIME = "audio/pcm;rate=16000"
BACKOFF_S = (0.2, 0.5, 1.0)  # then 1 s per further attempt
BYTES_PER_S = 16000 * 2  # 16 kHz, 16-bit mono
MAX_BUFFER_BYTES = 2 * BYTES_PER_S


def make_genai_client(settings):
    """Vertex (service account / ADC) unless use_vertex is false; then the API key from env."""
    from google import genai

    if settings.use_vertex:
        return genai.Client(vertexai=True, project=settings.project or None,
                            location=settings.location)
    return genai.Client()  # reads GOOGLE_API_KEY / GEMINI_API_KEY from the environment


class LiveTranscriber:
    def __init__(self, side: str, settings, vocab: list[str],
                 on_text: Callable[[str], None], on_turn_complete: Callable[[], None],
                 on_status: Callable[[str], None], *, connect=None,
                 sleep: Callable[[float], Awaitable[None]] = asyncio.sleep):
        self.side = side
        self.settings = settings
        self._on_text = on_text
        self._on_turn_complete = on_turn_complete
        self._on_status = on_status
        self._connect = connect
        self._sleep = sleep
        self._config = types.LiveConnectConfig(
            response_modalities=["AUDIO"],
            input_audio_transcription=types.AudioTranscriptionConfig(custom_vocabulary=list(vocab)),
            system_instruction=SYSTEM_INSTRUCTION,
        )
        self._session = None
        self._buffer: deque[bytes] = deque()
        self._buffered = 0
        self._closed = False
        self._reconnecting = False

    # ----------------------------------------------------------------- public
    async def run(self) -> None:
        if self._connect is None:
            self._connect = make_genai_client(self.settings).aio.live.connect
        failures = 0
        while not self._closed:
            try:
                async with self._connect(model=self.settings.live_model,
                                         config=self._config) as session:
                    self._session = session
                    failures = 0
                    if self._reconnecting:
                        self._reconnecting = False
                        self._on_status("live")
                    await self._flush(session)
                    why = await self._receive(session)
                log.info("%s live session ended (%s); reconnecting", self.side, why)
            except Exception as e:  # CancelledError is a BaseException and propagates
                if self._closed:
                    break
                log.warning("%s live session failed: %r", self.side, e)
                failures += 1
            finally:
                self._session = None
            if self._closed:
                break
            if not self._reconnecting:
                self._reconnecting = True
                self._on_status("reconnecting")
            await self._sleep(BACKOFF_S[min(max(failures, 1), len(BACKOFF_S)) - 1])

    async def send(self, pcm: bytes) -> None:
        if self._closed or not pcm:
            return
        session = self._session
        if session is None:
            self._buffer_audio(pcm)
            return
        try:
            await session.send_realtime_input(audio=types.Blob(data=pcm, mime_type=MIME))
        except Exception as e:  # the receive loop notices the drop and reconnects
            log.debug("%s send failed, buffering: %r", self.side, e)
            self._buffer_audio(pcm)

    async def close(self) -> None:
        self._closed = True
        session, self._session = self._session, None
        if session is not None:
            try:
                await session.close()
            except Exception as e:
                log.debug("%s close failed: %r", self.side, e)

    # --------------------------------------------------------------- internal
    def _buffer_audio(self, pcm: bytes) -> None:
        self._buffer.append(pcm)
        self._buffered += len(pcm)
        while self._buffered > MAX_BUFFER_BYTES:  # keep the newest 2 s
            self._buffered -= len(self._buffer.popleft())

    async def _flush(self, session) -> None:
        while self._buffer:
            pcm = self._buffer.popleft()
            self._buffered -= len(pcm)
            await session.send_realtime_input(audio=types.Blob(data=pcm, mime_type=MIME))

    async def _receive(self, session) -> str:
        """Dispatch transcription until GoAway or the stream ends; errors propagate."""
        while True:
            got = False
            async for msg in session.receive():
                got = True
                if msg.go_away is not None:
                    return f"go_away, time_left={msg.go_away.time_left}"
                sc = msg.server_content
                if sc is None:
                    continue  # setup_complete, usage metadata, ...
                if sc.input_transcription is not None and sc.input_transcription.text:
                    self._on_text(sc.input_transcription.text)
                # sc.model_turn (the model's audio reply) is dropped on purpose
                if sc.turn_complete:
                    self._on_turn_complete()
            if not got:
                return "stream closed"
