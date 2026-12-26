"""Tests for what live (non-mock) providers are sent: a self-contained output schema, and a timeout."""

import json
import os
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from agents_for_everything import AgentRunner, RunContext, find_repo_root
from agents_for_everything._compat import inline_schema_refs
from agents_for_everything.providers import anthropic_provider, factory, gemini_provider, ollama_provider, openai_compat
from agents_for_everything.providers._http import ProviderHTTPError
from agents_for_everything.providers.base import (
    BaseModelProvider,
    CompletionRequest,
    CompletionResponse,
    ImagePart,
    ProviderConfig,
    inline_image,
)

TYPES_DIR = find_repo_root() / "spec" / "types"


class InlineSchemaRefsTests(unittest.TestCase):
    def test_inlines_shared_type_in_array_items(self) -> None:
        schema = {
            "$schema": "https://json-schema.org/draft/2020-12/schema",
            "type": "object",
            "properties": {"tasks": {"type": "array", "items": {"$ref": "afe://types/Task"}}},
        }
        out = inline_schema_refs(schema, TYPES_DIR)
        items = out["properties"]["tasks"]["items"]
        self.assertNotIn("$ref", json.dumps(out))
        self.assertEqual(items["required"], ["title"])
        self.assertIn("owner", items["properties"])
        self.assertNotIn("$id", items)
        self.assertNotIn("$schema", out)

    def test_inlines_top_level_ref(self) -> None:
        out = inline_schema_refs({"$ref": "afe://types/Transcript"}, TYPES_DIR)
        self.assertEqual(out["type"], "object")
        self.assertIn("segments", out["properties"])

    def test_inlines_local_defs_and_drops_them(self) -> None:
        schema = {
            "type": "object",
            "properties": {"a": {"$ref": "#/$defs/thing"}},
            "$defs": {"thing": {"type": "string", "enum": ["x", "y"]}},
        }
        out = inline_schema_refs(schema, TYPES_DIR)
        self.assertEqual(out["properties"]["a"], {"type": "string", "enum": ["x", "y"]})
        self.assertNotIn("$defs", out)

    def test_self_reference_does_not_loop(self) -> None:
        schema = {
            "type": "object",
            "properties": {"child": {"$ref": "#/$defs/node"}},
            "$defs": {"node": {"type": "object", "properties": {"child": {"$ref": "#/$defs/node"}}}},
        }
        out = inline_schema_refs(schema, TYPES_DIR)
        self.assertEqual(out["properties"]["child"]["properties"]["child"], {})

    def test_does_not_mutate_input(self) -> None:
        schema = {"type": "object", "properties": {"t": {"$ref": "afe://types/Task"}}}
        before = json.dumps(schema, sort_keys=True)
        inline_schema_refs(schema, TYPES_DIR)
        self.assertEqual(json.dumps(schema, sort_keys=True), before)


class _CapturingProvider(BaseModelProvider):
    def __init__(self) -> None:
        super().__init__(ProviderConfig(name="capture", model="capture-1"))
        self.requests: list[CompletionRequest] = []

    def complete(self, request: CompletionRequest) -> CompletionResponse:
        self.requests.append(request)
        result = {"tasks": [{"title": "Send the deck"}]}
        return CompletionResponse(content=json.dumps(result), parsed_json=result)


