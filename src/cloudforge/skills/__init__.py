"""Skills: instruction bundles (SKILL.md) discovered from built-in, user and project scopes.

Precedence: project > user > builtin (same name => higher scope wins).
Skills are text only. They cannot grant permissions or change policy.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

from cloudforge.cloud import active_clouds
from cloudforge.config.settings import Settings, home_dir

NAME_RE = re.compile(r"^[a-z0-9][a-z0-9-]{1,40}$")
MAX_SKILL_CHARS = 20_000
SCOPE_ORDER = {"builtin": 0, "user": 1, "project": 2}
STOP = set("the a an and or of to in on for with this that is are be it as at by from into my your our how what why please can you i we".split())  # fmt: skip

TEMPLATE = """---
name: {name}
description: {description}
keywords: [{keywords}]
allowed_tools: []
---

# {name}

{instructions}
"""


@dataclass
class Skill:
    name: str
    description: str
    instructions: str
    scope: str
    path: Path
    keywords: list[str] = field(default_factory=list)
    allowed_tools: list[str] = field(default_factory=list)
    cloud: str = "any"  # any | aws | azure | gcp - a skill for one cloud is only offered when that cloud is in play
    enabled: bool = True
    problems: list[str] = field(default_factory=list)


def _parse_list(v: str) -> list[str]:
    v = v.strip()
    if v.startswith("[") and v.endswith("]"):
        v = v[1:-1]
    return [x.strip().strip("'\"") for x in v.split(",") if x.strip()]


def parse_skill_md(text: str) -> tuple[dict[str, str], str]:
    """Parse simple ``key: value`` frontmatter delimited by ``---`` lines."""
    meta: dict[str, str] = {}
    lines = text.lstrip("\ufeff").splitlines()
    if not lines or lines[0].strip() != "---":
        return meta, text
    for i in range(1, len(lines)):
        if lines[i].strip() == "---":
            return meta, "\n".join(lines[i + 1 :]).strip()
        if ":" in lines[i]:
            k, v = lines[i].split(":", 1)
            meta[k.strip().lower()] = v.strip()
    return {}, text  # unterminated frontmatter


def load_skill(path: Path, scope: str) -> Skill:
    problems: list[str] = []
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        return Skill(path.parent.name, "", "", scope, path, problems=[f"cannot read: {exc}"])
    meta, body = parse_skill_md(text)
    name = meta.get("name", "")
    if not meta:
        problems.append("missing or unterminated frontmatter (--- ... ---)")
    if not NAME_RE.match(name):
        problems.append(f"invalid name '{name}' (use lowercase letters, digits, hyphens)")
    elif name != path.parent.name:
        problems.append(f"name '{name}' does not match folder '{path.parent.name}'")
    if not meta.get("description"):
        problems.append("missing description")
    if not body.strip():
        problems.append("empty instructions")
    if len(text) > MAX_SKILL_CHARS:
        problems.append(f"too large ({len(text)} > {MAX_SKILL_CHARS} chars)")
    return Skill(
        name=name or path.parent.name,
        description=meta.get("description", ""),
        instructions=body,
        scope=scope,
        path=path,
        keywords=_parse_list(meta.get("keywords", "")),
        allowed_tools=_parse_list(meta.get("allowed_tools", "")),
        cloud=meta.get("cloud", "any").strip().lower() or "any",
        problems=problems,
    )


def builtin_dir() -> Path:
    return Path(__file__).resolve().parent.parent / "builtin_skills"


def _tokens(text: str) -> set[str]:
    return {t for t in re.findall(r"[a-z0-9]+", text.lower()) if len(t) >= 3 and t not in STOP}


class SkillManager:
    def __init__(self, workspace: Path, settings: Settings, user_dir: Path | None = None, builtin: Path | None = None):
        self.workspace = workspace
        self.settings = settings
        self.dirs = {
            "builtin": builtin or builtin_dir(),
            "user": (user_dir or home_dir() / "skills"),
            "project": workspace / ".cloudforge" / "skills",
        }

    def discover(self, include_shadowed: bool = False) -> list[Skill]:
        found: dict[str, Skill] = {}
        shadowed: list[Skill] = []
        for scope in sorted(self.dirs, key=SCOPE_ORDER.get):  # type: ignore[arg-type]
            d = self.dirs[scope]
            if not d.is_dir():
                continue
            for md in sorted(d.glob("*/SKILL.md")):
                sk = load_skill(md, scope)
                sk.enabled = sk.name not in self.settings.disabled_skills
                if sk.name in found:
                    shadowed.append(found[sk.name])
                found[sk.name] = sk
        out = sorted(found.values(), key=lambda s: s.name)
        return out + shadowed if include_shadowed else out

    def get(self, name: str) -> Skill | None:
        return next((s for s in self.discover() if s.name == name), None)

    def select(self, goal: str, limit: int | None = None) -> list[tuple[Skill, int]]:
        """Score enabled, valid skills against the goal using metadata only (not full bodies)."""
        limit = self.settings.max_selected_skills if limit is None else limit
        goal_l = goal.lower()
        goal_t = _tokens(goal)
        active = active_clouds(self.settings, goal)
        scored: list[tuple[Skill, int]] = []
        for sk in self.discover():
            if not sk.enabled or sk.problems:
                continue
            if active and sk.cloud not in ("any", *active):
                continue  # e.g. an Azure skill is never offered for an AWS goal
            score = 0
            for kw in sk.keywords:
                k = kw.lower()
                if " " in k:
                    score += 4 if k in goal_l else 0
                elif k in goal_t or any(t.startswith(k) for t in goal_t if len(k) >= 4):
                    score += 3
            score += 2 * len(_tokens(sk.name.replace("-", " ")) & goal_t)
            score += len(_tokens(sk.description) & goal_t)
            if sk.name in active:
                score += 6  # the core skill ('aws', 'azure', 'gcp') of a named cloud always loads, even for a short prompt
            if score >= 3:
                scored.append((sk, score))
        scored.sort(key=lambda x: (-x[1], x[0].name))
        return scored[:limit]

    def validate(self) -> list[tuple[Skill, list[str]]]:
        return [(s, s.problems) for s in self.discover(include_shadowed=True)]

    def create(self, name: str, scope: str, description: str = "TODO: describe when to use this skill",
               instructions: str = "TODO: write instructions.", keywords: list[str] | None = None) -> Path:
        if not NAME_RE.match(name):
            raise ValueError("Skill name must be lowercase letters/digits/hyphens (2-41 chars).")
        if scope not in ("user", "project"):
            raise ValueError("scope must be 'user' or 'project'")
        target = self.dirs[scope] / name / "SKILL.md"
        if target.exists():
            raise FileExistsError(f"Skill already exists: {target}")
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(
            TEMPLATE.format(name=name, description=description.replace("\n", " "),
                            keywords=", ".join(keywords or []), instructions=instructions),
            encoding="utf-8",
        )  # fmt: skip
        return target
