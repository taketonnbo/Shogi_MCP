#!/usr/bin/env python3
"""CLDD configuration schema, YAML loader, defaults resolution, and validation.

Supports PyYAML when available and falls back to a built-in pure-Python YAML
subset parser so that CLDD works out of the box with only the Python standard
library (Python 3.9+).
"""

from __future__ import annotations

import copy
import json
import re
from pathlib import Path
from typing import Any

try:
    import yaml as _pyyaml  # type: ignore[import-untyped]
except ImportError:  # pragma: no cover - tested via fallback directly too
    _pyyaml = None


SUPPORTED_SCHEMA_VERSION = 1
SUPPORTED_LANGUAGES = ("ja", "en")
SUPPORTED_AUTONOMOUS_MODES = ("full_auto", "epic_manual_merge")
SUPPORTED_MERGE_STRATEGIES = ("merge", "squash", "rebase")
DEFAULT_REQUIREMENT_ID_PATTERN = r"^CN-[A-Z0-9]{2,6}-(?:INV-)?[0-9]{3}$"

SPEC_LANGUAGE_DEFAULTS: dict[str, dict[str, Any]] = {
    "ja": {
        "root": "設計",
        "canon_dir": "設計/原典",
        "canon_draft_dir": "設計/原典_draft",
        "canon_subdirs": ["共通", "機能要件"],
        "basic_design_dir": "設計/基本設計",
        "detailed_design_dir": "設計/詳細設計",
        "spec_map": "設計/spec_map.json",
    },
    "en": {
        "root": "docs/specs",
        "canon_dir": "docs/specs/canon",
        "canon_draft_dir": "docs/specs/canon_draft",
        "canon_subdirs": ["common", "requirements"],
        "basic_design_dir": "docs/specs/basic_design",
        "detailed_design_dir": "docs/specs/detailed_design",
        "spec_map": "docs/specs/spec_map.json",
    },
}

DEFAULT_COMMIT_TYPES = [
    "feat",
    "fix",
    "docs",
    "style",
    "refactor",
    "test",
    "chore",
]

DEFAULT_BRANCH_TYPES = [
    "feat",
    "fix",
    "docs",
    "style",
    "refactor",
    "test",
    "chore",
    "feature",
]

DEFAULT_CORE_GATE_NAMES = ("canon_guard", "spec_sync", "commit_messages")

ALLOWED_TOP_LEVEL_KEYS = {
    "schema_version",
    "project",
    "spec",
    "git",
    "loop",
    "gates",
    "github",
}

ALLOWED_PROJECT_KEYS = {"name", "description", "default_branch", "tech_stack"}
ALLOWED_SPEC_KEYS = {
    "language",
    "root",
    "canon_dir",
    "canon_draft_dir",
    "canon_subdirs",
    "basic_design_dir",
    "detailed_design_dir",
    "spec_map",
    "requirement_id_pattern",
    "link_check_targets",
}
ALLOWED_GIT_KEYS = {
    "commit_types",
    "branch_types",
    "require_issue_number",
    "max_subject_length",
    "worktree_dir",
    "log_dir",
}
ALLOWED_LOOP_KEYS = {
    "max_parallel",
    "max_impl_iterations",
    "max_review_rounds",
    "max_consecutive_same_failure",
    "autonomous_mode",
}
ALLOWED_GATES_KEYS = {"core", "custom"}
ALLOWED_CORE_GATE_KEYS = set(DEFAULT_CORE_GATE_NAMES)
ALLOWED_CORE_GATE_ENTRY_KEYS = {"enabled", "options"}
ALLOWED_CUSTOM_GATE_KEYS = {
    "id",
    "name",
    "command",
    "working_dir",
    "env",
    "timeout_sec",
    "filter_arg",
    "when_changed",
    "skip_in_fast",
    "required",
}
ALLOWED_GITHUB_KEYS = {"merge_strategy", "labels"}
ALLOWED_GITHUB_LABEL_KEYS = {
    "epic",
    "enhancement",
    "bug",
    "documentation",
    "areas",
}


class ClddConfigError(ValueError):
    """Raised when cldd.yml cannot be parsed or fails schema validation."""


# ---------------------------------------------------------------------------
# Minimal pure-Python YAML subset parser (fallback when PyYAML is absent)
# ---------------------------------------------------------------------------

def _strip_comment(line: str) -> str:
    """Strip an unquoted trailing '#' comment from a YAML line."""
    in_single = False
    in_double = False
    escaped = False
    for idx, ch in enumerate(line):
        if escaped:
            escaped = False
            continue
        if in_double and ch == "\\":
            escaped = True
            continue
        if ch == "'" and not in_double:
            in_single = not in_single
        elif ch == '"' and not in_single:
            in_double = not in_double
        elif ch == "#" and not in_single and not in_double:
            if idx == 0 or line[idx - 1].isspace():
                return line[:idx].rstrip()
    return line.rstrip()


