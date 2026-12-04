from backend.turns import TurnGrouper
from tests.conftest import FakeClock


def make(side="rep"):
    clock = FakeClock()
    return TurnGrouper(side, 700, clock), clock


def test_closes_after_700ms_silence():
    g, clock = make()
    g.feed("The Nova X")
    clock.t = 0.5
    g.feed("5G is 39,999")
    clock.t = 1.0  # 500 ms since last fragment
    assert g.poll() is None
    clock.t = 1.2  # 700 ms since last fragment
    turn = g.poll()
    assert turn is not None
    assert turn.text == "The Nova X 5G is 39,999"
    assert turn.side == "rep"
    assert turn.t_start == 0.0
    assert turn.t_end == 0.5
    assert turn.joins == 0
    assert g.poll() is None


def test_turn_complete_closes_immediately():
    g, clock = make("customer")
    assert g.turn_complete() is None
    clock.t = 3.0
    g.feed("I bought the Orbit Pro")
    clock.t = 3.1
    turn = g.turn_complete()
    assert turn.text == "I bought the Orbit Pro"
    assert turn.side == "customer"
    assert turn.t_start == 3.0
    assert g.turn_complete() is None


def test_turn_ids_are_unique_and_side_prefixed():
    rep, _ = make("rep")
    cust, _ = make("customer")
    ids = []
    for g in (rep, cust, rep, cust):
        g.feed("hello")
        ids.append(g.turn_complete().id)
    assert len(set(ids)) == 4
    assert ids[0].startswith("rep-") and ids[1].startswith("customer-")


def test_hold_joins_next_turn():
    g, clock = make()
    g.feed("The Nova X is")
    first = g.turn_complete()
    g.hold(first)
    clock.t = 2.0
    g.feed("39,999 rupees")
    second = g.turn_complete()
    assert second.text == "The Nova X is 39,999 rupees"
    assert second.joins == 1
    assert second.t_start == first.t_start
    assert second.id != first.id
    # the hold is consumed
    g.feed("Thanks")
    third = g.turn_complete()
    assert third.text == "Thanks"
    assert third.joins == 0


def test_max_two_joins():
    g, clock = make()
    g.feed("a")
    t = g.turn_complete()
    g.hold(t)
    g.feed("b")
    t = g.turn_complete()
    assert t.joins == 1
    g.hold(t)
    g.feed("c")
    t = g.turn_complete()
    assert t.text == "a b c"
    assert t.joins == 2
    g.hold(t)  # third hold ignored
    g.feed("d")
    t = g.turn_complete()
    assert t.text == "d"
    assert t.joins == 0


def test_next_turn_id_predicts_the_closing_id():
    g, _ = make("customer")
    assert g.next_turn_id == "customer-t-001"
    g.feed("hello")
    turn = g.turn_complete()
    assert turn.id == "customer-t-001"
    assert g.next_turn_id == "customer-t-002"
