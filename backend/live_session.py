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

# The Live model flushes input transcription when it takes a turn, and a model told
# "never respond" sometimes takes none, so short replies were held back or merged
# into the next line. Asking for a one-word reply gives every line its own turn; the
# audio reply is dropped on purpose (see the server_content handler below).
SYSTEM_INSTRUCTION = "You only listen. After each thing the user says, reply with the single word: ok."
MIME = "audio/pcm;rate=16000"
BACKOFF_S = (0.2, 0.5, 1.0)  # then 1 s per further attempt
BYTES_PER_S = 16000 * 2  # 16 kHz, 16-bit mono
MAX_BUFFER_BYTES = 2 * BYTES_PER_S
MAX_FAILURES = 5  # consecutive data-less attempts (~2.7 s of backoff) before giving up
FATAL_WS_CLOSE = frozenset({1007, 1008})  # invalid argument / policy (model, permission)


class LiveFatalError(Exception):
    """The Live session cannot be (re)established; the call should end."""


def _is_fatal(e: Exception, healthy: bool = False) -> bool:
    """Is this error hopeless? `healthy`: the call already received transcripts, so a config error
    is unlikely and the error is probably transient. A 429 (quota) is never fatal at once."""
    from google.genai import errors

    if healthy or getattr(e, "code", None) == 429:
        return False  # retried; MAX_FAILURES still ends a session that never recovers
    if isinstance(e, errors.ClientError):  # 4xx: wrong model, permission, bad config
        return True
    return isinstance(e, errors.APIError) and e.code in FATAL_WS_CLOSE


def make_genai_client(settings, location: str | None = None):
    """Vertex (service account / ADC) unless use_vertex is false; then the API key from env."""
    from google import genai

    if settings.use_vertex:
        return genai.Client(vertexai=True, project=settings.project or None,
                            location=location or settings.location)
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
        self._got_data = False
        self._ever_data = False  # any transcript so far in this call

    # ----------------------------------------------------------------- public
    async def run(self) -> None:
        """Transcribe until close(); raises LiveFatalError when reconnecting is hopeless."""
        if self._connect is None:
            self._connect = make_genai_client(self.settings).aio.live.connect
        failures = 0  # consecutive connections that produced no server data
        while not self._closed:
            self._got_data = False
            try:
                async with self._connect(model=self.settings.live_model,
                                         config=self._config) as session:
                    # flush while _session is still None, so send() keeps buffering and no
                    # fresh frame can overtake the buffered ones (_flush drains to empty)
                    await self._flush(session)
                    self._session = session
                    if self._reconnecting:
                        self._reconnecting = False
                        self._on_status("live")
                    why = await self._receive(session)
                log.info("%s live session ended (%s)", self.side, why)
                error = why
            except Exception as e:  # CancelledError is a BaseException and propagates
                if self._closed:
                    break
                if _is_fatal(e, self._ever_data):
                    raise LiveFatalError(f"{self.side}: {e!r}") from e
                log.warning("%s live session failed: %r", self.side, e)
                error = repr(e)
            finally:
                self._session = None
            if self._closed:
                break
            failures = 0 if self._got_data else failures + 1
            if failures >= MAX_FAILURES:
                raise LiveFatalError(f"{self.side}: {failures} attempts without data ({error})")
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
                self._got_data = self._ever_data = True
                if sc.input_transcription is not None and sc.input_transcription.text:
                    self._on_text(sc.input_transcription.text)
                # sc.model_turn (the model's audio reply) is dropped on purpose
                if sc.turn_complete:
                    self._on_turn_complete()
            if not got:
                return "stream closed"