def _split_top_level(text: str, delimiter: str = ",") -> list[str]:
    """Split a flow collection string by delimiter, respecting quotes/brackets."""
    parts: list[str] = []
    buf: list[str] = []
    in_single = False
    in_double = False
    escaped = False
    depth = 0
    for ch in text:
        if escaped:
            buf.append(ch)
            escaped = False
            continue
        if in_double and ch == "\\":
            buf.append(ch)
            escaped = True
            continue
        if ch == "'" and not in_double:
            in_single = not in_single
            buf.append(ch)
        elif ch == '"' and not in_single:
            in_double = not in_double
            buf.append(ch)
        elif not in_single and not in_double:
            if ch in "[{":
                depth += 1
                buf.append(ch)
            elif ch in "]}":
                depth -= 1
                buf.append(ch)
            elif ch == delimiter and depth == 0:
                parts.append("".join(buf).strip())
                buf = []
            else:
                buf.append(ch)
        else:
            buf.append(ch)
    if in_single or in_double or depth != 0:
        raise ClddConfigError(f"Unclosed quote or bracket in YAML value: {text!r}")
    tail = "".join(buf).strip()
    if tail:
        parts.append(tail)
    return parts


def _find_key_value_separator(text: str) -> int:
    """Find index of unquoted ':' followed by space or end-of-string, or -1."""
    in_single = False
    in_double = False
    escaped = False
    depth = 0
    for idx, ch in enumerate(text):
        if escaped:
            escaped = False
            continue
        if in_double and ch == "\\":
            escaped = True
            continue
        if ch == "'" and not in_double:
            in_single = not in_single
        elif ch == '"' and not in_single:
            in_double = not in_double
        elif not in_single and not in_double:
            if ch in "[{":
                depth += 1
            elif ch in "]}":
                depth -= 1
            elif ch == ":" and depth == 0:
                if idx + 1 == len(text) or text[idx + 1].isspace():
                    return idx
    return -1


def _parse_scalar(raw: str) -> Any:
    """Parse a YAML scalar or inline flow collection."""
    val = raw.strip()
    if not val:
        return None

    # Double-quoted string
    if val.startswith('"'):
        if not (val.endswith('"') and len(val) >= 2):
            raise ClddConfigError(f"Unclosed double-quoted YAML string: {val!r}")
        try:
            decoded, end_idx = json.JSONDecoder().raw_decode(val)
        except json.JSONDecodeError as exc:
            raise ClddConfigError(f"Invalid double-quoted YAML string {val!r}: {exc}") from exc
        if end_idx != len(val) or not isinstance(decoded, str):
            raise ClddConfigError(f"Trailing characters after double-quoted YAML string: {val!r}")
        return decoded

    # Single-quoted string (YAML escapes single quote as '')
    if val.startswith("'"):
        if not (val.endswith("'") and len(val) >= 2):
            raise ClddConfigError(f"Unclosed single-quoted YAML string: {val!r}")
        chars: list[str] = []
        i = 1
        n = len(val)
        while i < n:
            if val[i] == "'":
                if i + 1 < n and val[i + 1] == "'":
                    chars.append("'")
                    i += 2
                    continue
                if i == n - 1:
                    return "".join(chars)
                raise ClddConfigError(
                    f"Unexpected characters after closing single quote: {val!r}"
                )
            chars.append(val[i])
            i += 1
        raise ClddConfigError(f"Unclosed single-quoted YAML string: {val!r}")

    # Flow sequence [...]
    if val.startswith("["):
        if not val.endswith("]"):
            raise ClddConfigError(f"Unclosed flow sequence in YAML value: {val!r}")
        # Verify the opening '[' matches the final ']' (reject '[1][2]')
        depth = 0
        in_s = False
        in_d = False
        esc = False
        for idx, ch in enumerate(val):
            if esc:
                esc = False
                continue
            if in_d and ch == "\\":
                esc = True
                continue
            if ch == "'" and not in_d:
                in_s = not in_s
            elif ch == '"' and not in_s:
                in_d = not in_d
            elif not in_s and not in_d:
                if ch == "[":
                    depth += 1
                elif ch == "]":
                    depth -= 1
                    if depth == 0 and idx != len(val) - 1:
                        raise ClddConfigError(
                            f"Unexpected trailing characters after flow sequence: {val!r}"
                        )
        inner = val[1:-1].strip()
        if not inner:
            return []
        return [_parse_scalar(item) for item in _split_top_level(inner, ",")]

    # Flow mapping {...}
    if val.startswith("{"):
        if not val.endswith("}"):
            raise ClddConfigError(f"Unclosed flow mapping in YAML value: {val!r}")
        depth = 0
        in_s = False
        in_d = False
        esc = False
        for idx, ch in enumerate(val):
            if esc:
                esc = False
                continue
            if in_d and ch == "\\":
                esc = True
                continue
            if ch == "'" and not in_d:
                in_s = not in_s
            elif ch == '"' and not in_s:
                in_d = not in_d
            elif not in_s and not in_d:
                if ch == "{":
                    depth += 1
                elif ch == "}":
                    depth -= 1
                    if depth == 0 and idx != len(val) - 1:
                        raise ClddConfigError(
                            f"Unexpected trailing characters after flow mapping: {val!r}"
                        )
        inner = val[1:-1].strip()
        if not inner:
            return {}
        result: dict[str, Any] = {}
        for entry in _split_top_level(inner, ","):
            sep = _find_key_value_separator(entry)
            if sep < 0:
                raise ClddConfigError(f"Invalid flow mapping entry: {entry!r}")
            k = _parse_key(entry[:sep].strip())
            v = _parse_scalar(entry[sep + 1 :].strip())
            result[k] = v
        return result

    lower = val.lower()
    if lower in ("null", "~"):
        return None
    if lower == "true":
        return True
    if lower == "false":
        return False

    if re.fullmatch(r"[+-]?[0-9]+", val):
        return int(val)
    if re.fullmatch(r"[+-]?(?:[0-9]+\.[0-9]*|\.[0-9]+)(?:[eE][+-]?[0-9]+)?", val):
        return float(val)

    return val


