"""Private retry-compatible local client; original shared client stays unchanged."""
import time
from typing import Any, Dict, Optional
from mm_agents.llm import (
    LocalLLM as ArenaLocalLLM, AbstractLLM, MODEL_CONFIGS,
    LOCAL_API_URL, GTA1_API_URL, UITARS_API_URL, SingleCallGroundingAdapter as ArenaGroundingAdapter,
)


class LocalLLM(ArenaLocalLLM):
    def __call__(
        self,
        messages: list,
        enable_thinking: Optional[bool] = None,
        thinking_token_budget: Optional[int] = None,
        *,
        max_retries: int = 1,
    ) -> str:
        """
        Call local model with messages
        For uitars and gta1, this returns the raw model response
        """
        if enable_thinking is None:
            enable_thinking = self.model_name.startswith("qwen")

        request_kwargs: Dict[str, Any]
        if self.model_type == "uitars":
            request_kwargs = {
                "temperature": self.temperature,
                "top_p": self.top_p,
                "frequency_penalty": 1,
                "extra_body": {"top_k": self.top_k},
            }
        elif self.model_type == "gta1":
            request_kwargs = {
                "temperature": self.temperature,
                "top_p": self.top_p,
                "extra_body": {"top_k": self.top_k},
            }
        elif self.model_type == "qwen":
            extra_body = {
                "top_k": self.top_k,
                "chat_template_kwargs": {"enable_thinking": enable_thinking},
            }
            if enable_thinking and thinking_token_budget is not None:
                extra_body["thinking_token_budget"] = thinking_token_budget
            request_kwargs = {
                "temperature": self.temperature,
                "top_p": self.top_p,
                "presence_penalty": 0.0,
                "extra_body": extra_body,
            }
        elif self.model_type == "gemma":
            extra_body = {
                "top_k": self.top_k,
                "chat_template_kwargs": {"enable_thinking": enable_thinking},
            }
            if enable_thinking and thinking_token_budget is not None:
                extra_body["thinking_token_budget"] = thinking_token_budget
            request_kwargs = {
                "temperature": self.temperature,
                "top_p": self.top_p,
                "extra_body": extra_body,
            }
        else:
            raise NotImplementedError(f"Model type {self.model_type} not implemented")

        if self.seed is not None:
            request_kwargs["seed"] = self.seed

        # Match AbstractLLM's attempt count and backoff without forwarding this
        # interface argument to the model server. Existing callers default to one.
        if isinstance(max_retries, bool) or not isinstance(max_retries, int) or max_retries < 1:
            raise ValueError("max_retries must be a positive integer attempt count")
        for attempt in range(max_retries):
            try:
                response = self._create_chat_completion(messages, **request_kwargs)
                self._update_usage_stats(response, messages)
                return self._extract_response_content(response, enable_thinking)
            except Exception as exc:
                if attempt == max_retries - 1 or AbstractLLM._is_context_length_error(exc):
                    raise
                time.sleep((attempt + 1) * 5)


class SingleCallGroundingAdapter(ArenaGroundingAdapter):
    """Respect GTA1's native resized-pixel contract; leave other models unchanged."""

    def ground_point(self, target, image):
        import logging
        import math
        import re

        client = self.llm
        if getattr(client, "model_type", None) != "gta1":
            client = getattr(self.llm, "client", None)
        if getattr(client, "model_type", None) != "gta1":
            return super().ground_point(target, image)

        width, height = image.size
        messages = client._build_cua_messages(target, image, width, height)
        trace = dict(getattr(client, "last_gta1_trace", {}))
        trace["coordinate_space"] = "gta1_resized_pixels"
        callback = getattr(client, "cua_trace_callback", None)
        if callback:
            callback("visual_grounder_request", {"messages": messages, "coordinate_trace": trace})
        try:
            raw = self.llm(messages, max_retries=3)
            trace["raw_response"] = raw
            match = re.fullmatch(r"\s*\(\s*(-?\d+(?:\.\d+)?)\s*,\s*(-?\d+(?:\.\d+)?)\s*\)\s*", raw or "")
            if match is None:
                raise ValueError(f"GTA1 grounding did not return exactly one coordinate pair: {raw!r}")
            x, y = map(float, match.groups())
            resized_width, resized_height = trace["resized_size"]
            if not (math.isfinite(x) and math.isfinite(y)
                    and 0 <= x < resized_width and 0 <= y < resized_height):
                raise ValueError(f"GTA1 point {(x, y)} outside resized image {resized_width}x{resized_height}")
            # Use recorded preprocessing dimensions, never guess a coordinate
            # space from whether a returned number happens to exceed 1000.
            point = (int(x * width / resized_width), int(y * height / resized_height))
            trace.update(parsed_point=[x, y], mapped_point=list(point))
            if not (0 <= point[0] < width and 0 <= point[1] < height):
                raise ValueError(f"GTA1 mapped point {point} outside screenshot {width}x{height}")
            if callback:
                callback("visual_grounder_parsed", {"coordinate_trace": trace})
            return point
        except Exception as exc:
            trace["error"] = repr(exc)
            if callback:
                callback("visual_grounder_error", {"coordinate_trace": trace})
            raise
        finally:
            client.last_gta1_trace = trace
            logging.getLogger("desktopenv.os_symphony_fix").info("GTA1 grounding: %s", trace)