def _write_task_agent(root: Path) -> Path:
    agent_dir = root / "agents" / "information" / "text" / "task-lister"
    for sub in ("prompts", "schemas", "evals", "impl/python"):
        (agent_dir / sub).mkdir(parents=True)
    (agent_dir / "agent.yaml").write_text(
        """apiVersion: afe/v1
kind: Agent
metadata:
  id: text/task-lister
  name: Task Lister
  version: 0.1.0
  family: information
  category: text
  tier: atomic
  maturity: spec
  priority: P0
  license: Apache-2.0
spec:
  summary: Lists tasks.
  purpose: Test agent whose output schema uses a shared type.
  pattern: augmented-llm
  autonomy: L1
  io:
    input: schemas/input.schema.json
    output: schemas/output.schema.json
  model:
    capabilities: []
  tools:
    required: []
    optional: []
  safety:
    level: S0
  limits:
    max_steps: 4
    timeout_seconds: 10
    max_cost_usd: 0.0
  evals:
    suite: evals/eval.yaml
""",
        encoding="utf-8",
    )
    (agent_dir / "prompts" / "system.md").write_text("List the tasks.", encoding="utf-8")
    (agent_dir / "schemas" / "input.schema.json").write_text(
        json.dumps({"type": "object", "properties": {"text": {"type": "string"}}, "required": ["text"]}),
        encoding="utf-8",
    )
    (agent_dir / "schemas" / "output.schema.json").write_text(
        json.dumps(
            {
                "$schema": "https://json-schema.org/draft/2020-12/schema",
                "type": "object",
                "required": ["tasks"],
                "properties": {"tasks": {"type": "array", "items": {"$ref": "afe://types/Task"}}},
            }
        ),
        encoding="utf-8",
    )
    (agent_dir / "impl" / "python" / "agent.py").write_text(
        "from __future__ import annotations\n"
        "from typing import Any\n"
        "from agents_for_everything.runner import AgentExecutionHelper, BaseAgentImplementation\n\n"
        "class TaskListerAgent(BaseAgentImplementation):\n"
        "    def run(self, input_data: dict[str, Any], runner: AgentExecutionHelper) -> dict[str, Any]:\n"
        "        if input_data.get('text') == 'remote-image':\n"
        "            return runner.complete({'text': 'x'}, images=[{'uri': 'https://example.com/a.png'}])\n"
        "        if input_data.get('text') == 'image':\n"
        "            return runner.complete({'text': 'x'}, images=[{'base64': input_data['png']}])\n"
        "        if input_data.get('text') == 'narrow':\n"
        "            out = runner.complete({'text': 'x'}, output_schema={'type': 'object', 'properties': {'n': {'type': 'integer'}}})\n"
        "            return {'tasks': [{'title': str(out)}]}\n"
        "        return runner.complete(input_data)\n",
        encoding="utf-8",
    )
    (agent_dir / "evals" / "cases.jsonl").write_text("", encoding="utf-8")
    return agent_dir


class HelperCompleteSchemaTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp())
        shutil.copytree(TYPES_DIR, self.tmp / "spec" / "types")
        self.agent_dir = _write_task_agent(self.tmp)

    def tearDown(self) -> None:
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_provider_receives_inlined_output_schema(self) -> None:
        provider = _CapturingProvider()
        res = AgentRunner(repo_root=self.tmp).run(
            self.agent_dir, {"text": "Asha will send the deck"}, context=RunContext(), provider=provider
        )
        self.assertEqual(res.output["tasks"][0]["title"], "Send the deck")
        sent = provider.requests[0].output_schema
        self.assertNotIn("$ref", json.dumps(sent))
        self.assertEqual(sent["properties"]["tasks"]["items"]["required"], ["title"])

    def test_impl_can_ask_for_a_narrower_schema(self) -> None:
        provider = _CapturingProvider()
        AgentRunner(repo_root=self.tmp).run(
            self.agent_dir, {"text": "narrow"}, context=RunContext(), provider=provider
        )
        self.assertEqual(provider.requests[0].output_schema, {"type": "object", "properties": {"n": {"type": "integer"}}})

    def test_inline_images_reach_the_provider(self) -> None:
        provider = _CapturingProvider()
        AgentRunner(repo_root=self.tmp).run(
            self.agent_dir, {"text": "image", "png": _PNG}, context=RunContext(), provider=provider
        )
        self.assertEqual([(i.data, i.mime_type) for i in provider.requests[0].images], [(_PNG, "image/png")])

    def test_images_without_inline_data_are_refused(self) -> None:
        provider = _CapturingProvider()
        with self.assertRaises(ValueError):
            AgentRunner(repo_root=self.tmp).run(self.agent_dir, {"text": "remote-image"}, context=RunContext(), provider=provider)
        self.assertEqual(provider.requests, [])