def _parse_key(raw: str) -> Any:
    return _parse_scalar(raw)


def parse_yaml_fallback(text: str) -> Any:
    """Parse a clean YAML subset into Python dicts/lists/scalars."""
    cleaned = text.lstrip("\ufeff")
    tokens: list[tuple[int, int, str]] = []  # (line_no, indent, content)
    for line_no, raw_line in enumerate(cleaned.splitlines(), start=1):
        if "\t" in raw_line[: len(raw_line) - len(raw_line.lstrip(" \t"))]:
            raise ClddConfigError(
                f"YAML syntax error at line {line_no}: tabs are not allowed for indentation."
            )
        stripped = _strip_comment(raw_line)
        if not stripped.strip():
            continue
        if stripped.strip() in ("---", "..."):
            continue
        indent = len(stripped) - len(stripped.lstrip(" "))
        tokens.append((line_no, indent, stripped[indent:]))

    if not tokens:
        return {}

    def parse_block(idx: int, min_indent: int) -> tuple[Any, int]:
        line_no, indent, content = tokens[idx]
        if indent < min_indent:
            return None, idx
        if content == "-" or content.startswith("- "):
            return parse_list(idx, indent)
        return parse_mapping(idx, indent)

    def parse_list(idx: int, list_indent: int) -> tuple[list[Any], int]:
        items: list[Any] = []
        while idx < len(tokens):
            line_no, indent, content = tokens[idx]
            if indent < list_indent:
                break
            if indent > list_indent:
                raise ClddConfigError(
                    f"YAML indentation error at line {line_no}: unexpected indent {indent} (expected {list_indent})."
                )
            if not (content == "-" or content.startswith("- ")):
                break

            after_dash = content[1:].lstrip(" ") if len(content) > 1 else ""
            if not after_dash:
                idx += 1
                if idx < len(tokens) and tokens[idx][1] > list_indent:
                    item, idx = parse_block(idx, list_indent + 1)
                else:
                    item = None
                items.append(item)
                continue

            # Inline mapping item under list dash: "- key: value" or '- "key": value'
            sep = _find_key_value_separator(after_dash)
            if sep >= 0 and not (
                after_dash.startswith("[") or after_dash.startswith("{")
            ):
                key = _parse_key(after_dash[:sep])
                rest = after_dash[sep + 1 :].strip()
                item_indent = list_indent + (len(content) - len(after_dash))
                entry: dict[str, Any] = {}
                idx += 1
                if rest:
                    entry[key] = _parse_scalar(rest)
                else:
                    if idx < len(tokens) and tokens[idx][1] > item_indent:
                        entry[key], idx = parse_block(idx, item_indent + 1)
                    elif (
                        idx < len(tokens)
                        and tokens[idx][1] == item_indent
                        and (tokens[idx][2] == "-" or tokens[idx][2].startswith("- "))
                    ):
                        entry[key], idx = parse_list(idx, item_indent)
                    else:
                        entry[key] = None
                # Continue reading sibling keys of this list-item mapping
                if idx < len(tokens) and tokens[idx][1] >= item_indent:
                    extra, idx = parse_mapping(idx, tokens[idx][1], base_indent=item_indent)
                    entry.update(extra)
                items.append(entry)
                continue

            items.append(_parse_scalar(after_dash))
            idx += 1
        return items, idx

    def parse_mapping(
        idx: int, map_indent: int, base_indent: int | None = None
    ) -> tuple[dict[str, Any], int]:
        result: dict[str, Any] = {}
        expected_indent = map_indent if base_indent is None else base_indent
        while idx < len(tokens):
            line_no, indent, content = tokens[idx]
            if indent < expected_indent:
                break
            if indent != expected_indent:
                raise ClddConfigError(
                    f"YAML indentation error at line {line_no}: expected indent {expected_indent}, got {indent}."
                )
            if content == "-" or content.startswith("- "):
                break
            sep = _find_key_value_separator(content)
            if sep < 0:
                raise ClddConfigError(
                    f"YAML syntax error at line {line_no}: expected 'key: value', got {content!r}."
                )
            key = _parse_key(content[:sep])
            rest = content[sep + 1 :].strip()
            idx += 1
            if rest:
                result[key] = _parse_scalar(rest)
            else:
                if idx < len(tokens) and tokens[idx][1] > expected_indent:
                    val, idx = parse_block(idx, expected_indent + 1)
                    result[key] = val
                elif (
                    idx < len(tokens)
                    and tokens[idx][1] == expected_indent
                    and (tokens[idx][2] == "-" or tokens[idx][2].startswith("- "))
                ):
                    # YAML allows block sequences at the same indent as mapping key
                    val, idx = parse_list(idx, expected_indent)
                    result[key] = val
                else:
                    result[key] = None
        return result, idx

    parsed, next_idx = parse_block(0, 0)
    if next_idx < len(tokens):
        line_no, _, content = tokens[next_idx]
        raise ClddConfigError(
            f"YAML syntax error at line {line_no}: unexpected trailing content {content!r}."
        )
    return parsed


