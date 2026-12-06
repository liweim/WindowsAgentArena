"""OSWorld PromptAgent adapted to WindowsAgentArena's local model stack.

The observation/history and action parsing behaviour follows OSWorld's
``mm_agents.agent.PromptAgent``.  Model dispatch deliberately goes through the
arena's ``AbstractLLM`` so local models (in particular qwen3.8-27b) use the
configured OpenAI-compatible endpoint instead of DashScope.
"""

import base64
import io
import json
import logging
import re
import xml.etree.ElementTree as ET
from typing import Dict, List, Optional

import tiktoken
from PIL import Image

from mm_agents.gta1.prompts import (
    SYS_PROMPT_IN_A11Y_OUT_ACTION,
    SYS_PROMPT_IN_A11Y_OUT_CODE,
    SYS_PROMPT_IN_BOTH_OUT_ACTION,
    SYS_PROMPT_IN_BOTH_OUT_CODE,
    SYS_PROMPT_IN_SCREENSHOT_OUT_ACTION,
    SYS_PROMPT_IN_SCREENSHOT_OUT_CODE,
    SYS_PROMPT_IN_SOM_OUT_TAG,
)
from mm_agents.gui_agents.s1.utils.common_utils import (
    draw_bounding_boxes,
    filter_nodes,
)
from mm_agents.llm import AbstractLLM


logger = logging.getLogger("desktopenv.agent")


def encode_image(image_content: bytes) -> str:
    return base64.b64encode(image_content).decode("utf-8")


def get_image_size(image_content: bytes):
    """Return the native pixel dimensions of the image sent to the model."""
    with Image.open(io.BytesIO(image_content)) as image:
        return image.size


def _attribute(node, suffix: str) -> str:
    """Read an accessibility attribute across OSWorld/WinArena namespaces."""
    direct = node.get(suffix)
    if direct is not None:
        return direct
    suffix = suffix.lower()
    for key, value in node.attrib.items():
        local_name = key.rsplit("}", 1)[-1].lower()
        if local_name == suffix:
            return value
    return ""


def linearize_accessibility_tree(accessibility_tree: str, platform="windows") -> str:
    filtered_nodes = filter_nodes(ET.fromstring(accessibility_tree), platform)
    rows = [
        "tag\tname\ttext\tclass\tdescription\tposition (top-left x&y)\tsize (w&h)"
    ]
    for node in filtered_nodes:
        value = _attribute(node, "value")
        if node.text:
            text = node.text
        elif _attribute(node, "class").endswith("EditWrapper") and value:
            text = value
        else:
            text = ""
        if '"' in text:
            text = '"{}"'.format(text.replace('"', '""'))
        elif not text:
            text = '""'
        rows.append(
            "{}\t{}\t{}\t{}\t{}\t{}\t{}".format(
                node.tag,
                node.get("name", ""),
                text,
                _attribute(node, "class"),
                _attribute(node, "description"),
                _attribute(node, "screencoord"),
                _attribute(node, "size"),
            )
        )
    return "\n".join(rows)


def tag_screenshot(screenshot: bytes, accessibility_tree: str, platform="windows"):
    nodes = filter_nodes(
        ET.fromstring(accessibility_tree), platform=platform, check_image=True
    )
    marks, drew_nodes, element_list, tagged_screenshot = draw_bounding_boxes(
        nodes, screenshot
    )
    return marks, drew_nodes, tagged_screenshot, element_list


def parse_actions_from_string(input_string: str):
    if input_string.strip() in {"WAIT", "DONE", "FAIL"}:
        return [input_string.strip()]
    matches = re.findall(r"```json\s+(.*?)\s+```", input_string, re.DOTALL)
    if not matches:
        matches = re.findall(r"```\s+(.*?)\s+```", input_string, re.DOTALL)
    try:
        if matches:
            return [json.loads(match) for match in matches]
        return [json.loads(input_string)]
    except json.JSONDecodeError as exc:
        raise ValueError("Invalid response format: {}".format(input_string)) from exc


