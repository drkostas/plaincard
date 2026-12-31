"""Can the words in a picture be read on a phone?

    from plaincard import readable
    answer = readable.check("chart.png", "made")
    answer["verdict"]          # ok, refused, not judged or unknown
    readable.said(answer)      # the same in sentences, with the size each word needs

A picture is judged at the width a page shows it on a phone (WIDTH dots). Each word must then have
letters of at least 12 dots and enough contrast with the colour directly behind it.

The caller says what the picture is, because only the caller knows:

    made        drawn for the reader. It is judged.
    sent        the reader sent it. It is never refused.
    screenshot  a page or an app as it is. It is never refused.
    photo       taken with a camera. It is never refused.

The words are read by the text reader of macOS (Vision), on the machine itself. Elsewhere, and for
everything else that stops the check, the answer is "unknown", which never means ok or refused. It reads
English unless `language` names another one, and words in a language it was not told of can be missed.
The answer says how many words it read.
"""
from __future__ import annotations

import functools
import io
import math
import re
import statistics
import time
from dataclasses import dataclass
from pathlib import Path

from plaincard import style

WIDTH = 358            # a phone of 390 dots, less 16 free on each side of the page
MIN_SIZE = 12.0        # letter size (what a designer calls the font size), in shown dots
SIZE_SLACK = 0.5       # reading a size back from pixels is good to about half a dot
MIN_CONTRAST = 4.5     # WCAG 2 level AA for text of ordinary size
MIN_CONFIDENCE = 0.5   # below this the reader is guessing at a texture
GROUND = style.BACKGROUND   # the page behind a transparent picture
PIECE = 1.6            # a tall picture is read in pieces this many times as high as wide,
OVERLAP = 0.15         # that share this much of the width (54 shown dots, over two lines)
KINDS = ("made", "sent", "screenshot", "photo")
NOT_JUDGED = {"sent": "the reader sent it", "screenshot": "it shows a page or an app as it is",
              "photo": "it was taken with a camera"}
NEEDS = "the check needs macOS and pip install 'plaincard[check]'"


class CannotJudge(Exception):
    pass


@dataclass
class Word:
    text: str
    size: float      # letter size in shown dots
    contrast: float
    line: int

    def faults(self, min_size: float = MIN_SIZE, min_contrast: float = MIN_CONTRAST) -> list[str]:
        out = []
        if self.size < min_size - SIZE_SLACK:
            out.append("small")
        if self.contrast < min_contrast:
            out.append("pale")
        return out


# ---------- opening ----------

def _render_svg(data: bytes, width: int):
    """Draw an SVG with macOS itself, in this process."""
    from AppKit import (NSBitmapImageRep, NSCompositingOperationSourceOver, NSDeviceRGBColorSpace,
                        NSGraphicsContext, NSImage)
    from Foundation import NSData, NSMakeRect, NSZeroRect
    from PIL import Image
    # What macOS draws differently from a browser. A wrong drawing would give a wrong verdict, so such
    # a file is not judged at all.
    for what, pattern in (("HTML inside", rb"<foreignObject"), ("var() colours", rb"var\("),
                          ("sizes in per cent", rb"<(?!svg)\w+[^>]*\s(?:x|y|width|height)=.\d[\d.]*%"),
                          ("@ rules in its style", rb"<style[^<]*@"),
                          ("joined style selectors", rb"<style[^<]*\w[.#]\w[^{};<]*\{")):
        if re.search(pattern, data):
            raise CannotJudge(f"the SVG has {what}: give the PNG that a browser made of it")
    img = NSImage.alloc().initWithData_(NSData.dataWithBytes_length_(data, len(data)))
    if img is None or not img.size().width:
        raise CannotJudge("macOS cannot draw this SVG")
    height = round(width * img.size().height / img.size().width)
    rep = NSBitmapImageRep.alloc().initWithBitmapDataPlanes_pixelsWide_pixelsHigh_bitsPerSample_samplesPerPixel_hasAlpha_isPlanar_colorSpaceName_bytesPerRow_bitsPerPixel_(  # noqa: E501
        None, width, height, 8, 4, True, False, NSDeviceRGBColorSpace, 0, 0)
    NSGraphicsContext.saveGraphicsState()
    NSGraphicsContext.setCurrentContext_(NSGraphicsContext.graphicsContextWithBitmapImageRep_(rep))
    img.drawInRect_fromRect_operation_fraction_(
        NSMakeRect(0, 0, width, height), NSZeroRect, NSCompositingOperationSourceOver, 1.0)
    NSGraphicsContext.restoreGraphicsState()
    return Image.open(io.BytesIO(bytes(rep.representationUsingType_properties_(4, {}))))