def parse_yaml_text(text: str) -> Any:
    """Parse YAML text using PyYAML when installed, else built-in fallback."""
    if _pyyaml is not None:
        try:
            data = _pyyaml.safe_load(text)
            return {} if data is None else data
        except Exception as exc:
            raise ClddConfigError(f"Failed to parse cldd.yml with PyYAML: {exc}") from exc
    return parse_yaml_fallback(text)


# ---------------------------------------------------------------------------
# Default configuration & validation
# ---------------------------------------------------------------------------

def get_default_config(
    language: str = "ja",
    project_name: str = "my-project",
    default_branch: str = "main",
    autonomous_mode: str = "epic_manual_merge",
) -> dict[str, Any]:
    """Build a complete default CLDD configuration dictionary."""
    if language not in SUPPORTED_LANGUAGES:
        raise ClddConfigError(
            f"Invalid spec.language {language!r}. Expected one of: {', '.join(SUPPORTED_LANGUAGES)}."
        )
    if autonomous_mode not in SUPPORTED_AUTONOMOUS_MODES:
        raise ClddConfigError(
            f"Invalid loop.autonomous_mode {autonomous_mode!r}. "
            f"Expected one of: {', '.join(SUPPORTED_AUTONOMOUS_MODES)}."
        )

    lang_spec = copy.deepcopy(SPEC_LANGUAGE_DEFAULTS[language])
    root = lang_spec["root"]

    return {
        "schema_version": SUPPORTED_SCHEMA_VERSION,
        "project": {
            "name": project_name,
            "description": "",
            "default_branch": default_branch,
            "tech_stack": "",
        },
        "spec": {
            "language": language,
            "root": root,
            "canon_dir": lang_spec["canon_dir"],
            "canon_draft_dir": lang_spec["canon_draft_dir"],
            "canon_subdirs": lang_spec["canon_subdirs"],
            "basic_design_dir": lang_spec["basic_design_dir"],
            "detailed_design_dir": lang_spec["detailed_design_dir"],
            "spec_map": lang_spec["spec_map"],
            "requirement_id_pattern": DEFAULT_REQUIREMENT_ID_PATTERN,
            "link_check_targets": [root, ".agents", "README.md", "AGENTS.md"],
        },
        "git": {
            "commit_types": list(DEFAULT_COMMIT_TYPES),
            "branch_types": list(DEFAULT_BRANCH_TYPES),
            "require_issue_number": True,
            "max_subject_length": 100,
            "worktree_dir": ".agent_worktrees",
            "log_dir": ".agent_logs",
        },
        "loop": {
            "max_parallel": 3,
            "max_impl_iterations": 10,
            "max_review_rounds": 5,
            "max_consecutive_same_failure": 3,
            "autonomous_mode": autonomous_mode,
        },
        "gates": {
            "core": {
                "canon_guard": {"enabled": True, "options": []},
                "spec_sync": {"enabled": True, "options": []},
                "commit_messages": {"enabled": True, "options": []},
            },
            "custom": [],
        },
        "github": {
            "merge_strategy": "merge",
            "labels": {
                "epic": "epic",
                "enhancement": "enhancement",
                "bug": "bug",
                "documentation": "documentation",
                "areas": [],
            },
        },
    }


def _check_unknown_keys(
    section_name: str, data: dict[Any, Any], allowed: set[str], errors: list[str]
) -> None:
    unknown = sorted(str(k) for k in (set(data.keys()) - allowed))
    if unknown:
        errors.append(
            f"Unknown key(s) in '{section_name}': {', '.join(unknown)}. "
            f"Allowed keys: {', '.join(sorted(allowed))}."
        )


