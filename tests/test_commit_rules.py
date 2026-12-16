import pytest

from gitit.commit_rules import (
    COMMIT_TYPES,
    FIRST_COMMIT_DEFAULTS,
    format_commit_message,
    normalize_scope,
    validate_description,
    validate_scope,
)


def test_commit_types_include_expected_core_entries():
    codes = {item.code for item in COMMIT_TYPES}
    assert {"feat", "fix", "refactor", "docs", "assets", "config", "ci", "init"}.issubset(codes)


def test_normalize_scope_trims_and_lowercases():
    assert normalize_scope("  CLI  ") == "cli"
    assert normalize_scope("Git-Ops/Core") == "git-ops/core"


@pytest.mark.parametrize("raw", ["cli", "  Core  ", "git-ops", "api_v2", "ui/prompt"])
def test_validate_scope_accepts_valid_scopes(raw):
    assert validate_scope(raw) is None


@pytest.mark.parametrize("raw", ["", "   ", "has space", "bad:scope", "(scope)", "-leading"])
def test_validate_scope_rejects_empty_or_invalid_scopes(raw):
    error = validate_scope(raw)
    assert error is not None
    assert len(error) > 0


def test_validate_description_requires_non_empty_single_line():
    assert validate_description("add config command") is None
    assert validate_description("") is not None
    assert validate_description("   ") is not None
    assert validate_description("line1\nline2") is not None


def test_format_commit_message_normalizes_scope_and_description():
    msg = format_commit_message("✨ feat", "  CLI  ", "  add config command  ")
    assert msg == "✨ feat(cli): add config command"


def test_format_commit_message_rejects_missing_scope():
    with pytest.raises(ValueError):
        format_commit_message("✨ feat", "   ", "add feature")


def test_first_commit_defaults_produce_valid_commit_message():
    msg = format_commit_message(
        FIRST_COMMIT_DEFAULTS.type_prefix,
        FIRST_COMMIT_DEFAULTS.scope,
        FIRST_COMMIT_DEFAULTS.message,
    )
    assert msg == "🎉 init(init): initial commit"
