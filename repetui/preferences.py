"""Persistent profile and card-template preferences."""

from __future__ import annotations

import json
import os
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from copy import deepcopy
from enum import Enum
from pathlib import Path
from typing import Protocol

from .config import ProfilePaths
from .controls import ReviewControls
from .presentation import CardTemplateIdentity, TemplateFieldProfile


class SectionMode(str, Enum):
    """How one back section participates in the review flow."""

    SHOW = "show"
    FOLD = "fold"
    HIDE = "hide"

    @property
    def next(self) -> SectionMode:
        order = (SectionMode.SHOW, SectionMode.FOLD, SectionMode.HIDE)
        return order[(order.index(self) + 1) % len(order)]


class AnswerLayout(str, Enum):
    """How short labelled answers share the compact review surface."""

    COMPACT = "compact"
    STACKED = "stacked"

    @property
    def next(self) -> AnswerLayout:
        return (
            AnswerLayout.STACKED
            if self is AnswerLayout.COMPACT
            else AnswerLayout.COMPACT
        )


class ActionFeedbackDuration(str, Enum):
    """How long successful review-operation feedback stays on screen."""

    INSTANT = "instant"
    BRIEF = "brief"
    NORMAL = "normal"
    RELAXED = "relaxed"

    @property
    def seconds(self) -> float:
        return {
            ActionFeedbackDuration.INSTANT: 0.0,
            ActionFeedbackDuration.BRIEF: 0.4,
            ActionFeedbackDuration.NORMAL: 1.0,
            ActionFeedbackDuration.RELAXED: 2.0,
        }[self]

    @property
    def next(self) -> ActionFeedbackDuration:
        order = tuple(ActionFeedbackDuration)
        return order[(order.index(self) + 1) % len(order)]


class Preferences(Protocol):
    """Small injectable seam used by deck, review, and settings screens."""

    def expanded_deck_ids(self, profile: ProfilePaths) -> frozenset[int]: ...

    def set_deck_expanded(
        self, profile: ProfilePaths, deck_id: int, *, expanded: bool
    ) -> None: ...

    def review_controls(self, profile: ProfilePaths) -> ReviewControls: ...

    def set_review_controls(
        self, profile: ProfilePaths, controls: ReviewControls
    ) -> None: ...

    def audio_practice_mode(self, profile: ProfilePaths) -> bool: ...

    def set_audio_practice_mode(self, profile: ProfilePaths, *, enabled: bool) -> None: ...

    def action_feedback_duration(
        self, profile: ProfilePaths
    ) -> ActionFeedbackDuration: ...

    def set_action_feedback_duration(
        self, profile: ProfilePaths, duration: ActionFeedbackDuration
    ) -> None: ...

    def add_on_enabled(self, profile: ProfilePaths, add_on_id: str) -> bool: ...

    def set_add_on_enabled(
        self, profile: ProfilePaths, add_on_id: str, *, enabled: bool
    ) -> None: ...

    def add_on_settings(
        self, profile: ProfilePaths, add_on_id: str
    ) -> dict[str, str | int | bool]: ...

    def set_add_on_setting(
        self,
        profile: ProfilePaths,
        add_on_id: str,
        setting_id: str,
        value: str | int | bool,
    ) -> None: ...

    def mode(self, identity: CardTemplateIdentity, section_id: str) -> SectionMode: ...

    def set_mode(
        self,
        identity: CardTemplateIdentity,
        section_id: str,
        mode: SectionMode,
    ) -> None: ...

    def answer_layout(self, identity: CardTemplateIdentity) -> AnswerLayout: ...

    def set_answer_layout(
        self,
        identity: CardTemplateIdentity,
        layout: AnswerLayout,
    ) -> None: ...

    def field_profile(
        self, identity: CardTemplateIdentity
    ) -> TemplateFieldProfile | None: ...

    def set_field_profile(
        self,
        identity: CardTemplateIdentity,
        profile: TemplateFieldProfile,
    ) -> None: ...


