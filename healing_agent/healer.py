"""LLM patch generator and AST-based function replacer for healing_agent."""
import ast
import json
import os
from typing import Any, Callable
from openai import OpenAI
from healing_agent.schema import ScriptPatch

SYSTEM_PROMPT = (
    "You are a Playwright script healing agent for Netcore CEP.\n"
    "Given a failing Python function, live Inspect HTML (`failure_dom_html`) from Playwright trace.zip, "
    "stage rules from SKILL.md/strategy.md, sanitized Doer traces, and any rejected lessons, return ONLY a JSON object with keys:\n"
    '{"root_cause": str, "target_function": str, "replacement_code": str, "verification_check": str}.\n'
    "Rules:\n"
    "- Prefer exact tags, id, role, formcontrolname, aria-label, and placeholder seen in failure_dom_html.\n"
    "- replacement_code must define ONLY target_function with valid Python syntax.\n"
    "- Never click Save & Publish, Publish, Activate, or Send.\n"
    "- Never read .env, credentials, or modify payload.json.\n"
    "- Preserve independent readback verification before advancing."
)

ModelFn = Callable[[str, str], dict[str, Any]]


def _default_openai_model(system_prompt: str, user_prompt: str) -> dict[str, Any]:
    
    client = OpenAI(api_key=os.getenv("OPENAI_API_KEY"))
    model_name = os.getenv("HEALER_MODEL") or os.getenv("OPENAI_MODEL", "gpt-4o-mini")
    response = client.chat.completions.create(
        model=model_name,
        response_format={"type": "json_object"},
        messages=[
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ],
        max_completion_tokens=1500,
    )
    content = response.choices[0].message.content or "{}"
    return json.loads(content)


def generate_patch(context: dict[str, Any], *, model_fn: ModelFn | None = None) -> ScriptPatch:
    """Invoke the configured model (or injected test model) to produce a ScriptPatch."""
    caller = model_fn or _default_openai_model
    user_prompt = json.dumps(context, indent=2, ensure_ascii=True)
    raw = caller(SYSTEM_PROMPT, user_prompt)
    return ScriptPatch.from_dict(raw)


def apply_function_patch(script_source: str, patch: ScriptPatch) -> str:
    """Replace `patch.target_function` in `script_source` without altering other functions."""
    tree = ast.parse(script_source)
    target_node = next(
        (
            node for node in tree.body
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
            and node.name == patch.target_function
        ),
        None,
    )
    if target_node is None:
        raise ValueError(f"Function '{patch.target_function}' not found in script")

    lines = script_source.splitlines(keepends=True)
    replacement = patch.replacement_code.rstrip() + "\n"
    before = "".join(lines[: target_node.lineno - 1])
    after = "".join(lines[target_node.end_lineno :])
    return before + replacement + after
