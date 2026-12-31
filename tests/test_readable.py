from __future__ import annotations

import sys

import pytest
from PIL import Image, ImageDraw, ImageFont

from plaincard import cli, readable
from plaincard.readable import Word, check, judge, said

K = 4  # pictures are drawn at four times the shown size
FACE = "/System/Library/Fonts/Helvetica.ttc"

try:
    import Vision  # noqa: F401
    READS = sys.platform == "darwin"
except ImportError:
    READS = False
reads = pytest.mark.skipif(not READS, reason="the text reader is a part of macOS")


def raster(path, rows, ground=readable.GROUND, mode="RGB"):
    img = Image.new(mode, (readable.WIDTH * K, 60 * K * len(rows)), ground)
    d = ImageDraw.Draw(img)
    for i, (text, size, colour) in enumerate(rows):
        d.text((12 * K, (20 + 60 * i) * K), text, colour, ImageFont.truetype(FACE, size * K))
    img.save(path)
    return path


def svg(path, size, colour="#cccccc", extra=""):
    w = readable.WIDTH
    path.write_text(f'<svg xmlns="http://www.w3.org/2000/svg" width="{w}" height="60"><rect width="{w}" height="60" '
                    f'fill="{readable.GROUND}"/>{extra}<text x="12" y="35" font-family="Helvetica" font-size="{size}" '
                    f'fill="{colour}">Some words to read</text></svg>')
    return path


def arrow(path, colour, note=16):
    """Two lines of text and an arrow from one to the other, whose head is read as the letter V."""
    img = Image.new("RGB", (readable.WIDTH * K, 200 * K), readable.GROUND)
    d = ImageDraw.Draw(img)
    d.text((40 * K, 20 * K), "Apples arrive", "#dddddd", ImageFont.truetype(FACE, 16 * K))
    d.text((40 * K, 150 * K), "Pears leave", "#dddddd", ImageFont.truetype(FACE, note * K))
    x, y = 90 * K, 120 * K
    d.line([(x, y - 12 * K), (x, y)], colour, 6)
    d.line([(x - 8.4 * K, y - 12 * K), (x, y), (x + 8.4 * K, y - 12 * K)], colour, 6)
    img.save(path)
    return path


def gray_with(ratio):
    """The first gray whose contrast with the ground is at least this."""
    ground = tuple(int(readable.GROUND[i:i + 2], 16) for i in (1, 3, 5))
    return next((g, g, g) for g in range(256) if readable.contrast((g, g, g), ground) >= ratio)


# ---------- the verdict, on any system ----------

def test_contrast_is_the_one_of_wcag():
    assert readable.contrast((0, 0, 0), (255, 255, 255)) == pytest.approx(21)
    assert readable.contrast((9, 9, 9), (9, 9, 9)) == 1
    assert readable.contrast((0x76,) * 3, (255,) * 3) == pytest.approx(4.54, abs=0.01)


def test_one_pale_sign_alone_is_listed_and_not_refused():
    good, sign = Word("Apples", 16, 9, 0), Word("y", 16, 2, 1)
    a = judge([good, sign])
    assert a["verdict"] == "ok" and [w["text"] for w in a["words"]] == ["y"] and "let through" in a["why"]


@pytest.mark.parametrize("words", [
    [Word("y", 8, 2, 1)],                          # it is small as well
    [Word("y", 8, 9, 1)],                          # it is only small
    [Word("on", 16, 2, 1)],                        # it is a word
    [Word("y", 16, 2, 1), Word("tiny", 8, 9, 2)],  # something else is wrong
    [Word("y", 16, 2, 1), Word("v", 16, 2, 2)],    # there are two
])
def test_everything_near_it_is_still_refused(words):
    assert judge([Word("Apples", 16, 9, 0), *words])["verdict"] == "refused"


def test_the_sentence_names_the_words_the_size_and_the_way_on():
    a = judge([Word("measured", 9.8, 9, 0), Word("weekly", 9.8, 9, 0)], px=800 / 358)
    (line,) = said(a)
    assert '"measured weekly"' in line and "9.8 dots" in line and "needs 12" in line
    assert "draw it at 27 instead of 22" in line
    (pale,) = said(judge([Word("pale words", 16, 2.5, 0)]))
    assert "contrast of 2.5" in pale and "4.5" in pale


def test_the_answer_says_how_many_words_were_read():
    assert judge([Word("One", 16, 9, 0)])["why"].startswith("1 word read")
    a = judge([Word("One", 16, 9, 0), Word("two", 8, 9, 0)])
    assert a["total"] == 2 and a["why"] == "2 words read, 1 of them cannot be read"


def test_pieces_cover_the_picture_and_overlap():
    assert readable.pieces(1000, 1600) == [(0, 1600)]
    p = readable.pieces(1000, 9000)
    assert p[0][0] == 0 and p[-1][1] == 9000
    assert all(a[1] - b[0] == 150 for a, b in zip(p, p[1:]))


@pytest.mark.parametrize("kind", ["sent", "screenshot", "photo"])
def test_only_a_made_picture_is_judged(tmp_path, kind):
    assert check(tmp_path / "not-even-there.png", kind)["verdict"] == "not judged"


