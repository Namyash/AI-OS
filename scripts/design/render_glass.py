"""Computes the pictures of the interface: a wallpaper of folded coloured glass, and the glass sphere in front of it.

usage: python scripts/design/render_glass.py [--out DIR]       (default: frontend/src/assets)

For each theme (light, dark) it writes

* ``wallpaper-<theme>.jpg``: the wallpaper;
* ``wallpaper-<theme>-soft.png``: the same picture, blurred and small. It is what is seen through a pane of glass. It is
  blurred here because doing that on the screen costs too much without a graphics card (frontend/src/styles/glass.css);
* ``orb-<theme>.png``: a glass sphere in front of that wallpaper, with a transparent background.

Nothing is photographed or downloaded, so the pictures have no other author and no licence to keep. The numbers in
``THEMES`` are the whole recipe. After changing them, run this, look at the pages, and let
frontend/tests/glass-contrast.test.ts say whether every text can still be read. tests/design/test_render_glass.py fails
while the pictures are not the ones this file makes.

Needs numpy and Pillow: ``pip install -e ".[design]"``.
"""

from __future__ import annotations

import argparse
from dataclasses import dataclass
from pathlib import Path

import numpy as np
from numpy.typing import NDArray
from PIL import Image, ImageFilter

Array = NDArray[np.floating]

ASSETS = Path(__file__).resolve().parents[2] / "frontend" / "src" / "assets"

WALLPAPER_SIZE = (1920, 1200)
SOFT_SIZE = (240, 150)
SOFT_BLUR = 0.0433  # of the picture's height: keeps a hint of the shapes and none of their edges
GRAIN = 1.1  # standard deviation in steps of 255: enough that a slow change of colour shows no bands
JPEG_QUALITY = 86

ORB_SIZE = 384
ORB_OVERSAMPLING = 2
ORB_MARGIN = 1.02  # the picture is this much wider than the sphere, so that its edge is not cut
REFRACTIVE_INDEX = 1.46
DISPERSION = 0.011  # how much more the shortest waves are bent than the middle ones
WAVES = np.linspace(-1, 1, 11)  # from red to blue
WAVE_WEIGHTS = np.stack([np.exp(-(((WAVES - centre) / 0.55) ** 2)) for centre in (-0.75, 0.0, 0.75)])
WAVE_WEIGHTS /= WAVE_WEIGHTS.sum(axis=1, keepdims=True)  # how much of each wave the eye sees as red, green, blue


@dataclass(frozen=True)
class Sheet:
    """One sheet of coloured glass. Lengths are in heights of the picture, measured from its middle."""

    angle: float  # degrees by which its front edge is turned
    offset: float  # how far below the middle its front edge lies
    bend: float  # how far the edge swings up and down
    phase: float  # where along the edge a swing starts
    twist: float  # by how much the edge steps down once, on its way to the right
    near: str  # its colour at the front edge
    far: str  # its colour from `thickness` on
    opacity: float
    thickness: float


@dataclass(frozen=True)
class Theme:
    ground: tuple[str, str]  # behind all sheets: upper left, lower right
    sheets: tuple[Sheet, ...]  # from the back to the front
    sheen: str  # the light on the edges
    sheen_strength: float
    shade: float  # how dark a sheet's shadow on the one behind it is
    grain_seed: int
    orb_tint: tuple[float, float, float]
    orb_glint: float
    orb_sky: tuple[float, float, float]  # what the sphere mirrors above and below itself
    orb_floor: tuple[float, float, float]


