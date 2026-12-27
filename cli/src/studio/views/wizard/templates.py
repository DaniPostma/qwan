"""Project wizard templates: chat, rag, train, agent, and custom.

Each template maps to a canonical ``commands.init`` scaffold name, a curated
default preset, suggested directories, and retrieval defaults.  Legacy
onboarding template names remain accepted through the shared aliases in
:mod:`studio.onboarding.models`.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Mapping

from studio.onboarding.models import (
    TEMPLATE_ALIASES,
    TEMPLATE_INFO,
    init_template_for,
    normalize_template,
    template_directories,
    template_info,
)

__version__ = "1.0.0"


@dataclass(frozen=True)
class TemplateSpec:
    """Immutable view of one wizard template."""

    id: str
    title: str
    tagline: str
    description: str
    init_template: str
    default_preset: str
    retrieval_default: str
    supports_train: bool
    directories: tuple[str, ...]

    def extra_directories(
        self,
        *,
        retrieval_mode: str = "off",
        corpus_path: str = "corpus",
        instant_train: bool = False,
    ) -> tuple[str, ...]:
        dirs = list(self.directories)
        if retrieval_mode and retrieval_mode != "off":
            corpus = (corpus_path or "corpus").strip().strip("/") or "corpus"
            if corpus not in dirs:
                dirs.append(corpus)
        if instant_train and "artifacts" not in dirs:
            dirs.append("artifacts")
        return tuple(dirs)

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "title": self.title,
            "tagline": self.tagline,
            "description": self.description,
            "init_template": self.init_template,
            "default_preset": self.default_preset,
            "retrieval_default": self.retrieval_default,
            "supports_train": self.supports_train,
            "directories": list(self.directories),
        }


TEMPLATE_ORDER: tuple[str, ...] = ("chat", "rag", "train", "agent", "custom")


def _build_spec(template_id: str) -> TemplateSpec:
    info: Mapping[str, Any] = TEMPLATE_INFO[template_id]
    return TemplateSpec(
        id=template_id,
        title=str(info["title"]),
        tagline=str(info["tagline"]),
        description=str(info["description"]),
        init_template=str(info["init_template"]),
        default_preset=str(info["default_preset"]),
        retrieval_default=str(info["retrieval_default"]),
        supports_train=bool(info["supports_train"]),
        directories=tuple(info["directories"]),
    )


TEMPLATES: dict[str, TemplateSpec] = {
    template_id: _build_spec(template_id) for template_id in TEMPLATE_ORDER
}
TEMPLATE_ALIASES_MAP: dict[str, str] = dict(TEMPLATE_ALIASES)


def list_templates() -> list[TemplateSpec]:
    """Return templates in canonical wizard order."""
    return [TEMPLATES[template_id] for template_id in TEMPLATE_ORDER]


def template_ids() -> tuple[str, ...]:
    return TEMPLATE_ORDER


def resolve_template_id(raw: str) -> str:
    return normalize_template(raw)


def get_template(raw: str) -> TemplateSpec:
    """Resolve a canonical id or legacy alias into a :class:`TemplateSpec`."""
    return TEMPLATES[normalize_template(raw)]


def template_choices() -> tuple[tuple[str, str], ...]:
    """Return ``(id, label)`` pairs suitable for selects and prompts."""
    return tuple((spec.id, f"{spec.title} — {spec.tagline}") for spec in list_templates())


def directories_for(
    raw_template: str,
    *,
    retrieval_mode: str = "off",
    corpus_path: str = "corpus",
    instant_train: bool = False,
) -> tuple[str, ...]:
    spec = get_template(raw_template)
    return spec.extra_directories(
        retrieval_mode=retrieval_mode,
        corpus_path=corpus_path,
        instant_train=instant_train,
    )


def template_summary(raw_template: str) -> dict[str, Any]:
    info = template_info(raw_template)
    info["directories"] = list(template_directories(raw_template))
    return info


def template_metadata() -> dict[str, dict[str, Any]]:
    return {spec.id: spec.to_dict() for spec in list_templates()}


def init_template_for_wizard(raw_template: str) -> str:
    return init_template_for(raw_template)


__all__ = [
    "TEMPLATE_ALIASES_MAP",
    "TEMPLATE_ORDER",
    "TEMPLATES",
    "TemplateSpec",
    "directories_for",
    "get_template",
    "init_template_for_wizard",
    "list_templates",
    "resolve_template_id",
    "template_choices",
    "template_ids",
    "template_metadata",
    "template_summary",
]