def test_the_caller_must_say_what_it_is(tmp_path):
    with pytest.raises(SystemExit):
        cli.main(["check", str(tmp_path / "a.png")])
    with pytest.raises(ValueError, match="painting"):
        check(tmp_path / "a.png", "painting")


def test_every_error_is_unknown_and_exit_2(tmp_path, capsys):
    (tmp_path / "a.png").write_bytes(b"not a picture")
    for path in (tmp_path / "a.png", tmp_path / "gone.png", tmp_path):
        assert check(path, "made")["verdict"] == "unknown"
        assert cli.main(["check", "--kind", "made", str(path)]) == 2
    assert "unknown" in capsys.readouterr().out


def test_a_missing_library_is_unknown_and_says_what_to_install(tmp_path, monkeypatch):
    monkeypatch.setitem(sys.modules, "objc", None)
    a = check(tmp_path / "a.png", "made")
    assert a["verdict"] == "unknown" and "plaincard[check]" in a["why"]


def test_a_picture_whose_turn_comes_too_late_is_unknown(monkeypatch):
    clock = iter([0.0, 0.0, 6.0, 6.0])
    monkeypatch.setattr(readable.time, "monotonic", lambda: next(clock))
    first, second = readable.check_all([("a.png", "photo"), ("b.png", "made")], limit_s=5)
    assert (first["verdict"], first["seconds"]) == ("not judged", 6.0)
    assert second["verdict"] == "unknown" and "5 seconds" in second["why"]


# ---------- the reading, on macOS ----------

@reads
@pytest.mark.parametrize("name", ["a.png", "a.jpg"])
@pytest.mark.parametrize("size,verdict", [(11, "refused"), (12, "ok")])
def test_size_near_the_limit(tmp_path, name, size, verdict):
    a = check(raster(tmp_path / name, [("Some words to read", size, "#cccccc")]), "made")
    assert a["verdict"] == verdict and a["total"] == 4, a
    assert not a["words"] or a["words"][0]["faults"] == ["small"]


@reads
@pytest.mark.parametrize("size,verdict", [(11, "refused"), (12, "ok")])
def test_size_near_the_limit_svg(tmp_path, size, verdict):
    assert check(svg(tmp_path / "a.svg", size), "made")["verdict"] == verdict


@reads
@pytest.mark.parametrize("name", ["a.png", "a.jpg"])
@pytest.mark.parametrize("ratio,verdict", [(4.3, "refused"), (4.7, "ok")])
def test_contrast_near_the_limit(tmp_path, name, ratio, verdict):
    a = check(raster(tmp_path / name, [("Some words to read", 18, gray_with(ratio))]), "made")
    assert a["verdict"] == verdict, a
    assert not a["words"] or a["words"][0]["faults"] == ["pale"]


@reads
def test_the_head_of_a_drawn_arrow_does_not_refuse(tmp_path):
    a = check(arrow(tmp_path / "a.png", "#555566"), "made")
    assert [w["text"] for w in a["words"]] == ["V"], "the head has to be read as a letter, or this proves nothing"
    assert a["verdict"] == "ok"
    b = check(arrow(tmp_path / "b.png", "#555566", note=9), "made")
    assert b["verdict"] == "refused" and "Pears leave" in [w["text"] for w in b["words"]]


@reads
def test_only_the_failing_words_are_named(tmp_path):
    a = check(raster(tmp_path / "a.png", [("Good heading", 18, "white"), ("tiny note", 8, "white")]), "made")
    assert [w["text"] for w in a["words"]] == ["tiny note"]


@reads
def test_contrast_is_with_the_colour_behind_the_word(tmp_path):
    light = raster(tmp_path / "a.png", [("Dark words on a light card", 16, "#222222")], ground="#eeeeee")
    pale = raster(tmp_path / "b.png", [("Pale words on a light card", 16, "#bbbbbb")], ground="#eeeeee")
    assert check(light, "made")["verdict"] == "ok"
    assert check(pale, "made")["verdict"] == "refused"


@reads
def test_a_transparent_picture_stands_on_the_colour_of_the_page(tmp_path):
    p = raster(tmp_path / "a.png", [("Dark words, no ground", 16, "#333333")], ground=(0, 0, 0, 0), mode="RGBA")
    assert check(p, "made")["verdict"] == "refused"
    assert check(p, "made", ground="#ffffff")["verdict"] == "ok"


@reads
@pytest.mark.parametrize("bad,good", [
    ("<foreignObject/>", "<g/>"),
    ('<rect width="100%" height="9"/>', '<rect width="100" height="9"/>'),
    ('<g fill="var(--x)"/>', '<g fill="#123"/>'),
    ("<style>rect.b{fill:red}</style>", "<style>.b{fill:red;opacity:.5}</style>"),
])
def test_svg_that_macos_draws_differently_is_not_judged(tmp_path, bad, good):
    a = check(svg(tmp_path / "a.svg", 16, extra=bad), "made")
    assert a["verdict"] == "unknown" and "the SVG has" in a["why"]
    assert check(svg(tmp_path / "b.svg", 16, extra=good), "made")["verdict"] == "ok"