def default_preferences_path() -> Path:
    """Return the XDG-compliant user preference file."""
    config_home = os.environ.get("XDG_CONFIG_HOME")
    root = Path(config_home).expanduser() if config_home else Path.home() / ".config"
    return root / "repetui" / "preferences.json"


class JsonPreferences:
    """JSON-backed preferences for profile and card-template behavior."""

    VERSION = 1

    def __init__(self, path: Path | None = None) -> None:
        self.path = path or default_preferences_path()
        self.load_warning: str | None = None
        self._templates, self._profiles = self._load()

    @staticmethod
    def _template_key(identity: CardTemplateIdentity) -> str:
        return f"{identity.note_type_id}:{identity.template_ordinal}"

    @staticmethod
    def _profile_key(profile: ProfilePaths) -> str:
        return str(profile.collection.expanduser().resolve())

    @contextmanager
    def _edit(
        self, *, profile: ProfilePaths | None = None,
        identity: CardTemplateIdentity | None = None,
    ) -> Iterator[dict[str, object]]:
        """Publish an isolated draft only after the complete document is saved.

        Nested values are detached too: setters may freely mutate their draft,
        and validation or persistence failures leave the active document intact.
        """
        if self.load_warning is not None:
            raise OSError("Preferences are read-only because the saved file could not be loaded.")
        templates, profiles = deepcopy((self._templates, self._profiles))
        if profile is not None:
            draft = profiles.setdefault(self._profile_key(profile), {"name": profile.name})
        else:
            assert identity is not None
            draft = templates.setdefault(self._template_key(identity), {
                "note_type_name": identity.note_type_name,
                "template_name": identity.template_name,
                "sections": {},
            })
        yield draft
        self._write_document(templates, profiles)
        self._templates, self._profiles = templates, profiles

    def _load(
        self,
    ) -> tuple[dict[str, dict[str, object]], dict[str, dict[str, object]]]:
        try:
            saved = self.path.read_text(encoding="utf-8")
        except FileNotFoundError:
            return {}, {}
        except OSError:
            self.load_warning = "Preferences could not be read; the file is preserved."
            return {}, {}
        try:
            document = json.loads(saved)
        except json.JSONDecodeError:
            self.load_warning = "Preferences contain invalid JSON; the file is preserved."
            return {}, {}
        if not isinstance(document, dict) or document.get("version") != self.VERSION:
            self.load_warning = "Preferences use an unsupported format; the file is preserved."
            return {}, {}
        templates = document.get("templates")
        profiles = document.get("profiles")
        if not isinstance(templates, dict) or not isinstance(profiles, dict):
            self.load_warning = "Preferences are incomplete; the file is preserved."
            return {}, {}
        loaded_templates = {
            str(key): value
            for key, value in templates.items()
            if isinstance(value, dict)
        }
        loaded_profiles = {
            str(key): value
            for key, value in profiles.items()
            if isinstance(value, dict)
        }
        return loaded_templates, loaded_profiles

    def expanded_deck_ids(self, profile: ProfilePaths) -> frozenset[int]:
        saved_profile = self._profiles.get(self._profile_key(profile), {})
        saved_ids = saved_profile.get("expanded_deck_ids", [])
        if not isinstance(saved_ids, list):
            return frozenset()
        return frozenset(
            deck_id
            for deck_id in saved_ids
            if isinstance(deck_id, int)
            and not isinstance(deck_id, bool)
            and deck_id > 0
        )

    def set_deck_expanded(
        self, profile: ProfilePaths, deck_id: int, *, expanded: bool
    ) -> None:
        expanded_ids = set(self.expanded_deck_ids(profile))
        if expanded:
            expanded_ids.add(deck_id)
        else:
            expanded_ids.discard(deck_id)
        with self._edit(profile=profile) as saved_profile:
            saved_profile["expanded_deck_ids"] = sorted(expanded_ids)

    def audio_practice_mode(self, profile: ProfilePaths) -> bool:
        return self._profiles.get(self._profile_key(profile), {}).get("audio_practice_mode") is True

    def set_audio_practice_mode(self, profile: ProfilePaths, *, enabled: bool) -> None:
        with self._edit(profile=profile) as saved_profile:
            if enabled:
                saved_profile["audio_practice_mode"] = True
            else:
                saved_profile.pop("audio_practice_mode", None)

    def review_controls(self, profile: ProfilePaths) -> ReviewControls:
        saved_profile = self._profiles.get(self._profile_key(profile), {})
        return ReviewControls.from_saved(saved_profile.get("review_controls", {}))

    def set_review_controls(
        self, profile: ProfilePaths, controls: ReviewControls
    ) -> None:
        overrides = controls.saved_overrides()
        with self._edit(profile=profile) as saved_profile:
            if overrides:
                saved_profile["review_controls"] = overrides
            else:
                saved_profile.pop("review_controls", None)

    def action_feedback_duration(
        self, profile: ProfilePaths
    ) -> ActionFeedbackDuration:
        saved_profile = self._profiles.get(self._profile_key(profile), {})
        try:
            return ActionFeedbackDuration(
                saved_profile.get(
                    "action_feedback_duration",
                    ActionFeedbackDuration.NORMAL.value,
                )
            )
        except (TypeError, ValueError):
            return ActionFeedbackDuration.NORMAL

    def set_action_feedback_duration(
        self, profile: ProfilePaths, duration: ActionFeedbackDuration
    ) -> None:
        with self._edit(profile=profile) as saved_profile:
            if duration is ActionFeedbackDuration.NORMAL:
                saved_profile.pop("action_feedback_duration", None)
            else:
                saved_profile["action_feedback_duration"] = duration.value

    def add_on_enabled(self, profile: ProfilePaths, add_on_id: str) -> bool:
        return self._add_on_state(profile, add_on_id).get("enabled") is True

    def set_add_on_enabled(
        self, profile: ProfilePaths, add_on_id: str, *, enabled: bool
    ) -> None:
        def update(state: dict[str, object]) -> None:
            if enabled:
                state["enabled"] = True
            else:
                state.pop("enabled", None)

        self._update_add_on_state(profile, add_on_id, update)

    def _add_on_state(
        self, profile: ProfilePaths, add_on_id: str
    ) -> dict[str, object]:
        saved_profile = self._profiles.get(self._profile_key(profile), {})
        add_ons = saved_profile.get("add_ons", {})
        if not isinstance(add_ons, dict):
            return {}
        state = add_ons.get(add_on_id, {})
        return state if isinstance(state, dict) else {}

    def _update_add_on_state(
        self,
        profile: ProfilePaths,
        add_on_id: str,
        update: Callable[[dict[str, object]], None],
    ) -> None:
        with self._edit(profile=profile) as saved_profile:
            add_ons = saved_profile.get("add_ons", {})
            if not isinstance(add_ons, dict):
                add_ons = {}
            state = add_ons.get(add_on_id, {})
            if not isinstance(state, dict):
                state = {}
            update(state)
            if state:
                add_ons[add_on_id] = state
            else:
                add_ons.pop(add_on_id, None)
            if add_ons:
                saved_profile["add_ons"] = add_ons
            else:
                saved_profile.pop("add_ons", None)

    def add_on_settings(
        self, profile: ProfilePaths, add_on_id: str
    ) -> dict[str, str | int | bool]:
        state = self._add_on_state(profile, add_on_id)
        settings = state.get("settings", {})
        if not isinstance(settings, dict):
            return {}
        return {
            str(key): value
            for key, value in settings.items()
            if isinstance(value, (str, int, bool))
        }

    def set_add_on_setting(
        self,
        profile: ProfilePaths,
        add_on_id: str,
        setting_id: str,
        value: str | int | bool,
    ) -> None:
        def update(state: dict[str, object]) -> None:
            settings = dict(
                state.get("settings", {})
                if isinstance(state.get("settings"), dict)
                else {}
            )
            settings[setting_id] = value
            state["settings"] = settings

        self._update_add_on_state(profile, add_on_id, update)

    def mode(self, identity: CardTemplateIdentity, section_id: str) -> SectionMode:
        template = self._templates.get(self._template_key(identity), {})
        sections = template.get("sections", {})
        if not isinstance(sections, dict):
            return SectionMode.SHOW
        try:
            return SectionMode(sections.get(section_id, SectionMode.SHOW.value))
        except ValueError:
            return SectionMode.SHOW

    def set_mode(
        self,
        identity: CardTemplateIdentity,
        section_id: str,
        mode: SectionMode,
    ) -> None:
        with self._edit(identity=identity) as template:
            sections = template.get("sections", {})
            if not isinstance(sections, dict):
                sections = {}
            template["sections"] = sections
            if mode is SectionMode.SHOW:
                sections.pop(section_id, None)
            else:
                sections[section_id] = mode.value

    def answer_layout(self, identity: CardTemplateIdentity) -> AnswerLayout:
        template = self._templates.get(self._template_key(identity), {})
        try:
            return AnswerLayout(
                template.get("answer_layout", AnswerLayout.STACKED.value)
            )
        except (TypeError, ValueError):
            return AnswerLayout.STACKED

    def set_answer_layout(
        self,
        identity: CardTemplateIdentity,
        layout: AnswerLayout,
    ) -> None:
        with self._edit(identity=identity) as template:
            if layout is AnswerLayout.STACKED:
                template.pop("answer_layout", None)
            else:
                template["answer_layout"] = layout.value

    def field_profile(
        self, identity: CardTemplateIdentity
    ) -> TemplateFieldProfile | None:
        template = self._templates.get(self._template_key(identity), {})
        saved = template.get("field_profile")
        if not isinstance(saved, dict):
            return None
        prompt = saved.get("prompt_fields")
        answer = saved.get("answer_fields")
        ignored = saved.get("ignored_fields", [])
        if not all(
            isinstance(names, list)
            and all(isinstance(name, str) and name for name in names)
            for names in (prompt, answer, ignored)
        ):
            return None
        assert isinstance(prompt, list) and isinstance(answer, list) and isinstance(ignored, list)
        if not prompt or not answer:
            return None
        selected = prompt + answer + ignored
        if len(selected) != len(set(selected)):
            return None
        return TemplateFieldProfile(tuple(prompt), tuple(answer), tuple(ignored))

    def set_field_profile(
        self,
        identity: CardTemplateIdentity,
        profile: TemplateFieldProfile,
    ) -> None:
        selected = (
            profile.prompt_fields + profile.answer_fields + profile.ignored_fields
        )
        if (
            not profile.prompt_fields
            or not profile.answer_fields
            or any(not name for name in selected)
            or len(selected) != len(set(selected))
        ):
            raise ValueError("A field profile requires unique prompt and answer fields.")
        with self._edit(identity=identity) as template:
            template["field_profile"] = {
                "prompt_fields": list(profile.prompt_fields),
                "answer_fields": list(profile.answer_fields),
            }
            if profile.ignored_fields:
                template["field_profile"]["ignored_fields"] = list(profile.ignored_fields)

    def _write_document(
        self,
        templates: dict[str, dict[str, object]],
        profiles: dict[str, dict[str, object]],
    ) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        document = {
            "version": self.VERSION,
            "profiles": profiles,
            "templates": templates,
        }
        temporary = self.path.with_suffix(f"{self.path.suffix}.tmp")
        temporary.write_text(
            json.dumps(document, indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
        )
        temporary.replace(self.path)
