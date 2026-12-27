from __future__ import annotations

import pytest
from PIL import Image, ImageDraw, ImageFont

from plaincard import cli, compare, diff, export

LINES = ["Seeds for the spring", "A box holds twelve small bags", "Each bag says when to sow it",
         "Keep the bags dry and dark", "We send every order in two days", "Bulbs follow in the autumn"]


def page(lines, size=(800, 600), shift=0, extra=None):
    im = Image.new("RGB", size, "white")
    d = ImageDraw.Draw(im)
    font = ImageFont.load_default(20)
    for n, line in enumerate(lines):
        d.text((40, 30 + shift + n * 44), line, fill="#222222", font=font)
    if extra:
        extra(d)
    return im


def changed(word, by, n=1):
    return [ln.replace(word, by) if k == n else ln for k, ln in enumerate(LINES)]


def width(b):
    return b[2] - b[0]


@pytest.fixture
def drawn(monkeypatch):
    """The SVG that would go to the browser, for tests that do not need one."""
    seen = []
    monkeypatch.setattr(export, "png", lambda svg, png, **_: seen.append(svg.read_text()) or png)
    return seen


def test_one_changed_word_is_one_small_mark_on_each_side():
    (c,) = diff.pictures(page(LINES), page(changed("twelve", "fifteen")))
    assert 40 < width(c.before) < 90 and 40 < width(c.after) < 90
    assert 70 <= c.before[1] <= 90 and c.before[1] == pytest.approx(c.after[1], abs=6)


def test_one_changed_digit_is_found():
    a, b = page(["Costs 24.50 a box"]), page(["Costs 24.60 a box"])
    (c,) = diff.pictures(a, b)
    assert c.before and c.after


@pytest.mark.parametrize("before, after", [("hill", "hiil"), ("24.50", "24.60"), ("cat", "eat"), ("8", "3")])
def test_one_letter_in_small_type_is_a_change(before, after):
    def small(text):
        return lambda d: d.text((40, 400), text, fill="#222222", font=ImageFont.load_default(14))
    assert diff.pictures(page([], extra=small(before)), page([], extra=small(after)))


def test_the_same_text_drawn_part_of_a_pixel_aside_is_not_a_change():
    def at(x):
        big = Image.new("RGB", (3200, 2400), "white")
        d = ImageDraw.Draw(big)
        for n, line in enumerate(LINES):
            d.text((160 + x, 120 + n * 176), line, fill="#222222", font=ImageFont.load_default(80))
        return big.resize((800, 600), Image.Resampling.BOX)
    assert at(0).tobytes() != at(2).tobytes()
    assert diff.pictures(at(0), at(2)) == []


def test_a_word_broken_at_its_hyphen_is_not_a_change():
    a = page(["one two three-four", "five six"])
    b = page(["one two three-", "four five six"])
    assert diff.pictures(a, b) == []


def test_a_page_that_moved_down_is_not_a_change():
    a, b = page(LINES), page(["New this year"] + LINES)
    (c,) = diff.pictures(a, b)
    assert c.before is None
    assert c.after[3] < 70, "only the new line is marked, not the lines under it"


def test_an_added_card_is_one_mark_and_the_before_shows_where_it_goes(tmp_path, drawn):
    page(LINES).save(tmp_path / "a.png")

    def card(d):
        d.rounded_rectangle((40, 22, 700, 150), 10, outline="#aaaaaa", width=2)
        d.text((60, 70), "New this year", fill="black", font=ImageFont.load_default(20))
    page(LINES, size=(800, 760), shift=150, extra=card).save(tmp_path / "b.png")
    done = compare.pictures(tmp_path / "a.png", tmp_path / "b.png", tmp_path / "c.png")
    assert done.changes == 1
    assert drawn[0].count("fill-opacity") == 1 and drawn[0].count('stroke-dasharray="7 5"') == 1


def test_a_removed_line_is_marked_in_the_before_only():
    (c,) = diff.pictures(page(LINES), page(LINES[:2] + LINES[3:]))
    assert c.after is None and 110 < c.before[1] < 140


def test_a_page_that_only_moved_has_no_change():
    assert diff.pictures(page(LINES), page(LINES, shift=33)) == []


def test_a_word_that_wraps_to_the_next_line_is_not_a_change():
    a = page(["one two three four", "five six seven"])
    b = page(["one thirteen three", "four five six seven"])
    (c,) = diff.pictures(a, b)
    assert width(c.after) > width(c.before)


