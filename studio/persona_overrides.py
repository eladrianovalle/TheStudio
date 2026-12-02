from __future__ import annotations

from config_loading import tomllib

import copy
from pathlib import Path
from typing import Dict, Optional


PERSONAS_FILENAME = "personas.toml"

_IMPLEMENTER_PHASES = frozenset({"market", "design", "tech"})
_INTEGRATOR_PHASES = frozenset({"studio"})
_VALID_PHASES = _IMPLEMENTER_PHASES | _INTEGRATOR_PHASES

_COMMON_STRING_KEYS = frozenset({"advocate", "contrarian", "notes"})
_IMPLEMENTER_KEYS = frozenset({"title", "deliverables"})


class PersonaOverrideError(RuntimeError):
    pass


def _personas_path(project_root: Path) -> Path:
    return Path(project_root) / ".studio" / PERSONAS_FILENAME


def load_persona_overrides(project_root: Path) -> Dict[str, Dict]:
    path = _personas_path(project_root)
    if not path.is_file():
        return {}

    try:
        with path.open("rb") as fh:
            data = tomllib.load(fh)
    except tomllib.TOMLDecodeError as exc:
        raise PersonaOverrideError(
            f"Persona overrides at {path} are not valid TOML: {exc}"
        ) from exc

    validate_persona_overrides(data, path)
    return data


def validate_persona_overrides(
    data: Dict, path: Optional[Path] = None
) -> None:
    loc = f" at {path}" if path else ""

    if not isinstance(data, dict):
        raise PersonaOverrideError(
            f"Persona overrides{loc} must be a table, got {type(data).__name__}."
        )

    unknown_phases = set(data.keys()) - _VALID_PHASES
    if unknown_phases:
        raise PersonaOverrideError(
            f"Persona overrides{loc} reference unknown phase(s): "
            f"{', '.join(sorted(unknown_phases))}. "
            f"Valid phases: {', '.join(sorted(_VALID_PHASES))}."
        )

    for phase, fields in data.items():
        ploc = f" for phase '{phase}'{loc}"
        if not isinstance(fields, dict):
            raise PersonaOverrideError(
                f"Persona override{ploc} must be a table, "
                f"got {type(fields).__name__}."
            )

        allowed = set(_COMMON_STRING_KEYS)
        if phase in _IMPLEMENTER_PHASES:
            allowed.add("implementer")
        if phase in _INTEGRATOR_PHASES:
            allowed.add("integrator")

        unknown_keys = set(fields.keys()) - allowed
        if unknown_keys:
            raise PersonaOverrideError(
                f"Persona override{ploc} has unknown key(s): "
                f"{', '.join(sorted(unknown_keys))}. "
                f"Valid keys: {', '.join(sorted(allowed))}."
            )

        for key in _COMMON_STRING_KEYS | {"integrator"}:
            if key in fields and not isinstance(fields[key], str):
                raise PersonaOverrideError(
                    f"Persona override{ploc}: '{key}' must be a string."
                )

        impl = fields.get("implementer")
        if impl is not None:
            _validate_implementer(impl, ploc)


def _validate_implementer(impl: object, ploc: str) -> None:
    if not isinstance(impl, dict):
        raise PersonaOverrideError(
            f"Persona override{ploc}: 'implementer' must be a table, "
            f"got {type(impl).__name__}."
        )
    unknown = set(impl.keys()) - _IMPLEMENTER_KEYS
    if unknown:
        raise PersonaOverrideError(
            f"Persona override{ploc}: implementer has unknown key(s): "
            f"{', '.join(sorted(unknown))}. "
            f"Valid keys: {', '.join(sorted(_IMPLEMENTER_KEYS))}."
        )
    if "title" in impl and not isinstance(impl["title"], str):
        raise PersonaOverrideError(
            f"Persona override{ploc}: implementer 'title' must be a string."
        )
    if "deliverables" in impl:
        deliverables = impl["deliverables"]
        if not isinstance(deliverables, list) or not all(
            isinstance(d, str) for d in deliverables
        ):
            raise PersonaOverrideError(
                f"Persona override{ploc}: implementer 'deliverables' must be "
                f"a list of strings."
            )


def apply_persona_overrides(
    base: Dict[str, Dict], overrides: Dict[str, Dict]
) -> Dict[str, Dict]:
    if not overrides:
        return base

    merged: Dict[str, Dict] = {}
    for phase, base_fields in base.items():
        override = overrides.get(phase)
        if not override:
            merged[phase] = copy.deepcopy(base_fields)
            continue

        new_fields = copy.deepcopy(base_fields)
        for key, value in override.items():
            if key == "implementer" and isinstance(
                new_fields.get("implementer"), dict
            ):
                new_fields["implementer"] = {
                    **new_fields["implementer"],
                    **value,
                }
            else:
                new_fields[key] = value
        merged[phase] = new_fields

    return merged