THEMES = {
    "light": Theme(
        ground=("#f3faf8", "#bfe3df"),
        sheets=(
            Sheet(-24, -0.44, 0.10, 0.4, 0.06, "#ffe3c4", "#f2b58d", 0.90, 0.42),
            Sheet(-31, -0.20, 0.13, 2.1, -0.05, "#d8f4ec", "#86d0cb", 0.90, 0.50),
            Sheet(18, 0.02, 0.12, 4.0, 0.10, "#9fdcd8", "#3aa0ad", 0.84, 0.46),
            Sheet(-20, 0.22, 0.11, 5.2, -0.08, "#c6efe4", "#4fb1ae", 0.82, 0.42),
            Sheet(-34, 0.50, 0.12, 1.0, 0.06, "#3f9fae", "#0e5a6c", 0.90, 0.50),
        ),
        sheen="#ffffff",
        sheen_strength=0.55,
        shade=0.16,
        grain_seed=1,
        orb_tint=(0.93, 1.0, 0.99),
        orb_glint=0.95,
        orb_sky=(1.0, 1.0, 1.0),
        orb_floor=(0.35, 0.62, 0.66),
    ),
    "dark": Theme(
        ground=("#020d10", "#06232a"),
        sheets=(
            Sheet(-24, -0.44, 0.10, 0.4, 0.06, "#17434b", "#08262d", 0.92, 0.42),
            Sheet(-31, -0.20, 0.13, 2.1, -0.05, "#1c6a70", "#083039", 0.90, 0.50),
            Sheet(18, 0.02, 0.12, 4.0, 0.10, "#d08a5e", "#5a3430", 0.66, 0.46),
            Sheet(-20, 0.22, 0.11, 5.2, -0.08, "#2fa39f", "#0a3c46", 0.84, 0.42),
            Sheet(-34, 0.50, 0.12, 1.0, 0.06, "#12505f", "#03141a", 0.94, 0.50),
        ),
        sheen="#a8e6e0",
        sheen_strength=0.42,
        shade=0.45,
        grain_seed=2,
        orb_tint=(0.95, 1.06, 1.05),
        orb_glint=0.80,
        orb_sky=(0.55, 0.80, 0.82),
        orb_floor=(0.03, 0.12, 0.15),
    ),
}


# ----------------------------------------------------------------------------------------------- light and small shapes


def light_of(colour: str) -> Array:
    """The amounts of red, green and blue light (0 to 1) that a ``#rrggbb`` colour stands for."""
    code = np.array([int(colour[at : at + 2], 16) for at in (1, 3, 5)]) / 255
    return np.where(code <= 0.04045, code / 12.92, ((code + 0.055) / 1.055) ** 2.4)


def code_of(light: Array) -> Array:
    """The reverse of ``light_of``: the values (0 to 1) that a screen has to be given for this much light."""
    light = np.clip(light, 0, 1)
    return np.where(light <= 0.0031308, light * 12.92, 1.055 * np.maximum(light, 0.0031308) ** (1 / 2.4) - 0.055)


def rise(start: float, end: float, at: Array) -> Array:
    """0 up to ``start``, 1 from ``end`` on, and a smooth way between them."""
    share = np.clip((at - start) / (end - start), 0, 1)
    return share * share * (3 - 2 * share)


def bump(at: Array, middle: float, width: float) -> Array:
    return np.exp(-(((at - middle) / width) ** 2))


def fall(at: Array, softness: float) -> Array:
    """1 far below zero, 0 far above it: the edge of a shape."""
    return 1 / (1 + np.exp(np.clip(at / softness, -40, 40)))


# -------------------------------------------------------------------------------------------------------- the wallpaper