def _own_width(path: Path, img) -> float:
    """The width in the units the picture was drawn in: pixels, or an SVG's own units."""
    if path.suffix.lower() == ".svg":
        root = re.search(r"<svg[^>]*>", path.read_text(errors="replace"))[0]
        m = (re.search(r"viewBox=.\s*[-\d.]+[\s,]+[-\d.]+[\s,]+([\d.]+)", root)
             or re.search(r"\swidth=.([\d.]+)", root))
        if m:
            return float(m[1])
    return img.width


def _open(path: Path, ground: str, width: int = WIDTH):
    from PIL import Image, ImageColor
    data = path.read_bytes()
    try:
        img = _render_svg(data, width * 4) if path.suffix.lower() == ".svg" else Image.open(io.BytesIO(data))
        img = img.convert("RGBA")
    except (OSError, Image.DecompressionBombError) as e:
        raise CannotJudge(f"not a picture that can be opened: {e}") from e
    out = Image.new("RGBA", img.size, ImageColor.getrgb(ground) + (255,))
    out.alpha_composite(img)
    return out.convert("RGB")


# ---------- reading ----------

def _request():
    import Vision
    req = Vision.VNRecognizeTextRequest.alloc().init()
    req.setRecognitionLevel_(Vision.VNRequestTextRecognitionLevelAccurate)
    req.setUsesLanguageCorrection_(False)
    return req


def _reader_language(name: str) -> str:
    """The reader's own name for a language, or CannotJudge when it does not know it."""
    known, _ = _request().supportedRecognitionLanguagesAndReturnError_(None)
    for tag in known or []:
        if tag.lower() == name.lower() or tag.split("-")[0].lower() == name.lower():
            return tag
    named = {"el": "Greek"}.get(name.split("-")[0].lower(), repr(name))
    raise CannotJudge(f"the text reader of this Mac does not read {named}")


def pieces(width: int, height: int) -> list[tuple[int, int]]:
    """(top, bottom) of each piece. The reader misses small words in a very tall picture."""
    high, step = round(width * PIECE), round(width * (PIECE - OVERLAP))
    top, out = 0, []
    while top + high < height:
        out.append((top, top + high))
        top += step
    return out + [(top, height)]


def _observations(img, language: str) -> list[tuple]:
    """The reader's findings: (candidates, corner function in pixels of img, box, top and height of the piece)."""
    import Vision
    from Foundation import NSData
    w, h = img.size
    found: list[tuple] = []
    for top, bottom in pieces(w, h):
        buf = io.BytesIO()
        img.crop((0, top, w, bottom)).save(buf, "PNG", compress_level=1)
        raw = buf.getvalue()
        req = _request()
        req.setRecognitionLanguages_([language])
        handler = Vision.VNImageRequestHandler.alloc().initWithData_options_(
            NSData.dataWithBytes_length_(raw, len(raw)), None)
        ok, err = handler.performRequests_error_([req], None)
        if not ok:
            raise CannotJudge(f"the text reader failed: {err}")

        def at(p, top=top, high=bottom - top):
            return p.x * w, top + (1 - p.y) * high

        for obs in req.results() or []:
            r = obs.boundingBox()
            x, y1 = at(r.origin)
            box = (x, y1 - r.size.height * (bottom - top), x + r.size.width * w, y1)
            # a line cut by the edge of this piece stands whole in its neighbour
            if (top and box[1] < top + 2) or (bottom < h and box[3] > bottom - 2):
                continue
            mx, my = (box[0] + box[2]) / 2, (box[1] + box[3]) / 2
            if any(b[0] <= mx <= b[2] and b[1] <= my <= b[3] and t != top for _, _, b, t, _ in found):
                continue  # the piece above has read it already
            found.append((obs, at, box, top, bottom - top))
    return found


def _read(img, language: str) -> tuple[list[tuple], int]:
    """([(text, box in pixels, line number, tilted height or None)], places it was not sure of)"""
    from PIL import Image
    k = max(1, WIDTH * 3 / img.width)  # small letters are read better when enlarged
    big = img if k == 1 else img.resize((round(img.width * k), round(img.height * k)), Image.LANCZOS)
    words, unsure = [], 0
    for n, (obs, at, _, _, high) in enumerate(_observations(big, language)):
        cand = obs.topCandidates_(1)[0]
        if cand.confidence() < MIN_CONFIDENCE:
            unsure += 1
            continue
        (ax, ay), (bx, by), (cx, cy) = at(obs.topLeft()), at(obs.topRight()), at(obs.bottomLeft())
        tilted = None
        if abs(by - ay) > 0.1 * max(1e-6, abs(bx - ax)):
            tilted = math.hypot(ax - cx, ay - cy) / k
        for m in re.finditer(r"\S+", cand.string()):
            if not re.search(r"\w", m[0]):
                continue
            part, _ = cand.boundingBoxForRange_error_((m.start(), len(m[0])), None)
            if part is None:
                continue
            r = part.boundingBox()
            x, y1 = at(r.origin)
            box = (x, y1 - r.size.height * high, x + r.size.width * big.width, y1)
            words.append((m[0], tuple(v / k for v in box), n, tilted))
    return words, unsure