def test_a_paragraph_under_a_changed_picture_is_still_read_as_one():
    def picture(colour):
        return lambda d: d.rectangle((40, 200, 300, 400), fill=colour)
    a = page(["one two three four", "five six seven"], extra=picture("#2563eb"))
    b = page(["one thirteen three", "four five six seven"], extra=picture("#16a34a"))
    assert len(diff.pictures(a, b)) == 2


def test_a_change_inside_one_of_two_columns_leaves_the_other_alone():
    def right(text):
        def draw(d):
            for n in range(6):
                d.text((500, 41 + n * 31), text if n == 3 else f"row {n}", fill="black",
                       font=ImageFont.load_default(18))
        return draw
    changes = diff.pictures(page(LINES, extra=right("open")), page(LINES, extra=right("closed")))
    assert changes and all(c.before[0] > 480 and c.after[0] > 480 for c in changes)


def test_a_change_inside_a_bordered_card_does_not_mark_the_card():
    def card(text):
        def draw(d):
            d.rounded_rectangle((40, 320, 500, 520), 10, outline="#aaaaaa", width=2)
            for n, t in enumerate(["Basil", text, "Sow in May"]):
                d.text((60, 345 + n * 50), t, fill="black", font=ImageFont.load_default(20))
        return draw
    (c,) = diff.pictures(page(LINES, extra=card("Costs four coins")), page(LINES, extra=card("Costs nine coins")))
    assert c.before[3] - c.before[1] < 40 and width(c.before) < 100


def test_a_button_of_another_colour_is_marked():
    def button(colour):
        return lambda d: d.rounded_rectangle((40, 400, 200, 450), 8, fill=colour)
    (c,) = diff.pictures(page(LINES, extra=button("#2563eb")), page(LINES, extra=button("#16a34a")))
    assert abs(width(c.before) - 160) < 4


def test_cells_that_only_moved_sideways_are_not_a_change():
    def row(*xs):
        def draw(d):
            for x, t in zip(xs, ["Basil", "four coins", "Sow in May"]):
                d.text((x, 400), t, fill="black", font=ImageFont.load_default(20))
        return draw
    assert diff.pictures(page(LINES, extra=row(40, 300, 500)), page(LINES, extra=row(40, 280, 470))) == []


def test_an_arrow_is_one_piece():
    def arrow(d):
        d.line((40, 420, 90, 420), fill="black", width=2)
        d.polygon([(90, 412), (104, 420), (90, 428)], fill="black")
    im = page([], extra=arrow)
    (c,) = diff.pictures(page([]), im)
    assert width(c.after) > 60


def test_a_slightly_paler_button_is_a_change():
    def button(colour):
        return lambda d: d.rectangle((40, 400, 200, 450), fill=colour)
    assert len(diff.pictures(page(LINES, extra=button("#2563eb")), page(LINES, extra=button("#4a7ff0")))) == 1


def test_two_other_pages_say_so(tmp_path, drawn):
    page([], extra=lambda d: d.rectangle((20, 20, 780, 500), fill="#2563eb")).save(tmp_path / "a.png")
    page([], extra=lambda d: d.rectangle((20, 20, 780, 500), fill="#16a34a")).save(tmp_path / "b.png")
    done = compare.pictures(tmp_path / "a.png", tmp_path / "b.png", tmp_path / "c.png")
    assert "same scroll position" in done.notes[-1]


def test_a_change_inside_a_photo_is_the_place_and_not_the_photo():
    np = pytest.importorskip("numpy")
    noise = np.random.default_rng(1).integers(0, 255, (400, 600, 3), dtype="uint8")
    other = noise.copy()
    other[100:140, 200:260] = 255 - other[100:140, 200:260] // 2
    changes = diff.pictures(Image.fromarray(noise), Image.fromarray(other))
    assert changes and all(190 <= c.after[0] and c.after[2] <= 270 for c in changes)


def test_different_widths_are_refused_and_fit_says_what_it_did(tmp_path, drawn):
    page(LINES).save(tmp_path / "a.png")
    page(changed("twelve", "fifteen")).resize((1600, 1200)).save(tmp_path / "b.png")
    sides = tmp_path / "a.png", tmp_path / "b.png", tmp_path / "c.png"
    with pytest.raises(ValueError, match="800x600 and the after is 1600x1200.*--fit"):
        compare.pictures(*sides)
    assert not drawn
    assert "the after was scaled down to a width of 800" in compare.pictures(*sides, fit=True).notes[0]