def _require_str(
    path: str, value: Any, errors: list[str], *, allow_empty: bool = False
) -> str | None:
    if not isinstance(value, str):
        errors.append(f"'{path}' must be a string, got {type(value).__name__}.")
        return None
    if not allow_empty and not value.strip():
        errors.append(f"'{path}' must be a non-empty string.")
        return None
    return value


def _require_bool(path: str, value: Any, errors: list[str]) -> bool | None:
    if not isinstance(value, bool):
        errors.append(f"'{path}' must be a boolean, got {type(value).__name__}.")
        return None
    return value


def _require_int(
    path: str,
    value: Any,
    errors: list[str],
    *,
    min_value: int | None = None,
    max_value: int | None = None,
) -> int | None:
    if isinstance(value, bool) or not isinstance(value, int):
        errors.append(f"'{path}' must be an integer, got {type(value).__name__}.")
        return None
    if min_value is not None and value < min_value:
        errors.append(f"'{path}' must be >= {min_value}, got {value}.")
        return None
    if max_value is not None and value > max_value:
        errors.append(f"'{path}' must be <= {max_value}, got {value}.")
        return None
    return value


def _require_str_list(
    path: str,
    value: Any,
    errors: list[str],
    *,
    allow_empty: bool = True,
    allow_blank_items: bool = False,
) -> list[str] | None:
    if not isinstance(value, list) or not all(isinstance(x, str) for x in value):
        errors.append(f"'{path}' must be a list of strings.")
        return None
    if not allow_empty and len(value) == 0:
        errors.append(f"'{path}' must not be empty.")
        return None
    if not allow_blank_items and any(not x.strip() for x in value):
        errors.append(f"'{path}' must not contain empty or whitespace-only items.")
        return None
    return list(value)