# ---------- measuring ----------

def _luminance(rgb) -> float:
    import numpy as np
    c = np.asarray(rgb, float) / 255
    c = np.where(c <= 0.04045, c / 12.92, ((c + 0.055) / 1.055) ** 2.4)
    return float(c @ (0.2126, 0.7152, 0.0722))


def contrast(a, b) -> float:
    """The contrast of two colours (r, g, b), as WCAG 2 defines it: 1 for the same colour, 21 for black on white."""
    hi, lo = sorted((_luminance(a), _luminance(b)), reverse=True)
    return (hi + 0.05) / (lo + 0.05)


@functools.cache
def _face():
    from PIL import ImageFont
    return ImageFont.truetype("/System/Library/Fonts/Helvetica.ttc", 400)


@functools.lru_cache(4096)
def _letter_extent(text: str) -> float:
    """How much of the letter size the ink of this word covers, top to bottom.

    "won" is about half as high as "Way" in the same size, so the word is drawn once in Helvetica and its
    ink measured. Faces with small letters (Courier) come out smaller than their nominal size, and to the
    eye they are."""
    _, top, _, bottom = _face().getbbox(text)
    return (bottom - top) / _face().size


def _measure(px, box) -> tuple[float, float] | None:
    """(ink height in pixels, contrast) of the word in this box, or None."""
    import numpy as np
    x0, y0, x1, y1 = box
    pad = (y1 - y0) * 0.06
    x0, x1 = max(0, int(x0)), min(px.shape[1], int(np.ceil(x1)))
    y0, y1 = max(0, int(y0 - pad)), min(px.shape[0], int(np.ceil(y1 + pad)))
    crop = px[y0:y1, x0:x1].astype(float)
    if crop.shape[0] < 3 or crop.shape[1] < 2:
        return None
    flat = crop.reshape(-1, 3)
    # ground: the most common colour (in steps of 16, then the mean of that step)
    step = (flat // 16).astype(int) @ (256, 16, 1)
    ground = flat[step == np.bincount(step).argmax()].mean(0)
    # ink: the colour of the pixels that differ most from it
    away = np.linalg.norm(flat - ground, axis=1)
    if away.max() < 6:
        return None
    ink = np.median(flat[away >= np.percentile(away, 97)], axis=0)
    # JPEG makes edges too strong, so take the middle of everything that is ink
    line = ink - ground
    ink = np.median(flat[(flat - ground) @ line / (line @ line) >= 0.8], axis=0)
    # how far each row goes from ground (0) to ink (1); an edge lies at one half
    line = ink - ground
    rows = np.clip((crop - ground) @ line / (line @ line), 0, 1).max(1)
    on = np.flatnonzero(rows >= 0.5)
    if not len(on):
        return None
    first, last = on[0], on[-1]
    height = last - first - 1.0
    height += min(1.0, rows[first]) + min(1.0, rows[last])
    height += rows[first - 1] if first else 0
    height += rows[last + 1] if last + 1 < len(rows) else 0
    return height, contrast(ink, ground)


def _words_of(img, width: int, language: str) -> tuple[list[Word], int]:
    """(the words, the number of places the reader was not sure of)"""
    import numpy as np
    px = np.asarray(img)
    scale = width / img.width
    out = []
    read, unsure = _read(img, language)
    for text, box, line, tilted in read:
        m = _measure(px, box)
        if m is None:
            continue
        # a tilted box is not level with its letters, so its own short side is used
        size = tilted * 0.8 if tilted else m[0] / _letter_extent(text)
        out.append(Word(text, float(size * scale), m[1], line))
    # words of one line that are nearly equal have one size: their middle one
    by_line: dict[int, list[float]] = {}
    for w in out:
        by_line.setdefault(w.line, []).append(w.size)
    for w in out:
        w.size = statistics.median(s for s in by_line[w.line] if abs(s - w.size) <= 0.12 * w.size)
    return out, unsure


# ---------- judging ----------

def judge(words: list[Word], px: float = 1.0, min_size: float = MIN_SIZE, min_contrast: float = MIN_CONTRAST) -> dict:
    """The verdict over the words of one picture. `px` is one shown dot in the units of its file.

    One sign alone that is only pale does not refuse a picture in which nothing else is wrong, because the
    head of a drawn arrow is often read as a letter. It is still listed."""
    groups: list = []   # neighbours with the same fault are named together
    for w in words:
        faults = w.faults(min_size, min_contrast)
        if not faults:
            groups.append(None)
        elif groups and groups[-1] and groups[-1][0] == (w.line, faults):
            groups[-1][1].append(w)
        else:
            groups.append(((w.line, faults), [w]))
    bad = []
    for (_, faults), ws in filter(None, groups):
        size = min(w.size for w in ws)
        one = {"text": " ".join(w.text for w in ws), "faults": faults, "size": round(size, 1),
               "contrast": round(min(w.contrast for w in ws), 2)}
        if "small" in faults:  # rounded up, so that one repair is enough
            one |= {"needs": min_size, "px": round(size * px, 1), "needs_px": math.ceil(min_size * px),
                    "times": math.ceil(min_size / size * 100) / 100}
        if "pale" in faults:
            one["needs_contrast"] = min_contrast
        bad.append(one)
    n = sum(bool(w.faults(min_size, min_contrast)) for w in words)
    only_a_sign = len(bad) == 1 and len(bad[0]["text"]) == 1 and bad[0]["faults"] == ["pale"]
    read = f"{len(words)} word{'s' if len(words) != 1 else ''} read"
    why = (f"{read}, and one sign that is only pale was let through" if only_a_sign else
           f"{read}, {n} of them cannot be read" if bad else f"{read}, all can be read")
    return {"verdict": "refused" if bad and not only_a_sign else "ok", "words": bad, "total": len(words), "bad": n,
            "smallest": round(min(w.size for w in words), 1), "palest": round(min(w.contrast for w in words), 2),
            "why": why}


def check(path: str | Path, kind: str, width: int = WIDTH, min_size: float = MIN_SIZE,
          min_contrast: float = MIN_CONTRAST, language: str = "en", ground: str = GROUND) -> dict:
    """{"file", "kind", "verdict": ok | refused | not judged | unknown, "why", "total", "words"}

    `total` is how many words were read and `words` holds the ones with a fault."""
    if kind not in KINDS:
        raise ValueError(f"kind is one of {', '.join(KINDS)}, not {kind!r}")
    out = {"file": str(path), "kind": kind, "words": [], "total": 0}
    if kind != "made":
        return out | {"verdict": "not judged", "why": NOT_JUDGED[kind]}
    try:
        import objc
        with objc.autorelease_pool():   # what macOS holds for one picture is let go before the next
            tag = _reader_language(language)
            img = _open(Path(path), ground, width)
            words, unsure = _words_of(img, width, tag)
            px = _own_width(Path(path), img) / width
    except ImportError as e:
        return out | {"verdict": "unknown", "why": f"{NEEDS} ({e})"}
    except CannotJudge as e:
        return out | {"verdict": "unknown", "why": str(e)}
    except Exception as e:  # noqa: BLE001 - any other fault is no verdict either
        return out | {"verdict": "unknown", "why": f"the check failed: {type(e).__name__}: {e}"}
    out["unsure"] = unsure
    if not words:
        return out | {"verdict": "unknown",
                      "why": f"0 words read, and {unsure} places looked like words but could not be read"}
    return out | judge(words, px, min_size, min_contrast)


def check_all(pictures: list, limit_s: float | None = None, **more) -> list[dict]:
    """The answer of check() for each (path, kind) in `pictures`, in order, each with the `seconds` it took.

    A picture whose turn comes after `limit_s` seconds is not begun, and its answer is "unknown". One that
    has begun is finished, so a caller that needs a hard limit runs this in a process it can end."""
    began, out = time.monotonic(), []
    for path, kind in pictures:
        start = time.monotonic()
        if limit_s is not None and start - began >= limit_s:
            out.append({"file": str(path), "kind": kind, "words": [], "total": 0, "verdict": "unknown", "seconds": 0.0,
                        "why": f"its turn did not come within {limit_s:g} seconds"})
            continue
        out.append(check(path, kind, **more) | {"seconds": round(time.monotonic() - start, 2)})
    return out


def said(answer: dict) -> list[str]:
    """A sentence for each fault in an answer: the words, their size, the size they need and the way on."""
    out = []
    for w in answer["words"]:
        what = []
        if "small" in w["faults"]:
            what.append(f"is {w['size']:g} dots high on a phone and needs {w['needs']:g}, so draw it at {w['needs_px']} "
                        f"instead of {w['px']:.0f} (pixels of this file), {w['times']:g} times as large")
        if "pale" in w["faults"]:
            what.append(f"has a contrast of {w['contrast']:g} with the colour behind it and needs {w['needs_contrast']:g}, "
                        "so make the letters lighter or darker")
        out.append(f'"{w["text"]}" {" and ".join(what)}')
    return out
