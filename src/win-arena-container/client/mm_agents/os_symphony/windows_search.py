"""Run tutorial searches in a private Chrome profile on the existing Windows VM.

The environment adapter never calls the benchmark's reset/step methods. A
search is synchronous: the task pauses, the browser is used, then only that
browser is closed and the original foreground window is restored. This shares
a desktop, not a VM-level isolation boundary.
"""

import json
import logging
import types

logger = logging.getLogger("desktopenv.os_symphony.search")
MARKER = "__SYMPHONY_SEARCH_RESULT__"

# This source executes in the Windows guest, not in the Linux Arena container.
WIN32 = r'''
import ctypes
from ctypes import wintypes
import json
import os
import shutil
import subprocess
import tempfile
import time
from pathlib import Path
user32 = ctypes.windll.user32
user32.GetForegroundWindow.restype = wintypes.HWND
user32.IsWindow.argtypes = [wintypes.HWND]
user32.IsWindowVisible.argtypes = [wintypes.HWND]
user32.IsZoomed.argtypes = [wintypes.HWND]
user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
user32.SetForegroundWindow.argtypes = [wintypes.HWND]
user32.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
kernel32 = ctypes.windll.kernel32
kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
kernel32.OpenProcess.restype = wintypes.HANDLE
kernel32.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
kernel32.TerminateProcess.argtypes = [wintypes.HANDLE, wintypes.UINT]
kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
shell32 = ctypes.windll.shell32
shell32.CommandLineToArgvW.argtypes = [wintypes.LPCWSTR, ctypes.POINTER(ctypes.c_int)]
shell32.CommandLineToArgvW.restype = ctypes.POINTER(wintypes.LPWSTR)
kernel32.LocalFree.argtypes = [ctypes.c_void_p]

def command_arguments(command):
    count = ctypes.c_int()
    pointer = shell32.CommandLineToArgvW(command, ctypes.byref(count))
    if not pointer:
        return []
    try:
        return [pointer[index] for index in range(count.value)]
    finally:
        kernel32.LocalFree(pointer)

def profile_processes(profile):
    # Use Windows' built-in process inventory; no extra guest Python package.
    command = "[Console]::OutputEncoding=[System.Text.UTF8Encoding]::new(); "
    command += "Get-CimInstance Win32_Process -Filter \"Name = 'chrome.exe'\" | "
    command += "Select-Object ProcessId,ParentProcessId,CommandLine | ConvertTo-Json -Compress"
    raw = subprocess.check_output(['powershell.exe', '-NoProfile', '-NonInteractive',
                                   '-Command', command], encoding='utf-8', timeout=15)
    records = json.loads(raw) if raw.strip() else []
    records = [records] if isinstance(records, dict) else records
    owned = set()
    for record in records:
        for arg in command_arguments(record.get('CommandLine') or ''):
            if arg.lower().startswith('--user-data-dir='):
                value = arg.split('=', 1)[1].strip('"')
                if os.path.normcase(os.path.abspath(value)) == os.path.normcase(os.path.abspath(profile)):
                    owned.add(int(record['ProcessId']))
    while True:
        children = {int(record['ProcessId']) for record in records
                    if int(record.get('ParentProcessId', 0)) in owned}
        if children <= owned:
            break
        owned.update(children)
    return list(owned)

def profile_windows(profile):
    pids = set(profile_processes(profile))
    windows = []
    callback_type = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    @callback_type
    def collect(hwnd, _):
        pid = wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        if pid.value in pids and user32.IsWindowVisible(hwnd):
            windows.append(int(hwnd))
        return True
    user32.EnumWindows(collect, 0)
    return windows

def focus(hwnd, maximize=False):
    if not hwnd or not user32.IsWindow(hwnd):
        raise RuntimeError('Expected window is no longer available')
    previous = user32.GetForegroundWindow()
    foreground_thread = user32.GetWindowThreadProcessId(previous, None) if previous else 0
    current_thread = ctypes.windll.kernel32.GetCurrentThreadId()
    attached = foreground_thread and foreground_thread != current_thread
    if attached:
        user32.AttachThreadInput(current_thread, foreground_thread, True)
    try:
        user32.ShowWindow(hwnd, 3 if maximize else 9)
        user32.SetForegroundWindow(hwnd)
    finally:
        if attached:
            user32.AttachThreadInput(current_thread, foreground_thread, False)
    time.sleep(0.2)
    if user32.GetForegroundWindow() != hwnd:
        raise RuntimeError('Could not focus the expected window; refusing to type/click elsewhere')
'''


