"""The window takes its colours from emtk's theme, also when it changes while the window is open."""

from __future__ import annotations

import pytest

pytest.importorskip("emtk.theme")

from emtk import style, theme

from ndxplorer.app import theme as colours


@pytest.fixture(autouse=True)
def _theme_back():
    before = theme.current_theme()
    yield
    theme.apply_theme(before)


@pytest.mark.parametrize("name", ["dark", "light", "classic_dark", "classic_light"])
def test_text_is_readable_on_the_window(name):
    theme.apply_theme(name)
    ground = colours.window_colour()
    assert ground[:3] == tuple(style.WINDOW_BG)[:3] and ground[3] == 255
    assert style.contrast_ratio(colours.text_colour()[:3], ground[:3]) >= 4.5


def test_the_frame_is_drawn_on_the_ground_of_the_theme():
    from ndxplorer.app.capture import Replay

    replay = Replay({"id": "x", "steps": []}, {}, size=(700, 500))
    seen = []
    for name in ("dark", "light"):
        theme.apply_theme(name)
        picture = replay.draw()
        seen.append(picture.convert("RGB").getpixel((3, 200)))
    assert sum(seen[0]) < 200 < 600 < sum(seen[1])
