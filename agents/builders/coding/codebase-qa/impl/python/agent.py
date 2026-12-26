from __future__ import annotations
from typing import Any
from agents_for_everything.runner import AgentExecutionHelper, BaseAgentImplementation

_NOT_FOUND = "No matching code found."


class CodebaseQAAgent(BaseAgentImplementation):
    def run(self, input_data: dict[str, Any], runner: AgentExecutionHelper) -> dict[str, Any]:
        docs = [{"title": f.get("path", "file"), "content": f.get("content", "")} for f in input_data.get("files", [])]
        live = runner.provider.config.name != "mock"
        res = runner.call_agent("search/semantic-search", {"query": input_data["question"], "documents": docs, "top_k": 3 if live else 2})
        matches = [m for m in res.get("matches", []) if m.get("score", 0) > 0]
        if not live:
            refs = [m["title"] for m in matches]
            return {"answer": matches[0]["content"][:200] if refs else _NOT_FOUND, "files_referenced": refs}
        if not matches:
            return {"answer": _NOT_FOUND, "files_referenced": []}
        files = [{"path": m["title"], "content": m["content"]} for m in matches]
        out = runner.complete({"question": input_data["question"], "files": files})
        paths = {f["path"] for f in files}
        # Only files that were retrieved can be cited, in the order the model gave them.
        refs = list(dict.fromkeys(str(p).strip() for p in out.get("files_referenced") or [] if str(p).strip() in paths))
        return {"answer": str(out.get("answer") or "").strip() or _NOT_FOUND, "files_referenced": refs}
