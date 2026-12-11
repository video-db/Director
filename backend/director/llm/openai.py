import json
from enum import Enum

from pydantic import FieldValidationInfo, field_validator, model_validator
from pydantic_settings import SettingsConfigDict


from director.llm.base import BaseLLM, BaseLLMConfig, LLMResponse, LLMResponseStatus
from director.constants import (
    LLMType,
    EnvPrefix,
)


OPENAI_API_BASE = "https://api.openai.com/v1"


def _uses_openai_api(api_base: str) -> bool:
    return api_base.rstrip("/") == OPENAI_API_BASE


class OpenAIChatModel(str, Enum):
    """Enum for OpenAI Chat models"""

    GPT4 = "gpt-4"
    GPT4_32K = "gpt-4-32k"
    GPT4_TURBO = "gpt-4-turbo"
    GPT4o = "gpt-4o-2024-11-20"
    GPT4o_MINI = "gpt-4o-mini"
    o3_MINI = "o3-mini"
    GPT6_LUNA = "gpt-6-luna"


class OpenaiConfig(BaseLLMConfig):
    """OpenAI Config"""

    model_config = SettingsConfigDict(
        env_prefix=EnvPrefix.OPENAI_,
        extra="ignore",
    )

    llm_type: str = LLMType.OPENAI
    api_key: str = ""
    api_base: str = OPENAI_API_BASE
    chat_model: str = OpenAIChatModel.GPT6_LUNA.value
    max_tokens: int = 4096

    @model_validator(mode="after")
    def keep_compatible_endpoint_default(self):
        if "chat_model" not in self.model_fields_set and not _uses_openai_api(
            self.api_base
        ):
            self.chat_model = OpenAIChatModel.GPT4o.value
        return self

    @field_validator("api_key")
    @classmethod
    def validate_non_empty(cls, v, info: FieldValidationInfo):
        if not v:
            raise ValueError(
                f"{info.field_name} must not be empty. please set {EnvPrefix.OPENAI_.value}{info.field_name.upper()} environment variable."
            )
        return v


class OpenAI(BaseLLM):
    def __init__(self, config: OpenaiConfig = None):
        """
        :param config: OpenAI Config
        """
        if config is None:
            config = OpenaiConfig()
        super().__init__(config=config)
        try:
            import openai
        except ImportError:
            raise ImportError("Please install OpenAI python library.")

        self.client = openai.OpenAI(api_key=self.api_key, base_url=self.api_base)

    def init_langfuse(self):
        from langfuse.decorators import observe

        self.chat_completions = observe(name=type(self).__name__)(self.chat_completions)
        self.text_completions = observe(name=type(self).__name__)(self.text_completions)

    def _format_messages(self, messages: list):
        """Format the messages to the format that OpenAI expects."""
        formatted_messages = []
        for message in messages:
            if message["role"] == "assistant" and message.get("tool_calls"):
                formatted_messages.append(
                    {
                        "role": message["role"],
                        "content": message["content"],
                        "tool_calls": [
                            {
                                "id": tool_call["id"],
                                "function": {
                                    "name": tool_call["tool"]["name"],
                                    "arguments": json.dumps(
                                        tool_call["tool"]["arguments"]
                                    ),
                                },
                                "type": tool_call["type"],
                            }
                            for tool_call in message["tool_calls"]
                        ],
                    }
                )
            else:
                formatted_messages.append(message)
        return formatted_messages

    def _format_tools(self, tools: list, *, legacy_format: bool = True):
        """Format the tools to the format that OpenAI expects.

        **Example**::

            [
                {
                    "type": "function",
                    "function": {
                        "name": "get_delivery_date",
                        "description": "Get the delivery date for a customer's order.",
                        "parameters": {
                            "type": "object",
                            "properties": {
                                "order_id": {
                                    "type": "string",
                                    "description": "The customer's order ID."
                                }
                            },
                            "required": ["order_id"],
                            "additionalProperties": False
                        }
                    }
                }
            ]
        """
        formatted_tools = []
        for tool in tools:
            formatted_tools.append(
                {
                    "type": "function",
                    "function": {
                        "name": tool["name"],
                        "description": tool["description"],
                        "parameters": tool["parameters"],
                    },
                    **({"strict": True} if legacy_format else {}),
                }
            )
        return formatted_tools

    def chat_completions(
        self, messages: list, tools: list = [], stop=None, response_format=None
    ):
        """Get completions for chat.

        docs: https://platform.openai.com/docs/guides/function-calling
        """
        params = {
            "model": self.chat_model,
            "messages": self._format_messages(messages),
            "temperature": self.temperature,
            "top_p": self.top_p,
            "timeout": self.timeout,
        }
        native_luna = (
            _uses_openai_api(self.api_base)
            and self.chat_model == OpenAIChatModel.GPT6_LUNA
        )
        if native_luna:
            params["max_completion_tokens"] = self.max_tokens
            # The pinned SDK does not yet expose reasoning_effort as a named argument.
            # Luna needs "none" to make function calls on Chat Completions.
            params["extra_body"] = {"reasoning_effort": "none"}
            if stop is not None:
                params["stop"] = stop
        else:
            params["max_tokens"] = self.max_tokens
            params["stop"] = stop
        if tools:
            params["tools"] = self._format_tools(tools, legacy_format=not native_luna)
            params["tool_choice"] = "auto"

        if response_format:
            params["response_format"] = response_format

        try:
            response = self.client.chat.completions.create(**params)
        except Exception as e:
            print(f"Error: {e}")
            return LLMResponse(content=f"Error: {e}")

        return LLMResponse(
            content=response.choices[0].message.content or "",
            tool_calls=[
                {
                    "id": tool_call.id,
                    "tool": {
                        "name": tool_call.function.name,
                        "arguments": json.loads(tool_call.function.arguments),
                    },
                    "type": tool_call.type,
                }
                for tool_call in response.choices[0].message.tool_calls
            ]
            if response.choices[0].message.tool_calls
            else [],
            finish_reason=response.choices[0].finish_reason,
            send_tokens=response.usage.prompt_tokens,
            recv_tokens=response.usage.completion_tokens,
            total_tokens=response.usage.total_tokens,
            status=LLMResponseStatus.SUCCESS,
        )
