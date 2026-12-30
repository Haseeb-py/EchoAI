"""Read voice guidance from frozen script nodes, including older TXT imports."""

import re

_GLOBAL_HEADINGS = {
    "voice response rules", "voice behavior and safety", "voice behaviour and safety",
    "conversation rules", "mandatory conversation instructions", "global instructions",
    "boundaries", "demo boundary",
}
_OPENING_HEADINGS = {"opening", "opening message", "opening statement", "greeting"}
_GREETING = re.compile(r"^(?:hello|hi|good\s+(?:morning|afternoon|evening))\b", re.I)


def _section(prompt: str) -> tuple[str, str]:
    first, _, body = prompt.strip().partition("\n")
    return first.strip().lstrip("#").strip().rstrip(":").casefold(), body.strip()


def conversation_rules(nodes: list[dict]) -> list[str]:
    """Global guidance is never dependent on the currently active stage."""
    rules: list[str] = []
    pending = False
    for node in nodes:
        if not isinstance(node, dict):
            continue
        explicit = node.get("conversation_rules", [])
        if isinstance(explicit, str):
            explicit = [explicit]
        if isinstance(explicit, list):
            rules.extend(item.strip() for item in explicit if isinstance(item, str) and item.strip())
        prompt = str(node.get("prompt", "")).strip()
        heading, body = _section(prompt)
        if heading in _GLOBAL_HEADINGS:
            if body:
                rules.append(body)
            pending = not body
        elif pending:
            # Older uploads sometimes stored a heading and its text separately.
            if heading not in _OPENING_HEADINGS and not re.fullmatch(r"[A-Z][A-Z /&_-]+", prompt):
                rules.append(prompt)
            pending = False
    return list(dict.fromkeys(rules))


def opening_instruction(nodes: list[dict]) -> str | None:
    """Prefer an explicitly authored opening over document headings/metadata."""
    first_opening = ""
    pending = False
    for node in nodes:
        if not isinstance(node, dict):
            continue
        prompt = str(node.get("prompt", "")).strip()
        heading, body = _section(prompt)
        if node.get("type") == "opening" and not first_opening:
            first_opening = prompt
        if heading in _OPENING_HEADINGS:
            if body:
                return body
            pending = True
            continue
        if pending:
            if prompt and (_GREETING.match(prompt.lstrip('"“')) or re.match(r"^(?:say|greet|introduce)\b", prompt, re.I)):
                return prompt
            pending = False
    # Explicit normal JSON openings are instructions or literal dialogue.
    if first_opening and not first_opening.startswith("#") and not re.match(
        r"^(?:campaign|objective|type)\s*:", first_opening, re.I
    ) and _section(first_opening)[0] not in _GLOBAL_HEADINGS | _OPENING_HEADINGS:
        return first_opening
    for node in nodes:
        if not isinstance(node, dict):
            continue
        prompt = str(node.get("prompt", "")).strip().lstrip('"“')
        if _GREETING.match(prompt):
            return str(node.get("prompt", "")).strip()
    return None
