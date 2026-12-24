"""Build the Rattle Index icon set.

Glyphs come from Phosphor Icons (MIT, sources and licence in art/phosphor/): rounded
strokes on a 256-unit grid. The three ecosystem marks are our own, drawn from the
rounded segments of the logo. Status icons carry a colour role; everything else takes
the colour of the text around it.

Outputs
    web/icons.svg                 sprite for the site: #i-name for small sizes,
                                  #d-name (duotone) for category and page tiles
    art/icons/<name>.svg          single icons, for reuse anywhere
    .github/assets/icons/<name>.svg   README icons in mid tones that read on light and dark GitHub
    .github/assets/icons/small/<name>.svg   the ones in README entry lines, where Markdown cannot set a size

    python art/build_icons.py [path to an unpacked @phosphor-icons/core/assets]

The optional argument copies the glyphs used below into art/phosphor/ first; it is only
needed after adding a glyph.
"""

import pathlib
import re
import shutil
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
SRC = ROOT / "art" / "phosphor"


def bar(x, y, w, h):
    r = h / 2 if h < w else w / 2
    return f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="{r:g}"/>'


RATTLE = bar(108, 20, 40, 44) + bar(74, 76, 108, 40) + bar(48, 130, 160, 42) + bar(22, 186, 212, 46)
TURNSTILE = bar(56, 32, 30, 192) + bar(56, 113, 152, 30)
OWN = {
    "rattle": RATTLE,
    "antt": TURNSTILE,
    "rattle-antt": bar(52, 32, 32, 36) + bar(36, 80, 64, 36) + bar(20, 130, 96, 38) + bar(4, 182, 128, 42)
                   + bar(156, 32, 28, 192) + bar(156, 114, 96, 28),
}

# name: Phosphor glyph, or (glyph, colour role)
CATEGORIES = {
    "formal-models": "blueprint",
    "proof-libraries": "books",
    "verification-and-auditing": "shield-check",
    "compilers-and-vms": "cpu",
    "crypto-and-security": "lock-key",
    "networking": "share-network",
    "databases": "database",
    "compression-and-archives": "file-zip",
    "encoding-and-serialization": "brackets-curly",
    "text-and-parsing": "text-aa",
    "math-and-science": "function",
    "graphics-and-media": "image-square",
    "os-and-system": "terminal-window",
    "interop": "plugs-connected",
    "domain-specific": "puzzle-piece",
    "toolchains-and-builds": "stack",
    "testing": "flask",
    "editor-support": "cursor-text",
    "agent-tooling": "robot",
    "applications": "squares-four",
    "benchmarks": "gauge",
    "learning": "graduation-cap",
}
ICONS = {
    **CATEGORIES,
    # ecosystems and languages
    "rattle": "rattle",
    "antt": "antt",
    "rattle-antt": "rattle-antt",
    "rust-dialect": "code",
    "ffi": "plugs-connected",
    # kinds
    "crate": "cube",
    "proof-lib": "books",
    "binding": "plugs-connected",
    "tool": "wrench",
    "editor": "cursor-text",
    "app": "squares-four",
    "fork": "git-fork",
    "learning-resource": "graduation-cap",
    # verification tiers and CI
    "end-to-end": ("shield-check", "ok"),
    "antt-proved": ("seal-check", "ok"),
    "with-axioms": ("shield-warning", "warn"),
    "antt-with-axioms": ("seal-warning", "warn"),
    "memory-safe": ("shield", "info"),
    "partial": ("circle-half", "part"),
    "unproved": ("circle-dashed", "mute"),
    "pass": ("check-circle", "ok"),
    "fail": ("x-circle", "bad"),
    "axioms": ("shield-warning", "warn"),
    "code": ("code", "mute"),
    "timeout": ("timer", "warn"),
    "skip": ("minus-circle", "mute"),
    "untested": ("circle-dashed", "mute"),
    # metadata and interface
    "star": ("star", "accent"),
    "tag": "tag",
    "warn": ("warning", "warn"),
    "archived": "archive",
    "license": "scales",
    "clock": "clock",
    "user": "user",
    "users": "users-three",
    "copy": "copy",
    "external": "arrow-up-right",
    "search": "magnifying-glass",
    "filter": "sliders-horizontal",
    "terminal": "terminal-window",
    "json": "brackets-curly",
    "feed": "rss",
    "package": "cube",
    "new": "plus-circle",
    "chart": "chart-bar",
    "info": "info",
    "git": "github-logo",
    "deps": "git-branch",
    "edit": "pencil-simple",
    "shield": "shield-check",
    "grid": "squares-four",
}
SMALL = ["star", "warn", "archived", "end-to-end", "antt-proved", "with-axioms", "antt-with-axioms", "memory-safe",
         "partial", "unproved", "pass", "axioms", "code", "fail", "timeout"]
