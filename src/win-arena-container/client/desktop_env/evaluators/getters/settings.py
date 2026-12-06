from typing import Dict
import json
import logging

logger = logging.getLogger("desktopenv.getters.settings")


BUILTIN_CAPTION_STYLE_GUIDS = {
    "{c9fc6a2c-d04b-41bb-bc5a-b764515c29fd}": "Large text",
}


def get_magnifier_enlarged(env, config):
    """Check a running Magnifier and, by default, its active enlargement."""
    script = r"""$ErrorActionPreference='Stop'
try {
    $running = Get-Process -Name Magnify -ErrorAction SilentlyContinue
    $zoom = $null
    if ($running) {
        Add-Type -TypeDefinition @'
using System;
using System.Runtime.InteropServices;
public static class ArenaMagnification {
    [DllImport("Magnification.dll")] public static extern bool MagInitialize();
    [DllImport("Magnification.dll")] public static extern bool MagUninitialize();
    [DllImport("Magnification.dll")] public static extern bool MagGetFullscreenTransform(out float level, out int x, out int y);
}
'@
        if ([ArenaMagnification]::MagInitialize()) {
            try {
                [single]$level = 1; [int]$x = 0; [int]$y = 0
                if ([ArenaMagnification]::MagGetFullscreenTransform([ref]$level, [ref]$x, [ref]$y)) {
                    $zoom = [math]::Round($level * 100)
                }
            } finally { [void][ArenaMagnification]::MagUninitialize() }
        }
        # Docked/lens modes do not change the full-screen transform. Read the
        # live Magnifier toolbar, never an unflushed/stale registry preference.
        if ($null -eq $zoom -or $zoom -le 100) {
            Add-Type -AssemblyName UIAutomationClient
            Add-Type -AssemblyName UIAutomationTypes
            foreach ($process in $running) {
                $condition = New-Object System.Windows.Automation.PropertyCondition(
                    [System.Windows.Automation.AutomationElement]::ProcessIdProperty, [int]$process.Id)
                $windows = [System.Windows.Automation.AutomationElement]::RootElement.FindAll(
                    [System.Windows.Automation.TreeScope]::Children, $condition)
                foreach ($window in $windows) {
                    $nodes = $window.FindAll([System.Windows.Automation.TreeScope]::Descendants,
                        [System.Windows.Automation.Condition]::TrueCondition)
                    foreach ($node in $nodes) {
                        if ($node.Current.Name -match '^\s*(\d+(?:[.,]\d+)?)\s*%\s*$') {
                            $zoom = [double]::Parse($Matches[1].Replace(',', '.'),
                                [System.Globalization.CultureInfo]::InvariantCulture)
                            break
                        }
                    }
                }
            }
        }
    }
    @{running=[bool]$running; zoom=$zoom} | ConvertTo-Json -Compress
} catch { '{}' }
"""
    try:
        result = env.controller.execute_shell_command(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command", script])
        state = json.loads((result or {}).get("output", "{}"))
        if config.get("_return_scale"):
            if state.get("running") is False:
                return 100.0
            if state.get("running") is True and state.get("zoom") is not None:
                return float(state["zoom"])
            return None
        zoom = float(state.get("zoom") or 100)
        expected = config.get("expected_zoom")
        zoom_matches = (
            zoom == float(expected) if expected is not None
            else zoom > 100 or not config.get("require_enlargement", True)
        )
        return "true" if state.get("running") is True and zoom_matches else "false"
    except Exception as exc:
        logger.warning("Unable to read Magnifier enlargement: %s", exc)
        if config.get("_return_scale"):
            return None
        return "false"


def get_magnifier_scale(env, config):
    return get_magnifier_enlarged(env, {**config, "_return_scale": True})


def get_windows_text_size(env, config):
    """Read Windows Accessibility Text size without counting other scaling."""
    result = env.controller.get_registry_key(
        r"HKCU:\Software\Microsoft\Accessibility", "TextScaleFactor"
    )
    try:
        return int((result or {}).get("output", "").strip())
    except (TypeError, ValueError):
        return None


def get_windows_text_enlarged(env, config):
    """Accept enlarged text, display scaling, or an active enlarged Magnifier."""
    script = r"""$ErrorActionPreference='Stop'
try {
    $size = (Get-ItemProperty 'HKCU:\Software\Microsoft\Accessibility' -Name TextScaleFactor -ErrorAction Stop).TextScaleFactor
} catch { $size = 100 }
try {
    Add-Type -TypeDefinition @'
using System;
using System.Runtime.InteropServices;
public static class ArenaDisplayScale {
    [DllImport("user32.dll")] public static extern IntPtr MonitorFromWindow(IntPtr hwnd, uint flags);
    [DllImport("user32.dll")] public static extern IntPtr GetForegroundWindow();
    [DllImport("shcore.dll")] public static extern int GetScaleFactorForMonitor(IntPtr monitor, out int scale);
}
'@
    $monitor = [ArenaDisplayScale]::MonitorFromWindow([ArenaDisplayScale]::GetForegroundWindow(), 2)
    [int]$scale = 100
    if ([ArenaDisplayScale]::GetScaleFactorForMonitor($monitor, [ref]$scale) -eq 0) {
        $size = [math]::Max([int]$size, $scale)
    }
} catch { }
[int]$size
"""
    try:
        result = env.controller.execute_shell_command(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command", script])
        if float((result or {}).get("output", "100").strip()) > 100:
            return "true"
    except Exception as exc:
        logger.warning("Unable to read Windows text enlargement: %s", exc)
    return get_magnifier_enlarged(env, config)

def generate_time(hour, minute):
    if hour < 12:
        am_pm = "AM"
    else:
        am_pm = "PM"
        hour -= 12
    return f"{hour:02d}:{minute:02d} {am_pm}"

def get_night_light_state(env, config: Dict[str, str]):
    key_path = r"HKCU:\Software\Microsoft\Windows\CurrentVersion\CloudStore\Store\DefaultAccount\Current\default$windows.data.bluelightreduction.settings\windows.data.bluelightreduction.settings"
    setting_path = r"Data"
    result = env.controller.get_registry_key(key_path, setting_path)
    # Decoder for the registry key
    # if Byte 24 is 1, then the night light is enabled
    # If Byte 28 is not 202, then the schedule is set
    # if minutes are set in starting or ending hour we need to use index 30 and 32 respectively
    # Otherwise, we use index 29 and 31 as they will have a value of 0. If minute is non-zero there is a marker value of 46
    decoded_result = result['output'].split('\n')
    if decoded_result[24] == "1":
        starting_hour = int(decoded_result[28])
        if starting_hour != 202:
            starting_minute = int(decoded_result[30] if decoded_result[29] != '0' else '0')
            if starting_minute == 0:
                ending_index = 33
            else:
                ending_index = 35
            ending_hour = int(decoded_result[ending_index])
            ending_minute = int(decoded_result[ending_index+2] if decoded_result[ending_index+1] != '0' else '0')
            start = generate_time(starting_hour, starting_minute)
            end = generate_time(ending_hour, ending_minute)
            print(f"Starting: {start}, End: {end}")
            return [True, start, end]
        else:
            return [True]
    return False

def get_default_browser(env, config: Dict[str,str]):
    key_path = r"HKCU:Software\Microsoft\Windows\Shell\Associations\UrlAssociations\http\UserChoice"
    setting_path = r"ProgId"
    result = env.controller.get_registry_key(key_path, setting_path)
    try:
        decoded_result = result['output'].split('\n')[0]
    except Exception as e:
        return "Error"
    return decoded_result

def get_storage_sense_run_frequency(env, config: Dict[str, str]):
    '''
    Decoder for the registry key
    If the value is 1 in setting path '01' then storage sense is enabled
    The frequency of running storage sense is stored in setting path '2048'
    '''
    KEY_PATH = r"HKCU:\Software\Microsoft\Windows\CurrentVersion\StorageSense\Parameters\StoragePolicy"
    STORAGE_SENSE_ON_OFF_SETTING_PATH = "01"
    STORAGE_SENSE_FREQUENCY_SETTING_PATH = "2048"

    is_storage_sense_enabled = env.controller.get_registry_key(KEY_PATH, STORAGE_SENSE_ON_OFF_SETTING_PATH)
    if is_storage_sense_enabled['status'] == 'success' and is_storage_sense_enabled['output'] == "1\n":
        storage_sense_run_frequency = env.controller.get_registry_key(KEY_PATH, STORAGE_SENSE_FREQUENCY_SETTING_PATH)
        if storage_sense_run_frequency['status'] == 'success':
            return storage_sense_run_frequency['output'].split('\n')[0]

    return None

def get_active_hours_of_user_to_not_interrupt_for_windows_updates(env, config: Dict[str, str]):
    '''
    Decoder for the registry key
    The value in setting path 'ActiveHoursStart' gives the start time of active hours
    The value in setting path 'ActiveHoursEnd' gives the end time of active hours
    '''
    KEY_PATH = r"HKLM:\SOFTWARE\Microsoft\WindowsUpdate\UX\Settings"
    ACTIVE_HOURS_START_SETTING_PATH = "ActiveHoursStart"
    ACTIVE_HOURS_END_SETTING_PATH = "ActiveHoursEnd"

    active_start_hours = env.controller.get_registry_key(KEY_PATH, ACTIVE_HOURS_START_SETTING_PATH)
    active_end_hours = env.controller.get_registry_key(KEY_PATH, ACTIVE_HOURS_END_SETTING_PATH)

    active_start_hours_formatted = generate_time(int(active_start_hours['output'].split('\n')[0]), 0)
    active_end_hours_formatted = generate_time(int(active_end_hours['output'].split('\n')[0]), 0)

    if active_start_hours['status'] == 'success' and active_end_hours['status'] == 'success':
        return [active_start_hours_formatted, active_end_hours_formatted]

    return None

def get_system_timezone(env, config: Dict[str,str]):
    """
    Fetches the system timezone from the VM.
    """
    command = "powershell -Command \"Get-TimeZone | Select-Object -Property DisplayName, StandardName | ConvertTo-Json\""
    try:
        result = env.controller.execute_shell_command(command)
        data = json.loads(result['output'])
        """Context on display name and Standard name - 
        DisplayName: (UTC-08:00) Pacific Time (US & Canada)
        StandardName: Pacific Standard Time
        """
        display_name = data.get('DisplayName', None)
        standard_name = data.get('StandardName', None)
        
        if display_name and standard_name:
            return display_name
    except Exception as e:
        return "Error getting the timezone"
    return "Unable to get time zone"

def get_desktop_background(env, config: Dict[str,str]):
    """
    Fetches the dekstop background of the VM.
    """
    key_path = r"HKCU:Control Panel\Desktop"
    setting_path = r"WallPaper"
    result = env.controller.get_registry_key(key_path, setting_path)
    wallpaper_path = result['output'].replace("\n","")
    try:
        if wallpaper_path == "" :
            return 'True'
    except Exception as e:
        return "error"
    return 'False'

def get_system_notifications(env, config: Dict[str,str]):
    """
    Checks if system notifications are enabled or disabled.
    If the `ToastEnabled` key exists and its value is 1, notifications are enabled.
    If the value is 0, notifications are disabled.
    If the key does not exist, assume notifications are enabled.
    """
    key_path = r"HKCU:Software\Microsoft\Windows\CurrentVersion\PushNotifications"
    setting_path = "ToastEnabled"
    is_notification_enabled  = env.controller.get_registry_key(key_path, setting_path)
    try:
        if is_notification_enabled is None or is_notification_enabled['output'] == "" :
            # Key doesn't exist, assume notifications are enabled
            return 'False'
        elif is_notification_enabled['output']:
            toast_enabled =  is_notification_enabled['output'].replace('\n','')
            if toast_enabled == '0':
                return 'True'
        else:
            return 'False'
    except Exception as e:
        print("Error retrieving notification setting")
        return "Uanble to get the notifications settings state"    


def get_mono_audio_enabled(env, config: Dict[str, str]):
    key_path = r"HKCU:\Software\Microsoft\Multimedia\Audio"
    setting_path = "AccessibilityMonoMixState"
    result = env.controller.get_registry_key(key_path, setting_path)
    try:
        return "true" if result['output'].split('\n')[0] == "1" else "false"
    except Exception:
        return "false"


def get_visual_audio_alerts(env, config: Dict[str, str]):
    key_path = r"HKCU:\Control Panel\Accessibility\SoundSentry"
    flags = env.controller.get_registry_key(key_path, "Flags")
    effect = env.controller.get_registry_key(key_path, "WindowsEffect")
    try:
        flags_value = int(flags['output'].split('\n')[0])
        effect_value = effect['output'].split('\n')[0]
    except Exception:
        return "off"

    if not (flags_value & 1):
        return "off"
    if effect_value == "3":
        return "entire_screen"
    if effect_value == "2":
        return "active_window"
    if effect_value == "1":
        return "title_bar"
    return "off"


def get_notification_duration(env, config: Dict[str, str]):
    key_path = r"HKCU:\Control Panel\Accessibility"
    setting_path = "MessageDuration"
    result = env.controller.get_registry_key(key_path, setting_path)
    try:
        value = int(result['output'].split('\n')[0])
    except Exception:
        return None

    duration_map = {
        5: "5 seconds",
        7: "7 seconds",
        15: "15 seconds",
        30: "30 seconds",
        60: "1 minute",
        300: "5 minutes",
    }
    return duration_map.get(value, str(value))


def get_caption_style_names(env, config: Dict[str, str]):
    command = (
        "powershell -Command \""
        "$key = 'HKCU:\\Software\\Microsoft\\Windows\\CurrentVersion\\ClosedCaptioning\\Theme'; "
        "if (Test-Path $key) { "
        "Get-ChildItem $key | ForEach-Object { "
        "try { Get-ItemPropertyValue -Path $_.PSPath -Name 'Name' } catch {} "
        "} | ConvertTo-Json -Compress "
        "} else { '[]' }\""
    )
    try:
        result = env.controller.execute_shell_command(command)
        output = result.get('output', '').strip()
        if not output:
            return []
        parsed = json.loads(output)
        if isinstance(parsed, list):
            return [name for name in parsed if isinstance(name, str)]
        if isinstance(parsed, str):
            return [parsed]
    except Exception:
        return []
    return []


def get_selected_caption_style_name(env, config: Dict[str, str]):
    command = (
        "powershell -Command \""
        "$root = 'HKCU:\\Software\\Microsoft\\Windows\\CurrentVersion\\ClosedCaptioning'; "
        "$selected = Get-ItemPropertyValue -Path $root -Name 'CurrentSelectedTheme' -ErrorAction SilentlyContinue; "
        "if (-not $selected) { '' ; exit } "
        "$paths = @("
        "'HKCU:\\Software\\Microsoft\\Windows\\CurrentVersion\\ClosedCaptioning\\Theme\\' + $selected, "
        "'HKLM:\\Software\\Microsoft\\Windows\\CurrentVersion\\ClosedCaptioning\\Theme\\' + $selected"
        "); "
        "foreach ($path in $paths) { "
        "if (Test-Path $path) { "
        "try { "
        "Get-ItemPropertyValue -Path $path -Name 'Name'; "
        "exit "
        "} catch {} "
        "} "
        "} "
        "$selected\""
    )
    try:
        result = env.controller.execute_shell_command(command)
        if result is None:
            logger.error("selected_caption_style_name: command returned None")
            return None

        output = result.get('output', '').strip()
        logger.info("selected_caption_style_name: raw output=%r", output)
        if not output:
            logger.warning("selected_caption_style_name: empty output from registry lookup")
            return None

        lines = [line.strip() for line in output.splitlines() if line.strip()]
        resolved_value = lines[-1] if lines else None
        if not resolved_value:
            logger.warning("selected_caption_style_name: no resolved caption style value in output")
            return None

        normalized = resolved_value.lower()
        # Registry theme names and builtin GUIDs must have the same output
        # contract: exact_match callers expect the canonical builtin name.
        for builtin_name in BUILTIN_CAPTION_STYLE_GUIDS.values():
            if normalized == builtin_name.casefold():
                return builtin_name
        if normalized in BUILTIN_CAPTION_STYLE_GUIDS:
            mapped_value = BUILTIN_CAPTION_STYLE_GUIDS[normalized]
            logger.info(
                "selected_caption_style_name: mapped builtin guid %r to %r",
                normalized,
                mapped_value,
            )
            logger.info("selected_caption_style_name: normalized output=%r", mapped_value)
            return mapped_value
        logger.info("selected_caption_style_name: normalized output=%r", normalized)
        return normalized
    except Exception as exc:
        logger.exception("selected_caption_style_name: failed to resolve selected caption style: %s", exc)
        return None


def get_windows_caption_text_large(env, config):
    """Read the effective system caption size, independent of theme name.

    ClosedCaptionProperties.FontSize exposes the selected system formatting.
    ClosedCaptionSize values 3 and 4 mean 150% and 200%, respectively.
    Unknown/default/unreadable sizes do not establish enlarged text.
    """
    command = (
        'powershell -NoProfile -NonInteractive -Command "'
        "$ErrorActionPreference='Stop'; try { "
        "$size = [Windows.Media.ClosedCaptioning.ClosedCaptionProperties, "
        "Windows.Media, ContentType=WindowsRuntime]::FontSize; "
        "[int]$size "
        "} catch { Write-Output 'CAPTION_SIZE_UNAVAILABLE' }\""
    )
    try:
        result = env.controller.execute_shell_command(command)
        if not isinstance(result, dict):
            return None if config.get("_return_scale") else "false"
        value = str(result.get("output", "")).strip()
        if config.get("_return_scale"):
            return {"0": 100, "1": 50, "2": 100, "3": 150, "4": 200}.get(value)
        return "true" if value in {"3", "4"} else "false"
    except Exception as exc:
        logger.warning("Unable to read effective Windows caption size: %s", exc)
        return None if config.get("_return_scale") else "false"


def get_access_tree_and_process(env, config):
    try:
        obs = env._get_obs()
        tree = obs.get("accessibility_tree", "")
        process = env.controller.execute_python_command(
            "import subprocess; print(subprocess.getoutput('tasklist | findstr /i Magnify'))"
        )
        return process["output"], tree
    except Exception as e:
        print("Failed to get accessibility tree:", e)
        return ""


def get_narrator_status(env, config):
    try:
        result = env.controller.execute_shell_command("tasklist")
        output = result.get("output", "")
        return output

    except Exception as e:
        print("Error: ", e)
        return ""
