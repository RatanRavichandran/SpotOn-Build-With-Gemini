"""The AI customer's persona: a random caller type and situation each call, the old prompt for
banks stored before situations existed, and never any answer text from the document."""
import random
from types import SimpleNamespace

from backend.customer import KNOWLEDGE, MOODS, PERSONA, STYLES, Customer, persona, pick_persona
from config.settings import settings

QUESTIONS = [
    {"question": "Does the Cove plan cover water damage?", "page": 2,
     "answer": "Only accidental immersion up to 1 metre", "quote": "immersion up to 1 metre is covered"},
    {"question": "So the premium is paid monthly, right?", "page": 3,
     "answer": "Yearly, 9,990 rupees", "quote": "an annual premium of Rs 9,990"},
]
SITUATIONS = ["user wants to insure a new phone before a beach trip next week",
              "My son dropped his phone in the pool and I want to know if I can still claim"]


def make_kb(situations=SITUATIONS):
    profile = {"business": "Nivrelta", "title": "FamilySpan"}
    if situations is not None:
        profile["situations"] = situations
    return SimpleNamespace(title="FamilySpan", profile=profile, questions=QUESTIONS)


def make(kb, lang="en", rng=None):
    kw = {"rng": rng} if rng is not None else {}
    return Customer(settings, kb, lang, connect=None, on_audio=lambda b: None, on_text=lambda t: None,
                    on_turn_done=lambda: None, on_event=lambda e: None, **kw)


def old_prompt(lang="en"):
    listed = "\n".join(f"{i}. {q['question']}" for i, q in enumerate(QUESTIONS, 1))
    language = "Hinglish (Hindi and English mixed, as spoken in India)" if lang == "hi-en" else "English"
    return PERSONA.format(business="Nivrelta", questions=listed, language=language)


def test_a_seeded_rng_picks_the_same_persona_twice():
    a, b = pick_persona(random.Random(1)), pick_persona(random.Random(1))
    assert a == b
    assert set(a) == {"mood", "style", "knowledge"}
    assert a["mood"] in MOODS and a["style"] in STYLES and a["knowledge"] in KNOWLEDGE


def test_the_axes_hold_the_planned_caller_types():
    assert set(MOODS) == {"hurried", "chatty", "doubtful", "polite-formal"}
    assert set(STYLES) == {"terse", "rambling", "corrects-itself"}
    assert set(KNOWLEDGE) == {"knows-basics", "confused-about-terms"}


def test_different_seeds_give_a_mix_of_personas():
    picks = {tuple(pick_persona(random.Random(seed)).values()) for seed in range(40)}
    assert len(picks) > 5


def test_with_a_situation_the_prompt_has_it_and_every_goal_but_no_answer_text():
    traits = pick_persona(random.Random(3))
    p = persona("Nivrelta", [q["question"] for q in QUESTIONS], "en", situation=SITUATIONS[0], traits=traits)
    assert SITUATIONS[0] in p
    for q in QUESTIONS:
        assert q["question"] in p
        assert q["answer"] not in p and q["quote"] not in p
        assert "9,990" not in p and "1 metre" not in p
    for v in traits.values():
        assert v in p
    assert "first person" in p  # third-person situations ("user wants...") are restated as the caller


def test_the_new_prompt_keeps_the_hard_won_rules():
    p = persona("Nivrelta", ["Q1?"], "en", situation="I just bought a phone", traits=pick_persona(random.Random(0)))
    low = p.lower()
    assert "a short answer" in low and "is an answer" in low
    assert "never ask the rep to repeat" in low
    assert "never correct the rep" in low and "never say whether an answer was right" in low
    assert "under 25 words" in low
    assert "so that's with gst?" in low
    assert "at most one" in low and "mishear" in low
    assert "any order" in low


def test_hinglish_calls_get_the_hinglish_instruction():
    t = pick_persona(random.Random(0))
    assert "Hinglish (Hindi and English mixed, as spoken in India)" in persona("N", ["Q?"], "hi-en", situation="s", traits=t)
    assert "Hinglish" not in persona("N", ["Q?"], "en", situation="s", traits=t)


def test_without_a_situation_persona_returns_the_old_prompt():
    qs = [q["question"] for q in QUESTIONS]
    assert persona("Nivrelta", qs, "en") == old_prompt()
    assert persona("Nivrelta", qs, "hi-en") == old_prompt("hi-en")


def test_a_bank_with_no_situations_keeps_the_old_prompt_byte_for_byte():
    for situations in (None, []):
        c = make(make_kb(situations), rng=random.Random(5))
        assert c._system == old_prompt()
        assert c.traits is None and c.situation is None


def test_the_customer_picks_one_situation_and_persona_per_call_from_its_rng():
    c1, c2 = make(make_kb(), rng=random.Random(7)), make(make_kb(), rng=random.Random(7))
    assert c1.situation in SITUATIONS and c1.situation == c2.situation
    assert c1.traits == c2.traits and c1._system == c2._system
    assert c1.situation in c1._system
    assert all(q["answer"] not in c1._system and q["quote"] not in c1._system for q in QUESTIONS)


def test_the_goals_are_shuffled_per_call_so_the_first_question_varies():
    kb = make_kb()
    kb.questions = [{"question": f"Question number {i}?", "page": 1, "answer": ""} for i in range(8)]
    firsts = set()
    for seed in range(12):
        c = make(kb, rng=random.Random(seed))
        order = [ln for ln in c._system.splitlines() if ln.startswith("- Question number")]
        assert len(order) == 8
        firsts.add(order[0])
    assert len(firsts) > 2
    assert c.questions == [q["question"] for q in kb.questions]  # the fallback list stays in order


def test_the_rng_defaults_so_existing_callers_still_work():
    c = make(make_kb())
    assert c.situation in SITUATIONS and set(c.traits) == {"mood", "style", "knowledge"}
