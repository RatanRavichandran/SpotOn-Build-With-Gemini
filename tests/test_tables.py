"""Table reading from layout text: columns from gaps, wrapped cells, repeated headers. Made-up tables only."""
import re

from backend.kb import CHUNK_CHARS, chunk_pages
from backend.tables import COLUMNS, Carry, structure_page

LEFT = """\
Price list
Item                     Region         Rate
Alpha widget             North          10
Beta widget with long    South          25
name that wraps
Gamma widget             East           7
Delta widget             West           12

Closing note about the list.
"""

RIGHT = """\
Plan         Monthly fee      Data
Lite              Rs. 99      5 GB
Plus             Rs. 1,299    50 GB
Max             Rs. 14,999    Unlimited
Pro                Rs. 350    20 GB
"""


def rows(text):
    return [ln for ln in text.splitlines() if " | " in ln]


def test_left_aligned_columns_header_and_a_wrapped_cell():
    out = structure_page(LEFT, Carry())
    assert f"{COLUMNS} Item | Region | Rate" in out
    assert "Alpha widget | North | 10" in out
    assert "Beta widget with long name that wraps | South | 25" in out  # the wrapped cell rejoined its row
    assert "Closing note about the list." in out.splitlines()  # prose after the table stays prose
    assert len(rows(out)) == 5  # four rows and the Columns line


def test_right_aligned_numbers_land_in_their_own_column():
    out = structure_page(RIGHT, Carry())
    assert f"{COLUMNS} Plan | Monthly fee | Data" in out
    assert "Plus | Rs. 1,299 | 50 GB" in out and "Max | Rs. 14,999 | Unlimited" in out


def test_a_continued_table_without_a_header_gets_the_previous_one():
    carry = Carry()
    structure_page(LEFT, carry)
    nxt = "Epsilon widget            North          3\nZeta widget               South          9\nEta widget                East           4\n"
    out = structure_page(nxt, carry)
    assert out.splitlines()[0] == f"{COLUMNS} Item | Region | Rate"
    assert "Zeta widget | South | 9" in out


def test_a_table_with_a_different_column_count_does_not_inherit_the_header():
    carry = Carry()
    structure_page(LEFT, carry)
    two = "Alpha       10\nBeta        20\nGamma       30\n"
    assert COLUMNS not in structure_page(two, carry)


def test_prose_and_short_tables_are_left_alone_and_nothing_is_lost():
    prose = "A paragraph with   odd spacing in it.\nAnother sentence follows here.\nOne   two   three\nfour   five   six\n"
    out = structure_page(prose, Carry())
    assert " | " not in out  # only two multi-cell lines: not a table
    words = lambda t: re.findall(r"[a-z0-9]+", t.lower())
    assert sorted(words(out)) == sorted(words(prose))
    for text in (LEFT, RIGHT):  # only the added "Columns:" label differs
        assert sorted(w for w in words(structure_page(text, Carry())) if w != "columns") == sorted(words(text))


def test_every_passage_of_a_long_table_repeats_its_column_names():
    body = "\n".join(f"Item number {i:03d} with some description text | Region {i % 7} | {i * 3}" for i in range(120))
    page = f"{COLUMNS} Item | Region | Rate\n{body}"
    chunks = chunk_pages([page])
    assert len(chunks) > 1
    assert all(c.text.startswith(COLUMNS) for c in chunks)
    assert all(len(c.text) < CHUNK_CHARS + 400 for c in chunks)


def test_a_name_in_a_long_list_is_found_even_when_meaning_points_elsewhere():
    """Dense search alone ranks the passages that talk about the topic; the exact name must still win a place."""
    import numpy as np

    from backend.kb import Chunk, KnowledgeBase

    chunks = [Chunk(f"{COLUMNS} Firm | City | Product\nFirm {i} Ltd | Town{i} | CABINS" + (" | ZEBRON MOTORS" if i == 7 else ""), 1 + i)
              for i in range(12)]
    # every passage looks equally close to the query by meaning, so only the words can single one out
    matrix = np.tile(np.array([1.0, 0.0], dtype=np.float32), (12, 1))
    kb = KnowledgeBase(id="k", title="t", pages=12, profile={}, questions=[], chunks=chunks, matrix=matrix)
    got = [c.page for c, _ in kb.top([1.0, 0.0], k=3, query="Zebron Motors provides cabins")]
    assert 8 in got  # the passage that names the company
    assert len(got) == 3 and len(set(got)) == 3
    assert [c.page for c, _ in kb.top([1.0, 0.0], k=3)] == [1, 2, 3]  # no query text: meaning only