DUOTONE = [*CATEGORIES, "users", "user", "chart", "info"]

SITE = {k: f"var(--i-{k},currentColor)" for k in ("accent", "ok", "bad", "warn", "info", "mute", "part")}
README = {None: "#7D8590", "accent": "#DB5A33", "ok": "#2B9A5E", "bad": "#DB5049", "warn": "#B27D12",
          "info": "#2A8DAC", "mute": "#7D8590", "part": "#C96E2C"}
PLAIN = {None: "currentColor", "accent": "#C4431F", "ok": "#1D7347", "bad": "#B3261E", "warn": "#8F6200",
         "info": "#0D6A82", "mute": "#6A7079", "part": "#A04A17"}


def spec(name):
    v = ICONS[name]
    return v if isinstance(v, tuple) else (v, None)


def glyph(name, weight="bold"):
    g = spec(name)[0]
    if g in OWN:
        return OWN[g]
    text = (SRC / weight / f"{g}.svg").read_text(encoding="utf-8")
    return re.search(r"<svg[^>]*>(.*)</svg>", text, re.S).group(1).strip()


def symbol(prefix, name, weight):
    role = spec(name)[1]
    fill = SITE[role] if role and weight == "bold" else "currentColor"
    return f'<symbol id="{prefix}-{name}" viewBox="0 0 256 256" fill="{fill}">{glyph(name, weight)}</symbol>'


def sprite():
    syms = [symbol("i", n, "bold") for n in ICONS] + [symbol("d", n, "duotone") for n in DUOTONE]
    return f'<svg xmlns="http://www.w3.org/2000/svg" style="display:none">{"".join(syms)}</svg>\n'


def single(name):
    return (f'<svg xmlns="http://www.w3.org/2000/svg" width="24" height="24" viewBox="0 0 256 256" '
            f'fill="{PLAIN[spec(name)[1]]}">{glyph(name)}</svg>\n')


def readme(name, size=20):
    # Categories and ecosystems carry the brand colour; GitHub's theme cannot be detected from an <img>.
    role = spec(name)[1] or ("accent" if name in CATEGORIES or name in OWN else None)
    return (f'<svg xmlns="http://www.w3.org/2000/svg" width="{size}" height="{size}" viewBox="0 0 256 256" '
            f'fill="{README[role]}">{glyph(name)}</svg>\n')


def vendor(assets):
    for weight, names in (("bold", ICONS), ("duotone", DUOTONE)):
        (SRC / weight).mkdir(parents=True, exist_ok=True)
        for g in sorted({spec(n)[0] for n in names} - set(OWN)):
            shutil.copyfile(assets / weight / f"{g}-{weight}.svg", SRC / weight / f"{g}.svg")
    shutil.copyfile(assets.parent / "LICENSE", SRC / "LICENSE")


def main():
    if len(sys.argv) > 1:
        vendor(pathlib.Path(sys.argv[1]))
    (ROOT / "web" / "icons.svg").write_text(sprite(), encoding="utf-8")
    single_dir = ROOT / "art" / "icons"
    tile_dir = ROOT / ".github" / "assets" / "icons"
    small_dir = tile_dir / "small"
    for d in (single_dir, tile_dir, small_dir):
        d.mkdir(parents=True, exist_ok=True)
        for old in d.glob("*.svg"):
            old.unlink()
    for n in ICONS:
        (single_dir / f"{n}.svg").write_text(single(n), encoding="utf-8")
        (tile_dir / f"{n}.svg").write_text(readme(n), encoding="utf-8")
    for n in SMALL:
        (small_dir / f"{n}.svg").write_text(readme(n, 14), encoding="utf-8")
    print(f"{len(ICONS)} icons -> web/icons.svg, art/icons/, .github/assets/icons/")


if __name__ == "__main__":
    main()
