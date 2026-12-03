"""Brand profiles: reusable identity settings chosen per project.

A brand profile stores a name, an optional logo (a copy kept in the app's brand folder),
colours and preferred fonts. Nothing about any particular brand is built in: users
create their own profiles, and a project may use one profile or none. Overlays always
store their own concrete fonts/colours/logo path, so a project keeps rendering the same
way even if its brand profile is later changed or deleted.

Pure data: no Qt, no I/O.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field, replace
from typing import Any

from creative_studio.core.overlays import BUILTIN_STYLES, TextStyle, color

COLOR_ROLES = ("primary", "secondary", "accent", "text", "background")
DEFAULT_COLORS = {"primary": "#FFFFFF", "secondary": "#1E1E1E", "accent": "#FFC107",
                  "text": "#FFFFFF", "background": "#000000"}
COLOR_LABELS = {"primary": "Primary (titles)", "secondary": "Secondary (panels)", "accent": "Accent",
                "text": "Text", "background": "Background"}


@dataclass
class BrandProfile:
    name: str
    logo_path: str = ""                      # copy inside the app's brand folder
    colors: dict[str, str] = field(default_factory=lambda: dict(DEFAULT_COLORS))
    heading_font: str = "Segoe UI"
    body_font: str = "Segoe UI"
    id: str = field(default_factory=lambda: uuid.uuid4().hex)

    def __post_init__(self) -> None:
        self.name = (str(self.name).strip() or "Untitled brand")[:80]
        self.logo_path = str(self.logo_path or "")
        given = self.colors if isinstance(self.colors, dict) else {}
        self.colors = {role: color(given.get(role), DEFAULT_COLORS[role]) for role in COLOR_ROLES}
        self.heading_font = str(self.heading_font or "Segoe UI")[:120]
        self.body_font = str(self.body_font or "Segoe UI")[:120]

    def style(self, base: TextStyle) -> TextStyle:
        """A built-in style adapted to this brand's fonts and colours."""
        heading = base.name in ("Title", "Lower third")
        changes: dict[str, Any] = {
            "font_family": self.heading_font if heading else self.body_font,
            "color": self.colors["primary"] if base.name == "Title" else self.colors["text"],
            "background_color": self.colors["secondary"],
            "outline_color": self.colors["background"],
            "shadow_color": self.colors["background"],
        }
        return replace(base, **changes)

    def styles(self) -> list[TextStyle]:
        return [self.style(s) for s in BUILTIN_STYLES]

    def to_dict(self) -> dict[str, Any]:
        return {"id": self.id, "name": self.name, "logo_path": self.logo_path, "colors": dict(self.colors),
                "heading_font": self.heading_font, "body_font": self.body_font}

    @classmethod
    def from_dict(cls, data: Any) -> BrandProfile:
        if not isinstance(data, dict) or not data.get("id"):
            raise ValueError("brand profile must be an object with an id")
        return cls(name=data.get("name", ""), logo_path=data.get("logo_path", ""), colors=data.get("colors", {}),
                   heading_font=data.get("heading_font", ""), body_font=data.get("body_font", ""),
                   id=str(data["id"]))
