import logging
from typing import Any, Dict, List, Union
from urllib.parse import unquote

logger = logging.getLogger("desktopenv.metrics.edge")

def check_edge_font_size(font_size, rule):
    """
    Check if the font size is as expected.
    """

    default_font_size = font_size['default_font_size']
    if rule['type'] == 'value':
        return 1. if default_font_size == rule['value'] else 0.
    elif rule['type'] == 'range':
        return 1. if rule['min'] <= default_font_size < rule['max'] else 0.
    else:
        raise TypeError(f"{rule['type']} not support yet!")

def check_edge_immersive_reader_state(state: Dict[str, Any], rule):
    """
    Check visible Microsoft Edge Immersive Reader UI state.

    Supported rule keys:
      - reader_mode_open: bool
      - line_focus_visible: bool
      - one_line_focus_visible: bool
      - one_line_focus_selected: bool
      - active_url_contains: string or list of strings that must all identify
        the active Reader source
    """
    if not state:
        return 0.

    required_url_parts = rule.get("active_url_contains", [])
    if isinstance(required_url_parts, str):
        required_url_parts = [required_url_parts]
    active_url = unquote(unquote(str(state.get("active_url", "")))).casefold()
    if any(str(part).casefold() not in active_url for part in required_url_parts):
        return 0.

    for key in [
        "reader_mode_open",
        "line_focus_visible",
        "one_line_focus_visible",
        "one_line_focus_selected",
    ]:
        if key in rule and bool(state.get(key)) != bool(rule[key]):
            return 0.
    return 1.
    
def is_url_shortcut_on_desktop(shortcuts: Dict[str, str], rule):
    """
    Check if the url shortcut is on the desktop.
    """
    if rule['type'] == 'url':
        for shortcut_path, shortcut_content in shortcuts.items():
            if rule['url_content'] in shortcut_content:
                return 1.
        return 0.
    else:
        raise TypeError(f"{rule['type']} not support yet!")
