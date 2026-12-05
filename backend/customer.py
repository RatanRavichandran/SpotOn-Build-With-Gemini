"""The AI customer on a document call: a Gemini Live session that phones the business and asks the
questions prepared when the document was read.

It never sees the document, only the business name and the question bank, so it cannot read an
answer out. Its voice goes to the browser as channel 4 frames (24 kHz PCM) and its output
transcription goes straight into the call's customer transcript, so no second transcription runs.
The rep's microphone feeds this session as well as the rep's own transcriber, so it can answer back:
headphones are required, as on every Talk call.
"""
from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable

from google.genai import types

from backend.live_session import MIME, make_genai_client

log = logging.getLogger(__name__)

AUDIO_CHANNEL = b"\x04"
OUTPUT_RATE = 24000

PERSONA = """You are a customer phoning {business}. You are a normal person on a phone call, not an
assistant: you never explain, advise or answer questions, and you do not know the answers.

Your questions, in this order (skip or reword one if the rep has already covered it):
{questions}

How the call goes:
- Start by saying hello and asking the first question. Ask ONE question at a time, in plain spoken
  words, then stop and listen.
- A short answer such as "yeah", "yes", "no", "okay" or a number IS an answer: accept it, react in a
  few words and go on to the NEXT question. Never ask the rep to repeat or rephrase, and never ask the
  same question twice; if you really heard nothing at all, wait quietly.
- React to the rep's answer in a few words, like a real caller ("okay", "hmm, I thought it was
  different"), and ask a short follow-up only if the answer was unclear. Then move to the next question.
- Where a question holds a wrong assumption, keep it: it is how the rep gets tested. Never correct
  the rep and never say whether an answer was right or wrong.
- Never read from or mention a list, and never reveal that you have prepared questions.
- After the last question, thank the rep and say goodbye in one sentence.
- Speak {language}. Keep every turn under 25 words."""


def persona(business: str, questions: list[str], lang: str) -> str:
    listed = "\n".join(f"{i}. {q}" for i, q in enumerate(questions, 1))
    language = "Hinglish (Hindi and English mixed, as spoken in India)" if lang == "hi-en" else "English"
    return PERSONA.format(business=business or "a company", questions=listed, language=language)


class Customer:
    def __init__(self, settings, kb, lang: str, *, connect=None,
                 on_audio: Callable[[bytes], None], on_text: Callable[[str], None],
                 on_turn_done: Callable[[], None], on_event: Callable[[dict], None]):
        self.settings = settings
        self.questions = [q["question"] for q in kb.questions]
        self._system = persona(kb.profile.get("business") or kb.title, self.questions, lang)
        self._connect = connect
        self._on_audio, self._on_text = on_audio, on_text
        self._on_turn_done, self._on_event = on_turn_done, on_event
        self._session = None
        self._closed = False

    async def run(self) -> None:
        """Hold the session until close(). If it cannot start the page is told, and gets the
        question list to read aloud instead."""
        connect = self._connect or make_genai_client(self.settings).aio.live.connect
        config = types.LiveConnectConfig(
            response_modalities=[types.Modality.AUDIO],
            output_audio_transcription=types.AudioTranscriptionConfig(),
            system_instruction=self._system,
            # one-word answers ("Yeah.") are short: catch the start of speech and do not clip it
            realtime_input_config=types.RealtimeInputConfig(
                automatic_activity_detection=types.AutomaticActivityDetection(
                    start_of_speech_sensitivity=types.StartSensitivity.START_SENSITIVITY_HIGH,
                    prefix_padding_ms=300, silence_duration_ms=700)))
        try:
            async with connect(model=self.settings.live_model, config=config) as session:
                self._session = session
                await session.send_client_content(
                    turns=types.Content(role="user", parts=[types.Part(
                        text="The call has just connected. Greet the rep and ask your first question.")]),
                    turn_complete=True)
                self._on_event({"type": "customer", "state": "ready"})
                await self._receive(session)
        except asyncio.CancelledError:
            raise
        except Exception as e:  # noqa: BLE001
            if self._closed:
                return
            log.warning("AI customer unavailable (%s)", type(e).__name__)
            self._on_event({"type": "customer", "state": "unavailable", "questions": self.questions})
        finally:
            self._session = None

    async def _receive(self, session) -> None:
        while not self._closed:
            async for msg in session.receive():
                sc = msg.server_content
                if sc is None:
                    continue
                if sc.interrupted:
                    self._on_turn_done()  # what it had said so far is a finished (cut-off) turn
                    self._on_event({"type": "customer", "state": "interrupted"})
                if sc.output_transcription and sc.output_transcription.text:
                    self._on_text(sc.output_transcription.text)
                if sc.model_turn:
                    for part in sc.model_turn.parts or ():
                        blob = part.inline_data
                        if blob and blob.data and (blob.mime_type or "").startswith("audio/pcm"):
                            self._on_audio(AUDIO_CHANNEL + blob.data)
                if sc.turn_complete:
                    self._on_turn_done()

    async def send(self, pcm: bytes) -> None:
        session = self._session
        if session is None or self._closed or not pcm:
            return
        try:
            await session.send_realtime_input(audio=types.Blob(data=pcm, mime_type=MIME))
        except Exception as e:  # noqa: BLE001 - the receive loop notices a dead session
            log.debug("customer send failed (%s)", type(e).__name__)

    async def send_text(self, text: str) -> None:
        session = self._session
        if session is None or self._closed or not text:
            return
        try:
            await session.send_realtime_input(text=text)
        except Exception as e:  # noqa: BLE001 - the receive loop notices a dead session
            log.debug("customer send_text failed (%s)", type(e).__name__)

    async def close(self) -> None:
        self._closed = True
        session, self._session = self._session, None
        if session is not None:
            try:
                await session.close()
            except Exception as e:  # noqa: BLE001
                log.debug("customer close failed (%s)", type(e).__name__)


def make_customer(settings, kb, lang: str, live):
    """`live` is the CallSession's callbacks: {audio, text, turn_done, event}."""
    return Customer(settings, kb, lang, on_audio=live["audio"], on_text=live["text"],
                    on_turn_done=live["turn_done"], on_event=live["event"])