_SCHEMA = {"type": "object", "required": ["label"], "properties": {"label": {"enum": ["a", "b"]}}}


def _request() -> CompletionRequest:
    return CompletionRequest(system_prompt="Pick a label.", user_payload={"text": "hi"}, output_schema=_SCHEMA)


class OllamaProviderTests(unittest.TestCase):
    def _provider(self) -> ollama_provider.OllamaProvider:
        return ollama_provider.OllamaProvider(ProviderConfig(name="ollama", model="m", base_url="http://x"))

    def test_sends_schema_as_format_and_in_prompt(self) -> None:
        calls: list[dict] = []

        def fake_post(url, payload, headers, timeout_seconds=30.0):
            calls.append(payload)
            return {"message": {"content": '{"label": "a"}'}}

        with mock.patch.object(ollama_provider, "post_json", fake_post):
            resp = self._provider().complete(_request())
        self.assertEqual(resp.parsed_json, {"label": "a"})
        self.assertEqual(calls[0]["format"], _SCHEMA)
        self.assertIn('"enum": ["a", "b"]', calls[0]["messages"][1]["content"])

    def test_falls_back_to_plain_json_when_schema_format_is_rejected(self) -> None:
        calls: list[dict] = []

        def fake_post(url, payload, headers, timeout_seconds=30.0):
            calls.append(payload)
            if isinstance(payload.get("format"), dict):
                raise ProviderHTTPError("HTTP 400 from http://x/api/chat: invalid format")
            return {"message": {"content": '{"label": "b"}'}}

        with mock.patch.object(ollama_provider, "post_json", fake_post):
            resp = self._provider().complete(_request())
        self.assertEqual(resp.parsed_json, {"label": "b"})
        self.assertEqual([c["format"] for c in calls], [_SCHEMA, "json"])

    def test_num_ctx_only_when_configured(self) -> None:
        calls: list[dict] = []

        def fake_post(url, payload, headers, timeout_seconds=30.0):
            calls.append(payload)
            return {"message": {"content": "{}"}}

        with mock.patch.object(ollama_provider, "post_json", fake_post):
            with mock.patch.dict(os.environ, {"AFE_OLLAMA_NUM_CTX": ""}, clear=False):
                self._provider().complete(_request())
            with mock.patch.dict(os.environ, {"AFE_OLLAMA_NUM_CTX": "8192"}, clear=False):
                self._provider().complete(_request())
            with mock.patch.dict(os.environ, {"AFE_OLLAMA_NUM_CTX": "lots"}, clear=False):
                self._provider().complete(_request())
        self.assertNotIn("num_ctx", calls[0]["options"])
        self.assertEqual(calls[1]["options"]["num_ctx"], 8192)
        self.assertNotIn("num_ctx", calls[2]["options"])

    def test_network_errors_are_not_retried(self) -> None:
        calls: list[dict] = []

        def fake_post(url, payload, headers, timeout_seconds=30.0):
            calls.append(payload)
            raise ProviderHTTPError("Network error calling http://x/api/chat: refused")

        with mock.patch.object(ollama_provider, "post_json", fake_post):
            with self.assertRaises(ProviderHTTPError):
                self._provider().complete(_request())
        self.assertEqual(len(calls), 1)


