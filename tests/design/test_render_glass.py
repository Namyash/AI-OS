"""The pictures of the interface are the ones scripts/design/render_glass.py makes: a changed recipe has to be rendered,
and nobody has to guess where a picture came from. Rendered small here, so that it takes seconds."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from types import ModuleType

import pytest

np = pytest.importorskip("numpy", reason='needs numpy: pip install -e ".[design]"')
Image = pytest.importorskip("PIL.Image", reason='needs Pillow: pip install -e ".[design]"')

ROOT = Path(__file__).resolve().parents[2]
PAINTED = (960, 600)
COMPARED = (240, 150)
SMALL_ORB = 96
SAME = 0.8  # steps of 255: more than rendering small costs, less than one sheet moved by 1 % of the picture's height


def _load() -> ModuleType:
    path = ROOT / "scripts" / "design" / "render_glass.py"
    spec = importlib.util.spec_from_file_location("render_glass", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module  # dataclasses look their module up by name
    spec.loader.exec_module(module)
    return module


render_glass = _load()
THEMES = sorted(render_glass.THEMES)


def _picture(name: str) -> Image.Image:
    with Image.open(render_glass.ASSETS / name) as picture:
        return picture.copy()


def _difference(one: Image.Image, other: Image.Image) -> float:
    """The mean difference of two pictures in steps of 255; colours count only where something is seen."""
    first, second = (np.asarray(picture.convert("RGBA"), dtype=float) for picture in (one, other))
    colours = np.abs(first[..., :3] - second[..., :3]) * (first[..., 3:] / 255)
    return float(colours.mean() + np.abs(first[..., 3] - second[..., 3]).mean())


@pytest.fixture(scope="module", params=THEMES)
def theme(request: pytest.FixtureRequest) -> str:
    return str(request.param)


def test_the_wallpaper_in_use_is_the_one_the_recipe_makes(theme: str, monkeypatch: pytest.MonkeyPatch) -> None:
    in_use = _picture(f"wallpaper-{theme}.jpg")
    assert in_use.size == render_glass.WALLPAPER_SIZE

    monkeypatch.setattr(render_glass, "GRAIN", 0)  # making the picture in use smaller averages its grain away
    made = render_glass.paint_wallpaper(render_glass.THEMES[theme], PAINTED)
    assert _difference(*(picture.resize(COMPARED, Image.Resampling.LANCZOS) for picture in (made, in_use))) < SAME


def test_what_is_seen_through_the_glass_is_that_wallpaper_blurred(theme: str) -> None:
    in_use = _picture(f"wallpaper-{theme}-soft.png")
    assert (in_use.size, in_use.mode) == (render_glass.SOFT_SIZE, "RGB")
    assert _difference(render_glass.soften(_picture(f"wallpaper-{theme}.jpg")), in_use) < SAME


def test_the_sphere_in_use_shows_that_wallpaper_and_is_cut_out(theme: str) -> None:
    in_use = _picture(f"orb-{theme}.png")
    assert (in_use.size, in_use.mode) == ((render_glass.ORB_SIZE, render_glass.ORB_SIZE), "RGBA")
    middle, last = render_glass.ORB_SIZE // 2, render_glass.ORB_SIZE - 1
    assert [in_use.getpixel(spot)[3] for spot in ((0, 0), (last, 0), (0, last), (last, last))] == [0, 0, 0, 0]
    assert in_use.getpixel((middle, middle))[3] == 255

    made = render_glass.render_orb(render_glass.THEMES[theme], _picture(f"wallpaper-{theme}.jpg"), SMALL_ORB)
    assert _difference(made, in_use.resize((SMALL_ORB, SMALL_ORB), Image.Resampling.LANCZOS)) < SAME


def test_the_themes_and_the_same_theme_twice() -> None:
    """The checks above can tell pictures apart, and nothing in the recipe is left to chance."""
    light, dark = (render_glass.paint_wallpaper(render_glass.THEMES[name], COMPARED) for name in ("light", "dark"))
    assert _difference(light, dark) > 50
    assert light.tobytes() == render_glass.paint_wallpaper(render_glass.THEMES["light"], COMPARED).tobytes()


def test_colours_and_light_are_each_others_reverse() -> None:
    codes = np.array([0, 1, 10, 11, 128, 254, 255])
    light = np.concatenate([render_glass.light_of(f"#{code:02x}{code:02x}{code:02x}")[:1] for code in codes])
    assert light[0] == 0 and light[-1] == 1 and (np.diff(light) > 0).all()
    assert (render_glass.code_of(light) * 255).round().tolist() == codes.tolist()


def test_the_command_writes_every_picture_of_every_theme(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    small = {"WALLPAPER_SIZE": (96, 60), "SOFT_SIZE": (24, 15), "ORB_SIZE": 32}
    paint, soften, orb = render_glass.paint_wallpaper, render_glass.soften, render_glass.render_orb
    monkeypatch.setattr(render_glass, "paint_wallpaper", lambda theme: paint(theme, small["WALLPAPER_SIZE"]))
    monkeypatch.setattr(render_glass, "soften", lambda wallpaper: soften(wallpaper, small["SOFT_SIZE"]))
    monkeypatch.setattr(render_glass, "render_orb", lambda theme, wall: orb(theme, wall, small["ORB_SIZE"]))

    assert render_glass.main(["--out", str(tmp_path / "new" / "folder")]) == 0

    written = sorted(path.name for path in (tmp_path / "new" / "folder").iterdir())
    assert written == sorted(path.name for path in render_glass.ASSETS.iterdir() if path.suffix != ".md")
    said = capsys.readouterr().out
    assert [name for name in written if name not in said] == []
    for name in written:
        with Image.open(tmp_path / "new" / "folder" / name) as picture:
            assert picture.format == ("JPEG" if name.endswith(".jpg") else "PNG")