def parse_code_from_string(input_string: str):
    input_string = "\n".join(
        line.strip() for line in input_string.split(";") if line.strip()
    )
    if input_string.strip() in {"WAIT", "DONE", "FAIL"}:
        return [input_string.strip()]

    matches = re.findall(r"```(?:\w+\s+)?(.*?)```", input_string, re.DOTALL)
    if not matches and "```" in input_string:
        tail = input_string.rsplit("```", 1)[1]
        tail = re.sub(r"^\w+\s+", "", tail, count=1)
        lines = [line for line in tail.splitlines() if line.strip()]
        if len(lines) > 1:
            matches = ["\n".join(lines[:-1])]

    codes = []
    for match in matches:
        match = match.strip()
        final_line = match.split("\n")[-1]
        if match in {"WAIT", "DONE", "FAIL"}:
            codes.append(match)
        elif final_line in {"WAIT", "DONE", "FAIL"}:
            if "\n" in match:
                codes.append(match.rsplit("\n", 1)[0])
            codes.append(final_line)
        else:
            codes.append(match)
    return codes


def parse_code_from_som_string(input_string: str, masks):
    tag_vars = "".join(
        "tag_{}=({}, {})\n".format(index, int(x + w // 2), int(y + h // 2))
        for index, (x, y, w, h) in enumerate(masks, 1)
    )
    actions = parse_code_from_string(input_string)
    return [
        action if action.strip() in {"WAIT", "DONE", "FAIL"} else tag_vars + action
        for action in actions
    ]


def trim_accessibility_tree(linearized_tree: str, max_tokens: int) -> str:
    encoding = tiktoken.encoding_for_model("gpt-4")
    tokens = encoding.encode(linearized_tree)
    if len(tokens) <= max_tokens:
        return linearized_tree
    return encoding.decode(tokens[:max_tokens]) + "[...]\n"


class PromptAgent:
    def __init__(
        self,
        platform="windows",
        model="qwen3.8-27b",
        max_tokens=4096,
        top_p=0.95,
        top_k=20,
        temperature=0.0,
        seed=42,
        action_space="pyautogui",
        observation_type="screenshot",
        max_trajectory_length=3,
        a11y_tree_max_tokens=10000,
        client_password="password",
        enable_thinking=True,
        preserve_thinking=False,
        thinking_token_budget: Optional[int] = None,
        reasoning_effort: Optional[str] = None,
    ):
        self.platform = platform
        self.model = model
        self.max_tokens = max_tokens
        self.top_p = top_p
        self.top_k = top_k
        self.temperature = temperature
        self.seed = seed
        self.action_space = action_space
        self.observation_type = observation_type
        self.max_trajectory_length = max_trajectory_length
        self.a11y_tree_max_tokens = a11y_tree_max_tokens
        self.client_password = client_password
        self.enable_thinking = enable_thinking
        self.preserve_thinking = preserve_thinking
        self.thinking_token_budget = thinking_token_budget
        self.reasoning_effort = reasoning_effort

        prompt_table = {
            ("screenshot", "computer_13"): SYS_PROMPT_IN_SCREENSHOT_OUT_ACTION,
            ("screenshot", "pyautogui"): SYS_PROMPT_IN_SCREENSHOT_OUT_CODE,
            ("a11y_tree", "computer_13"): SYS_PROMPT_IN_A11Y_OUT_ACTION,
            ("a11y_tree", "pyautogui"): SYS_PROMPT_IN_A11Y_OUT_CODE,
            ("screenshot_a11y_tree", "computer_13"): SYS_PROMPT_IN_BOTH_OUT_ACTION,
            ("screenshot_a11y_tree", "pyautogui"): SYS_PROMPT_IN_BOTH_OUT_CODE,
            ("som", "pyautogui"): SYS_PROMPT_IN_SOM_OUT_TAG,
        }
        try:
            self.system_message = prompt_table[(observation_type, action_space)].format(
                CLIENT_PASSWORD=client_password
            )
        except KeyError as exc:
            raise ValueError(
                "Invalid observation/action combination: {}/{}".format(
                    observation_type, action_space
                )
            ) from exc

        self.llm = AbstractLLM(
            model,
            temperature=temperature,
            max_tokens=max_tokens,
            logger=logger,
            seed=seed,
            top_p=top_p,
            top_k=top_k,
        )
        self.reset()

    def _observation_message(self, observation: Dict) -> Dict:
        content = []
        tree = observation.get("accessibility_tree")
        width = observation.get("screenshot_width")
        height = observation.get("screenshot_height")
        resolution = (
            " The screenshot's resolution is {}x{} pixels (width x height).".format(
                width, height
            )
            if width is not None and height is not None
            else ""
        )
        if self.observation_type == "screenshot":
            text = "Given the screenshot as below.{} What's the next step that you will do to help with the task?".format(
                resolution
            )
        elif self.observation_type == "a11y_tree":
            text = "Given the info from accessibility tree as below:\n{}\nWhat's the next step that you will do to help with the task?".format(tree)
        elif self.observation_type == "som":
            text = "Given the tagged screenshot and info from accessibility tree as below.{}\n{}\nWhat's the next step that you will do to help with the task?".format(
                resolution, tree
            )
        else:
            text = "Given the screenshot and info from accessibility tree as below.{}\n{}\nWhat's the next step that you will do to help with the task?".format(
                resolution, tree
            )
        content.append({"type": "input_text", "text": text})
        if observation.get("screenshot"):
            content.append(
                {
                    "type": "input_image",
                    "image_url": "data:image/png;base64,{}".format(
                        observation["screenshot"]
                    ),
                }
            )
        return {"role": "user", "content": content}

    def _prepare_observation(self, obs: Dict):
        masks = None
        screenshot = None
        screenshot_width = None
        screenshot_height = None
        tree = None
        if self.observation_type == "som":
            masks, _, tagged, element_list = tag_screenshot(
                obs["screenshot"], obs["accessibility_tree"], self.platform
            )
            screenshot_width, screenshot_height = get_image_size(tagged)
            screenshot = encode_image(tagged)
            tree = element_list
        else:
            if self.observation_type in {"screenshot", "screenshot_a11y_tree"}:
                screenshot_width, screenshot_height = get_image_size(obs["screenshot"])
                screenshot = encode_image(obs["screenshot"])
            if self.observation_type in {"a11y_tree", "screenshot_a11y_tree"}:
                tree = linearize_accessibility_tree(
                    obs["accessibility_tree"], self.platform
                )
        if tree:
            tree = trim_accessibility_tree(tree, self.a11y_tree_max_tokens)
        return {
            "screenshot": screenshot,
            "screenshot_width": screenshot_width,
            "screenshot_height": screenshot_height,
            "accessibility_tree": tree,
        }, masks

    def predict(self, instruction: str, obs: Dict) -> List:
        system_message = self.system_message + (
            "\nYou are asked to complete the following task: {}".format(instruction)
        )
        messages = [
            {
                "role": "system",
                "content": [{"type": "input_text", "text": system_message}],
            }
        ]
        assert len(self.observations) == len(self.actions) == len(self.thoughts)
        if self.max_trajectory_length == 0:
            history = []
        else:
            history = list(
                zip(self.observations, self.actions, self.thoughts)
            )[-self.max_trajectory_length :]
        for previous_obs, _, previous_thought in history:
            messages.append(self._observation_message(previous_obs))
            messages.append(
                {
                    "role": "assistant",
                    "content": [
                        {
                            "type": "input_text",
                            "text": previous_thought.strip()
                            if previous_thought.strip()
                            else "No valid action",
                        }
                    ],
                }
            )

        current_observation, masks = self._prepare_observation(obs)
        self.observations.append(current_observation)
        messages.append(self._observation_message(current_observation))
        response = self.llm(
            messages,
            max_retries=3,
            enable_thinking=self.enable_thinking,
            preserve_thinking=self.preserve_thinking,
            thinking_token_budget=self.thinking_token_budget,
            reasoning_effort=self.reasoning_effort,
        ) or ""
        logger.info("RESPONSE: %s", response)
        try:
            actions = self.parse_actions(response, masks)
            if not actions:
                raise ValueError("model response contained no executable action")
            self.actions.append(actions)
            self.thoughts.append(response)
        except ValueError as exc:
            logger.error("Failed to parse action from response: %s", exc)
            actions = ["WAIT"]
            self.actions.append(actions)
            self.thoughts.append("")
        return {"raw_response": response}, actions

    def parse_actions(self, response: str, masks=None):
        if self.observation_type == "som":
            actions = parse_code_from_som_string(response, masks)
        elif self.action_space == "computer_13":
            actions = parse_actions_from_string(response)
        else:
            actions = parse_code_from_string(response)
        return actions

    def reset(self, _logger=None, vm_ip=None, **kwargs):
        global logger
        if _logger is not None:
            logger = _logger
            if hasattr(self, "llm"):
                self.llm.logger = _logger
                self.llm.client.logger = _logger
        self.vm_ip = vm_ip
        self.thoughts = []
        self.actions = []
        self.observations = []
        if hasattr(self, "llm"):
            self.llm.reset_stats()
