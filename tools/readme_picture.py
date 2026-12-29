"""Draw ``doc/gui.png``, the picture in the README: the example bursts and the plot controls.

    python tools/readme_picture.py

Twice the size of the window, as on a sharp screen, in the theme emtk starts in.
"""

from __future__ import annotations

import os
import pathlib

from ndxplorer.app import capture, theme

REPO = pathlib.Path(__file__).resolve().parents[1]
SIZE = (1200, 760)


class Sharp(capture.Replay):
    """A replay whose last picture is drawn at twice the size, with no folder of this computer in it."""

    def dataset(self, ref: str) -> str:
        return os.path.relpath(super().dataset(ref), REPO)

    def sharp(self):
        from emtk.pil_painter import PilPainter
        from emtk.scaled_painter import ScaledPainter

        w, h = self.size
        canvas = PilPainter(w * 2, h * 2, background=theme.window_colour())
        self.app.draw(ScaledPainter(canvas, 2.0), 0.0, 0.0, float(w), float(h))
        return canvas.frame


def main() -> None:
    os.chdir(REPO)
    catalogue = capture.load_catalogue()
    scenario = next(s for s in catalogue["scenarios"] if s["id"] == "open_mfd_folder")
    with capture.scratch_home():
        replay = Sharp(scenario, catalogue, SIZE)
        try:
            replay.run()
            for _ in range(3):
                picture = replay.sharp()
        finally:
            replay.app.close()
    picture.convert("RGB").save(REPO / "doc" / "gui.png", optimize=True)


if __name__ == "__main__":
    main()
