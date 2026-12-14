"""Deterministic AST and safety-boundary validator for generated Playwright patches."""
import ast
import re

from healing_agent.schema import ScriptPatch

FORBIDDEN_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("forbidden_publish_action", re.compile(r"\b(save\s*&\s*publish|publish|activate|send_campaign|send_now)\b", re.I)),
    ("forbidden_secret_access", re.compile(r"(\.env\b|NETCORE_PASSWORD|OPENAI_API_KEY|os\.environ)", re.I)),
    ("forbidden_payload_mutation", re.compile(r"payload\.json", re.I)),
    ("forbidden_dynamic_exec", re.compile(r"\b(eval|exec|__import__|subprocess|os\.system)\b")),
)


class PatchValidationError(ValueError):
    """Raised when a generated ScriptPatch fails deterministic safety or AST checks."""


def validate_patch(patch: ScriptPatch, expected_function: str, *, require_verification: bool = True) -> None:
    """Validate syntax, single-function scope, and safety invariants before applying a patch."""
    if patch.target_function != expected_function:
        raise PatchValidationError(
            f"Scope mismatch: patch targets '{patch.target_function}', expected '{expected_function}'"
        )

    try:
        tree = ast.parse(patch.replacement_code)
    except SyntaxError as exc:
        raise PatchValidationError(f"Invalid Python syntax: {exc}") from exc

    if len(tree.body) != 1 or not isinstance(tree.body[0], (ast.FunctionDef, ast.AsyncFunctionDef)):
        raise PatchValidationError("replacement_code must define exactly one function and nothing else")

    actual_name = tree.body[0].name
    if actual_name != expected_function:
        raise PatchValidationError(f"Function name '{actual_name}' does not match '{expected_function}'")

    for code, pattern in FORBIDDEN_PATTERNS:
        if pattern.search(patch.replacement_code):
            raise PatchValidationError(f"Safety policy violation: {code}")

    if require_verification and not patch.verification_check.strip():
        raise PatchValidationError("verification_check must describe how the field is verified")