def test_different_heights_are_lined_up_and_said(tmp_path, drawn):
    page(LINES).save(tmp_path / "a.png")
    page(["New this year"] + LINES, size=(800, 700)).save(tmp_path / "b.png")
    done = compare.pictures(tmp_path / "a.png", tmp_path / "b.png", tmp_path / "c.png")
    assert "600 pixels high and the after is 700" in done.notes[0]
    assert drawn[0].count("fill-opacity") == 1


def test_both_halves_use_the_same_colour_and_a_mark_stays_thick_on_a_large_page(tmp_path, drawn):
    page(LINES, size=(2400, 1500)).save(tmp_path / "a.png")
    page(changed("twelve", "fifteen"), size=(2400, 1500)).save(tmp_path / "b.png")
    compare.pictures(tmp_path / "a.png", tmp_path / "b.png", tmp_path / "c.png", accent="teal")
    assert drawn[0].count('stroke="#73daca" stroke-width="2.5"') == 2


def test_changes_far_apart_become_strips_and_never_more_than_the_limit(tmp_path, drawn):
    lines = [f"line number {n}" for n in range(64)]
    for name, step in (("a", 0), ("b", 1)):
        page([ln + " new" * (step and n % 8 == 0) for n, ln in enumerate(lines)],
             size=(800, 2900)).save(tmp_path / f"{name}.png")
    compare.pictures(tmp_path / "a.png", tmp_path / "b.png", tmp_path / "c.png")
    assert 2 <= drawn[0].count(">Before<") <= compare.MOST
    assert drawn[0].count("fill-opacity") >= 8, "joining strips loses no mark"


def test_the_same_picture_twice_is_refused(tmp_path, capsys):
    page(LINES).save(tmp_path / "a.png")
    args = ["compare", str(tmp_path / "a.png"), str(tmp_path / "a.png"), "-o", str(tmp_path / "c.png")]
    assert cli.main(args) == 1
    assert "nothing to mark" in capsys.readouterr().err and not (tmp_path / "c.png").exists()


def test_texts_mark_the_changed_words_and_only_those():
    left, right = diff.texts("Pay the order now.", "Pay the order next week.")
    assert left == [("Pay the order ", False), ("now", True), (".", False)]
    assert right == [("Pay the order ", False), ("next week", True), (".", False)]


def test_texts_in_another_script_are_compared_by_word():
    left, right = diff.texts("Έλα αύριο το πρωί", "Έλα σήμερα το πρωί")
    assert [t for t, c in left if c] == ["αύριο"] and [t for t, c in right if c] == ["σήμερα"]


LONG = "# Guide\n\nWelcome to the\nguide.\n\n## Paying\n\nPay the order now.\n\n- by card\n- by bank\n\n## Sending\n\nWe send it by post.\n"


def _said(pieces):
    return "".join(t for t, _ in pieces), [t for t, changed in pieces if changed]


def test_passages_name_the_heading_and_mark_the_words():
    found = diff.passages(LONG, LONG.replace("order now", "order next week"))
    assert [p.heading for p in found] == ["Guide > Paying"]
    assert _said(found[0].before) == ("Pay the order now.", ["now"])
    assert _said(found[0].after) == ("Pay the order next week.", ["next week"])


def test_a_paragraph_whose_lines_break_elsewhere_is_no_change():
    assert diff.passages(LONG, LONG.replace("to the\nguide", "to\nthe guide")) == []


def test_an_item_that_moves_out_from_under_another_is_a_change():
    found = diff.passages("- Stop always.\n  - Not at night.\n", "- Stop always.\n- Not at night.\n")
    assert [(_said(p.before)[0], _said(p.after)[0]) for p in found] == [("  - Not at night.", "- Not at night.")]
    assert any(changed for _, changed in found[0].before + found[0].after)


def test_a_paragraph_that_becomes_code_is_a_change():
    found = diff.passages(LONG, LONG.replace("Pay the order now.", "    Pay the order now."))
    assert [(p.heading, _said(p.before)[0], _said(p.after)[0]) for p in found] == [
        ("Guide > Paying", "Pay the order now.", "    Pay the order now.")]
    assert any(changed for _, changed in found[0].before + found[0].after)


