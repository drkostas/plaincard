"""plaincard as an MCP server: render an image from a spec, list the parts, show an example,
compare a before with an after, and check that the words in a picture can be read on a phone.

    plaincard-mcp            (stdio; needs `pip install 'plaincard[mcp]'`)
"""
from __future__ import annotations

import json
import sys
from pathlib import Path


def build():
    from mcp.server.fastmcp import FastMCP  # noqa: PLC0415 - optional dependency

    from plaincard import cli, compare, parts, readable, render_spec, style  # noqa: PLC0415
    from plaincard.spec import SpecError  # noqa: PLC0415

    mcp = FastMCP("plaincard")

    @mcp.tool()
    def render_image(spec: str, out_dir: str, name: str, png: bool = True) -> str:
        """Render a plaincard image. `spec` is the spec as YAML or JSON text (kind, name, line,
        accent, footer, caption, diagram); `out_dir` is the folder to write into, usually the
        project's images folder; `name` is the file name without extension. Writes NAME.svg and,
        unless png is false, NAME.png at twice the size. Returns the paths, or the reason it cannot.
        Open the PNG and look at it before using it."""
        try:
            data = json.loads(spec) if spec.lstrip().startswith("{") else __import__("yaml").safe_load(spec)
            files = render_spec(data, Path(out_dir).expanduser(), name, png=png)
            return json.dumps({"ok": True, "files": [str(f) for f in files]})
        except (SpecError, RuntimeError, ValueError, OSError) as e:
            return json.dumps({"ok": False, "reason": str(e)})

    @mcp.tool()
    def list_parts() -> str:
        """The parts and edges a diagram can use, the accents and the kinds with their sizes."""
        return json.dumps({"parts": dict(parts.describe()), "edges": list(parts.EDGES),
                           "accents": style.ACCENTS, "kinds": style.KINDS})

    @mcp.tool()
    def example(kind: str = "card") -> str:
        """A starting spec for a kind: card, banner, diagram or icon."""
        return cli.EXAMPLES.get(kind, cli.EXAMPLES["card"])

    @mcp.tool()
    def compare_images(before: str, after: str, out: str, text: bool = False, fit: bool = False,
                       whole: bool = False, accent: str = "amber") -> str:
        """Put a before and an after into one PNG and mark what changed in both, for a person to look
        at. `before` and `after` are the paths of two pictures of the same page at the same width, or
        two texts when `text` is true. `out` is the PNG to write. `fit` scales the wider picture down
        when the widths differ, and `whole` shows everything instead of the parts around a change.
        Returns the path, the number of changes and any notes, or the reason it cannot. Open the PNG
        and look at it before using it."""
        try:
            target = Path(out).expanduser()
            if text:
                done = compare.texts(before, after, target, accent=accent, whole=whole)
            else:
                done = compare.pictures(Path(before).expanduser(), Path(after).expanduser(), target,
                                        accent=accent, fit=fit, whole=whole)
            return json.dumps({"ok": True, "file": str(done.path), "changes": done.changes, "notes": done.notes})
        except (RuntimeError, ValueError, OSError) as e:
            return json.dumps({"ok": False, "reason": str(e)})

    @mcp.tool()
    def check_image(path: str, kind: str, language: str = "en") -> str:
        """Say whether the words in a picture can be read on a phone. `kind` is made (drawn for the reader, the
        only kind that is judged), sent (by the reader), screenshot or photo. The verdict is ok, refused, not
        judged or unknown, `said` names each word that is too small or too pale and the size it needs, and
        `total` is how many words were read. A picture with Greek needs the language named (`language` "el"),
        and is then unknown, because the reader does not know Greek. Without it Greek words can be missed."""
        try:
            answer = readable.check(Path(path).expanduser(), kind, language=language)
            return json.dumps({"ok": True, **answer, "said": readable.said(answer)}, ensure_ascii=False)
        except ValueError as e:
            return json.dumps({"ok": False, "reason": str(e)})

    return mcp


def main() -> int:
    build().run()
    return 0


if __name__ == "__main__":
    sys.exit(main())