def validate_and_resolve_config(
    raw_data: Any,
    *,
    default_project_name: str = "my-project",
    require_schema_version: bool = True,
) -> dict[str, Any]:
    """Validate raw parsed YAML data and return a fully resolved config dict."""
    if not isinstance(raw_data, dict):
        raise ClddConfigError(
            f"cldd.yml root must be a YAML mapping, got {type(raw_data).__name__}."
        )

    errors: list[str] = []
    _check_unknown_keys("root", raw_data, ALLOWED_TOP_LEVEL_KEYS, errors)

    # schema_version
    if "schema_version" not in raw_data:
        if require_schema_version:
            errors.append("'schema_version' is required and must be 1.")
    else:
        sv = raw_data["schema_version"]
        if type(sv) is not int or sv != SUPPORTED_SCHEMA_VERSION:
            errors.append(
                f"'schema_version' must be integer {SUPPORTED_SCHEMA_VERSION}, got {sv!r}."
            )

    # Determine language first to resolve language-dependent spec defaults
    raw_spec = raw_data.get("spec")
    language = "ja"
    if raw_spec is not None:
        if not isinstance(raw_spec, dict):
            errors.append(f"'spec' must be a mapping, got {type(raw_spec).__name__}.")
            raw_spec = {}
        else:
            raw_lang = raw_spec.get("language", "ja")
            if raw_lang not in SUPPORTED_LANGUAGES:
                errors.append(
                    f"'spec.language' must be one of {list(SUPPORTED_LANGUAGES)}, got {raw_lang!r}."
                )
            else:
                language = raw_lang
    else:
        raw_spec = {}

    resolved = get_default_config(
        language=language, project_name=default_project_name
    )

    # project section
    raw_project = raw_data.get("project")
    if raw_project is not None:
        if not isinstance(raw_project, dict):
            errors.append(
                f"'project' must be a mapping, got {type(raw_project).__name__}."
            )
        else:
            _check_unknown_keys("project", raw_project, ALLOWED_PROJECT_KEYS, errors)
            for key, allow_empty in (
                ("name", False),
                ("description", True),
                ("default_branch", False),
                ("tech_stack", True),
            ):
                if key in raw_project and raw_project[key] is not None:
                    val = _require_str(
                        f"project.{key}", raw_project[key], errors, allow_empty=allow_empty
                    )
                    if val is not None:
                        resolved["project"][key] = val

    # spec section
    if isinstance(raw_spec, dict):
        _check_unknown_keys("spec", raw_spec, ALLOWED_SPEC_KEYS, errors)
        for key in (
            "root",
            "canon_dir",
            "canon_draft_dir",
            "basic_design_dir",
            "detailed_design_dir",
            "spec_map",
            "requirement_id_pattern",
        ):
            if key in raw_spec and raw_spec[key] is not None:
                val = _require_str(f"spec.{key}", raw_spec[key], errors)
                if val is not None:
                    resolved["spec"][key] = val
        if "canon_subdirs" in raw_spec and raw_spec["canon_subdirs"] is not None:
            val_list = _require_str_list(
                "spec.canon_subdirs", raw_spec["canon_subdirs"], errors, allow_empty=False
            )
            if val_list is not None:
                resolved["spec"]["canon_subdirs"] = val_list
        if "link_check_targets" in raw_spec and raw_spec["link_check_targets"] is not None:
            val_list = _require_str_list(
                "spec.link_check_targets", raw_spec["link_check_targets"], errors
            )
            if val_list is not None:
                resolved["spec"]["link_check_targets"] = val_list
        elif "root" in raw_spec and raw_spec["root"]:
            # Dynamically keep link_check_targets in sync with custom spec.root
            resolved["spec"]["link_check_targets"] = [
                resolved["spec"]["root"],
                ".agents",
                "README.md",
                "AGENTS.md",
            ]

        # Validate requirement_id_pattern is a valid regex
        try:
            re.compile(resolved["spec"]["requirement_id_pattern"])
        except re.error as exc:
            errors.append(
                f"'spec.requirement_id_pattern' is not a valid regex: {exc}."
            )

    # git section
    raw_git = raw_data.get("git")
    if raw_git is not None:
        if not isinstance(raw_git, dict):
            errors.append(f"'git' must be a mapping, got {type(raw_git).__name__}.")
        else:
            _check_unknown_keys("git", raw_git, ALLOWED_GIT_KEYS, errors)
            for key in ("commit_types", "branch_types"):
                if key in raw_git and raw_git[key] is not None:
                    val_list = _require_str_list(
                        f"git.{key}", raw_git[key], errors, allow_empty=False
                    )
                    if val_list is not None:
                        resolved["git"][key] = val_list
            if "require_issue_number" in raw_git and raw_git["require_issue_number"] is not None:
                val_b = _require_bool(
                    "git.require_issue_number", raw_git["require_issue_number"], errors
                )
                if val_b is not None:
                    resolved["git"]["require_issue_number"] = val_b
            if "max_subject_length" in raw_git and raw_git["max_subject_length"] is not None:
                val_i = _require_int(
                    "git.max_subject_length",
                    raw_git["max_subject_length"],
                    errors,
                    min_value=20,
                    max_value=300,
                )
                if val_i is not None:
                    resolved["git"]["max_subject_length"] = val_i
            for key in ("worktree_dir", "log_dir"):
                if key in raw_git and raw_git[key] is not None:
                    val_s = _require_str(f"git.{key}", raw_git[key], errors)
                    if val_s is not None:
                        resolved["git"][key] = val_s

    # loop section
    raw_loop = raw_data.get("loop")
    if raw_loop is not None:
        if not isinstance(raw_loop, dict):
            errors.append(f"'loop' must be a mapping, got {type(raw_loop).__name__}.")
        else:
            _check_unknown_keys("loop", raw_loop, ALLOWED_LOOP_KEYS, errors)
            for key, min_v, max_v in (
                ("max_parallel", 1, 10),
                ("max_impl_iterations", 1, 100),
                ("max_review_rounds", 1, 20),
                ("max_consecutive_same_failure", 1, 20),
            ):
                if key in raw_loop and raw_loop[key] is not None:
                    val_i = _require_int(
                        f"loop.{key}", raw_loop[key], errors, min_value=min_v, max_value=max_v
                    )
                    if val_i is not None:
                        resolved["loop"][key] = val_i
            if "autonomous_mode" in raw_loop and raw_loop["autonomous_mode"] is not None:
                mode = raw_loop["autonomous_mode"]
                if mode not in SUPPORTED_AUTONOMOUS_MODES:
                    errors.append(
                        f"'loop.autonomous_mode' must be one of {list(SUPPORTED_AUTONOMOUS_MODES)}, got {mode!r}."
                    )
                else:
                    resolved["loop"]["autonomous_mode"] = mode

    # gates section
    raw_gates = raw_data.get("gates")
    if raw_gates is not None:
        if not isinstance(raw_gates, dict):
            errors.append(f"'gates' must be a mapping, got {type(raw_gates).__name__}.")
        else:
            _check_unknown_keys("gates", raw_gates, ALLOWED_GATES_KEYS, errors)
            raw_core = raw_gates.get("core")
            if raw_core is not None:
                if not isinstance(raw_core, dict):
                    errors.append(
                        f"'gates.core' must be a mapping, got {type(raw_core).__name__}."
                    )
                else:
                    _check_unknown_keys("gates.core", raw_core, ALLOWED_CORE_GATE_KEYS, errors)
                    for gate_name in DEFAULT_CORE_GATE_NAMES:
                        if gate_name not in raw_core or raw_core[gate_name] is None:
                            continue
                        entry = raw_core[gate_name]
                        if isinstance(entry, bool):
                            resolved["gates"]["core"][gate_name]["enabled"] = entry
                        elif isinstance(entry, dict):
                            _check_unknown_keys(
                                f"gates.core.{gate_name}",
                                entry,
                                ALLOWED_CORE_GATE_ENTRY_KEYS,
                                errors,
                            )
                            if "enabled" in entry and entry["enabled"] is not None:
                                val_b = _require_bool(
                                    f"gates.core.{gate_name}.enabled", entry["enabled"], errors
                                )
                                if val_b is not None:
                                    resolved["gates"]["core"][gate_name]["enabled"] = val_b
                            if "options" in entry and entry["options"] is not None:
                                val_l = _require_str_list(
                                    f"gates.core.{gate_name}.options", entry["options"], errors
                                )
                                if val_l is not None:
                                    resolved["gates"]["core"][gate_name]["options"] = val_l
                        else:
                            errors.append(
                                f"'gates.core.{gate_name}' must be a boolean or mapping."
                            )

            raw_custom = raw_gates.get("custom")
            if raw_custom is not None:
                if not isinstance(raw_custom, list):
                    errors.append(
                        f"'gates.custom' must be a list, got {type(raw_custom).__name__}."
                    )
                else:
                    seen_ids: set[str] = set()
                    resolved_custom: list[dict[str, Any]] = []
                    for idx, item in enumerate(raw_custom):
                        prefix = f"gates.custom[{idx}]"
                        if not isinstance(item, dict):
                            errors.append(f"'{prefix}' must be a mapping.")
                            continue
                        _check_unknown_keys(prefix, item, ALLOWED_CUSTOM_GATE_KEYS, errors)
                        gate_id = _require_str(f"{prefix}.id", item.get("id"), errors)
                        if gate_id is not None:
                            if gate_id in seen_ids:
                                errors.append(f"Duplicate custom gate id: {gate_id!r}.")
                            seen_ids.add(gate_id)

                        raw_cmd = item.get("command")
                        cmd_valid: str | list[str] | None = None
                        if isinstance(raw_cmd, str) and raw_cmd.strip():
                            cmd_valid = raw_cmd
                        elif (
                            isinstance(raw_cmd, list)
                            and len(raw_cmd) > 0
                            and all(isinstance(x, str) and x.strip() for x in raw_cmd)
                        ):
                            cmd_valid = list(raw_cmd)
                        else:
                            errors.append(
                                f"'{prefix}.command' is required and must be a non-empty string or list of strings."
                            )

                        name = gate_id or f"custom-{idx}"
                        if "name" in item and item["name"] is not None:
                            val_name = _require_str(f"{prefix}.name", item["name"], errors)
                            if val_name is not None:
                                name = val_name

                        working_dir = "."
                        if "working_dir" in item and item["working_dir"] is not None:
                            val_wd = _require_str(
                                f"{prefix}.working_dir", item["working_dir"], errors
                            )
                            if val_wd is not None:
                                working_dir = val_wd

                        env_map: dict[str, str] = {}
                        if "env" in item and item["env"] is not None:
                            raw_env = item["env"]
                            if not isinstance(raw_env, dict):
                                errors.append(
                                    f"'{prefix}.env' must be a mapping of string keys to string values, got {type(raw_env).__name__}."
                                )
                            else:
                                for env_k, env_v in raw_env.items():
                                    if (
                                        not isinstance(env_k, str)
                                        or not env_k.strip()
                                        or "=" in env_k
                                        or "\x00" in env_k
                                    ):
                                        errors.append(
                                            f"'{prefix}.env' key must be a non-empty string without '=' or NUL, got {env_k!r}."
                                        )
                                        continue
                                    if not isinstance(env_v, str):
                                        errors.append(
                                            f"'{prefix}.env.{env_k}' must be a string, got {type(env_v).__name__}."
                                        )
                                        continue
                                    if "\x00" in env_v:
                                        errors.append(
                                            f"'{prefix}.env.{env_k}' must not contain NUL characters."
                                        )
                                        continue
                                    env_map[env_k] = env_v

                        timeout_sec = 300
                        if "timeout_sec" in item and item["timeout_sec"] is not None:
                            val_t = _require_int(
                                f"{prefix}.timeout_sec",
                                item["timeout_sec"],
                                errors,
                                min_value=1,
                                max_value=86400,
                            )
                            if val_t is not None:
                                timeout_sec = val_t

                        filter_arg = ""
                        if "filter_arg" in item and item["filter_arg"] is not None:
                            val_fa = _require_str(
                                f"{prefix}.filter_arg",
                                item["filter_arg"],
                                errors,
                                allow_empty=True,
                            )
                            if val_fa is not None:
                                filter_arg = val_fa

                        when_changed: list[str] = []
                        if "when_changed" in item and item["when_changed"] is not None:
                            val_wc = _require_str_list(
                                f"{prefix}.when_changed", item["when_changed"], errors
                            )
                            if val_wc is not None:
                                when_changed = val_wc

                        skip_in_fast = False
                        if "skip_in_fast" in item and item["skip_in_fast"] is not None:
                            val_sf = _require_bool(
                                f"{prefix}.skip_in_fast", item["skip_in_fast"], errors
                            )
                            if val_sf is not None:
                                skip_in_fast = val_sf

                        required = True
                        if "required" in item and item["required"] is not None:
                            val_req = _require_bool(
                                f"{prefix}.required", item["required"], errors
                            )
                            if val_req is not None:
                                required = val_req

                        if gate_id is not None and cmd_valid is not None:
                            resolved_custom.append(
                                {
                                    "id": gate_id,
                                    "name": name,
                                    "command": cmd_valid,
                                    "working_dir": working_dir,
                                    "env": env_map,
                                    "timeout_sec": timeout_sec,
                                    "filter_arg": filter_arg,
                                    "when_changed": when_changed,
                                    "skip_in_fast": skip_in_fast,
                                    "required": required,
                                }
                            )
                    resolved["gates"]["custom"] = resolved_custom

    # github section
    raw_github = raw_data.get("github")
    if raw_github is not None:
        if not isinstance(raw_github, dict):
            errors.append(f"'github' must be a mapping, got {type(raw_github).__name__}.")
        else:
            _check_unknown_keys("github", raw_github, ALLOWED_GITHUB_KEYS, errors)
            if "merge_strategy" in raw_github and raw_github["merge_strategy"] is not None:
                ms = raw_github["merge_strategy"]
                if ms not in SUPPORTED_MERGE_STRATEGIES:
                    errors.append(
                        f"'github.merge_strategy' must be one of {list(SUPPORTED_MERGE_STRATEGIES)}, got {ms!r}."
                    )
                else:
                    resolved["github"]["merge_strategy"] = ms
            raw_labels = raw_github.get("labels")
            if raw_labels is not None:
                if not isinstance(raw_labels, dict):
                    errors.append(
                        f"'github.labels' must be a mapping, got {type(raw_labels).__name__}."
                    )
                else:
                    _check_unknown_keys(
                        "github.labels", raw_labels, ALLOWED_GITHUB_LABEL_KEYS, errors
                    )
                    for key in ("epic", "enhancement", "bug", "documentation"):
                        if key in raw_labels and raw_labels[key] is not None:
                            val_s = _require_str(
                                f"github.labels.{key}", raw_labels[key], errors
                            )
                            if val_s is not None:
                                resolved["github"]["labels"][key] = val_s
                    if "areas" in raw_labels and raw_labels["areas"] is not None:
                        val_l = _require_str_list(
                            "github.labels.areas", raw_labels["areas"], errors
                        )
                        if val_l is not None:
                            resolved["github"]["labels"]["areas"] = val_l

    if errors:
        bullet = "\n".join(f"  - {e}" for e in errors)
        raise ClddConfigError(f"Invalid cldd.yml configuration:\n{bullet}")

    return resolved


