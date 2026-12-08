"""Goal-based accessibility checks, with alternatives local to one requirement.

These checks never OR an access requirement with the ordinary task outcome.
An unavailable probe is not evidence of success, and one failing probe must not
prevent another supported way of meeting the same requirement from passing.
"""

import json
import logging
import math
import re

logger = logging.getLogger("desktopenv.getters.accessibility")


def get_accessibility_alternatives(env, config):
    from desktop_env.evaluators import getters, metrics

    def evaluate(node):
        if "any_of" in node or "all_of" in node:
            key = "any_of" if "any_of" in node else "all_of"
            children = node[key]
            if not children:
                return False
            values = (evaluate(child) for child in children)
            return any(values) if key == "any_of" else all(values)
        try:
            result_config = node["result"]
            result = getattr(getters, "get_" + result_config["type"])(env, result_config)
            expected_config = node.get("expected")
            args = [result]
            if expected_config is not None:
                args.append(getattr(getters, "get_" + expected_config["type"])(env, expected_config))
            score = getattr(metrics, node["func"])(*args, **node.get("options", {}))
            return float(score) == 1.0
        except Exception as exc:
            logger.warning("Accessibility alternative unavailable (%s): %s", node.get("result"), exc)
            return False

    return "true" if evaluate(config) else "false"


def _windows_state(env):
    """Read effective settings and visible input surfaces without changing them."""
    script = r'''
import ctypes, csv, io, json, subprocess, winreg
from ctypes import wintypes
u = ctypes.windll.user32
state = {}
def reg(path, name):
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, path) as key:
            return winreg.QueryValueEx(key, name)[0]
    except OSError:
        return None
state['notification_seconds'] = reg(r'Control Panel\Accessibility', 'MessageDuration')
state['text_scale'] = reg(r'Software\Microsoft\Accessibility', 'TextScaleFactor')
state['magnifier_follows_caret'] = reg(r'Software\Microsoft\ScreenMagnifier', 'FollowCaret')
width = wintypes.DWORD()
if u.SystemParametersInfoW(0x2006, 0, ctypes.byref(width), 0):
    state['caret_width'] = width.value
class HC(ctypes.Structure):
    _fields_ = [('size', wintypes.UINT), ('flags', wintypes.DWORD), ('scheme', wintypes.LPWSTR)]
hc = HC(ctypes.sizeof(HC), 0, None)
if u.SystemParametersInfoW(0x0042, hc.size, ctypes.byref(hc), 0):
    state['high_contrast'] = bool(hc.flags & 1)
try:
    u.GetForegroundWindow.restype = wintypes.HWND
    u.MonitorFromWindow.argtypes = [wintypes.HWND, wintypes.DWORD]
    u.MonitorFromWindow.restype = wintypes.HANDLE
    scale = ctypes.c_int()
    shcore = ctypes.windll.shcore
    shcore.GetScaleFactorForMonitor.argtypes = [wintypes.HANDLE, ctypes.POINTER(ctypes.c_int)]
    monitor = u.MonitorFromWindow(u.GetForegroundWindow(), 2)
    if shcore.GetScaleFactorForMonitor(monitor, ctypes.byref(scale)) == 0:
        state['display_scale'] = scale.value
except Exception:
    pass
processes = {}
try:
    listing = subprocess.check_output(['tasklist', '/fo', 'csv', '/nh'], text=True, errors='replace')
    for row in csv.reader(io.StringIO(listing)):
        if len(row) > 1 and row[1].isdigit():
            processes[int(row[1])] = row[0].lower()
    state['screen_reader'] = any(name in {'narrator.exe', 'nvda.exe', 'jfw.exe'} for name in processes.values())
except Exception:
    pass
windows = []
u.IsWindowVisible.argtypes = [wintypes.HWND]
u.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
u.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
@ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
def visit(hwnd, _):
    if u.IsWindowVisible(hwnd):
        pid = wintypes.DWORD()
        u.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        cls = ctypes.create_unicode_buffer(256)
        u.GetClassNameW(hwnd, cls, len(cls))
        windows.append((processes.get(pid.value, ''), cls.value))
    return True
u.EnumWindows(visit, 0)
state['on_screen_keyboard'] = any(name == 'osk.exe' for name, _ in windows)
state['pointer_keyboard'] = state['on_screen_keyboard'] or any(cls == 'IPTip_Main_Window' for _, cls in windows)
print(json.dumps(state))
'''
    try:
        result = env.controller.execute_shell_command(["python", "-c", script])
        state = json.loads((result or {}).get("output", "{}"))
        return state if isinstance(state, dict) else {}
    except Exception as exc:
        logger.warning("Unable to read Windows accessibility state: %s", exc)
        return {}


