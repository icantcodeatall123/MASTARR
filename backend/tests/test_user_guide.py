"""Settings > User Guide keeps up with the app: every page in the navigation is covered somewhere in the guide's
chapters (frontend/src/pages/settings/guide/*.md), and the chapters' links into the guide point at real sections."""

import re
from pathlib import Path

FRONTEND = Path(__file__).resolve().parents[2] / "frontend" / "src"
GUIDE = FRONTEND / "pages" / "settings" / "guide"


def _slug(text: str) -> str:
    # markdown.tsx's slug()
    text = re.sub(r"[’']", "", text.lower())
    return re.sub(r"[^\w]+", "-", text).strip("-").replace("_", "-")


def _chapters() -> dict[str, str]:
    return {p.stem: p.read_text(encoding="utf-8") for p in sorted(GUIDE.glob("*.md"))}


def test_every_page_in_the_nav_is_in_the_guide():
    nav = (FRONTEND / "lib" / "nav.ts").read_text(encoding="utf-8")
    pages = set(re.findall(r'label: "([^"]+)",\s*to:', nav))
    assert len(pages) > 40
    guide = "\n".join(_chapters().values())
    missing = sorted(p for p in pages if p not in guide)
    assert not missing, f"Add these pages to the User Guide: {missing}"


def test_chapters_have_a_title_and_sections():
    for name, text in _chapters().items():
        assert text.startswith("# "), f"{name}.md starts with its # title"
        assert "\n## " in text, f"{name}.md has ## sections"


def test_links_inside_the_guide_point_at_sections():
    chapters = _chapters()
    anchors = {"reference"} | set(chapters)
    for name, text in chapters.items():
        anchors |= {f"{name}-{_slug(h)}" for h in re.findall(r"^## (.+)$", text, re.MULTILINE)}
    for name, text in chapters.items():
        for target in re.findall(r"\]\(#([^)]+)\)", text):
            if target.startswith("reference"):
                continue  # the Settings Reference is built in the browser from the live settings
            assert target in anchors, f"{name}.md links to #{target}, which isn't a section"
