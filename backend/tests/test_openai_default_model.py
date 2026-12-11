import json
import os
import unittest
from unittest.mock import patch

import httpx
from openai import OpenAI as OpenAISDK

from director.llm import get_default_llm
from director.llm.openai import OpenAI, OpenaiConfig
from director.llm.videodb_proxy import VideoDBProxyConfig


NATIVE_URL = "https://api.openai.com/v1"
PREVIOUS_MODEL = "gpt-4o-2024-11-20"
LUNA = "gpt-6-luna"


class OpenAIDefaultTests(unittest.TestCase):
    def invoke(self, settings=None, tool_response=False, **kwargs):
        captured = []

        def respond(request):
            captured.append((request.url, json.loads(request.content)))
            message = {"role": "assistant", "content": "A film about trees."}
            if tool_response:
                message.update(
                    content=None,
                    tool_calls=[
                        {
                            "type": "function",
                            "id": "call_clip",
                            "function": {
                                "name": "find_clip",
                                "arguments": '{"query":"trees"}',
                            },
                        }
                    ],
                )
            return httpx.Response(
                200,
                json={
                    "id": "offline-completion",
                    "object": "chat.completion",
                    "created": 1,
                    "model": captured[-1][1]["model"],
                    "choices": [
                        {
                            "index": 0,
                            "message": message,
                            "finish_reason": "tool_calls" if tool_response else "stop",
                        }
                    ],
                    "usage": {
                        "prompt_tokens": 10,
                        "completion_tokens": 5,
                        "total_tokens": 15,
                    },
                },
            )

        env = {"OPENAI_API_KEY": "offline-test-key", **(settings or {})}
        base_url = env.get("OPENAI_API_BASE", NATIVE_URL)
        transport = httpx.MockTransport(respond)
        with httpx.Client(transport=transport) as http_client:
            with OpenAISDK(
                api_key="offline-test-key", base_url=base_url, http_client=http_client
            ) as sdk:
                with patch.dict(os.environ, env, clear=True):
                    with patch("openai.OpenAI", return_value=sdk) as provider:
                        llm = get_default_llm()
                        self.assertIsInstance(llm, OpenAI)
                        provider.assert_called_once_with(
                            api_key="offline-test-key", base_url=base_url
                        )
                        result = llm.chat_completions(
                            [{"role": "user", "content": "Find a clip about trees."}],
                            **kwargs,
                        )
        self.assertTrue(result.status, result.content)
        self.assertEqual(len(captured), 1)
        url, payload = captured[0]
        self.assertEqual(str(url), f"{base_url.rstrip('/')}/chat/completions")
        return payload, result

    def test_native_default_uses_luna_and_completion_token_budget(self):
        payload, result = self.invoke(settings={"OPENAI_MAX_TOKENS": "1234"})
        self.assertEqual(payload["model"], LUNA)
        self.assertEqual(payload["max_completion_tokens"], 1234)
        self.assertEqual(payload["reasoning_effort"], "none")
        self.assertNotIn("max_tokens", payload)
        self.assertNotIn("stop", payload)
        self.assertEqual(result.content, "A film about trees.")
        self.assertEqual(result.total_tokens, 15)

    def test_luna_can_pass_tools_and_read_back_arguments(self):
        schema = {"type": "object", "properties": {"query": {"type": "string"}}}
        payload, result = self.invoke(
            settings={"OPENAI_API_BASE": NATIVE_URL + "/"},
            tools=[{"name": "find_clip", "description": "Find a clip", "parameters": schema}],
            tool_response=True,
        )
        self.assertEqual(payload["model"], LUNA)
        self.assertEqual(payload["reasoning_effort"], "none")
        self.assertEqual(payload["tool_choice"], "auto")
        self.assertEqual(
            payload["tools"],
            [
                {
                    "type": "function",
                    "function": {
                        "name": "find_clip",
                        "description": "Find a clip",
                        "parameters": schema,
                    },
                }
            ],
        )
        self.assertEqual(result.tool_calls[0]["tool"]["arguments"], {"query": "trees"})

    def test_luna_keeps_json_mode_and_sampling_settings(self):
        payload, _ = self.invoke(
            settings={"OPENAI_TEMPERATURE": "0.25", "OPENAI_TOP_P": "0.8"},
            response_format={"type": "json_object"},
            stop=["END"],
        )
        self.assertEqual(payload["response_format"], {"type": "json_object"})
        self.assertEqual(payload["temperature"], 0.25)
        self.assertEqual(payload["top_p"], 0.8)
        self.assertEqual(payload["stop"], ["END"])

    def test_explicit_legacy_openai_model_is_not_rewritten(self):
        payload, _ = self.invoke(settings={"OPENAI_CHAT_MODEL": PREVIOUS_MODEL})
        self.assertEqual(payload["model"], PREVIOUS_MODEL)
        self.assertEqual(payload["max_tokens"], 4096)
        self.assertNotIn("reasoning_effort", payload)

    def test_gateway_default_stays_on_legacy_wire_format(self):
        payload, _ = self.invoke(settings={"OPENAI_API_BASE": "https://gateway.invalid/v1"})
        self.assertEqual(payload["model"], PREVIOUS_MODEL)
        self.assertEqual(payload["max_tokens"], 4096)
        self.assertNotIn("reasoning_effort", payload)

    def test_gateway_pin_does_not_get_native_luna_parameters(self):
        payload, _ = self.invoke(
            settings={"OPENAI_API_BASE": "https://gateway.invalid/v1", "OPENAI_CHAT_MODEL": LUNA}
        )
        self.assertEqual(payload["model"], LUNA)
        self.assertEqual(payload["max_tokens"], 4096)
        self.assertNotIn("reasoning_effort", payload)

    def test_explicit_constructor_pin_and_proxy_defaults_stay_unchanged(self):
        with patch.dict(os.environ, {}, clear=True):
            self.assertEqual(
                OpenaiConfig(api_key="offline-test-key", chat_model="gpt-4-turbo").chat_model,
                "gpt-4-turbo",
            )
            self.assertEqual(
                VideoDBProxyConfig(api_key="offline-test-key").chat_model,
                PREVIOUS_MODEL,
            )
