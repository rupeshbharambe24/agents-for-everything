"""Tests for the `afe` CLI and repository validator."""

import contextlib
import io
import json
import shutil
import tempfile
import unittest
from pathlib import Path

from afe_cli.main import main
from agents_for_everything import find_repo_root


class CLITests(unittest.TestCase):
    def test_new_validate_add_export_and_search(self) -> None:
        real_root = find_repo_root()
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            shutil.copytree(real_root / "spec", root / "spec")
            shutil.copytree(real_root / "templates", root / "templates")
            (root / "agents").mkdir()
            (root / "teams").mkdir()
            (root / "recipes").mkdir()

            rc_new = main(
                [
                    "--repo-root",
                    str(root),
                    "new",
                    "--tier",
                    "atomic",
                    "--category",
                    "text",
                    "--slug",
                    "demo-cleaner",
                    "--name",
                    "Demo Cleaner",
                ]
            )
            self.assertEqual(rc_new, 0)
            self.assertTrue((root / "agents" / "information" / "text" / "demo-cleaner" / "agent.yaml").exists())

            rc_val = main(["--repo-root", str(root), "validate"])
            self.assertEqual(rc_val, 0)

            rc_search = main(["--repo-root", str(root), "search", "cleaner"])
            self.assertEqual(rc_search, 0)

            rc_info = main(["--repo-root", str(root), "info", "text/demo-cleaner"])
            self.assertEqual(rc_info, 0)

            rc_add = main(["--repo-root", str(root), "add", "text/demo-cleaner", "--dest", str(root / "copied")])
            self.assertEqual(rc_add, 0)
            self.assertTrue((root / "copied" / "text" / "demo-cleaner" / "agent.yaml").exists())

            rc_export = main(
                [
                    "--repo-root",
                    str(root),
                    "export",
                    "text/demo-cleaner",
                    "--as",
                    "a2a",
                    "--out",
                    str(root / "out"),
                ]
            )
            self.assertEqual(rc_export, 0)
            self.assertTrue((root / "out" / "demo-cleaner.agent-card.json").exists())

            rc_export_all = main(
                [
                    "--repo-root",
                    str(root),
                    "export",
                    "--all",
                    "--as",
                    "subagent",
                    "--out",
                    str(root / "out_all"),
                ]
            )
            self.assertEqual(rc_export_all, 0)
            self.assertTrue((root / "out_all" / "text" / "demo-cleaner.md").exists())
            self.assertTrue((root / "out_all" / "text" / "demo-cleaner.toml").exists())

            rc_test = main(["--repo-root", str(root), "test", "text/demo-cleaner"])
            self.assertEqual(rc_test, 0)

            rc_verify = main(["--repo-root", str(root), "verify", "text/demo-cleaner"])
            self.assertEqual(rc_verify, 0)

            migrated_dir = root / "migrated" / "information" / "text" / "demo-cleaner"
            rc_migrate = main(
                [
                    "--repo-root",
                    str(root),
                    "migrate",
                    "text/demo-cleaner",
                    "--out",
                    str(migrated_dir),
                ]
            )
            self.assertEqual(rc_migrate, 0)
            self.assertIn("apiVersion: afe/v2", (migrated_dir / "agent.yaml").read_text(encoding="utf-8"))
            rc_verify_v2 = main(["--repo-root", str(root), "verify", str(migrated_dir), "--skip-evals"])
            self.assertEqual(rc_verify_v2, 0)


class MaturityCommandTests(unittest.TestCase):
    """`afe validate` warns on duplicate-padded cases; `afe maturity` shows what's missing (#15, #17)."""

    def _repo(self, tmp: str) -> Path:
        real_root = find_repo_root()
        root = Path(tmp)
        shutil.copytree(real_root / "spec", root / "spec")
        shutil.copytree(real_root / "templates", root / "templates")
        for folder in ("agents", "teams", "recipes"):
            (root / folder).mkdir()
        for slug in ("padded", "close"):
            rc = main(["--repo-root", str(root), "new", "--tier", "atomic", "--category", "text", "--slug", slug])
            self.assertEqual(rc, 0)
        return root

    def _set(self, root: Path, slug: str, maturity: str, distinct: int, copies: int) -> None:
        agent_dir = root / "agents" / "information" / "text" / slug
        yaml_path = agent_dir / "agent.yaml"
        yaml_path.write_text(
            yaml_path.read_text(encoding="utf-8").replace("maturity: spec", f"maturity: {maturity}"),
            encoding="utf-8",
        )
        lines = [
            json.dumps({"id": f"{slug}-{n}-{i}", "input": {"text": f"case {i}"}, "expect_non_empty": ["result"]})
            for n in range(copies)
            for i in range(distinct)
        ]
        (agent_dir / "evals" / "cases.jsonl").write_text("\n".join(lines) + "\n", encoding="utf-8")

    def _run(self, *argv: str) -> tuple[int, str, str]:
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            rc = main(list(argv))
        return rc, out.getvalue(), err.getvalue()

    def test_validate_warns_and_maturity_reports(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = self._repo(tmp)
            self._set(root, "padded", "prototype", distinct=2, copies=5)  # 10 lines, 2 distinct
            self._set(root, "close", "prototype", distinct=48, copies=1)

            rc, out, err = self._run("--repo-root", str(root), "validate")
            self.assertEqual(rc, 0)
            self.assertIn("with 1 warning(s)", out)
            self.assertIn("agents/information/text/padded/evals/cases.jsonl", err)
            self.assertIn("found 2 (10 lines, 2 distinct)", err)
            self.assertNotIn("text/close/", err)

            rc, out, _ = self._run("--repo-root", str(root), "maturity", "--next", "beta", "--json")
            self.assertEqual(rc, 0)
            reports = json.loads(out)
            # Sorted by how little is missing: "close" needs 2 cases, "padded" needs 48.
            self.assertEqual([r["id"] for r in reports], ["text/close", "text/padded"])
            self.assertEqual(reports[0]["missing"], ["2 more distinct offline cases", "1 more implementation or adapter"])
            padded = reports[1]["cases"]
            self.assertEqual((padded["lines"], padded["distinct"], padded["offline"]), (10, 2, 2))
            self.assertEqual(len(padded["duplicates"]), 8)

            rc, out, _ = self._run("--repo-root", str(root), "maturity", "text/padded")
            self.assertEqual(rc, 0)
            self.assertIn("prototype (current)", out)
            self.assertIn("8 more distinct offline cases", out)

            rc, _, err = self._run("--repo-root", str(root), "maturity", "text/missing")
            self.assertEqual(rc, 1)
            self.assertIn("unknown agent", err)


if __name__ == "__main__":
    unittest.main()
