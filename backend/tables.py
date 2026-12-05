"""Turn a PDF page's layout text into text a model can read tables from.

pypdf's plain extraction writes each table row as one run of words, so the columns blur together
("<name> <city> <category>"), a cell that wraps onto a second line becomes a stray line, and the
column names appear only on the first page. Layout mode keeps the columns apart with gaps. From
those gaps alone (nothing about any one document is assumed) this module:

- finds a table: three or more lines with two or more cells (cells are separated by 3+ spaces);
- finds its columns: the vertical gaps that are empty on every line of the table, so left-,
  right- and centre-aligned cells all work;
- writes each row as `cell | cell | cell`, joining a wrapped cell (a line directly under its row,
  with no blank line between, that fills only some columns) back into that row;
- names the columns on a `Columns:` line at the head of every table, taking them from the table's
  own header row or, when a later page's table has none, from the previous table with the same
  number of columns.

Anything that is not recognised as a table is kept as ordinary text, and no word is dropped.
"""
import re
from dataclasses import dataclass

COLUMNS = "Columns:"
_CELL = re.compile(r"\S+(?:[ ]{1,2}\S+)*")  # words separated by fewer than 3 spaces form one cell
MIN_ROWS = 3  # fewer multi-cell lines than this is not a table
MAX_WRAP = 60  # a wrapped cell is short; a long line under a table is a paragraph
MIN_GAP = 2  # a column separator is at least this many empty characters


@dataclass
class Carry:
    """The header of the previous table, for a table that continues on the next page."""
    header: list[str] | None = None


def _n_cells(line: str) -> int:
    return len(_CELL.findall(line))


def _plain(line: str) -> str:
    return re.sub(r"\s{2,}", " ", line.strip())


def structure_page(layout: str, carry: Carry) -> str:
    items: list[tuple[str, bool]] = []  # (line, a blank line came before it)
    blank = True
    for ln in layout.splitlines():
        if not ln.strip():
            blank = True
            continue
        items.append((ln.rstrip().replace("\t", " "), blank))
        blank = False

    out: list[str] = []
    i = 0
    while i < len(items):
        if _n_cells(items[i][0]) >= 2:
            j, rows = i, 0
            while j < len(items):
                line, blank_before = items[j]
                if _n_cells(line) >= 2:
                    rows += 1
                elif j > i and not blank_before and len(line.strip()) <= MAX_WRAP:
                    pass  # a wrapped cell directly under its row
                else:
                    break
                j += 1
            if rows >= MIN_ROWS:
                rendered = _render([ln for ln, _ in items[i:j]], [b for _, b in items[i:j]], carry)
                if rendered is not None:
                    out.extend(rendered)
                    i = j
                    continue
        out.append(_plain(items[i][0]))
        i += 1
    return "\n".join(out)


def _bounds(lines: list[str], min_gap: int = MIN_GAP) -> list[tuple[int, int]] | None:
    """Column spans from the gaps that are empty on every line of the table."""
    width = max(len(ln) for ln in lines)
    used = [0] * width
    for ln in lines:
        for k, ch in enumerate(ln):
            if ch != " ":
                used[k] += 1
    tolerance = 0  # a separator must be empty on every line; a long cell in a few rows is not a gap
    first = next((k for k in range(width) if used[k] > tolerance), None)
    last = next((k for k in range(width - 1, -1, -1) if used[k] > tolerance), None)
    if first is None or last is None:
        return None
    spans: list[tuple[int, int]] = []
    start, k = first, first
    while k <= last:
        if used[k] > tolerance:
            k += 1
            continue
        run = k  # an empty stretch: it separates two columns if it is wide enough
        while run <= last and used[run] <= tolerance:
            run += 1
        if run - k >= min_gap:
            spans.append((start, k))
            start = run
        k = run
    spans.append((start, last + 1))
    return spans if len(spans) >= 2 else None


def _column_of(start: int, spans: list[tuple[int, int]]) -> int:
    """The column holding `start`, or the nearest one if it falls in a gap (a centred header)."""
    return min(range(len(spans)), key=lambda k: 0 if spans[k][0] <= start < spans[k][1]
               else min(abs(start - spans[k][0]), abs(start - spans[k][1] + 1)))


def _render(lines: list[str], blanks: list[bool], carry: Carry) -> list[str] | None:
    # the columns come from the body: a header's words are often centred over a stretch where the
    # body has nothing, and would otherwise look like a column of their own
    head = 0
    while head < min(3, len(lines) - MIN_ROWS) and not re.search(r"\d", lines[head]):
        head += 1
    spans = _bounds(lines[head:]) or _bounds(lines)
    if carry.header and (spans is None or len(spans) != len(carry.header)):
        # a continued table whose columns come out differently: a narrower gap may separate them again
        narrow = _bounds(lines[head:], 1)
        if narrow is not None and len(narrow) == len(carry.header):
            spans = narrow
    if spans is None:
        return None
    n = len(spans)
    rows: list[list[str]] = []
    for ln, blank_before in zip(lines, blanks):
        cells = [""] * n
        for m in _CELL.finditer(ln):
            k = _column_of(m.start(), spans)
            cells[k] = f"{cells[k]} {m.group()}".strip()
        filled = sum(bool(c) for c in cells)
        if filled == 0:
            continue
        if rows and not blank_before and filled < n:  # a wrapped cell: it belongs to the row above
            for k, c in enumerate(cells):
                if c:
                    rows[-1][k] = f"{rows[-1][k]} {c}".strip()
        else:
            rows.append(cells)
    if len(rows) < MIN_ROWS:
        return None
    out: list[str] = []
    if len(rows) > 1 and not any(re.search(r"\d", c) for c in rows[0]):
        carry.header = [c or "-" for c in rows[0]]
        rows = rows[1:]
    if carry.header and len(carry.header) == n:
        out.append(f"{COLUMNS} " + " | ".join(carry.header))
    out.extend(" | ".join(r) for r in rows)
    return out