@reads
@pytest.mark.parametrize("size,verdict", [(25, "refused"), (27, "ok")])
def test_a_drawing_800_wide(tmp_path, size, verdict):
    """25 is 12.2 dots at 390 wide and only 11.2 at 358, and 27 is 12.1 at 358."""
    img = Image.new("RGB", (1600, 160), readable.GROUND)
    ImageDraw.Draw(img).text((60, 50), "Some words to read", "#cccccc", ImageFont.truetype(FACE, size * 2))
    img.save(tmp_path / "a.png")
    a = check(tmp_path / "a.png", "made")
    assert a["verdict"] == verdict, a
    assert check(tmp_path / "a.png", "made", width=390)["verdict"] == "ok"
    if verdict == "refused":
        assert a["words"][0]["needs"] == 12 and a["words"][0]["needs_px"] == 54


@reads
@pytest.mark.parametrize("face", ["Helvetica.ttc", "Supplemental/Georgia.ttf", "Supplemental/Arial.ttf", "SFNS.ttf"])
def test_one_repair_with_the_named_size_is_enough(tmp_path, face):
    def draw(size):
        img = Image.new("RGB", (1432, 200), readable.GROUND)
        ImageDraw.Draw(img).text((40, 50), "Some words to read", "#cccccc",
                                 ImageFont.truetype("/System/Library/Fonts/" + face, size))
        img.save(tmp_path / "a.png")
        return check(tmp_path / "a.png", "made")
    first = draw(36)
    assert first["verdict"] == "refused"
    assert draw(36 * max(w["times"] for w in first["words"]))["verdict"] == "ok"


@reads
def test_the_pixels_of_an_svg_are_its_own_units(tmp_path):
    p = tmp_path / "a.svg"
    p.write_text('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 716 80"><rect width="716" height="80" fill="#111"/>'
                 '<text x="20" y="50" fill="#ccc" font-family="Helvetica" font-size="20">Some words to read</text></svg>')
    w = check(p, "made")["words"][0]
    assert w["needs_px"] == 24 and 19 < w["px"] < 21


@reads
def test_the_command_says_the_way_on_and_exits_1(tmp_path, capsys):
    p = raster(tmp_path / "a.png", [("tiny note", 8, "white")])
    assert cli.main(["check", "--kind", "made", str(tmp_path / "gone.png"), str(p)]) == 1
    out = capsys.readouterr().out
    assert '"tiny note" is' in out and "draw it at 48 instead of 3" in out and "2 words read" in out
    assert cli.main(["check", "--kind", "screenshot", str(p)]) == 0


def tall(path, height, size, lines=()):
    """1560 wide, one line of `size` dots at the very end and others where asked."""
    img = Image.new("RGB", (1560, height), readable.GROUND)
    d, k = ImageDraw.Draw(img), 1560 / readable.WIDTH
    d.text((60, 40), "The title at the top", "#cccccc", ImageFont.truetype(FACE, round(18 * k)))
    for y in (*lines, height - 120):
        d.text((60, y), "Some words to read", "#cccccc", ImageFont.truetype(FACE, round(size * k)))
    img.save(path)
    return path


@reads
@pytest.mark.parametrize("height", [5000, 9600])
@pytest.mark.parametrize("size,verdict", [(10, "refused"), (13, "ok")])
def test_a_tall_picture_is_read_to_its_end(tmp_path, height, size, verdict):
    a = check(tall(tmp_path / "a.png", height, size), "made")
    assert a["verdict"] == verdict and a["total"] == 9, a


@reads
def test_a_line_on_the_cut_between_two_pieces_is_read_once(tmp_path):
    first, second = readable.pieces(1560, 6500)[:2]
    for y in (first[1] - 20, second[0] - 20, (first[1] + second[0]) // 2):
        a = check(tall(tmp_path / "a.png", 6500, 10, [y]), "made")
        assert (a["total"], a["bad"]) == (13, 8), (y, a)


@reads
def test_greek_is_unknown_and_other_languages_are_judged(tmp_path):
    p = raster(tmp_path / "a.png", [("Some words to read", 16, "white")])
    a = check(p, "made", language="el")
    assert a["verdict"] == "unknown" and "Greek" in a["why"]
    assert cli.main(["check", "--kind", "made", "--language", "el", str(p)]) == 2
    assert check(p, "made", language="de")["verdict"] == "ok"


@reads
def test_no_words_is_unknown_with_the_number_of_unsure_places(tmp_path, monkeypatch):
    a = check(raster(tmp_path / "a.png", [("", 16, "white")]), "made")
    assert a["verdict"] == "unknown" and a["why"].startswith("0 words read, and 0 places")
    monkeypatch.setattr(readable, "MIN_CONFIDENCE", 1.1)  # now the reader is sure of nothing
    b = check(raster(tmp_path / "b.png", [("Some words to read", 16, "white")]), "made")
    assert b["verdict"] == "unknown" and "1 places" in b["why"]
