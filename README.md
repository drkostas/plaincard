![plaincard](images/plaincard.png)

# plaincard

plaincard draws plain, consistent images for software projects from a few lines of spec. It makes
project cards (for a portfolio page or a repository's social preview), header banners and diagrams
for READMEs, and small square icons. Every image has the same dark background, the project name in a
monospace face, one line in plain words, and a small flat drawing of what the project does, with one
accent colour.

I made it because I wanted images for my own repositories that did not look like generic stock art
and that still matched each other. It is also a Claude Code plugin, so an agent working in any of my
projects can make an image in the same style.

| | |
|---|---|
| ![claude-ops](images/claude-ops.png) | ![sqlgate](images/sqlgate.png) |
| ![claude-human](images/claude-human.png) | ![couchctl](images/couchctl.png) |

## Install

```bash
pip install plaincard            # the command and the Python API
pip install 'plaincard[mcp]'     # also the MCP server
pip install 'plaincard[compare]' # also the compare command (Pillow and numpy)
pip install 'plaincard[check]'   # also the check command (macOS)
```

PNG export uses a local Chrome or Chromium (set `PLAINCARD_CHROME` to choose one). Without a
browser, plaincard still writes the SVG.

## Use

Write a spec, for example `.plaincard/sqlgate.yaml`.

```yaml
kind: card                  # card 1280x640, banner 1600x400, diagram 1200x480, icon 512x512
name: sqlgate
line: "Serve a database you host yourself to serverless apps over HTTPS."
accent: green               # clay, blue, amber, green, violet, teal, rose, sky, or #rrggbb
footer: github.com/drkostas/sqlgate
diagram:                    # parts from left to right, joined by edges
  - cloud
  - arrow: https            # arrow, dots or line, with an optional label
  - gate
  - line
  - db
```

Then render it.

```bash
plaincard render .plaincard/sqlgate.yaml -o images   # images/sqlgate.svg and images/sqlgate.png
plaincard parts                                      # every part, edge, accent and kind
plaincard example banner                             # a starting spec for a kind
```

The PNG is twice the canvas size, so it stays sharp on high density screens. The SVG is the source
and can be used directly where SVG is allowed.

It can also be called from Python.

```python
from plaincard import render_file, render_spec
render_file(".plaincard/sqlgate.yaml", "images")
render_spec({"kind": "icon", "diagram": ["db"]}, "images", "db")
```

## Show what changed

`plaincard compare` puts a before and an after into one picture and marks what changed in both, with
the same colour.

```bash
plaincard compare before.png after.png -o change.png     # two screenshots of a page
plaincard compare before.md after.md -o change.png       # two texts, with the changed words marked
plaincard compare --text "Pay now" "Pay later" -o change.png
```

![A shop page before and after, with the new notice, the new price and the new button marked](images/compare.png)

- The pictures are lined up by their content. When a new line pushes the rest of a page down, only the
  new line is marked, and a dashed line in the other half shows where it goes. A word that moved to
  the next line is not a change either.
- The result is narrow and shows only the parts around a change, so that one changed word can be read
  on a phone. `--whole` keeps everything.
- Two pictures of different widths are refused, because their text wraps differently. `--fit` scales
  the wider one down and says which one it was. Different heights are fine.
- When nothing changed, the command says so, writes no picture and exits with 1.
- `--accent` sets the colour of the marks and `--labels` the words over the two halves.

It compares pixels and does not read the text. In very small type, a change of two letters that look
almost the same (rn and m) can be missed, and a photo or a page over a gradient gets coarser marks. For a page,
take both screenshots at the same width and from the top.

A program that draws the comparison itself, for example as a web page, can ask for the changes of a long markdown
text. Each passage has the headings it stands under and both sides in pieces, and each piece says whether it changed.

```python
from plaincard import diff

for passage in diff.passages(old_text, new_text):
    print(passage.heading, passage.before, passage.after)
```

## Can its words be read on a phone?

A drawing that looks good on a large screen is often shown 358 dots wide on a phone, and its small lines
are lost. `plaincard check` reads the words in a picture and says which ones are too small or too pale, and
the size they need.

```bash
plaincard check --kind made chart.png
```

```
refused: chart.png (9 words read, 4 of them cannot be read)
  "measured in one week" is 9.9 dots high on a phone and needs 12, so draw it at 27 instead of 22 (pixels of this file), 1.22 times as large
```

- Letters need a size of 12 dots at the shown width (`--width`, 358 if not given) and a contrast of 4.5 with
  the colour directly behind them, the limit of WCAG 2 level AA for ordinary text.
- `--kind` has to be given. Only a picture that was `made` for the reader is judged. One that the reader
  `sent`, a `screenshot` and a `photo` are never refused.
- The exit code is 1 when a picture is refused, and 2 when one is unknown and none is refused. Unknown is
  the answer for everything that could not be checked, and never means that the picture is fine.
- One sign alone that is only pale is listed and does not refuse the picture, because the head of a drawn
  arrow is often read as a letter.
- It runs on macOS only, with the system's own text reader, and nothing leaves the machine. It reads English
  unless `--language` names another language. Greek is one that the reader does not know. A picture with Greek
  needs `--language el`, which answers unknown, and without it the Greek words can be missed. The answer says
  how many words were read.
- An SVG that macOS draws differently from a browser is unknown. Check the PNG instead.

From Python, `readable.check(path, "made")` gives the answer as a dict, and `readable.said(answer)` the
sentences.

## Parts

pane, panes (a grid with one highlighted), terminal, phone (`model: ios` or `android`, or
`shows: lock` or `check`), laptop, tv (app tiles, one crossed out, one highlighted), remote, cloud,
db, gate, server, doc, folder, lock, check, user, globe, chart, heart, note (music), watch, cube, and box
(a labelled box for anything else).
Each part is quiet unless the spec marks it `accent: true`. A gate, lock, check and remote are lit by
default. Any part can take a `label`.

## Rules it keeps

The text owns the top of the canvas and the drawing is fitted into the space below it, so text and
drawing never overlap. An edge grows to hold its label. A name, footer, caption or part label that
does not fit, two part labels that would meet, a line longer than about two lines, an unknown part or
option, two edges in a row, and YAML it cannot read are all refused with a message that says what to
change. Colours, fonts and line weights live in one file (`style.py`), so every image can be
restyled together by rendering the specs again.

## Claude Code

The repository is a Claude Code plugin. It adds a `plaincard` skill (when to make an image and how
to write a good spec), a `/plaincard` command, and an MCP server with `render_image`, `list_parts`,
`example`, `compare_images` and `check_image`.

```bash
claude plugin install /path/to/plaincard   # or add it from a marketplace that lists it
```

The MCP server needs `pip install 'plaincard[mcp]'` so that `plaincard-mcp` is on the path.

## License

MIT
