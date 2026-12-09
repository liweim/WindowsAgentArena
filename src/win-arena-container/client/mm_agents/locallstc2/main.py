#!/usr/bin/env python3
import ast
import base64
import copy
import json
import os
import logging
import traceback
import re
import hashlib
import textwrap
import tokenize
from typing import Optional, Dict, List, Tuple, Any
from mm_agents.llm import AbstractLLM, encode_image
from mm_agents.llm import (
    DIRECT_COORDINATE_GROUNDING_PROMPT,
    DirectCoordinateActionAdapter,
    uses_direct_coordinate_grounding,
)
from mm_agents.locallstc2.api import APIRegistry
from mm_agents.decider_service.request import DEFAULT_CONTAINER_URL as DEFAULT_DECIDER_URL
from mm_agents.decider_service.request import DeciderHTTPClient
from mm_agents.utils import serialize_json, get_change_roi
from json_repair import repair_json
from mm_agents.utils import postprocess_action
from mm_agents.locallstc2.prompt import (
    ANDROID_GLOBAL_PLANNER_PROMPT,
    ANDROID_CONTEXT_REFINEMENT_PROMPT,
    ANDROID_FINAL_VERIFICATION_PROMPT,
    ANDROID_PLANNER_RESPONSE_FORMAT_PROMPT,
    ANDROID_STEP_ABSTRACTION_PROMPT,
    COMPLETION_CRITERIA_PROMPT,
    COMPLETION_CRITERIA_OUTCOME_COMPLETE_PROMPT,
    CONTEXT_REFINEMENT_PROMPT,
    FINAL_VERIFICATION_PROMPT,
    FIX_RESPONSE_PROMPT,
    GLOBAL_PLANNER_PROMPT,
    NO_AL_PLANNER_RESPONSE_FORMAT_PROMPT,
    NO_API_GLOBAL_PLANNER_PROMPT,
    NO_API_NO_L2S_PLANNER_RESPONSE_FORMAT_PROMPT,
    NO_API_PLANNER_RESPONSE_FORMAT_PROMPT,
    NO_CP_PLANNER_RESPONSE_FORMAT_PROMPT,
    NO_L2S_PLANNER_RESPONSE_FORMAT_PROMPT,
    NO_L2S_FINAL_VERIFICATION_PROMPT,
    NO_L2S_STEP_ABSTRACTION_PROMPT,
    NO_SUBTASK_EXECUTION_PROMPT,
    PLANNER_RESPONSE_FORMAT_PROMPT,
    STEP_ABSTRACTION_PROMPT,
    SUBTASK_EXECUTION_PROMPT,
    WO_PS_PLANNER_RESPONSE_FORMAT_PROMPT,
)
from PIL import Image
import io
import time
import math

for noisy_logger_name in ("openai", "openai._base_client", "httpx", "httpcore"):
    logging.getLogger(noisy_logger_name).setLevel(logging.WARNING)

API_TOOL = "api"
GUI_ACTION_TOOLS = {
    "gui_action",
    "click",
    "double_click",
    "right_click",
    "move",
    "drag",
    "write",
    "type",
    "hotkey",
    "scroll",
}
GROUNDED_GUI_TOOLS = {"click", "double_click", "right_click", "move", "drag", "scroll"}
NON_GUI_TOOLS = {API_TOOL, "bash_execution", "wait", "termination", "infeasible"}
VALID_TOOLS = GUI_ACTION_TOOLS | NON_GUI_TOOLS
KNOWN_API_PREFIXES = tuple(f"{name}." for name in sorted(set(APIRegistry.HANDLER_CLASS.values())))
BASH_STEP_ABSTRACTION_LOG_CHAR_LIMIT = 20000
BASH_STEP_ABSTRACTION_LOG_OMISSION = "Output truncated because it exceeded the length limit."
DEFAULT_JEV_API_INCLUDE_THRESHOLD = 0.1
ALWAYS_AVAILABLE_API_DOMAINS = ("pdf",)
GLOBAL_FACT_KEY_MAX_CHARS = 128
GLOBAL_FACT_VALUE_MAX_CHARS = 1024
GLOBAL_FACT_MAX_ITEMS = 8
WO_JEV_MEMORY_HISTORY_LENGTH = 5
VOLATILE_GLOBAL_FACT_KEY_TOKENS = (
    "caret",
    "clipboard",
    "cursor",
    "dialog",
    "focus",
    "focused",
    "scroll",
    "selected",
    "selection",
    "visibility",
    "visible",
)
GLOBAL_FACT_PROMPT_EXTENSION = """

Additional persistent-fact rules:
- If this step directly observed or changed information that you are confident is correct and that may remain useful in later subgoals, append a GLOBAL section after the existing concise summary.
- In GLOBAL, write one simple `key = value` fact per line. If there is nothing worth keeping globally, write `GLOBAL:\nNONE`.
- GLOBAL is only for source-grounded, persistent cross-subgoal information such as exact paths, sheet/range names, URLs, IDs, exact user constraints, unavailable capabilities, enabled features, and created objects.
- If the task requires exact wording, exact values, or an ordered list, persist the required content immediately when it is discovered. Use one stable semantic key per logical item and preserve the source text exactly without paraphrasing or normalization.
- Record facts only when they are directly supported by the user instruction, successful tool output, or clear application state. Do not record guesses, tentative candidates, partially checked lists, derived conclusions that still require verification, or claims that a goal is complete.
- Keep only the few facts that will matter after the current subgoal. Use at most 8 stable semantic keys, reuse an existing key when its value changes, and do not store the same value under multiple aliases.
- Name facts for what the information means (for example, `target_line_1`), not for a temporary place where it happens to be stored (for example, `clipboard_content`).
- Never persist volatile UI or runtime state such as clipboard contents, keyboard focus, selections, cursor position, scroll position, temporary dialogs, or momentary visibility. If such state contains task-required content, persist that content under a stable semantic key instead.
- Do not put temporary observations or ordinary step details in GLOBAL.
"""


class JEVError(RuntimeError):
    """Raised when an enabled JEV dependency cannot produce a valid result."""


def _validate_scroll_amount(value) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError("scroll amount must be an integer")
    if value < -10 or value > 10:
        raise ValueError("scroll amount must be within [-10, 10]")
    return value


# ==================== AGENT FRAMEWORK ====================

