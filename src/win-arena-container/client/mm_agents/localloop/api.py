#!/usr/bin/env python3
import ast
import json
import os
import re
import subprocess
import tempfile
from pathlib import Path
from typing import Any, Collection, Dict, List, Optional, Tuple

import requests
from pydrive.auth import GoogleAuth
from pydrive.drive import GoogleDrive
from mm_agents.parakeet_asr.request import DEFAULT_URL as DEFAULT_PARAKEET_URL
from mm_agents.parakeet_asr.request import transcribe_audio


DEFAULT_CONTAINER_PARAKEET_URL = DEFAULT_PARAKEET_URL.replace(
    "127.0.0.1", "host.docker.internal"
)
VIDEO_SUFFIXES = {".mkv", ".mov", ".mp4"}
DEFAULT_INLINE_TEXT_CHAR_LIMIT = 1000
DEFAULT_PDF_IMAGE_DPI = 144


class APIRegistry:
    """Lightweight software-level API registry backed by copied domain schemas/handlers."""

    LIBREOFFICE_DOMAINS = {
        "libreoffice_calc",
        "libreoffice_writer",
        "libreoffice_impress",
    }
    LIBREOFFICE_PYTHON = r"C:\Program Files\LibreOffice\program\python.exe"
    LIBREOFFICE_SOFFICE = r"C:\Program Files\LibreOffice\program\soffice.exe"
    LIBREOFFICE_PROFILE_ARG = (
        "-env:UserInstallation=file:///C:/Temp/winarena-libreoffice-profile"
    )

    DOMAIN_ALIASES = {
        "chrome": "google_chrome",
        "google_chrome": "google_chrome",
        "google_drive": "google_drive",
        "googledrive": "google_drive",
        "gdrive": "google_drive",
        "vs_code": "code",
        "vscode": "code",
        "code": "code",
        "libreoffice_calc": "libreoffice_calc",
        "calc": "libreoffice_calc",
        "excel": "libreoffice_calc",
        "libreoffice_writer": "libreoffice_writer",
        "writer": "libreoffice_writer",
        "libreoffice_impress": "libreoffice_impress",
        "impress": "libreoffice_impress",
        "powerpoint": "libreoffice_impress",
        "vlc": "vlc",
        "audio": "audio",
        "asr": "audio",
        "speech": "audio",
        "speech_to_text": "audio",
        "audio_transcription": "audio",
        "pdf": "pdf",
        "pdf_reader": "pdf",
        "pdf_parser": "pdf",
        "document_text_extraction": "pdf",
    }

    HANDLER_CLASS = {
        "google_chrome": "BrowserTools",
        "google_drive": "GoogleDriveTools",
        "code": "CodeTools",
        "libreoffice_calc": "CalcTools",
        "libreoffice_writer": "WriterTools",
        "libreoffice_impress": "ImpressTools",
        "vlc": "VLCTools",
        "audio": "AudioTools",
        "pdf": "PdfTools",
    }

    CHROME_SETUP_URLS = {
        "open_profile_settings": "chrome://settings/people",
        "open_password_settings": "chrome://settings/autofill",
        "open_privacy_settings": "chrome://settings/privacy",
        "open_appearance_settings": "chrome://settings/appearance",
        "open_search_engine_settings": "chrome://settings/search",
        "open_extensions": "chrome://extensions",
        "open_bookmarks": "chrome://bookmarks",
    }

    CHROME_GUI_ACTIONS = {
        "bring_back_last_tab": "pyautogui.hotkey('ctrl', 'shift', 't')",
        "print": "pyautogui.hotkey('ctrl', 'p')",
        "delete_browsing_data": "pyautogui.hotkey('ctrl', 'shift', 'delete')",
        "bookmark_page": "pyautogui.hotkey('ctrl', 'd')",
    }

    def __init__(self, base_dir: Optional[str] = None, *, disabled_domains: Collection[str] = ()):
        self.disabled_domains = frozenset(self.normalize_domain(d) for d in disabled_domains)
        self.base_dir = base_dir or os.path.dirname(__file__)
        self.schema_dir = os.path.join(self.base_dir, "api_schemas")
        self.handler_dir = os.path.join(self.base_dir, "api_handlers")
        self._schema_cache: Dict[str, List[Dict[str, Any]]] = {}
        self._handler_method_cache: Dict[str, set[str]] = {}

    @staticmethod
    def _fixed_text_vm_path(env, filename: str) -> str:
        """Return the fixed artifact path for the active guest platform."""
        platform_name = str(getattr(env, "vm_platform", "") or "").lower()
        if "win" in platform_name:
            return f"C:/Users/Docker/Desktop/{filename}"
        if "android" in platform_name:
            return f"/sdcard/Download/{filename}"
        return f"/home/user/{filename}"

    @staticmethod
    def _fixed_pdf_image_vm_dir(env) -> str:
        """Return the fixed directory used for rendered PDF page images."""
        platform_name = str(getattr(env, "vm_platform", "") or "").lower()
        if "win" in platform_name:
            return "C:/Users/Docker/Desktop/pdf_pages"
        if "android" in platform_name:
            return "/sdcard/Download/pdf_pages"
        return "/home/user/pdf_pages"

    @staticmethod
    def _reset_vm_directory(vm_dir: str, env) -> None:
        """Replace a fixed artifact directory in the guest VM."""
        setup_controller = getattr(env, "setup_controller", None)
        http_server = str(getattr(setup_controller, "http_server", "") or "").rstrip("/")
        if not http_server:
            raise RuntimeError(
                "Environment is missing setup_controller.http_server for VM directory setup"
            )

        platform_name = str(getattr(env, "vm_platform", "") or "").lower()
        if "win" in platform_name:
            escaped_dir = vm_dir.replace("'", "''")
            command = [
                "powershell",
                "-NoProfile",
                "-Command",
                (
                    f"$p='{escaped_dir}'; "
                    "if (Test-Path -LiteralPath $p) { "
                    "Remove-Item -LiteralPath $p -Recurse -Force }; "
                    "New-Item -ItemType Directory -Force -Path $p | Out-Null"
                ),
            ]
        else:
            command = ["sh", "-c", 'rm -rf -- "$1" && mkdir -p -- "$1"', "sh", vm_dir]

        response = requests.post(
            http_server + "/setup/execute",
            json={"command": command, "shell": False},
            timeout=(10, 120),
        )
        response.raise_for_status()
        result = response.json()
        if result.get("returncode", 1) != 0:
            detail = result.get("error") or result.get("output") or "unknown error"
            raise RuntimeError(f"Failed to prepare PDF image directory {vm_dir!r}: {detail}")

    @staticmethod
    def _upload_binary_to_vm(local_path: str, vm_path: str, env, mime_type: str) -> None:
        setup_controller = getattr(env, "setup_controller", None)
        http_server = str(getattr(setup_controller, "http_server", "") or "").rstrip("/")
        if not http_server:
            raise RuntimeError(
                "Environment is missing setup_controller.http_server for artifact upload"
            )
        filename = re.split(r"[/\\]", vm_path)[-1] or os.path.basename(local_path)
        try:
            with open(local_path, "rb") as artifact:
                response = requests.post(
                    http_server + "/setup/upload",
                    data={"file_path": vm_path},
                    files={"file_data": (filename, artifact, mime_type)},
                    timeout=(10, 600),
                )
            response.raise_for_status()
        except (OSError, requests.RequestException) as exc:
            raise RuntimeError(f"Failed to save PDF page image at {vm_path!r}: {exc}") from exc

    @staticmethod
    def _upload_text_to_vm(text: str, vm_path: str, env) -> None:
        setup_controller = getattr(env, "setup_controller", None)
        http_server = str(getattr(setup_controller, "http_server", "") or "").rstrip("/")
        if not http_server:
            raise RuntimeError(
                "Environment is missing setup_controller.http_server for text artifact upload"
            )
        filename = re.split(r"[/\\]", vm_path)[-1] or "extracted-text.txt"
        encoded_text = text.encode("utf-8")
        try:
            response = requests.post(
                http_server + "/setup/upload",
                data={"file_path": vm_path},
                files={"file_data": (filename, encoded_text, "text/plain; charset=utf-8")},
                timeout=(10, 600),
            )
            response.raise_for_status()
        except requests.RequestException as exc:
            raise RuntimeError(
                f"Failed to save extracted text in VM at {vm_path!r}: {exc}"
            ) from exc

    def _build_text_result(
        self,
        text: str,
        env,
        artifact_vm_path: str,
        kind: str,
        metadata: Optional[Dict[str, Any]] = None,
        inline: Optional[bool] = None,
    ) -> Dict[str, Any]:
        metadata = dict(metadata or {})
        char_count = len(text)
        if inline is None:
            inline = char_count <= DEFAULT_INLINE_TEXT_CHAR_LIMIT
        if inline:
            parsed = {"ok": True, "text": text, "char_count": char_count, **metadata}
            return {
                "execution_mode": "vm",
                "payload": {"status": "success", "output": text, "parsed": parsed},
                "observation": text,
                "raw_result": text,
            }

        self._upload_text_to_vm(text, artifact_vm_path, env)
        summary = (
            f"The complete {kind} ({char_count} characters) was saved in the VM at "
            f"{artifact_vm_path}. "
            "Use bash_execution to search this file with a targeted keyword or pattern and "
            "limit the output; do not print the entire file."
        )
        parsed = {
            "ok": True,
            "text_path": artifact_vm_path,
            "char_count": char_count,
            "stored": True,
            **metadata,
        }
        return {
            "execution_mode": "vm",
            "payload": {"status": "success", "output": summary, "parsed": parsed},
            "observation": summary,
            "raw_result": summary,
        }

    def normalize_domain(self, domain: str) -> str:
        key = re.sub(r"[^a-z0-9_]+", "_", str(domain or "").strip().lower())
        key = re.sub(r"_+", "_", key).strip("_")
        return self.DOMAIN_ALIASES.get(key, key)

    def _schema_path(self, domain: str) -> str:
        return os.path.join(self.schema_dir, f"{domain}.json")

    def _handler_path(self, domain: str) -> str:
        return os.path.join(self.handler_dir, f"{domain}.py")

    def has_domain(self, domain: str) -> bool:
        normalized = self.normalize_domain(domain)
        return normalized not in self.disabled_domains and os.path.exists(self._schema_path(normalized))

    def resolve_domains(self, domains: List[str]) -> List[str]:
        resolved: List[str] = []
        seen = set()
        for domain in domains or []:
            normalized = self.normalize_domain(domain)
            if not normalized or normalized in seen or normalized in self.disabled_domains:
                continue
            seen.add(normalized)
            resolved.append(normalized)
        return resolved

    def choose_domain_for_call(
        self,
        domains: List[str],
        class_name: str,
        method_name: str,
    ) -> str:
        normalized_domains = self.resolve_domains(domains)
        full_name = f"{class_name}.{method_name}"
        available = {}
        for domain in normalized_domains:
            if not self.has_domain(domain):
                continue
            tool_names = sorted(
                function.get("name", "")
                for item in self.get_domain_tools(domain)
                for function in [item.get("function", {}) or {}]
                if function.get("name")
            )
            available[domain] = tool_names
            if full_name in tool_names:
                return domain
        if available:
            formatted = "; ".join(
                f"{domain}: {', '.join(names) if names else '<none>'}"
                for domain, names in available.items()
            )
            raise ValueError(
                f"API method `{full_name}` is not declared for candidate domains. Available schema methods: {formatted}"
            )
        raise ValueError(f"No api schema registered for domains={normalized_domains or domains}")

    def get_domain_tools(self, domain: str) -> List[Dict[str, Any]]:
        normalized = self.normalize_domain(domain)
        if not normalized or normalized in self.disabled_domains:
            return []
        if normalized not in self._schema_cache:
            path = self._schema_path(normalized)
            if not os.path.exists(path):
                self._schema_cache[normalized] = []
            else:
                with open(path, "r", encoding="utf-8") as f:
                    self._schema_cache[normalized] = json.load(f)
        return self._schema_cache.get(normalized, [])

    def _schema_has_method(self, domain: str, class_name: str, method_name: str) -> bool:
        full_name = f"{class_name}.{method_name}"
        return any(((item.get("function", {}) or {}).get("name") == full_name) for item in self.get_domain_tools(domain))

    def _get_handler_methods(self, domain: str) -> set[str]:
        normalized = self.normalize_domain(domain)
        if not normalized:
            return set()
        if normalized in self._handler_method_cache:
            return self._handler_method_cache[normalized]
        path = self._handler_path(normalized)
        if not os.path.exists(path):
            self._handler_method_cache[normalized] = set()
            return self._handler_method_cache[normalized]
        tree = ast.parse(Path(path).read_text(encoding="utf-8"), filename=path)
        methods = {
            f"{node.name}.{child.name}"
            for node in tree.body
            if isinstance(node, ast.ClassDef)
            for child in node.body
            if isinstance(child, ast.FunctionDef)
        }
        self._handler_method_cache[normalized] = methods
        return methods

    def _validate_call_against_schema_and_handler(self, domain: str, class_name: str, method_name: str) -> None:
        normalized = self.normalize_domain(domain)
        full_name = f"{class_name}.{method_name}"
        if not self._schema_has_method(normalized, class_name, method_name):
            available = sorted(
                ((item.get("function", {}) or {}).get("name", ""))
                for item in self.get_domain_tools(normalized)
                if ((item.get("function", {}) or {}).get("name"))
            )
            raise ValueError(
                f"API method `{full_name}` is not declared in schema for domain `{normalized}`. "
                f"Available methods: {', '.join(available)}"
            )
        if normalized in {"google_drive", "audio", "pdf"}:
            return
        handler_methods = self._get_handler_methods(normalized)
        if full_name not in handler_methods:
            raise ValueError(
                f"API method `{full_name}` is declared in schema for domain `{normalized}` but missing from handler implementation"
            )

    def render_prompt(self, domains: List[str], single_action_schema: bool = False) -> str:
        sections: List[str] = []
        seen = set()
        for domain in domains:
            normalized = self.normalize_domain(domain)
            if not normalized or normalized in seen:
                continue
            seen.add(normalized)
            tools = self.get_domain_tools(normalized)
            if not tools:
                continue
            lines = [f"## api tools for app `{normalized}`"]
            if single_action_schema:
                lines.append("Use an API call when a software-level API can express the step more directly than GUI or bash.")
                lines.append("Choose one concrete API call for `action`.")
                lines.append("The `action` value must be exactly one Python-style call expression such as `CalcTools.get_workbook_info()` or `CalcTools.set_cell_value(cell='A1', value='Hello')`.")
            else:
                lines.append("Use `tool: \"api\"` when a software-level API can express the step more directly than GUI or bash.")
                lines.append("Choose `api` only for one concrete API call per step.")
                lines.append("For `tool: \"api\"`, `input` must be exactly one Python-style call expression such as `CalcTools.get_workbook_info()` or `CalcTools.set_cell_value(cell='A1', value='Hello')`.")
            lines.append("Use only the method names listed below for this app. Never invent methods, aliases, or shorthand names.")
            lines.append("Use Python literals in arguments: `True`, `False`, and `None` are valid; `true`, `false`, and `null` are not.")
            if single_action_schema:
                lines.append("The API action string must be a call expression, not an argument dictionary or natural-language description.")
            else:
                lines.append("Do not output a JSON object, argument dictionary, or natural-language description inside `input` for api.")
            for item in tools:
                function = item.get("function", {})
                name = function.get("name", "")
                description = function.get("description", "")
                params = function.get("parameters", {}).get("properties", {}) or {}
                required = function.get("parameters", {}).get("required", []) or []
                if params:
                    param_parts = []
                    for param_name, meta in params.items():
                        marker = "required" if param_name in required else "optional"
                        param_parts.append(f"{param_name} ({meta.get('type', 'any')}, {marker})")
                    param_text = ", ".join(param_parts)
                else:
                    param_text = "no arguments"
                example_call = self._format_prompt_example_call(name, params, required)
                example_label = "Example action" if single_action_schema else "Example input"
                lines.append(f"- `{name}`: {description} Parameters: {param_text}. {example_label}: `{example_call}`.")
            sections.append("\n".join(lines))
        return "\n\n".join(section for section in sections if section)

    def _format_prompt_example_call(
        self,
        name: str,
        params: Dict[str, Any],
        required: List[str],
    ) -> str:
        if not params:
            return f"{name}()"

        arg_parts: List[str] = []
        for param_name, meta in params.items():
            if param_name not in required:
                continue
            arg_parts.append(f"{param_name}={self._example_literal_for_type(meta.get('type', 'any'), param_name)}")
        return f"{name}({', '.join(arg_parts)})"

    def _example_literal_for_type(self, param_type: str, param_name: str = "") -> str:
        kind = str(param_type or "any").strip().lower()
        name_hint = str(param_name or "").strip().lower()
        if kind == "string":
            if "query" in name_hint:
                return "\"title = 'example.pdf' and trashed = false\""
            if "sheet" in name_hint:
                return "'Sheet1'"
            if "cell" in name_hint:
                return "'A1'"
            if "range" in name_hint:
                return "'A1:B10'"
            if "column" in name_hint:
                return "'A'"
            if "path" in name_hint:
                return "'/home/user/file.txt'"
            if "color" in name_hint:
                return "'#0000ff'"
            if "name" in name_hint:
                return "'Example'"
            return "'example'"
        if kind == "integer":
            return "1"
        if kind == "number":
            return "1.0"
        if kind == "boolean":
            return "True"
        if kind == "array":
            if "path" in name_hint:
                return "['folder', 'file.txt']"
            if "field" in name_hint:
                return "['Field1']"
            if "order" in name_hint:
                return "['A', 'B']"
            if "value" in name_hint or "data" in name_hint:
                return "['example']"
            return "[]"
        if kind == "object":
            return "{}"
        return "None"

    def invoke(
        self,
        domain: str,
        name: str,
        positional_arguments: Optional[List[Any]],
        arguments: Optional[Dict[str, Any]],
        env,
    ) -> Dict[str, Any]:
        positional_arguments = list(positional_arguments or [])
        arguments = dict(arguments or {})
        normalized = self.normalize_domain(domain)
        if not self.has_domain(normalized):
            raise ValueError(f"No api schema registered for domain={domain}")

        class_name, method_name = self._split_call_name(normalized, name)
        self._validate_call_against_schema_and_handler(normalized, class_name, method_name)
        arguments = self._normalize_call_arguments(
            normalized,
            class_name,
            method_name,
            positional_arguments,
            arguments,
        )
        if normalized == "google_chrome":
            return self._invoke_chrome(method_name, arguments)
        if normalized == "google_drive":
            return self._invoke_google_drive(method_name, arguments, env)
        if normalized == "audio":
            return self._invoke_audio(method_name, arguments, env)
        if normalized == "pdf":
            return self._invoke_pdf(method_name, arguments, env)
        return self._invoke_via_vm(normalized, class_name, method_name, arguments, env)

    def _split_call_name(self, normalized_domain: str, name: str) -> tuple[str, str]:
        raw_name = str(name or "").strip()
        if not raw_name:
            raise ValueError("api call name cannot be empty")
        if "." in raw_name:
            class_name, method_name = raw_name.split(".", 1)
            return class_name, method_name
        class_name = self.HANDLER_CLASS.get(normalized_domain)
        if not class_name:
            raise ValueError(f"Cannot infer handler class for domain={normalized_domain}")
        return class_name, raw_name

    def _invoke_chrome(self, method_name: str, arguments: Dict[str, Any]) -> Dict[str, Any]:
        if arguments:
            raise ValueError(f"Chrome api tool `{method_name}` does not accept arguments")
        if method_name in self.CHROME_SETUP_URLS:
            url = self.CHROME_SETUP_URLS[method_name]
            return {
                "execution_mode": "setup",
                "payload": [{"type": "chrome_open_tabs", "parameters": {"urls_to_open": [url]}}],
                "observation": f"Opened Chrome page {url}.",
                "raw_result": {"action_type": "OPEN_CHROME_TAB", "parameters": {"urls_to_open": [url]}},
            }
        if method_name in self.CHROME_GUI_ACTIONS:
            code = self.CHROME_GUI_ACTIONS[method_name]
            return {
                "execution_mode": "gui",
                "payload": code,
                "observation": f"Executed Chrome shortcut `{method_name}`.",
                "raw_result": code,
            }
        raise ValueError(f"Unsupported Chrome api tool: {method_name}")

    def _invoke_google_drive(self, method_name: str, arguments: Dict[str, Any], env) -> Dict[str, Any]:
        setup_controller = getattr(env, "setup_controller", None)
        if setup_controller is None:
            raise RuntimeError("Environment is missing setup_controller for google_drive api")

        materialize_settings = getattr(setup_controller, "_materialize_settings_with_absolute_paths", None)
        resolve_settings = (
            getattr(setup_controller, "_resolve_osworld_path", None)
            or getattr(setup_controller, "_resolve_project_path", None)
        )
        if callable(materialize_settings):
            settings_file = materialize_settings(
                "evaluation_examples/settings/googledrive/settings.yml",
                ["client_config_file", "save_credentials_file"],
            )
        elif callable(resolve_settings):
            settings_file = resolve_settings("evaluation_examples/settings/googledrive/settings.yml")
        else:
            raise RuntimeError("Setup controller is missing Google Drive settings resolution helpers")
        gauth = GoogleAuth(settings_file=settings_file)
        drive = GoogleDrive(gauth)

        def mkdir_in_googledrive(paths: Any) -> str:
            if paths is None:
                return "root"
            if isinstance(paths, str):
                normalized_paths = [part for part in paths.split("/") if part]
            else:
                normalized_paths = [str(part).strip() for part in list(paths or []) if str(part).strip()]
            parent_id = "root"
            for part in normalized_paths:
                query = (
                    f'"{parent_id}" in parents and title = "{part}" and '
                    "mimeType = 'application/vnd.google-apps.folder' and trashed = false"
                )
                folders = drive.ListFile({"q": query}).GetList()
                if folders:
                    parent_id = folders[0]["id"]
                    continue
                parents = {} if parent_id == "root" else {"parents": [{"id": parent_id}]}
                folder = drive.CreateFile(
                    {"title": part, "mimeType": "application/vnd.google-apps.folder", **parents}
                )
                folder.Upload()
                parent_id = folder["id"]
            return parent_id

        def split_remote_path(value: Any, field_name: str) -> List[str]:
            if isinstance(value, str):
                parts = [part for part in value.split("/") if part]
            elif isinstance(value, list):
                parts = [str(part).strip() for part in value if str(part).strip()]
            else:
                raise ValueError(f"{field_name} must be a string or list of path components")
            if not parts:
                raise ValueError(f"{field_name} cannot be empty")
            return parts

        def build_result(message: str, result: Any) -> Dict[str, Any]:
            return {
                "execution_mode": "vm",
                "payload": {
                    "status": "success",
                    "output": message,
                    "parsed": {"ok": True, "result": result},
                },
                "observation": message,
                "raw_result": result,
            }

        if method_name == "mkdirs":
            path_parts = split_remote_path(arguments.get("path"), "path")
            folder_id = mkdir_in_googledrive(path_parts)
            return build_result(
                f"Created or found Google Drive folder {'/'.join(path_parts)} (id={folder_id}).",
                {"folder_id": folder_id, "path": path_parts},
            )

        if method_name == "delete":
            query = str(arguments.get("query", "") or "").strip()
            trash = bool(arguments.get("trash", False))
            if not query:
                raise ValueError("Google Drive delete requires a non-empty query")
            deleted_files = []
            deleted_folders = []
            file_query = f"( {query} ) and mimeType != 'application/vnd.google-apps.folder'"
            folder_query = f"( {query} ) and mimeType = 'application/vnd.google-apps.folder'"
            for file_obj in drive.ListFile({"q": file_query}).GetList():
                title = file_obj.get("title", "")
                if trash:
                    file_obj.Trash()
                else:
                    file_obj.Delete()
                deleted_files.append(title)
            for folder_obj in drive.ListFile({"q": folder_query}).GetList():
                title = folder_obj.get("title", "")
                if trash:
                    folder_obj.Trash()
                else:
                    folder_obj.Delete()
                deleted_folders.append(title)
            return build_result(
                f"Deleted {len(deleted_files)} files and {len(deleted_folders)} folders from Google Drive.",
                {
                    "deleted_files": deleted_files,
                    "deleted_folders": deleted_folders,
                    "trash": trash,
                },
            )

        if method_name == "list_files":
            query = str(arguments.get("query", "") or "").strip()
            include_trashed = bool(arguments.get("include_trashed", False))
            limit = max(1, int(arguments.get("limit", 20) or 20))
            list_query = query
            if not include_trashed:
                list_query = f"( {list_query} ) and trashed = false" if list_query else "trashed = false"
            files = drive.ListFile({"q": list_query}).GetList()
            items = [
                {
                    "id": file_obj.get("id"),
                    "title": file_obj.get("title"),
                    "mimeType": file_obj.get("mimeType"),
                    "parents": [parent.get("id") for parent in file_obj.get("parents", [])],
                }
                for file_obj in files[:limit]
            ]
            return build_result(
                f"Listed {len(items)} Google Drive entries.",
                {"items": items, "query": list_query},
            )

        if method_name == "upload_file":
            vm_path = str(arguments.get("vm_path", "") or "").strip()
            remote_path_parts = split_remote_path(arguments.get("remote_path"), "remote_path")
            overwrite = bool(arguments.get("overwrite", True))
            if not vm_path:
                raise ValueError("Google Drive upload_file requires vm_path")

            response = requests.post(
                setup_controller.http_server + "/file",
                data={"file_path": vm_path},
                timeout=(10, 600),
            )
            if response.status_code != 200:
                try:
                    response_detail = response.json()
                except ValueError:
                    response_detail = response.text[:500]
                raise RuntimeError(
                    "Failed to fetch VM file for Google Drive upload: "
                    f"vm_path={vm_path!r}, status={response.status_code}, "
                    f"response={response_detail!r}"
                )

            suffix = os.path.splitext(remote_path_parts[-1])[1]
            with tempfile.NamedTemporaryFile(suffix=suffix, delete=False) as tmp_file:
                tmp_file.write(response.content)
                tmp_local_path = tmp_file.name

            try:
                parent_id = mkdir_in_googledrive(remote_path_parts[:-1])
                filename = remote_path_parts[-1]
                if overwrite:
                    existing_query = (
                        f'"{parent_id}" in parents and title = "{filename}" and trashed = false and '
                        "mimeType != 'application/vnd.google-apps.folder'"
                    )
                    for existing in drive.ListFile({"q": existing_query}).GetList():
                        existing.Delete()

                parents = {} if parent_id == "root" else {"parents": [{"id": parent_id}]}
                file_obj = drive.CreateFile({"title": filename, **parents})
                file_obj.SetContentFile(tmp_local_path)
                file_obj.Upload()
                return build_result(
                    f"Uploaded VM file {vm_path} to Google Drive path {'/'.join(remote_path_parts)}.",
                    {
                        "id": file_obj.get("id"),
                        "title": filename,
                        "remote_path": remote_path_parts,
                        "source_vm_path": vm_path,
                    },
                )
            finally:
                try:
                    os.remove(tmp_local_path)
                except OSError:
                    pass

        if method_name == "download_file":
            query = str(arguments.get("query", "") or "").strip()
            vm_path = str(arguments.get("vm_path", "") or "").strip()
            export_mime_type = str(arguments.get("export_mime_type", "") or "").strip()
            if not query:
                raise ValueError("Google Drive download_file requires a non-empty query")
            if not vm_path:
                raise ValueError("Google Drive download_file requires vm_path")

            files = drive.ListFile({"q": query}).GetList()
            if not files:
                raise RuntimeError(f"No Google Drive file matched query: {query}")
            file_obj = files[0]
            filename = file_obj.get("title", "downloaded_file")
            suffix = os.path.splitext(filename)[1]
            with tempfile.NamedTemporaryFile(suffix=suffix, delete=False) as tmp_file:
                tmp_local_path = tmp_file.name

            try:
                if export_mime_type:
                    file_obj.GetContentFile(tmp_local_path, mimetype=export_mime_type)
                else:
                    file_obj.GetContentFile(tmp_local_path)
                setup_controller._upload_file_setup([{"local_path": tmp_local_path, "path": vm_path}])
                return build_result(
                    f"Downloaded Google Drive file {filename} to VM path {vm_path}.",
                    {
                        "id": file_obj.get("id"),
                        "title": filename,
                        "mimeType": file_obj.get("mimeType"),
                        "vm_path": vm_path,
                    },
                )
            finally:
                try:
                    os.remove(tmp_local_path)
                except OSError:
                    pass

        raise ValueError(f"Unsupported Google Drive api tool: {method_name}")

    @staticmethod
    def _extract_audio_to_wav(input_path: str, output_path: str, source_label: str) -> None:
        try:
            completed = subprocess.run(
                [
                    "ffmpeg",
                    "-hide_banner",
                    "-loglevel",
                    "error",
                    "-y",
                    "-i",
                    input_path,
                    "-vn",
                    "-ac",
                    "1",
                    "-ar",
                    "16000",
                    output_path,
                ],
                check=False,
                capture_output=True,
                text=True,
                timeout=600,
            )
        except FileNotFoundError as exc:
            raise RuntimeError(
                "Cannot transcribe video because ffmpeg is not installed in the agent container"
            ) from exc
        except subprocess.TimeoutExpired as exc:
            raise RuntimeError(f"FFmpeg timed out while extracting audio from {source_label}") from exc
        if completed.returncode != 0:
            detail = (completed.stderr or completed.stdout or "unknown error").strip()
            raise RuntimeError(
                f"FFmpeg failed to extract audio from {source_label}: {detail[:1000]}"
            )
        if not os.path.getsize(output_path):
            raise RuntimeError(f"FFmpeg produced an empty audio stream for {source_label}")

    def _transcribe_local_audio(
        self,
        audio_path: str,
        env,
        artifact_vm_path: str,
    ) -> Dict[str, Any]:
        asr_url = os.environ.get("PARAKEET_ASR_URL", DEFAULT_CONTAINER_PARAKEET_URL)
        asr_timeout = float(os.environ.get("PARAKEET_ASR_TIMEOUT", "300"))
        result = transcribe_audio(
            audio_path,
            url=asr_url,
            timestamps=False,
            timeout=asr_timeout,
        )
        transcript = str(result.get("text", "") or "").strip()
        if not transcript:
            raise RuntimeError(f"Parakeet returned no transcript text: {result!r}")
        return self._build_text_result(
            transcript,
            env,
            artifact_vm_path,
            kind="audio transcript",
        )

    @staticmethod
    def _get_open_browser_page_url(env) -> str:
        setup_controller = getattr(env, "setup_controller", None)
        vm_ip = str(getattr(setup_controller, "vm_ip", "") or "").strip()
        if not vm_ip:
            raise RuntimeError(
                "Cannot discover the opened web video because setup_controller.vm_ip is unavailable"
            )
        try:
            response = requests.get(f"http://{vm_ip}:9222/json", timeout=(5, 15))
            response.raise_for_status()
            targets = response.json()
        except (requests.RequestException, ValueError) as exc:
            raise RuntimeError(f"Failed to inspect opened Chrome pages through CDP: {exc}") from exc

        page_urls = [
            str(target.get("url", "") or "").strip()
            for target in targets
            if target.get("type") == "page"
            and str(target.get("url", "") or "").startswith(("http://", "https://"))
        ]
        if not page_urls:
            raise RuntimeError("No open HTTP(S) page was found in Chrome for web-video transcription")
        return page_urls[0]

    @staticmethod
    def _download_web_video_audio(source_url: str, output_dir: str) -> str:
        if not re.match(r"^https?://", source_url, flags=re.IGNORECASE):
            raise ValueError(
                "AudioTools.transcribe_web_video page_url must use http:// or https://"
            )
        output_template = os.path.join(output_dir, "web-video.%(ext)s")
        timeout = float(os.environ.get("WEB_VIDEO_DOWNLOAD_TIMEOUT", "600"))
        try:
            completed = subprocess.run(
                [
                    "yt-dlp",
                    "--no-playlist",
                    "--playlist-items",
                    "1",
                    "--no-progress",
                    "--no-warnings",
                    "--format",
                    "bestaudio/best",
                    "--output",
                    output_template,
                    source_url,
                ],
                check=False,
                capture_output=True,
                text=True,
                timeout=timeout,
            )
        except FileNotFoundError as exc:
            raise RuntimeError(
                "Cannot transcribe an embedded web video because yt-dlp is not installed "
                "in the agent container"
            ) from exc
        except subprocess.TimeoutExpired as exc:
            raise RuntimeError(
                f"yt-dlp timed out while downloading media from {source_url!r}"
            ) from exc
        if completed.returncode != 0:
            detail = (completed.stderr or completed.stdout or "unknown error").strip()
            raise RuntimeError(
                f"yt-dlp failed to download media from {source_url!r}: {detail[-1500:]}"
            )

        candidates = [
            path
            for path in Path(output_dir).iterdir()
            if path.is_file() and not path.name.endswith((".part", ".ytdl"))
        ]
        if not candidates:
            raise RuntimeError(f"yt-dlp produced no media file for {source_url!r}")
        return str(max(candidates, key=lambda path: path.stat().st_size))

    def _invoke_audio(self, method_name: str, arguments: Dict[str, Any], env) -> Dict[str, Any]:
        if method_name not in {"transcribe", "transcribe_web_video"}:
            raise ValueError(f"Unsupported audio api tool: {method_name}")

        if method_name == "transcribe_web_video":
            page_url = str(arguments.get("page_url", "") or "").strip()
            source_url = page_url or self._get_open_browser_page_url(env)
            with tempfile.TemporaryDirectory(prefix="localloop-web-video-") as temp_dir:
                media_path = self._download_web_video_audio(source_url, temp_dir)
                wav_path = os.path.join(temp_dir, "audio-16khz-mono.wav")
                self._extract_audio_to_wav(media_path, wav_path, repr(source_url))
                return self._transcribe_local_audio(
                    wav_path,
                    env,
                    self._fixed_text_vm_path(env, "audio.txt"),
                )

        vm_path = str(arguments.get("vm_path", "") or "").strip()
        if not vm_path:
            raise ValueError("AudioTools.transcribe requires a non-empty vm_path")
        setup_controller = getattr(env, "setup_controller", None)
        http_server = str(getattr(setup_controller, "http_server", "") or "").rstrip("/")
        if not http_server:
            raise RuntimeError("Environment is missing setup_controller.http_server for VM file download")

        response = requests.post(
            http_server + "/file",
            data={"file_path": vm_path},
            timeout=(10, 600),
        )
        if response.status_code != 200:
            try:
                response_detail = response.json()
            except ValueError:
                response_detail = response.text[:500]
            raise RuntimeError(
                "Failed to fetch VM audio file: "
                f"vm_path={vm_path!r}, status={response.status_code}, response={response_detail!r}"
            )

        suffix = os.path.splitext(vm_path)[1].lower() or ".mp3"
        with tempfile.NamedTemporaryFile(suffix=suffix, delete=False) as tmp_file:
            tmp_file.write(response.content)
            tmp_local_path = tmp_file.name

        extracted_audio_path: Optional[str] = None
        try:
            asr_input_path = tmp_local_path
            if suffix in VIDEO_SUFFIXES:
                with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as wav_file:
                    extracted_audio_path = wav_file.name
                self._extract_audio_to_wav(
                    tmp_local_path,
                    extracted_audio_path,
                    repr(vm_path),
                )
                asr_input_path = extracted_audio_path
            return self._transcribe_local_audio(
                asr_input_path,
                env,
                self._fixed_text_vm_path(env, "audio.txt"),
            )
        finally:
            for temp_path in (extracted_audio_path, tmp_local_path):
                if temp_path:
                    try:
                        os.remove(temp_path)
                    except OSError:
                        pass

    @staticmethod
    def _extract_local_pdf_text(pdf_path: str) -> Tuple[str, int]:
        from pypdf import PdfReader

        try:
            reader = PdfReader(pdf_path)
        except Exception as exc:
            raise RuntimeError(f"Failed to open PDF: {exc}") from exc

        if reader.is_encrypted:
            try:
                decrypted = reader.decrypt("")
            except Exception as exc:
                raise RuntimeError("Cannot extract text from password-protected PDF") from exc
            if not decrypted:
                raise RuntimeError("Cannot extract text from password-protected PDF")

        page_texts: List[str] = []
        try:
            for page_number, page in enumerate(reader.pages, start=1):
                page_text = str(page.extract_text() or "").strip()
                page_texts.append(f"===== PDF PAGE {page_number} =====\n{page_text}")
        except Exception as exc:
            raise RuntimeError(f"Failed while extracting PDF text: {exc}") from exc

        if not any(page_text.partition("\n")[2].strip() for page_text in page_texts):
            raise RuntimeError(
                "The PDF contains no extractable text layer; OCR is not available in PdfTools.extract_text"
            )
        text = "\n\n".join(page_texts).strip()
        return text, len(reader.pages)

    def _render_pdf_page_to_vm(
        self,
        pdf_path: str,
        page_number: int,
        env,
        dpi: int = DEFAULT_PDF_IMAGE_DPI,
    ) -> Tuple[str, int, bytes]:
        """Render one PDF page, save it in the VM, and return its PNG bytes."""
        import fitz

        vm_dir = self._fixed_pdf_image_vm_dir(env)
        self._reset_vm_directory(vm_dir, env)

        try:
            document = fitz.open(pdf_path)
        except Exception as exc:
            raise RuntimeError(f"Failed to open PDF for page rendering: {exc}") from exc

        try:
            if document.needs_pass and not document.authenticate(""):
                raise RuntimeError("Cannot render password-protected PDF")
            page_count = document.page_count
            if page_number < 1 or page_number > page_count:
                raise ValueError(
                    f"PDF page_number must be between 1 and {page_count}; got {page_number}"
                )
            page = document.load_page(page_number - 1)
            scale = dpi / 72.0
            matrix = fitz.Matrix(scale, scale)
            with tempfile.TemporaryDirectory(prefix="localloop-pdf-pages-") as image_dir:
                filename = f"page_{page_number:04d}.png"
                local_path = os.path.join(image_dir, filename)
                pixmap = page.get_pixmap(
                    matrix=matrix,
                    alpha=False,
                )
                pixmap.save(local_path)
                with open(local_path, "rb") as image_file:
                    image_bytes = image_file.read()
                vm_path = f"{vm_dir}/{filename}"
                self._upload_binary_to_vm(
                    local_path,
                    vm_path,
                    env,
                    "image/png",
                )
        except RuntimeError:
            raise
        except Exception as exc:
            raise RuntimeError(f"Failed while rendering PDF pages: {exc}") from exc
        finally:
            document.close()

        return vm_path, page_count, image_bytes

    def _invoke_pdf(self, method_name: str, arguments: Dict[str, Any], env) -> Dict[str, Any]:
        if method_name not in {"extract_text", "render_page"}:
            raise ValueError(f"Unsupported PDF api tool: {method_name}")

        vm_path = str(arguments.get("vm_path", "") or "").strip()
        if not vm_path:
            raise ValueError("PdfTools.extract_text requires a non-empty vm_path")
        if Path(vm_path).suffix.lower() != ".pdf":
            raise ValueError("PdfTools.extract_text requires a .pdf file")

        page_number = None
        image_dpi = DEFAULT_PDF_IMAGE_DPI
        if method_name == "render_page":
            page_number = int(arguments.get("page_number", 0))
            if page_number < 1:
                raise ValueError("PdfTools.render_page requires page_number >= 1")
            image_dpi = int(arguments.get("image_dpi", DEFAULT_PDF_IMAGE_DPI))
            if image_dpi < 72 or image_dpi > 300:
                raise ValueError("PdfTools.render_page image_dpi must be between 72 and 300")

        setup_controller = getattr(env, "setup_controller", None)
        http_server = str(getattr(setup_controller, "http_server", "") or "").rstrip("/")
        if not http_server:
            raise RuntimeError("Environment is missing setup_controller.http_server for VM file download")

        response = requests.post(
            http_server + "/file",
            data={"file_path": vm_path},
            timeout=(10, 600),
        )
        if response.status_code != 200:
            try:
                response_detail = response.json()
            except ValueError:
                response_detail = response.text[:500]
            raise RuntimeError(
                "Failed to fetch VM PDF file: "
                f"vm_path={vm_path!r}, status={response.status_code}, response={response_detail!r}"
            )

        with tempfile.NamedTemporaryFile(suffix=".pdf", delete=False) as tmp_file:
            tmp_file.write(response.content)
            tmp_local_path = tmp_file.name

        try:
            if method_name == "render_page":
                image_path, page_count, image_bytes = self._render_pdf_page_to_vm(
                    tmp_local_path,
                    page_number,
                    env,
                    dpi=image_dpi,
                )
            else:
                text, page_count = self._extract_local_pdf_text(tmp_local_path)
        finally:
            try:
                os.remove(tmp_local_path)
            except OSError:
                pass

        if method_name == "render_page":
            message = (
                f"Rendered PDF page {page_number} of {page_count} at {image_dpi} DPI to "
                f"{image_path} and returned the image directly for visual verification."
            )
            parsed = {
                "ok": True,
                "image_path": image_path,
                "page_number": page_number,
                "page_count": page_count,
                "image_dpi": image_dpi,
            }
            return {
                "execution_mode": "vm",
                "model_image": image_bytes,
                "model_image_mime_type": "image/png",
                "payload": {"status": "success", "output": message, "parsed": parsed},
                "observation": message,
                "raw_result": message,
            }

        return self._build_text_result(
            text,
            env,
            self._fixed_text_vm_path(env, "pdf.txt"),
            kind="PDF text",
            metadata={"page_count": page_count},
        )

    def _invoke_via_vm(
        self,
        normalized_domain: str,
        class_name: str,
        method_name: str,
        arguments: Dict[str, Any],
        env,
    ) -> Dict[str, Any]:
        handler_path = self._handler_path(normalized_domain)
        if not os.path.exists(handler_path):
            raise ValueError(f"Missing api handler source for domain={normalized_domain}")

        with open(handler_path, "r", encoding="utf-8") as f:
            handler_source = self._strip_main_block(f.read())

        call_payload = {
            "class_name": class_name,
            "method_name": method_name,
            "arguments": arguments,
            "domain": normalized_domain,
        }
        wrapper = (
            "import json\n"
            "import os\n"
            "import shutil\n"
            "import socket\n"
            "import subprocess\n"
            "import time\n"
            "import traceback\n\n"
            f"_CALL = json.loads({json.dumps(json.dumps(call_payload))})\n"
            f"_HANDLER_SOURCE = {json.dumps(handler_source)}\n"
            "_class_name = _CALL['class_name']\n"
            "_method_name = _CALL['method_name']\n"
            "_arguments = _CALL.get('arguments', {}) or {}\n"
            "_domain = _CALL.get('domain', '')\n"
            "\n"
            "def _wait_for_port(host, port, timeout=10.0):\n"
            "    deadline = time.time() + max(0.5, float(timeout))\n"
            "    while time.time() < deadline:\n"
            "        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)\n"
            "        sock.settimeout(0.5)\n"
            "        try:\n"
            "            sock.connect((host, port))\n"
            "            return True\n"
            "        except Exception:\n"
            "            time.sleep(0.3)\n"
            "        finally:\n"
            "            try:\n"
            "                sock.close()\n"
            "            except Exception:\n"
            "                pass\n"
            "    return False\n"
            "\n"
            "def _ensure_libreoffice_listener():\n"
            "    if _wait_for_port('127.0.0.1', 2002, timeout=1.0):\n"
            "        return\n"
            "    if os.name == 'nt':\n"
            f"        _candidates = [{self.LIBREOFFICE_SOFFICE!r}]\n"
            "        for _env_name in ('PROGRAMFILES', 'PROGRAMFILES(X86)'):\n"
            "            _base = os.environ.get(_env_name)\n"
            "            if _base:\n"
            "                _candidates.append(os.path.join(_base, 'LibreOffice', 'program', 'soffice.exe'))\n"
            "        _soffice = next((_path for _path in _candidates if os.path.isfile(_path)), None)\n"
            "        _profile_args = ["
            f"{self.LIBREOFFICE_PROFILE_ARG!r}]\n"
            "    else:\n"
            "        _soffice = shutil.which('soffice') or shutil.which('libreoffice')\n"
            "        _profile_args = []\n"
            "    if not _soffice:\n"
            "        raise FileNotFoundError(\n"
            "            'LibreOffice executable was not found in the guest environment'\n"
            "        )\n"
            "    _command = [\n"
            "        _soffice, '--norestore', '--nolockcheck', '--nofirststartwizard',\n"
            "        *_profile_args,\n"
            "        '--accept=socket,host=localhost,port=2002;urp;StarOffice.Service',\n"
            "    ]\n"
            "    subprocess.Popen(\n"
            "        _command,\n"
            "        stdout=subprocess.DEVNULL,\n"
            "        stderr=subprocess.DEVNULL,\n"
            "    )\n"
            "    if not _wait_for_port('127.0.0.1', 2002, timeout=12.0):\n"
            "        raise RuntimeError('LibreOffice UNO listener on localhost:2002 is not available')\n"
            "\n"
            "def _component_matches_domain(_component, _domain):\n"
            "    if _component is None:\n"
            "        return False\n"
            "    _services = {\n"
            "        'libreoffice_calc': 'com.sun.star.sheet.SpreadsheetDocument',\n"
            "        'libreoffice_writer': 'com.sun.star.text.TextDocument',\n"
            "        'libreoffice_impress': 'com.sun.star.presentation.PresentationDocument',\n"
            "    }\n"
            "    _service = _services.get(_domain)\n"
            "    if not _service:\n"
            "        return True\n"
            "    try:\n"
            "        return bool(_component.supportsService(_service))\n"
            "    except Exception:\n"
            "        return False\n"
            "\n"
            "def _find_domain_component(_desktop, _domain):\n"
            "    try:\n"
            "        _current = _desktop.getCurrentComponent()\n"
            "        if _component_matches_domain(_current, _domain):\n"
            "            return _current\n"
            "    except Exception:\n"
            "        pass\n"
            "    try:\n"
            "        _components = _desktop.getComponents().createEnumeration()\n"
            "        while _components.hasMoreElements():\n"
            "            _candidate = _components.nextElement()\n"
            "            if _component_matches_domain(_candidate, _domain):\n"
            "                return _candidate\n"
            "    except Exception:\n"
            "        pass\n"
            "    return None\n"
            "\n"
            "def _wait_for_current_component(_desktop, _domain, timeout=12.0):\n"
            "    deadline = time.time() + max(0.5, float(timeout))\n"
            "    while time.time() < deadline:\n"
            "        _component = _find_domain_component(_desktop, _domain)\n"
            "        if _component is not None:\n"
            "            return _component\n"
            "        time.sleep(0.3)\n"
            "    return None\n"
            "\n"
            "def _wait_for_controller(_doc, timeout=6.0):\n"
            "    deadline = time.time() + max(0.5, float(timeout))\n"
            "    last_controller = None\n"
            "    while time.time() < deadline:\n"
            "        try:\n"
            "            last_controller = _doc.getCurrentController()\n"
            "            if last_controller is not None:\n"
            "                return last_controller\n"
            "        except Exception:\n"
            "            pass\n"
            "        time.sleep(0.2)\n"
            "    return last_controller\n"
            "\n"
            "def _refresh_libreoffice_class_state(_cls, _domain):\n"
            "    _doc = _wait_for_current_component(_cls.desktop, _domain)\n"
            "    if _doc is None:\n"
            "        raise RuntimeError(f'LibreOffice document is not ready for {_domain}')\n"
            "    _cls.doc = _doc\n"
            "    _controller = _wait_for_controller(_doc)\n"
            "    if _controller is None:\n"
            "        raise RuntimeError(f'LibreOffice controller is not ready for {_domain}')\n"
            "    if _domain == 'libreoffice_calc':\n"
            "        _sheet = getattr(_controller, 'ActiveSheet', None)\n"
            "        if _sheet is None:\n"
            "            try:\n"
            "                _sheet = _controller.getActiveSheet()\n"
            "            except Exception:\n"
            "                _sheet = None\n"
            "        if _sheet is None:\n"
            "            raise RuntimeError('LibreOffice Calc active sheet is not ready')\n"
            "        _cls.sheet = _sheet\n"
            "    elif _domain == 'libreoffice_writer':\n"
            "        _text = getattr(_doc, 'Text', None)\n"
            "        if _text is None:\n"
            "            raise RuntimeError('LibreOffice Writer text model is not ready')\n"
            "        _cls.text = _text\n"
            "        _cls.cursor = _text.createTextCursor()\n"
            "\n"
            "try:\n"
            "    if _domain in {'libreoffice_calc', 'libreoffice_writer', 'libreoffice_impress'}:\n"
            "        _ensure_libreoffice_listener()\n"
            "    exec(_HANDLER_SOURCE, globals(), globals())\n"
            "    _cls = globals()[_class_name]\n"
            "    if _domain in {'libreoffice_calc', 'libreoffice_writer', 'libreoffice_impress'}:\n"
            "        _refresh_libreoffice_class_state(_cls, _domain)\n"
            "    _func = getattr(_cls, _method_name)\n"
            "    _result = _func(**_arguments)\n"
            "    print(json.dumps({'ok': True, 'result': _result}, ensure_ascii=False, default=str))\n"
            "except Exception as exc:\n"
            "    print(json.dumps({'ok': False, 'error': str(exc), 'traceback': traceback.format_exc()}, ensure_ascii=False, default=str))\n"
        )

        guest_platform = str(getattr(env, "vm_platform", "") or "").strip().lower()
        use_windows_libreoffice_python = (
            normalized_domain in self.LIBREOFFICE_DOMAINS
            and guest_platform.startswith("win")
        )
        if use_windows_libreoffice_python:
            output = env.controller.run_python_script(
                wrapper,
                python_executable=self.LIBREOFFICE_PYTHON,
            ) or {}
        else:
            output = env.controller.run_python_script(wrapper) or {}
        status = str(output.get("status", "") or "")
        raw_stdout = str(output.get("output", "") or output.get("message", "") or "").strip()
        if status == "error" and output.get("error"):
            raise RuntimeError(str(output.get("error")))
        parsed = self._parse_last_json_line(raw_stdout)
        if not parsed.get("ok"):
            error_text = parsed.get("error") or raw_stdout or "api VM execution failed"
            raise RuntimeError(error_text)
        return {
            "execution_mode": "vm",
            "payload": {
                "status": status or "success",
                "output": raw_stdout,
                "parsed": parsed,
            },
            "observation": f"{class_name}.{method_name} executed in VM.",
            "raw_result": parsed.get("result"),
        }

    def _normalize_call_arguments(
        self,
        normalized_domain: str,
        class_name: str,
        method_name: str,
        positional_arguments: List[Any],
        keyword_arguments: Dict[str, Any],
    ) -> Dict[str, Any]:
        if not positional_arguments:
            return keyword_arguments

        param_order, required_params = self._get_parameter_order(normalized_domain, class_name, method_name)
        if not param_order:
            raise ValueError(
                f"api input uses positional arguments for {class_name}.{method_name}, "
                "but no parameter schema is available to map them"
            )
        if len(positional_arguments) > len(param_order):
            raise ValueError(
                f"api input provides too many positional arguments for {class_name}.{method_name}: "
                f"got {len(positional_arguments)}, expected at most {len(param_order)}"
            )

        normalized_arguments = dict(keyword_arguments)
        for index, value in enumerate(positional_arguments):
            param_name = param_order[index]
            if param_name in normalized_arguments:
                raise ValueError(
                    f"api input assigns argument `{param_name}` both positionally and by keyword"
                )
            normalized_arguments[param_name] = value

        missing_required = [name for name in required_params if name not in normalized_arguments]
        if missing_required:
            raise ValueError(
                f"api input is missing required arguments for {class_name}.{method_name}: "
                + ", ".join(missing_required)
            )
        return normalized_arguments

    def _get_parameter_order(
        self,
        normalized_domain: str,
        class_name: str,
        method_name: str,
    ) -> Tuple[List[str], List[str]]:
        full_name = f"{class_name}.{method_name}"
        for item in self.get_domain_tools(normalized_domain):
            function = item.get("function", {}) or {}
            if function.get("name") != full_name:
                continue
            parameters = function.get("parameters", {}) or {}
            properties = parameters.get("properties", {}) or {}
            required = parameters.get("required", []) or []
            return list(properties.keys()), list(required)
        return [], []

    def _parse_last_json_line(self, stdout: str) -> Dict[str, Any]:
        lines = [line.strip() for line in str(stdout or "").splitlines() if line.strip()]
        for line in reversed(lines):
            try:
                parsed = json.loads(line)
            except Exception:
                continue
            if isinstance(parsed, dict) and "ok" in parsed:
                return parsed
        return {"ok": False, "error": stdout or "No structured api output"}

    def _strip_main_block(self, source: str) -> str:
        marker = '\nif __name__ == "__main__":'
        if marker in source:
            return source.split(marker, 1)[0].rstrip() + "\n"
        return source
