"""Agent names that follow themes you pick (comics, films, myths…). The AI picks a fitting name for each job.

You can pick several themes and write up to three of your own; each new agent gets a name from one of them."""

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
    {"id": "startrek", "label": "Star Trek", "hint": "Star Trek characters"},
    {"id": "lotr", "label": "The Lord of the Rings", "hint": "characters from The Lord of the Rings"},
    {"id": "harrypotter", "label": "Harry Potter", "hint": "characters from Harry Potter"},
    {"id": "pixar", "label": "Pixar & Disney", "hint": "Pixar and Disney animated characters"},
    {"id": "anime", "label": "Anime", "hint": "well-known anime characters"},
    {"id": "games", "label": "Video games", "hint": "famous video game characters"},
    {"id": "films", "label": "Classic films", "hint": "famous characters from classic films"},
    {"id": "tv", "label": "TV series", "hint": "famous characters from TV series"},
    {"id": "detectives", "label": "Detectives", "hint": "famous fictional detectives"},
    {"id": "greek", "label": "Greek myths", "hint": "Greek gods, goddesses and heroes"},
    {"id": "norse", "label": "Norse myths", "hint": "Norse gods and figures from Norse mythology"},
    {"id": "egyptian", "label": "Egyptian myths", "hint": "Egyptian gods and goddesses"},
    {"id": "scientists", "label": "Scientists", "hint": "famous scientists and inventors"},
    {"id": "space", "label": "Space", "hint": "astronauts, space missions, stars and constellations"},
    {"id": "music", "label": "Music legends", "hint": "legendary musicians and bands"},
    {"id": "sports", "label": "Sports legends", "hint": "legendary athletes"},
]
MAX_CUSTOM = 3

# Used when no AI is signed in yet, for the themes that need no outside knowledge.
FALLBACK = {
    "greek": ["Athena", "Hermes", "Apollo", "Hephaestus", "Artemis", "Prometheus", "Demeter", "Ares", "Iris", "Hestia"],
    "norse": ["Odin", "Freya", "Thor", "Heimdall", "Frigg", "Bragi", "Idun", "Tyr", "Skadi", "Baldur"],
    "egyptian": ["Thoth", "Isis", "Horus", "Anubis", "Ra", "Bastet", "Ptah", "Maat", "Osiris", "Sekhmet"],
    "scientists": ["Curie", "Turing", "Lovelace", "Tesla", "Darwin", "Hopper", "Faraday", "Noether", "Feynman", "Franklin"],
    "space": ["Orion", "Vega", "Sirius", "Apollo", "Voyager", "Lyra", "Polaris", "Gemini", "Altair", "Cassini"],
}


def normalise(themes, custom):
    """Clean a theme selection: known ids only, 'jobs' on its own, up to three custom themes."""
    known = {t["id"] for t in THEMES}
    themes = [t for t in (themes if isinstance(themes, list) else [themes]) if t in known and t != "custom"]
    custom = [c.strip()[:60] for c in (custom if isinstance(custom, list) else [custom]) if str(c or "").strip()]
    custom = custom[:MAX_CUSTOM]
    if not themes and not custom:
        themes = ["jobs"]
    if custom or len(themes) > 1:
        themes = [t for t in themes if t != "jobs"]
    return list(dict.fromkeys(themes)), custom


def hints(themes, custom):
    themes, custom = normalise(themes, custom)
    out = [t["hint"] for t in THEMES if t["id"] in themes and t["hint"]]
    return out + custom


def theme_hint(themes, custom=None):
    """One readable line for prompts, e.g. 'Marvel Comics heroes and characters, or Star Wars characters'."""
    return ", or ".join(hints(themes, custom or []))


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


def suggest(themes, custom, title, job, taken):
    """A fitting name for a new agent, or its job title when you chose plain titles."""
    hs = hints(themes, custom)
    if not hs:
        return unique(title, taken)
    if os.environ.get("LIGHTHOUSE_MOCK") == "1":
        return unique(f"{hs[len(taken) % len(hs)].split()[0].title()} {title}", taken)
    choice = hs[0] if len(hs) == 1 else "any one of these: " + "; ".join(hs)
    prompt = (f"Pick one name for an AI teammate whose job is \"{title}\" ({job}). The name must come from "
              f"{choice}. Choose a character or person whose personality or skills match the job"
              f"{' (pick whichever of the themes fits the job best, and vary them across the team)' if len(hs) > 1 else ''}. "
              f"Do not use any of these names: {', '.join(taken) or 'none'}. Reply with only the name, nothing else.")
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
    picked, _ = normalise(themes, custom)
    for t in picked:
        for n in FALLBACK.get(t, []):
            if n.lower() not in {x.lower() for x in taken}:
                return n
    return unique(title, taken)