class LocalLSTC:

    def __init__(
        self,
        env,
        global_planner_model: str = "gpt-5",
        visual_grounder_model: str = "uitars-1.5-7b",
        visual_grounder_scale: float = 1.0,
        state_manager_model: str = "gpt-5-mini",
        client_password: str = "password",
        screen_width: int = 1920,
        screen_height: int = 1080,
        sleep_after_execution: float = 0.5,
        max_steps: int = 15,
        result_dir: str = "",
        save_dir: str = "",
        record: bool = False,
        max_parse_retries: int = 3,
        roi_margin: int = 50,  # Margin around ROI when cropping
        refine_period: int = 5,
        force_refine_period: int = 20,
        bash_timeout: int = 60,  # Timeout for bash script execution in seconds
        bash_working_dir: str = "~",  # Working directory for bash execution
        guest_platform: str = "linux",
        wo_global_facts: bool = False,
        wo_jev_memory: bool = False,
        wo_jev_api: bool = False,
        wo_subtask: bool = False,
        outcome_complete_criteria: bool = False,
        thinking_token_budget: Optional[int] = None,
        enable_thinking: bool = True,
        preserve_thinking: bool = True,
        reasoning_effort: Optional[str] = None,
        temperature: float = 1,
        seed: Optional[int] = 42,
        top_p: float = 0.95,
        top_k: int = 20,
    ):
        self.env = env
        self.global_planner_model = global_planner_model
        self.visual_grounder_model = visual_grounder_model
        self.visual_grounder_scale = visual_grounder_scale
        self.state_manager_model = state_manager_model
        self.client_password = client_password
        self.screen_width = screen_width
        self.screen_height = screen_height
        # The VM capture size can differ from the configured control size
        # (for example, configured 1280x720 but PNG frames are 1280x800).
        # Grounding must follow the current image's native pixel space.
        self.current_screen_width = screen_width
        self.current_screen_height = screen_height
        self.sleep_after_execution = sleep_after_execution
        self.max_steps = max_steps
        self.result_dir = result_dir
        self.save_dir = save_dir
        self.record = record
        self.max_parse_retries = max_parse_retries
        self.wo_roi = False
        self.roi_margin = roi_margin
        self.refine_period = refine_period
        self.force_refine_period = force_refine_period
        self.bash_timeout = bash_timeout  # Timeout for bash script execution
        self.bash_working_dir = bash_working_dir
        platform_aliases = {
            "linux": "linux",
            "win": "windows",
            "windows": "windows",
            "android": "android",
        }
        requested_platform = str(guest_platform or "linux").strip().lower()
        if requested_platform not in platform_aliases:
            raise ValueError(
                "guest_platform must be one of: linux, windows, android"
            )
        self.guest_platform = platform_aliases[requested_platform]
        self.wo_l2s = False
        self.wo_s2l = False
        self.wo_cp = False
        self.wo_al = False
        self.wo_sls = False
        self.wo_ps = False
        self.wo_sa = False
        self.wo_sr = False
        self.wo_global_facts = bool(wo_global_facts)
        self.wo_jev_memory = bool(wo_jev_memory)
        self.wo_jev_api = bool(wo_jev_api)
        self.wo_subtask = bool(wo_subtask)
        self.outcome_complete_criteria = bool(outcome_complete_criteria)
        self.api_enabled = not self.wo_l2s
        self.enable_thinking = enable_thinking
        self.thinking_token_budget = thinking_token_budget
        self.preserve_thinking = preserve_thinking
        self.reasoning_effort = reasoning_effort
        self.temperature = temperature
        self.seed = seed
        self.top_p = top_p
        self.top_k = top_k
        self.direct_coordinate_grounding = uses_direct_coordinate_grounding(
            global_planner_model,
            visual_grounder_model,
        )
        self.direct_coordinate_adapter = DirectCoordinateActionAdapter()

        self.logger = logging.getLogger("desktopenv")
        self.skills_dir = os.path.join(os.path.dirname(__file__), "skills")
        self.api_registry = APIRegistry(os.path.dirname(__file__))
        self._jev = None
        self._jev_init_attempted = False
        self._jev_model_name = ""
        self._jev_task_usage = self._zero_jev_usage_entry()
        self._jev_step_usage = self._zero_jev_usage_entry()
        self._planner_task_latency_seconds = 0.0
        self._planner_step_latency_seconds = 0.0
        self._jev_memory_cache_initialized = False
        self._jev_memory_cache_subgoal = ""
        self._jev_memory_start_step: Optional[int] = None

        # Initialize LLM clients
        self.global_planner_llm = AbstractLLM(
            global_planner_model,
            temperature=temperature,
            logger=self.logger,
            seed=seed,
            top_p=top_p,
            top_k=top_k,
        )
        self.visual_grounder_llm = AbstractLLM(
            visual_grounder_model,
            temperature=temperature,
            logger=self.logger,
            seed=seed,
            top_p=top_p,
            top_k=top_k,
        )
        self.state_manager_llm = AbstractLLM(
            state_manager_model,
            temperature=temperature,
            logger=self.logger,
            seed=seed,
            top_p=top_p,
            top_k=top_k,
        )

        # Execution state
        self.operation_count = 0
        self.operations_dir = ""
        self.action_logs = []
        self.completion_criteria: Tuple[str, ...] = ()
        self.completion_criteria_index = 0
        self.completed_completion_criteria: List[str] = []
        self.subtask_action_log_start_index = 0
        self.global_facts: Dict[str, str] = {}
        self.subgoal_anchors: List[Dict[str, Any]] = []
        self.last_error_feedback = None
        self.last_full_summary = None  # Last complete history summary
        self.last_summary_log_index = 0  # Number of action logs already folded into last_full_summary
        self.last_refinement_log_count = 0
        self.last_refinement_step = 0
        self.step_token_usage = {}  # Store token usage for current step
        self.current_thought = ""  # Store current step's thought for step_abstract
        self.current_proposed_subgoal = ""
        self.prompt_dump_path = ""
        self.prompt_dump_counter = 0
        self.last_dumped_system_prompt_hash = ""
        self.current_subgoal = ""
        self.consecutive_stall_count = 0
        self.current_step_context_refinement = False
        self.current_step_final_verification = False
        self.consecutive_stall_count = 0
        self.last_execution_status = "continue"
        self.last_recovery_feedback_event = None
        self.last_recovery_feedback = None
        self.last_error_feedback = None
        self.current_step_id = 0
        self.post_action_wait_timeout = 10.0
        self.explicit_wait_timeout = 20.0
        self.wait_poll_interval = 1.0
        self.screenshot_wait_timeout = 6.0
        self.evaluation_wait_timeout = 25.0
        self.current_foreground_window_id = ""
        self.current_foreground_window_title = ""
        self.current_foreground_app = ""
        self.instruction_api_domains: List[str] = []
        self.pending_api_image: Optional[bytes] = None
        self.pending_api_image_mime_type = "image/png"

    def _setup_controller_setup(self, config: List[Dict[str, Any]]) -> Any:
        """Call setup_controller.setup across OSWorld and WAA signatures."""
        try:
            return self.env.setup_controller.setup(config, getattr(self.env, "enable_proxy", False))
        except TypeError as exc:
            if "positional" not in str(exc) and "argument" not in str(exc):
                raise
            return self.env.setup_controller.setup(config)

    def _sanitize_prompt_payload(self, value: Any):
        if isinstance(value, dict):
            sanitized = {}
            for key, item in value.items():
                if key == "image_url" and isinstance(item, str) and item.startswith("data:image/"):
                    sanitized[key] = f"<omitted data image url, chars={len(item)}>"
                else:
                    sanitized[key] = self._sanitize_prompt_payload(item)
            return sanitized
        if isinstance(value, list):
            return [self._sanitize_prompt_payload(item) for item in value]
        if isinstance(value, bytes):
            return f"<omitted bytes, len={len(value)}>"
        return value

    def _truncate_bash_step_abstraction_logs(self, logs: Any) -> str:
        text = "" if logs is None else str(logs)
        if len(text) <= BASH_STEP_ABSTRACTION_LOG_CHAR_LIMIT:
            return text
        return text[:BASH_STEP_ABSTRACTION_LOG_CHAR_LIMIT].rstrip() + "\n" + BASH_STEP_ABSTRACTION_LOG_OMISSION

    def _extract_bash_step_identifiers(self, logs: Any, limit: int = 40) -> List[str]:
        text = "" if logs is None else str(logs)
        if not text:
            return []

        patterns = [
            r"https?://[^\s\)\]\}\"'<>]+",
            r"[A-Za-z]:\\[^\r\n\"<>|]+",
            r"(?<![\w.-])/[A-Za-z0-9_./@+=:,%-][A-Za-z0-9_./ @+=:,%-]*",
            r"\b[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}\b",
            r"\b[\w .()\[\]-]+\.(?:xlsx|xls|xlsm|ods|csv|tsv|json|txt|md|pdf|docx|doc|png|jpg|jpeg|zip|7z|db|sqlite|py|html|url|lnk)\b",
            r"\b(?:id|ID|Id|path|Path|file|File|url|URL|name|Name)\s*[:=]\s*[^\r\n,;]+",
        ]

        seen = set()
        identifiers: List[str] = []
        for pattern in patterns:
            for match in re.finditer(pattern, text):
                value = re.sub(r"\s+", " ", match.group(0)).strip().strip(".,;:)]}\"'")
                if not value or value in seen:
                    continue
                seen.add(value)
                identifiers.append(value)
                if len(identifiers) >= limit:
                    return identifiers
        return identifiers

    def _init_prompt_dump_file(self) -> None:
        self.prompt_dump_counter = 0
        self.last_dumped_system_prompt_hash = ""
        base_dir = self.save_dir or "."
        self.prompt_dump_path = os.path.join(base_dir, "model_trace.txt")
        os.makedirs(base_dir, exist_ok=True)
        header = [
            "# Model Log",
            f"observable_api_domains: {', '.join(self._get_effective_app_domains())}",
            f"created_at: {time.strftime('%Y-%m-%d %H:%M:%S')}",
            "",
        ]
        with open(self.prompt_dump_path, "w", encoding="utf-8") as f:
            f.write("\n".join(header))

    def _generate_completion_criteria(self) -> Tuple[str, ...]:
        """Generate the task's immutable final verification goals once."""
        criteria_prompt = (
            COMPLETION_CRITERIA_OUTCOME_COMPLETE_PROMPT
            if self.outcome_complete_criteria
            else COMPLETION_CRITERIA_PROMPT
        )
        messages = [
            {"role": "system", "content": criteria_prompt},
            {"role": "user", "content": self.task_instruction},
        ]
        last_error: Optional[Exception] = None
        for attempt in range(self.max_parse_retries):
            self._dump_prompt_entry(
                stage="completion_criteria",
                payload={"messages": messages},
                step=0,
                attempt=attempt + 1,
            )
            started_at = time.perf_counter()
            try:
                response = self.global_planner_llm(
                    messages,
                    enable_thinking=self.enable_thinking,
                    thinking_token_budget=self.thinking_token_budget,
                    preserve_thinking=self.preserve_thinking,
                    reasoning_effort=self.reasoning_effort,
                )
            finally:
                latency = time.perf_counter() - started_at
                self._planner_task_latency_seconds += latency
                self.logger.info(
                    "[latency] component=completion_criteria seconds=%.6f",
                    latency,
                )
            self._dump_prompt_entry(
                stage="completion_criteria_response",
                payload=response,
                step=0,
                attempt=attempt + 1,
            )
            try:
                payload = json.loads(
                    repair_json(self._extract_final_planner_json(str(response or "")))
                )
                if not isinstance(payload, list) or not payload:
                    raise ValueError("criteria must be a non-empty list")
                criteria: List[str] = []
                seen = set()
                for item in payload:
                    if not isinstance(item, str):
                        raise ValueError("each completion criterion must be a string")
                    criterion = re.sub(r"\s+", " ", item.strip())
                    if not criterion or criterion in seen:
                        continue
                    seen.add(criterion)
                    criteria.append(criterion)
                if not criteria:
                    raise ValueError("criteria contains no usable goals")
                if len(criteria) > 12:
                    raise ValueError("criteria must contain at most 12 high-level goals")
                result = tuple(criteria)
                self.logger.info(
                    "[completion_criteria] %s",
                    json.dumps(result, ensure_ascii=False),
                )
                return result
            except Exception as exc:
                last_error = exc
                self.logger.warning(
                    "Invalid completion criteria response (attempt %s/%s): %s",
                    attempt + 1,
                    self.max_parse_retries,
                    exc,
                )
        raise ValueError(f"Failed to generate completion criteria: {last_error}")

    def _reset_execution_state(self) -> None:
        self.operation_count = 0
        self._jev_model_name = ""
        self._jev_task_usage = self._zero_jev_usage_entry()
        self._jev_step_usage = self._zero_jev_usage_entry()
        self._planner_task_latency_seconds = 0.0
        self._planner_step_latency_seconds = 0.0
        self._jev_memory_cache_initialized = False
        self._jev_memory_cache_subgoal = ""
        self._jev_memory_start_step = None
        self.action_logs = []
        self.completion_criteria = ()
        self.completion_criteria_index = 0
        self.completed_completion_criteria = []
        self.subtask_action_log_start_index = 0
        self.global_facts = {}
        self.subgoal_anchors = []
        self.last_full_summary = None
        self.last_summary_log_index = 0
        self.last_refinement_log_count = 0
        self.last_refinement_step = 0
        self.current_subgoal = ""
        self.current_proposed_subgoal = ""
        self.consecutive_stall_count = 0
        self.current_step_context_refinement = False
        self.current_step_final_verification = False
        self.consecutive_stall_count = 0
        self.last_execution_status = "continue"
        self.last_recovery_feedback_event = None
        self.last_recovery_feedback = None
        self.last_error_feedback = None
        self.current_step_id = 0
        self.current_foreground_window_id = ""
        self.current_foreground_window_title = ""
        self.current_foreground_app = ""
        self.pending_api_image = None
        self.pending_api_image_mime_type = "image/png"

    def _start_fresh_subtask_context(self) -> None:
        """Hide prior execution history but retain durable cross-goal facts."""
        self.subtask_action_log_start_index = len(self.action_logs)
        self.subgoal_anchors = []
        self.current_subgoal = ""
        self.current_proposed_subgoal = ""
        self.last_full_summary = None
        self.last_summary_log_index = self.subtask_action_log_start_index
        self.last_refinement_log_count = self.subtask_action_log_start_index
        self.last_refinement_step = self.current_step_id
        self.last_execution_status = "continue"
        self.last_recovery_feedback_event = None
        self.last_recovery_feedback = None
        self.last_error_feedback = None
        self.consecutive_stall_count = 0
        self.current_step_context_refinement = False
        self.current_step_final_verification = False
        self.pending_api_image = None
        self._jev_memory_cache_initialized = False
        self._jev_memory_cache_subgoal = ""
        self._jev_memory_start_step = None
        self.pending_api_image_mime_type = "image/png"

    @staticmethod
    def _map_windows_foreground_app_to_api_domain(process_name: str, window_title: str) -> str:
        """Map observable Windows foreground-window data to a registered API domain."""
        process = os.path.basename(str(process_name or "")).strip().lower()
        if process.endswith(".exe"):
            process = process[:-4]
        title = str(window_title or "").strip().lower()

        direct_process_domains = {
            "chrome": "google_chrome",
            "code": "code",
            "vlc": "vlc",
        }
        if process in direct_process_domains:
            return direct_process_domains[process]

        if process in {"soffice", "soffice.bin"}:
            calc_hints = ("libreoffice calc", ".xlsx", ".xls", ".ods", ".csv")
            impress_hints = ("libreoffice impress", ".pptx", ".ppt", ".odp")
            writer_hints = ("libreoffice writer", ".docx", ".doc", ".odt", ".rtf")
            if any(hint in title for hint in calc_hints):
                return "libreoffice_calc"
            if any(hint in title for hint in impress_hints):
                return "libreoffice_impress"
            if any(hint in title for hint in writer_hints):
                return "libreoffice_writer"
        return ""

    def _extract_foreground_window_context(self) -> Tuple[str, str, str]:
        """Read the active window directly from the Windows guest via Win32."""
        controller = getattr(self.env, "controller", None)
        execute_python = getattr(controller, "execute_python_command", None)
        if not callable(execute_python):
            return "", "", ""

        window_code = r"""import ctypes
import json
import os
from ctypes import wintypes

user32 = ctypes.windll.user32
kernel32 = ctypes.windll.kernel32
user32.GetForegroundWindow.restype = wintypes.HWND
user32.GetWindowTextLengthW.argtypes = [wintypes.HWND]
user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
kernel32.OpenProcess.restype = wintypes.HANDLE
kernel32.QueryFullProcessImageNameW.argtypes = [
    wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD)
]
kernel32.CloseHandle.argtypes = [wintypes.HANDLE]

hwnd = user32.GetForegroundWindow()
result = {"window_id": str(int(hwnd or 0)), "title": "", "process_name": ""}
if hwnd:
    title_length = user32.GetWindowTextLengthW(hwnd)
    title_buffer = ctypes.create_unicode_buffer(title_length + 1)
    user32.GetWindowTextW(hwnd, title_buffer, len(title_buffer))
    result["title"] = title_buffer.value

    pid = wintypes.DWORD()
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    process_handle = kernel32.OpenProcess(0x1000, False, pid.value)
    if process_handle:
        try:
            path_buffer = ctypes.create_unicode_buffer(32768)
            path_length = wintypes.DWORD(len(path_buffer))
            if kernel32.QueryFullProcessImageNameW(
                process_handle, 0, path_buffer, ctypes.byref(path_length)
            ):
                result["process_name"] = os.path.basename(path_buffer.value)
        finally:
            kernel32.CloseHandle(process_handle)
print(json.dumps(result, ensure_ascii=False))
"""
        try:
            result = execute_python(window_code) or {}
            raw_output = str(result.get("output", "") or "").strip()
            payload = json.loads(raw_output.splitlines()[-1]) if raw_output else {}
        except Exception as exc:
            self.logger.debug("Failed to query foreground window context: %s", exc)
            return "", "", ""

        window_id = str(payload.get("window_id", "") or "").strip()
        title = str(payload.get("title", "") or "").strip()
        process_name = str(payload.get("process_name", "") or "").strip()
        app_domain = self._map_windows_foreground_app_to_api_domain(process_name, title)
        return window_id, title, app_domain

    def _refresh_foreground_app_context(self) -> None:
        window_id, window_title, app_name = self._extract_foreground_window_context()
        normalized_app = self._normalize_skill_domain(app_name)
        self.current_foreground_window_id = window_id
        self.current_foreground_window_title = window_title
        self.current_foreground_app = normalized_app
        if normalized_app:
            self.logger.info(
                "[foreground_app] app=%s window_id=%s title=%s",
                normalized_app,
                window_id or "",
                window_title or "",
            )

    def _get_dynamic_focus_domains(self) -> List[str]:
        instruction_domains = list(
            getattr(self, "instruction_api_domains", []) or []
        )
        foreground_app = self._normalize_skill_domain(getattr(self, "current_foreground_app", ""))
        if foreground_app:
            focused = [foreground_app]
            for supplemental_domain in instruction_domains:
                if supplemental_domain != foreground_app:
                    focused.append(supplemental_domain)
            return focused
        return instruction_domains

    def _set_active_recovery_feedback(self, feedback: str) -> str:
        text = str(feedback or "").strip()
        self.last_recovery_feedback = text or None
        self.last_error_feedback = text or None
        return text

    def _clear_active_recovery_feedback(self) -> None:
        self.last_recovery_feedback = None
        self.last_error_feedback = None

    def _apply_recovery_feedback_event(self) -> Optional[str]:
        if not self.last_recovery_feedback_event:
            return None
        event_type = self.last_recovery_feedback_event.get("type", "")
        event_detail = self.last_recovery_feedback_event.get("detail", "")
        return self._set_active_recovery_feedback(
            self._build_recovery_feedback(event_type, event_detail)
        )

    def _record_recovery_step(
        self,
        *,
        step: int,
        step_type: str,
        subgoal: str,
        detail: str,
        verification: str,
        next_hint: str,
        execution_status: str = "error",
        token_usage: Optional[Dict[str, Any]] = None,
        raw_response: str = "",
    ) -> None:
        self.action_logs.append({
            "step": step,
            "type": step_type,
            "execution_success": False,
            "screenshot": "",
            "subgoal": subgoal,
            "execution_status": execution_status,
            "detail": detail,
            "compact": self._build_compact_log_entry(
                step=step,
                tool_type=step_type,
                success=False,
                detail=detail,
                verification=verification,
                next_hint=next_hint,
            ),
            "step_time": 0.0,
            "token_usage": token_usage or {
                "global_planner": self._zero_usage_entry(),
                "visual_grounder": self._zero_usage_entry(),
                "state_manager": self._zero_usage_entry(),
                "jev": self._zero_jev_usage_entry(),
                "total": self._zero_usage_entry(),
            },
            "raw_response": raw_response or "",
        })


    def _should_fail_after_consecutive_stalls(self) -> bool:
        return self.consecutive_stall_count >= 3

    def _build_consecutive_stall_reason(self) -> str:
        return (
            f"Reached {self.consecutive_stall_count} consecutive stalls without meaningful progress. "
            "Marking task as failed to avoid wasting remaining planner steps."
        )

    def _dump_prompt_entry(self, stage: str, payload: Any, step: Optional[int] = None, attempt: Optional[int] = None, **metadata) -> None:
        if not self.prompt_dump_path:
            return
        self.prompt_dump_counter += 1
        entry_meta = {
            "index": self.prompt_dump_counter,
            "stage": stage,
            "step": step if step is not None else self.operation_count + 1,
        }
        if attempt is not None:
            entry_meta["attempt"] = attempt
        for key, value in metadata.items():
            if value is not None:
                entry_meta[key] = value

        payload_to_dump = payload
        if (
            stage == "global_planner"
            and isinstance(payload, dict)
            and isinstance(payload.get("messages"), list)
            and payload["messages"]
        ):
            messages = copy.deepcopy(payload["messages"])
            first_message = messages[0] if isinstance(messages[0], dict) else None
            system_content = first_message.get("content") if isinstance(first_message, dict) else None
            if first_message and first_message.get("role") == "system" and isinstance(system_content, str):
                prompt_hash = self._hash_text(system_content)
                if self.last_dumped_system_prompt_hash == prompt_hash:
                    first_message["content"] = "<same as previous global_planner system prompt>"
                else:
                    self.last_dumped_system_prompt_hash = prompt_hash
            payload_to_dump = {"messages": messages}

        sanitized_payload = self._sanitize_prompt_payload(payload_to_dump)
        with open(self.prompt_dump_path, "a", encoding="utf-8") as f:
            f.write(f"\n## Prompt {self.prompt_dump_counter:04d}\n")
            for key, value in entry_meta.items():
                f.write(f"{key}: {value}\n")
            f.write("\n")
            if isinstance(sanitized_payload, str):
                f.write(sanitized_payload.rstrip() + "\n")
            else:
                f.write(json.dumps(serialize_json(sanitized_payload), indent=2, ensure_ascii=False))
                f.write("\n")

    def _load_skill_text(self, name: str) -> str:
        path = os.path.join(self.skills_dir, name)
        if not os.path.exists(path):
            self.logger.warning(f"Skill file missing: {path}")
            return ""
        try:
            with open(path, "r", encoding="utf-8") as f:
                raw = f.read().strip()
        except Exception as e:
            self.logger.warning(f"Failed to load skill file {path}: {e}")
            return ""

        body = raw
        if raw.startswith("---\n"):
            parts = raw.split("\n---\n", 1)
            if len(parts) == 2:
                _, body = parts
        return body.strip()

    def _normalize_skill_domain(self, value: Any) -> str:
        domain = re.sub(r"[^a-z0-9_]+", "_", str(value or "").strip().lower())
        domain = re.sub(r"_+", "_", domain).strip("_")
        return domain

    def _normalize_related_app(self, value: Any) -> str:
        return self._normalize_skill_domain(str(value or "").replace("-", "_"))

    def _infer_instruction_api_domains(self, public_instruction: str) -> List[str]:
        """Infer API domains only from text explicitly exposed to the agent."""
        task_text = str(public_instruction or "").lower()
        should_add_google_drive = any(
            token in task_text
            for token in [
                "google drive",
                "googledrive",
                "gdrive",
                "google doc",
                "google docs",
                "google sheet",
                "google sheets",
                "google slide",
                "google slides",
            ]
        )
        should_add_audio = re.search(
            r"\b(?:audio|recordings?|recorded|videos?|speech|spoken|voice|voicemails?|transcri(?:be|ption))\b"
            r"|\baudio[\s-]+captcha\b|\blive[\s-]+captions?\b"
            r"|录音|视频|语音|音频验证码|实时字幕",
            str(public_instruction or ""),
            flags=re.IGNORECASE,
        ) is not None
        domains: List[str] = []
        if should_add_google_drive:
            domains.append("google_drive")
        if should_add_audio:
            domains.append("audio")
        return domains

    def _get_effective_app_domains(self) -> List[str]:
        domains: List[str] = []
        seen = set()
        for value in self._get_dynamic_focus_domains():
            normalized = self._normalize_skill_domain(value)
            if normalized and normalized not in seen:
                seen.add(normalized)
                domains.append(normalized)
        for value in ALWAYS_AVAILABLE_API_DOMAINS:
            normalized = self._normalize_skill_domain(value)
            if normalized and normalized not in seen:
                seen.add(normalized)
                domains.append(normalized)
        return domains

    def _skill_file_exists(self, name: str) -> bool:
        if not name:
            return False
        return os.path.exists(os.path.join(self.skills_dir, name))

    def _count_recent_nonprogress_steps(self, tool_type: Optional[str] = None, window: int = 3) -> int:
        count = 0
        active_logs = self.action_logs[self.subtask_action_log_start_index:]
        for log in reversed(active_logs[-max(1, int(window)):]):
            if log.get("execution_status") not in {"error", "stall"}:
                continue
            if tool_type and log.get("type") != tool_type:
                continue
            count += 1
        return count

    def _should_use_recovery_feedback_skill(self) -> bool:
        if not self._state_routing_enabled() or self.wo_sls:
            return False
        if self._get_active_recovery_feedback():
            return True
        recent_logs = self.action_logs[self.subtask_action_log_start_index:][-2:]
        return any(not log.get("execution_success", True) for log in recent_logs)

    def _get_active_recovery_feedback(self) -> str:
        if not self._state_routing_enabled() or self.wo_sls:
            return ""
        return str(self.last_recovery_feedback or self.last_error_feedback or "").strip()

    def _build_base_planner_sections(self) -> List[str]:
        return [
            self._get_global_planner_prompt(),
            self._get_response_format_prompt(),
            (
                NO_SUBTASK_EXECUTION_PROMPT
                if self.wo_subtask
                else SUBTASK_EXECUTION_PROMPT
            ),
        ]

    def _get_global_planner_prompt(self) -> str:
        if self.guest_platform == "android":
            return ANDROID_GLOBAL_PLANNER_PROMPT
        return GLOBAL_PLANNER_PROMPT if self.api_enabled else NO_API_GLOBAL_PLANNER_PROMPT

    def _get_response_format_prompt(self) -> str:
        if self.guest_platform == "android":
            return ANDROID_PLANNER_RESPONSE_FORMAT_PROMPT
        if self.wo_l2s:
            return NO_L2S_PLANNER_RESPONSE_FORMAT_PROMPT if self.api_enabled else NO_API_NO_L2S_PLANNER_RESPONSE_FORMAT_PROMPT
        if self.wo_ps:
            return WO_PS_PLANNER_RESPONSE_FORMAT_PROMPT
        if self.wo_cp:
            return NO_CP_PLANNER_RESPONSE_FORMAT_PROMPT
        if self.wo_al:
            return NO_AL_PLANNER_RESPONSE_FORMAT_PROMPT
        return PLANNER_RESPONSE_FORMAT_PROMPT if self.api_enabled else NO_API_PLANNER_RESPONSE_FORMAT_PROMPT

    def _get_jev(self):
        if self._jev is not None:
            return self._jev
        if self._jev_init_attempted:
            raise JEVError("JEV client initialization previously failed")
        self._jev_init_attempted = True
        try:
            url = os.environ.get("DECIDER_URL", DEFAULT_DECIDER_URL)
            timeout = float(os.environ.get("DECIDER_TIMEOUT", "300"))
            self._jev = DeciderHTTPClient(url=url, timeout=timeout)
            self.logger.info("[jev] configured service=%s", url)
        except Exception as exc:
            self._jev = None
            self.logger.error("[jev_error] service client initialization failed: %s", exc)
            raise JEVError("JEV service client initialization failed") from exc
        return self._jev

    def _record_jev_usage(self, result: Dict[str, Any]) -> None:
        usage = result.get("usage") or {}
        try:
            prompt_tokens = max(0, int(usage.get("input_tokens", 0) or 0))
            completion_tokens = max(0, int(usage.get("output_tokens", 0) or 0))
        except (TypeError, ValueError):
            self.logger.warning("[jev_usage] invalid usage payload: %r", usage)
            return
        model_name = str(result.get("model", "") or "").strip()
        if model_name:
            self._jev_model_name = model_name
        for target in (self._jev_step_usage, self._jev_task_usage):
            target["prompt_tokens"] += prompt_tokens
            target["completion_tokens"] += completion_tokens
            target["request_count"] += 1

    def _record_jev_latency(self, kind: str, latency_seconds: float) -> None:
        latency = max(0.0, float(latency_seconds))
        key = f"{kind}_latency_seconds"
        if key not in self._jev_step_usage:
            raise ValueError(f"Unknown JEV latency kind: {kind!r}")
        for target in (self._jev_step_usage, self._jev_task_usage):
            target["latency_seconds"] += latency
            target[key] += latency
        self.logger.info("[latency] component=jev_%s seconds=%.6f", kind, latency)

    def _build_jev_memory_state(self) -> str:
        sections = [f"Task:\n{getattr(self, 'task_instruction', '')}"]
        sections.append(f"Current subgoal:\n{self.current_subgoal or 'Not established yet'}")
        foreground = []
        if self.current_foreground_app:
            foreground.append(f"Foreground app: {self.current_foreground_app}")
        if self.current_foreground_window_title:
            foreground.append(f"Foreground window title: {self.current_foreground_window_title}")
        if foreground:
            sections.append("Current foreground/application context:\n" + "\n".join(foreground))
        if self.global_facts:
            facts_text = "\n".join(
                f"- {key} = {value}" for key, value in self.global_facts.items()
            )
            sections.append(
                "Global facts already retained and injected into the planner:\n" + facts_text
            )
        recovery_feedback = self._get_active_recovery_feedback()
        if recovery_feedback:
            sections.append("Recovery feedback:\n" + recovery_feedback)
        sections.append("Memory anchors:\n" + self._render_memory_anchors_for_jev())
        return "\n\n".join(sections)

    def _render_memory_anchors_for_jev(self) -> str:
        if not self.subgoal_anchors:
            return "None"
        chunks: List[str] = []
        for index, anchor in enumerate(self.subgoal_anchors):
            start_step = int(anchor["step"])
            end_step = (
                int(self.subgoal_anchors[index + 1]["step"]) - 1
                if index + 1 < len(self.subgoal_anchors)
                else None
            )
            chunks.append(f"A{index} | step {start_step} | {anchor['subgoal']}")
            for log in self.action_logs:
                step = int(log.get("step", 0) or 0)
                if step < start_step or (end_step is not None and step > end_step):
                    continue
                if log.get("compact") or log.get("detail"):
                    chunks.append(self._render_compact_log(log))
        return "\n".join(chunks)

    def _jev_select_memory_start_step(self) -> Optional[int]:
        if not self.subgoal_anchors:
            return None

        cache_subgoal = self.current_subgoal or ""
        if (
            self._jev_memory_cache_initialized
            and self._jev_memory_cache_subgoal == cache_subgoal
        ):
            return self._jev_memory_start_step

        self._jev_memory_cache_initialized = True
        self._jev_memory_cache_subgoal = cache_subgoal
        if len(self.subgoal_anchors) == 1:
            self._jev_memory_start_step = int(self.subgoal_anchors[0]["step"])
            return self._jev_memory_start_step
        jev = self._get_jev()
        if jev is None:
            raise JEVError("JEV memory selection is enabled but no client is available")
        criteria = {
            f"A{index}": f"Keep episodic memory from A{index} onward."
            for index in range(len(self.subgoal_anchors))
        }
        questions = {
            "memory_cutoff": {
                "type": "choice",
                "instructions": (
                    "Choose the latest safe memory anchor for planning the current subgoal. "
                    "All episodic memory before the chosen anchor will be omitted from the planner context. "
                    "Information already preserved in Global facts must not be used as a reason to retain "
                    "older memory. Retain an older anchor only when it contains necessary decision information "
                    "that is absent from Global facts and from the chosen anchor onward."
                ),
                "criteria": criteria,
            }
        }
        try:
            started_at = time.perf_counter()
            try:
                result = jev.system_one(self._build_jev_memory_state(), questions)
            finally:
                self._record_jev_latency("memory", time.perf_counter() - started_at)
            self._record_jev_usage(result)
            answer = result["answers"]["memory_cutoff"]
            anchor_id = answer["choice"]
            match = re.fullmatch(r"A(\d+)", str(anchor_id))
            if not match or int(match.group(1)) >= len(self.subgoal_anchors):
                raise ValueError(f"unusable anchor {anchor_id!r}")
            index = int(match.group(1))
            probability = (answer.get("probabilities") or {}).get(anchor_id)
            self.logger.info(
                "[jev_memory] selected=%s start_step=%s p=%s",
                anchor_id,
                self.subgoal_anchors[index]["step"],
                probability if probability is not None else "n/a",
            )
            self._jev_memory_start_step = int(self.subgoal_anchors[index]["step"])
            return self._jev_memory_start_step
        except Exception as exc:
            self.logger.error("[jev_error] memory inference failed: %s", exc)
            raise JEVError("JEV memory inference failed") from exc

    def _get_jev_api_include_threshold(self) -> float:
        raw_value = os.environ.get(
            "JEV_API_INCLUDE_THRESHOLD",
            str(DEFAULT_JEV_API_INCLUDE_THRESHOLD),
        )
        try:
            threshold = float(raw_value)
        except (TypeError, ValueError):
            self.logger.warning(
                "[jev_api] invalid JEV_API_INCLUDE_THRESHOLD=%r; using %.2f",
                raw_value,
                DEFAULT_JEV_API_INCLUDE_THRESHOLD,
            )
            return DEFAULT_JEV_API_INCLUDE_THRESHOLD
        if not 0.0 <= threshold <= 1.0:
            self.logger.warning(
                "[jev_api] JEV_API_INCLUDE_THRESHOLD=%r is outside [0, 1]; using %.2f",
                raw_value,
                DEFAULT_JEV_API_INCLUDE_THRESHOLD,
            )
            return DEFAULT_JEV_API_INCLUDE_THRESHOLD
        return threshold

    def _get_api_method_candidates(self) -> List[Tuple[str, str]]:
        candidates: List[Tuple[str, str]] = []
        seen = set()
        for domain in self._get_effective_app_domains():
            normalized = self.api_registry.normalize_domain(domain)
            for item in self.api_registry.get_domain_tools(normalized):
                function = item.get("function", {}) or {}
                name = str(function.get("name", "") or "").strip()
                if not name or name in seen:
                    continue
                seen.add(name)
                description = str(function.get("description", "") or "").strip()
                candidates.append((name, description))
        return candidates

    def _select_api_methods_for_step(self, planner_context: str) -> Optional[List[str]]:
        """Select API methods for the current planner step."""
        if not self.api_enabled or self.wo_jev_api:
            return None

        candidates = self._get_api_method_candidates()
        if not candidates:
            return []

        jev = self._get_jev()
        if jev is None:
            raise JEVError("JEV API selection is enabled but no client is available")

        questions = {}
        for index, (name, description) in enumerate(candidates):
            questions[f"api_{index}"] = {
                "type": "noul",
                "instructions": (
                    "Should this API method be included in the planner context for the next action? "
                    f"Method: {name}. Description: {description}"
                ),
                "criteria": {
                    "true": "Include this API method.",
                    "false": "This API method is not useful for the next planner action.",
                },
            }

        threshold = self._get_jev_api_include_threshold()
        try:
            started_at = time.perf_counter()
            try:
                result = jev.system_one(planner_context, questions)
            finally:
                self._record_jev_latency("api", time.perf_counter() - started_at)
            self._record_jev_usage(result)
            answers = result["answers"]
            selected = []
            scores = {}
            for index, (name, _) in enumerate(candidates):
                p_yes = float(answers[f"api_{index}"]["noul"])
                scores[name] = p_yes
                if p_yes >= threshold:
                    selected.append(name)

            # Retain evidence acquisition tools from the eligible domains.
            # Audio is task-conditioned by _infer_instruction_api_domains.
            for name, _ in candidates:
                if name.startswith(("PdfTools.", "AudioTools.")) and name not in selected:
                    selected.append(name)
            self.logger.info(
                "[jev_api_scores] subgoal=%r threshold=%.4f scores=%s",
                self.current_subgoal or "Not established yet",
                threshold,
                json.dumps(scores, sort_keys=True),
            )
            self.logger.info(
                "[jev_api] selected=%s",
                ",".join(selected) if selected else "NONE",
            )
            return selected
        except Exception as exc:
            self.logger.error("[jev_error] api inference failed: %s", exc)
            raise JEVError("JEV API inference failed") from exc

    def _get_action_channel_skill_names(self) -> List[str]:
        if self.guest_platform == "android":
            return []
        single_action_schema = not self._actions_list_enabled()
        single_action_suffix = "no_l2s" if not self._planner_subgoal_enabled() else "no_al"

        shared_skill_names: List[str] = []
        if self.api_enabled:
            api_skill_name = (
                f"api_{single_action_suffix}.md" if single_action_schema else "api.md"
            )
            shared_skill_names.append(api_skill_name)
        shared_skill_names.append(
            f"gui_{single_action_suffix}.md" if single_action_schema else "gui.md"
        )

        if self.guest_platform.startswith("win"):
            bash_skill_base = "windows"
        else:
            bash_skill_base = "bash"
        bash_skill = (
            f"{bash_skill_base}_{single_action_suffix}.md"
            if single_action_schema
            else f"{bash_skill_base}.md"
        )
        shared_skill_names.append(bash_skill)
        return [name for name in shared_skill_names if self._skill_file_exists(name)]

    def _build_action_channel_planner_sections(
        self,
        selected_api_methods: Optional[List[str]] = None,
    ) -> List[str]:
        if self.guest_platform == "android":
            return []
        sections: List[str] = []
        single_action_schema = not self._actions_list_enabled()

        for shared_skill_name in self._get_action_channel_skill_names():
            sections.append(self._load_skill_text(shared_skill_name))

        if self.api_enabled:
            api_prompt = self.api_registry.render_prompt(
                self._get_effective_app_domains(),
                single_action_schema=single_action_schema,
                selected_methods=selected_api_methods,
            )
            if api_prompt:
                sections.append(api_prompt)
        return sections

    def _build_recovery_planner_sections(self) -> List[str]:
        if self.guest_platform == "android":
            return []
        if self._should_use_recovery_feedback_skill() and self._skill_file_exists("recovery_feedback.md"):
            return [self._load_skill_text("recovery_feedback.md")]
        return []

    def _build_planner_system_prompt(
        self,
        selected_api_methods: Optional[List[str]] = None,
    ) -> str:
        sections = []
        sections.extend(self._build_base_planner_sections())
        sections.extend(self._build_action_channel_planner_sections(selected_api_methods))
        sections.extend(self._build_recovery_planner_sections())
        if self.direct_coordinate_grounding:
            sections.append(
                DIRECT_COORDINATE_GROUNDING_PROMPT
                + "\n\n"
                + (
                    "The width and height of the image are "
                    f"{self.current_screen_width} and {self.current_screen_height}. "
                    "The origin coordinate of the image is top-left corner."
                )
            )
        return "\n\n".join(section.strip() for section in sections if section)

    def _normalize_subgoal(self, value: str) -> str:
        text = re.sub(r"\s+", " ", str(value or "").strip())
        if not text:
            raise ValueError("Subgoal cannot be empty")
        return text

    def _normalize_execution_status(self, value: str) -> str:
        status = re.sub(r"\s+", " ", str(value or "").strip().lower())
        if status not in {"continue", "advance", "error", "stall", "finish"}:
            return "continue"
        return status

    def _resolve_planner_subgoal(self, value: str, tool: str = "") -> str:
        text = re.sub(r"\s+", " ", str(value or "").strip())
        if not text:
            raise ValueError("Subgoal cannot be empty")
        if text.lower() == "continue":
            if self.wo_ps:
                raise ValueError(
                    "subgoal='continue' is disabled by --wo_ps; "
                    "emit the full explicit subgoal for this turn"
                )
            if str(tool or "").strip() == "termination":
                return self.current_subgoal or "Verify task completion"
            if not self.current_subgoal:
                raise ValueError("subgoal='continue' is invalid before an initial subgoal is established")
            return self.current_subgoal
        return self._normalize_subgoal(text)

    def _parse_abstraction_payload(self, raw_text: str) -> str:
        text = str(raw_text or "").strip()
        if not self.wo_global_facts:
            try:
                lines = text.splitlines()
                global_index = next(
                    (
                        index
                        for index, line in enumerate(lines)
                        if re.match(r"^\s*GLOBAL\s*:", line, flags=re.IGNORECASE)
                    ),
                    None,
                )
                if global_index is not None:
                    header = re.sub(
                        r"^\s*GLOBAL\s*:\s*",
                        "",
                        lines[global_index],
                        flags=re.IGNORECASE,
                    )
                    fact_lines = ([header] if header else []) + lines[global_index + 1:]
                    text = "\n".join(lines[:global_index]).strip()
                    for line in fact_lines:
                        fact = str(line or "").strip()
                        if not fact or fact.upper() == "NONE" or "=" not in fact:
                            continue
                        key, value = (part.strip() for part in fact.split("=", 1))
                        if not key or not value:
                            continue
                        key = key[:GLOBAL_FACT_KEY_MAX_CHARS]
                        normalized_key = re.sub(r"[^a-z0-9]+", "_", key.lower()).strip("_")
                        if not normalized_key:
                            continue
                        key_tokens = set(normalized_key.split("_"))
                        if key_tokens.intersection(VOLATILE_GLOBAL_FACT_KEY_TOKENS):
                            self.logger.info(
                                "[global_fact] ignored volatile key=%s",
                                key,
                            )
                            continue
                        value = value[:GLOBAL_FACT_VALUE_MAX_CHARS]
                        self._store_global_fact(normalized_key, value)
            except Exception as exc:
                self.logger.warning("Failed to parse optional GLOBAL facts: %s", exc)
        summary = re.sub(r"\s+", " ", text)
        return summary or "Step abstraction failed due to error."

    def _store_global_fact(self, key: str, value: str) -> bool:
        """Store one bounded, deduplicated persistent fact."""
        normalized_key = re.sub(r"[^a-z0-9]+", "_", str(key).lower()).strip("_")
        normalized_value = re.sub(r"\s+", " ", str(value).strip())
        if not normalized_key or not normalized_value:
            return False

        if normalized_key in self.global_facts:
            self.global_facts[normalized_key] = normalized_value
            self.logger.info(
                "[global_fact] updated %s=%s", normalized_key, normalized_value
            )
            return True

        value_is_location = (
            "://" in normalized_value
            or re.match(r"^[a-zA-Z]:[\\/]", normalized_value) is not None
            or normalized_value.startswith("/")
        )
        duplicate_key = (
            next(
                (
                    existing_key
                    for existing_key, existing_value in self.global_facts.items()
                    if re.sub(r"\s+", " ", str(existing_value).strip())
                    == normalized_value
                ),
                None,
            )
            if value_is_location
            else None
        )
        if duplicate_key is not None:
            self.logger.info(
                "[global_fact] ignored duplicate key=%s existing_key=%s",
                normalized_key,
                duplicate_key,
            )
            return False

        if len(self.global_facts) >= GLOBAL_FACT_MAX_ITEMS:
            self.logger.info(
                "[global_fact] ignored capacity key=%s max_items=%d",
                normalized_key,
                GLOBAL_FACT_MAX_ITEMS,
            )
            return False

        self.global_facts[normalized_key] = normalized_value
        self.logger.info("[global_fact] set %s=%s", normalized_key, normalized_value)
        return True

    def _build_global_fact_update_prompt(self) -> str:
        """Expose the bounded store so step abstraction can reuse semantic keys."""
        if self.global_facts:
            facts_text = "\n".join(
                f"- {key} = {value}" for key, value in self.global_facts.items()
            )
        else:
            facts_text = "NONE"
        return (
            "\n\nCurrent persistent facts already stored:\n"
            f"{facts_text}\n\n"
            "Fact update rules:\n"
            "- Compare the latest observation with every stored fact above.\n"
            "- If the same logical fact changed, emit the exact existing key with its new value.\n"
            "- Add a new key only when no existing key expresses the same meaning.\n"
            "- Do not repeat unchanged facts; they remain stored automatically.\n"
            "- If nothing should be updated or added, emit `GLOBAL:\nNONE`."
        )

    def _s2l_enabled(self) -> bool:
        return not self.wo_s2l

    def _planner_subgoal_enabled(self) -> bool:
        return not self.wo_l2s

    def _candidate_proposals_enabled(self) -> bool:
        return (not self.wo_l2s) and (not self.wo_cp)

    def _actions_list_enabled(self) -> bool:
        return (not self.wo_l2s) and (not self.wo_al)

    def _state_routing_enabled(self) -> bool:
        return self._s2l_enabled() and not self.wo_sr

    def _step_abstraction_subgoal(self) -> str:
        # Step Abstraction runs while the current planner decision is being
        # executed, before S2L commits a subgoal transition.  Condition the
        # evidence on the subgoal that selected the action, not the previous
        # committed subgoal.
        return self.current_proposed_subgoal or self.current_subgoal or "None"

    def _truncate_raw_evidence(self, value: Any, limit: int = 3000) -> str:
        text = str(value or "").strip()
        if len(text) <= limit:
            return text
        return text[:limit] + f" ... [truncated {len(text) - limit} chars]"

    def _build_raw_step_evidence(
        self,
        action_description: str,
        recovery_hint: str = "",
        bash_context: Optional[Dict[str, Any]] = None,
    ) -> str:
        """Render deterministic execution evidence without semantic abstraction."""
        if bash_context is not None:
            return (
                f"action={action_description}; status={bash_context.get('status', '')}; "
                f"exitcode={bash_context.get('exitcode', '')}; "
                f"raw_output={self._truncate_raw_evidence(bash_context.get('logs', '')) or '<empty>'}"
            )
        observation = "no visible change" if recovery_hint else "environment changed"
        evidence = f"action={action_description}; observation={observation}"
        if recovery_hint:
            evidence += f"; execution_note={self._truncate_raw_evidence(recovery_hint, 500)}"
        return evidence

    def _build_baseline_step_abstraction_prompt(self, action_description: str) -> str:
        return (
            "Compare the latest observations and summarize what happened in 1-2 concise sentences.\n\n"
            f"Task instruction: {getattr(self, 'task_instruction', '') or 'None'}\n"
            f"Action: {action_description}\n\n"
            "Rules:\n"
            "- Describe what changed, or say no visible change.\n"
            "- Mention clear errors if shown.\n"
            "- Do not judge subgoal status or long-horizon task completion.\n"
            "- Keep the summary concise and concrete.\n"
            "- For bash/API output, preserve exact task-relevant identifiers from the output, especially paths, filenames, URLs, IDs, sheet/table/column names, window titles, counts, and selected values.\n"
            "- Use the task instruction to decide which output details are key; do not replace needed paths or IDs with generic wording."
        )

    def _build_completed_condition_monitor_prompt(self) -> str:
        """Build the per-step preservation check for previously completed goals."""
        completed_conditions = [
            re.sub(r"\s+", " ", str(condition or "").strip())
            for condition in getattr(self, "completed_completion_criteria", [])
            if str(condition or "").strip()
        ]
        if not completed_conditions:
            return ""

        condition_lines = "\n".join(
            f"{index}. {condition}"
            for index, condition in enumerate(completed_conditions, start=1)
        )
        return (
            "\n\nPreviously completed conditions that this step must preserve:\n"
            f"{condition_lines}\n\n"
            "Also check whether this latest step changed any previously completed condition. "
            "After the step summary, add one concise sentence that explicitly names every condition "
            "that was changed and how it changed. Report unobserved conditions as UNKNOWN; "
            "do not claim they remain satisfied merely because no change was visible."
        )

    def _mark_current_step_event(self, field: str) -> None:
        if field == "context_refinement":
            self.current_step_context_refinement = True
        elif field == "final_verification":
            self.current_step_final_verification = True
        else:
            return

        step = self.current_step_id or (self.operation_count + 1)
        for log in self.action_logs:
            if log.get("step") == step:
                log[field] = True

    def _current_step_event_fields(self) -> Dict[str, bool]:
        return {
            "context_refinement": bool(getattr(self, "current_step_context_refinement", False)),
            "final_verification": bool(getattr(self, "current_step_final_verification", False)),
        }

    def _ensure_action_log_event_defaults(self) -> None:
        for log in self.action_logs:
            log.setdefault("context_refinement", False)
            log.setdefault("final_verification", False)
            log.setdefault("evidence_mode", "raw" if self.wo_sa else "semantic")
            log.setdefault("state_routing_applied", self._state_routing_enabled())

    def _record_termination_attempt(
        self,
        *,
        step: int,
        detail: str,
        verification: str,
        next_hint: str,
        screenshot_file: str = "",
        token_usage: Optional[Dict[str, Any]] = None,
    ) -> None:
        self.action_logs.append({
            "step": step,
            "type": "termination_attempt",
            "execution_success": False,
            "screenshot": screenshot_file,
            "subgoal": self._step_abstraction_subgoal() or "Verify the current goal",
            "execution_status": "stall",
            "detail": detail,
            "compact": self._build_compact_log_entry(
                step=step,
                tool_type="termination_attempt",
                success=False,
                detail=detail,
                verification=verification,
                next_hint=next_hint,
            ),
            "step_time": 0.0,
            "token_usage": token_usage or {
                "global_planner": self._zero_usage_entry(),
                "visual_grounder": self._zero_usage_entry(),
                "state_manager": self._zero_usage_entry(),
                "total": self._zero_usage_entry(),
            },
            **self._current_step_event_fields(),
        })

    def _run_final_verification(self, verification_targets: List[str]) -> Tuple[bool, str]:
        latest_screenshot = self._wait_until_screenshot_available(timeout_seconds=1.5)
        latest_screenshot_b64 = (
            base64.b64encode(latest_screenshot).decode("utf-8") if latest_screenshot else ""
        )
        history_lines = [
            self._render_compact_log(log)
            for log in self.action_logs[self.subtask_action_log_start_index:]
            if log.get("compact") or log.get("detail")
        ]
        if self.guest_platform == "android":
            verification_prompt = ANDROID_FINAL_VERIFICATION_PROMPT
        else:
            verification_prompt = (
                NO_L2S_FINAL_VERIFICATION_PROMPT
                if not self._planner_subgoal_enabled()
                else FINAL_VERIFICATION_PROMPT
            )
        targets_text = "\n".join(f"- {target}" for target in verification_targets)
        verification_context = (
            f"Original task:\n{self.task_instruction}\n\n"
            f"Verification targets that must all be satisfied now:\n{targets_text}\n\n"
        )
        if self._planner_subgoal_enabled():
            verification_context += f"Current subgoal:\n{self._step_abstraction_subgoal()}\n\n"
        verification_context += "Current subtask execution history:\n" + (
            "\n".join(history_lines) if history_lines else "None"
        )
        messages = [
            {"role": "system", "content": verification_prompt},
            {"role": "user", "content": verification_context},
        ]
        if latest_screenshot_b64:
            messages.append({
                "role": "user",
                "content": [
                    {"type": "input_text", "text": "Latest screenshot at this termination attempt:"},
                    {"type": "input_image", "image_url": f"data:image/png;base64,{latest_screenshot_b64}"},
                ],
            })
        else:
            self.logger.warning("Final verification is proceeding without a latest screenshot.")

        self._dump_prompt_entry(stage="final_verification", payload={"messages": messages})
        response = self.state_manager_llm(
            messages,
            enable_thinking=self.enable_thinking,
            thinking_token_budget=self.thinking_token_budget,
            preserve_thinking=self.preserve_thinking,
        )
        self._dump_prompt_entry(stage="final_verification_response", payload=response)
        result = str(response or "").strip()
        match = re.fullmatch(r"(?is)(PASS|FAIL)\s*:\s*(\S(?:.*\S)?)", result)
        if match:
            status = match.group(1).upper()
            reason = re.sub(r"\s+", " ", match.group(2)).strip()
            return status == "PASS", reason
        self.logger.warning(
            "Final verification returned invalid text. Treating as fail. Response=%r",
            response,
        )
        return False, "Final verifier returned an invalid response. Completion was not confirmed."

    def _build_subgoal_context_lines(self) -> List[str]:
        if not self._planner_subgoal_enabled():
            return []
        lines = []
        if not self.wo_ps and self.current_subgoal:
            lines.append(f"Current subgoal: {self.current_subgoal}")
            lines.append(
                "If the next action still pursues or verifies this subgoal, output subgoal='continue'. "
                "Do not rename the same stage with an action method such as scrolling, clicking, opening, or running a script."
            )
        return lines

    def _append_context_section(self, sections: List[str], title: str, content: Optional[str]) -> None:
        text = str(content or "").strip()
        if text:
            sections.append(f"{title}:\n{text}")

    def _build_condensed_history_items(
        self,
        *,
        include_summary: bool = True,
        start_step: Optional[int] = None,
        max_turns: Optional[int] = None,
    ) -> List[str]:
        history_items: List[str] = []

        active_logs = self.action_logs[self.subtask_action_log_start_index:]
        if start_step is not None:
            logs_to_use = [
                log
                for log in active_logs
                if int(log.get("step", 0) or 0) >= int(start_step)
            ]
        elif self.last_full_summary:
            if include_summary:
                history_items.append(self.last_full_summary)
            summary_offset = max(
                self.last_summary_log_index,
                self.subtask_action_log_start_index,
            )
            logs_to_use = self.action_logs[summary_offset:]
        else:
            logs_to_use = active_logs

        if max_turns is not None:
            turn_limit = max(0, int(max_turns))
            if not turn_limit:
                logs_to_use = []
            else:
                # A planner turn may execute multiple actions, all recorded with
                # the same step id. Keep every action from the latest N turns
                # instead of treating each action log as a separate turn.
                selected_turns = set()
                first_selected_log = len(logs_to_use)
                for index in range(len(logs_to_use) - 1, -1, -1):
                    turn_id = int(logs_to_use[index].get("step", 0) or 0)
                    if turn_id not in selected_turns:
                        if len(selected_turns) >= turn_limit:
                            break
                        selected_turns.add(turn_id)
                    first_selected_log = index
                logs_to_use = logs_to_use[first_selected_log:]

        for log in logs_to_use:
            if log.get("compact") or log.get("detail"):
                history_items.append(self._render_compact_log(log))
        return history_items

    def _get_current_date_context(self) -> str:
        return time.strftime("%Y-%m-%d (%A)")

    def _build_planner_context_message(
        self,
        *,
        include_task_header: bool,
        history_items: Optional[List[str]] = None,
        prompt_text: str = "",
        observation_text: str = "",
        recovery_feedback_text: str = "",
        global_facts: Optional[List[Tuple[str, str]]] = None,
    ) -> Optional[Dict]:
        sections: List[str] = []

        if include_task_header:
            self._append_context_section(sections, "Task", self.task_instruction)
            if self.wo_subtask:
                criteria_text = "\n".join(
                    f"- {criterion}" for criterion in self.completion_criteria
                )
                self._append_context_section(
                    sections,
                    "Verification goals (all required)",
                    criteria_text,
                )
            elif self.completion_criteria_index < len(self.completion_criteria):
                completed_criteria_text = "\n".join(
                    f"- {criterion}"
                    for criterion in self.completed_completion_criteria
                )
                self._append_context_section(
                    sections,
                    (
                        "Completed verification goals "
                        "(immutable states; preserve exactly throughout this subtask)"
                    ),
                    completed_criteria_text,
                )
                if completed_criteria_text:
                    sections.append(
                        "Preservation requirement:\n"
                        "The completed states above must remain unchanged. Do not disable, close, "
                        "overwrite, remove, replace, or otherwise invalidate any of them while "
                        "working on the current goal. If an unavoidable interaction changes one, "
                        "restore and verify its exact prior satisfied state before terminating "
                        "this subtask."
                    )
                criterion = self.completion_criteria[self.completion_criteria_index]
                self._append_context_section(
                    sections,
                    (
                        "Current verification goal "
                        f"({self.completion_criteria_index + 1}/{len(self.completion_criteria)})"
                    ),
                    criterion,
                )
            foreground_lines = []
            if self.current_foreground_app:
                foreground_lines.append(f"Foreground app: {self.current_foreground_app}")
            if self.current_foreground_window_title:
                foreground_lines.append(f"Foreground window title: {self.current_foreground_window_title}")
            if foreground_lines:
                sections.append("\n".join(foreground_lines))
            if self.last_full_summary and not self.wo_jev_memory:
                self._append_context_section(sections, "Summary of previous steps", self.last_full_summary)

        subgoal_lines = self._build_subgoal_context_lines()
        if subgoal_lines:
            sections.append("\n\n".join(subgoal_lines))

        if global_facts:
            facts_text = "\n".join(f"- {key} = {value}" for key, value in global_facts)
            self._append_context_section(sections, "Global facts", facts_text)

        if history_items:
            history_text = "\n".join(str(item).strip() for item in history_items if str(item).strip())
            self._append_context_section(sections, "Execution history", history_text)

        self._append_context_section(sections, "Observation from previous action", observation_text)
        self._append_context_section(sections, "Recovery feedback", recovery_feedback_text)

        prompt_text = str(prompt_text or "").strip()
        if prompt_text:
            sections.append(prompt_text)

        if not sections:
            return None
        return {"role": "user", "content": "\n\n".join(sections)}

    def _is_gui_tool(self, tool: str) -> bool:
        return str(tool or "").strip().lower() in GUI_ACTION_TOOLS

    def _build_compact_log_entry(
        self,
        step: int,
        tool_type: str,
        success: bool,
        detail: str,
        verification: str = "",
        next_hint: str = "",
    ) -> Dict:
        detail = re.sub(r"\s+", " ", str(detail or "").strip())
        verification = re.sub(r"\s+", " ", str(verification or "").strip())
        next_hint = re.sub(r"\s+", " ", str(next_hint or "").strip())
        return {
            "intent": self.current_thought if self.current_thought else "",
            "verified": verification,
            "next_hint": next_hint,
            "evidence_mode": "raw" if self.wo_sa else "semantic",
        }

    def _render_compact_log(self, log: Dict) -> str:
        compact = log.get("compact") or {}
        parts = [
            f"Step {log.get('step', '?')}",
            f"tool={log.get('type', '')}",
            f"execution_result={'success' if log.get('execution_success', False) else 'failure'}",
        ]
        if log.get("subgoal"):
            parts.append(f"subgoal={log.get('subgoal')}")
        if self._state_routing_enabled() and log.get("execution_status"):
            parts.append(f"execution_status={log.get('execution_status')}")
        detail = log.get("detail") or compact.get("detail") or ""
        if detail:
            parts.append(f"detail={detail}")
        if compact.get("intent"):
            parts.append(f"planner_intent={compact['intent']}")
        if compact.get("verified"):
            parts.append(f"model_summary={compact['verified']}")
        if log.get("raw_tool_output"):
            parts.append(f"raw_tool_output={self._truncate_raw_evidence(log['raw_tool_output'], 1800)}")
        if self._state_routing_enabled() and compact.get("next_hint"):
            parts.append(f"next_hint={compact['next_hint']}")
        return " | ".join(parts)

    def _maybe_refine_context(self, reason: str = "") -> None:
        # The --wo_jev_memory baseline follows PromptAgent's trajectory policy:
        # it supplies only the latest three prior turns, without a recursive
        # context-refinement summary. JEV mode performs its own anchor-based
        # memory selection and does not use recursive refinement either.
        return

    def _derive_initial_execution_status(self, decision: Dict) -> str:
        if not self._planner_subgoal_enabled():
            if decision.get("_terminal_action_reached") is True:
                return "finish"
            return "continue"
        proposed_subgoal = self._normalize_subgoal(decision.get("subgoal", ""))
        if decision.get("_terminal_action_reached") is True:
            return "finish"
        if self.current_subgoal and proposed_subgoal != self.current_subgoal:
            return "advance"
        return "continue"

    def _assign_unrouted_termination_status(self, decision: Dict) -> str:
        """Assign the shadow finish state retained by --wo_sr."""
        if not self._s2l_enabled() or not self.wo_sr:
            return ""

        status = self._derive_initial_execution_status(decision)
        decision["execution_status"] = status
        step = self.current_step_id or (self.operation_count + 1)
        self.logger.info(
            "[execution_status] step=%s status=%s subgoal=%s",
            step,
            status,
            decision.get("subgoal", ""),
        )
        status = self._record_subgoal_transition(decision)
        self.logger.info(
            "[state_routing] step=%s assigned_status=%s applied=false",
            step,
            status,
        )
        return status

    def _refine_execution_status(self, initial_status: str, decision: Dict) -> str:
        if initial_status == "finish":
            return "finish"
        if self.wo_sls:
            return initial_status

        proposed_subgoal = "" if not self._planner_subgoal_enabled() else self._normalize_subgoal(decision.get("subgoal", ""))
        latest_log = self.action_logs[-1] if self.action_logs else {}

        if latest_log.get("execution_success") is False:
            return "error"

        def is_no_change_log(log: Dict[str, Any]) -> bool:
            if self.wo_sa:
                if log.get("observed_change") is False:
                    return True
                if log.get("observed_change") is True:
                    return False
            log_verified = str((log.get("compact") or {}).get("verified", "") or "").lower()
            return "no visible change" in log_verified or "timeout/no visible change" in log_verified

        def is_no_change_step(step_logs: List[Dict[str, Any]]) -> bool:
            if any(log.get("type") == "bash_execution" for log in step_logs):
                return False
            return any(is_no_change_log(log) for log in step_logs)

        if is_no_change_log(latest_log):
            same_subgoal_steps: List[List[Dict[str, Any]]] = []
            current_step_logs: List[Dict[str, Any]] = []
            current_step = None
            for log in reversed(self.action_logs):
                if self._planner_subgoal_enabled() and log.get("subgoal") and log.get("subgoal") != proposed_subgoal:
                    break
                log_step = log.get("step")
                if current_step is None:
                    current_step = log_step
                if log_step != current_step:
                    same_subgoal_steps.append(current_step_logs)
                    current_step_logs = []
                    current_step = log_step
                current_step_logs.append(log)
            if current_step_logs:
                same_subgoal_steps.append(current_step_logs)

            no_change_count = 0
            for step_logs in same_subgoal_steps:
                if is_no_change_step(step_logs):
                    no_change_count += 1
                else:
                    break
            if no_change_count >= 3:
                return "stall"
        return initial_status

    def _apply_step_log_status(self, *, step: int, subgoal: str, status: str) -> None:
        normalized_subgoal = self._normalize_subgoal(subgoal)
        normalized_status = self._normalize_execution_status(status)
        for log in reversed(self.action_logs):
            if log.get("step") != step:
                if log.get("step", 0) < step:
                    break
                continue
            log["subgoal"] = normalized_subgoal
            log["execution_status"] = normalized_status

    def _record_subgoal_transition(self, decision: Dict) -> str:
        proposed_subgoal = "" if not self._planner_subgoal_enabled() else self._normalize_subgoal(decision.get("subgoal", ""))
        previous_subgoal = self.current_subgoal
        status = self._normalize_execution_status(decision.get("execution_status", "continue"))
        target_step = self.current_step_id or (self.operation_count + 1)
        if not self._planner_subgoal_enabled():
            for log in reversed(self.action_logs):
                if log.get("step") != target_step:
                    if log.get("step", 0) < target_step:
                        break
                    continue
                log["execution_status"] = status
        else:
            self._apply_step_log_status(step=target_step, subgoal=proposed_subgoal, status=status)

        self.last_execution_status = status

        if status == "stall":
            self.consecutive_stall_count += 1
        else:
            self.consecutive_stall_count = 0

        if not self._planner_subgoal_enabled():
            return status
        if not previous_subgoal:
            self.current_subgoal = proposed_subgoal
        elif proposed_subgoal != previous_subgoal:
            self.current_subgoal = proposed_subgoal

        if (not previous_subgoal or proposed_subgoal != previous_subgoal) and not any(
            int(anchor.get("step", -1)) == int(target_step)
            and anchor.get("subgoal") == proposed_subgoal
            for anchor in self.subgoal_anchors
        ):
            self.subgoal_anchors.append({"step": int(target_step), "subgoal": proposed_subgoal})

        return status

    def _build_recovery_feedback(self, event_type: str, detail: str = "") -> str:
        detail = re.sub(r"\s+", " ", str(detail or "").strip())
        if event_type == "loop_detected":
            return (
                "Recovery feedback: repeated the same action/result loop. Do not retry the same target.\n"
                "Switch target, switch tool, or mark the current subgoal as stalled."
            )
        if event_type == "no_visible_change":
            return (
                "Recovery feedback: the last action produced no visible change before timeout.\n"
                "Re-locate the target, try a different interaction, or switch tools."
                + (f"\nContext: {detail}" if detail else "")
            )
        if event_type == "observation_unavailable":
            return ("Recovery feedback: the observation failed after dispatch; execution outcome is unknown. "
                    "Inspect a fresh screenshot and effective state before choosing the next action. "
                    "Do not blindly replay the previous action or toggle. " + detail)
        if event_type == "tool_execution_failed":
            return (
                "Recovery feedback: the last tool execution failed.\n"
                "Fix the concrete failure instead of repeating the same action."
                + (f"\nError: {detail}" if detail else "")
            )
        if event_type == "termination_verification_failed":
            return (
                "Recovery feedback: final verification did not confirm the current verification goal.\n"
                "Finish the missing state, verify it directly, and only then terminate again."
                + (f"\nContext: {detail}" if detail else "")
            )
        return detail or "Recovery feedback: reassess the current subgoal and choose a different strategy."

    def _screenshots_meaningfully_different(self, before_screenshot: bytes, after_screenshot: bytes) -> bool:
        if not before_screenshot or not after_screenshot:
            return False
        if before_screenshot == after_screenshot:
            return False
        try:
            before_img = Image.open(io.BytesIO(before_screenshot))
            after_img = Image.open(io.BytesIO(after_screenshot))
            if before_img.size != after_img.size:
                return True
            cropped_before, cropped_after = get_change_roi(
                before_img,
                after_img,
                margin=self.roi_margin,
            )
            return cropped_before is not None and cropped_after is not None
        except Exception:
            return self._hash_bytes(before_screenshot) != self._hash_bytes(after_screenshot)

    def _wait_for_stable_screenshot(
        self,
        timeout_seconds: float,
        stable_repeats: int = 5,
        interval_seconds: float = 1.0,
    ) -> Optional[bytes]:
        stable_repeats = max(1, int(stable_repeats))
        interval_seconds = max(0.2, float(interval_seconds))
        roi_ratio_threshold = 0.02
        deadline = time.time() + max(interval_seconds, float(timeout_seconds))
        previous_screenshot = None
        latest_screenshot = None
        stable_count = 0

        while time.time() < deadline:
            current_screenshot = self._wait_until_screenshot_available(timeout_seconds=interval_seconds)
            if current_screenshot is None:
                previous_screenshot = None
                stable_count = 0
                self.logger.info("Stable screenshot check: capture unavailable; waiting for next frame.")
            else:
                latest_screenshot = current_screenshot
                if previous_screenshot is None:
                    stable_count = 1
                    self.logger.info(
                        f"Stable screenshot check: first frame captured; stable_count={stable_count}/{stable_repeats}."
                    )
                else:
                    try:
                        before_img = Image.open(io.BytesIO(previous_screenshot))
                        current_img = Image.open(io.BytesIO(current_screenshot))
                        if before_img.size != current_img.size:
                            roi_ratio = 1.0
                        else:
                            cropped_before, _ = get_change_roi(
                                before_img,
                                current_img,
                                margin=0,
                            )
                            if cropped_before is None:
                                roi_ratio = 0.0
                            else:
                                total_area = max(1, before_img.size[0] * before_img.size[1])
                                roi_area = cropped_before.size[0] * cropped_before.size[1]
                                roi_ratio = roi_area / total_area
                    except Exception:
                        roi_ratio = 0.0 if current_screenshot == previous_screenshot else 1.0

                    if roi_ratio <= roi_ratio_threshold:
                        stable_count += 1
                    else:
                        stable_count = 1
                    self.logger.info(
                        "Stable screenshot check: roi_ratio=%.6f threshold=%.6f stable_count=%d/%d",
                        roi_ratio,
                        roi_ratio_threshold,
                        stable_count,
                        stable_repeats,
                    )
                previous_screenshot = current_screenshot
                if stable_count >= stable_repeats:
                    return latest_screenshot
            time.sleep(interval_seconds)

        if latest_screenshot is not None and stable_count < stable_repeats:
            self.logger.warning(
                "Stable screenshot check timed out; continuing with latest capture (stable_count=%d/%d).",
                stable_count,
                stable_repeats,
            )
        return latest_screenshot

    def _wait_for_environment_change(
        self,
        before_screenshot: bytes,
        timeout_seconds: Optional[float] = None,
        initial_after_screenshot: Optional[bytes] = None,
    ) -> Tuple[bytes, bool, float]:
        timeout = self.explicit_wait_timeout if timeout_seconds is None else max(1.0, float(timeout_seconds))
        start_time = time.time()
        latest_screenshot = initial_after_screenshot
        if latest_screenshot:
            try:
                with Image.open(io.BytesIO(latest_screenshot)) as image:
                    image.verify()
                with Image.open(io.BytesIO(latest_screenshot)) as image:
                    image.load()
            except (OSError, ValueError, SyntaxError):
                latest_screenshot = None
        stable_screenshot = self._wait_for_stable_screenshot(timeout_seconds=timeout, stable_repeats=2)
        if stable_screenshot is not None:
            latest_screenshot = stable_screenshot
        if latest_screenshot is None:
            raise RuntimeError("OBSERVATION_UNAVAILABLE: action may already have executed; refresh state before any retry")
        changed_detected = self._screenshots_meaningfully_different(before_screenshot, latest_screenshot)
        return latest_screenshot, changed_detected, time.time() - start_time

    def _wait_until_screenshot_available(
        self,
        timeout_seconds: Optional[float] = None,
    ) -> Optional[bytes]:
        timeout = self.screenshot_wait_timeout if timeout_seconds is None else max(0.5, float(timeout_seconds))
        start_time = time.time()
        while True:
            try:
                screenshot = self.env.controller.get_screenshot()
                if screenshot:
                    with Image.open(io.BytesIO(screenshot)) as image:
                        image.verify()
                    with Image.open(io.BytesIO(screenshot)) as image:
                        image.load()
                    return screenshot
            except Exception as exc:
                self.logger.warning("Screenshot capture/decode failed; retry observation: %s", exc)
            elapsed = time.time() - start_time
            if elapsed >= timeout:
                return None
            time.sleep(min(self.wait_poll_interval, max(0.0, timeout - elapsed)))

    def _evaluate_once(self) -> float:
        """Run the benchmark evaluator exactly once after UI stabilization."""
        self.logger.info("Waiting for UI to stabilize before evaluation...")
        evaluation_screenshot = self._wait_for_stable_screenshot(timeout_seconds=30.0)
        if evaluation_screenshot is None:
            self.logger.warning("Failed to capture any screenshot before evaluation; continuing anyway.")
        try:
            self._force_save_office_document()
        except Exception as save_error:
            # Saving here is a best-effort safeguard.  The agent may already
            # have saved the document and then closed LibreOffice, in which
            # case the UNO document has no CurrentController.  Do not turn a
            # valid file-based evaluation into a zero merely because this
            # redundant save could not be issued.
            self.logger.warning(
                "Best-effort LibreOffice save before evaluation failed: %s. "
                "Continuing with the persisted file.",
                save_error,
            )
        # Evaluators are not consistent about returning numeric scores: some
        # binary metrics return bool. Normalize to 0.0/1.0-compatible floats.
        return float(self.env.evaluate())

    def _force_save_office_document(self) -> None:
        """Synchronously persist an open LibreOffice document before evaluation."""
        office_domains = {
            "libreoffice_calc": "CalcTools.save",
            "libreoffice_writer": "WriterTools.save",
            "libreoffice_impress": "ImpressTools.save",
        }
        active_domains = set(self._get_effective_app_domains())
        selected = [
            (domain, call_name)
            for domain, call_name in office_domains.items()
            if domain in active_domains
        ]
        if not selected:
            return

        domain, call_name = selected[0]
        self.logger.info("Force-saving LibreOffice document via %s before evaluation...", call_name)
        execution = self.api_registry.invoke(domain, call_name, [], {}, self.env)
        raw_result = execution.get("raw_result")
        payload = execution.get("payload") or {}
        status = str(payload.get("status", "") or "success")
        if status != "success" or raw_result is not True:
            raise RuntimeError(
                f"Forced LibreOffice save failed: call={call_name}, "
                f"status={status}, result={raw_result}, payload={payload}"
            )
        self.logger.info("Forced LibreOffice save completed via %s.", call_name)

    def _get_usage_snapshot(self) -> Dict:
        """Get current token usage snapshot from all LLMs."""
        global_planner_cost, global_planner_prompt, global_planner_completion, global_planner_images = self.global_planner_llm.get_usage()
        visual_grounder_cost, visual_grounder_prompt, visual_grounder_completion, visual_grounder_images = self.visual_grounder_llm.get_usage()
        state_manager_cost, state_manager_prompt, state_manager_completion, state_manager_images = self.state_manager_llm.get_usage()

        return {
            "global_planner": {
                "cost": global_planner_cost,
                "prompt_tokens": global_planner_prompt,
                "completion_tokens": global_planner_completion,
                "image_count": global_planner_images
            },
            "visual_grounder": {
                "cost": visual_grounder_cost,
                "prompt_tokens": visual_grounder_prompt,
                "completion_tokens": visual_grounder_completion,
                "image_count": visual_grounder_images
            },
            "state_manager": {
                "cost": state_manager_cost,
                "prompt_tokens": state_manager_prompt,
                "completion_tokens": state_manager_completion,
                "image_count": state_manager_images
            }
        }

    def _calculate_usage_delta(self, before: Dict, after: Dict) -> Dict:
        """Calculate the difference in token usage between two snapshots."""
        delta = {}
        for model in ["global_planner", "visual_grounder", "state_manager"]:
            delta[model] = {
                "cost": after[model]["cost"] - before[model]["cost"],
                "prompt_tokens": after[model]["prompt_tokens"] - before[model]["prompt_tokens"],
                "completion_tokens": after[model]["completion_tokens"] - before[model]["completion_tokens"],
                "image_count": after[model]["image_count"] - before[model]["image_count"]
            }
        return delta

    def _hash_text(self, text: str) -> str:
        """Create a stable fingerprint for text."""
        if text is None:
            text = ""
        return hashlib.sha256(str(text).encode("utf-8", errors="replace")).hexdigest()

    def _hash_bytes(self, content: bytes) -> str:
        """Create a stable fingerprint for bytes."""
        return hashlib.sha256(content or b"").hexdigest()

    def _normalize_gui_action_for_loop(self, action: str) -> str:
        """Normalize a GUI action for repeated-action detection."""
        return str(action or "").strip()

    def _get_loop_action_fingerprint(self, action: Any) -> str:
        """Compute the per-action fingerprint stored in execution logs."""
        tool_input = str(action or "").strip()
        tool = self._infer_tool_from_action(tool_input)
        if tool == "bash_execution":
            tool_input = self._normalize_bash_command(tool_input)
        elif tool == "gui_action":
            tool_input = self._normalize_pyautogui_code(tool_input)
        return self._hash_text(tool_input)

    def _get_decision_action_fingerprint(self, decision: Dict) -> str:
        """Compute action fingerprint from current decision before execution."""
        normalized_actions = []
        for action in decision.get("actions", []):
            tool_input = str(action or "").strip()
            tool = self._infer_tool_from_action(tool_input)
            if tool == "bash_execution":
                tool_input = self._normalize_bash_command(tool_input)
            elif tool == "gui_action":
                tool_input = self._normalize_gui_action_for_loop(tool_input)
            normalized_actions.append(tool_input)
        if not normalized_actions:
            return ""
        return self._hash_text(json.dumps(normalized_actions, ensure_ascii=False))

    def _detect_repeated_gui_description(self, decision: Dict) -> Optional[str]:
        """Fail fast if the same gui_action input is planned 3 consecutive times."""
        actions = decision.get("actions", [])
        if len(actions) != 1 or self._infer_tool_from_action(actions[0]) != "gui_action":
            return None

        normalized_description = self._hash_text(
            json.dumps(
                [self._normalize_gui_action_for_loop(actions[0])],
                ensure_ascii=False,
            )
        )
        if not normalized_description:
            return None

        repeat_count = 1  # Count current candidate decision.
        for log in reversed(self.action_logs):
            if log.get("type") != "gui_action":
                break
            if (log.get("decision_gui_fingerprint") or "") != normalized_description:
                break
            repeat_count += 1

        if repeat_count >= 3:
            return (
                "Detected repeated gui_action loop: "
                f"same gui_action input repeated {repeat_count} consecutive times."
            )
        return None

    def _detect_execution_loop(self, decision: Dict) -> Optional[str]:
        """Detect strict loops with identical action/result fingerprints."""
        actions = decision.get("actions", [])
        tools = [self._infer_tool_from_action(action) for action in actions]
        actionable_tools = [tool for tool in tools if tool in {API_TOOL, "gui_action", "bash_execution"}]
        if not actionable_tools or not self.action_logs:
            return None

        last_log = self.action_logs[-1]
        tool = last_log.get("type")
        if tool not in actionable_tools:
            return None
        threshold = 5 if tool == "gui_action" else 3

        last_action_fp = last_log.get("loop_action_fingerprint", "")
        last_result_fp = last_log.get("loop_result_fingerprint", "")
        if not last_action_fp or not last_result_fp:
            return None
        candidate_matches = any(
            candidate_tool == tool
            and self._get_loop_action_fingerprint(action) == last_action_fp
            for action, candidate_tool in zip(actions, tools)
        )
        if not candidate_matches:
            return None

        repeat_count = 0
        previous_step = None
        for log in reversed(self.action_logs):
            log_step = log.get("step")
            if log_step == previous_step:
                continue
            previous_step = log_step
            if log.get("type") != tool:
                break
            if log.get("loop_action_fingerprint") != last_action_fp:
                break
            if log.get("loop_result_fingerprint") != last_result_fp:
                break
            repeat_count += 1

        if repeat_count >= threshold:
            return (
                f"Detected strict execution loop: same {tool} action fingerprint and result fingerprint "
                f"repeated {repeat_count} consecutive times (threshold={threshold})."
            )
        return None

    def _context_refinement(self, logs: List[Dict], start_step: int, end_step: int, previous_summary: str = "") -> str:
        """Summarize a segment of action logs with context refinement."""
        
        if not logs and not previous_summary:
            return f"Steps {start_step}~{end_step}: No actions. Suggestion: Continue"

        history_lines = []
        for log in logs:
            if log.get("compact"):
                history_lines.append(self._render_compact_log(log))
            elif "step_abstract" in log:
                history_lines.append(log["step_abstract"])

        if not previous_summary and not history_lines:
            return f"Steps {start_step}~{end_step}: No detailed records. Suggestion: Continue"

        try:
            execution_history_parts = []
            if previous_summary:
                execution_history_parts.append(
                    f"Previous summary covering earlier steps:\n{previous_summary}"
                )
            if history_lines:
                execution_history_parts.append(
                    "Newly added detailed steps:\n" + "\n".join(history_lines)
                )
            execution_history = "\n\n".join(execution_history_parts)

            messages = [
                {
                    "role": "system",
                    "content": (
                        ANDROID_CONTEXT_REFINEMENT_PROMPT
                        if self.guest_platform == "android"
                        else CONTEXT_REFINEMENT_PROMPT
                    ),
                },
                {
                    "role": "user",
                    "content": (
                        f"Task instruction: {self.task_instruction}\n"
                        f"Execution history range: Steps {start_step}~{end_step}\n"
                        f"Execution history:\n{execution_history}"
                    )
                },
            ]
            self._dump_prompt_entry(
                stage="context_refinement",
                payload={"messages": messages},
                step=end_step,
            )
            summary_with_context_refinement = self.state_manager_llm(
                messages,
                enable_thinking=False,
                thinking_token_budget=self.thinking_token_budget,
                preserve_thinking=self.preserve_thinking,
            )
            self._dump_prompt_entry(
                stage="context_refinement_response",
                payload=summary_with_context_refinement,
                step=end_step,
            )
            if not isinstance(summary_with_context_refinement, str) or not summary_with_context_refinement.strip():
                return f"Steps {start_step}~{end_step}: Context refinement returned empty summary. Suggestion: Continue"
            return summary_with_context_refinement.strip()
        except Exception as e:
            self.logger.error(f"Failed to summarize history segment with context refinement: {e}")
            raise

    def execute_task(
        self,
        task_config: dict,
    ) -> Optional[float]:
        """Execute task using tool-calling loop."""

        # Reset state
        self.global_planner_llm.reset_stats()
        self.visual_grounder_llm.reset_stats()
        self.state_manager_llm.reset_stats()
        self.env.reset(task_config=task_config)
        
        # Record start time after environment reset so provisioning work
        # such as docker guest dependency installation is excluded.
        self.start_time = time.time()
        self._reset_execution_state()
        if self.record:
            self.env.controller.start_recording()

        # Setup directories
        self.operations_dir = os.path.join(self.save_dir, "operations")
        os.makedirs(self.operations_dir, exist_ok=True)
        self.logger.info("Waiting for initial screenshot to stabilize (ROI ratio threshold, 5 stable captures, 1s interval)...")
        initial_screenshot = self._wait_for_stable_screenshot(timeout_seconds=30.0, stable_repeats=5)
        if initial_screenshot is None:
            self.logger.warning("Failed to capture any initial screenshot before agent execution; continuing without step_0.png.")
        else:
            with open(os.path.join(self.operations_dir, "step_0.png"), "wb") as f:
                f.write(initial_screenshot)

        self.logger.info(f"Global Planner: {self.global_planner_model}")
        self.logger.info(f"Visual Grounder: {self.visual_grounder_model}")
        self.logger.info(
            "Direct coordinate grounding: %s",
            self.direct_coordinate_grounding,
        )
        self.logger.info(f"State Manager: {self.state_manager_model}")
        self.logger.info(f"Max steps: {self.max_steps}")
        self.logger.info(f"wo_subtask: {self.wo_subtask}")
        self.logger.info(
            "[ablation] wo_global_facts=%s wo_jev_memory=%s wo_jev_api=%s",
            str(self.wo_global_facts).lower(),
            str(self.wo_jev_memory).lower(),
            str(self.wo_jev_api).lower(),
        )
        self.logger.info(
            "[jev_api] include_threshold=%.4f",
            self._get_jev_api_include_threshold(),
        )
        if self.wo_jev_memory:
            self.logger.info(
                "[ablation] wo_jev_memory=true -> retaining latest %s execution turns",
                WO_JEV_MEMORY_HISTORY_LENGTH,
            )
        
        # Initial message
        task_instruction = str(task_config["instruction"])

        # Save task instruction as instance variable for later use
        self.task_instruction = task_instruction
        self.instruction_api_domains = self._infer_instruction_api_domains(
            self.task_instruction
        )
        self._refresh_foreground_app_context()
        self._init_prompt_dump_file()
        # Main execution loop
        is_infeasible = False
        infeasible_reason = ""
        try:
            self.completion_criteria = self._generate_completion_criteria()
            while self.operation_count < self.max_steps:
                self.current_step_id = 0
                self._jev_step_usage = self._zero_jev_usage_entry()
                self._planner_step_latency_seconds = 0.0
                self.logger.info(f"Step {self.operation_count + 1}/{self.max_steps}")

                # Capture token usage before this step
                usage_before_step = self._get_usage_snapshot()

                # Get global planner decision
                decision = self._get_global_planner_decision()

                if decision is None:
                    self.logger.error("Failed to get valid decision")
                    try:
                        self.env.step("FAIL", 0)
                    except Exception as e:
                        self.logger.warning(f"Failed to send FAIL action: {e}")
                    is_infeasible = True
                    infeasible_reason = "Failed to get valid decision from planner after retries."
                    break

                # Capture token usage after global planner decision
                usage_after_global_planner = self._get_usage_snapshot()
                global_planner_usage = self._calculate_usage_delta(usage_before_step, usage_after_global_planner)

                repeated_description_error = None if (not self._state_routing_enabled() or self.wo_sls) else self._detect_repeated_gui_description(decision)
                if repeated_description_error:
                    self.logger.warning(repeated_description_error)
                    step = self.operation_count + 1
                    self._record_recovery_step(
                        step=step,
                        step_type="loop_stall",
                        subgoal=decision.get("subgoal", self.current_subgoal or ""),
                        detail=repeated_description_error,
                        verification="Repeated the same gui_action input without meaningful progress.",
                        next_hint="Change the planned action instead of repeating the same gui_action input.",
                        execution_status="stall",
                    )
                    self._set_active_recovery_feedback(self._build_recovery_feedback("loop_detected", repeated_description_error))
                    self.last_execution_status = "stall"
                    self.consecutive_stall_count += 1
                    self.logger.info(
                        "[execution_status] step=%s status=stall subgoal=%s",
                        step,
                        decision.get("subgoal", self.current_subgoal or ""),
                    )
                    self._maybe_refine_context("stall")
                    self.operation_count += 1
                    if self._should_fail_after_consecutive_stalls():
                        is_infeasible = True
                        infeasible_reason = self._build_consecutive_stall_reason()
                        self.logger.warning(infeasible_reason)
                        try:
                            self.env.step("FAIL", 0)
                        except Exception as e:
                            self.logger.warning(f"Failed to send FAIL action: {e}")
                        break
                    continue

                loop_error = None if (not self._state_routing_enabled() or self.wo_sls) else self._detect_execution_loop(decision)
                if loop_error:
                    self.logger.warning(loop_error)
                    step = self.operation_count + 1
                    self._record_recovery_step(
                        step=step,
                        step_type="loop_stall",
                        subgoal=decision.get("subgoal", self.current_subgoal or ""),
                        detail=loop_error,
                        verification="Repeated the same GUI action pattern without meaningful progress.",
                        next_hint="Switch target, tool, or overall approach instead of repeating the same action script.",
                        execution_status="stall",
                    )
                    self._set_active_recovery_feedback(self._build_recovery_feedback("loop_detected", loop_error))
                    self.last_execution_status = "stall"
                    self.consecutive_stall_count += 1
                    self.logger.info(
                        "[execution_status] step=%s status=stall subgoal=%s",
                        step,
                        decision.get("subgoal", self.current_subgoal or ""),
                    )
                    self._maybe_refine_context("stall")
                    # Count this as a consumed step to avoid infinite planner-loop cycles.
                    self.operation_count += 1
                    if self._should_fail_after_consecutive_stalls():
                        is_infeasible = True
                        infeasible_reason = self._build_consecutive_stall_reason()
                        self.logger.warning(infeasible_reason)
                        try:
                            self.env.step("FAIL", 0)
                        except Exception as e:
                            self.logger.warning(f"Failed to send FAIL action: {e}")
                        break
                    continue

                # Execute tool and capture execution result text
                self.last_recovery_feedback_event = None
                self.current_step_id = self.operation_count + 1
                self.current_step_context_refinement = False
                self.current_step_final_verification = False
                execution_result_text, terminal_status, terminal_message = self._execute_tool(decision, global_planner_usage)
                self.operation_count += 1
                
                if (
                    terminal_status is None
                    and self._state_routing_enabled()
                    and not self.wo_sls
                    and self.last_execution_status == "stall"
                    and self._should_fail_after_consecutive_stalls()
                ):
                    is_infeasible = True
                    infeasible_reason = self._build_consecutive_stall_reason()
                    self.logger.warning(infeasible_reason)
                    try:
                        self.env.step("FAIL", 0)
                    except Exception as e:
                        self.logger.warning(f"Failed to send FAIL action: {e}")
                    break

                if terminal_status == "termination":
                    step = self.current_step_id or (self.operation_count + 1)
                    if self.completion_criteria_index >= len(self.completion_criteria):
                        raise RuntimeError(
                            "Planner returned TERMINATE without an active verification goal"
                        )
                    completed_goal = self.completion_criteria[self.completion_criteria_index]
                    verification_targets = (
                        list(self.completion_criteria)
                        if self.wo_subtask
                        else [completed_goal]
                    )
                    screenshot_file = f"step_{step}.png"
                    try:
                        screenshot = self.env.controller.get_screenshot()
                        with open(os.path.join(self.operations_dir, screenshot_file), "wb") as f:
                            f.write(screenshot)
                    except Exception as e:
                        self.logger.warning(
                            "Failed to capture termination-attempt screenshot: %s", e
                        )
                        screenshot_file = ""

                    verification, verification_failure = self._run_final_verification(
                        verification_targets
                    )
                    self._mark_current_step_event("final_verification")
                    if not verification:
                        if self._state_routing_enabled():
                            self._apply_step_log_status(
                                step=step,
                                subgoal=decision.get(
                                    "subgoal", self.current_subgoal or "Verify the current goal"
                                ),
                                status="stall",
                            )
                        self.consecutive_stall_count += 1
                        self.last_execution_status = "stall"
                        failure_detail = (
                            "Final verification failed for the current subtask and counted as "
                            f"stall ({self.consecutive_stall_count}/3 consecutive stalls).\n"
                            f"Verifier findings:\n{verification_failure}"
                        )
                        self._record_termination_attempt(
                            step=step,
                            detail=terminal_message or "TERMINATE",
                            verification=(
                                "Final verification did not confirm the current subtask. "
                                f"{verification_failure}"
                            ),
                            next_hint="Finish or restore the missing target, verify it directly, then terminate again.",
                            screenshot_file=screenshot_file,
                            token_usage=self.step_token_usage,
                        )
                        self._set_active_recovery_feedback(
                            self._build_recovery_feedback(
                                "termination_verification_failed", failure_detail
                            )
                        )
                        if not self.wo_sls and self._should_fail_after_consecutive_stalls():
                            is_infeasible = True
                            infeasible_reason = self._build_consecutive_stall_reason()
                            self.logger.warning(infeasible_reason)
                            try:
                                self.env.step("FAIL", 0)
                            except Exception as e:
                                self.logger.warning("Failed to send FAIL action: %s", e)
                            break
                        self.logger.info(
                            "Termination deferred: final verification failed for goal %s/%s",
                            self.completion_criteria_index + 1,
                            len(self.completion_criteria),
                        )
                        continue

                    self.logger.info(
                        "Final verification passed for goal %s/%s",
                        self.completion_criteria_index + 1,
                        len(self.completion_criteria),
                    )
                    self.consecutive_stall_count = 0
                    if self.wo_subtask:
                        self.completed_completion_criteria = list(self.completion_criteria)
                        next_goal_index = len(self.completion_criteria)
                    else:
                        self.completed_completion_criteria.append(completed_goal)
                        next_goal_index = self.completion_criteria_index + 1
                    if next_goal_index < len(self.completion_criteria):
                        self.action_logs.append({
                            "step": step,
                            "type": "goal_termination",
                            "execution_success": True,
                            "screenshot": screenshot_file,
                            "subgoal": self._step_abstraction_subgoal() if self._planner_subgoal_enabled() else "",
                            "execution_status": "advance",
                            "detail": f"TERMINATE goal {self.completion_criteria_index + 1}: {completed_goal}",
                            "compact": self._build_compact_log_entry(
                                step=step,
                                tool_type="goal_termination",
                                success=True,
                                detail=completed_goal,
                                verification="Final verification confirmed the current subtask.",
                                next_hint="Continue with the next immutable verification goal.",
                            ),
                            "step_time": 0.0,
                            "token_usage": self.step_token_usage,
                            "state_routing_applied": self._state_routing_enabled(),
                            **self._current_step_event_fields(),
                        })
                        self.completion_criteria_index = next_goal_index
                        self._start_fresh_subtask_context()
                        self.logger.info(
                            "[completion_criteria] completed=%s/%s next=%s",
                            next_goal_index,
                            len(self.completion_criteria),
                            self.completion_criteria[next_goal_index],
                        )
                        continue

                    self.completion_criteria_index = len(self.completion_criteria)
                    termination_execution_status = self._assign_unrouted_termination_status(decision)
                    if self._state_routing_enabled():
                        self._apply_step_log_status(
                            step=step,
                            subgoal=decision.get("subgoal", self.current_subgoal or "Task complete"),
                            status="finish",
                        )
                        self.last_execution_status = "finish"
                        self.consecutive_stall_count = 0

                    termination_log = {
                        "step": step,
                        "type": "termination",
                        "execution_success": True,
                        "screenshot": screenshot_file,
                        "subgoal": self._step_abstraction_subgoal() if self._planner_subgoal_enabled() else "",
                        "detail": terminal_message or "TERMINATE",
                        "compact": self._build_compact_log_entry(
                            step=step,
                            tool_type="termination",
                            success=True,
                            detail=terminal_message or "TERMINATE",
                            verification=(
                                "Final verification confirmed the final current subtask; "
                                "earlier subtasks were verified at their own termination points."
                            ),
                        ),
                        "step_time": 0.0,
                        "token_usage": self.step_token_usage,
                        "state_routing_applied": self._state_routing_enabled(),
                        **self._current_step_event_fields(),
                    }
                    if self._state_routing_enabled():
                        termination_log["execution_status"] = "finish"
                    elif termination_execution_status:
                        termination_log["execution_status"] = termination_execution_status
                    self.action_logs.append(termination_log)
                    is_infeasible = False
                    self.logger.info("Task COMPLETED")
                    break

                if terminal_status == "infeasible":
                    is_infeasible = True
                    infeasible_reason = terminal_message or "Task is objectively impossible to complete"
                    self.logger.info(f"Task INFEASIBLE: {infeasible_reason}")
                    step = self.current_step_id or (self.operation_count + 1)
                    screenshot_file = f"step_{step}.png"
                    try:
                        screenshot = self.env.controller.get_screenshot()
                        with open(os.path.join(self.operations_dir, screenshot_file), "wb") as f:
                            f.write(screenshot)
                    except Exception as e:
                        self.logger.warning(f"Failed to capture infeasible screenshot: {e}")
                        screenshot_file = ""
                    self.action_logs.append({
                        "step": step,
                        "type": "infeasible",
                        "execution_success": True,
                        "screenshot": screenshot_file,
                        "subgoal": decision.get("subgoal", self.current_subgoal or "Confirm task infeasibility"),
                        "execution_status": "infeasible",
                        "detail": infeasible_reason,
                        "compact": self._build_compact_log_entry(
                            step=step,
                            tool_type="infeasible",
                            success=True,
                            detail=infeasible_reason,
                            verification="Task infeasibility accepted as the final verified outcome.",
                        ),
                        "step_time": 0.0,
                        "token_usage": self.step_token_usage,
                        **self._current_step_event_fields(),
                    })
                    try:
                        self.env.step("FAIL", 0)
                    except Exception as e:
                        self.logger.warning(f"Failed to send FAIL action: {e}")
                    break

                # Continue with next iteration
                # (screenshot will be fetched in next _get_global_planner_decision call)

            # Check if reached max_steps without completion
            if self.operation_count >= self.max_steps and not is_infeasible:
                is_infeasible = True
                infeasible_reason = f"Reached maximum steps ({self.max_steps}) without completing the task. Task may be infeasible or requires a different approach."
                self.logger.info(f"Reached max_steps ({self.max_steps}), marking as INFEASIBLE")
                try:
                    self.env.step("FAIL", 0)
                except Exception as e:
                    self.logger.warning(f"Failed to send FAIL action: {e}")

            # Evaluation
            score = self._evaluate_and_save(task_config, is_infeasible, infeasible_reason)

        except Exception as e:
            self.logger.error(f"Execution error: {e}")
            self.logger.error(traceback.format_exc())
            try:
                self.env.step("FAIL", 0)
            except Exception as fail_error:
                self.logger.warning(f"Failed to send FAIL action: {fail_error}")
            score = self._save_error_log(task_config, e)
        
        if self.record:
            self.env.controller.end_recording(os.path.join(self.save_dir, "recording.mp4"))
        
        return score

    def _get_global_planner_decision(self) -> Optional[Dict]:
        """Get decision from global planner with retry on parsing errors."""

        attempt = 0
        api_selection_complete = False
        selected_api_methods: Optional[List[str]] = None
        while attempt < self.max_parse_retries:
            response = ""
            json_str = ""
            try:
                screenshot = self._wait_until_screenshot_available()
                if screenshot is None:
                    raise RuntimeError("Failed to capture screenshot for planning after retries.")
                with Image.open(io.BytesIO(screenshot)) as screenshot_image:
                    self.current_screen_width, self.current_screen_height = screenshot_image.size
                screenshot_b64 = base64.b64encode(screenshot).decode("utf-8")
                pending_api_image_b64 = (
                    base64.b64encode(self.pending_api_image).decode("utf-8")
                    if self.pending_api_image
                    else ""
                )
                self._refresh_foreground_app_context()

                if self.wo_jev_memory:
                    memory_start_step = None
                else:
                    # Step zero is the explicit fail-open value: it bypasses
                    # recursive summaries and retains every compact log.
                    memory_start_step = self._jev_select_memory_start_step() or 0
                # Persistent facts are cheap, deterministic planner context.
                # Inject the complete store every step; only episodic memory is JEV-filtered.
                global_facts = (
                    [] if self.wo_global_facts else list(self.global_facts.items())
                )
                active_recovery_feedback = self._get_active_recovery_feedback()

                # In JEV mode, render history from the selected memory anchor.
                # The ablation baseline instead mirrors PromptAgent by keeping
                # exactly the latest three prior execution turns.
                condensed_history = self._build_condensed_history_items(
                    include_summary=False,
                    start_step=memory_start_step,
                    max_turns=(
                        WO_JEV_MEMORY_HISTORY_LENGTH
                        if self.wo_jev_memory
                        else None
                    ),
                )
                prompt_text = "Based on the execution history and current screenshot, decide the next action. Prefer the shortest reliable path and avoid repeating failed actions."
                if active_recovery_feedback:
                    prompt_text += "\nPlease use the recovery feedback above to correct the next step."
                context_message = self._build_planner_context_message(
                    include_task_header=True,
                    history_items=condensed_history,
                    prompt_text=prompt_text,
                    recovery_feedback_text=active_recovery_feedback,
                    global_facts=global_facts,
                )
                planner_context = (
                    str(context_message.get("content", ""))
                    if isinstance(context_message, dict)
                    else ""
                )
                # Select once for every planner step. Parsing retries reuse the
                # same selection because no environment action has occurred.
                if not api_selection_complete:
                    selected_api_methods = self._select_api_methods_for_step(planner_context)
                    api_selection_complete = True
                planner_system_prompt = self._build_planner_system_prompt(
                    selected_api_methods=selected_api_methods,
                )
                messages = [{"role": "system", "content": planner_system_prompt}]
                if context_message:
                    messages.append(context_message)

                visual_content = []
                if pending_api_image_b64:
                    visual_content.extend([
                        {
                            "type": "input_image",
                            "image_url": (
                                f"data:{self.pending_api_image_mime_type};base64,"
                                f"{pending_api_image_b64}"
                            ),
                        },
                        {
                            "type": "input_text",
                            "text": (
                                "The image above is the PDF page returned by "
                                "PdfTools.render_page. Inspect it as the primary verification evidence."
                            ),
                        },
                    ])
                visual_content.extend([
                    {"type": "input_text", "text": "Current screenshot:"},
                    {"type": "input_image", "image_url": f"data:image/png;base64,{screenshot_b64}"},
                ])
                messages.append({
                    "role": "user",
                    "content": visual_content,
                })

                if attempt > 0:
                    self.logger.warning(f"Retry attempt {attempt}/{self.max_parse_retries}")

                # Call global planner
                self._dump_prompt_entry(
                    stage="global_planner",
                    payload={"messages": messages},
                    attempt=attempt + 1,
                )
                planner_started_at = time.perf_counter()
                try:
                    response = self.global_planner_llm(
                        messages,
                        enable_thinking=self.enable_thinking,
                        thinking_token_budget=self.thinking_token_budget,
                        preserve_thinking=self.preserve_thinking,
                        reasoning_effort=self.reasoning_effort,
                    )
                finally:
                    planner_latency = time.perf_counter() - planner_started_at
                    self._planner_step_latency_seconds += planner_latency
                    self._planner_task_latency_seconds += planner_latency
                    self.logger.info(
                        "[latency] component=global_planner seconds=%.6f",
                        planner_latency,
                    )
                self._dump_prompt_entry(
                    stage="global_planner_response",
                    payload=response,
                    attempt=attempt + 1,
                )
                if response is None:
                    raise ValueError("Planner returned empty response (None)")
                if not isinstance(response, str):
                    raise ValueError(f"Planner returned non-string response: {type(response).__name__}")
                if not response.strip():
                    raise ValueError("Planner returned empty response")

                # Extract only the final executable JSON object and ignore
                # any candidate-strategy text before it.
                json_str = self._extract_final_planner_json(response)

                # Parse the final planner JSON. Factorial configurations
                # independently determine whether the schema contains a
                # persistent subgoal and whether it commits an action list.
                decision = self._parse_planner_json(json_str)

                planner_subgoal_enabled = self._planner_subgoal_enabled()
                actions_list_enabled = self._actions_list_enabled()
                if planner_subgoal_enabled:
                    if "subgoal" not in decision:
                        raise ValueError("Missing 'subgoal' field in decision")
                elif "subgoal" in decision:
                    raise ValueError(
                        "This planner configuration must not contain a 'subgoal' field"
                    )

                if actions_list_enabled:
                    if "action" in decision and "actions" not in decision:
                        raise ValueError(
                            "This planner configuration requires an ordered 'actions' list"
                        )
                    actions = decision.get("actions")
                    if not isinstance(actions, list) or not actions:
                        raise ValueError("Missing non-empty 'actions' field in decision")
                else:
                    if "actions" in decision:
                        raise ValueError(
                            "This planner configuration requires one 'action' string, not an 'actions' list"
                        )
                    action = decision.get("action")
                    if not isinstance(action, str) or not action.strip():
                        raise ValueError(
                            "This planner configuration requires a non-empty 'action' string"
                        )
                    actions = [action]

                normalized_actions: List[str] = []
                pdf_render_action_index: Optional[int] = None
                for index, action in enumerate(actions):
                    if not isinstance(action, str) or not action.strip():
                        raise ValueError(
                            f"Action #{index + 1} must be a non-empty string. "
                            "Do not use object actions or numeric actions."
                        )

                    action_text = self._normalize_action_alias(action.strip())
                    tool = self._infer_tool_from_action(action_text)
                    if self.guest_platform == "android" and tool not in {
                        "gui_action", "wait", "termination", "infeasible"
                    }:
                        raise ValueError(
                            f"Unsupported Android action: {action_text}"
                        )

                    if tool == "gui_action":
                        try:
                            self._parse_pyautogui_code(action_text)
                        except ValueError:
                            repaired_action = self._normalize_pyautogui_code(
                                action_text,
                                repair_syntax=True,
                            )
                            if repaired_action == action_text:
                                raise
                            self._parse_pyautogui_code(repaired_action)
                            self.logger.warning(
                                "Recovered malformed gui_action after strict parse failure"
                            )
                            action_text = repaired_action
                    elif tool == API_TOOL:
                        if not self.api_enabled:
                            raise ValueError("api channel is disabled in the current configuration")
                        parsed_api_action = self._parse_api_input(action_text)
                        if parsed_api_action["name"] == "PdfTools.render_page":
                            pdf_render_action_index = len(normalized_actions)
                    elif tool == "bash_execution":
                        try:
                            self._normalize_bash_command(action_text)
                        except ValueError as exc:
                            if re.fullmatch(r"(?i)bash_execution\s*:?", action_text) and len(actions) > 1:
                                self.logger.warning(
                                    "Removed standalone bash_execution marker from planner actions"
                                )
                                continue
                            raise ValueError(
                                f"Invalid bash action #{index + 1}: {exc}. "
                                "For shell actions, put the actual command string in the action; "
                                "do not use a standalone bash_execution marker."
                            ) from exc
                    elif tool == "wait":
                        self._parse_wait_action(action_text)
                    normalized_actions.append(action_text)

                if not normalized_actions:
                    raise ValueError("Planner decision did not contain any executable actions")

                if (
                    pdf_render_action_index is not None
                    and pdf_render_action_index != len(normalized_actions) - 1
                ):
                    raise ValueError(
                        "PdfTools.render_page must be the final action in this decision so the "
                        "returned page image is visible to the model before any follow-up action."
                    )

                self._validate_terminal_action_list(normalized_actions)

                decision["actions"] = normalized_actions
                if not actions_list_enabled:
                    decision["action"] = normalized_actions[0]
                else:
                    decision.pop("action", None)
                if not planner_subgoal_enabled:
                    decision.pop("subgoal", None)
                else:
                    decision["subgoal"] = self._resolve_planner_subgoal(
                        decision["subgoal"],
                        self._infer_tool_from_action(normalized_actions[-1]),
                    )
                decision.pop("execution_status", None)
                self.logger.info("[decision]: %s", response)

                # Clear stale recovery feedback after a successful re-plan.
                self._clear_active_recovery_feedback()
                self.pending_api_image = None
                self.pending_api_image_mime_type = "image/png"
                
                return decision
                
            except JEVError:
                raise
            except Exception as e:
                self.logger.error(f"Decision parsing error (attempt {attempt + 1}/{self.max_parse_retries}): {e}")
                if response:
                    self.logger.error(
                        "Raw planner response (attempt %d/%d): %s",
                        attempt + 1,
                        self.max_parse_retries,
                        response,
                    )
                if json_str and json_str != response:
                    self.logger.error(
                        "Extracted JSON candidate (attempt %d/%d): %s",
                        attempt + 1,
                        self.max_parse_retries,
                        json_str,
                    )

                # If not last attempt, set error feedback for retry
                if attempt < self.max_parse_retries - 1:
                    response_format_prompt = self._get_response_format_prompt()
                    error_feedback = FIX_RESPONSE_PROMPT.format(
                        error_message=str(e),
                        response=response,
                        response_format_prompt=response_format_prompt,
                    )
                    self._dump_prompt_entry(
                        stage="fix_response",
                        payload=error_feedback,
                        attempt=attempt + 1,
                    )

                    # Store error feedback for next iteration
                    self.last_error_feedback = error_feedback
                    attempt += 1

                    # Continue to next retry
                    continue
                else:
                    self.logger.error("All retry attempts exhausted, cannot get valid decision")
                    with open(os.path.join(self.save_dir, "err_reason.txt"), "w") as f:
                        f.write("All retry attempts exhausted, cannot get valid decision")
                    raise ValueError("All retry attempts exhausted, cannot get valid decision")

    def _parse_planner_json(self, json_str: str) -> Dict[str, Any]:
        """Parse manifest JSON with light recovery. Tool content lives outside JSON."""
        candidate = str(json_str or "").strip()
        if not candidate:
            raise ValueError("Planner response JSON is empty")
        try:
            parsed = json.loads(candidate)
        except Exception:
            parsed = json.loads(repair_json(candidate))
        if not isinstance(parsed, dict):
            raise ValueError(f"Planner response JSON must be an object, got {type(parsed).__name__}")
        parsed.setdefault("thought", "")
        if self._planner_subgoal_enabled():
            parsed.setdefault("subgoal", "continue")
        return parsed

    def _infer_tool_from_action(self, action: Any) -> str:
        text = str(action or "").strip()
        if text.upper() == "WAIT":
            return "wait"
        if text == "TERMINATE":
            return "termination"
        if text.upper() == "INFEASIBLE":
            return "infeasible"
        if text.startswith("pyautogui."):
            return "gui_action"
        if any(text.startswith(prefix) for prefix in KNOWN_API_PREFIXES):
            return API_TOOL
        return "bash_execution"

    def _validate_terminal_action_list(self, actions: List[str]) -> None:
        terminal_indexes = [
            index
            for index, action in enumerate(actions)
            if self._infer_tool_from_action(action) in {"termination", "infeasible"}
        ]
        if any(index != len(actions) - 1 for index in terminal_indexes):
            raise ValueError(
                "TERMINATE or INFEASIBLE must be the final action in a decision. "
                "No action may follow a terminal reserved action."
            )

    def _normalize_action_alias(self, action: str) -> str:
        """Normalize common planner action aliases into executable tool calls."""
        text = str(action or "").strip()
        if self.guest_platform != "android":
            return text

        alias_map = {
            "swipe_up": "pyautogui.swipeUp()",
            "swipeup": "pyautogui.swipeUp()",
            "swipe_down": "pyautogui.swipeDown()",
            "swipedown": "pyautogui.swipeDown()",
            "swipe_left": "pyautogui.swipeLeft()",
            "swipeleft": "pyautogui.swipeLeft()",
            "swipe_right": "pyautogui.swipeRight()",
            "swiperight": "pyautogui.swipeRight()",
        }
        match = re.fullmatch(r"([A-Za-z_][A-Za-z0-9_]*)\s*\(\s*\)", text)
        if not match:
            return text
        return alias_map.get(match.group(1).lower(), text)

    def _parse_wait_action(self, action: str) -> str:
        text = str(action or "").strip()
        if text.upper() != "WAIT":
            raise ValueError("wait action must be exactly 'WAIT'")
        return "WAIT"

    def _extract_final_planner_json(self, response: str) -> str:
        """Extract the final executable JSON value from a planner response."""
        text = str(response or "").strip()
        if not text:
            raise ValueError("Planner response is empty")

        fence_match = re.search(r"```(?:json)?\s*([\s\S]*?)\s*```\s*$", text, re.IGNORECASE)
        if fence_match:
            fenced_body = fence_match.group(1).strip()
            if fenced_body:
                return fenced_body

        value_candidates: List[str] = []
        decoder = json.JSONDecoder()
        for match in re.finditer(r"[\{\[]", text):
            candidate = text[match.start():].strip()
            if not candidate:
                continue
            try:
                _, end_index = decoder.raw_decode(candidate)
                if candidate[end_index:].strip():
                    continue
                value_candidates.append(candidate[:end_index])
            except Exception:
                continue

        if value_candidates:
            return value_candidates[-1]

        last_index = max(text.rfind("{"), text.rfind("["))
        if last_index >= 0:
            return text[last_index:].strip()
        return text

    def _execute_tool(self, decision: Dict, planner_usage: Dict) -> Tuple[str, Optional[str], str]:
        """Execute planner-produced action list and return output, terminal status, and terminal message."""
        self.current_thought = decision.get("thought", "")
        self.current_proposed_subgoal = "" if not self._planner_subgoal_enabled() else self._normalize_subgoal(decision["subgoal"])
        self.current_decision_action_fingerprint = self._get_decision_action_fingerprint(decision)
        gui_inputs = [
            self._normalize_gui_action_for_loop(action)
            for action in decision.get("actions", [])
            if self._infer_tool_from_action(action) == "gui_action"
        ]
        self.current_decision_gui_fingerprint = (
            self._hash_text(json.dumps(gui_inputs, ensure_ascii=False))
            if gui_inputs else ""
        )

        usage_before_tool = self._get_usage_snapshot()
        self.step_token_usage = self._build_step_token_usage(
            planner_usage=planner_usage,
            tool_usage={"visual_grounder": self._zero_usage_entry(), "state_manager": self._zero_usage_entry()},
            include_planner=True,
        )

        execution_outputs: List[str] = []
        terminal_status: Optional[str] = None
        terminal_message = ""
        for action in decision.get("actions", []):
            tool_input = str(action or "").strip()
            tool = self._infer_tool_from_action(tool_input)
            if tool == API_TOOL:
                if not self.api_enabled:
                    raise ValueError("api channel is disabled in the current configuration")
                action_output = self._api_call(tool_input)
            elif tool == "gui_action":
                action_output = self._gui_action(tool_input)
            elif tool == "bash_execution":
                action_output = self._bash_execution(tool_input)
            elif tool == "wait":
                action_output = self._wait()
            elif tool == "termination":
                decision["_terminal_action_reached"] = True
                terminal_status = "termination"
                terminal_message = "TERMINATE"
                break
            elif tool == "infeasible":
                terminal_status = "infeasible"
                terminal_message = str(decision.get("thought", "")).strip() or "Task is objectively impossible in the current environment."
                break
            else:
                raise ValueError(f"Unsupported tool: {tool}")
            if action_output:
                execution_outputs.append(action_output)

            latest_log = self.action_logs[-1] if self.action_logs else {}
            if latest_log.get("execution_success") is False:
                break

        execution_result_text = "\n\n".join(part for part in execution_outputs if part)

        usage_after_tool = self._get_usage_snapshot()
        tool_usage = self._calculate_usage_delta(usage_before_tool, usage_after_tool)
        step_token_usage = self._build_step_token_usage(planner_usage, tool_usage, include_planner=True)
        self._patch_latest_step_token_usage(self.current_step_id or (self.operation_count + 1), step_token_usage)
        self.step_token_usage = step_token_usage

        if terminal_status is not None:
            return execution_result_text, terminal_status, terminal_message

        self._finalize_decision_execution(decision)
        return execution_result_text, None, ""

    def _normalize_bash_command(self, code: str) -> str:
        """Normalize bash command to enforce non-interactive sudo usage."""
        if self.guest_platform == "android":
            raise ValueError("bash_execution is disabled on Android")
        if not isinstance(code, str) or not code.strip():
            raise ValueError("Bash command must be a non-empty string")

        code = self._strip_bash_execution_wrapper(code)

        if self.guest_platform.startswith("win"):
            return code.strip()

        # Collapse common forms to plain "sudo ...":
        # "echo '' | sudo -S cmd", "echo 'password' | sudo -S cmd", "sudo -S cmd"
        normalized = re.sub(
            r"(?:echo\s+(?:'[^']*'|\"[^\"]*\"|\S+)\s*\|\s*)?sudo\s+-S\s+",
            "sudo ",
            code,
        )

        # Enforce sudo prefix with configured client password.
        quoted_password = "'" + self.client_password.replace("'", "'\"'\"'") + "'"
        sudo_prefix = f"echo {quoted_password} | sudo -S"
        normalized = re.sub(r"\bsudo\b", sudo_prefix, normalized)

        return normalized.strip()

    def _strip_bash_execution_wrapper(self, code: str) -> str:
        """Remove planner-emitted tool labels from an execution payload.

        The planner action schema already selects the execution channel by
        elimination, so text such as ``bash_execution: cmd`` is never valid
        command content. Keep this compatibility layer narrow and anchored at
        the beginning of the payload.
        """
        text = str(code or "").strip()
        if not re.match(r"(?i)^bash_execution\b", text):
            return text

        payload = re.sub(r"(?i)^bash_execution\b", "", text, count=1).lstrip()
        payload = re.sub(r"^:+", "", payload).lstrip()

        if payload.startswith("(") and payload.endswith(")"):
            payload = payload[1:-1].strip()

        if len(payload) >= 2 and payload[0] == payload[-1] and payload[0] in {"'", '"'}:
            try:
                unquoted = ast.literal_eval(payload)
                if isinstance(unquoted, str):
                    payload = unquoted.strip()
            except (SyntaxError, ValueError):
                pass

        if not payload:
            raise ValueError("bash_execution wrapper did not contain a command")

        self.logger.warning("Removed invalid bash_execution wrapper from planner action")
        return payload

    def _expand_escaped_newlines_outside_strings(self, code: str) -> str:
        """Convert literal escaped newlines between statements, not inside strings."""
        result: List[str] = []
        quote_char = ""
        triple_quote = False
        escaped = False
        index = 0
        while index < len(code):
            char = code[index]

            if quote_char:
                result.append(char)
                if escaped:
                    escaped = False
                elif char == "\\" and not triple_quote:
                    escaped = True
                elif triple_quote and code.startswith(quote_char * 3, index):
                    result.extend([quote_char, quote_char])
                    index += 2
                    quote_char = ""
                    triple_quote = False
                elif not triple_quote and char == quote_char:
                    quote_char = ""
                index += 1
                continue

            if char in {"'", '"'}:
                quote_char = char
                triple_quote = code.startswith(char * 3, index)
                result.append(char)
                if triple_quote:
                    result.extend([char, char])
                    index += 3
                else:
                    index += 1
                continue

            if code.startswith("\\r\\n", index):
                result.append("\n")
                index += 4
                continue
            if code.startswith("\\n", index) or code.startswith("\\r", index):
                result.append("\n")
                index += 2
                continue

            result.append(char)
            index += 1

        return "".join(result)

    def _normalize_pyautogui_code(self, code: str, repair_syntax: bool = False) -> str:
        """Normalize planner-produced pyautogui code before parsing/execution."""
        if not isinstance(code, str) or not code.strip():
            return code

        code = self._expand_escaped_newlines_outside_strings(code)
        code = textwrap.dedent(code).strip()
        if repair_syntax:
            code = self._unwrap_quoted_pyautogui_lines(code)
            code = self._repair_pyautogui_code_syntax(code)

        code = re.sub(r"\bpyautogui\.type\s*\(", "pyautogui.write(", code)

        # Some planner outputs emit named coordinates like click(x=123, y=456).
        # Downstream executors expect plain positional coordinates, so strip only
        # the redundant x=/y= markers and preserve all other kwargs.
        return re.sub(r"(?<=\(|,)\s*([xy])\s*=\s*", "", code)

    def _unwrap_quoted_pyautogui_lines(self, code: str) -> str:
        """Accept planner outputs that quote each pyautogui statement."""
        normalized_lines = []
        changed = False
        for line in str(code or "").splitlines():
            stripped = line.strip()
            if (
                len(stripped) >= 2
                and stripped[0] == stripped[-1]
                and stripped[0] in {"'", '"'}
            ):
                try:
                    unquoted = ast.literal_eval(stripped)
                except (SyntaxError, ValueError):
                    unquoted = None
                if isinstance(unquoted, str) and "pyautogui." in unquoted:
                    normalized_lines.append(unquoted.strip())
                    changed = True
                    continue
            normalized_lines.append(line)
        return "\n".join(normalized_lines).strip() if changed else code

    def _strip_comments_outside_strings(self, code: str) -> str:
        """Remove Python comments without touching # characters inside strings."""
        try:
            tokens = tokenize.generate_tokens(io.StringIO(code).readline)
            return tokenize.untokenize(
                token for token in tokens if token.type != tokenize.COMMENT
            )
        except tokenize.TokenError:
            stripped_lines = []
            for line in str(code or "").splitlines():
                quote_char = ""
                escaped = False
                for index, char in enumerate(line):
                    if quote_char:
                        if escaped:
                            escaped = False
                        elif char == "\\":
                            escaped = True
                        elif char == quote_char:
                            quote_char = ""
                        continue
                    if char in {"'", '"'}:
                        quote_char = char
                    elif char == "#":
                        line = line[:index].rstrip()
                        break
                stripped_lines.append(line)
            return "\n".join(stripped_lines)

    def _repair_pyautogui_code_syntax(self, code: str) -> str:
        """Repair narrow, common planner formatting mistakes in GUI code."""
        try:
            ast.parse(code)
            return code
        except SyntaxError:
            pass

        uncommented = self._strip_comments_outside_strings(code).strip()
        if uncommented != code:
            try:
                ast.parse(uncommented)
                self.logger.warning("Removed invalid inline comment from pyautogui code")
                return uncommented
            except SyntaxError:
                pass

        repaired_lines = []
        changed = False
        for line in uncommented.splitlines():
            stripped = line.strip()
            if not stripped or "pyautogui." not in stripped:
                repaired_lines.append(line)
                continue
            open_parens = stripped.count("(") - stripped.count(")")
            open_single = stripped.count("'") % 2
            open_double = stripped.count('"') % 2
            if open_single:
                stripped += "'"
                changed = True
            if open_double:
                stripped += '"'
                changed = True
            if open_parens > 0:
                stripped += ")" * open_parens
                changed = True
            repaired_lines.append(stripped)

        if changed:
            repaired = "\n".join(repaired_lines).strip()
            try:
                ast.parse(repaired)
                self.logger.warning("Repaired malformed pyautogui code syntax")
                return repaired
            except SyntaxError:
                pass

        return code

    def _zero_usage_entry(self) -> Dict[str, float]:
        return {"cost": 0.0, "prompt_tokens": 0, "completion_tokens": 0, "image_count": 0}

    def _zero_jev_usage_entry(self) -> Dict[str, float]:
        return {
            "cost": 0.0,
            "prompt_tokens": 0,
            "completion_tokens": 0,
            "image_count": 0,
            "request_count": 0,
            "latency_seconds": 0.0,
            "memory_latency_seconds": 0.0,
            "api_latency_seconds": 0.0,
        }

    def _build_step_token_usage(self, planner_usage: Dict, tool_usage: Dict, include_planner: bool) -> Dict:
        global_planner_usage = dict(
            planner_usage["global_planner"] if include_planner else self._zero_usage_entry()
        )
        global_planner_usage["latency_seconds"] = (
            self._planner_step_latency_seconds if include_planner else 0.0
        )
        state_manager_usage = planner_usage["state_manager"] if include_planner else self._zero_usage_entry()
        jev_usage = dict(self._jev_step_usage)
        return {
            "global_planner": global_planner_usage,
            "visual_grounder": tool_usage["visual_grounder"],
            "state_manager": {
                "cost": state_manager_usage["cost"] + tool_usage["state_manager"]["cost"],
                "prompt_tokens": state_manager_usage["prompt_tokens"] + tool_usage["state_manager"]["prompt_tokens"],
                "completion_tokens": state_manager_usage["completion_tokens"] + tool_usage["state_manager"]["completion_tokens"],
                "image_count": state_manager_usage["image_count"] + tool_usage["state_manager"]["image_count"],
            },
            "jev": jev_usage,
            "latency": {
                "global_planner_seconds": global_planner_usage["latency_seconds"],
                "jev_memory_seconds": jev_usage["memory_latency_seconds"],
                "jev_api_seconds": jev_usage["api_latency_seconds"],
                "jev_total_seconds": jev_usage["latency_seconds"],
                "measured_inference_seconds": (
                    global_planner_usage["latency_seconds"]
                    + jev_usage["latency_seconds"]
                ),
            },
            "total": {
                "cost": global_planner_usage["cost"] + tool_usage["visual_grounder"]["cost"] + state_manager_usage["cost"] + tool_usage["state_manager"]["cost"],
                "prompt_tokens": global_planner_usage["prompt_tokens"] + tool_usage["visual_grounder"]["prompt_tokens"] + state_manager_usage["prompt_tokens"] + tool_usage["state_manager"]["prompt_tokens"] + jev_usage["prompt_tokens"],
                "completion_tokens": global_planner_usage["completion_tokens"] + tool_usage["visual_grounder"]["completion_tokens"] + state_manager_usage["completion_tokens"] + tool_usage["state_manager"]["completion_tokens"] + jev_usage["completion_tokens"],
                "image_count": global_planner_usage["image_count"] + tool_usage["visual_grounder"]["image_count"] + state_manager_usage["image_count"] + tool_usage["state_manager"]["image_count"],
            },
        }

    def _patch_latest_step_token_usage(self, step: int, token_usage: Dict) -> None:
        for log in reversed(self.action_logs):
            if log.get("step") != step:
                if log.get("step", 0) < step:
                    break
                continue
            log["token_usage"] = token_usage

    def _finalize_decision_execution(self, decision: Dict) -> str:
        if not self._s2l_enabled():
            if self._planner_subgoal_enabled():
                proposed_subgoal = self._normalize_subgoal(decision.get("subgoal", ""))
                previous_subgoal = self.current_subgoal
                self.current_subgoal = proposed_subgoal
                step = self.current_step_id or (self.operation_count + 1)
                if (not previous_subgoal or proposed_subgoal != previous_subgoal) and not any(
                    int(anchor.get("step", -1)) == int(step)
                    and anchor.get("subgoal") == proposed_subgoal
                    for anchor in self.subgoal_anchors
                ):
                    self.subgoal_anchors.append({"step": int(step), "subgoal": proposed_subgoal})
                for log in reversed(self.action_logs):
                    if log.get("step") != step:
                        if log.get("step", 0) < step:
                            break
                        continue
                    log["subgoal"] = proposed_subgoal
                    log.pop("execution_status", None)
            self._maybe_refine_context("periodic")
            self.last_execution_status = "continue"
            return "continue"

        initial_status = self._derive_initial_execution_status(decision)
        derived_status = self._refine_execution_status(initial_status, decision)
        decision["execution_status"] = derived_status

        step = self.current_step_id or (self.operation_count + 1)
        self.logger.info(
            "[execution_status] step=%s status=%s subgoal=%s",
            step,
            derived_status,
            decision.get("subgoal", ""),
        )

        status = self._record_subgoal_transition(decision)
        if self.wo_sr:
            self.logger.info(
                "[state_routing] step=%s assigned_status=%s applied=false",
                step,
                status,
            )
            self.last_recovery_feedback_event = None
            self._clear_active_recovery_feedback()
            self._maybe_refine_context("periodic")
            return status

        if status == "advance":
            self._maybe_refine_context("advance")
        elif status == "stall":
            self._maybe_refine_context("periodic")
        else:
            self._maybe_refine_context("periodic")
        self._apply_recovery_feedback_event()
        return status

    def _parse_pyautogui_code(self, code: str) -> List[Dict]:
        code = self._normalize_pyautogui_code(code)
        try:
            tree = ast.parse(code)
        except SyntaxError as e:
            raise ValueError(f"Failed to parse GUI tool code: {e}") from e

        def parse_arg(node: ast.AST):
            try:
                return ast.literal_eval(node)
            except Exception:
                if isinstance(node, ast.Name):
                    return node.id
                return ast.unparse(node)

        source_lines = code.splitlines()
        statements = []
        for stmt in tree.body:
            if isinstance(stmt, ast.Expr) and isinstance(stmt.value, ast.Call):
                call = stmt.value
                line_comment = ""
                leading_comments: List[str] = []
                line_index = max(0, int(getattr(stmt, "lineno", 1)) - 1)
                if 0 <= line_index < len(source_lines):
                    line_text = source_lines[line_index]
                    if "#" in line_text:
                        comment_part = line_text.split("#", 1)[1].strip()
                        if comment_part:
                            line_comment = comment_part
                search_index = line_index - 1
                while search_index >= 0:
                    raw_line = source_lines[search_index].strip()
                    if not raw_line:
                        break
                    if raw_line.startswith("#"):
                        leading_comments.append(raw_line[1:].strip())
                        search_index -= 1
                        continue
                    break
                leading_comments.reverse()
                combined_comment = " ".join(part for part in (leading_comments + ([line_comment] if line_comment else [])) if part)
                if (
                    isinstance(call.func, ast.Attribute)
                    and isinstance(call.func.value, ast.Name)
                    and call.func.value.id == "pyautogui"
                ):
                    statements.append(
                        {
                            "type": "call",
                            "method": call.func.attr,
                            "args": [parse_arg(arg) for arg in call.args],
                            "kwargs": [(kw.arg, parse_arg(kw.value)) for kw in call.keywords],
                            "comment": combined_comment,
                        }
                    )
                    continue
            statements.append({"type": "raw", "code": ast.unparse(stmt), "comment": ""})
        return statements

    def _format_py_value(self, value) -> str:
        return repr(value)

    def _build_pyautogui_call(self, method: str, args: List, kwargs: List[Tuple[str, object]]) -> str:
        params = [self._format_py_value(arg) for arg in args]
        params.extend(f"{key}={self._format_py_value(value)}" for key, value in kwargs)
        return f"pyautogui.{method}({', '.join(params)})"

    def _serialize_pyautogui_code(self, statements: List[Dict]) -> str:
        rendered = []
        for stmt in statements:
            if stmt["type"] == "call":
                rendered.append(self._build_pyautogui_call(stmt["method"], stmt["args"], stmt["kwargs"]))
            else:
                rendered.append(stmt["code"])
        return "; ".join(part for part in rendered if part).strip()

    def _find_first_call(self, statements: List[Dict], method: str) -> Optional[Dict]:
        for stmt in statements:
            if stmt.get("type") == "call" and stmt.get("method") == method:
                return stmt
        return None

    def _set_call_point(self, stmt: Dict, x: int, y: int) -> None:
        kwargs = dict(stmt["kwargs"])
        if "x" in kwargs or "y" in kwargs:
            kwargs["x"] = x
            kwargs["y"] = y
            stmt["kwargs"] = [(key, kwargs[key]) for key, _ in stmt["kwargs"] if key in kwargs] + [
                (key, value) for key, value in kwargs.items() if key not in {k for k, _ in stmt["kwargs"]}
            ]
            return

        args = list(stmt["args"])
        if len(args) >= 2:
            args[0], args[1] = x, y
        else:
            args = [x, y] + args
        stmt["args"] = args

    def _insert_move_to_before(self, statements: List[Dict], target_stmt: Dict, x: int, y: int) -> None:
        move_stmt = {"type": "call", "method": "moveTo", "args": [x, y], "kwargs": []}
        for idx, stmt in enumerate(statements):
            if stmt is target_stmt:
                statements.insert(idx, move_stmt)
                return
        statements.insert(0, move_stmt)

    def _extract_grounded_point(self, grounded_cmd: str, action_name: str = "moveTo") -> Tuple[int, int]:
        match = re.search(rf"pyautogui\.{re.escape(action_name)}\((\d+), (\d+)\)", grounded_cmd)
        if not match:
            raise ValueError(f"Failed to extract grounded coordinates from: {grounded_cmd}")
        return int(match.group(1)), int(match.group(2))

    def _has_valid_direct_coordinates(self, code: str) -> bool:
        """Validate planner coordinates in the current screenshot's pixel space."""
        return self.direct_coordinate_adapter.has_valid_coordinates(
            code,
            self.current_screen_width,
            self.current_screen_height,
        )

    def _ground_gui_code(self, code: str, description: str, screenshot: bytes) -> str:
        """Auto-ground mouse-position GUI tool code from action type and description."""
        if not isinstance(code, str) or not code.strip():
            return code

        grounded_code = code
        has_placeholders = any(
            token in grounded_code
            for token in [
                "X_COORD", "Y_COORD",
                "START_X_COORD", "START_Y_COORD", "END_X_COORD", "END_Y_COORD",
            ]
        )
        if self.direct_coordinate_grounding:
            with Image.open(io.BytesIO(screenshot)) as screenshot_image:
                self.current_screen_width, self.current_screen_height = screenshot_image.size
            return self.direct_coordinate_adapter.prepare(
                grounded_code,
                self.current_screen_width,
                self.current_screen_height,
            ).executed_action
        if has_placeholders:
            if not description:
                raise ValueError("Grounding requires action intent, but thought was empty.")
            return self._call_visual_grounder(description, screenshot, grounded_code)
        statements = self._parse_pyautogui_code(grounded_code)

        if "pyautogui.dragTo(" in grounded_code:
            if not description:
                return grounded_code

            start_desc = f"Locate the drag starting point for: {description}"
            end_desc = f"Locate the drag ending point for: {description}"
            start_cmd = self._call_visual_grounder(start_desc, screenshot, "pyautogui.moveTo(X_COORD, Y_COORD)")
            end_cmd = self._call_visual_grounder(end_desc, screenshot, "pyautogui.moveTo(X_COORD, Y_COORD)")
            start_x, start_y = self._extract_grounded_point(start_cmd)
            end_x, end_y = self._extract_grounded_point(end_cmd)
            drag_stmt = self._find_first_call(statements, "dragTo")
            if drag_stmt is None:
                raise ValueError("Failed to find dragTo action in GUI tool code")
            move_stmt = self._find_first_call(statements, "moveTo")
            if move_stmt is not None:
                self._set_call_point(move_stmt, start_x, start_y)
            else:
                self._insert_move_to_before(statements, drag_stmt, start_x, start_y)
            self._set_call_point(drag_stmt, end_x, end_y)
            return self._serialize_pyautogui_code(statements)

        single_point_actions = ["click", "doubleClick", "rightClick", "moveTo", "long_press"]
        matched_single_action = next(
            (name for name in single_point_actions if f"pyautogui.{name}(" in grounded_code),
            None
        )
        if matched_single_action:
            if not description:
                raise ValueError(f"Grounding requires action intent for {matched_single_action}, but thought was empty.")
            grounded_point = self._call_visual_grounder(description, screenshot, "pyautogui.moveTo(X_COORD, Y_COORD)")
            point_x, point_y = self._extract_grounded_point(grounded_point)
            action_stmt = self._find_first_call(statements, matched_single_action)
            if action_stmt is None:
                raise ValueError(f"Failed to find {matched_single_action} action in GUI tool code")
            self._set_call_point(action_stmt, point_x, point_y)
            return self._serialize_pyautogui_code(statements)

        if "pyautogui.scroll(" in grounded_code:
            if not description:
                raise ValueError("Grounding requires action intent for scroll, but thought was empty.")
            move_stmt = self._find_first_call(statements, "moveTo")
            scroll_stmt = self._find_first_call(statements, "scroll")
            if scroll_stmt is None:
                raise ValueError("Failed to find scroll action in GUI tool code")
            if move_stmt is not None:
                grounded_point = self._call_visual_grounder(description, screenshot, "pyautogui.moveTo(X_COORD, Y_COORD)")
                x, y = self._extract_grounded_point(grounded_point)
                self._set_call_point(move_stmt, x, y)
            else:
                grounded_point = self._call_visual_grounder(description, screenshot, "pyautogui.moveTo(X_COORD, Y_COORD)")
                x, y = self._extract_grounded_point(grounded_point)
                scroll_kwargs = dict(scroll_stmt["kwargs"])
                if "x" in scroll_kwargs or "y" in scroll_kwargs:
                    self._set_call_point(scroll_stmt, x, y)
                else:
                    self._insert_move_to_before(statements, scroll_stmt, x, y)
            return self._serialize_pyautogui_code(statements)

        return grounded_code
    
    @staticmethod
    def _parse_uitars_grounding_point(
        response: str,
        screenshot_width: int,
        screenshot_height: int,
    ) -> Tuple[int, int]:
        """Parse the pixel-space point returned by AgentS3's UI-TARS prompt."""
        numericals = re.findall(r"\d+", str(response or ""))
        if len(numericals) < 2:
            raise ValueError(
                "UI-TARS grounding did not return a coordinate pair: "
                f"{response!r}"
            )

        x, y = int(numericals[0]), int(numericals[1])
        if not (0 <= x < screenshot_width and 0 <= y < screenshot_height):
            raise ValueError(
                "UI-TARS grounding returned a point outside the screenshot: "
                f"({x}, {y}) for {screenshot_width}x{screenshot_height}"
            )
        return x, y

    def _call_uitars_grounder(
        self,
        description: str,
        img: Image.Image,
        code: str,
    ) -> str:
        """Ground one point using the same query contract as AgentS3."""
        screenshot_width, screenshot_height = img.size
        prompt = (
            f"Query:{description}\n"
            "Output only the coordinate of one point in your response.\n"
        )
        messages = [
            {
                "role": "system",
                "content": [
                    {"type": "input_text", "text": "You are a helpful assistant."}
                ],
            },
            {
                "role": "user",
                "content": [
                    {"type": "input_text", "text": prompt},
                    {"type": "input_image", "image_url": encode_image(img)},
                ],
            },
        ]
        raw_response = self.visual_grounder_llm(messages, max_retries=3) or ""
        x, y = self._parse_uitars_grounding_point(
            raw_response,
            screenshot_width,
            screenshot_height,
        )
        self._dump_prompt_entry(
            stage="visual_grounder_response",
            payload={
                "raw_response": raw_response,
                "point": [x, y],
                "coordinate_space": "screenshot_pixels",
            },
        )
        return code.replace("X_COORD", str(x)).replace("Y_COORD", str(y))

    def _call_visual_grounder(self, description: str, screenshot: bytes, code: str):
        """Call visual grounder to get coordinates or code using call_cua.
        
        Returns:
            - If GTA1: dict with {"x": x, "y": y} for coordinate replacement
            - If UI-TARS (the default): fill the template from AgentS3-style point grounding
            - If other models: string with complete pyautogui code
        """
        # Convert screenshot bytes to PIL Image
        img = Image.open(io.BytesIO(screenshot))
        screenshot_width, screenshot_height = img.size
        self.current_screen_width = screenshot_width
        self.current_screen_height = screenshot_height

        if "uitars" in self.visual_grounder_model.lower():
            self._dump_prompt_entry(
                stage="visual_grounder",
                payload={
                    "target_description": description,
                    "code_template": code,
                    "screen_width": screenshot_width,
                    "screen_height": screenshot_height,
                    "prompt_contract": "agents3_point_grounding",
                    "screenshot": "<omitted image bytes>",
                },
            )
            return self._call_uitars_grounder(description, img, code)

        def call_grounder(target_desc: str):
            scale = self.visual_grounder_scale if self.visual_grounder_llm.model_name.startswith("gta1") else 1.0
            self._dump_prompt_entry(
                stage="visual_grounder",
                payload={
                    "target_description": target_desc,
                    "code_template": code,
                    "environment": self.guest_platform,
                    "screen_width": screenshot_width,
                    "screen_height": screenshot_height,
                    "scale": scale,
                    "screenshot": "<omitted image bytes>",
                },
            )
            py_cmd, reasoning = self.visual_grounder_llm.call_cua(
                target_desc,
                img,
                environment=self.guest_platform,
                screen_width=screenshot_width,
                screen_height=screenshot_height,
                scale=scale
            )
            self._dump_prompt_entry(
                stage="visual_grounder_response",
                payload={
                    "py_cmd": py_cmd,
                    "reasoning": reasoning,
                },
            )
            if not py_cmd:
                message = f"Visual Grounder failed to provide result. Reasoning: {reasoning}"
                self.logger.critical(message)
                raise SystemExit(message)
            return py_cmd

        # Single-point placeholder mode
        py_cmd = call_grounder(description)
        if "gta1" in self.visual_grounder_model.lower():
            if isinstance(py_cmd, tuple) and len(py_cmd) == 2:
                x, y = py_cmd
                return code.replace("X_COORD", str(x)).replace("Y_COORD", str(y))
            raise ValueError(f"[GTA1] Expected (x, y) tuple, got: {py_cmd}")
        return py_cmd

    def _chunk_pyautogui_statements(self, statements: List[Dict]) -> List[List[Dict]]:
        chunks: List[List[Dict]] = []
        index = 0
        while index < len(statements):
            current = statements[index]
            next_stmt = statements[index + 1] if index + 1 < len(statements) else None
            if (
                current.get("type") == "call"
                and current.get("method") == "moveTo"
                and next_stmt
                and next_stmt.get("type") == "call"
                and next_stmt.get("method") in {"dragTo", "scroll"}
            ):
                chunks.append([current, next_stmt])
                index += 2
                continue
            chunks.append([current])
            index += 1
        return chunks

    def _chunk_requires_grounding(self, statements: List[Dict]) -> bool:
        rendered = self._serialize_pyautogui_code(statements)
        if any(token in rendered for token in ["X_COORD", "Y_COORD", "START_X_COORD", "START_Y_COORD", "END_X_COORD", "END_Y_COORD"]):
            return True
        for stmt in statements:
            if stmt.get("type") != "call":
                continue
            if stmt.get("method") in {"click", "doubleClick", "rightClick", "moveTo", "long_press", "dragTo", "scroll"}:
                return True
        return False

    def _build_chunk_description(
        self,
        chunk: List[Dict],
        chunk_code: str,
        chunk_index: int,
        total_chunks: int,
        grounded_chunk_count: int,
    ) -> str:
        comment_parts = []
        for stmt in chunk:
            comment = re.sub(r"\s+", " ", str(stmt.get("comment", "") or "").strip())
            if comment:
                comment_parts.append(comment)
        joined_comments = " ".join(comment_parts).strip()
        if joined_comments:
            return joined_comments
        if grounded_chunk_count <= 1:
            thought = re.sub(r"\s+", " ", str(self.current_thought or "").strip())
            if thought:
                return thought
        if total_chunks > 1:
            return f"Step {chunk_index + 1}/{total_chunks} of gui_action sequence. Current sub-action code: {chunk_code}"
        return f"Auto-ground this GUI action based on the current screenshot. Current sub-action code: {chunk_code}"

    def _extract_call_point(self, stmt: Dict) -> Optional[Tuple[int, int]]:
        if stmt.get("type") != "call":
            return None
        kwargs = dict(stmt.get("kwargs") or [])
        try:
            if "x" in kwargs and "y" in kwargs:
                return int(float(kwargs["x"])), int(float(kwargs["y"]))
            args = list(stmt.get("args") or [])
            if len(args) >= 2:
                return int(float(args[0])), int(float(args[1]))
        except (TypeError, ValueError):
            return None
        return None

    def _normalize_api_literal_syntax(self, text: str) -> str:
        token_map = {"true": "True", "false": "False", "null": "None"}
        result = []
        token_chars = []
        in_single = False
        in_double = False
        escape = False

        def flush_token():
            nonlocal token_chars
            if not token_chars:
                return
            token = "".join(token_chars)
            result.append(token_map.get(token, token))
            token_chars = []

        for ch in str(text or ""):
            if in_single or in_double:
                result.append(ch)
                if escape:
                    escape = False
                elif ch == "\\":
                    escape = True
                elif in_single and ch == "'":
                    in_single = False
                elif in_double and ch == '"':
                    in_double = False
                continue

            if ch == "'":
                flush_token()
                in_single = True
                result.append(ch)
                continue
            if ch == '"':
                flush_token()
                in_double = True
                result.append(ch)
                continue
            if ch.isalpha() or ch == "_":
                token_chars.append(ch)
                continue

            flush_token()
            result.append(ch)

        flush_token()
        return "".join(result)

    def _repair_windows_path_literals(self, text: str) -> str:
        """Escape bare backslashes in simple quoted Windows drive paths.

        Planner actions are parsed as Python expressions, where a path such as
        ``C:/Users/...`` is preferred because a backslash form otherwise fails
        before the API can normalize it. This
        recovery is intentionally limited to quoted drive-absolute paths.
        """
        pattern = re.compile(
            r"(?P<prefix>[rRuUbBfF]{0,2})(?P<quote>['\"])(?P<body>[A-Za-z]:\\.*?)(?P=quote)"
        )

        def repair(match: re.Match) -> str:
            prefix = match.group("prefix")
            quote = match.group("quote")
            body = match.group("body")
            if "r" not in prefix.lower():
                body = re.sub(r"(?<!\\)\\(?!\\)", r"\\\\", body)
            return f"{prefix}{quote}{body}{quote}"

        return pattern.sub(repair, str(text or ""))

    def _parse_api_input(self, code: str) -> Dict[str, Any]:
        text = self._extract_api_call_expression(code)
        if not text:
            raise ValueError("Decision 'input' must be a non-empty string for tool=api")
        text = self._normalize_api_literal_syntax(text)
        try:
            tree = ast.parse(text, mode="eval")
        except SyntaxError as e:
            repaired_text = self._repair_windows_path_literals(text)
            if repaired_text == text:
                raise ValueError(f"Failed to parse api call: {e}") from e
            try:
                tree = ast.parse(repaired_text, mode="eval")
            except SyntaxError as repaired_error:
                raise ValueError(f"Failed to parse api call: {repaired_error}") from repaired_error
        expr = tree.body
        positional_arguments: List[Any] = []
        arguments: Dict[str, Any] = {}

        if isinstance(expr, ast.Call):
            func = expr.func
            call_args = expr.args
            call_keywords = expr.keywords
        elif isinstance(expr, ast.Attribute) and isinstance(expr.value, ast.Name):
            # Be tolerant of zero-argument calls emitted as `ClassName.method_name`.
            func = expr
            call_args = []
            call_keywords = []
        else:
            raise ValueError("api input must be exactly one call expression")

        if not isinstance(func, ast.Attribute) or not isinstance(func.value, ast.Name):
            raise ValueError("api input must look like ClassName.method_name(...)")

        class_name = func.value.id
        method_name = func.attr
        for index, arg in enumerate(call_args):
            try:
                positional_arguments.append(ast.literal_eval(arg))
            except Exception as e:
                raise ValueError(
                    f"api positional argument #{index + 1} must be a Python literal value"
                ) from e
        for kw in call_keywords:
            if kw.arg is None:
                raise ValueError("api input does not support **kwargs")
            try:
                arguments[kw.arg] = ast.literal_eval(kw.value)
            except Exception as e:
                raise ValueError(
                    f"api argument `{kw.arg}` must be a Python literal value"
                ) from e
        return {
            "class_name": class_name,
            "method_name": method_name,
            "name": f"{class_name}.{method_name}",
            "positional_arguments": positional_arguments,
            "arguments": arguments,
        }

    def _extract_api_call_expression(self, code: str) -> str:
        text = str(code or "").strip()
        if not text:
            return ""
        if "```" in text:
            match = re.search(r"```(?:python|json)?\s*(.*?)```", text, re.DOTALL)
            if match:
                text = match.group(1).strip()
        lines = []
        for raw_line in text.splitlines():
            line = raw_line.strip()
            if not line or line.startswith("#"):
                continue
            if line:
                lines.append(line)
        text = " ".join(lines).strip()
        if text.endswith(";"):
            text = text[:-1].strip()
        return text

    def _api_call(self, code: str) -> str:
        """Execute an API call via setup controller, direct GUI shortcut, or VM-side handler."""
        step_start_time = time.time()
        step = self.current_step_id or (self.operation_count + 1)
        screenshot_file = f"step_{step}.png"
        parsed_call = self._parse_api_input(code)
        call_desc = str(code or "").strip()
        requested_action_fingerprint = self._hash_text(call_desc)
        before_screenshot = self.env.controller.get_screenshot()
        if before_screenshot is None:
            raise RuntimeError("Failed to capture screenshot before api execution")

        try:
            resolved_domain = self.api_registry.choose_domain_for_call(
                self._get_effective_app_domains(),
                parsed_call["class_name"],
                parsed_call["method_name"],
            )
            execution = self.api_registry.invoke(
                resolved_domain,
                parsed_call["name"],
                parsed_call.get("positional_arguments"),
                parsed_call["arguments"],
                self.env,
            )
            execution_mode = str(execution.get("execution_mode", "") or "")
            raw_result = execution.get("raw_result")
            helper_observation = str(execution.get("observation", "") or "").strip()
            model_image = execution.get("model_image")
            model_image_mime_type = str(
                execution.get("model_image_mime_type", "image/png") or "image/png"
            )
            if model_image is not None and not isinstance(model_image, bytes):
                raise TypeError("api model_image must be bytes")

            observed_screenshot = None
            vm_logs = ""
            vm_status = "success"

            if execution_mode == "setup":
                setup_payload = execution.get("payload") or []
                success = self._setup_controller_setup(setup_payload)
                if success is False:
                    raise RuntimeError(f"setup_controller returned False for {call_desc}")
            elif execution_mode == "gui":
                gui_code = str(execution.get("payload", "") or "").strip()
                if not gui_code:
                    raise ValueError(f"api gui payload is empty for {call_desc}")
                obs, _, _, info = self.env.step(gui_code, self.sleep_after_execution)
                self._check_gui_action_response(info)
                observed_screenshot = obs.get("screenshot") if isinstance(obs, dict) else None
            elif execution_mode == "vm":
                vm_payload = execution.get("payload") or {}
                vm_status = str(vm_payload.get("status", "") or "success")
                vm_logs = str(vm_payload.get("output", "") or "").strip()
            else:
                raise ValueError(f"Unsupported api execution mode: {execution_mode}")

            if model_image:
                self.pending_api_image = model_image
                self.pending_api_image_mime_type = model_image_mime_type
                after_screenshot = before_screenshot
                env_changed = False
                wait_elapsed = 0.0
                wait_description = "skipped; image returned directly to model"
            else:
                after_screenshot, env_changed, wait_elapsed = self._wait_for_environment_change(
                    before_screenshot,
                    timeout_seconds=self.post_action_wait_timeout,
                    initial_after_screenshot=observed_screenshot,
                )
                wait_description = (
                    f"{'changed' if env_changed else 'timeout/no visible change'} "
                    f"after {wait_elapsed:.1f}s"
                )
            with open(os.path.join(self.operations_dir, screenshot_file), "wb") as f:
                f.write(after_screenshot)

            recovery_hint = ""
            if execution_mode == "vm" and vm_status != "success":
                recovery_hint = vm_logs or f"status={vm_status}"
            elif not env_changed:
                recovery_hint = f"no_visible_change after {wait_elapsed:.1f}s"

            if self.wo_sa:
                raw_api_output = vm_logs or helper_observation or str(raw_result or "")
                step_abstraction_summary = self._step_abstraction(
                    before_screenshot=None,
                    after_screenshot=None,
                    action_description=f"api call: {call_desc}",
                    recovery_hint=recovery_hint,
                    bash_context={
                        "code": call_desc,
                        "logs": raw_api_output,
                        "status": vm_status if execution_mode == "vm" else "success",
                        "exitcode": 0 if execution_mode != "vm" or vm_status == "success" else 1,
                    },
                )
            elif execution_mode == "vm":
                step_abstraction_summary = self._step_abstraction(
                    before_screenshot=None,
                    after_screenshot=None,
                    action_description=f"api call: {call_desc}",
                    recovery_hint=recovery_hint,
                    bash_context={
                        "code": call_desc,
                        "logs": vm_logs or helper_observation or str(raw_result),
                        "status": vm_status,
                        "exitcode": 0 if vm_status == "success" else 1,
                    },
                )
            else:
                step_abstraction_summary = self._step_abstraction(
                    before_screenshot,
                    after_screenshot,
                    f"api call: {call_desc}",
                    recovery_hint=recovery_hint,
                    wo_roi=self.wo_roi,
                    roi_margin=self.roi_margin,
                )
            step_abstraction_summary = "Result: " + step_abstraction_summary
            self.logger.info("[step_abstraction] Step %s: %s", step, step_abstraction_summary)

            step_time = time.time() - step_start_time
            result_fingerprint = self._hash_text(
                json.dumps(
                    {
                        "mode": execution_mode,
                        "env_changed": env_changed,
                        "raw_result": raw_result,
                        "helper_observation": helper_observation,
                        "vm_status": vm_status,
                        "vm_logs": vm_logs,
                        "model_image_hash": self._hash_bytes(model_image) if model_image else "",
                    },
                    sort_keys=True,
                    ensure_ascii=False,
                    default=str,
                )
            )
            detail_parts = [call_desc, f"mode={execution_mode}"]
            if helper_observation:
                detail_parts.append(helper_observation)
            if vm_logs:
                detail_parts.append(vm_logs)
            detail_text = " | ".join(part for part in detail_parts if part)
            success = execution_mode != "vm" or vm_status == "success"
            self.action_logs.append({
                "step": step,
                "type": API_TOOL,
                "execution_success": success,
                "screenshot": screenshot_file,
                "detail": detail_text,
                "raw_tool_output": self._truncate_raw_evidence(vm_logs or helper_observation or str(raw_result or "")),
                "compact": self._build_compact_log_entry(
                    step=step,
                    tool_type=API_TOOL,
                    success=success,
                    detail=detail_text,
                    verification=(
                        (step_abstraction_summary.replace("Result: ", "") + f" Wait: {wait_description}.")
                        if step_abstraction_summary else f"mode={execution_mode}; wait={wait_description}"
                    ),
                    next_hint="Use another peer tool only if this app API path does not cover the next missing step."
                ),
                "step_time": round(step_time, 2),
                "token_usage": self.step_token_usage,
                "loop_action_fingerprint": requested_action_fingerprint,
                "loop_result_fingerprint": result_fingerprint,
                "decision_action_fingerprint": self.current_decision_action_fingerprint,
                "decision_gui_fingerprint": self.current_decision_gui_fingerprint,
                "decision_result_fingerprint": self._hash_text(
                    f"mode={execution_mode}|success={success}|detail={detail_text}"
                ),
                "observed_change": env_changed,
                "state_routing_applied": self._state_routing_enabled(),
            })
            if not success:
                self.last_recovery_feedback_event = {
                    "type": "tool_execution_failed",
                    "detail": vm_logs or helper_observation or call_desc,
                }
            elif not env_changed and execution_mode != "vm":
                self.last_recovery_feedback_event = {
                    "type": "no_visible_change",
                    "detail": call_desc,
                }

            status_text = "Success" if success else "Failed"
            output_lines = [
                f"api Call: {call_desc}",
                f"Mode: {execution_mode}",
                f"Status: {status_text}",
                f"Wait: {wait_description}",
            ]
            if helper_observation:
                output_lines.append(f"Observation: {helper_observation}")
            if vm_logs:
                output_lines.append(f"Output:\n{vm_logs}")
            return "\n".join(output_lines)

        except Exception as e:
            self.logger.error("api execution error: %s", e)
            step_time = time.time() - step_start_time
            result_fingerprint = self._hash_text(f"api_error={str(e)}")
            try:
                screenshot = self.env.controller.get_screenshot()
                if screenshot is not None:
                    with open(os.path.join(self.operations_dir, screenshot_file), "wb") as f:
                        f.write(screenshot)
            except Exception:
                pass
            self.action_logs.append({
                "step": step,
                "type": API_TOOL,
                "execution_success": False,
                "screenshot": screenshot_file,
                "detail": call_desc,
                "execution_status": ("observation_unavailable" if "OBSERVATION_UNAVAILABLE" in str(e) else "error"),
                "action_outcome_unknown": "OBSERVATION_UNAVAILABLE" in str(e),
                "compact": self._build_compact_log_entry(
                    step=step,
                    tool_type=API_TOOL,
                    success=False,
                    detail=call_desc,
                    verification=f"Error: {str(e)}",
                    next_hint=("Refresh state before retrying; the action may already have executed." if "OBSERVATION_UNAVAILABLE" in str(e) else "Either fix the API call arguments or switch to bash/gui for the same subgoal.")
                ),
                "step_time": round(step_time, 2),
                "token_usage": self.step_token_usage,
                "loop_action_fingerprint": requested_action_fingerprint,
                "loop_result_fingerprint": result_fingerprint,
                "decision_action_fingerprint": self.current_decision_action_fingerprint,
                "decision_gui_fingerprint": self.current_decision_gui_fingerprint,
                "decision_result_fingerprint": self._hash_text(
                    f"status=error|api_error={str(e)}|detail={call_desc}"
                ),
            })
            self.last_recovery_feedback_event = {
                "type": ("observation_unavailable" if "OBSERVATION_UNAVAILABLE" in str(e) else "tool_execution_failed"),
                "detail": str(e),
            }
            return f"api Call: {call_desc}\nStatus: {'Unknown (observation unavailable)' if 'OBSERVATION_UNAVAILABLE' in str(e) else 'Failed'}\nError: {str(e)}"

    @staticmethod
    def _check_gui_action_response(info):
        # Adapters without a command response retain their existing behavior.
        if not isinstance(info, dict) or "action_response" not in info:
            return
        response = info["action_response"]
        if not isinstance(response, dict):
            raise RuntimeError("OBSERVATION_UNAVAILABLE: action dispatch returned no acknowledgement; refresh state before any retry")
        code = response.get("returncode", response.get("return_code", 0))
        if response.get("status") != "success" or code != 0:
            detail = response.get("error") or response.get("message") or str(response)
            raise RuntimeError(f"GUI command reported error (may have partially executed): {detail}")

    def _gui_action(self, code: str) -> str:
        """Execute gui_action tool, grounding and executing multiple pyautogui statements sequentially."""
        code = self._normalize_pyautogui_code(code)
        requested_action_fingerprint = self._hash_text(code)
        step_start_time = time.time()
        step = self.current_step_id or (self.operation_count + 1)
        screenshot_file = f"step_{step}.png"

        try:
            before_screenshot = self.env.controller.get_screenshot()
            if before_screenshot is None:
                raise RuntimeError("Pre-action screenshot unavailable; no GUI action dispatched")
            statements = self._parse_pyautogui_code(code)
            chunks = self._chunk_pyautogui_statements(statements)
            grounded_chunk_count = sum(1 for chunk in chunks if self._chunk_requires_grounding(chunk))

            current_screenshot = before_screenshot
            after_screenshot = before_screenshot
            env_changed = False
            total_wait_elapsed = 0.0
            final_code_parts: List[str] = []
            history_code_parts: List[str] = []

            for chunk_index, chunk in enumerate(chunks):
                chunk_code = self._serialize_pyautogui_code(chunk)
                chunk_description = self._build_chunk_description(
                    chunk,
                    chunk_code,
                    chunk_index,
                    len(chunks),
                    grounded_chunk_count,
                )
                requires_grounding = self._chunk_requires_grounding(chunk)
                effective_description = chunk_description if requires_grounding else ""
                if self.direct_coordinate_grounding:
                    with Image.open(io.BytesIO(current_screenshot)) as screenshot_image:
                        self.current_screen_width, self.current_screen_height = screenshot_image.size
                    prepared_action = self.direct_coordinate_adapter.prepare(
                        chunk_code,
                        self.current_screen_width,
                        self.current_screen_height,
                    )
                    history_chunk_code = prepared_action.history_action
                    final_chunk_code = prepared_action.executed_action
                else:
                    grounded_code = self._ground_gui_code(
                        chunk_code,
                        effective_description,
                        current_screenshot,
                    )
                    final_chunk_code = postprocess_action(grounded_code)
                    history_chunk_code = final_chunk_code
                self.logger.info(
                    "[gui_action] step=%s chunk=%s/%s grounded=%s",
                    step,
                    chunk_index + 1,
                    len(chunks),
                    final_chunk_code,
                )
                obs, _, _, info = self.env.step(final_chunk_code, self.sleep_after_execution)
                self._check_gui_action_response(info)
                observed_screenshot = obs.get("screenshot") if isinstance(obs, dict) else None
                after_screenshot, chunk_changed, wait_elapsed = self._wait_for_environment_change(
                    current_screenshot,
                    timeout_seconds=self.post_action_wait_timeout,
                    initial_after_screenshot=observed_screenshot,
                )
                current_screenshot = after_screenshot
                env_changed = env_changed or chunk_changed
                total_wait_elapsed += wait_elapsed
                final_code_parts.append(final_chunk_code)
                history_code_parts.append(history_chunk_code)

            with open(os.path.join(self.operations_dir, screenshot_file), "wb") as f:
                f.write(after_screenshot)

            final_code = "; ".join(part for part in final_code_parts if part)
            history_code = "; ".join(part for part in history_code_parts if part)
            eval_desc = final_code
            recovery_hint = f"no_visible_change after {total_wait_elapsed:.1f}s" if not env_changed else ""
            step_abstraction_summary = self._step_abstraction(
                before_screenshot,
                after_screenshot,
                eval_desc,
                recovery_hint=recovery_hint,
                wo_roi=self.wo_roi,
                roi_margin=self.roi_margin,
            )
            step_abstraction_summary = "Result: " + step_abstraction_summary
            self.logger.info(f"[step_abstraction] Step {step}: {step_abstraction_summary}")

            step_time = time.time() - step_start_time
            result_fingerprint = self._hash_text("success=True")
            # Direct-coordinate mode already uses native screenshot pixels, so
            # the recorded and executed actions have the same coordinates.
            self.action_logs.append({
                "step": step,
                "type": "gui_action",
                "execution_success": True,
                "screenshot": screenshot_file,
                "detail": str(history_code),
                **(
                    {"executed_detail": str(final_code)}
                    if self.direct_coordinate_grounding
                    else {}
                ),
                "compact": self._build_compact_log_entry(
                    step=step,
                    tool_type="gui_action",
                    success=True,
                    detail=history_code,
                    verification=(
                        (step_abstraction_summary.replace("Result: ", "") + f" Wait: {'changed' if env_changed else 'timeout/no visible change'} after {total_wait_elapsed:.1f}s.")
                        if step_abstraction_summary else f"wait={'changed' if env_changed else 'timeout'} after {total_wait_elapsed:.1f}s"
                    ),
                    next_hint="Verify the exact requested outcome before terminating."
                ),
                "step_time": round(step_time, 2),
                "token_usage": self.step_token_usage,
                "loop_action_fingerprint": requested_action_fingerprint,
                "loop_result_fingerprint": result_fingerprint,
                "decision_action_fingerprint": self.current_decision_action_fingerprint,
                "decision_gui_fingerprint": self.current_decision_gui_fingerprint,
                "decision_result_fingerprint": self._hash_text(
                    f"env_changed={env_changed}|detail={final_code}"
                ),
                "observed_change": env_changed,
                "state_routing_applied": self._state_routing_enabled(),
            })
            if not env_changed:
                self.last_recovery_feedback_event = {
                    "type": "no_visible_change",
                    "detail": str(history_code),
                }

            return f"GUI Action Code: {final_code}\nStatus: Success\nWait: {'changed' if env_changed else 'timeout/no visible change'} after {total_wait_elapsed:.1f}s\n{step_abstraction_summary}"

        except Exception as e:
            self.logger.error(f"GUI action execution error: {e}")
            step_time = time.time() - step_start_time
            result_fingerprint = self._hash_text(f"success=False|error={str(e)}")
            try:
                screenshot = self.env.controller.get_screenshot()
                if screenshot is not None:
                    with open(os.path.join(self.operations_dir, screenshot_file), "wb") as f:
                        f.write(screenshot)
            except Exception:
                pass
            self.action_logs.append({
                "step": step,
                "type": "gui_action",
                "execution_success": False,
                "screenshot": screenshot_file,
                "detail": str(code),
                "execution_status": ("observation_unavailable" if "OBSERVATION_UNAVAILABLE" in str(e) else "error"),
                "action_outcome_unknown": "OBSERVATION_UNAVAILABLE" in str(e),
                "compact": self._build_compact_log_entry(
                    step=step,
                    tool_type="gui_action",
                    success=False,
                    detail=code,
                    verification=f"Error: {str(e)}",
                    next_hint=("Refresh state before retrying; the action may already have executed." if "OBSERVATION_UNAVAILABLE" in str(e) else "Switch target or tool instead of repeating the same GUI interaction.")
                ),
                "step_time": round(step_time, 2),
                "token_usage": self.step_token_usage,
                "loop_action_fingerprint": requested_action_fingerprint,
                "loop_result_fingerprint": result_fingerprint,
                "decision_action_fingerprint": self.current_decision_action_fingerprint,
                "decision_gui_fingerprint": self.current_decision_gui_fingerprint,
                "decision_result_fingerprint": self._hash_text(
                    f"status=error|error={str(e)}|detail={code}"
                ),
            })
            self.last_recovery_feedback_event = {
                "type": ("observation_unavailable" if "OBSERVATION_UNAVAILABLE" in str(e) else "tool_execution_failed"),
                "detail": str(e),
            }

            if "Connection error" in str(e):
                raise SystemExit(f"GUI action execution connection error: {e}") from e

            return f"GUI Action Code: {code}\nStatus: {'Unknown (observation unavailable)' if 'OBSERVATION_UNAVAILABLE' in str(e) else 'Failed'}\nError: {str(e)}"

    def _step_abstraction(self, before_screenshot: Optional[bytes], after_screenshot: Optional[bytes],
            action_description: str, recovery_hint: str = "", wo_roi: bool = False,
            roi_margin: int = 50, bash_context: Optional[Dict[str, Any]] = None) -> str:
        """Abstract step from GUI screenshots or bash execution observations.

        Args:
            before_screenshot: Screenshot before action
            after_screenshot: Screenshot after action
            action_description: Description of the action performed
            wo_roi: If True, disable ROI cropping (default: False means ROI cropping is enabled)
            roi_margin: Margin to add around ROI when cropping (default: 50)
            bash_context: Optional bash execution payload for non-GUI steps

        Returns:
            Concise summary string.
        """
        if self.wo_sa:
            raw_evidence = self._build_raw_step_evidence(
                action_description=action_description,
                recovery_hint=recovery_hint,
                bash_context=bash_context,
            )
            self.logger.info("[step_abstraction] disabled; raw evidence: %s", raw_evidence)
            return raw_evidence

        try:
            if not self._s2l_enabled():
                prompt = self._build_baseline_step_abstraction_prompt(action_description)
            elif self.guest_platform == "android":
                prompt = ANDROID_STEP_ABSTRACTION_PROMPT.format(
                    task_instruction=getattr(self, "task_instruction", "") or "None",
                    current_subgoal=self._step_abstraction_subgoal(),
                    action_description=action_description,
                    recovery_hint=recovery_hint or "None",
                )
            elif not self._planner_subgoal_enabled():
                prompt = NO_L2S_STEP_ABSTRACTION_PROMPT.format(
                    task_instruction=getattr(self, "task_instruction", "") or "None",
                    action_description=action_description,
                    recovery_hint=recovery_hint if recovery_hint else "None",
                )
            else:
                prompt = STEP_ABSTRACTION_PROMPT.format(
                    task_instruction=getattr(self, "task_instruction", "") or "None",
                    current_subgoal=self._step_abstraction_subgoal(),
                    action_description=action_description,
                    recovery_hint=recovery_hint if recovery_hint else "None",
                )
            prompt += self._build_completed_condition_monitor_prompt()
            if not self.wo_global_facts and self.guest_platform != "android":
                prompt += GLOBAL_FACT_PROMPT_EXTENSION
                prompt += self._build_global_fact_update_prompt()
            if bash_context is not None:
                bash_logs = bash_context.get("logs", "")
                key_identifiers = self._extract_bash_step_identifiers(bash_logs)
                identifier_section = ""
                if key_identifiers:
                    identifier_section = (
                        "Detected exact identifiers from output; preserve those relevant "
                        f"to the {'task' if (not self._planner_subgoal_enabled() or not self._s2l_enabled()) else 'task/subgoal'}:\n"
                        + "\n".join(f"- {item}" for item in key_identifiers)
                        + "\n\n"
                    )
                step_intent = getattr(self, "current_thought", "") or "None"
                messages = [
                    {
                        "role": "user",
                        "content": (
                            "Bash execution observations:\n"
                            f"Command:\n{bash_context.get('code', '')}\n\n"
                            f"Current step intent:\n{step_intent}\n\n"
                            f"Status: {bash_context.get('status', '')}\n"
                            f"Exit code: {bash_context.get('exitcode', '')}\n\n"
                            f"{identifier_section}"
                            f"Output:\n{self._truncate_bash_step_abstraction_logs(bash_logs)}\n\n"
                            f"{prompt}"
                        ),
                    }
                ]
            else:
                if before_screenshot is None or after_screenshot is None:
                    raise ValueError("GUI step abstraction requires before and after screenshots")

                before_img = Image.open(io.BytesIO(before_screenshot))
                after_img = Image.open(io.BytesIO(after_screenshot))

                if before_img.size != after_img.size:
                    self.logger.error(f"[ANOMALY] Screenshot size mismatch detected!")

                    import datetime
                    timestamp = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
                    error_dir = os.path.join(self.operations_dir, "size_mismatch_errors")
                    os.makedirs(error_dir, exist_ok=True)
                    before_img.save(os.path.join(error_dir, f"{timestamp}_before.png"))
                    after_img.save(os.path.join(error_dir, f"{timestamp}_after.png"))
                    self.logger.error(f"  Saved error screenshots to: {error_dir}")

                if not wo_roi:
                    try:
                        cropped_before, cropped_after = get_change_roi(
                            before_img, after_img,
                            margin=roi_margin,
                        )

                        if cropped_before is not None and cropped_after is not None:
                            before_img = cropped_before
                            after_img = cropped_after
                        else:
                            raise ValueError("Step abstraction found no visual change ROI")
                    except Exception as roi_error:
                        self.logger.warning(f"ROI detection failed, using full screenshots: {roi_error}")

                before_buffer = io.BytesIO()
                after_buffer = io.BytesIO()
                before_img.save(before_buffer, format="PNG")
                after_img.save(after_buffer, format="PNG")

                before_b64 = base64.b64encode(before_buffer.getvalue()).decode("utf-8")
                after_b64 = base64.b64encode(after_buffer.getvalue()).decode("utf-8")

                messages = [
                    {
                        "role": "user",
                        "content": [
                            {"type": "input_text", "text": "Before screenshot:"},
                            {"type": "input_image", "image_url": f"data:image/png;base64,{before_b64}"},
                            {"type": "input_text", "text": "After screenshot:"},
                            {"type": "input_image", "image_url": f"data:image/png;base64,{after_b64}"},
                            {"type": "input_text", "text": prompt}
                        ]
                    }
                ]

            self._dump_prompt_entry(stage="step_abstraction", payload={"messages": messages})
            step_abstraction = self.state_manager_llm(
                messages,
                enable_thinking=False,
                thinking_token_budget=self.thinking_token_budget,
                preserve_thinking=self.preserve_thinking,
            )
            self._dump_prompt_entry(stage="step_abstraction_response", payload=step_abstraction)
            return self._parse_abstraction_payload(step_abstraction.strip())

        except Exception as e:
            self.logger.error(f"Failed to abstract step: {e}")
            raise

    def _run_windows_python_script(self, code: str) -> Dict[str, Any]:
        code = self._normalize_windows_execution_code(code)
        wrapper = (
            "import runpy, pathlib, tempfile, sys\n"
            f"code = {json.dumps(code)}\n"
            "path = pathlib.Path(tempfile.gettempdir()) / 'locallstc_task.py'\n"
            "path.write_text(code, encoding='utf-8')\n"
            "runpy.run_path(str(path), run_name='__main__')\n"
        )
        output = self.env.controller.execute_python_command(wrapper) or {}
        if "return_code" not in output and "returncode" in output:
            output["return_code"] = output.get("returncode")
        return output

    def _normalize_windows_execution_code(self, code: str) -> str:
        """Normalize planner-produced Windows bash_execution payloads.

        On Windows the historical "bash_execution" channel executes Python in
        the guest. Models sometimes still include the tool name, a `python -c`
        wrapper, literal `\n` escapes, or a simple cmd.exe command. Normalize
        those common artifacts before writing locallstc_task.py.
        """
        code = str(code or "").strip()
        if not code:
            return code

        if code.lower().startswith("bash_execution"):
            code = code[len("bash_execution"):].strip()

        code = self._expand_escaped_newlines_outside_strings(code)

        python_c_match = re.match(r"(?is)^(?:python(?:\.exe)?|py)\s+-c\s+(.+)$", code.strip())
        if python_c_match:
            payload = python_c_match.group(1).strip()
            # Remove only the shell wrapper quotes. ast.literal_eval() is not
            # appropriate here because it eagerly decodes escapes belonging to
            # the embedded Python source: for example, ``'line 1\\nline 2'``
            # would become an invalid multiline single-quoted literal.
            if (
                len(payload) >= 2
                and payload[0] == payload[-1]
                and payload[0] in {"'", '"'}
            ):
                payload = payload[1:-1]
            code = self._expand_escaped_newlines_outside_strings(payload).strip()

        try:
            ast.parse(code)
            return code
        except SyntaxError:
            pass

        # Compatibility for occasional shell/cmd commands emitted on Windows.
        # Keep this narrow: syntactically invalid Python is only treated as a
        # shell command after normal Python and `python -c` forms fail.
        return (
            "import subprocess, sys\n"
            f"cmd = {json.dumps(code)}\n"
            "result = subprocess.run(cmd, shell=True, stdout=subprocess.PIPE, "
            "stderr=subprocess.STDOUT, text=True)\n"
            "sys.stdout.write(result.stdout or '')\n"
            "sys.exit(result.returncode)\n"
        )

    def _bash_execution(self, code: str) -> str:
        """Execute bash commands or Python scripts (not pyautogui)."""
        if self.guest_platform == "android":
            raise ValueError("bash_execution is disabled on Android")
        code = self._normalize_bash_command(code)
        action_fingerprint = self._hash_text(code)
        # Record step start time
        step_start_time = time.time()

        step = self.current_step_id or (self.operation_count + 1)

        try:
            if self.guest_platform.startswith("win"):
                output_dict = self._run_windows_python_script(code)
            else:
                # Provider workaround:
                # run_bash_script is unstable on some providers, so execute bash via run_python_script.
                escaped_code = json.dumps(code)
                escaped_working_dir = json.dumps(self.bash_working_dir)
                py_wrapper = f"""
import subprocess
import sys
import os

cmd = {escaped_code}
working_dir = os.path.expanduser({escaped_working_dir})
if not os.path.isdir(working_dir):
    working_dir = os.path.expanduser("~")
env = os.environ.copy()
env.setdefault("HOME", os.path.expanduser("~"))
env["SHELL"] = "/bin/bash"
env.setdefault("PATH", "/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin")
try:
    result = subprocess.run(
        ["/bin/bash", "-lc", cmd],
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        timeout={int(self.bash_timeout)},
        cwd=working_dir,
        env=env,
    )
    sys.stdout.write(result.stdout or "")
    sys.exit(result.returncode)
except subprocess.TimeoutExpired as e:
    sys.stdout.write((e.stdout or "") + "\\n[TimeoutExpired]")
    sys.exit(124)
"""
                output_dict = self.env.controller.run_python_script(py_wrapper)
            output_dict = output_dict or {}
            status = output_dict.get("status", "error")
            exitcode = output_dict.get("return_code", output_dict.get("returncode", 1))
            logs = output_dict.get("output", "")
            if not logs and output_dict.get("message"):
                logs = output_dict.get("message", "")
            if (status != "success" or exitcode != 0) and output_dict.get("error"):
                logs = (logs + "\n" + output_dict.get("error", "")).strip()
            self.logger.info("[bash_output]\n%s", logs if logs else "")

            before_screenshot = self.env.controller.get_screenshot()
            after_screenshot, env_changed, wait_elapsed = self._wait_for_environment_change(
                before_screenshot,
                timeout_seconds=self.post_action_wait_timeout,
            )
            screenshot_file = f"step_{step}.png"

            if after_screenshot is not None:
                with open(os.path.join(self.operations_dir, screenshot_file), "wb") as f:
                    f.write(after_screenshot)
            else:
                screenshot_file = ""

            recovery_hint = ""
            if exitcode != 0 or status != "success":
                recovery_hint = logs or f"exitcode={exitcode}"
            step_abstraction_summary = self._step_abstraction(
                before_screenshot=None,
                after_screenshot=None,
                action_description=f"Bash command: {code}",
                recovery_hint=recovery_hint,
                bash_context={
                    "code": code,
                    "logs": logs,
                    "status": status,
                    "exitcode": exitcode,
                },
            )
            step_abstraction_summary = "Result: " + step_abstraction_summary
            self.logger.info(f"[step_abstraction] Step {step}: {step_abstraction_summary}")

            # Generate step_abstract summary
            thought_prefix = self.current_thought if self.current_thought else ""
            if step_abstraction_summary:
                step_abstract = (
                    f"Step {step}:\n"
                    f"Bash command.\n"
                    f"Code: {code}."
                )
            else:
                step_abstract = (
                    f"Step {step}:\n"
                    f"Bash command.\n"
                    f"Code: {code}."
                )
            if thought_prefix:
                step_abstract += f"\nReasoning: {thought_prefix}"
            if step_abstraction_summary:
                step_abstract += f"\n{step_abstraction_summary}"
            step_abstract += (
                f"\nWait observation: {'changed' if env_changed else 'timeout/no visible change'} after {wait_elapsed:.1f}s."
            )
            result_fingerprint = self._hash_text(
                f"status={status}|exitcode={exitcode}|output={logs}|wait={'changed' if env_changed else 'timeout'}"
            )

            # Calculate step execution time
            step_time = time.time() - step_start_time

            self.action_logs.append({
                "step": step,
                "type": "bash_execution",
                "execution_success": exitcode == 0 and status == "success",
                "screenshot": screenshot_file,
                "detail": code,
                "raw_tool_output": self._truncate_raw_evidence(logs),
                "compact": self._build_compact_log_entry(
                    step=step,
                    tool_type="bash_execution",
                    success=(exitcode == 0 and status == "success"),
                    detail=code,
                    verification=(
                        (step_abstraction_summary.replace("Result: ", "") + f" Wait: {'changed' if env_changed else 'timeout/no visible change'} after {wait_elapsed:.1f}s.")
                        if step_abstraction_summary else f"exitcode={exitcode}; wait={'changed' if env_changed else 'timeout'} after {wait_elapsed:.1f}s"
                    ),
                    next_hint="Use the command output to decide whether GUI verification is still needed."
                ),
                "step_time": round(step_time, 2),
                "token_usage": self.step_token_usage,
                "loop_action_fingerprint": action_fingerprint,
                "loop_result_fingerprint": result_fingerprint,
                "decision_action_fingerprint": self.current_decision_action_fingerprint,
                "decision_gui_fingerprint": self.current_decision_gui_fingerprint,
                "decision_result_fingerprint": self._hash_text(
                    f"exitcode={exitcode}|output={logs}"
                ),
                "observed_change": env_changed,
                "state_routing_applied": self._state_routing_enabled(),
            })
            if exitcode != 0 or status != "success":
                self.last_recovery_feedback_event = {
                    "type": "tool_execution_failed",
                    "detail": logs or f"exitcode={exitcode}",
                }

            # Return execution result text for planner observations.
            status_str = "Success" if (exitcode == 0 and status == "success") else "Failed"
            return f"Bash Command: {code}\nStatus: {status_str}\nWait: {'changed' if env_changed else 'timeout/no visible change'} after {wait_elapsed:.1f}s\nOutput:\n{logs}"
            
        except Exception as e:
            self.logger.error(f"Bash execution error: {e}")

            screenshot = self.env.controller.get_screenshot()
            screenshot_file = f"step_{step}.png"

            if screenshot is not None:
                with open(os.path.join(self.operations_dir, screenshot_file), "wb") as f:
                    f.write(screenshot)
            else:
                screenshot_file = ""

            # Generate step_abstract summary for error
            thought_prefix = self.current_thought if self.current_thought else ""
            step_abstract = (
                f"Step {step}:\n"
                f"Bash execution failed.\n"
                f"Code: {code}."
            )
            if thought_prefix:
                step_abstract += f"\nReasoning: {thought_prefix}"
            step_abstract += f"\nError: {str(e)}"
            result_fingerprint = self._hash_text(f"error={str(e)}")

            self.action_logs.append({
                "step": step,
                "type": "bash_execution",
                "execution_success": False,
                "screenshot": screenshot_file,
                "detail": code,
                "execution_status": ("observation_unavailable" if "OBSERVATION_UNAVAILABLE" in str(e) else "error"),
                "action_outcome_unknown": "OBSERVATION_UNAVAILABLE" in str(e),
                "compact": self._build_compact_log_entry(
                    step=step,
                    tool_type="bash_execution",
                    success=False,
                    detail=code,
                    verification=f"Error: {str(e)}",
                    next_hint="Try a different command or switch back to GUI if the shell path is brittle."
                ),
                "token_usage": self.step_token_usage,
                "loop_action_fingerprint": action_fingerprint,
                "loop_result_fingerprint": result_fingerprint,
                "decision_action_fingerprint": self.current_decision_action_fingerprint,
                "decision_gui_fingerprint": self.current_decision_gui_fingerprint,
                "decision_result_fingerprint": self._hash_text(
                    f"status=error|bash_error={str(e)}|code={code}"
                ),
            })
            self.last_recovery_feedback_event = {
                "type": ("observation_unavailable" if "OBSERVATION_UNAVAILABLE" in str(e) else "tool_execution_failed"),
                "detail": str(e),
            }

            # Return execution result text for planner observations.
            return f"Bash Command: {code}\nStatus: {'Unknown (observation unavailable)' if 'OBSERVATION_UNAVAILABLE' in str(e) else 'Failed'}\nError: {str(e)}"

    def _wait(self, seconds_input: Any = "") -> str:
        """Wait until the environment changes or timeout is reached."""
        wait_timeout = self.explicit_wait_timeout
        if isinstance(seconds_input, str) and seconds_input.strip():
            try:
                wait_timeout = max(1.0, float(seconds_input.strip()))
            except ValueError:
                wait_timeout = self.explicit_wait_timeout
        elif isinstance(seconds_input, (int, float)):
            wait_timeout = max(1.0, float(seconds_input))
        self.logger.info(f"[wait] Polling for environment change with timeout={wait_timeout:.1f}s...")

        # Record step start time
        step_start_time = time.time()

        step = self.current_step_id or (self.operation_count + 1)

        try:
            # Get before screenshot
            before_screenshot = self.env.controller.get_screenshot()
            screenshot_file = f"step_{step}.png"

            after_screenshot, env_changed, wait_elapsed = self._wait_for_environment_change(
                before_screenshot,
                timeout_seconds=wait_timeout,
            )
            with open(os.path.join(self.operations_dir, screenshot_file), "wb") as f:
                f.write(after_screenshot)

            recovery_hint = (
                f"wait timed out after {wait_elapsed:.1f}s"
                if not env_changed else ""
            )
            step_abstraction_summary = self._step_abstraction(
                before_screenshot, after_screenshot,
                f"Waited until the environment changed or timed out after {wait_timeout:.1f} seconds",
                recovery_hint=recovery_hint,
                wo_roi=self.wo_roi, roi_margin=self.roi_margin
            )
            step_abstraction_summary = "Result: " + step_abstraction_summary
            self.logger.info(f"[step_abstraction] Step {step}: {step_abstraction_summary}")

            # Generate step_abstract
            thought_prefix = self.current_thought if self.current_thought else ""
            step_abstract = (
                f"Step {step}:\n"
                f"Wait.\n"
                f"Mode: event-driven wait with timeout {wait_timeout:.1f} seconds."
            )
            if thought_prefix:
                step_abstract += f"\nReasoning: {thought_prefix}"
            if step_abstraction_summary:
                step_abstract += f"\n{step_abstraction_summary}"
            step_abstract += f"\nOutcome: {'environment changed' if env_changed else 'timeout/no visible change'} after {wait_elapsed:.1f}s."

            # Calculate step execution time
            step_time = time.time() - step_start_time

            self.action_logs.append({
                "step": step,
                "type": "wait",
                "execution_success": True,
                "screenshot": screenshot_file,
                "detail": f"event-driven wait ({'changed' if env_changed else 'timeout'})",
                "compact": self._build_compact_log_entry(
                    step=step,
                    tool_type="wait",
                    success=True,
                    detail=f"event-driven wait ({'changed' if env_changed else 'timeout'})",
                    verification=(
                        (step_abstraction_summary.replace("Result: ", "") + f" Outcome: {'changed' if env_changed else 'timeout/no visible change'} after {wait_elapsed:.1f}s.")
                        if step_abstraction_summary else f"{'changed' if env_changed else 'timeout'} after {wait_elapsed:.1f}s"
                    ),
                    next_hint="Check whether the requested UI state is now visible."
                ),
                "step_time": round(step_time, 2),
                "token_usage": self.step_token_usage,
                "observed_change": env_changed,
                "state_routing_applied": self._state_routing_enabled(),
            })
            if not env_changed:
                self.last_recovery_feedback_event = {
                    "type": "no_visible_change",
                    "detail": f"event-driven wait timed out after {wait_elapsed:.1f}s",
                }

            # Return execution result text for planner observations.
            return f"Wait: event-driven\nStatus: Success\nOutcome: {'changed' if env_changed else 'timeout/no visible change'} after {wait_elapsed:.1f}s\n{step_abstraction_summary}"

        except Exception as e:
            self.logger.error(f"Wait execution error: {e}")

            # Generate step_abstract for error
            thought_prefix = self.current_thought if self.current_thought else ""
            step_abstract = (
                f"Step {step}:\n"
                f"Wait failed.\n"
                f"Mode: event-driven wait with timeout {wait_timeout:.1f} seconds."
            )
            if thought_prefix:
                step_abstract += f"\nReasoning: {thought_prefix}"
            step_abstract += f"\nError: {str(e)}"

            # Calculate step execution time
            step_time = time.time() - step_start_time

            self.action_logs.append({
                "step": step,
                "type": "wait",
                "execution_success": False,
                "screenshot": screenshot_file if 'screenshot_file' in locals() else "",
                "detail": "event-driven wait failed",
                "execution_status": ("observation_unavailable" if "OBSERVATION_UNAVAILABLE" in str(e) else "error"),
                "action_outcome_unknown": "OBSERVATION_UNAVAILABLE" in str(e),
                "compact": self._build_compact_log_entry(
                    step=step,
                    tool_type="wait",
                    success=False,
                    detail="event-driven wait failed",
                    verification=f"Error: {str(e)}",
                    next_hint="Re-check the app state directly instead of relying on the failed wait."
                ),
                "step_time": round(step_time, 2),
                "token_usage": self.step_token_usage
            })
            self.last_recovery_feedback_event = {
                "type": ("observation_unavailable" if "OBSERVATION_UNAVAILABLE" in str(e) else "tool_execution_failed"),
                "detail": str(e),
            }

            # Return execution result text for planner observations.
            return f"Wait: event-driven\nStatus: {'Unknown (observation unavailable)' if 'OBSERVATION_UNAVAILABLE' in str(e) else 'Failed'}\nError: {str(e)}"


    def _evaluate_and_save(self, task_config: dict,
                          is_infeasible: bool = False, termination_reason: str = "") -> float:
        """Evaluate task and save results."""
        self.logger.info(f"\n{'='*80}")
        self.logger.info("Task Evaluation")
        self.logger.info("="*80)

        try:
            # self.logger.info("Closing temporary windows...")
            # self.env.step("pyautogui.press('esc')", 0.5)

            self.logger.info("Running benchmark evaluation once...")
            score = self._evaluate_once()
        except Exception as e:
            self.logger.error(f"Evaluation failed: {e}")
            raise RuntimeError("OSWorld-Verified evaluator did not return a score") from e

        unique_logged_steps = {
            int(log.get("step"))
            for log in self.action_logs
            if log.get("step") is not None
        }
        gui_steps = len({
            int(log.get("step"))
            for log in self.action_logs
            if log.get("type") in GUI_ACTION_TOOLS and log.get("step") is not None
        })
        api_steps = len({
            int(log.get("step"))
            for log in self.action_logs
            if log.get("type") == API_TOOL and log.get("step") is not None
        })
        bash_steps = len({
            int(log.get("step"))
            for log in self.action_logs
            if log.get("type") == "bash_execution" and log.get("step") is not None
        })
        wait_steps = len({
            int(log.get("step"))
            for log in self.action_logs
            if log.get("type") == "wait" and log.get("step") is not None
        })
        termination_steps = len({
            int(log.get("step"))
            for log in self.action_logs
            if log.get("type") == "termination" and log.get("step") is not None
        })
        infeasible_steps = len({
            int(log.get("step"))
            for log in self.action_logs
            if log.get("type") == "infeasible" and log.get("step") is not None
        })

        global_planner_cost, global_planner_prompt, global_planner_completion, global_planner_images = self.global_planner_llm.get_usage()
        visual_grounder_cost, visual_grounder_prompt, visual_grounder_completion, visual_grounder_images = self.visual_grounder_llm.get_usage()
        state_manager_cost, state_manager_prompt, state_manager_completion, state_manager_images = self.state_manager_llm.get_usage()
        jev_cost = float(self._jev_task_usage["cost"])
        jev_prompt = int(self._jev_task_usage["prompt_tokens"])
        jev_completion = int(self._jev_task_usage["completion_tokens"])
        jev_requests = int(self._jev_task_usage["request_count"])
        jev_latency = float(self._jev_task_usage["latency_seconds"])
        jev_memory_latency = float(self._jev_task_usage["memory_latency_seconds"])
        jev_api_latency = float(self._jev_task_usage["api_latency_seconds"])
        self.logger.info(
            "[jev_usage] requests=%s prompt_tokens=%s completion_tokens=%s",
            jev_requests,
            jev_prompt,
            jev_completion,
        )
        self.logger.info(
            "[latency_summary] global_planner=%.6f jev_memory=%.6f "
            "jev_api=%.6f jev_total=%.6f measured_inference=%.6f",
            self._planner_task_latency_seconds,
            jev_memory_latency,
            jev_api_latency,
            jev_latency,
            self._planner_task_latency_seconds + jev_latency,
        )

        total_cost = global_planner_cost + visual_grounder_cost + state_manager_cost + jev_cost
        total_images = global_planner_images + visual_grounder_images + state_manager_images

        # Calculate execution time
        execution_time = time.time() - self.start_time

        # Determine success and failure reason (score is 0 or 1)
        failure_reason = ""
        if is_infeasible:
            # Use termination_reason if provided (contains detailed infeasible explanation)
            failure_reason = termination_reason if termination_reason else "Task marked as infeasible"
        elif termination_reason:
            failure_reason = termination_reason

        self._ensure_action_log_event_defaults()

        execution_log = {
            "statistics": {
                "score": score,
                "total_steps": len(unique_logged_steps),
                "cua_steps": gui_steps,
                "api_steps": api_steps,
                "coding_steps": bash_steps,
                "wait_steps": wait_steps,
                "termination_steps": termination_steps,
                "infeasible_steps": infeasible_steps,
                "image_count": total_images,
                "total_cost": total_cost,
                "prompt_tokens": global_planner_prompt + visual_grounder_prompt + state_manager_prompt + jev_prompt,
                "completion_tokens": global_planner_completion + visual_grounder_completion + state_manager_completion + jev_completion,
                "execution_time": execution_time,
                "latency": {
                    "global_planner_seconds": self._planner_task_latency_seconds,
                    "jev_memory_seconds": jev_memory_latency,
                    "jev_api_seconds": jev_api_latency,
                    "jev_total_seconds": jev_latency,
                    "measured_inference_seconds": self._planner_task_latency_seconds + jev_latency,
                },
                "model_usage": {
                    "global_planner": {
                        "model_name": self.global_planner_model,
                        "cost": global_planner_cost,
                        "prompt_tokens": global_planner_prompt,
                        "completion_tokens": global_planner_completion,
                        "image_count": global_planner_images,
                        "latency_seconds": self._planner_task_latency_seconds,
                    },
                    "visual_grounder": {
                        "model_name": self.visual_grounder_model,
                        "cost": visual_grounder_cost,
                        "prompt_tokens": visual_grounder_prompt,
                        "completion_tokens": visual_grounder_completion,
                        "image_count": visual_grounder_images
                    },
                    "state_manager": {
                        "model_name": self.state_manager_model,
                        "cost": state_manager_cost,
                        "prompt_tokens": state_manager_prompt,
                        "completion_tokens": state_manager_completion,
                        "image_count": state_manager_images
                    },
                    "jev": {
                        "model_name": self._jev_model_name or "decider",
                        "cost": jev_cost,
                        "prompt_tokens": jev_prompt,
                        "completion_tokens": jev_completion,
                        "image_count": 0,
                        "request_count": jev_requests,
                        "latency_seconds": jev_latency,
                        "memory_latency_seconds": jev_memory_latency,
                        "api_latency_seconds": jev_api_latency,
                    }
                }
            },
            "ablation": {
                "wo_global_facts": self.wo_global_facts,
                "wo_jev_memory": self.wo_jev_memory,
                "wo_jev_api": self.wo_jev_api,
                "wo_subtask": self.wo_subtask,
                "outcome_complete_criteria": self.outcome_complete_criteria,
                "jev_api_include_threshold": self._get_jev_api_include_threshold(),
                "l2s_enabled": self._planner_subgoal_enabled(),
                "s2l_enabled": self._s2l_enabled(),
                "persistent_subgoal_enabled": self._planner_subgoal_enabled() and (not self.wo_ps),
                "step_abstraction_enabled": not self.wo_sa,
                "state_assignment_enabled": self._s2l_enabled(),
                "state_routing_enabled": self._state_routing_enabled(),
                "candidate_proposals_enabled": self._candidate_proposals_enabled(),
                "actions_list_enabled": self._actions_list_enabled(),
                "software_api_enabled": self.api_enabled,
                "direct_coordinate_grounding": self.direct_coordinate_grounding,
                "stall_loop_suppression_enabled": self._state_routing_enabled() and (not self.wo_sls),
                "final_verification_enabled": True,
                "subtask_enabled": not self.wo_subtask,
            },
            "completion_criteria": list(self.completion_criteria),
            "completed_completion_criteria": list(self.completed_completion_criteria),
            "task_config": task_config,
            "action_logs": self.action_logs,
            "success": score == 1.0,
            "failure_reason": failure_reason
        }

        with open(os.path.join(self.save_dir, "execution_log.json"), "w") as f:
            json.dump(serialize_json(execution_log), f, indent=2)

        with open(os.path.join(self.save_dir, "result.txt"), "w") as f:
            f.write(str(score))

        self.logger.info("="*80)

        return score

    def _save_error_log(self, task_config: dict, error: Exception) -> Optional[float]:
        """Save an unscored runtime error without fabricating a benchmark result."""
        for stale_name in ("result.txt", "execution_log.json"):
            try:
                os.remove(os.path.join(self.save_dir, stale_name))
            except FileNotFoundError:
                pass
        error_traceback = traceback.format_exc()
        with open(os.path.join(self.save_dir, "err_reason.txt"), "w") as f:
            f.write(f"Fatal error: {str(error)}\n\n{error_traceback}")
        with open(os.path.join(self.save_dir, "error.json"), "w") as f:
            json.dump(
                {
                    "task_id": str(task_config.get("id") or task_config.get("task_id") or ""),
                    "error": str(error),
                    "traceback": error_traceback,
                },
                f,
                indent=2,
            )
        return None
    
    def cleanup(self):
        """Clean up resources."""
        if self.env:
            self.logger.info("Closing environment...")
            self.env.close()
            self.env = None


