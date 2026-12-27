"""Tests for distinct eval-case counting and maturity checks (#15, #17)."""

import json
import tempfile
import unittest
from pathlib import Path

from agents_for_everything import AgentManifest, assess_agent, count_eval_cases
from agents_for_everything.maturity import case_identity, describe_case_shortfall, implementations


def _write_cases(path: Path, cases: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(json.dumps(c) + "\n" for c in cases), encoding="utf-8")


def _manifest(agent_dir: Path, maturity: str, safety_level: str = "S1") -> AgentManifest:
    return AgentManifest(
        id="text/demo",
        name="Demo",
        version="0.1.0",
        family="information",
        category="text",
        tier="atomic",
        maturity=maturity,
        priority="P1",
        license="Apache-2.0",
        summary="demo",
        purpose="demo",
        pattern="augmented-llm",
        autonomy="L1",
        input_schema_path="schemas/input.schema.json",
        output_schema_path="schemas/output.schema.json",
        safety_level=safety_level,
        directory=agent_dir,
    )


def _distinct_cases(n: int, start: int = 0) -> list[dict]:
    return [{"id": f"c-{i}", "input": {"text": f"case {i}"}, "expected": {"ok": True}} for i in range(start, start + n)]


class CaseCountTests(unittest.TestCase):
    def test_duplicates_and_labels_do_not_count(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "cases.jsonl"
            base = {"input": {"text": "refund window?"}, "expected": {"supported": True}}
            _write_cases(
                path,
                [
                    {"id": "a", **base},
                    {"id": "a-copy", **base},
                    {"id": "a-hi", "locale": "hi-IN", "tags": ["copy"], **base},
                    # The same input with a different check is a different case.
                    {"id": "b", "input": base["input"], "expect_contains": {"answer": "30"}},
                    {"id": "c", "input": {"text": "other"}, "expected": {"supported": False}},
                ],
            )
            counts = count_eval_cases(path)
        self.assertEqual(counts.lines, 5)
        self.assertEqual(counts.distinct, 3)
        self.assertEqual(counts.offline, 3)
        self.assertEqual(counts.duplicates, (("a-copy", "a"), ("a-hi", "a")))

    def test_live_only_cases_are_distinct_but_not_offline(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "cases.jsonl"
            cases = _distinct_cases(3)
            cases[2]["live_only"] = True
            _write_cases(path, cases)
            counts = count_eval_cases(path)
        self.assertEqual((counts.lines, counts.distinct, counts.offline), (3, 3, 2))

    def test_empty_checks_match_missing_checks(self) -> None:
        self.assertEqual(
            case_identity({"id": "x", "input": {"a": 1}, "expected": {}, "auto_approve": False}),
            case_identity({"id": "y", "input": {"a": 1}}),
        )

    def test_blank_and_broken_lines(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "cases.jsonl"
            path.write_text('{"id": "a", "input": {}}\n\n   \nnot json\n[1, 2]\n', encoding="utf-8")
            counts = count_eval_cases(path)
            missing = count_eval_cases(Path(tmp) / "absent.jsonl")
        self.assertEqual((counts.lines, counts.distinct), (3, 1))
        self.assertEqual((missing.lines, missing.distinct, missing.offline), (0, 0, 0))

    def test_shortfall_message(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "cases.jsonl"
            cases = _distinct_cases(12) + _distinct_cases(12)  # every case twice
            for case in cases[:4]:
                case["live_only"] = True
            _write_cases(path, cases)
            counts = count_eval_cases(path)
        # c-0..c-3 also appear without live_only, so all 12 still run offline.
        self.assertIsNone(describe_case_shortfall("prototype", counts))
        message = describe_case_shortfall("beta", counts)
        self.assertIsNotNone(message)
        self.assertIn(">= 50 distinct cases that run offline, found 12", message)
        self.assertIn("24 lines, 12 distinct", message)
        self.assertIsNone(describe_case_shortfall("spec", counts))


class AssessAgentTests(unittest.TestCase):
    def _agent(self, root: Path, cases: list[dict], impls: tuple[str, ...] = ("python",)) -> Path:
        agent_dir = root / "agents" / "information" / "text" / "demo"
        _write_cases(agent_dir / "evals" / "cases.jsonl", cases)
        for impl in impls:
            target = agent_dir / "impl" / impl
            target.mkdir(parents=True)
            (target / "agent.py").write_text("", encoding="utf-8")
        return agent_dir

    def test_prototype_ready_for_beta(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            agent_dir = self._agent(Path(tmp), _distinct_cases(50), ("python", "typescript"))
            report = assess_agent(_manifest(agent_dir, "prototype"))
        self.assertEqual(report.target, "beta")
        self.assertEqual(report.missing, [])
        self.assertIsNone(report.safety_review)

    def test_missing_for_beta(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cases = _distinct_cases(30) + _distinct_cases(10)  # 10 duplicates
            agent_dir = self._agent(Path(tmp), cases)
            report = assess_agent(_manifest(agent_dir, "prototype", "S3"), target="beta")
        self.assertEqual(report.cases_needed, 20)
        self.assertEqual(
            report.missing,
            ["20 more distinct offline cases", "1 more implementation or adapter", "SAFETY_REVIEW.md (S3)"],
        )
        self.assertFalse(report.safety_review)

    def test_agent_short_of_its_own_level_is_checked_against_it(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            agent_dir = self._agent(Path(tmp), _distinct_cases(24) * 3, ("python", "typescript"))
            report = assess_agent(_manifest(agent_dir, "beta"))
        self.assertEqual(report.target, "beta")
        self.assertEqual(report.missing, ["26 more distinct offline cases"])

    def test_beta_agent_needs_a_recipe_for_stable(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            agent_dir = self._agent(Path(tmp), _distinct_cases(50), ("python", "typescript"))
            (agent_dir / "SAFETY_REVIEW.md").write_text("ok", encoding="utf-8")
            without = assess_agent(_manifest(agent_dir, "beta", "S4"))
            used = assess_agent(_manifest(agent_dir, "beta", "S4"), recipes=["demo-recipe"])
            stable = assess_agent(_manifest(agent_dir, "stable", "S4"), recipes=["demo-recipe"])
        self.assertEqual((without.target, without.missing), ("stable", ["use in a recipe"]))
        self.assertTrue(without.safety_review)
        self.assertEqual((used.target, used.missing), ("stable", []))
        self.assertEqual((stable.target, stable.missing), (None, []))

    def test_adapters_count_as_implementations(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            agent_dir = self._agent(Path(tmp), _distinct_cases(1))
            (agent_dir / "impl" / "adapters" / "crewai").mkdir(parents=True)
            (agent_dir / "impl" / "adapters" / "crewai" / "agent.py").write_text("", encoding="utf-8")
            (agent_dir / "impl" / "adapters" / "langgraph").mkdir()
            (agent_dir / "impl" / "empty").mkdir()
            found = implementations(agent_dir)
        self.assertEqual(found, ["adapter:crewai", "python"])

    def test_unknown_target(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            agent_dir = self._agent(Path(tmp), _distinct_cases(1))
            with self.assertRaises(ValueError):
                assess_agent(_manifest(agent_dir, "prototype"), target="gold")


if __name__ == "__main__":
    unittest.main()
