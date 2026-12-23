"""Turn a spec into an SVG.

The layout keeps text and diagram apart by construction: the text block owns the top of the canvas,
the diagram is scaled to fit the region left below it, and text that would not fit its width is
wrapped or refused, never drawn over the picture, over another text or past the canvas. The name and
the line of a card or banner, a card's footer, a diagram's caption and the labels under parts are all
measured before anything is written, and an edge grows to hold its label.
"""
from __future__ import annotations

from dataclasses import dataclass

from plaincard import parts as P
from plaincard import style
from plaincard.spec import Edge, Part, Spec, SpecError

#: rough advance width of one character, as a fraction of the font size
SANS_EM = 0.47
MONO_EM = 0.61
GAP = 18          # between a part and an edge, on each side of the edge
LABEL_SPACE = 34  # under a row whose parts have labels
LABEL = 18        # the font size of a part's and an edge's label, before the diagram is scaled


def _esc(s: str) -> str:
    return s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


@dataclass
class Label:
    """The label under a part, in the diagram's own units: its text and the x it is centred on."""
    part: str
    text: str
    x: float

    @property
    def half(self) -> float:
        return _width(self.text, LABEL) / 2


def _width(text: str, size: float) -> float:
    """The estimated width of a line of monospaced text."""
    return len(text) * size * MONO_EM


def _must_fit(what: str, text: str, size: float, width: float) -> None:
    """Refuse a text wider than `width`, naming it and how many characters fit."""
    if _width(text, size) > width:
        fits = max(0, int(width / (size * MONO_EM)))
        raise SpecError(f"{what} {text!r} is too long: {len(text)} characters, and {fits} fit here; "
                        "shorten it")


def wrap(text: str, size: float, width: float) -> list[str]:
    """Greedy word wrap by estimated width."""
    per_line = max(10, int(width / (size * SANS_EM)))
    lines, cur = [], ""
    for word in text.split():
        cand = f"{cur} {word}".strip()
        if len(cand) <= per_line or not cur:
            cur = cand
        else:
            lines.append(cur)
            cur = word
    if cur:
        lines.append(cur)
    return lines


def _edge_length(e: Edge) -> float:
    """How long an edge is drawn. Its label stands over it, between the two parts, so a label wider
    than the edge and the gaps beside it (less half a character on each side) makes the edge longer."""
    return max(e.length, _width(e.label + " ", LABEL) - 2 * GAP) if e.label else e.length


def _edge_svg(e: Edge, x: float, y: float, length: float, ink: P.Ink) -> str:
    color = ink.line if e.kind == "line" else ink.accent
    dash = "2 10" if e.kind == "dots" else ""
    out = P._line(x, y, x + length, y, color, style.STROKE, dash)
    if e.kind == "arrow":
        out += P._path(f"M{x + length - 12} {y - 10} L {x + length} {y} L {x + length - 12} {y + 10}",
                       color, style.STROKE)
    if e.label:
        out += P._text(x + length / 2, y - 16, e.label, color, size=LABEL)
    return out


def row(items: list, ink: P.Ink) -> tuple[float, float, str, list[Label]]:
    """Lay the diagram's items out left to right. Returns width, height, SVG and the parts' labels."""
    drawn, labels = [], []
    for it in items:
        if isinstance(it, Part):
            fn = P.PARTS[it.name]
            try:
                kw = dict(it.options)
                if it.accent is not None:
                    kw["accent"] = it.accent
                d = fn(ink, **kw)
            except (TypeError, ValueError) as e:
                raise SpecError(f"{it.name}: {e}") from None
            drawn.append((it, d))
        else:
            drawn.append((it, None))
    labelled = any(isinstance(it, Part) and it.label for it, _ in drawn)
    body_h = max([d.h for _, d in drawn if d] or [0])
    h = body_h + (LABEL_SPACE if labelled else 0)
    mid = body_h / 2
    x, out = 0.0, ""
    for i, (it, d) in enumerate(drawn):
        if d is not None:
            y = (body_h - d.h) / 2
            out += f'<g transform="translate({x:.1f} {y:.1f})">{d.svg}</g>'
            if it.label:
                labels.append(Label(it.name, it.label, x + d.w / 2))
                out += P._text(x + d.w / 2, body_h + 28, it.label,
                               ink.accent if it.accent else style.MUTED, size=LABEL)
            x += d.w
        else:
            x += GAP
            length = _edge_length(it)
            out += _edge_svg(it, x, mid, length, ink)
            x += length
        nxt = drawn[i + 1] if i + 1 < len(drawn) else None
        if d is None:
            x += GAP  # as much after an edge as before it, or its label reaches into the next part
        elif nxt is not None and nxt[1] is not None:
            x += 40   # two parts side by side, no edge between them
    return x, h, out, labels


