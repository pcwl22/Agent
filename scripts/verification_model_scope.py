"""User-authorized requested model families; aliases do not certify upstream identity."""

import re

VERSION = "verification-model-family-scope/2026-10-12"
ALLOWED_FAMILIES = ("deepseek", "qwen", "glm", "grok", "gemini")


def family(model):
    if not isinstance(model, str) or not model or model != model.strip():
        return None
    # Allow provider namespaces, but never fuzzy-match a family embedded in an alias.
    name = model.rsplit("/", 1)[-1].casefold()
    for candidate in ALLOWED_FAMILIES:
        if re.match(rf"^{candidate}(?:$|[-_.\d])", name):
            return candidate
    return None


def policy(model):
    selected = family(model)
    if selected is None:
        raise ValueError("MODEL_FAMILY_NOT_ALLOWED")
    return {
        "version": VERSION,
        "allowed_requested_families": list(ALLOWED_FAMILIES),
        "selected_requested_family": selected,
        "identity_note": "Requested/catalog alias only; not authenticated upstream model identity.",
    }


def rejection():
    return {
        "error_code": "MODEL_FAMILY_NOT_ALLOWED",
        "allowed_families": list(ALLOWED_FAMILIES),
        "api_calls": 0,
    }