class OllamaHostTests(unittest.TestCase):
    def test_bind_style_values_become_urls(self) -> None:
        cases = {
            "0.0.0.0": "http://127.0.0.1:11434",
            "0.0.0.0:11500": "http://127.0.0.1:11500",
            "gpu-box": "http://gpu-box:11434",
            "[::]": "http://127.0.0.1:11434",
            "http://localhost:11434/": "http://localhost:11434",
            "https://ollama.example.com": "https://ollama.example.com",
            "http://10.0.0.5:8080/ollama": "http://10.0.0.5:8080/ollama",
            "": "http://localhost:11434",
            None: "http://localhost:11434",
        }
        for raw, want in cases.items():
            self.assertEqual(ollama_provider.ollama_base_url(raw), want, raw)

    def test_requests_go_to_the_normalised_url(self) -> None:
        urls: list[str] = []

        def fake_post(url, payload, headers, timeout_seconds=30.0):
            urls.append(url)
            return {"message": {"content": "{}"}}

        p = ollama_provider.OllamaProvider(ProviderConfig(name="ollama", model="m", base_url="0.0.0.0"))
        with mock.patch.object(ollama_provider, "post_json", fake_post):
            p.complete(_request())
        self.assertEqual(urls, ["http://127.0.0.1:11434/api/chat"])


class CloudProviderSchemaPromptTests(unittest.TestCase):
    def test_openai_compat_puts_schema_in_prompt(self) -> None:
        calls: list[dict] = []

        def fake_post(url, payload, headers, timeout_seconds=30.0):
            calls.append(payload)
            return {"choices": [{"message": {"content": '{"label": "a"}'}}]}

        p = openai_compat.OpenAICompatProvider(ProviderConfig(name="openai", model="m", api_key="k", base_url="http://x"))
        with mock.patch.object(openai_compat, "post_json", fake_post):
            p.complete(_request())
        self.assertEqual(calls[0]["response_format"], {"type": "json_object"})
        self.assertIn("JSON Schema", calls[0]["messages"][1]["content"])

    def test_gemini_puts_schema_in_prompt(self) -> None:
        calls: list[dict] = []

        def fake_post(url, payload, headers, timeout_seconds=30.0):
            calls.append(payload)
            return {"candidates": [{"content": {"parts": [{"text": '{"label": "a"}'}]}}]}

        p = gemini_provider.GeminiProvider(ProviderConfig(name="gemini", model="m", api_key="k", base_url="http://x"))
        with mock.patch.object(gemini_provider, "post_json", fake_post):
            p.complete(_request())
        self.assertIn("JSON Schema", calls[0]["contents"][0]["parts"][0]["text"])


class TimeoutConfigTests(unittest.TestCase):
    def test_defaults(self) -> None:
        with mock.patch.dict(os.environ, {"OPENAI_API_KEY": "k"}, clear=False):
            os.environ.pop("AFE_TIMEOUT_SECONDS", None)
            self.assertEqual(factory.resolve_provider("ollama", "m").config.timeout_seconds, 120.0)
            self.assertEqual(factory.resolve_provider("openai", "m").config.timeout_seconds, 30.0)

    def test_env_override(self) -> None:
        with mock.patch.dict(os.environ, {"AFE_TIMEOUT_SECONDS": "300"}, clear=False):
            self.assertEqual(factory.resolve_provider("ollama", "m").config.timeout_seconds, 300.0)
            self.assertEqual(factory.resolve_provider("anthropic", "m").config.timeout_seconds, 300.0)

    def test_bad_env_value_falls_back_to_default(self) -> None:
        with mock.patch.dict(os.environ, {"AFE_TIMEOUT_SECONDS": "soon"}, clear=False):
            self.assertEqual(factory.resolve_provider("ollama", "m").config.timeout_seconds, 120.0)


if __name__ == "__main__":
    unittest.main()


_PNG = "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg=="


def _image_request() -> CompletionRequest:
    return CompletionRequest(system_prompt="s", user_payload={"task": "read"}, images=[ImagePart(_PNG, "image/png")])


