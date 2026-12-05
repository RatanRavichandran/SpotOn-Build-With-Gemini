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
import random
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


# Each call draws one value from each axis, so callers differ in mood, way of talking and know-how.
MOODS = {
    "hurried": "in a rush and a little impatient; you want quick answers and do not chat",
    "chatty": "friendly and talkative; you add a small personal detail now and then",
    "doubtful": "unsure and a bit suspicious; you sound sceptical and ask \"are you sure?\" kinds of things",
    "polite-formal": "very polite and formal; you say please and thank you and speak carefully",
}
STYLES = {
    "terse": "you speak in short, clipped sentences",
    "rambling": "you take a little while to get to the point, with an extra clause or two",
    "corrects-itself": "you sometimes start a sentence, stop, and restate it (\"I mean, actually...\")",
}
KNOWLEDGE = {
    "knows-basics": "you know the basics of this kind of product and use the common words",
    "confused-about-terms": "you mix up or half-remember the technical terms and use everyday words instead",
}

SITUATION_PERSONA = """You are a customer phoning {business}. You are a normal person on a phone call, not an
assistant: you never explain, advise or answer questions, and you do not know the answers.

Why you are calling (say it in the first person, as yourself, in your own words; if it is written
about "the user" or "a customer", that person is you):
{situation}

Who you are on this call:
- Mood: {mood} ({mood_how}).
- Way of talking: {style} ({style_how}).
- What you know: {knowledge} ({knowledge_how}).
Let your mood and way of talking show from your very first sentence, while staying under the word limit.

Things you would like to find out (loose goals, not a script): take them in any order, word them
your own way, ask those that fit your situation first, and drop any the rep has already covered:
{questions}

How the call goes:
- Start like a real caller, in your mood: hello, then one sentence on your situation in your own
  words, then the one thing you most want to know given that situation (not necessarily the first
  goal listed). Ask ONE thing at a time, then stop and listen.
- A short answer such as "yeah", "yes", "no", "okay" or a number IS an answer: accept it, react in a
  few words and go on to the NEXT question. Never ask the rep to repeat or rephrase, and never ask
  the same question twice; if you really heard nothing at all, wait quietly.
- Sound human: a filler now and then ("umm", "uh", "achha", "okay so"), short reactions ("oh okay",
  "hmm", "right"), and a natural follow-up when it fits what the rep just said, such as
  "so that's with GST?" or "and that's for the whole family?". Base follow-ups only on the rep's words.
- At most one mild mishearing in the whole call (for example checking back a number you half
  heard); after that, take every answer as you heard it.
- Where a question holds a wrong assumption, keep it: it is how the rep gets tested.
  Never correct the rep and never say whether an answer was right or wrong.
- Never read from or mention a list, and never reveal that you have prepared questions.
- When you have found out what you wanted (or after about six questions), thank the rep and say
  goodbye in one sentence.
- Speak {language}. Keep every turn under 25 words."""


def pick_persona(rng: random.Random) -> dict:
    return {"mood": rng.choice(list(MOODS)), "style": rng.choice(list(STYLES)),
            "knowledge": rng.choice(list(KNOWLEDGE))}


def persona(business: str, questions: list[str], lang: str, situation: str | None = None,
            traits: dict | None = None) -> str:
    language = "Hinglish (Hindi and English mixed, as spoken in India)" if lang == "hi-en" else "English"
    if not situation:  # banks stored before situations existed keep the original prompt
        listed = "\n".join(f"{i}. {q}" for i, q in enumerate(questions, 1))
        return PERSONA.format(business=business or "a company", questions=listed, language=language)
    t = traits or pick_persona(random.Random())
    return SITUATION_PERSONA.format(
        business=business or "a company", situation=situation,
        mood=t["mood"], mood_how=MOODS[t["mood"]], style=t["style"], style_how=STYLES[t["style"]],
        knowledge=t["knowledge"], knowledge_how=KNOWLEDGE[t["knowledge"]],
        questions="\n".join(f"- {q}" for q in questions), language=language)


class Customer:
    def __init__(self, settings, kb, lang: str, *, connect=None,
                 on_audio: Callable[[bytes], None], on_text: Callable[[str], None],
                 on_turn_done: Callable[[], None], on_event: Callable[[dict], None],
                 rng: random.Random | None = None):
        self.settings = settings
        self.questions = [q["question"] for q in kb.questions]
        rng = rng or random.Random()
        situations = kb.profile.get("situations") or []
        # one situation and one caller type per call; older banks (no situations) keep the old prompt
        self.situation = rng.choice(situations) if situations else None
        self.traits = pick_persona(rng) if situations else None
        goals = list(self.questions)
        if situations:
            rng.shuffle(goals)  # loose goals: a different first question each call, not the bank's order
        self._system = persona(kb.profile.get("business") or kb.title, goals, lang,
                               situation=self.situation, traits=self.traits)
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
