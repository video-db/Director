## OpenAI

OpenAI extends the Base LLM and implements the OpenAI API.

### OpenAI Config

OpenAI Config is the configuration object for OpenAI. It is used to configure OpenAI and is passed to OpenAI when it is created.

Direct requests to `https://api.openai.com/v1` default to `gpt-6-luna`. OpenAI lists
`gpt-4o-2024-11-20`, the previous default, for
[shutdown on January 14, 2027](https://developers.openai.com/api/docs/deprecations).
If you explicitly set the retiring snapshot with `OPENAI_CHAT_MODEL`, update that setting as well.
Model overrides and the defaults for custom endpoints and the VideoDB proxy are unchanged.

::: director.llm.openai.OpenaiConfig

### OpenAI Interface

OpenAI is the LLM used by the agents and tools. It is used to generate responses to messages.

::: director.llm.openai.OpenAI
