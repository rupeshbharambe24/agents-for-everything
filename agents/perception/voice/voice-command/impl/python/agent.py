from __future__ import annotations
import re
from typing import Any
from agents_for_everything.runner import AgentExecutionHelper, BaseAgentImplementation


def _keyword_match(txt: str, actions: list[str]) -> tuple[str, float]:
    tokens = set(re.findall(r"[a-z0-9]+", txt.lower()))
    best, best_score = (actions[0] if actions else "unknown"), 0.0
    for act in actions:
        a_toks = set(re.findall(r"[a-z0-9]+", act.lower()))
        score = len(tokens & a_toks) / max(1, len(a_toks))
        if score > best_score:
            best, best_score = act, score
    return best, best_score


class VoiceCommandAgent(BaseAgentImplementation):
    def run(self, input_data: dict[str, Any], runner: AgentExecutionHelper) -> dict[str, Any]:
        transcript = str(input_data["transcript"])
        actions = [str(a) for a in input_data.get("actions", [])]
        best, best_score = _keyword_match(transcript, actions)
        if runner.provider.config.name != "mock" and actions and transcript.strip():
            out = runner.complete({"transcript": transcript, "actions": actions})
            picked = str(out.get("action") or "").strip()
            by_lower = {a.lower(): a for a in actions}
            # The model may only choose one of the declared actions; anything else falls back to keywords.
            if picked.lower() in by_lower:
                args = out.get("arguments") if isinstance(out.get("arguments"), dict) else {}
                try:
                    conf = min(1.0, max(0.0, float(out.get("confidence", 0.8))))
                except (TypeError, ValueError):
                    conf = 0.8
                return {"action": by_lower[picked.lower()], "arguments": {**args, "raw": transcript}, "confidence": round(conf, 2)}
        return {"action": best, "arguments": {"raw": transcript}, "confidence": round(max(0.4, best_score), 2)}
