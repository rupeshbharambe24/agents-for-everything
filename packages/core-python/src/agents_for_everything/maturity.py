"""Maturity bars from spec/SPEC.md, and what each agent still needs to reach a level.

Levels run ``spec -> prototype -> beta -> stable``:

* ``prototype``: at least 10 distinct eval cases that pass.
* ``beta``: at least 50 distinct passing cases, 2+ implementations or adapters, and a
  ``SAFETY_REVIEW.md`` for S3/S4 agents.
* ``stable``: the beta bar, plus use in at least one recipe. (The "3 months without a
  breaking change" rule can't be checked from the files, so it isn't checked here.)

"Passing" is counted without calling a model: only cases that run offline (no
``live_only`` flag) count, because those are the ones CI runs on every change.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .manifest import discover_agents, discover_recipes, discover_teams
from .models import AgentManifest

LEVELS: tuple[str, ...] = ("spec", "prototype", "beta", "stable")
CASE_BARS: dict[str, int] = {"prototype": 10, "beta": 50, "stable": 50}
IMPLEMENTATION_BARS: dict[str, int] = {"beta": 2, "stable": 2}
REVIEWED_SAFETY_LEVELS = frozenset({"S3", "S4"})


def case_identity(case: dict[str, Any]) -> str:
    """Return what a case tests: its input and its checks.

    ``id``, ``locale``, ``tags`` and ``live_only`` are labels, so two cases that differ
    only in those are duplicates. Empty checks (``"expected": {}``) count as no check.
    """
    kept: dict[str, Any] = {}
    for key, value in case.items():
        if key not in ("input", "auto_approve", "expected") and not key.startswith("expect_"):
            continue
        if value is None or value is False or (isinstance(value, (str, list, dict)) and not value):
            continue
        kept[key] = value
    return json.dumps(kept, sort_keys=True, ensure_ascii=False)


@dataclass(frozen=True, slots=True)
class EvalCaseCounts:
    """Case counts for one `evals/cases.jsonl` file."""

    lines: int
    """Non-blank lines, as the old line-count check saw them."""
    distinct: int
    """Distinct cases (see `case_identity`)."""
    offline: int
    """Distinct cases that run offline, i.e. without ``live_only``."""
    duplicates: tuple[tuple[str, str], ...] = ()
    """``(case id, id of the earlier case it repeats)`` for every duplicate."""


def count_eval_cases(cases_path: Path) -> EvalCaseCounts:
    """Count lines, distinct cases and distinct offline cases in a JSONL file.

    Lines that aren't JSON objects with an ``input`` are counted as lines only;
    `validate_agent_dir` reports them as errors.
    """
    if not cases_path.exists():
        return EvalCaseCounts(0, 0, 0)
    first_id: dict[str, str] = {}
    offline: set[str] = set()
    duplicates: list[tuple[str, str]] = []
    lines = 0
    for line in cases_path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        lines += 1
        try:
            case = json.loads(line)
        except json.JSONDecodeError:
            continue
        if not isinstance(case, dict) or "input" not in case:
            continue
        key = case_identity(case)
        case_id = str(case.get("id", f"line {lines}"))
        if key in first_id:
            duplicates.append((case_id, first_id[key]))
        else:
            first_id[key] = case_id
        if not case.get("live_only"):
            offline.add(key)
    return EvalCaseCounts(lines, len(first_id), len(offline), tuple(duplicates))


def describe_case_shortfall(maturity: str, counts: EvalCaseCounts) -> str | None:
    """Explain why an agent's cases are below its maturity bar, or return None if they aren't."""
    bar = CASE_BARS.get(maturity)
    if bar is None or counts.offline >= bar:
        return None
    live_only = counts.distinct - counts.offline
    detail = f"{counts.lines} lines, {counts.distinct} distinct"
    if live_only:
        detail += f", {live_only} of those only run live"
    return (
        f"maturity {maturity!r} needs >= {bar} distinct cases that run offline, "
        f"found {counts.offline} ({detail})"
    )


def implementations(agent_dir: Path) -> list[str]:
    """List an agent's implementations: `impl/<lang>/` folders and each `impl/adapters/<name>/`."""
    impl_dir = agent_dir / "impl"
    if not impl_dir.is_dir():
        return []
    found: list[str] = []
    for child in sorted(p for p in impl_dir.iterdir() if p.is_dir()):
        if child.name == "adapters":
            found.extend(
                f"adapter:{a.name}" for a in sorted(child.iterdir()) if a.is_dir() and any(a.iterdir())
            )
        elif any(child.iterdir()):
            found.append(child.name)
    return found


def recipes_using(repo_root: Path) -> dict[str, list[str]]:
    """Map agent ID to the recipes that use it, directly or through one of their teams."""
    teams = discover_teams(repo_root)
    used: dict[str, list[str]] = {}
    for recipe_id, recipe in sorted(discover_recipes(repo_root).items()):
        agent_ids = set(recipe.agents)
        for team_id in recipe.teams:
            team = teams.get(team_id)
            if team is not None:
                agent_ids.update(team.members)
                agent_ids.add(team.entry)
        for agent_id in agent_ids:
            used.setdefault(agent_id, []).append(recipe_id)
    return used