def suggest_many(themes, custom, title, job, taken, n=5, avoid=()):
    """Several fitting names to choose from (at least three when the AI is reachable)."""
    hs = hints(themes, custom)
    skip = {t.lower() for t in [*taken, *avoid]}
    if not hs:
        return [unique(title, taken)]
    if os.environ.get("LIGHTHOUSE_MOCK") == "1":
        out, i = [], len(avoid)
        while len(out) < n:
            name = f"{hs[i % len(hs)].split()[0].title()} {title} {i + 1}"
            if name.lower() not in skip:
                out.append(name)
            i += 1
        return out
    prompt = (f"Suggest {n + 2} different names for an AI teammate whose job is \"{title}\" ({job}). Each name must "
              f"come from {'any of these: ' + '; '.join(hs) if len(hs) > 1 else hs[0]}. Pick characters or people whose "
              f"personality or skills match the job{', mixing the themes' if len(hs) > 1 else ''}. Do not use any of "
              f"these names: {', '.join(sorted(skip)) or 'none'}. Reply with one name per line and nothing else.")
    for cli in ("claude", "codex"):
        if not providers.signin(cli)["ok"]:
            continue
        try:
            with tempfile.TemporaryDirectory() as tmp:
                out = providers.runner(cli)(prompt, tmp, model="haiku" if cli == "claude" else "", access="safe")
        except (providers.ProviderError, OSError):
            continue
        names = []
        for line in out["text"].splitlines():
            name = clean(re.sub(r"^\s*(\d+[.)]|[-*•])\s*", "", line))
            if name and len(name.split()) <= 4 and name.lower() not in skip and name.lower() not in {x.lower() for x in names}:
                names.append(name)
        if len(names) >= 3:
            return names[:n]
    picked, _ = normalise(themes, custom)
    pool = [x for t in picked for x in FALLBACK.get(t, []) if x.lower() not in skip]
    return pool[:n] or [unique(title, taken)]


def write_profile(name, title, job, lead=False, theme=""):
    """A short profile that makes the agent who it is. Written by the AI; a plain template if none is ready."""
    fallback = (f"## Who {name} is\n{name} is the team's {title}. {job}\n\n"
                f"## Responsibilities\n- {job or 'Work that matches the job title'}\n- Keep notes and skills up to date\n\n"
                f"## How {name} works\n- Reads their skills before starting\n- Explains results in plain, simple English\n"
                f"{'- Plans goals and shares the work across the team' + chr(10) if lead else ''}\n"
                f"## Never without asking\n- Delete data, restart or reconfigure services, or spend money\n- Share passwords or private details")
    if os.environ.get("LIGHTHOUSE_MOCK") == "1":
        return fallback
    prompt = (f"Write a short profile for {name}, the {title} in a small AI team that helps one person with their home "
              f"lab and projects. Their job: {job}.{' They are the Lead: they plan goals and hand work to the team.' if lead else ''}"
              f"{' Their name comes from ' + theme + '; give them a light touch of that personality, but keep it professional.' if theme and name.lower() != title.lower() else ''}\n"
              "Use exactly these markdown headings: '## Who {name} is' (two sentences), '## Responsibilities' (3-5 bullets), "
              "'## How {name} works' (3-5 bullets), '## Never without asking' (2-4 bullets: risky or irreversible actions). "
              "Plain, simple English. Under 170 words. Reply with only the profile.").replace("{name}", name)
    for cli in ("claude", "codex"):
        if not providers.signin(cli)["ok"]:
            continue
        try:
            with tempfile.TemporaryDirectory() as tmp:
                out = providers.runner(cli)(prompt, tmp, model="haiku" if cli == "claude" else "", access="safe")
            text = out["text"].strip()
            if "##" in text and len(text) > 80:
                return text[text.index("##"):][:3000]
        except (providers.ProviderError, OSError):
            continue
    return fallback


def draft_agent(title, hint=""):
    """A starting point for a new agent from its job title: what they do, a model level, review, and a profile."""
    import json as _json
    title = title.strip() or "Assistant"
    coding = bool(re.search(r"develop|engineer|code|program|script|devops|automation", f"{title} {hint}", re.I))
    fallback = {"job": hint.strip() or f"Handles {title.lower()} work for the team",
                "model": "best" if coding else "balanced", "review": coding, "profile": ""}
    if os.environ.get("LIGHTHOUSE_MOCK") == "1":
        fallback["job"] = hint.strip() or f"Takes care of everything a {title} does"
        return fallback
    prompt = (f"Draft a new AI teammate for a small team that helps one person with their home lab and projects.\n"
              f"Job title: {title}\n{('Notes from the person: ' + hint) if hint.strip() else ''}\n"
              "Reply with only JSON, no other text, with these keys:\n"
              '"job": one plain sentence saying what they do (under 25 words);\n'
              '"model": "best" for hard work like code or system changes, "balanced" for normal work, "fast" for quick simple lookups;\n'
              '"review": true if they write code or change systems, so a teammate should check their work, else false;\n'
              '"profile": markdown with exactly these headings: "## Who they are" (two sentences), "## Responsibilities" '
              '(3-5 bullets), "## How they work" (3-5 bullets), "## Never without asking" (2-4 bullets). Plain simple '
              "English, under 160 words.")
    for cli in ("claude", "codex"):
        if not providers.signin(cli)["ok"]:
            continue
        try:
            with tempfile.TemporaryDirectory() as tmp:
                out = providers.runner(cli)(prompt, tmp, model="haiku" if cli == "claude" else "low", access="readonly")
            text = out["text"]
            data = _json.loads(text[text.index("{"):text.rindex("}") + 1])
            return {"job": str(data.get("job") or fallback["job"])[:300],
                    "model": data.get("model") if data.get("model") in ("best", "balanced", "fast") else fallback["model"],
                    "review": bool(data.get("review", coding)), "profile": str(data.get("profile") or "")[:3000]}
        except (providers.ProviderError, OSError, ValueError):
            continue
    return fallback