def _fit(w: float, h: float, box: tuple[float, float, float, float],
         max_scale: float) -> tuple[float, float, float]:
    """Where the diagram goes: the x and y of its top left corner on the canvas, and its scale."""
    bx, by, bw, bh = box
    if w <= 0 or h <= 0:
        return bx, by, 1.0
    s = min(bw / w, bh / h, max_scale)
    return bx + (bw - w * s) / 2, by + (bh - h * s) / 2, s


def _labels_fit(labels: list[Label], left: float, scale: float, canvas: float) -> None:
    """Refuse a part's label that would leave the canvas or run into the next part's label.

    A label may be wider than its part, because the space beside it is often free. So what bounds it
    is the nearer edge of the canvas, and the labels on either side."""
    for lb in labels:
        x = left + lb.x * scale
        _must_fit(f"the label on {lb.part}", lb.text, LABEL * scale,
                  2 * min(x, canvas - x))
    for a, b in zip(labels, labels[1:]):
        if a.x + a.half + LABEL * MONO_EM > b.x - b.half:      # at least one character apart
            raise SpecError(f"the labels {a.text!r} on {a.part} and {b.text!r} on {b.part} run into "
                            f"each other; shorten one of them, or put a longer edge between the parts")


def _title_size(name: str, start: int, smallest: int, width: float) -> int:
    size = start
    while size > smallest and _width(name, size) > width:
        size -= 2
    if _width(name, size) > width:
        raise SpecError(f"the name {name!r} is too long for this kind; shorten it")
    return size


def svg(spec: Spec) -> str:
    W, H = style.KINDS[spec.kind]
    ink = P.Ink(accent=spec.accent)
    w, h, diagram, labels = row(spec.diagram, ink) if spec.diagram else (0, 0, "", [])
    out = [f'<svg xmlns="http://www.w3.org/2000/svg" width="{W}" height="{H}" viewBox="0 0 {W} {H}">',
           f'<rect width="{W}" height="{H}" fill="{style.BACKGROUND}"/>']

    def text(x, y, s, size, color, font, weight=""):
        wt = f' font-weight="{weight}"' if weight else ""
        out.append(f'<text x="{x}" y="{y}" font-family="{font}" font-size="{size}"{wt} '
                   f'fill="{color}">{_esc(s)}</text>')

    if spec.kind == "card":
        text_w = W - 144
        size = _title_size(spec.name, 64, 44, text_w)
        out.append(f'<rect x="72" y="72" width="56" height="6" rx="3" fill="{spec.accent}"/>')
        text(72, 160, spec.name, size, style.TEXT, style.MONO, "600")
        lines = wrap(spec.line, 27, 760) if spec.line else []
        if len(lines) > 3:
            raise SpecError("the line is too long for a card: keep it to about two lines")
        for i, ln in enumerate(lines):
            text(72, 214 + i * 36, ln, 27, style.MUTED, style.SANS)
        top = 214 + max(len(lines) - 1, 0) * 36 + 50
        bottom = 560 if spec.footer else 600
        if spec.footer:
            _must_fit("the footer", spec.footer, 20, text_w)
            text(72, 604, spec.footer, 20, style.FAINT, style.MONO)
        box = (120, top, W - 240, bottom - top)
        scale_cap = 1.3     # a small drawing grows to fill its space, a big one shrinks
    elif spec.kind == "banner":
        size = _title_size(spec.name, 56, 40, 760)
        out.append(f'<rect x="64" y="96" width="48" height="6" rx="3" fill="{spec.accent}"/>')
        text(64, 182, spec.name, size, style.TEXT, style.MONO, "600")
        lines = wrap(spec.line, 24, 760) if spec.line else []
        if len(lines) > 3:
            raise SpecError("the line is too long for a banner: keep it to about two lines")
        for i, ln in enumerate(lines):
            text(64, 232 + i * 32, ln, 24, style.MUTED, style.SANS)
        box = (900, 50, 636, 300)
        scale_cap = 1.3
    elif spec.kind == "diagram":
        bottom = H - 40
        if spec.caption:
            _must_fit("the caption", spec.caption, 18, W)
            text(W / 2 - _width(spec.caption, 18) / 2, H - 28, spec.caption, 18,
                 style.MUTED, style.MONO)
            bottom = H - 70
        box = (40, 40, W - 80, bottom - 40)
        scale_cap = 1.25
    else:  # icon
        box = (96, 96, W - 192, H - 192)
        scale_cap = 1.6
    if diagram:
        left, top, scale = _fit(w, h, box, scale_cap)
        _labels_fit(labels, left, scale, W)
        out.append(f'<g fill="none" stroke-linecap="round" stroke-linejoin="round" '
                   f'transform="translate({left:.1f} {top:.1f}) scale({scale:.3f})">{diagram}</g>')
    out.append("</svg>")
    return "\n".join(out)