def windows_type_code(text, overwrite, enter):
    """Use Windows Unicode input instead of Linux apt commands or the clipboard."""
    return r'''
import ctypes
from ctypes import wintypes
import pyautogui
if OVERWRITE:
    pyautogui.hotkey('ctrl', 'a')
    pyautogui.press('backspace')
ULONG_PTR = ctypes.c_size_t
class KEYBDINPUT(ctypes.Structure):
    _fields_ = [('wVk', wintypes.WORD), ('wScan', wintypes.WORD),
                ('dwFlags', wintypes.DWORD), ('time', wintypes.DWORD), ('dwExtraInfo', ULONG_PTR)]
class MOUSEINPUT(ctypes.Structure):
    _fields_ = [('dx', wintypes.LONG), ('dy', wintypes.LONG), ('mouseData', wintypes.DWORD),
                ('dwFlags', wintypes.DWORD), ('time', wintypes.DWORD), ('dwExtraInfo', ULONG_PTR)]
class HARDWAREINPUT(ctypes.Structure):
    _fields_ = [('uMsg', wintypes.DWORD), ('wParamL', wintypes.WORD), ('wParamH', wintypes.WORD)]
class PAYLOAD(ctypes.Union):
    _fields_ = [('ki', KEYBDINPUT), ('mi', MOUSEINPUT), ('hi', HARDWAREINPUT)]
class INPUT(ctypes.Structure):
    _fields_ = [('type', wintypes.DWORD), ('payload', PAYLOAD)]
ctypes.windll.user32.SendInput.argtypes = [wintypes.UINT, ctypes.POINTER(INPUT), ctypes.c_int]
encoded = TEXT.encode('utf-16-le')
for offset in range(0, len(encoded), 2):
    codepoint = int.from_bytes(encoded[offset:offset+2], 'little')
    for flags in (4, 6):
        event = INPUT(type=1, payload=PAYLOAD(ki=KEYBDINPUT(0, codepoint, flags, 0, 0)))
        if ctypes.windll.user32.SendInput(1, ctypes.byref(event), ctypes.sizeof(INPUT)) != 1:
            raise RuntimeError('Windows rejected Unicode keyboard input')
if ENTER:
    pyautogui.press('enter')
'''.replace("OVERWRITE", repr(bool(overwrite))).replace("ENTER", repr(bool(enter))).replace("TEXT", repr(text))