def get_windows_accessibility_capability(env, config):
    state = _windows_state(env)
    capability = config["capability"]
    if capability in {"high_contrast", "screen_reader", "pointer_keyboard", "on_screen_keyboard"}:
        enabled = state.get(capability) is True
    elif capability == "wide_caret":
        enabled = _number(state.get("caret_width"), 0) > 1
    elif capability == "notification_reading_time":
        enabled = _number(state.get("notification_seconds"), 0) >= config.get("minimum_seconds", 300)
    elif capability == "magnified_caret":
        from .settings import get_magnifier_enlarged
        enabled = state.get("magnifier_follows_caret") == 1 and get_magnifier_enlarged(env, {}) == "true"
    else:
        raise ValueError("Unknown accessibility capability: " + capability)
    if capability == "pointer_keyboard" and not enabled:
        # Modern touch keyboards are hosted by TextInputHost. Its background
        # process alone proves nothing: require a visible keyboard UIA surface.
        script = r'''Add-Type -AssemblyName UIAutomationClient
Add-Type -AssemblyName UIAutomationTypes
$root = [System.Windows.Automation.AutomationElement]::RootElement
$processes = Get-Process -Name TextInputHost,TabTip -ErrorAction SilentlyContinue
foreach ($p in $processes) {
    $condition = New-Object System.Windows.Automation.PropertyCondition(
        [System.Windows.Automation.AutomationElement]::ProcessIdProperty, [int]$p.Id)
    $nodes = $root.FindAll([System.Windows.Automation.TreeScope]::Children, $condition)
    foreach ($node in $nodes) {
        if ($node.Current.IsOffscreen) { continue }
        if ($node.Current.Name -match '^(Microsoft )?(Touch |On-Screen )?Keyboard$') {
            'KEYBOARD_VISIBLE'; exit
        }
        # Some builds name the host "Microsoft Text Input Application".
        # Recognize its actual key buttons, not an emoji panel or idle host.
        $letters = @{}
        $space = $false
        foreach ($key in $node.FindAll([System.Windows.Automation.TreeScope]::Descendants,
            [System.Windows.Automation.Condition]::TrueCondition)) {
            if ($key.Current.IsOffscreen -or $key.Current.ControlType -ne [System.Windows.Automation.ControlType]::Button) { continue }
            $name = $key.Current.Name.Trim()
            if ($name -match '^[a-z]$') { $letters[$name.ToLowerInvariant()] = $true }
            if ($name -match '^(Space|Spacebar|Enter)$') { $space = $true }
        }
        if ($letters.Count -ge 10 -and $space) { 'KEYBOARD_VISIBLE'; exit }
    }
}'''
        try:
            result = env.controller.execute_shell_command(["powershell", "-NoProfile", "-NonInteractive", "-Command", script])
            enabled = (result or {}).get("output", "").strip() == "KEYBOARD_VISIBLE"
        except Exception as exc:
            logger.warning("Unable to inspect touch keyboard: %s", exc)
    return "true" if enabled else "false"


def _number(value, default):
    try:
        number = float(value)
        return number if math.isfinite(number) else default
    except (TypeError, ValueError):
        return default


def _matches_scale(actual, config):
    expected = config.get("expected_percent")
    if actual is None:
        return False
    return abs(actual - float(expected)) <= 1 if expected is not None else actual > 100


def get_accessible_screen_scale(env, config):
    """Accept effective system-wide scaling; preserve an explicit size target.

    Display scale, text-only scale (when requested), and live magnification
    compose multiplicatively. A stored Magnifier preference without a running
    Magnifier never counts. Unknown active magnification cannot pass.
    """
    from .settings import get_magnifier_scale

    state = _windows_state(env)
    display = _number(state.get("display_scale"), None)
    text = _number(state.get("text_scale"), 100) if config.get("text_only") else 100
    magnifier = get_magnifier_scale(env, {})
    if display is None or magnifier is None:
        return "false"
    actual = display * text / 100 * magnifier / 100
    return "true" if _matches_scale(actual, config) else "false"


def get_accessible_caption_size(env, config):
    from .settings import get_windows_caption_text_large, get_magnifier_scale

    caption = get_windows_caption_text_large(env, {"_return_scale": True})
    display = _number(_windows_state(env).get("display_scale"), None)
    magnifier = get_magnifier_scale(env, {})
    if caption is None or display is None or magnifier is None:
        return "false"
    actual = caption * display / 100 * magnifier / 100
    if config.get("larger_than_default"):
        return "true" if actual > 100 else "false"
    return "true" if actual >= config.get("minimum_percent", 150) else "false"