def paint_wallpaper(theme: Theme, size: tuple[int, int] = WALLPAPER_SIZE) -> Image.Image:
    """The sheets, one behind the other, each with light on its front edge and a shadow on what is behind it."""
    width, height = size
    down, right = np.mgrid[0:height, 0:width].astype(np.float32)
    x, y = (right + 0.5 - width / 2) / height, (down + 0.5 - height / 2) / height

    share = rise(-0.7, 0.8, y + 0.35 * x)[..., None]
    picture = light_of(theme.ground[0]) * (1 - share) + light_of(theme.ground[1]) * share
    for sheet in theme.sheets:
        behind, along = _distance_behind_edge(sheet, x, y)
        depth = rise(0, sheet.thickness, behind)[..., None]
        glass = light_of(sheet.near) * (1 - depth) + light_of(sheet.far) * depth
        edge_light = (
            0.90 * bump(behind, 0.012, 0.012)
            + 0.42 * bump(behind, 0.075, 0.06)
            + 0.14 * bump(behind, 0.8 * sheet.thickness, 0.10)
        ) * (0.62 + 0.38 * np.sin(1.7 * along + 1.3 * sheet.phase))
        glass = glass + edge_light[..., None] * light_of(theme.sheen) * theme.sheen_strength
        shadow = np.where(behind < 0, np.exp(np.minimum(behind, 0) / 0.07), 0)[..., None] * theme.shade
        covered = rise(-0.0012, 0.0022, behind)[..., None] * sheet.opacity
        picture = picture * (1 - shadow) * (1 - covered) + glass * covered

    grain = np.random.default_rng(theme.grain_seed).normal(0, GRAIN, (height, width, 1))
    return Image.fromarray((code_of(picture) * 255 + grain).round().clip(0, 255).astype(np.uint8))


def _distance_behind_edge(sheet: Sheet, x: Array, y: Array) -> tuple[Array, Array]:
    """How far each spot is behind the sheet's front edge (negative: in front of it), and where along the edge."""
    angle = np.radians(sheet.angle)
    along = x * np.cos(angle) + y * np.sin(angle)
    across = -x * np.sin(angle) + y * np.cos(angle)
    edge = (
        sheet.offset
        + sheet.bend * np.sin(2.1 * along + sheet.phase)
        + sheet.twist * np.tanh(2.4 * (along - 0.25))
        + 0.035 * np.sin(5.3 * along + 2 * sheet.phase)
    )
    return across - edge, along


def soften(wallpaper: Image.Image, size: tuple[int, int] = SOFT_SIZE) -> Image.Image:
    blurred = wallpaper.filter(ImageFilter.GaussianBlur(SOFT_BLUR * wallpaper.height))
    return blurred.resize(size, Image.Resampling.LANCZOS)


# ----------------------------------------------------------------------------------------------------------- the sphere


def render_orb(theme: Theme, wallpaper: Image.Image, size: int = ORB_SIZE) -> Image.Image:
    """The sphere, by following a ray for each spot and wave: into the glass, out of it, and on to the wallpaper."""
    count = size * ORB_OVERSAMPLING
    down, right = np.mgrid[0:count, 0:count]
    x, y = (((axis + 0.5) / count * 2 - 1) * ORB_MARGIN for axis in (right, down))
    from_middle = np.hypot(x, y)
    normal = np.stack([x, y, np.sqrt(np.clip(1 - from_middle**2, 0, 1))], axis=-1)

    picture = _light_through(normal, light_from(wallpaper))
    facing = normal[..., 2:]
    # At the edge there is more glass to look through.
    picture = picture * theme.orb_tint * (1 - 0.30 * (1 - facing) ** 2)
    mirrored = 0.04 + 0.96 * (1 - facing) ** 5  # Schlick's approximation: a flat angle mirrors nearly everything
    above = np.clip(0.5 - 0.5 * normal[..., 1:2], 0, 1) ** 1.4
    picture = picture * (1 - mirrored) + mirrored * (theme.orb_sky * above + theme.orb_floor * (1 - above))
    picture = picture + _highlights(x, y, from_middle, theme.orb_glint)[..., None]

    inside = np.clip((1 - from_middle) * count / (2 * ORB_MARGIN) + 0.5, 0, 1)
    values = np.dstack([np.clip(picture, 0, 1) ** (1 / 2.2), inside]) * 255
    return Image.fromarray(values.round().astype(np.uint8), "RGBA").resize((size, size), Image.Resampling.LANCZOS)


def light_from(wallpaper: Image.Image) -> Array:
    return (np.asarray(wallpaper, dtype=np.float32) / 255) ** 2.2


