"""plaincard command line.

    plaincard render SPEC [SPEC ...] [-o DIR] [--no-png]
    plaincard parts            the parts and edges a diagram can use
    plaincard example [KIND]   a starting spec to copy
    plaincard compare BEFORE AFTER -o OUT.png   both in one picture, with what changed marked
    plaincard check --kind made PICTURE [PICTURE ...]   whether its words can be read on a phone
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from plaincard import __version__, compare, parts, readable, render_file, style
from plaincard.spec import SpecError

EXAMPLES = {
    "card": """kind: card
name: sqlgate
line: Serve a database you host yourself to serverless apps over HTTPS, in the shape the Neon driver speaks.
accent: green
footer: github.com/drkostas/sqlgate
diagram:
  - cloud
  - arrow: https
  - gate: {accent: true}
  - line
  - db
""",
    "banner": """kind: banner
name: claude-ops
line: Tools for running many Claude Code chats on one machine.
accent: clay
diagram:
  - panes: {rows: 2, cols: 3, highlight: [0, 1]}
""",
    "diagram": """kind: diagram
caption: A message reaches a chat that is already running
accent: clay
diagram:
  - user: {label: you}
  - arrow: inject
  - terminal: {accent: true, label: chat}
""",
    "icon": """kind: icon
accent: violet
diagram:
  - phone: {accent: true, model: android}
""",
}


PICTURES = (".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp")


def _compare(a) -> int:
    more = {"accent": a.accent, "labels": tuple(a.labels), "whole": a.whole}
    try:
        are_pictures = [not a.text and Path(p).suffix.lower() in PICTURES for p in (a.before, a.after)]
        if all(are_pictures):
            done = compare.pictures(a.before, a.after, a.out, fit=a.fit, **more)
        elif any(are_pictures):
            raise ValueError("one side is a picture and the other is not")
        else:
            sides = [p if a.text else Path(p).read_text() for p in (a.before, a.after)]
            done = compare.texts(*sides, a.out, **more)
    except (ValueError, RuntimeError, OSError) as err:
        print(f"plaincard: {err}", file=sys.stderr)
        return 1
    for note in done.notes:
        print(f"note: {note}")
    print(f"{done.path} ({done.changes} change{'s' if done.changes != 1 else ''} marked)")
    return 0


def _check(a) -> int:
    """0: nothing refused. 1: at least one refused. 2: at least one unknown and none refused."""
    answers = readable.check_all([(f, a.kind) for f in a.pictures], width=a.width, language=a.language, ground=a.ground)
    if a.json:
        print(json.dumps(answers, ensure_ascii=False, indent=1))
    else:
        for r in answers:
            print(f"{r['verdict']}: {r['file']} ({r['why']})")
            for line in readable.said(r):
                print(f"  {line}")
    verdicts = {r["verdict"] for r in answers}
    return 1 if "refused" in verdicts else 2 if "unknown" in verdicts else 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="plaincard", description=__doc__.splitlines()[0])
    ap.add_argument("--version", action="version", version=f"plaincard {__version__}")
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("render", help="render specs to SVG and PNG")
    r.add_argument("specs", nargs="+")
    r.add_argument("-o", "--out", help="output folder (default: next to each spec)")
    r.add_argument("--no-png", action="store_true", help="write only the SVG")
    sub.add_parser("parts", help="list the parts, edges, accents and kinds")
    e = sub.add_parser("example", help="print a starting spec")
    e.add_argument("kind", nargs="?", default="card", choices=list(EXAMPLES))
    c = sub.add_parser("compare", help="put a before and an after into one picture and mark what changed",
                       description="Two pictures of the same page, or two text files. With --text the two "
                                   "arguments are the texts themselves.")
    c.add_argument("before")
    c.add_argument("after")
    c.add_argument("-o", "--out", required=True, help="the PNG to write")
    c.add_argument("--text", action="store_true", help="BEFORE and AFTER are texts, not files")
    c.add_argument("--fit", action="store_true", help="scale the wider picture down when the widths differ")
    c.add_argument("--whole", action="store_true", help="show everything, not only the parts around a change")
    c.add_argument("--accent", default="amber", help="the colour of the marks (default: amber)")
    c.add_argument("--labels", nargs=2, default=("Before", "After"), metavar=("BEFORE", "AFTER"),
                   help="the words above the two halves")
    k = sub.add_parser("check", help="say whether the words in a picture can be read on a phone",
                       formatter_class=argparse.RawDescriptionHelpFormatter,
                       description="Whether the words in a picture can be read on a phone.\n\n"
                                   "Exit 0: nothing refused. 1: at least one refused. 2: at least one unknown, none refused.")
    k.add_argument("pictures", nargs="+")
    k.add_argument("--kind", required=True, choices=readable.KINDS,
                   help="made (drawn for the reader, the only kind that is judged), sent (by the reader), screenshot or photo")
    k.add_argument("--language", default="en", help="the language of the words, such as de. It has to be named when it is not "
                                                    "English, and one the reader does not know, such as Greek (el), is unknown")
    k.add_argument("--width", type=int, default=readable.WIDTH, help=f"dots the picture is shown wide (default: {readable.WIDTH})")
    k.add_argument("--ground", default=readable.GROUND, help="the page's colour behind a transparent picture")
    k.add_argument("--json", action="store_true")
    a = ap.parse_args(argv)

    if a.cmd == "parts":
        print("parts:")
        for name, doc in parts.describe():
            print(f"  {name:<9} {doc}")
        print("edges:   " + ", ".join(parts.EDGES) + "   (e.g. `- arrow: https`)")
        print("accents: " + ", ".join(style.ACCENTS) + ", or #rrggbb")
        print("kinds:   " + ", ".join(f"{k} {w}x{h}" for k, (w, h) in style.KINDS.items()))
        return 0
    if a.cmd == "example":
        print(EXAMPLES[a.kind], end="")
        return 0
    if a.cmd == "compare":
        return _compare(a)
    if a.cmd == "check":
        return _check(a)
    rc = 0
    for path in a.specs:
        try:
            for f in render_file(path, a.out, png=not a.no_png):
                print(f)
        except (SpecError, RuntimeError, OSError) as err:
            print(f"plaincard: {err}", file=sys.stderr)
            rc = 1
    return rc


if __name__ == "__main__":
    sys.exit(main())
