"""One picture that holds a before and an after, with what changed marked in both.

    from plaincard import compare
    compare.pictures("before.png", "after.png", "change.png")
    compare.texts("Pay now", "Pay later", "change.png")

The result is made to be read on a phone: it is narrow, it shows only the parts around a change
(unless `whole` is set), and the outline of a mark keeps its thickness however large the source is.
"""
from __future__ import annotations

import base64
import io
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

from plaincard import diff, export, style

MARGIN = 16                 # around and between the two halves, in CSS pixels
LABEL = 34                  # the height of the line with "Before" or "After"
STACKED, BESIDE = 540, 800  # canvas widths: one half over the other, or side by side
NEAR = 160                  # changes closer than this (in source pixels) share one strip
MOST = 6                    # strips in one picture
READABLE = 760              # a crop is at least this wide in source pixels, so it keeps its context
PAD = 2.5                   # between the marked content and its outline
TEXT_SIZE = 19


class NothingChanged(ValueError):
    """The two sides are the same, or their content only moved."""


@dataclass
class Result:
    path: Path
    changes: int
    notes: list[str] = field(default_factory=list)


def _esc(s: str) -> str:
    return s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace('"', "&quot;")


def _pillow():
    try:
        from PIL import Image  # noqa: PLC0415 - only a comparison needs it
        return Image
    except ImportError as e:
        raise RuntimeError("compare needs Pillow and numpy: pip install 'plaincard[compare]'") from e


def _open(path: str | Path):
    Image = _pillow()
    with Image.open(path) as im:
        im = im.convert("RGBA")
        plain = Image.new("RGB", im.size, "white")
        plain.paste(im, mask=im.getchannel("A"))
        return plain


def _same_width(a, b, fit: bool, notes: list[str]):
    """Refuse two widths unless `fit`, which scales the wider picture down. Heights may differ."""
    if a.width != b.width:
        sizes = f"the before is {a.width}x{a.height} and the after is {b.width}x{b.height}"
        if not fit:
            raise ValueError(f"the pictures have different widths ({sizes}); take both at one width, "
                             "or pass --fit to scale the wider one down")
        width = min(a.width, b.width)
        which = "before" if a.width > width else "after"
        a, b = (i if i.width == width else i.resize((width, max(1, round(i.height * width / i.width))))
                for i in (a, b))
        notes.append(f"{sizes}, so the {which} was scaled down to a width of {width}")
    elif a.height != b.height:
        notes.append(f"the before is {a.height} pixels high and the after is {b.height}, "
                     "so they were lined up by their content")
    return a, b


@dataclass
class _Strip:
    """A window of the before and one of the after, each as top and bottom, and the marks in them."""
    changes: list[diff.Change]
    before: tuple[int, int] = (0, 0)
    after: tuple[int, int] = (0, 0)


def _reach(changes: list[diff.Change], side: str) -> tuple[int, int]:
    at = f"{side}_at"
    boxes = [getattr(c, side) or (0, getattr(c, at), 0, getattr(c, at)) for c in changes]
    return min(b[1] for b in boxes), max(b[3] for b in boxes)


def _strips(changes: list[diff.Change]) -> list[_Strip]:
    order = sorted(changes, key=lambda c: (_reach([c], "after"), _reach([c], "before")))
    groups = [[c] for c in order]

    def apart(g, h) -> int:
        return max(_reach(h, s)[0] - _reach(g, s)[1] for s in ("before", "after"))

    while len(groups) > 1:
        gaps = [apart(g, h) for g, h in zip(groups, groups[1:])]
        k = min(range(len(gaps)), key=gaps.__getitem__)
        if gaps[k] > NEAR and len(groups) <= MOST:
            break
        groups[k:k + 2] = [groups[k] + groups[k + 1]]
    return [_Strip(g) for g in groups]


