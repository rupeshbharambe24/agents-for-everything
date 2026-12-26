from __future__ import annotations
from typing import Any
from agents_for_everything.runner import AgentExecutionHelper, BaseAgentImplementation


class RealtimeVoiceAgent(BaseAgentImplementation):
    def run(self, input_data: dict[str, Any], runner: AgentExecutionHelper) -> dict[str, Any]:
        locale = str(input_data.get("locale", "en"))
        barge_in = bool(input_data.get("barge_in", False))
        stt = runner.call_agent("voice/speech-to-text", {"audio": input_data["audio"], "locale": locale})
        cmd = runner.call_agent("voice/voice-command", {"transcript": stt["text"], "actions": ["answer_question", "fill_form", "stop"]})
        if runner.provider.config.name != "mock" and stt["text"].strip():
            out = runner.complete({"transcript": stt["text"], "action": cmd["action"], "locale": locale, "barge_in": barge_in})
            reply = str(out.get("reply_text") or "").strip() or stt["text"]
        else:
            reply = f"Heard ({cmd['action']}): {stt['text']}" if not barge_in else f"Switched on barge-in: {stt['text']}"
        tts = runner.call_agent("voice/text-to-speech", {"text": reply, "locale": locale})
        return {"reply_text": reply, "audio_uri": tts["audio_uri"], "interrupted": barge_in}
