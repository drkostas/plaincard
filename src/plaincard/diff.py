"""Find what differs between two pictures of the same page, or between two texts.

A comparison pixel by pixel fails on the common case: one line is added near the top of a page, and
everything under it counts as changed because it sits lower. So a picture is cut into blocks at its
empty space (rows, then the columns of a row, then the rows of a column), the blocks of the two
pictures are lined up the way `diff` lines up the lines of a text, and only a block that has no
equal partner is a change. A block that only moved is not one.

Numpy and Pillow are needed for pictures only (`pip install 'plaincard[compare]'`).
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from difflib import SequenceMatcher

Box = tuple[int, int, int, int]      # left, top, right, bottom

INK = 24            # how far a pixel is from the background before it counts as content
# How much of the contrast of a text may be left between two drawings of it. On rendered pages the same
# word drawn part of a pixel aside leaves up to 0.15, and one changed letter in 13 pixel type about 0.27.
SAME = 0.2
LINE = 90           # a block up to this many pixels high is a line of text, whose words may wrap
ROW_GAP, COL_GAP = 3, 8
CELL = 8            # the grid on which changed pixels of a photo are gathered


@dataclass
class Change:
    """One change. A box is None on the side where the content does not exist; `at` is then the
    height at which it would be, and `line` says that it is a whole line or more, not a word."""
    before: Box | None
    after: Box | None
    before_at: int = 0
    after_at: int = 0
    line: bool = False


@dataclass
class _Block:
    box: Box
    pixels: object


def _numpy():
    try:
        import numpy  # noqa: PLC0415 - only a comparison of pictures needs it
        return numpy
    except ImportError as e:
        raise RuntimeError("comparing pictures needs Pillow and numpy: "
                           "pip install 'plaincard[compare]'") from e


# --- pictures -----------------------------------------------------------------------------------

def _background(a):
    np = _numpy()
    flat = a.reshape(-1, 3)
    flat = flat[:: max(1, len(flat) // 200_000)].astype(np.uint32)
    codes = (flat[:, 0] << 16) | (flat[:, 1] << 8) | flat[:, 2]
    values, counts = np.unique(codes, return_counts=True)
    v = int(values[counts.argmax()])
    return np.array([v >> 16, (v >> 8) & 255, v & 255], dtype=np.int16)


def _ink(a, bg):
    np = _numpy()
    return np.abs(a - bg).max(axis=2) > INK


def _runs(flags) -> list[tuple[int, int]]:
    """The [start, end) of each run of True."""
    np = _numpy()
    edges = np.flatnonzero(np.diff(np.concatenate(([0], flags.astype(np.int8), [0]))))
    return list(zip(edges[::2].tolist(), edges[1::2].tolist()))


def _word_gap(height: int) -> int:
    """The space that separates two words in a line of this height, and never two letters."""
    return min(COL_GAP, max(4, round(0.2 * height)))


def _spans(a, ink, axis: int, gap: int) -> list[tuple[int, int]]:
    """Cut into spans of content along `axis` (0 is rows) wherever at least `gap` lines are empty.

    A line inside a bordered card is empty too: it holds only the borders, and it repeats. The first
    and the last of them stand at the two ends, which tells a border from the shaft of an arrow."""
    np = _numpy()
    share = ink.sum(axis=1 - axis)
    empty = share == 0
    few = (share > 0) & (share <= max(6, int(0.03 * ink.shape[1 - axis])))
    if few.any():
        across = ink if axis == 0 else ink.T
        size = across.shape[1]
        edge = max(4, round(0.1 * size))
        few &= across[:, :edge].any(axis=1) & across[:, size - edge:].any(axis=1)
        lines = a if axis == 0 else a.transpose(1, 0, 2)
        repeats = np.zeros(len(share), dtype=bool)
        repeats[1:] = np.abs(lines[1:] - lines[:-1]).max(axis=(1, 2)) <= 6
        for s, e in _runs(few & repeats):
            if e - s >= 6:
                empty[s:e] = True
    spans: list[list[int]] = []
    for s, e in _runs(~empty):
        if spans and s - spans[-1][1] < gap:
            spans[-1][1] = e
        else:
            spans.append([s, e])
    return [(s, e) for s, e in spans]


def _trim(a, bg, box: Box) -> Box | None:
    np = _numpy()
    left, top, right, bottom = box
    ink = _ink(a[top:bottom, left:right], bg)
    if not ink.any():
        return None
    ys, xs = np.flatnonzero(ink.any(axis=1)), np.flatnonzero(ink.any(axis=0))
    return left + int(xs[0]), top + int(ys[0]), left + int(xs[-1]) + 1, top + int(ys[-1]) + 1


def _cut(a, box: Box, bg, axis: int, gap: int) -> list[_Block]:
    left, top, right, bottom = box
    region = a[top:bottom, left:right]
    out = []
    for s, e in _spans(region, _ink(region, bg), axis, gap):
        part = (left, top + s, right, top + e) if axis == 0 else (left + s, top, left + e, bottom)
        part = _trim(a, bg, part)
        if part:
            out.append(_Block(part, a[part[1]:part[3], part[0]:part[2]]))
    return out


def _soft(a):
    """The mean of each 2x2 square, which takes the edge off how one glyph was drawn."""
    return (a[:-1, :-1] + a[1:, :-1] + a[:-1, 1:] + a[1:, 1:]) / 4


def _aside(a, by: float, axis: int):
    """The picture moved by a part of a pixel."""
    np = _numpy()
    whole = int(np.floor(by))
    part = by - whole
    moved = np.roll(a, whole, axis)
    return moved if not part else moved * (1 - part) + np.roll(a, whole + 1, axis) * part


def _apart(p, q, limit: float) -> float:
    """What is left between two drawings when each stretch of the line may lie aside by its own part
    of a pixel, as a share of their contrast. It stops once that is at most `limit`."""
    np = _numpy()
    bg = _background(p)
    height, width = max(p.shape[0], q.shape[0]) + 4, max(p.shape[1], q.shape[1]) + 4
    framed = []
    for x in (p, q):                                 # room around both, so that nothing wraps round
        room = np.zeros((height, width), dtype=np.float32)
        room[2:2 + x.shape[0], 2:2 + x.shape[1]] = (x - bg).mean(axis=2)
        framed.append(room)
    one, other = framed
    contrast = max(30.0, float(np.abs(one).max()))
    # Different words of one size: their ink is spread differently along the line.
    if np.abs(np.cumsum((one - other).mean(axis=0))).max() > 1.5 * contrast:
        return 1.0
    # A move of up to a pixel keeps every value between those of its neighbours, so one look at the
    # neighbours rules out most pairs before the moves are tried.
    around = np.stack([np.roll(_soft(other), (y, x), (0, 1)) for y in (0, 1, -1) for x in (0, 1, -1)])
    here = _soft(one)
    outside = np.maximum(here - around.max(axis=0), around.min(axis=0) - here).max() / contrast
    if outside > 2 * limit:
        return 1.0
    stretches = list(range(0, width - 1, 10))
    best = np.full(len(stretches), np.inf)
    for dy in (0, 0.5, -0.5, 1, -1):
        for dx in (0, 0.25, -0.25, 0.5, -0.5, 0.75, -0.75, 1, -1):
            # both are moved by half of it, since moving by a part of a pixel also blurs
            x, y = (_aside(_aside(k, s * dy / 2, 0), s * dx / 2, 1) for k, s in ((one, 1), (other, -1)))
            off = np.abs(_soft(x) - _soft(y)).max(axis=0) / contrast
            best = np.minimum(best, np.maximum.reduceat(off, stretches))
            if best.max() <= limit:
                return float(best.max())
        if dy == 0 and best.max() > 2 * limit:       # far from it: no need to try the other heights
            break
    return float(best.max())


def _same(p, q) -> bool:
    np = _numpy()
    if abs(p.shape[0] - q.shape[0]) > 1 or abs(p.shape[1] - q.shape[1]) > 1:
        return False
    if p.shape == q.shape and np.array_equal(p, q):
        return True
    # another tone of the same drawing is a change, although no single pixel is far off
    if np.abs(p.mean(axis=(0, 1)) - q.mean(axis=(0, 1))).max() > 6:
        return False
    return _apart(p, q, SAME) <= SAME


def _classes(*lists: list[_Block]) -> list[list[int]]:
    """A number for each block, the same number for blocks that look the same."""
    known: list = []
    exact: dict[tuple, int] = {}
    by_size: dict[tuple[int, int], list[int]] = {}
    out = []
    for blocks in lists:
        ids = []
        for b in blocks:
            h, w = b.pixels.shape[:2]
            key = (h, w, b.pixels.tobytes())
            if key in exact:
                ids.append(exact[key])
                continue
            near = (i for dh in (0, 1, -1) for dw in (0, 1, -1) for i in by_size.get((h + dh, w + dw), ()))
            found = next((i for i in near if _same(known[i], b.pixels)), None)
            if found is None:
                found = len(known)
                known.append(b.pixels)
                by_size.setdefault((h, w), []).append(found)
            exact[key] = found
            ids.append(found)
        out.append(ids)
    return out


def _photo(p, q, box_p: Box, box_q: Box) -> list[Change] | None:
    """Two large pictures of one size that cannot be cut: the places where their pixels differ."""
    np = _numpy()
    h, w = p.shape[:2]
    if p.shape != q.shape or h < 8 * CELL or w < 8 * CELL:
        return None
    off = np.abs(p - q).max(axis=2) > 40
    grid = np.zeros((-(-h // CELL), -(-w // CELL)), dtype=bool)
    ys, xs = np.nonzero(off)
    grid[ys // CELL, xs // CELL] = True
    left = {(int(y), int(x)) for y, x in zip(*np.nonzero(grid))}
    out = []
    while left:
        todo, seen = [left.pop()], []
        while todo:
            y, x = todo.pop()
            seen.append((y, x))
            for ny in range(y - 2, y + 3):
                for nx in range(x - 2, x + 3):
                    if (ny, nx) in left:
                        left.remove((ny, nx))
                        todo.append((ny, nx))
        t, b = min(y for y, _ in seen) * CELL, min(h, (max(y for y, _ in seen) + 1) * CELL)
        s, e = min(x for _, x in seen) * CELL, min(w, (max(x for _, x in seen) + 1) * CELL)
        out.append(Change((box_p[0] + s, box_p[1] + t, box_p[0] + e, box_p[1] + b),
                          (box_q[0] + s, box_q[1] + t, box_q[0] + e, box_q[1] + b)))
    return out


def _one(a, b, x: _Block, y: _Block, by: int) -> list[Change]:
    """Two blocks that differ: look inside, along the other direction, or mark them whole."""
    bx, by_box = _background(x.pixels), _background(y.pixels)
    whole = [Change(x.box, y.box)]
    if abs(bx - by_box).max() > 12:
        return whole
    for axis in (by, 1 - by):
        gap = ROW_GAP if axis == 0 else _word_gap(min(x.pixels.shape[0], y.pixels.shape[0]))
        p, q = _cut(a, x.box, bx, axis, gap), _cut(b, y.box, by_box, axis, gap)
        if len(p) > 1 or len(q) > 1:
            return _align(a, b, p, q, x.box, y.box, axis)     # nothing when the parts only moved
    return _photo(x.pixels, y.pixels, x.box, y.box) or whole


def _words(a, blocks: list[_Block], bg, gap: int) -> list[_Block]:
    return [w for b in blocks for w in _cut(a, b.box, bg, 1, gap)]


def _columns(a, b, ps: list[_Block], qs: list[_Block]) -> list[Change] | None:
    """The changes in two stretches of rows, compared by their columns; None when there is one column."""
    boxes = []
    for blocks in (ps, qs):
        each = [k.box for k in blocks]
        boxes.append((min(k[0] for k in each), each[0][1], max(k[2] for k in each), each[-1][3]))
    p, q = (_cut(im, box, _background(im[box[1]:box[3], box[0]:box[2]]), 1, 2 * COL_GAP)
            for im, box in zip((a, b), boxes))
    if len(p) < 2 or len(p) != len(q):
        return None
    return _align(a, b, p, q, boxes[0], boxes[1], 1)


def _spelled_alike(a, b, ps: list[_Block], qs: list[_Block]) -> bool:
    """The same letters in the same order, only grouped into words differently (a word broken at its
    hyphen, or a space that is a pixel narrower)."""
    if not ps or not qs:
        return False
    x, y = _classes(_words(a, ps, _background(a), 2), _words(b, qs, _background(b), 2))
    return x == y


def _steps(p: list[_Block], q: list[_Block], ids_p: list[int], ids_q: list[int], axis: int):
    """What differs between the two lists. A stretch that holds lines of text and something taller (a
    picture, a row of a table) is taken apart, so that its lines are still read as one paragraph."""
    def kinds(blocks, start, end):
        cuts: list[list] = []
        for n in range(start, end):
            line = blocks[n].pixels.shape[0] <= LINE
            if cuts and cuts[-1][0] == line:
                cuts[-1][2] = n + 1
            else:
                cuts.append([line, n, n + 1])
        return cuts

    for op, i1, i2, j1, j2 in SequenceMatcher(None, ids_p, ids_q, autojunk=False).get_opcodes():
        if op == "equal":
            continue
        x, y = kinds(p, i1, i2), kinds(q, j1, j2)
        if axis == 0 and op == "replace" and [k[0] for k in x] == [k[0] for k in y]:
            for (_, s, e), (_, u, v) in zip(x, y):
                yield op, s, e, u, v
        else:
            yield op, i1, i2, j1, j2


def _align(a, b, p: list[_Block], q: list[_Block], box_p: Box, box_q: Box, axis: int) -> list[Change]:
    ids_p, ids_q = _classes(p, q)
    out: list[Change] = []
    for op, i1, i2, j1, j2 in _steps(p, q, ids_p, ids_q, axis):
        ps, qs = p[i1:i2], q[j1:j2]
        # where the missing side would stand
        end = 3 if axis == 0 else 1
        at_p = p[i1 - 1].box[end] if i1 else box_p[1]
        at_q = q[j1 - 1].box[end] if j1 else box_q[1]
        if axis == 0 and ps and qs and all(k.pixels.shape[0] <= LINE for k in ps + qs):
            # lines of text: a longer word moves its neighbours to the next line, so compare words
            # one gap for both sides, or a line with a bracket in it is split unlike its partner
            gap = _word_gap(sorted(k.pixels.shape[0] for k in ps + qs)[(len(ps) + len(qs)) // 2])
            wp, wq = _words(a, ps, _background(a), gap), _words(b, qs, _background(b), gap)
            if len(wp) > 1 or len(wq) > 1:
                out += _align(a, b, wp, wq, (0, at_p, 0, 0), (0, at_q, 0, 0), 2)
                continue
        if axis == 2 and _spelled_alike(a, b, ps, qs):
            continue
        if op == "replace":
            pairs, ps, qs = _pairs(ps, qs)
            if axis == 0 and ps and qs:
                # one side was cut into lines where the other was not (the cells of a row overlap
                # differently), so the two stretches are compared column by column
                across = _columns(a, b, ps, qs)
                if across is not None:
                    out += across
                    ps, qs = [], []
            for x, y in pairs:
                out += _one(a, b, x, y, 1 - axis) if axis < 2 else [Change(x.box, y.box)]
        for box in _stack(ps) if axis == 0 else [x.box for x in ps]:
            out.append(Change(box, None, after_at=at_q, line=axis == 0))
        for box in _stack(qs) if axis == 0 else [y.box for y in qs]:
            out.append(Change(None, box, before_at=at_p, line=axis == 0))
    return out


def _stack(blocks: list[_Block]) -> list[Box]:
    """The boxes of whole lines, where lines that follow closely (a paragraph) or are equally wide
    (the parts of one card) become one."""
    out: list[Box] = []
    for b in (k.box for k in blocks):
        o = out[-1] if out else None
        if o and (b[1] - o[3] <= max(12, b[3] - b[1]) or (b[0], b[2]) == (o[0], o[2])):
            out[-1] = (min(o[0], b[0]), o[1], max(o[2], b[2]), b[3])
        else:
            out.append(b)
    return out


def _pairs(ps: list[_Block], qs: list[_Block]):
    """Put blocks of about the same width and height together, in order; the rest stands alone."""
    if len(ps) == len(qs):
        return list(zip(ps, qs)), [], []
    pairs, alone_p, rest = [], [], list(qs)
    for x in ps:
        h, w = x.pixels.shape[:2]
        k = next((k for k, y in enumerate(rest) if abs(y.pixels.shape[1] - w) <= 0.15 * w
                  and abs(y.pixels.shape[0] - h) <= 0.4 * h), None)
        if k is None:
            alone_p.append(x)
        else:
            pairs.append((x, rest.pop(k)))
    return pairs, alone_p, rest


def pictures(before, after) -> list[Change]:
    """The changes between two Pillow images of the same width."""
    np = _numpy()
    a, b = (np.asarray(i.convert("RGB"), dtype=np.int16) for i in (before, after))
    if a.shape[1] != b.shape[1]:
        raise ValueError("the pictures have different widths")
    if a.shape == b.shape and np.array_equal(a, b):
        return []
    box_a, box_b = (0, 0, a.shape[1], a.shape[0]), (0, 0, b.shape[1], b.shape[0])
    bg_a, bg_b = _background(a), _background(b)
    if abs(bg_a - bg_b).max() > 12:                  # another background is a change of everything
        return [Change(box_a, box_b)]
    p, q = _cut(a, box_a, bg_a, 0, ROW_GAP), _cut(b, box_b, bg_b, 0, ROW_GAP)
    return _align(a, b, p, q, box_a, box_b, 0)


# --- texts --------------------------------------------------------------------------------------

Piece = tuple[str, bool]             # some text, and whether it changed


def texts(before: str, after: str) -> tuple[list[Piece], list[Piece]]:
    """Both texts in pieces, each piece marked as changed or not. Words are compared, not letters."""
    a, b = (re.findall(r"\s+|\w+|[^\w\s]", t) for t in (before, after))
    ops = SequenceMatcher(None, a, b, autojunk=False).get_opcodes()
    left: list[Piece] = []
    right: list[Piece] = []

    def put(side: list[Piece], words: list[str], changed: bool) -> None:
        text = "".join(words)
        if not text:
            return
        if side and side[-1][1] == changed:
            side[-1] = (side[-1][0] + text, changed)
        else:
            side.append((text, changed))

    for n, (op, i1, i2, j1, j2) in enumerate(ops):
        same = "".join(a[i1:i2])
        # a space, or one short word, between two changes reads as one change
        bridge = op == "equal" and 0 < n < len(ops) - 1 and "\n" not in same and len(same.strip()) <= 3
        put(left, a[i1:i2], op != "equal" or bridge)
        put(right, b[j1:j2], op != "equal" or bridge)
    return left, right


@dataclass
class Passage:
    """One place where two texts differ. `before` or `after` is empty where the passage exists in one text only."""
    heading: str                     # the headings it stands under, "" before the first one
    before: list[Piece]
    after: list[Piece]


_HEADING = re.compile(r"(#{1,6})\s+(.+?)\s*#*$")
_FENCE = re.compile(r"\s*(```|~~~)")
_OWN_LINE = re.compile(r"\s*(?:[-*+]|\d+[.)]|>|\|)(?:\s|$|[^\s*])")


def _blocks(text: str) -> list[tuple[str, str]]:
    """The paragraphs, list items, table rows and code blocks of a markdown text, each with the headings above it. The lines
    of a paragraph become one, so a paragraph whose lines only broke elsewhere is the same paragraph. One that
    begins further to the right is not."""
    out: list[tuple[str, str]] = []
    path: list[tuple[int, str]] = []
    lines: list[str] = []
    fence = ""

    def close(join: str = " ") -> None:
        body = join.join(lines)
        lines.clear()
        if body.strip():
            out.append((" > ".join(t for _, t in path), body))

    for line in text.splitlines():
        mark = _FENCE.match(line)
        if fence:
            lines.append(line)
            if mark and mark[1] == fence:
                fence = ""
                close("\n")
        elif mark:
            close()
            fence = mark[1]
            lines.append(line)
        elif m := _HEADING.match(line):
            close()
            path = [h for h in path if h[0] < len(m[1])] + [(len(m[1]), m[2])]
            out.append((" > ".join(t for _, t in path), line.strip()))
        elif not line.strip():
            close()
        else:
            if _OWN_LINE.match(line):
                close()
            # the spaces before the first line are kept: they put an item under another one, or make a paragraph code
            lines.append(line.strip() if lines else line.rstrip())
    close("\n" if fence else " ")
    return out


#: Two paragraphs that share less than this read as one taken away and one added, not as an edit.
ALIKE = 0.4


def _partners(old: list[str], new: list[str]) -> list[tuple[int | None, int | None]]:
    """Which old paragraph became which new one, in order. One without a partner stands alone."""
    score = [[0.0] * len(new) for _ in old]
    for i, a in enumerate(old):
        words = SequenceMatcher(None, autojunk=False)
        words.set_seq2(a.split())
        for j, b in enumerate(new):
            words.set_seq1(b.split())
            if words.real_quick_ratio() >= ALIKE and words.quick_ratio() >= ALIKE:
                score[i][j] = words.ratio()
    best = [[0.0] * (len(new) + 1) for _ in range(len(old) + 1)]
    for i in range(len(old) - 1, -1, -1):
        for j in range(len(new) - 1, -1, -1):
            pair = score[i][j] + best[i + 1][j + 1] if score[i][j] >= ALIKE else 0.0
            best[i][j] = max(pair, best[i + 1][j], best[i][j + 1])
    out: list[tuple[int | None, int | None]] = []
    i = j = 0
    while i < len(old) and j < len(new):
        if score[i][j] >= ALIKE and best[i][j] == score[i][j] + best[i + 1][j + 1]:
            out.append((i, j))
            i, j = i + 1, j + 1
        elif best[i][j] == best[i + 1][j]:
            out.append((i, None))
            i += 1
        else:
            out.append((None, j))
            j += 1
    return out + [(n, None) for n in range(i, len(old))] + [(None, n) for n in range(j, len(new))]


def passages(before: str, after: str) -> list[Passage]:
    """The places where two long markdown texts differ, in order. Paragraphs are lined up first and words are compared only
    inside a paragraph that changed, so a text of hundreds of kilobytes takes a moment."""
    a, b = _blocks(before), _blocks(after)
    out: list[Passage] = []
    for op, i1, i2, j1, j2 in SequenceMatcher(None, [t for _, t in a], [t for _, t in b], autojunk=False).get_opcodes():
        if op == "equal":
            continue
        for i, j in _partners([t for _, t in a[i1:i2]], [t for _, t in b[j1:j2]]):
            if i is not None and j is not None:
                left, right = texts(a[i1 + i][1], b[j1 + j][1])
            else:
                left = [] if i is None else [(a[i1 + i][1], True)]
                right = [] if j is None else [(b[j1 + j][1], True)]
            out.append(Passage(b[j1 + j][0] if j is not None else a[i1 + i][0], left, right))
    return out
