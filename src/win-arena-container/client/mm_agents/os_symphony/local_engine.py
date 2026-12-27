"""Local-only implementation of Symphony's language-model engine contract."""

import copy
import ipaddress
import logging
import re
import time
import types
from urllib.parse import urlparse


def validate_local_url(url):
    """Reject cloud endpoints, even if an API key happens to be configured."""
    parsed = urlparse(url)
    host = parsed.hostname
    if parsed.scheme not in {"http", "https"} or not host or parsed.username or parsed.password:
        raise ValueError("Expected a local HTTP model/service URL without credentials")
    if host not in {"localhost", "host.docker.internal"}:
        try:
            address = ipaddress.ip_address(host)
        except ValueError as exc:
            raise ValueError("Use localhost, host.docker.internal, or a private IP") from exc
        if not (address.is_private or address.is_loopback) or address.is_unspecified:
            raise ValueError("Public model/service endpoints are disabled")
    return url


def normalize_messages(messages):
    """Copy Symphony's messages into Arena's format; preserve image ordering."""
    normalized = copy.deepcopy(messages)
    for message in normalized:
        content = message.get("content", "")
        if isinstance(content, str):
            message["content"] = [{"type": "input_text", "text": content}]
            continue
        for item in content:
            if item.get("type") == "text":
                item["type"] = "input_text"
            elif item.get("type") == "image_url":
                item["type"] = "input_image"
                url = item["image_url"]
                item["image_url"] = url["url"] if isinstance(url, dict) else url
    return normalized


class LocalEngine:
    """Use Arena's existing local endpoint dispatch, with explicit output limits."""

    instances = []

    def __init__(self, model, agent_name="unknown", temperature=0.1, backend_model=None,
                 max_tokens=4096, seed=42, top_p=0.95, top_k=20, **kwargs):
        from mm_agents.os_symphony.llm import LocalLLM, MODEL_CONFIGS

        # Upstream's UI-TARS prompt uses "ui-tars"; Arena's served ID is "uitars".
        backend_model = backend_model or model
        config = MODEL_CONFIGS.get(backend_model)
        if config is None or config.client_class != "LocalLLM":
            raise ValueError(f"OS-Symphony permits only Arena local models, got {model!r}")
        self.model, self.agent_name = model, agent_name
        self.temperature, self.max_tokens = temperature, max_tokens
        self.client = LocalLLM(backend_model, temperature, max_tokens, seed, top_p, top_k)
        self.client.logger = logging.getLogger("desktopenv.os_symphony")
        validate_local_url(str(self.client.client.base_url))
        self.instances.append(self)

    def generate(self, messages, temperature=0.1, max_new_tokens=None, **kwargs):
        normalized = normalize_messages(messages)
        limit = self.max_tokens if max_new_tokens is None else min(self.max_tokens, max_new_tokens)
        request = {
            "temperature": self.temperature if self.temperature is not None else temperature,
            "top_p": self.client.top_p,
            "max_tokens": limit,
            "extra_body": {"top_k": self.client.top_k},
        }
        if self.client.seed is not None:
            request["seed"] = self.client.seed
        if self.client.model_type in {"qwen", "gemma"}:
            # Symphony parses action/JSON answers; do not feed hidden thinking to parsers.
            request["extra_body"]["chat_template_kwargs"] = {"enable_thinking": False}
        for attempt in range(3):
            try:
                response = self.client._create_chat_completion(normalized, **request)
                self.client._update_usage_stats(response, normalized)
                text = response.choices[0].message.content or ""
                text = re.sub(r"^.*?</think>", "", text, count=1, flags=re.S).strip()
                if not text:
                    raise RuntimeError(f"Empty response from local {self.model}")
                return text
            except Exception as exc:
                if attempt == 2 or "context length" in str(exc).lower():
                    raise
                time.sleep(attempt + 1)

    def get_usage_stats(self):
        return self.client.get_usage_stats()

    def get_cost(self):
        return 0.0

    @classmethod
    def usage(cls):
        """Aggregate repeated RMA/coder/search clients without losing earlier calls."""
        roles = {}
        for engine in cls.instances:
            stats = engine.get_usage_stats()
            key = engine.agent_name
            record = roles.setdefault(key, dict(model_name=engine.model, prompt_tokens=0,
                                                completion_tokens=0, image_count=0, cost=0.0))
            for name in ("prompt_tokens", "completion_tokens", "image_count"):
                record[name] += getattr(stats, name, 0)
        return roles


class DisabledEngine:
    def __init__(self, **kwargs):
        raise ValueError("Cloud providers are disabled for OS-Symphony")


def local_engine_module():
    """Satisfy upstream imports without importing or initializing cloud SDKs.

    Symphony uses isinstance(engine, LMMEngineOpenAI) for PNG message formatting.
    All configured roles select this alias; unsupported providers fail explicitly.
    The override is confined to Symphony's own engine module namespace.
    """
    module = types.ModuleType("mm_agents.os_symphony_fix.core.engine")
    module.LMMEngine = object
    module.LMMEngineOpenAI = LocalEngine
    for name in ("Anthropic", "AzureOpenAI", "HuggingFace", "OpenRouter", "Parasail",
                 "vLLM", "Gemini"):
        setattr(module, "LMMEngine" + name, DisabledEngine)
    return module
