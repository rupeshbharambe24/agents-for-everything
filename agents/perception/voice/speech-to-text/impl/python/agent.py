from __future__ import annotations
import re
from typing import Any
from agents_for_everything.runner import AgentExecutionHelper, BaseAgentImplementation

# Transcription itself comes from the afe/stt server in every mode: a text model can't hear audio.
# What this agent adds is checking the transcript's language, since many STT servers simply
# echo the locale they were given.

_SCRIPTS = [  # Kana before Han, so Japanese isn't read as Chinese.
    ("hi", r"[\u0900-\u097F]"), ("bn", r"[\u0980-\u09FF]"), ("pa", r"[\u0A00-\u0A7F]"), ("gu", r"[\u0A80-\u0AFF]"),
    ("ta", r"[\u0B80-\u0BFF]"), ("te", r"[\u0C00-\u0C7F]"), ("kn", r"[\u0C80-\u0CFF]"), ("ml", r"[\u0D00-\u0D7F]"),
    ("ja", r"[\u3040-\u30FF]"), ("ko", r"[\uAC00-\uD7AF]"), ("zh", r"[\u4E00-\u9FFF]"), ("ar", r"[\u0600-\u06FF]"),
    ("ru", r"[\u0400-\u04FF]"),
]
_FUNCTION_WORDS = {
    "en": set("the and is are to of in my me i you it at on for with this that please what where how can".split()),
    "es": set("el la los las de del que y en un una por con para es mi mis me necesito quiero cuanto antes dónde donde está qué cómo gracias".split()),
    "fr": set("le la les de des du et je tu il elle un une est à au aux pour avec voudrais bonjour bonsoir merci où".split()),
    "de": set("der die das und ist ich du er sie es ein eine nicht wo wie zu mit für bitte nächste danke".split()),
    "pt": set("o os as de do da em um uma para com não você eu obrigado obrigada onde".split()),
    "it": set("il lo gli di che e è un una per con non io sono dove grazie vorrei".split()),
}
# A script shared by several languages: a hint for any of them is kept.
_COMPATIBLE = {"hi": {"mr", "ne", "sa", "kok", "mai"}, "bn": {"as"}, "zh": {"ja"}, "ar": {"ur", "fa"}}


def _detect(text: str) -> str | None:
    for lang, pattern in _SCRIPTS:
        if re.search(pattern, text):
            return lang
    words = re.findall(r"[a-zà-ÿßñç]+", text.lower())
    scores = {lang: sum(w in fw for w in words) for lang, fw in _FUNCTION_WORDS.items()}
    best = max(scores, key=lambda lang: scores[lang])
    if best != "en" and scores[best] >= 2 and scores[best] > scores["en"]:
        return best
    return "en" if scores["en"] >= 2 else None


def _language(text: str, reported: str) -> str:
    detected = _detect(text)
    base = reported.split("-")[0].lower()
    if detected is None or base == detected or base in _COMPATIBLE.get(detected, set()):
        return reported
    # "en" is also the default when no locale was given, so a clear detection wins over it.
    return detected if base in {"", "en"} else reported


class SpeechToTextAgent(BaseAgentImplementation):
    def run(self, input_data: dict[str, Any], runner: AgentExecutionHelper) -> dict[str, Any]:
        res = runner.call_tool("afe/stt", {"audio": input_data["audio"], "locale": input_data.get("locale", "en")})
        text = res.get("text", "")
        language = _language(text, str(res.get("language", input_data.get("locale", "en"))))
        return {"text": text, "language": language, "confidence": res.get("confidence", 0.95), "segments": res.get("segments", [])}
