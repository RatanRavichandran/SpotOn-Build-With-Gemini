"""Plain-code decider: turns checker results into notes, alerts, and log rows."""
import re
from typing import Callable

from backend.models import CheckResult, Note

NOTHING_BACKS = "Nothing in the store data backs this up"
NOTHING_BACKS_DOC = "Nothing in the document backs this up"


def _hashable(v):
    if isinstance(v, (list, tuple)):
        return tuple(_hashable(x) for x in v)
    if isinstance(v, dict):
        return tuple(sorted((k, _hashable(x)) for k, x in v.items()))
    return v


class Decider:
    def __init__(self, pack, settings, clock: Callable[[], float]):
        self.pack = pack
        self.settings = settings
        self.clock = clock
        self.kb = False  # set by CallSession on a document call: wording says "document", not "store"
        self.notes: dict[str, Note] = {}
        self.log_rows: list[dict] = []
        self._seq = 0
        self._last_note_at: dict[tuple, float] = {}
        self._alerted: set[str] = set()

    # -- public API ---------------------------------------------------------

    def on_result(self, check: CheckResult, t_spoken_end: float) -> list[dict]:
        now = self.clock()
        latency_ms = round((now - t_spoken_end) * 1000)

        if check.confidence < self.settings.confidence_floor:
            self._log(check, "logged_low_conf", None, None, now)
            return []

        if check.result == "CORRECT":
            fixed = self._fix_matching(check)
            if fixed:
                self._log(check, "fixed", None, None, now)
            else:
                self._log(check, "quiet", None, None, now)
            return fixed

        color, right_fact = self._classify(check)
        if color is None:
            self._log(check, "quiet", None, None, now)
            return []

        key = self._dedupe_key(check)
        last = self._last_note_at.get(key)
        if (
            last is not None
            and self.notes[last[1]].status != "fixed"
            and now - last[0] < self.settings.dedupe_s
        ) or (self.kb and self._repeats_open_note(check, now)):
            self._log(check, "deduped", None, None, now)
            return []

        if right_fact is not None and self.kb:
            # a document call keeps the checker's own words and only falls back to the generic line
            # the checker may send no right_fact at all on CANT_TELL: None is the same as empty
            right_fact = (check.right_fact or "").strip() or NOTHING_BACKS_DOC
        if right_fact is not None:
            check = check.model_copy(update={"right_fact": right_fact})
        self._seq += 1
        note = Note(
            id=check.id, seq=self._seq, color=color, status="open", check=check,
            latency_ms=latency_ms, created_at=now,
        )
        self.notes[note.id] = note
        self._last_note_at[key] = (now, note.id)
        self._log(check, "note", color, latency_ms, now)
        return [{"type": "note", "note": note.model_dump(by_alias=True)}]

    def tick(self) -> list[dict]:
        now = self.clock()
        events = []
        for note in self.notes.values():
            if (
                note.color == "red"
                and note.status == "open"
                and note.check.seriousness == "HIGH"
                and note.id not in self._alerted
                and now - note.created_at >= self.settings.alert_s
            ):
                self._alerted.add(note.id)
                events.append({
                    "type": "alert",
                    "note": note.model_dump(by_alias=True),
                    "unfixed_s": self.settings.alert_s,
                })
        return events

    def mark_seen(self, note_id: str) -> list[dict]:
        note = self.notes.get(note_id)
        if note is None or note.status != "open":
            return []
        note.status = "seen"
        return [{"type": "note_update", "note_id": note_id, "status": "seen"}]

    # -- internals ----------------------------------------------------------

    @staticmethod
    def _classify(check: CheckResult):
        """Return (color, right_fact override) or (None, None) for quiet."""
        r = check.result
        if r == "PARTLY_RIGHT":
            return "yellow", None
        if r in ("WRONG", "AGAINST_RULES"):
            if check.type == "CUSTOMER_FACT":
                return "yellow", None
            return "red", None
        if r == "CANT_TELL" and check.seriousness == "HIGH":
            return "yellow", NOTHING_BACKS
        return None, None

    def _dedupe_key(self, check: CheckResult) -> tuple:
        spec = self.pack.statement_types.get(check.type)
        fields = spec.key_fields if spec else []
        return (check.type, *[_hashable(check.details.get(k)) for k in fields])

    def _repeats_open_note(self, check: CheckResult, now: float) -> bool:
        """A document claim the rep already made (same words, same product, same passage) that still
        has an unfixed note: the spotter may name its topic differently each time, so the key misses it."""
        words = re.findall(r"[a-z0-9]+", check.text.lower())
        return bool(words) and any(
            note.status != "fixed"
            and now - note.created_at < self.settings.dedupe_s
            and note.check.type == check.type
            and note.check.details.get("product_id") == check.details.get("product_id")
            and re.findall(r"[a-z0-9]+", note.check.text.lower()) == words
            and _same_topic(note.check, check)
            for note in self.notes.values())

    def _fix_matching(self, check: CheckResult) -> list[dict]:
        if check.speaker != "rep":
            return []
        product = check.details.get("product_id")
        if product is None:
            return self._fix_by_passage(check)
        events = []
        for note in self.notes.values():
            c = note.check
            if (
                note.status == "open"
                and note.color in ("red", "yellow")
                and c.type == check.type
                and c.details.get("product_id") == product
                # a document call names a product on every claim: a correct claim about one topic
                # (its return window) must not fix a note on another topic (its warranty claims)
                and (not self.kb or _same_topic(c, check))
            ):
                note.status = "fixed"
                note.color = "green"
                events.append({"type": "note_update", "note_id": note.id, "status": "fixed"})
        return events

    def _fix_by_passage(self, check: CheckResult) -> list[dict]:
        """Document calls have no product id. A correct statement fixes an open note when both rest on
        the same passage of the document (their quoted sources overlap), whatever words the rep used."""
        quotes = [s.value for s in check.sources if s.from_ == "document"]
        if not quotes:
            return []
        events = []
        for note in self.notes.values():
            if note.status != "open" or note.color not in ("red", "yellow"):
                continue
            theirs = [s.value for s in note.check.sources if s.from_ == "document"]
            if any(_same_passage(a, b) for a in quotes for b in theirs):
                note.status = "fixed"
                note.color = "green"
                events.append({"type": "note_update", "note_id": note.id, "status": "fixed"})
        return events

    def _log(self, check, action, color, latency_ms, t):
        self.log_rows.append({
            "check_id": check.id,
            "type": check.type,
            "result": check.result,
            "confidence": check.confidence,
            "seriousness": check.seriousness,
            "action": action,
            "note_color": color,
            "latency_ms": latency_ms,
            "t": t,
        })


def _same_topic(a: CheckResult, b: CheckResult) -> bool:
    """Two document claims are about the same thing: the spotter gave both the same topic, or their
    quoted passages overlap (the topic may be worded differently from one turn to the next)."""
    ta, tb = (" ".join(re.findall(r"[a-z0-9]+", str(c.details.get("topic") or "").lower())) for c in (a, b))
    if ta and ta == tb:
        return True
    qa = [s.value for s in a.sources if s.from_ == "document"]
    qb = [s.value for s in b.sources if s.from_ == "document"]
    return any(_same_passage(x, y) for x in qa for y in qb)


def _same_passage(a: str, b: str) -> bool:
    """True when two quotes from a document are the same line, or one holds the other, or share most words."""
    ta, tb = re.findall(r"[a-z0-9]+", a.lower()), re.findall(r"[a-z0-9]+", b.lower())
    if len(ta) < 3 or len(tb) < 3:
        return False
    sa, sb = " ".join(ta), " ".join(tb)
    if sa in sb or sb in sa:
        return True
    wa, wb = set(ta), set(tb)
    return len(wa & wb) / len(wa | wb) >= 0.6