def load_cldd_config(
    repo_root: str | Path,
    *,
    config_path: str | Path | None = None,
) -> dict[str, Any]:
    """Load, validate, and resolve cldd.yml from a repository root.

    When cldd.yml does not exist (and config_path was not explicitly specified),
    returns the fallback default configuration with `_meta.loaded_from_file = False`.
    """
    root_path = Path(repo_root).resolve()
    default_project_name = root_path.name or "my-project"

    if config_path is not None:
        cfg_file = Path(config_path)
        if not cfg_file.is_absolute():
            cfg_file = root_path / cfg_file
        if not cfg_file.is_file():
            raise ClddConfigError(f"Specified config file does not exist: {cfg_file}")
    else:
        cfg_file = root_path / "cldd.yml"
        if not cfg_file.is_file():
            cfg = get_default_config(
                language="ja", project_name=default_project_name
            )
            cfg["_meta"] = {
                "repo_root": str(root_path),
                "config_path": None,
                "loaded_from_file": False,
                "parser": "default",
            }
            return cfg

    try:
        raw_text = cfg_file.read_text(encoding="utf-8-sig")
    except OSError as exc:
        raise ClddConfigError(f"Failed to read {cfg_file}: {exc}") from exc

    raw_data = parse_yaml_text(raw_text)
    cfg = validate_and_resolve_config(
        raw_data,
        default_project_name=default_project_name,
        require_schema_version=True,
    )
    cfg["_meta"] = {
        "repo_root": str(root_path),
        "config_path": str(cfg_file.resolve()),
        "loaded_from_file": True,
        "parser": "pyyaml" if _pyyaml is not None else "stdlib",
    }
    return cfg


def main(argv: list[str] | None = None) -> int:
    """CLI helper to validate and print resolved cldd.yml as JSON."""
    import argparse
    import sys

    parser = argparse.ArgumentParser(
        description="Validate and dump resolved CLDD configuration (cldd.yml)."
    )
    parser.add_argument(
        "--repo-root",
        default=".",
        help="Repository root directory (default: current directory).",
    )
    parser.add_argument(
        "--config",
        default=None,
        help="Explicit path to cldd.yml.",
    )
    args = parser.parse_args(argv)
    try:
        cfg = load_cldd_config(args.repo_root, config_path=args.config)
    except ClddConfigError as exc:
        print(str(exc), file=sys.stderr)
        return 1
    print(json.dumps(cfg, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
