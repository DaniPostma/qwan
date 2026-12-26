"""Navigation state and unsaved-change guard for the settings view.

The view model is framework independent so the Textual view, Rich/plain
renderer and CLI all share identical section/group/knob navigation, search,
tag filtering and breadcrumb semantics.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Iterable, Optional, Sequence

from .knobs import Knob, KnobGroup, KnobSection, KnobSchema
from .store import SettingsStore


@dataclass
class UnsavedChangeGuard:
    """Track a guarded action while pending edits or errors exist."""

    store: SettingsStore
    pending_action: Optional[str] = None
    pending_payload: Any = None
    pending_label: str = ""

    @property
    def needs_confirmation(self) -> bool:
        return bool(self.store.has_dirty or self.store.validation_error_count())

    def request(self, action: str, payload: Any = None, label: str = "") -> bool:
        """Return True when the action can proceed immediately."""

        if not self.needs_confirmation:
            self.pending_action = None
            self.pending_payload = None
            self.pending_label = ""
            return True
        self.pending_action = action
        self.pending_payload = payload
        self.pending_label = label or action
        return False

    def resolve(self, choice: str) -> Optional[tuple[str, Any]]:
        """Resolve a pending action with ``save``, ``discard`` or ``cancel``.

        Returns ``(action, payload)`` when the action should now run, or
        ``None`` when cancelled or saved/discarded without a follow-up action.
        """

        action = self.pending_action
        payload = self.pending_payload
        self.pending_action = None
        self.pending_payload = None
        self.pending_label = ""
        if action is None:
            return None
        normalized = str(choice).strip().lower()
        if normalized == "cancel":
            return None
        if normalized == "discard":
            self.store.discard_changes()
            return (action, payload)
        if normalized == "save":
            result = self.store.save()
            if not result.ok:
                return None
            return (action, payload)
        return None

    def clear(self) -> None:
        self.pending_action = None
        self.pending_payload = None
        self.pending_label = ""


@dataclass
class SettingsViewModel:
    """Selection, search, tag and breadcrumb state over a :class:`SettingsStore`."""

    store: SettingsStore
    section: Optional[str] = None
    group: Optional[str] = None
    knob_key: Optional[str] = None
    query: str = ""
    tag: Optional[str] = None
    search_limit: int = 250
    guard: UnsavedChangeGuard = field(init=False)

    def __post_init__(self) -> None:
        self.guard = UnsavedChangeGuard(self.store)
        schema = self.store.schema
        if schema.sections:
            self.section = schema.sections[0].name
            groups = schema.sections[0].groups
            if groups:
                self.group = groups[0].name
                if groups[0].knobs:
                    self.knob_key = groups[0].knobs[0].key

    # -- schema convenience ---------------------------------------------
    @property
    def schema(self) -> KnobSchema:
        return self.store.schema

    @property
    def has_filters(self) -> bool:
        return bool(self.query.strip() or self.tag)

    def section_object(self) -> Optional[KnobSection]:
        return self.schema.find_section(self.section)

    def group_object(self) -> Optional[KnobGroup]:
        if self.section is None or self.group is None:
            return None
        try:
            return self.schema.group(self.section, self.group)
        except Exception:
            return None

    def selected_knob(self) -> Optional[Knob]:
        if self.knob_key is None:
            return None
        return self.schema.find(self.knob_key)

    # -- selection -------------------------------------------------------
    def select_section(
        self,
        name: str,
        *,
        group: Optional[str] = None,
        clear_filters: bool = True,
    ) -> None:
        section = self.schema.section(name)
        self.section = section.name
        groups = section.groups
        chosen_group: Optional[KnobGroup] = None
        if group is not None:
            chosen_group = section.group(group)
        elif groups:
            chosen_group = groups[0]
        self.group = chosen_group.name if chosen_group is not None else None
        if chosen_group is not None and chosen_group.knobs:
            self.knob_key = chosen_group.knobs[0].key
        elif section.knobs:
            self.knob_key = section.knobs[0].key
        else:
            self.knob_key = None
        if clear_filters:
            self.query = ""
            self.tag = None

    def select_group(
        self, section: str, group: str, *, clear_filters: bool = True
    ) -> None:
        self.schema.section(section).group(group)
        self.section = section
        self.group = group
        knobs = self.schema.knobs_for(section, group)
        self.knob_key = knobs[0].key if knobs else self.knob_key
        if clear_filters:
            self.query = ""
            self.tag = None

    def select_knob(self, key: str) -> None:
        knob = self.schema.knob(key)
        self.section = knob.section
        self.group = knob.group
        self.knob_key = knob.key

    def set_query(self, query: str) -> None:
        self.query = str(query or "")
        if self.query.strip():
            matches = self.visible_knobs()
            if matches and self.knob_key not in {item.key for item in matches[: self.search_limit]}:
                self.knob_key = matches[0].key
        else:
            knob = self.selected_knob()
            if knob is not None:
                self.section = knob.section
                self.group = knob.group

    def set_tag(self, tag: Optional[str]) -> None:
        normalized = str(tag).strip() if tag else None
        self.tag = normalized or None
        if self.tag:
            matches = self.visible_knobs()
            if matches and self.knob_key not in {item.key for item in matches[: self.search_limit]}:
                self.knob_key = matches[0].key

    def clear_filters(self) -> None:
        self.query = ""
        self.tag = None

    # -- lists / tree ----------------------------------------------------
    def sections_summary(self) -> list[dict[str, Any]]:
        dirty = self.store.dirty_sections()
        errors = self.store.validation_errors()
        error_sections: dict[str, int] = {}
        for key in errors:
            knob = self.schema.find(key)
            if knob is not None:
                error_sections[knob.section] = error_sections.get(knob.section, 0) + 1
        result: list[dict[str, Any]] = []
        for section in self.schema.sections:
            result.append(
                {
                    "name": section.name,
                    "label": section.label,
                    "description": section.description,
                    "knob_count": section.knob_count,
                    "group_count": len(section.groups),
                    "dirty": dirty.get(section.name, 0),
                    "errors": error_sections.get(section.name, 0),
                    "groups": [
                        {
                            "name": group.name,
                            "label": group.label,
                            "description": group.description,
                            "knob_count": len(group.knobs),
                            "dirty": sum(
                                1 for knob in group.knobs if self.store.is_dirty(knob.key)
                            ),
                        }
                        for group in section.groups
                    ],
                }
            )
        return result

    def groups_for(self, section: Optional[str] = None) -> list[KnobGroup]:
        name = section or self.section
        if name is None:
            return []
        found = self.schema.find_section(name)
        return list(found.groups) if found is not None else []

    def visible_knobs(self, *, limit: Optional[int] = None) -> list[Knob]:
        effective_limit = limit if limit is not None else (
            self.search_limit if self.has_filters else None
        )
        if self.has_filters:
            return self.schema.search(
                self.query,
                tag=self.tag,
                limit=effective_limit,
            )
        if self.section is None:
            items = self.schema.knobs_for()
        elif self.group is not None:
            items = self.schema.knobs_for(self.section, self.group)
        else:
            items = self.schema.knobs_for(self.section)
        if effective_limit is not None:
            return items[:effective_limit]
        return items

    def visible_total(self) -> int:
        if self.has_filters:
            return len(self.schema.search(self.query, tag=self.tag))
        if self.section is None:
            return self.schema.knob_count
        if self.group is not None:
            return len(self.schema.knobs_for(self.section, self.group))
        return len(self.schema.knobs_for(self.section))

    def tags_summary(self, limit: int = 60) -> list[tuple[str, int]]:
        return self.schema.tags()[:limit]

    def breadcrumbs(self) -> list[str]:
        crumbs: list[str] = ["Settings"]
        if self.has_filters:
            if self.query.strip():
                crumbs.append(f"Search: {self.query.strip()}")
            if self.tag:
                crumbs.append(f"Tag: {self.tag}")
            count = self.visible_total()
            crumbs.append(f"{count} result{'s' if count != 1 else ''}")
            return crumbs
        section = self.section_object()
        if section is not None:
            crumbs.append(section.label)
            if self.group:
                try:
                    crumbs.append(section.group(self.group).label)
                except Exception:
                    pass
        knob = self.selected_knob()
        if knob is not None:
            crumbs.append(knob.label)
        return crumbs

    def breadcrumb_text(self, separator: str = " / ") -> str:
        return separator.join(self.breadcrumbs())

    # -- movement --------------------------------------------------------
    def move_knob(self, delta: int) -> Optional[Knob]:
        items = self.visible_knobs()
        if not items:
            return None
        keys = [item.key for item in items]
        try:
            index = keys.index(self.knob_key or "")
        except ValueError:
            index = 0
        new_index = max(0, min(len(items) - 1, index + int(delta)))
        self.select_knob(items[new_index].key)
        return items[new_index]

    def move_group(self, delta: int) -> Optional[KnobGroup]:
        groups = self.groups_for()
        if not groups:
            return None
        names = [group.name for group in groups]
        try:
            index = names.index(self.group or "")
        except ValueError:
            index = 0
        new_index = max(0, min(len(groups) - 1, index + int(delta)))
        chosen = groups[new_index]
        if self.section is not None:
            self.select_group(self.section, chosen.name, clear_filters=False)
        return chosen

    def move_section(self, delta: int) -> Optional[KnobSection]:
        names = list(self.schema.section_names)
        if not names:
            return None
        try:
            index = names.index(self.section or "")
        except ValueError:
            index = 0
        new_index = max(0, min(len(names) - 1, index + int(delta)))
        self.select_section(names[new_index])
        return self.section_object()

    # -- dirty / guard ---------------------------------------------------
    def dirty_summary(self) -> dict[str, Any]:
        errors = self.store.validation_errors()
        dirty = self.store.dirty_field_keys()
        return {
            "dirty_count": len(dirty),
            "dirty_keys": dirty,
            "dirty_sections": self.store.dirty_sections(),
            "error_count": len(errors),
            "errors": errors,
            "needs_confirmation": bool(dirty or errors),
        }

    def snapshot(self) -> dict[str, Any]:
        section = self.section_object()
        group = self.group_object()
        knob = self.selected_knob()
        return {
            "section": self.section,
            "group": self.group,
            "knob": self.knob_key,
            "query": self.query,
            "tag": self.tag,
            "breadcrumbs": self.breadcrumbs(),
            "section_label": section.label if section else "",
            "group_label": group.label if group else "",
            "knob_label": knob.label if knob else "",
            "visible_total": self.visible_total(),
            "dirty": self.dirty_summary(),
        }


__all__ = ["SettingsViewModel", "UnsavedChangeGuard"]