class WindowsSearchEnv:
    def __init__(self, env):
        self.env = env
        self.previous_window = None
        self.previous_maximized = False
        self.profile = None

    def guest(self, code):
        result = self.env.controller.run_python_script(WIN32 + "\n" + code)
        if (not isinstance(result, dict) or result.get("status") != "success"
                or result.get("return_code", result.get("returncode", 0)) != 0):
            raise RuntimeError(f"Windows search command failed: {result}")
        for line in reversed(str(result.get("output", "")).splitlines()):
            if line.startswith(MARKER):
                return json.loads(line[len(MARKER):])
        raise RuntimeError("Windows search command did not return its result marker")

    @staticmethod
    def finish(expression):
        return f"\nprint({MARKER!r} + json.dumps({expression}))\n"

    def start(self):
        # Upstream expects start(); Arena already owns and has booted this VM.
        pass

    def reset(self, task_config):
        """Open the requested search URL, ignoring upstream's Linux VM setup."""
        if self.profile is not None:
            raise RuntimeError("A Windows search is already active")
        urls = [url for item in task_config.get("config", [])
                if item.get("type") == "chrome_open_tabs"
                for url in item.get("parameters", {}).get("urls_to_open", [])]
        if len(urls) != 1 or not urls[0].startswith("https://"):
            raise ValueError("Expected one HTTPS search URL")
        # Save state before launch so a later launch failure can still be cleaned up.
        state = self.guest("previous = user32.GetForegroundWindow()\n"
                           "result = {'previous': int(previous or 0), "
                           "'maximized': bool(user32.IsZoomed(previous)) if previous else False, "
                           "'profile': tempfile.mkdtemp(prefix='os_symphony_search_')}"
                           + self.finish("result"))
        self.previous_window, self.profile = state["previous"], state["profile"]
        self.previous_maximized = state.get("maximized", False)
        self.guest(f"profile = {self.profile!r}\nurl = {urls[0]!r}\n" + r'''
candidates = [Path(os.environ.get('PROGRAMFILES', 'C:/Program Files')) / 'Google/Chrome/Application/chrome.exe',
              Path(os.environ.get('PROGRAMFILES(X86)', 'C:/Program Files (x86)')) / 'Google/Chrome/Application/chrome.exe',
              Path(os.environ.get('LOCALAPPDATA', '')) / 'Google/Chrome/Application/chrome.exe']
chrome = next((str(path) for path in candidates if path.is_file()), None)
if chrome is None:
    raise RuntimeError('Google Chrome was not found in the Windows VM')
subprocess.Popen([chrome, '--user-data-dir=' + profile, '--no-first-run',
                  '--no-default-browser-check', '--new-window', url])
for _ in range(40):
    windows = profile_windows(profile)
    if windows:
        focus(windows[0], maximize=True)
        break
    time.sleep(0.25)
else:
    raise RuntimeError('Private search browser did not create a window')
''' + self.finish("{'ok': True}"))

    def _focus_code(self):
        if self.profile is None:
            raise RuntimeError("No active search browser")
        return (f"windows = profile_windows({self.profile!r})\n"
                "if not windows:\n    raise RuntimeError('Search browser was closed')\n"
                "focus(windows[0], maximize=True)\n")

    def _get_obs(self):
        self.guest(self._focus_code() + self.finish("{'ok': True}"))
        return self.env._get_obs()

    def step(self, action, pause):
        if action in {"DONE", "FAIL"}:
            raise ValueError("Search control actions must not terminate the benchmark")
        code = "" if action == "WAIT" else action
        # Search actions bypass the task step counter and never invoke env.reset().
        self.guest(self._focus_code() + code + f"\ntime.sleep({float(pause)!r})\n"
                   + self.finish("{'ok': True}"))
        return self._get_obs(), 0, False, {"source": "windows_search"}

    def close(self):
        if self.profile is None:
            return
        self.guest(f"profile = {self.profile!r}\nprevious = {self.previous_window!r}\n"
                   f"maximized = {self.previous_maximized!r}\n" + r'''
try:
    # Match by our unique profile, never by the name chrome.exe alone.
    owned = profile_processes(profile)
    for hwnd in profile_windows(profile):
        user32.PostMessageW(hwnd, 0x0010, 0, 0)
    time.sleep(1)
    for pid in owned:
        handle = kernel32.OpenProcess(0x100001, False, pid)
        if handle:
            try:
                if kernel32.WaitForSingleObject(handle, 200) == 258:
                    kernel32.TerminateProcess(handle, 0)
                    kernel32.WaitForSingleObject(handle, 1000)
            finally:
                kernel32.CloseHandle(handle)
    shutil.rmtree(profile, ignore_errors=True)
finally:
    if previous:
        focus(previous, maximize=maximized)
''' + self.finish("{'ok': True}"))
        self.profile, self.previous_window = None, None


def adapt_searcher(searcher, search_env):
    """Replace Linux-only typing and restore the task on success or failure."""
    original_search = searcher.search

    def search(self, *args, **kwargs):
        try:
            return original_search(*args, **kwargs)
        finally:
            search_env.close()

    def type_text(self, element_description=None, text="", overwrite=True, enter=False):
        """Type text into the search browser using Windows keyboard input."""
        prefix, coords = "", None
        if element_description is not None:
            x, y = self.grounder_agent.generate_coords(element_description, self.obs)
            coords = [x, y]
            prefix = f"import pyautogui\npyautogui.click({x!r}, {y!r})\n"
        code = prefix + windows_type_code(text, overwrite, enter)
        return (code, coords) if coords is not None else code

    type_text.is_searcher_agent_action = True
    searcher.type = types.MethodType(type_text, searcher)
    searcher.search = types.MethodType(search, searcher)