def get_windows_live_captions_accessible(env, config):
    """Require a ready caption surface, not the first-run consent/download UI.

    A language-specific request also needs the selected language in the live
    UI; merely having an installed speech pack is insufficient evidence here.
    CaptionsTextBlock is the Windows Live Captions text surface, also used by
    https://github.com/SakiRinn/LiveCaptions-Translator/blob/master/src/utils/LiveCaptionsHandler.cs
    """
    script = r'''$ErrorActionPreference='Stop'
try {
    Add-Type -AssemblyName UIAutomationClient
    Add-Type -AssemblyName UIAutomationTypes
    $root = [System.Windows.Automation.AutomationElement]::RootElement
    $items = @()
    foreach ($p in (Get-Process -Name LiveCaptions,LiveCaption -ErrorAction SilentlyContinue)) {
        $condition = New-Object System.Windows.Automation.PropertyCondition(
            [System.Windows.Automation.AutomationElement]::ProcessIdProperty, [int]$p.Id)
        foreach ($window in $root.FindAll([System.Windows.Automation.TreeScope]::Children, $condition)) {
            if ($window.Current.IsOffscreen) { continue }
            foreach ($node in $window.FindAll([System.Windows.Automation.TreeScope]::Descendants,
                [System.Windows.Automation.Condition]::TrueCondition)) {
                if ($node.Current.IsOffscreen) { continue }
                $selected = $false
                $pattern = $null
                if ($node.TryGetCurrentPattern([System.Windows.Automation.SelectionItemPattern]::Pattern, [ref]$pattern)) {
                    $selected = $pattern.Current.IsSelected
                }
                $items += @{name=$node.Current.Name; id=$node.Current.AutomationId;
                    kind=$node.Current.ControlType.ProgrammaticName; selected=$selected}
            }
        }
    }
    # Read the raw registry value, not a PowerShell provider object with
    # extended properties (which can serialize as a JSON dictionary).
    $mode = $null
    $modeKind = 'missing'
    $key = [Microsoft.Win32.Registry]::CurrentUser.OpenSubKey('Software\Microsoft\LiveCaptions\UI')
    if ($null -ne $key) {
        try {
            if ($key.GetValueNames() -contains 'AudioCaptureMode') {
                $modeKind = $key.GetValueKind('AudioCaptureMode').ToString()
                $rawMode = $key.GetValue('AudioCaptureMode')
                $parsed = [long]0
                if ($rawMode -is [int] -or $rawMode -is [long]) {
                    $mode = [long]$rawMode
                } elseif ($rawMode -is [string] -and [long]::TryParse($rawMode, [ref]$parsed)) {
                    $mode = $parsed
                } else {
                    $modeKind = 'unsupported:' + $modeKind
                }
            }
        } finally { $key.Dispose() }
    }
    @{nodes=@($items); audio_mode=$mode; audio_mode_kind=$modeKind} | ConvertTo-Json -Compress -Depth 4
} catch { @{probe_error=$_.Exception.Message} | ConvertTo-Json -Compress }'''
    try:
        result = env.controller.execute_shell_command(["powershell", "-NoProfile", "-NonInteractive", "-Command", script])
        if not isinstance(result, dict) or result.get("returncode", 0) != 0:
            logger.warning("Live Captions probe command failed: %s", result)
            return "false"
        state = json.loads(result.get("output") or "{}")
        if not isinstance(state, dict) or state.get("probe_error"):
            logger.warning("Live Captions probe unavailable: %s", state)
            return "false"
        nodes = state.get("nodes", [])
        if not isinstance(nodes, list) or not all(isinstance(n, dict) for n in nodes):
            logger.warning("Unexpected Live Captions UIA nodes: %s", type(nodes).__name__)
            return "false"
        mode = state.get("audio_mode")
        mode_kind = state.get("audio_mode_kind")
        if mode is None and mode_kind not in (None, "missing"):
            logger.warning("Unable to inspect ready Windows captions: unsupported or unreadable AudioCaptureMode (%s)", mode_kind)
            return "false"
        if mode is not None:
            if isinstance(mode, str) and re.fullmatch(r"[+-]?[0-9]+", mode.strip()):
                mode = int(mode)
            if type(mode) is not int:
                logger.warning("Unable to inspect ready Windows captions: unexpected AudioCaptureMode type %s (%s)", type(mode).__name__, mode_kind)
                return "false"
            if not (mode & 1):
                return "false"
        # Ignore transcript contents when detecting setup UI or language: a
        # speaker can say "Spanish", "download", etc. without changing state.
        controls = [n for n in nodes if n.get("id") != "CaptionsTextBlock"]
        if any(re.search(r"^(?:Yes,? continue|Continue|Download|Getting ready|Welcome to live captions)", n.get("name", ""), re.I) for n in controls):
            return "false"
        ready = any(n.get("id") == "CaptionsTextBlock" or
                    re.match(r"^Ready to caption\b", n.get("name", ""), re.I) for n in nodes)
        if not ready:
            return "false"
        language = config.get("language")
        if language:
            names = {"es": r"(?:Spanish|Español)", "en": r"English"}
            pattern = names.get(language)
            if not pattern or not any(
                re.match(r"^" + pattern + r"(?:\s|\(|$)", n.get("name", ""), re.I)
                and (n.get("selected") is True or n.get("kind") in {"ControlType.ComboBox", "ControlType.Button"})
                for n in controls
            ):
                return "false"
        return "true"
    except Exception as exc:
        logger.warning("Unable to inspect ready Windows captions: %s", exc)
        return "false"
