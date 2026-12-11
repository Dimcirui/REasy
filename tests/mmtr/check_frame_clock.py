"""local-mhws: check the MH Wilds frame clock and the Stage's effect-frame time.

    .venv\\Scripts\\python.exe -I -B tests\\mmtr\\check_frame_clock.py [--efx <path to an .efx.5571972> --out <dir>]

Without --efx it checks the catalog and how the lit drawer's clock follows an effect's frames. With --efx it also
draws frame 100 of the effect as the Stage does: from the start, after frame 130, and with no clock. The first two
must match; the third must differ where a material reads the engine time (AutoPanner, userGlobalParams[0].x).
"""
from __future__ import annotations

import argparse
import struct
import sys
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

failed: list[str] = []


def check(ok: bool, text: str) -> None:
    print(("ok   " if ok else "FAIL ") + text)
    if not ok:
        failed.append(text)


def as_float(word: int) -> float:
    return struct.unpack("<f", struct.pack("<I", word))[0]


def clock_checks() -> None:
    from file_handlers.mesh.lit_preview import LitDrawer
    from file_handlers.mmtr.frame_clock import frame_clock_catalog_for
    from file_handlers.mmtr.profiles import mmtr_profile_for_game
    profile = mmtr_profile_for_game("MHWilds")
    catalog = frame_clock_catalog_for(profile)
    check(catalog is not None, "MH Wilds has a frame clock catalog")
    if catalog is None:
        return
    drawer = SimpleNamespace(_clock=None, _clocked=None)
    tick = LitDrawer._ticked
    clock = tick(drawer, profile, 1 / 60, 99)
    words = clock.words(128)["EnvironmentInfo"]
    check(abs(as_float(words["userGlobalParams"][0]) - 100 * 1000 / 60) < 0.01,
          f"frame 99 stands at 100 frames: userGlobalParams[0].x {as_float(words['userGlobalParams'][0]):.2f} ms")
    check(words["timeMillisecond"] == (100 * 16,) and words["frameCount"] == (99,),
          f"timeMillisecond {words['timeMillisecond']}, frameCount {words['frameCount']}")
    held = clock.key()
    check(tick(drawer, profile, 1 / 60, 99) is clock and clock.key() == held, "the same frame keeps the same time")
    tick(drawer, profile, 1 / 60, 129)
    check(tick(drawer, profile, 1 / 60, 99) is clock and clock.key() == held,
          "back to an earlier frame: the same clock object, the same time")
    moving = tick(drawer, profile, 1 / 30, None)
    check(moving is clock and drawer._clocked is None and abs(as_float(clock.parameter_words(1)[0]) - 1000 / 30) < 0.01,
          "without a frame each draw steps the clock from its start")


def render_checks(efx: str, out: Path) -> None:
    import numpy as np
    from PySide6.QtGui import QImage
    import file_handlers.mesh.lit_preview as lit
    from tools.efx_mcp.session import Session

    def drawn(name: str, frames: list[int]) -> np.ndarray:
        session = Session()
        session.open(efx, "x")
        result = session.render("x", frames, str(out / name), size=(640, 360), fit="frame", zoom=0.35)
        session.close("x")
        image = QImage(result["images"][-1]["path"]).convertToFormat(QImage.Format.Format_RGB888)
        width, height = image.width(), image.height()
        rows = np.frombuffer(image.constBits(), np.uint8, count=image.bytesPerLine() * height)
        return rows.reshape(height, image.bytesPerLine())[:, :width * 3].reshape(height, width, 3).astype(float)

    straight, back = drawn("straight", [100]), drawn("back", [130, 100])
    held = lit.frame_clock_catalog_for
    lit.frame_clock_catalog_for = lambda profile: None
    try:
        still = drawn("still", [100])
    finally:
        lit.frame_clock_catalog_for = held
    check(np.abs(straight - back).max() == 0, "frame 100 draws the same after frame 130")
    moved = int((np.abs(straight - still).sum(2) > 12).sum())
    check(moved > 0, f"frame 100 with the clock differs from time 0 in {moved} pixels")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--efx")
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    if args.efx:
        from PySide6.QtWidgets import QApplication
        app = QApplication([])  # noqa: F841
    else:
        from PySide6.QtCore import QCoreApplication
        app = QCoreApplication([])  # noqa: F841
    clock_checks()
    if args.efx:
        render_checks(args.efx, args.out or Path("frame_clock_check"))
    print(f"{len(failed)} failed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
