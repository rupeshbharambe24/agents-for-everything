from __future__ import annotations
from typing import Any
from agents_for_everything.providers.base import inline_image
from agents_for_everything.runner import AgentExecutionHelper, BaseAgentImplementation


def _blocks(out: dict[str, Any], text: str) -> list[dict[str, Any]]:
    blocks = []
    for b in out.get("blocks") or []:
        if isinstance(b, dict) and str(b.get("text") or "").strip():
            item: dict[str, Any] = {"text": str(b["text"]).strip()}
            box = b.get("bbox")
            if isinstance(box, list) and len(box) == 4 and all(isinstance(v, (int, float)) and not isinstance(v, bool) for v in box):
                item["bbox"] = box
            blocks.append(item)
    return blocks or [{"text": line.strip()} for line in text.splitlines() if line.strip()]


class OCRAgent(BaseAgentImplementation):
    def run(self, input_data: dict[str, Any], runner: AgentExecutionHelper) -> dict[str, Any]:
        image = input_data["image"]
        # Live, a vision model reads an inline image (base64 or a data: URI) itself. Images given
        # only as a remote or file URI, and model answers with no text, go to the afe/ocr tool.
        # The image's text_hint is never shown to the model.
        if runner.provider.config.name != "mock" and inline_image(image) is not None:
            out = runner.complete({"task": "Transcribe all text in the attached image."}, images=[image])
            text = out.get("text") if isinstance(out.get("text"), str) else ""
            if text.strip():
                return {"text": text.strip(), "blocks": _blocks(out, text)}
        return runner.call_tool("afe/ocr", {"image": image})