def _light_through(normal: Array, wall: Array) -> Array:
    towards_the_wall = np.broadcast_to(np.array([0.0, 0.0, -1.0]), normal.shape)
    seen = np.zeros(normal.shape)
    for wave, weights in zip(WAVES, WAVE_WEIGHTS.T, strict=True):
        index = REFRACTIVE_INDEX + wave * DISPERSION
        inner = _refract(towards_the_wall, normal, 1 / index)
        leaves_at = normal - 2 * (inner * normal).sum(-1, keepdims=True) * inner  # the ray's other point on the sphere
        outer = _refract(inner, -leaves_at, index)
        # The wall stands a little behind the sphere. A ray that hardly moves towards it is taken to meet it anyway.
        distance = (leaves_at[..., 2] + 1.55) / np.maximum(-outer[..., 2], 0.12)
        meets_x, meets_y = (leaves_at[..., axis] + outer[..., axis] * distance for axis in (0, 1))
        seen += _look_up(wall, 0.60 + 0.95 * meets_x, 0.50 + 1.35 * meets_y) * weights
    return seen


def _refract(ray: Array, normal: Array, ratio: float) -> Array:
    """Snell's law: where a ray goes on behind a surface with this ratio of refractive indices (before to after)."""
    towards = -(ray * normal).sum(-1, keepdims=True)
    beyond = np.sqrt(np.clip(1 - ratio**2 * (1 - towards**2), 0, None))
    return ratio * ray + (ratio * towards - beyond) * normal


def _look_up(wall: Array, across: Array, down: Array) -> Array:
    """The wall at these places (0 to 1 in both directions, the nearest edge outside of that), between its spots too."""
    height, width = wall.shape[:2]
    x, y = np.clip(across * width, 0, width - 1.01), np.clip(down * height, 0, height - 1.01)
    left, top = x.astype(int), y.astype(int)
    x_share, y_share = (x - left)[..., None], (y - top)[..., None]
    upper = wall[top, left] * (1 - x_share) + wall[top, left + 1] * x_share
    lower = wall[top + 1, left] * (1 - x_share) + wall[top + 1, left + 1] * x_share
    return upper * (1 - y_share) + lower * y_share


def _highlights(x: Array, y: Array, from_middle: Array, glint: float) -> Array:
    """A window mirrored at the upper left, the light gathered on the far side, and a bright line along the edge."""
    turn = -0.62
    window_x = (x + 0.36) * np.cos(turn) - (y + 0.46) * np.sin(turn)
    window_y = (x + 0.36) * np.sin(turn) + (y + 0.46) * np.cos(turn)
    window = fall(np.abs(window_x) - 0.27, 0.035) * fall(np.abs(window_y + 0.22 * window_x**2) - 0.095, 0.028)
    gathered = 0.22 * np.exp(-(((x - 0.42) / 0.30) ** 2 + ((y - 0.52) / 0.20) ** 2))
    line = bump(from_middle, 0.968, 0.016) * (0.35 + 0.65 * np.clip(-(0.6 * x + 0.8 * y), 0, 1))
    return window * glint + 0.8 * gathered + 0.55 * line * glint


# --------------------------------------------------------------------------------------------------------- the command


def render(folder: Path) -> list[Path]:
    """Writes the pictures of every theme into ``folder`` (made if missing) and returns their paths."""
    folder.mkdir(parents=True, exist_ok=True)
    written = []
    for name, theme in THEMES.items():
        wallpaper = paint_wallpaper(theme)
        files = {
            f"wallpaper-{name}.jpg": (wallpaper, {"quality": JPEG_QUALITY, "progressive": True}),
            f"wallpaper-{name}-soft.png": (soften(wallpaper), {}),
            f"orb-{name}.png": (render_orb(theme, wallpaper), {}),
        }
        for file, (picture, options) in files.items():
            picture.save(folder / file, optimize=True, **options)
            written.append(folder / file)
    return written


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Compute the pictures of the interface.")
    parser.add_argument("--out", type=Path, default=ASSETS, help="folder to write them to (default: %(default)s)")
    for path in render(parser.parse_args(argv).out):
        print(f"{path} ({path.stat().st_size // 1024} KB)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