class InlineImageTests(unittest.TestCase):
    def test_base64_with_type_sniffed_from_the_data(self) -> None:
        part = inline_image({"base64": _PNG[:20] + "\n" + _PNG[20:]})
        self.assertEqual((part.data, part.mime_type), (_PNG, "image/png"))
        self.assertEqual(inline_image({"base64": _PNG, "mime_type": "IMAGE/JPEG"}).mime_type, "image/jpeg")
        self.assertEqual(inline_image({"base64": _PNG, "mime_type": "text/html"}).mime_type, "image/png")
        self.assertEqual(inline_image({"base64": _PNG, "mime_type": "image/png;x=1"}).mime_type, "image/png")

    def test_data_uri(self) -> None:
        part = inline_image({"uri": f"data:image/webp;base64,{_PNG}"})
        self.assertEqual((part.data, part.mime_type), (_PNG, "image/webp"))

    def test_nothing_is_fetched_or_guessed(self) -> None:
        for source in ({"uri": "https://example.com/a.png"}, {"uri": "file:///etc/passwd"}, {"text_hint": "STOP"},
                       {"base64": "not base64!"}, {"base64": ""}, "iVBOR", None):
            self.assertIsNone(inline_image(source), source)

    def test_oversized_images_are_refused(self) -> None:
        from agents_for_everything.providers import base
        with mock.patch.object(base, "MAX_IMAGE_BYTES", 10):
            self.assertIsNone(inline_image({"base64": _PNG}))


class ProviderImageTests(unittest.TestCase):
    def _capture(self, module, provider, reply):
        calls: list[dict] = []

        def fake_post(url, payload, headers, timeout_seconds=30.0):
            calls.append(payload)
            return reply

        with mock.patch.object(module, "post_json", fake_post):
            provider.complete(_image_request())
        return calls[0]

    def test_ollama_sends_images_on_the_user_message(self) -> None:
        p = ollama_provider.OllamaProvider(ProviderConfig(name="ollama", model="m", base_url="http://x"))
        sent = self._capture(ollama_provider, p, {"message": {"content": "{}"}})
        self.assertEqual(sent["messages"][1]["images"], [_PNG])

    def test_openai_compat_sends_a_data_url_part(self) -> None:
        p = openai_compat.OpenAICompatProvider(ProviderConfig(name="openai", model="m", api_key="k", base_url="http://x"))
        sent = self._capture(openai_compat, p, {"choices": [{"message": {"content": "{}"}}]})
        parts = sent["messages"][1]["content"]
        self.assertEqual(parts[0]["type"], "text")
        self.assertEqual(parts[1], {"type": "image_url", "image_url": {"url": f"data:image/png;base64,{_PNG}"}})

    def test_anthropic_sends_an_image_block_before_the_text(self) -> None:
        p = anthropic_provider.AnthropicProvider(ProviderConfig(name="anthropic", model="m", api_key="k", base_url="http://x"))
        sent = self._capture(anthropic_provider, p, {"content": [{"type": "text", "text": "{}"}]})
        blocks = sent["messages"][0]["content"]
        self.assertEqual(blocks[0], {"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": _PNG}})
        self.assertEqual(blocks[1]["type"], "text")

    def test_gemini_sends_inline_data(self) -> None:
        p = gemini_provider.GeminiProvider(ProviderConfig(name="gemini", model="m", api_key="k", base_url="http://x"))
        sent = self._capture(gemini_provider, p, {"candidates": []})
        self.assertEqual(sent["contents"][0]["parts"][1], {"inline_data": {"mime_type": "image/png", "data": _PNG}})

    def test_requests_without_images_are_unchanged(self) -> None:
        p = openai_compat.OpenAICompatProvider(ProviderConfig(name="openai", model="m", api_key="k", base_url="http://x"))
        calls: list[dict] = []
        with mock.patch.object(openai_compat, "post_json", lambda u, pl, h, timeout_seconds=30.0: calls.append(pl) or {"choices": [{"message": {"content": "{}"}}]}):
            p.complete(CompletionRequest(system_prompt="s", user_payload={"a": 1}))
        self.assertIsInstance(calls[0]["messages"][1]["content"], str)
