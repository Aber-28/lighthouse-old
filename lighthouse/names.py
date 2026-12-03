"""Agent names that follow a theme you pick (comics, films, myths…). The AI picks a fitting name for each job."""

import os
import re
import tempfile

from . import providers

THEMES = [
    {"id": "jobs", "label": "Plain job titles", "hint": ""},
    {"id": "marvel", "label": "Marvel", "hint": "Marvel Comics heroes and characters"},
    {"id": "dc", "label": "DC Comics", "hint": "DC Comics heroes and characters"},
    {"id": "comics", "label": "Comic heroes (any)", "hint": "comic book superheroes from any publisher"},
    {"id": "starwars", "label": "Star Wars", "hint": "Star Wars characters"},
    {"id": "lotr", "label": "The Lord of the Rings", "hint": "characters from The Lord of the Rings"},
    {"id": "films", "label": "Classic films", "hint": "famous characters from classic films"},
    {"id": "greek", "label": "Greek myths", "hint": "Greek gods, goddesses and heroes"},
    {"id": "norse", "label": "Norse myths", "hint": "Norse gods and figures from Norse mythology"},
    {"id": "scientists", "label": "Famous scientists", "hint": "famous scientists and inventors"},
    {"id": "custom", "label": "Something else…", "hint": ""},
]

# Used when no AI is signed in yet, for the themes that need no outside knowledge.
FALLBACK = {
    "greek": ["Athena", "Hermes", "Apollo", "Hephaestus", "Artemis", "Prometheus", "Demeter", "Ares", "Iris", "Hestia"],
    "norse": ["Odin", "Freya", "Thor", "Heimdall", "Frigg", "Bragi", "Idun", "Tyr", "Skadi", "Baldur"],
    "scientists": ["Curie", "Turing", "Lovelace", "Tesla", "Darwin", "Hopper", "Faraday", "Noether", "Feynman", "Franklin"],
}


def theme_hint(theme, custom=""):
    if theme == "custom":
        return custom.strip()[:80]
    return next((t["hint"] for t in THEMES if t["id"] == theme), "")


def clean(name):
    name = re.sub(r"[^\w '\-.]", "", str(name or "")).strip().strip(".")
    name = re.sub(r"\s+", " ", name)
    return name[:28]


def unique(name, taken):
    low = {t.lower() for t in taken}
    if name.lower() not in low:
        return name
    n = 2
    while f"{name} {n}".lower() in low:
        n += 1
    return f"{name} {n}"


def suggest(theme, custom, title, job, taken):
    """A fitting name for a new agent, or its job title when the theme is plain titles."""
    hint = theme_hint(theme, custom)
    if theme == "jobs" or not hint:
        return unique(title, taken)
    if os.environ.get("LIGHTHOUSE_MOCK") == "1":
        return unique(f"{hint.split()[0].title()} {title}", taken)
    prompt = (f"Pick one name for an AI teammate whose job is \"{title}\" ({job}). The name must come from: {hint}. "
              f"Choose a character whose personality or skills match the job. Do not use any of these names: "
              f"{', '.join(taken) or 'none'}. Reply with only the name, nothing else.")
    for cli in ("claude", "codex"):
        if not providers.signin(cli)["ok"]:
            continue
        try:
            with tempfile.TemporaryDirectory() as tmp:
                run = providers.runner(cli)
                out = run(prompt, tmp, model="haiku" if cli == "claude" else "", access="safe")
            name = clean(out["text"].strip().splitlines()[0] if out["text"].strip() else "")
            if name and len(name.split()) <= 4:
                return unique(name, taken)
        except (providers.ProviderError, OSError):
            continue
    for n in FALLBACK.get(theme, []):
        if n.lower() not in {t.lower() for t in taken}:
            return n
    return unique(title, taken)
