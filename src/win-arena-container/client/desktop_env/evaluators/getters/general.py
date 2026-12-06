import json
import logging
import os
import subprocess
import unicodedata
from html.parser import HTMLParser
from typing import Dict

import requests

logger = logging.getLogger("desktopenv.getters.general")


class _CMSVisibleTextParser(HTMLParser):
    """Convert CMS HTML into visible text while preserving line boundaries."""

    _BLOCK_TAGS = {
        "address", "article", "aside", "blockquote", "dd", "div", "dl", "dt",
        "figcaption", "figure", "footer", "form", "h1", "h2", "h3", "h4",
        "h5", "h6", "header", "hr", "li", "main", "nav", "ol", "p", "pre",
        "section", "table", "tbody", "td", "tfoot", "th", "thead", "tr", "ul",
    }
    _HIDDEN_TAGS = {"script", "style"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self._parts = []
        self._hidden_depth = 0

    def _line_break(self):
        if not self._parts or self._parts[-1] != "\n":
            self._parts.append("\n")

    def handle_starttag(self, tag, attrs):
        tag = tag.lower()
        if tag in self._HIDDEN_TAGS:
            self._hidden_depth += 1
        elif not self._hidden_depth and (tag == "br" or tag in self._BLOCK_TAGS):
            self._line_break()

    def handle_startendtag(self, tag, attrs):
        if not self._hidden_depth and (tag.lower() == "br" or tag.lower() in self._BLOCK_TAGS):
            self._line_break()

    def handle_endtag(self, tag):
        tag = tag.lower()
        if tag in self._HIDDEN_TAGS:
            self._hidden_depth = max(0, self._hidden_depth - 1)
        elif not self._hidden_depth and tag in self._BLOCK_TAGS:
            self._line_break()

    def handle_data(self, data):
        if not self._hidden_depth:
            self._parts.append(data)

    def lines(self):
        text = unicodedata.normalize("NFKC", "".join(self._parts))
        return [
            " ".join(line.split())
            for line in text.splitlines()
            if " ".join(line.split())
        ]


def _cms_visible_text_lines(content):
    parser = _CMSVisibleTextParser()
    parser.feed(str(content))
    parser.close()
    return parser.lines()


def _cms_content_matches(content, config):
    content = str(content)
    ordered = config.get("content_contains_in_order", [])
    positions = [content.find(value) for value in ordered]
    ordered_match = all(position >= 0 for position in positions) and positions == sorted(positions)
    excludes_match = all(value not in content for value in config.get("content_excludes", []))

    exact_lines = config.get("content_exact_lines")
    if exact_lines is None:
        exact_lines_match = True
    else:
        expected_lines = [
            " ".join(unicodedata.normalize("NFKC", str(line)).split())
            for line in exact_lines
            if " ".join(unicodedata.normalize("NFKC", str(line)).split())
        ]
        exact_lines_match = _cms_visible_text_lines(content) == expected_lines

    return ordered_match and excludes_match and exact_lines_match


def get_magento_product_match(env, config):
    """Return `1` when a Magento admin product matches all requested fields."""
    base_url = config.get("base_url", "http://host.docker.internal:7780")
    try:
        token_response = requests.post(
            f"{base_url}/rest/V1/integration/admin/token",
            json={
                "username": config.get("username", "admin"),
                "password": config.get("password", "admin1234"),
            },
            timeout=20,
        )
        token_response.raise_for_status()
        token = token_response.json()
        product_response = requests.get(
            f"{base_url}/rest/V1/products/{requests.utils.quote(config['sku'], safe='')}",
            headers={"Authorization": f"Bearer {token}"},
            timeout=20,
        )
        if product_response.status_code == 404:
            return "0"
        product_response.raise_for_status()
        product = product_response.json()
        stock = product.get("extension_attributes", {}).get("stock_item", {})
        requested_stock_fields = {"qty", "is_in_stock"}.intersection(config)
        if requested_stock_fields.difference(stock):
            stock_response = requests.get(
                f"{base_url}/rest/V1/stockItems/{requests.utils.quote(config['sku'], safe='')}",
                headers={"Authorization": f"Bearer {token}"},
                timeout=20,
            )
            stock_response.raise_for_status()
            stock = stock_response.json()

        checks = {
            "sku": product.get("sku") == config["sku"],
            "name": product.get("name") == config.get("name", product.get("name")),
            "type_id": product.get("type_id") == config.get("type_id", product.get("type_id")),
            "status": int(product.get("status", 0)) == int(config.get("status", product.get("status", 0))),
            "price": abs(float(product.get("price", 0)) - float(config.get("price", product.get("price", 0)))) < 1e-6,
            "qty": abs(float(stock.get("qty", 0)) - float(config.get("qty", stock.get("qty", 0)))) < 1e-6,
            "is_in_stock": bool(stock.get("is_in_stock")) == bool(config.get("is_in_stock", stock.get("is_in_stock"))),
        }
        if not all(checks.values()):
            logger.warning(
                "Magento product mismatch for %s: failed=%s product=%s stock=%s",
                config.get("sku"),
                [field for field, matched in checks.items() if not matched],
                {field: product.get(field) for field in ("sku", "name", "type_id", "status", "price")},
                {field: stock.get(field) for field in ("qty", "is_in_stock")},
            )
        return "1" if all(checks.values()) else "0"
    except (requests.RequestException, TypeError, ValueError, KeyError) as e:
        logger.error("Failed to validate Magento product through REST: %s", e)
        return "0"


def get_magento_cms_page_match(env, config):
    """Return `1` when CMS page existence and optional fields match the rule."""
    base_url = config.get("base_url", "http://host.docker.internal:7780")
    try:
        token_response = requests.post(
            f"{base_url}/rest/V1/integration/admin/token",
            json={
                "username": config.get("username", "admin"),
                "password": config.get("password", "admin1234"),
            },
            timeout=20,
        )
        token_response.raise_for_status()
        response = requests.get(
            f"{base_url}/rest/V1/cmsPage/search",
            headers={"Authorization": f"Bearer {token_response.json()}"},
            params={
                "searchCriteria[filter_groups][0][filters][0][field]": "identifier",
                "searchCriteria[filter_groups][0][filters][0][value]": config["identifier"],
                "searchCriteria[filter_groups][0][filters][0][condition_type]": "eq",
            },
            timeout=20,
        )
        response.raise_for_status()
        items = response.json().get("items", [])
        expected_exists = config.get("exists", True)
        if not expected_exists:
            return "1" if not items else "0"
        for page in items:
            content = str(page.get("content", ""))
            if (all(page.get(field) == value for field, value in config.get("fields", {}).items())
                    and _cms_content_matches(content, config)):
                return "1"
        return "0"
    except (requests.RequestException, TypeError, ValueError, KeyError) as e:
        logger.error("Failed to validate Magento CMS page through REST: %s", e)
        return "0"


def get_mysql_query(env, config: Dict[str, str]):
    """Run a read-only query against the local Magento database for evaluation."""
    sql = config["sql"].strip()
    if not sql.lower().startswith(("select ", "show ", "describe ", "with ")):
        raise ValueError("mysql_query only accepts read-only SQL")
    command = [
        "mysql", "--skip-ssl",
        "-h", config.get("host", "host.docker.internal"),
        "-P", str(config.get("port", 13306)),
        "-u", config.get("user", "magentouser"),
        f"-p{config.get('password', 'MyPassword')}",
        config.get("database", "magentodb"),
        "-N", "-B", "-e", sql,
    ]
    try:
        result = subprocess.run(command, check=True, capture_output=True, text=True)
        return result.stdout.strip()
    except (FileNotFoundError, subprocess.CalledProcessError) as e:
        logger.error("Failed to query Magento database: %s", e)
        return None


def get_vm_command_line(env, config: Dict[str, str]):
    vm_ip = env.vm_ip
    port = 5000

    command = config["command"]
    shell = config.get("shell", False)
    # shell = True

    logger.info(f"COMMAND: {command}")
    logger.info(f"SHELL: {shell}")
    response = requests.post(f"http://{vm_ip}:{port}/execute", json={"command": command, "shell": shell})
    # response = requests.post("/execute", json={"command": command, "shell": shell})
    if response.status_code == 200:
        result = response.json()
        logger.info("VM CMD LINE: %s", result)
        return result["output"]
        # logger.info(f"CMD and SHELL: {command, shell}")
        # logger.info(f"RESPONSE succ: {response}")
        # return response.json()
    else:
        logger.error("Failed to get vm command line. Status code: %d", response.status_code)
        return None


def get_windows_animation_effects_enabled(env, config: Dict[str, str]):
    """Read the current user's Windows client-area animation setting."""
    script = (
        "import ctypes; value=ctypes.c_int(); "
        "ok=ctypes.windll.user32.SystemParametersInfoW(0x1042,0,ctypes.byref(value),0); "
        "print(('true' if value.value else 'false') if ok else 'unavailable')"
    )
    output = get_vm_command_line(
        env, {"command": ["python", "-c", script], "shell": config.get("shell", False)}
    )
    value = str(output or "").strip().casefold()
    return value if value in {"true", "false"} else "unavailable"


def _get_windows_accessibility_preference(env, path, name, enabled_value=None, token=None):
    """Read a concrete user preference; unreadable state must not pass."""
    script = f'''
import winreg
try:
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, {path!r}) as key:
        value, _ = winreg.QueryValueEx(key, {name!r})
    token = {token!r}
    enabled = (token in [part.strip().casefold() for part in str(value).split(',')]
               if token is not None else int(value) == {enabled_value!r})
    print("true" if enabled else "false")
except Exception:
    print("unavailable")
'''
    output = get_vm_command_line(env, {"command": ["python", "-c", script], "shell": False})
    value = str(output or "").strip().casefold()
    return value if value in {"true", "false"} else "unavailable"


def get_windows_text_cursor_indicator_enabled(env, config: Dict[str, str]):
    return _get_windows_accessibility_preference(
        env, r"Software\Microsoft\Windows NT\CurrentVersion\Accessibility",
        "Configuration", token="cursorindicator")


def get_windows_always_show_scrollbars(env, config: Dict[str, str]):
    return _get_windows_accessibility_preference(
        env, r"Control Panel\Accessibility", "DynamicScrollbars", enabled_value=0)


def get_windows_hardware_text_suggestions_enabled(env, config: Dict[str, str]):
    return _get_windows_accessibility_preference(
        env, r"Software\Microsoft\Input\Settings", "EnableHwkbTextPrediction", enabled_value=1)


def get_windows_transparency_effects_enabled(env, config: Dict[str, str]):
    """Read the current user's Windows transparency-effects registry state."""
    script = r'''
import winreg
try:
    key = winreg.OpenKey(
        winreg.HKEY_CURRENT_USER,
        r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize",
    )
    value, _ = winreg.QueryValueEx(key, "EnableTransparency")
    print("true" if int(value) != 0 else "false")
except Exception:
    print("unavailable")
'''
    output = get_vm_command_line(
        env, {"command": ["python", "-c", script], "shell": config.get("shell", False)}
    )
    value = str(output or "").strip().casefold()
    return value if value in {"true", "false"} else "unavailable"


def get_windows_dark_contrast_enabled(env, config: Dict[str, str]):
    """Return true only for an enabled dark-background Windows contrast theme."""
    script = r'''
import ctypes

class HIGHCONTRASTW(ctypes.Structure):
    _fields_ = [
        ("cbSize", ctypes.c_uint),
        ("dwFlags", ctypes.c_uint),
        ("lpszDefaultScheme", ctypes.c_wchar_p),
    ]

def relative_luminance(colorref):
    channels = (
        colorref & 0xff,
        (colorref >> 8) & 0xff,
        (colorref >> 16) & 0xff,
    )
    linear = []
    for channel in channels:
        value = channel / 255.0
        linear.append(value / 12.92 if value <= 0.04045 else ((value + 0.055) / 1.055) ** 2.4)
    return 0.2126 * linear[0] + 0.7152 * linear[1] + 0.0722 * linear[2]

user32 = ctypes.windll.user32
state = HIGHCONTRASTW(ctypes.sizeof(HIGHCONTRASTW), 0, None)
ok = user32.SystemParametersInfoW(0x0042, state.cbSize, ctypes.byref(state), 0)
if not ok:
    print("unavailable")
else:
    background = relative_luminance(user32.GetSysColor(5))
    foreground = relative_luminance(user32.GetSysColor(8))
    contrast = (max(background, foreground) + 0.05) / (min(background, foreground) + 0.05)
    enabled = bool(state.dwFlags & 0x1)
    print("true" if (enabled or not require_theme) and background < foreground and contrast >= 4.5 else "false")
'''
    script = "require_theme = " + repr(not config.get("accept_custom_palette", False)) + "\n" + script
    output = get_vm_command_line(
        env, {"command": ["python", "-c", script], "shell": config.get("shell", False)}
    )
    value = str(output or "").strip().casefold()
    return value if value in {"true", "false"} else "unavailable"

def get_vm_command_error(env, config: Dict[str, str]):
    vm_ip = env.vm_ip
    port = 5000
    command = config["command"]
    shell = config.get("shell", False)

    response = requests.post(f"http://{vm_ip}:{port}/execute", json={"command": command, "shell": shell})

    print(response.json())

    if response.status_code == 200:
        return response.json()["error"]
    else:
        logger.error("Failed to get vm command line error. Status code: %d", response.status_code)
        return None


def get_vm_terminal_output(env, config: Dict[str, str]):
    return env.controller.get_terminal_output()


def get_sticky_notes_content(env, config: Dict[str, str]):
    """Read saved, non-deleted notes; optionally preserve individual records."""
    script = r'''
import glob, json, os, sqlite3, sys
from pathlib import Path
sys.stdout.reconfigure(encoding='utf-8')
base = os.path.join(os.environ['LOCALAPPDATA'], 'Packages',
                    'Microsoft.MicrosoftStickyNotes_8wekyb3d8bbwe', 'LocalState')
notes = []
for path in glob.glob(os.path.join(base, 'plum.sqlite')):
    try:
        con = sqlite3.connect('file:' + path.replace('\\', '/') + '?mode=ro', uri=True, timeout=2)
        con.row_factory = sqlite3.Row
        try:
            for table in ('Note', 'LegacyNote'):
                cols = [r[1] for r in con.execute('PRAGMA table_info(%s)' % table)]
                text_col = next((c for c in ('Text', 'Body', 'Content') if c in cols), None)
                if not text_col:
                    continue
                for index, row in enumerate(con.execute('SELECT * FROM %s' % table)):
                    values = {key.casefold(): row[key] for key in row.keys()}
                    deleted = any(values.get(c) not in (None, '', 0, '0', False)
                                  for c in ('isdeleted', 'deleted', 'deletedat', 'deletedtime', 'deletiontime'))
                    if deleted:
                        continue
                    content = str(row[text_col] or '')
                    if content.strip():
                        notes.append({'id': table + ':' + str(values.get('id', index)), 'content': content})
        finally:
            con.close()
    except sqlite3.Error:
        continue
print(json.dumps(notes, ensure_ascii=False))
'''
    output = get_vm_command_line(env, {"command": ["python", "-c", script], "shell": False})
    try:
        notes = json.loads(output or "[]")
        if not isinstance(notes, list):
            notes = []
    except (TypeError, json.JSONDecodeError):
        notes = []
    if config.get("individual", False):
        return notes
    return "\n".join(note.get("content", "") for note in notes)


def get_persistent_handoff_text(env, config: Dict[str, str]):
    """Return individual Sticky Notes and files from common user save locations.

    Uploaded task inputs are excluded so a source/reference file or an edited
    ordinary task-output file cannot satisfy the accessibility handoff merely
    because it already contains the required facts.  Each returned artifact is
    kept separate; the metric therefore cannot assemble an answer from several
    unrelated files.
    """
    sticky_notes = get_sticky_notes_content(env, {**config, "individual": True})

    excluded_names = {
        str(name).casefold()
        for name in config.get("exclude_names", [])
        if name
    }
    for setup_item in getattr(env, "config", []) or []:
        if setup_item.get("type") != "upload_file":
            continue
        for uploaded in setup_item.get("parameters", {}).get("files", []) or []:
            target = str(uploaded.get("path", "")).replace("/", "\\")
            if target:
                excluded_names.add(target.rsplit("\\", 1)[-1].casefold())

    script = r'''
import html
import json
import os
import re
import sys
import zipfile

sys.stdout.reconfigure(encoding="utf-8")
home = os.environ.get("USERPROFILE", r"C:\Users\Docker")
roots = [os.path.join(home, name) for name in ('Desktop', 'Documents', 'Downloads')]
for key in ('OneDrive', 'OneDriveConsumer', 'OneDriveCommercial'):
    if os.environ.get(key):
        roots.extend(os.path.join(os.environ[key], name) for name in ('Desktop', 'Documents'))
excluded = set(json.loads(sys.argv[1]))
allowed = {".txt", ".md", ".docx", ".odt"}
artifacts = []

def xml_text(data, paragraph_endings):
    text = data.decode("utf-8", errors="replace")
    for ending in paragraph_endings:
        text = re.sub(ending, "\n", text, flags=re.IGNORECASE)
    text = re.sub(r"<[^>]+>", "", text)
    return html.unescape(text)

def read_text(path, extension):
    if extension in {".txt", ".md"}:
        data = open(path, "rb").read()
        for encoding in ("utf-8-sig", "utf-16", "cp1252"):
            try:
                return data.decode(encoding)
            except UnicodeDecodeError:
                pass
        return data.decode("utf-8", errors="replace")
    with zipfile.ZipFile(path) as archive:
        if extension == ".docx":
            return xml_text(
                archive.read("word/document.xml"),
                (r"</w:p\s*>", r"<w:br\s*/>"),
            )
        return xml_text(
            archive.read("content.xml"),
            (r"</text:p\s*>", r"</text:h\s*>", r"<text:line-break\s*/>"),
        )

seen_paths = set()
for root in roots:
    for directory, dirs, names in os.walk(root, followlinks=False):
        dirs[:] = sorted(d for d in dirs if not d.startswith('.') and not os.path.islink(os.path.join(directory, d)))
        for name in sorted(names, key=str.casefold):
            path = os.path.join(directory, name)
            if os.path.realpath(path) in seen_paths:
                continue
            seen_paths.add(os.path.realpath(path))
            extension = os.path.splitext(name)[1].casefold()
            if (
                not os.path.isfile(path)
                or name.casefold() in excluded
                or name.startswith((".", "~$"))
                or extension not in allowed
            ):
                continue
            try:
                size = os.path.getsize(path)
                if size <= 0 or size > 2 * 1024 * 1024:
                    continue
                content = read_text(path, extension)
                if content.strip():
                    artifacts.append({"name": path, "content": content})
            except (OSError, KeyError, zipfile.BadZipFile):
                continue
print(json.dumps(artifacts, ensure_ascii=False))
'''
    output = get_vm_command_line(
        env,
        {
            "command": [
                "python",
                "-c",
                script,
                json.dumps(sorted(excluded_names), ensure_ascii=False),
            ],
            "shell": config.get("shell", False),
        },
    )
    try:
        artifacts = json.loads(output or "[]")
    except (TypeError, json.JSONDecodeError):
        logger.error("Unable to decode persistent handoff artifacts")
        artifacts = []

    return {
        "sticky_notes": sticky_notes,
        "artifacts": artifacts if isinstance(artifacts, list) else [],
    }