# ==================== ANDROIDWORLD INTEGRATION ====================

def create_android_world_agent(
    env,
    result_dir: str,
    global_planner_model: str,
    visual_grounder_model: str,
    state_manager_model: str,
    sleep_after_execution: float = 0.5,
):
    """Create LocalLSTC's AndroidWorld agent without a hard Android dependency."""
    from android_world.agents import base_agent
    from android_world.env import adb_utils
    from android_world.env import json_action

    def literal(node):
        try:
            return ast.literal_eval(node)
        except (ValueError, SyntaxError):
            raise ValueError(
                "LocalLSTC action arguments must be Python literals."
            ) from None

    class ControllerAdapter:
        def __init__(self, android_env):
            self._env = android_env

        def get_screenshot(self) -> bytes:
            response = adb_utils.issue_generic_request(
                ["exec-out", "screencap", "-p"], self._env.controller.env
            )
            screenshot = bytes(response.generic.output)
            if not screenshot.startswith(b"\x89PNG\r\n\x1a\n"):
                screenshot = screenshot.replace(b"\r\r\n", b"\r\n")
            if not screenshot.startswith(b"\x89PNG\r\n\x1a\n"):
                raise RuntimeError("ADB screencap did not return a valid PNG.")
            return screenshot

        def run_python_script(self, unused_code):
            return {
                "status": "error",
                "return_code": 1,
                "output": "",
                "error": "bash_execution is disabled on AndroidWorld.",
            }

        execute_python_command = run_python_script

        def start_recording(self):
            logging.warning("Recording is not supported on AndroidWorld.")

        def end_recording(self, unused_path):
            pass

    class EnvAdapter:
        def __init__(self, android_env):
            self._env = android_env
            self.controller = ControllerAdapter(android_env)
            self._cursor = (0, 0)
            self._clear_next_text = False

        def reset(self, task_config=None):
            del task_config
            return {"screenshot": self.controller.get_screenshot()}

        def evaluate(self):
            return 0.0

        def close(self):
            pass

        def step(self, code, delay=0.0):
            if str(code or "").strip() != "FAIL":
                self._execute_code(str(code or "").strip())
            if delay > 0:
                time.sleep(delay)
            return {"screenshot": self.controller.get_screenshot()}, 0.0, False, {}

        def _action(self, action_type, **kwargs):
            self._env.execute_action(
                json_action.JSONAction(action_type=action_type, **kwargs)
            )

        def _point(self, args, kwargs):
            if len(args) >= 2:
                return int(args[0]), int(args[1])
            if "x" in kwargs and "y" in kwargs:
                return int(kwargs["x"]), int(kwargs["y"])
            return self._cursor

        def _execute_code(self, code):
            try:
                tree = ast.parse(code)
            except SyntaxError as exc:
                raise ValueError(f"Invalid pyautogui code: {exc}") from exc
            for statement in tree.body:
                call = statement.value if isinstance(statement, ast.Expr) else None
                if not (
                    isinstance(call, ast.Call)
                    and isinstance(call.func, ast.Attribute)
                    and isinstance(call.func.value, ast.Name)
                    and call.func.value.id == "pyautogui"
                ):
                    raise ValueError("Only direct pyautogui calls are supported.")
                args = [literal(arg) for arg in call.args]
                kwargs = {
                    item.arg: literal(item.value)
                    for item in call.keywords
                    if item.arg is not None
                }
                self._execute_call(call.func.attr, args, kwargs)

        def _execute_call(self, method, args, kwargs):
            if method == "moveTo":
                self._cursor = self._point(args, kwargs)
            elif method in ("click", "doubleClick"):
                x, y = self._point(args, kwargs)
                self._cursor = (x, y)
                double = method == "doubleClick" or int(kwargs.get("clicks", 1)) == 2
                self._action(
                    json_action.DOUBLE_TAP if double else json_action.CLICK,
                    x=x,
                    y=y,
                )
            elif method == "dragTo":
                end_x, end_y = self._point(args, kwargs)
                self._swipe(*self._cursor, end_x, end_y, kwargs)
                self._cursor = (end_x, end_y)
            elif method == "long_press":
                x, y = self._point(args, kwargs)
                self._cursor = (x, y)
                self._action(json_action.LONG_PRESS, x=x, y=y)
            elif method in (
                "swipe", "swipeUp", "swipeDown", "swipeLeft", "swipeRight"
            ):
                points = self._swipe_points(method, args, kwargs)
                self._swipe(*points, kwargs)
                self._cursor = points[2:]
            elif method in ("write", "typewrite"):
                if not args:
                    raise ValueError(f"pyautogui.{method} requires text.")
                if self._clear_next_text:
                    adb_utils.issue_generic_request(
                        ["shell", "input", "keycombination", "113", "29",
                         "&&", "input", "keyevent", "67"],
                        self._env.controller,
                    )
                    time.sleep(0.2)
                adb_utils.type_text(
                    str(args[0]), self._env.controller, timeout_sec=10
                )
                self._clear_next_text = False
            elif method == "press":
                self._press(str(args[0]).lower())
            elif method == "hotkey":
                keys = tuple(str(key).lower() for key in args)
                if keys not in (("ctrl", "a"), ("command", "a")):
                    raise ValueError(f"Unsupported Android hotkey: {keys!r}")
                self._clear_next_text = True
            elif method == "scroll":
                clicks = int(args[0] if args else kwargs.get("clicks", 0))
                self._action(
                    json_action.SCROLL,
                    direction="up" if clicks > 0 else "down",
                )
            else:
                raise ValueError(
                    f"Unsupported pyautogui method on Android: {method}"
                )

        def _swipe_points(self, method, args, kwargs):
            if len(args) >= 4:
                return tuple(int(value) for value in args[:4])
            width, height = self._env.logical_screen_size
            x = int(kwargs.get("x", args[0] if args else width / 2))
            y = int(kwargs.get("y", args[1] if len(args) > 1 else height / 2))
            distance = int(kwargs.get("distance", height * 0.4))
            offsets = {
                "swipeUp": (0, -distance),
                "swipeDown": (0, distance),
                "swipeLeft": (-int(width * 0.4), 0),
                "swipeRight": (int(width * 0.4), 0),
            }
            if method == "swipe":
                raise ValueError("pyautogui.swipe requires four coordinates.")
            dx, dy = offsets[method]
            return x, y, x + dx, y + dy

        def _swipe(self, x1, y1, x2, y2, kwargs):
            duration = max(1, int(float(kwargs.get("duration", 0.5)) * 1000))
            request = adb_utils.generate_swipe_command(
                x1, y1, x2, y2, duration_ms=duration
            )
            adb_utils.issue_generic_request(request, self._env.controller)

        def _press(self, key):
            actions = {
                "enter": json_action.KEYBOARD_ENTER,
                "return": json_action.KEYBOARD_ENTER,
                "esc": json_action.NAVIGATE_BACK,
                "escape": json_action.NAVIGATE_BACK,
                "back": json_action.NAVIGATE_BACK,
                "home": json_action.NAVIGATE_HOME,
            }
            if key in actions:
                self._action(actions[key])
            elif key not in ("backspace", "delete") or not self._clear_next_text:
                raise ValueError(f"Unsupported Android key: {key}")

    class AndroidWorldAgent(base_agent.EnvironmentInteractingAgent):
        def __init__(self):
            super().__init__(env, name="locallstc")
            self._episode = 0
            self._has_run = False
            self._last_save_dir = ""
            self._task_instance_name = ""

        def on_task_started(self, task_instance_name):
            """Receive AndroidWorld's stable task instance identifier."""
            self._task_instance_name = str(task_instance_name)

        def reset(self, go_home=False):
            super().reset(go_home=go_home)
            self.env.hide_automation_ui()
            self._has_run = False

        def step(self, goal):
            if self._has_run:
                return base_agent.AgentInteractionResult(True, {})
            self._has_run = True
            self._episode += 1
            width, height = self.env.logical_screen_size
            task_instance_name = (
                self._task_instance_name
                or f"android_world_episode_{self._episode:05d}"
            )
            save_dir = os.path.join(
                os.path.abspath(os.path.expanduser(result_dir)),
                task_instance_name,
            )
            self._last_save_dir = save_dir
            os.makedirs(save_dir, exist_ok=True)
            budget = self._max_steps
            framework = LocalLSTC(
                env=EnvAdapter(self.env),
                global_planner_model=global_planner_model,
                visual_grounder_model=visual_grounder_model,
                state_manager_model=state_manager_model,
                screen_width=width,
                screen_height=height,
                sleep_after_execution=sleep_after_execution,
                max_steps=budget,
                result_dir=result_dir,
                save_dir=save_dir,
                record=False,
                guest_platform="android",
            )
            try:
                score = framework.execute_task(
                    {
                        "id": task_instance_name,
                        "instruction": goal,
                    },
                )
            finally:
                framework.cleanup()
            return base_agent.AgentInteractionResult(
                True, {"locallstc_score": score, "locallstc_save_dir": save_dir}
            )

        def on_task_evaluated(self, score):
            """Persist AndroidWorld's authoritative evaluator score."""
            if not self._last_save_dir:
                return
            numeric_score = float(score)
            result_path = os.path.join(self._last_save_dir, "result.txt")
            with open(result_path, "w", encoding="utf-8") as result_file:
                result_file.write(str(numeric_score))

            execution_log_path = os.path.join(
                self._last_save_dir, "execution_log.json"
            )
            if not os.path.exists(execution_log_path):
                return
            try:
                with open(
                    execution_log_path, "r", encoding="utf-8"
                ) as execution_log_file:
                    execution_log = json.load(execution_log_file)
                execution_log["success"] = numeric_score > 0.5
                execution_log["android_world_score"] = numeric_score
                execution_log.setdefault("statistics", {})[
                    "score"
                ] = numeric_score
                with open(
                    execution_log_path, "w", encoding="utf-8"
                ) as execution_log_file:
                    json.dump(
                        serialize_json(execution_log),
                        execution_log_file,
                        indent=2,
                    )
            except Exception as exc:
                logging.getLogger("desktopenv").warning(
                    "Failed to persist AndroidWorld score: %s", exc
                )

    return AndroidWorldAgent()