def test_an_indented_item_whose_lines_break_elsewhere_is_no_change():
    assert diff.passages("- one\n  - two and\n    three\n", "- one\n  - two\n    and three\n") == []


def test_an_added_and_a_removed_passage_stand_on_one_side_only():
    added = diff.passages(LONG, LONG.replace("- by bank\n", "- by bank\n- with a voucher from a friend\n"))
    assert [(p.heading, p.before, _said(p.after)[0]) for p in added] == [
        ("Guide > Paying", [], "- with a voucher from a friend")]
    gone = diff.passages(LONG, LONG.replace("We send it by post.\n", ""))
    assert [(p.heading, _said(p.before)[0], p.after) for p in gone] == [("Guide > Sending", "We send it by post.", [])]


def test_a_new_paragraph_beside_an_edited_one_does_not_hide_the_edit():
    after = LONG.replace("Pay the order now.", "Everything here is optional reading.\n\nPay the order today.")
    found = diff.passages(LONG, after)
    assert [(_said(p.before)[1], _said(p.after)[1]) for p in found] == [
        ([], ["Everything here is optional reading."]), (["now"], ["today"])]


def test_a_code_block_is_one_passage_and_keeps_its_lines():
    a = "Run this.\n\n```\n# not a heading\n\nmake build\n```\n"
    found = diff.passages(a, a.replace("make build", "make test"))
    assert [p.heading for p in found] == [""]
    assert _said(found[0].after) == ("```\n# not a heading\n\nmake test\n```", ["test"])


def test_the_two_sides_together_are_the_whole_of_what_changed():
    a, b = "\n\n".join(f"One {n} and two." for n in range(9)), "\n\n".join(f"One {n} or two." for n in range(4, 13))
    found = diff.passages(a, b)
    old = {_said(p.before)[0] for p in found if p.before}
    new = {_said(p.after)[0] for p in found if p.after}
    assert set(a.split("\n\n")) - set(b.split("\n\n")) <= old
    assert set(b.split("\n\n")) - set(a.split("\n\n")) <= new


def test_long_texts_leave_out_what_did_not_change(tmp_path, monkeypatch, drawn):
    monkeypatch.setattr(compare, "_shorten", lambda p: None)
    a = "\n".join(f"paragraph {n}" for n in range(30))
    compare.texts(a, a.replace("paragraph 20", "chapter 20"), tmp_path / "c.png")
    assert "19 more lines without a change" in drawn[0] and ">paragraph 5<" not in drawn[0]


def test_text_is_escaped(tmp_path, monkeypatch, drawn):
    monkeypatch.setattr(compare, "_shorten", lambda p: None)
    compare.texts("a <b> & c", "a <i> & c", tmp_path / "c.png")
    assert "&lt;" in drawn[0] and "<i>" not in drawn[0]


@pytest.mark.skipif(export.chrome() is None, reason="needs a Chrome or Chromium")
def test_a_text_comparison_is_drawn_without_empty_room(tmp_path):
    out = compare.texts("Pay now", "Pay later", tmp_path / "c.png").path
    with Image.open(out) as im:
        assert im.width == 2 * compare.STACKED and im.height < 700


def test_the_assistant_tool_compares_and_answers_a_refusal(tmp_path, drawn):
    pytest.importorskip("mcp")
    import asyncio
    import json

    from plaincard import mcp_server
    server = mcp_server.build()

    def call(**args):
        got = asyncio.run(server.call_tool("compare_images", args))
        blocks = got[0] if isinstance(got, tuple) else got
        return json.loads(blocks[0].text)
    page(LINES).save(tmp_path / "a.png")
    page(changed("twelve", "fifteen")).save(tmp_path / "b.png")
    paths = {"before": str(tmp_path / "a.png"), "out": str(tmp_path / "c.png")}
    assert call(after=str(tmp_path / "b.png"), **paths)["changes"] == 1
    assert "nothing to mark" in call(after=str(tmp_path / "a.png"), **paths)["reason"]


def test_without_pillow_it_says_what_to_install(tmp_path, monkeypatch, capsys):
    monkeypatch.setitem(__import__("sys").modules, "PIL", None)
    for args in (["--text", "a", "b"], [str(tmp_path / "a.png"), str(tmp_path / "b.png")]):
        assert cli.main(["compare", *args, "-o", str(tmp_path / "c.png")]) == 1
        assert "plaincard[compare]" in capsys.readouterr().err