def _window(low: int, high: int, size: int, limit: int) -> tuple[int, int]:
    """`size` pixels around low..high, moved to stay inside 0..limit."""
    size = min(limit, max(size, high - low))
    start = min(max(0, (low + high - size) // 2), limit - size)
    return start, start + size


def _png(im) -> str:
    buf = io.BytesIO()
    im.save(buf, "PNG")
    return "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode()


def _join(boxes: list[diff.Box], reach: float) -> list[diff.Box]:
    """Boxes that stand next to each other on one line become one, so a phrase is one mark."""
    out: list[diff.Box] = []
    for b in sorted(boxes, key=lambda b: (b[1], b[0])):
        for k, o in enumerate(out):
            level = min(o[3], b[3]) - max(o[1], b[1]) > 0.5 * max(o[3] - o[1], b[3] - b[1])
            if level and max(o[0], b[0]) - min(o[2], b[2]) <= max(reach, 0.6 * (b[3] - b[1])):
                out[k] = (min(o[0], b[0]), min(o[1], b[1]), max(o[2], b[2]), max(o[3], b[3]))
                break
        else:
            out.append(b)
    return out


def _draw(svg: str, width: int, height: int, out: Path, crop: bool = False) -> None:
    with tempfile.TemporaryDirectory(prefix="plaincard-compare-") as tmp:
        source = Path(tmp) / "compare.svg"
        source.write_text(f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" '
                          f'viewBox="0 0 {width} {height}"><rect width="100%" height="100%" '
                          f'fill="{style.BACKGROUND}"/>{svg}</svg>')
        out.parent.mkdir(parents=True, exist_ok=True)
        export.png(source, out)


def _title(x: float, y: float, text: str) -> str:
    return (f'<text x="{x:.1f}" y="{y + 22:.1f}" font-family="{style.SANS}" font-size="17" '
            f'font-weight="600" fill="{style.TEXT}">{_esc(text)}</text>')


def pictures(before: str | Path, after: str | Path, out: str | Path, accent: str | None = "amber",
             labels: tuple[str, str] = ("Before", "After"), fit: bool = False,
             whole: bool = False) -> Result:
    """Write one PNG with both pictures and their changes marked. Raises NothingChanged when there
    is nothing to mark, and ValueError when the widths differ and `fit` is not set."""
    colour, out, notes = style.accent(accent), Path(out), []
    a, b = _same_width(_open(before), _open(after), fit, notes)
    changes = diff.pictures(a, b)
    if not changes:
        raise NothingChanged("nothing to mark: the two pictures show the same content")
    marked = max(sum((c[2] - c[0]) * (c[3] - c[1]) for ch in changes if (c := getattr(ch, side)))
                 / (im.width * im.height) for side, im in (("before", a), ("after", b)))
    if marked > 0.4:
        notes.append("a large part of the page is marked, so check that both pictures show the same "
                     "page at the same scroll position")
    strips = [_Strip(changes)] if whole else _strips(changes)
    pad = 72
    if whole:
        x0, x1 = 0, a.width
        strips[0].before, strips[0].after = (0, a.height), (0, b.height)
    else:
        sides = [c for ch in changes for c in (ch.before, ch.after) if c]
        x0, x1 = _window(min(s[0] for s in sides) - pad, max(s[2] for s in sides) + pad,
                         max(READABLE, round(0.45 * a.width)), a.width)
        for s in strips:
            tall = max(hi - lo for lo, hi in (_reach(s.changes, "before"), _reach(s.changes, "after"))) + 2 * pad
            s.before = _window(*_reach(s.changes, "before"), tall, a.height)
            s.after = _window(*_reach(s.changes, "after"), tall, b.height)
    tallest = max(max(s.before[1] - s.before[0], s.after[1] - s.after[0]) for s in strips)
    beside = tallest > 1.2 * (x1 - x0)
    canvas = BESIDE if beside else STACKED
    half = (canvas - 3 * MARGIN) / 2 if beside else canvas - 2 * MARGIN
    scale = half / (x1 - x0)
    svg, y = [], MARGIN
    for n, s in enumerate(strips):
        if n:
            svg.append(f'<line x1="{MARGIN}" x2="{canvas - MARGIN}" y1="{y + 4}" y2="{y + 4}" '
                       f'stroke="{style.DETAIL}" stroke-width="2" stroke-dasharray="2 7"/>')
            y += MARGIN + 8
        bottom = y
        for k, (im, side, label) in enumerate(((a, "before", labels[0]), (b, "after", labels[1]))):
            top, end = getattr(s, side)
            x = MARGIN + (half + MARGIN if beside and k else 0)
            here = y if beside or not k else bottom + MARGIN
            height = (end - top) * scale
            svg.append(_title(x, here, label))
            here += LABEL
            svg.append(f'<image x="{x:.1f}" y="{here:.1f}" width="{half:.1f}" height="{height:.1f}" '
                       f'preserveAspectRatio="none" href="{_png(im.crop((x0, top, x1, end)))}"/>')
            boxes = [getattr(c, side) for c in s.changes if getattr(c, side)]
            for m in _join(boxes, 6 / scale):
                gx, gy = x + (m[0] - x0) * scale - PAD, here + (m[1] - top) * scale - PAD
                gw, gh = (m[2] - m[0]) * scale + 2 * PAD, (m[3] - m[1]) * scale + 2 * PAD
                gx, gy = max(x, gx), max(here, gy)
                gw, gh = min(gw, x + half - gx), min(gh, here + height - gy)
                svg.append(f'<rect x="{gx:.1f}" y="{gy:.1f}" width="{gw:.1f}" height="{gh:.1f}" rx="3" '
                           f'fill="{colour}" fill-opacity="0.28" stroke="{colour}" stroke-width="2.5"/>')
            for c in s.changes:
                if c.line and not getattr(c, side):      # where the added or removed part would stand
                    ly = min(here + height - 2, max(here + 2, here + (getattr(c, f"{side}_at") - top) * scale + 4))
                    svg.append(f'<line x1="{x:.1f}" x2="{x + half:.1f}" y1="{ly:.1f}" y2="{ly:.1f}" '
                               f'stroke="{colour}" stroke-width="2.5" stroke-dasharray="7 5"/>')
            bottom = max(bottom, here + height) if beside else here + height
        y = bottom + MARGIN
    _draw("".join(svg), canvas, round(y), out)
    return Result(out, len(changes), notes)


def _paragraphs(pieces: list[diff.Piece]) -> list[list[diff.Piece]]:
    lines: list[list[diff.Piece]] = [[]]
    for text, changed in pieces:
        for n, part in enumerate(text.split("\n")):
            if n:
                lines.append([])
            if part:
                lines[-1].append((part, changed))
    return lines


def _html(pieces: list[diff.Piece], colour: str, whole: bool) -> tuple[str, int]:
    """The text as HTML, and how many characters it shows. Paragraphs far from a change are left out."""
    lines = _paragraphs(pieces)
    touched = [n for n, ln in enumerate(lines) if any(c for _, c in ln)]
    keep = [whole or not touched or min(abs(n - t) for t in touched) <= 1 for n in range(len(lines))]
    out, shown, skipped = [], 0, 0
    for n, ln in enumerate(lines + [None]):
        if ln is not None and not keep[n]:
            skipped += any(t.strip() for t, _ in ln)
            continue
        if skipped:
            out.append(f'<p style="margin:0 0 8px;color:{style.MUTED}">⋯ {skipped} more '
                       f'line{"s" if skipped > 1 else ""} without a change</p>')
            skipped = 0
        if ln is None:
            break
        shown += 60 + sum(len(t) for t, _ in ln)
        body = "".join(
            f'<span style="background:{colour};color:{style.BACKGROUND};border-radius:3px;padding:1px 2px;'
            f'-webkit-box-decoration-break:clone;box-decoration-break:clone">{_esc(t)}</span>' if c else _esc(t)
            for t, c in ln)
        out.append(f'<p style="margin:0 0 8px;min-height:8px">{body}</p>')
    return "".join(out), shown


def texts(before: str, after: str, out: str | Path, accent: str | None = "amber",
          labels: tuple[str, str] = ("Before", "After"), whole: bool = False) -> Result:
    """Write one PNG with both texts and the changed words marked in each."""
    _pillow()                                        # before the work, not after it
    colour, out = style.accent(accent), Path(out)
    left, right = diff.texts(before, after)
    count = max(sum(c for _, c in left), sum(c for _, c in right))
    if not count:
        raise NothingChanged("nothing to mark: the two texts are the same")
    halves, room = [], 0
    for pieces, label in ((left, labels[0]), (right, labels[1])):
        body, shown = _html(pieces, colour, whole)
        room += 120 + round(shown / 30) * 40
        halves.append(f'<div style="font-weight:600;font-size:17px;margin:0 0 8px">{_esc(label)}</div>'
                      f'<div style="background:#1a212a;border-radius:8px;padding:14px 16px 8px;'
                      f'margin:0 0 {MARGIN}px;overflow-wrap:anywhere;white-space:pre-wrap">{body}</div>')
    if room > 16000:
        raise ValueError("the texts are too long for one picture; compare the part that changed")
    font = style.SANS.replace("'", "")
    svg = (f'<foreignObject x="{MARGIN}" y="{MARGIN}" width="{STACKED - 2 * MARGIN}" height="{room}">'
           f'<div xmlns="http://www.w3.org/1999/xhtml" style="font:{TEXT_SIZE}px/1.45 {font};'
           f'color:{style.TEXT}">{"".join(halves)}</div></foreignObject>')
    _draw(svg, STACKED, room, out)
    _shorten(out)
    return Result(out, count)


def _shorten(path: Path) -> None:
    """Cut the empty room under the last line, which was reserved before the browser wrapped the text."""
    from PIL import ImageChops  # noqa: PLC0415
    Image = _pillow()
    with Image.open(path) as im:
        im = im.convert("RGB")
    box = ImageChops.difference(im, Image.new("RGB", im.size, im.getpixel((0, 0)))).getbbox()
    im.crop((0, 0, im.width, min(im.height, box[3] + 2 * MARGIN))).save(path)