@dataclass(slots=True)
class MaturityReport:
    """Where one agent stands against a maturity level."""

    agent_id: str
    family: str
    maturity: str
    safety_level: str
    cases: EvalCaseCounts
    implementations: list[str]
    safety_review: bool | None
    """True/False for S3/S4 agents; None when no review is required."""
    recipes: list[str]
    target: str | None
    """The level checked: the next one up, or the current one if the agent falls short of it."""
    missing: list[str] = field(default_factory=list)
    cases_needed: int = 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.agent_id,
            "family": self.family,
            "maturity": self.maturity,
            "safety_level": self.safety_level,
            "cases": {
                "lines": self.cases.lines,
                "distinct": self.cases.distinct,
                "offline": self.cases.offline,
                "duplicates": [{"id": dup, "repeats": orig} for dup, orig in self.cases.duplicates],
            },
            "implementations": self.implementations,
            "safety_review": self.safety_review,
            "recipes": self.recipes,
            "target": self.target,
            "missing": self.missing,
        }


def _missing_for(
    level: str,
    counts: EvalCaseCounts,
    impls: list[str],
    safety_level: str,
    has_review: bool,
    recipes: list[str],
) -> tuple[list[str], int]:
    missing: list[str] = []
    cases_needed = max(0, CASE_BARS.get(level, 0) - counts.offline)
    if cases_needed:
        noun = "case" if cases_needed == 1 else "cases"
        missing.append(f"{cases_needed} more distinct offline {noun}")
    impls_needed = max(0, IMPLEMENTATION_BARS.get(level, 0) - len(impls))
    if impls_needed:
        noun = "implementation" if impls_needed == 1 else "implementations"
        missing.append(f"{impls_needed} more {noun} or adapter")
    if level in ("beta", "stable") and safety_level in REVIEWED_SAFETY_LEVELS and not has_review:
        missing.append(f"SAFETY_REVIEW.md ({safety_level})")
    if level == "stable" and not recipes:
        missing.append("use in a recipe")
    return missing, cases_needed


def assess_agent(
    manifest: AgentManifest,
    target: str | None = None,
    recipes: list[str] | None = None,
) -> MaturityReport:
    """Check an agent against ``target``, or against the next level up when ``target`` is None.

    With no target, an agent that falls short of its own level is checked against that
    level instead, since that is what it needs first.
    """
    if manifest.directory is None:
        raise ValueError(f"{manifest.id}: manifest has no directory")
    agent_dir = manifest.directory
    counts = count_eval_cases(agent_dir / "evals" / "cases.jsonl")
    impls = implementations(agent_dir)
    has_review = (agent_dir / "SAFETY_REVIEW.md").exists()
    recipes = sorted(recipes or [])
    safety_review = has_review if manifest.safety_level in REVIEWED_SAFETY_LEVELS else None

    def check(level: str) -> tuple[list[str], int]:
        return _missing_for(level, counts, impls, manifest.safety_level, has_review, recipes)

    current = manifest.maturity if manifest.maturity in LEVELS else "spec"
    if target is None:
        missing, needed = check(current) if current != "spec" else ([], 0)
        if missing:
            target = current
        else:
            index = LEVELS.index(current)
            target = LEVELS[index + 1] if index + 1 < len(LEVELS) else None
            missing, needed = check(target) if target else ([], 0)
    else:
        if target not in LEVELS:
            raise ValueError(f"unknown maturity level {target!r}; choose from {', '.join(LEVELS)}")
        missing, needed = check(target)

    return MaturityReport(
        agent_id=manifest.id,
        family=manifest.family,
        maturity=manifest.maturity,
        safety_level=manifest.safety_level,
        cases=counts,
        implementations=impls,
        safety_review=safety_review,
        recipes=recipes,
        target=target,
        missing=missing,
        cases_needed=needed,
    )


def assess_repository(
    repo_root: Path,
    target: str | None = None,
    agent_id: str | None = None,
    family: str | None = None,
) -> list[MaturityReport]:
    """Assess every agent (or one agent, or one family).

    With a ``target``, only agents below that level are returned, sorted by how little
    they are missing. Without one, agents come back in ID order.
    """
    agents = discover_agents(repo_root)
    if agent_id is not None:
        if agent_id not in agents:
            raise KeyError(f"unknown agent {agent_id!r}")
        selected = [agents[agent_id]]
    else:
        selected = [m for _, m in sorted(agents.items()) if family is None or m.family == family]
    used = recipes_using(repo_root)
    reports = [assess_agent(m, target, used.get(m.id, [])) for m in selected]
    if target is not None and agent_id is None:
        rank = LEVELS.index(target)
        reports = [
            r for r in reports if LEVELS.index(r.maturity if r.maturity in LEVELS else "spec") < rank
        ]
        reports.sort(key=lambda r: (len(r.missing), r.cases_needed, r.agent_id))
    return reports
