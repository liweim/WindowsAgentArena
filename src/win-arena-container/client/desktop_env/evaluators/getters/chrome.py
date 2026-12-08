import json
import logging
import math
import os
import platform
import re
import sqlite3
import time
from urllib.parse import unquote
from typing import Dict, Any, List
from urllib.parse import urlparse, parse_qs

import lxml.etree
import requests
import websocket
from lxml.cssselect import CSSSelector
from lxml.etree import _Element
from playwright.sync_api import sync_playwright, expect
from pydrive.auth import GoogleAuth
from pydrive.drive import GoogleDrive, GoogleDriveFileList, GoogleDriveFile
from desktop_env.evaluators.metrics.utils import compare_urls

import LnkParse3
from io import BytesIO, StringIO
from contextlib import redirect_stdout

_accessibility_ns_map = {
    "st": "uri:deskat:state.at-spi.gnome.org",
    "attr": "uri:deskat:attributes.at-spi.gnome.org",
    "cp": "uri:deskat:component.at-spi.gnome.org",
    "doc": "uri:deskat:document.at-spi.gnome.org",
    "docattr": "uri:deskat:attributes.document.at-spi.gnome.org",
    "txt": "uri:deskat:text.at-spi.gnome.org",
    "val": "uri:deskat:value.at-spi.gnome.org",
    "act": "uri:deskat:action.at-spi.gnome.org"
}

logger = logging.getLogger("desktopenv.getters.chrome")


def _wait_for_cdp_ready(
        remote_debugging_url: str,
        attempts: int = 5,
        retry_delay_seconds: float = 2,
) -> None:
    """Wait until the CDP version endpoint returns a usable websocket URL."""
    version_url = f"{remote_debugging_url.rstrip('/')}/json/version"
    last_error = None
    for attempt in range(attempts):
        try:
            response = requests.get(version_url, timeout=3)
            response.raise_for_status()
            version_info = response.json()
            if version_info.get("webSocketDebuggerUrl"):
                return
            last_error = RuntimeError(
                "CDP version response has no webSocketDebuggerUrl"
            )
        except (requests.RequestException, ValueError) as exc:
            last_error = exc

        if attempt < attempts - 1:
            logger.warning(
                "CDP health check attempt %s/%s failed; retrying: %s",
                attempt + 1,
                attempts,
                last_error,
            )
            time.sleep(retry_delay_seconds)

    raise RuntimeError(
        f"CDP endpoint did not become ready at {version_url}: {last_error}"
    ) from last_error

"""
WARNING: 
1. Functions from this script assume that no account is registered on Chrome, otherwise the default file path needs to be changed.
2. The functions are not tested on Windows and Mac, but they should work.
"""


def _get_windows_chrome_paths(env, *relative_parts: str) -> List[str]:
    """Return existing Chrome profile paths, newest first.

    WinArena installs Chrome for Testing, while some CDP tasks use an explicit
    temporary user-data directory. Keep ordinary Chrome in the candidates for
    compatibility with older images.
    """
    script = f"""
import glob
import json
import os

relative_parts = {relative_parts!r}
local_app_data = os.environ.get("LOCALAPPDATA", "")
user_data_dirs = glob.glob(os.path.join(local_app_data, "Google", "Chrome*", "User Data"))
user_data_dirs.extend([
    r"C:\\Temp\\winarena-chrome-user-data",
    r"C:\\Temp\\winarena-chrome-debug",
])
paths = [os.path.join(root, *relative_parts) for root in dict.fromkeys(user_data_dirs)]
existing = [path for path in paths if os.path.exists(path)]
existing.sort(key=os.path.getmtime, reverse=True)
if not existing:
    existing = [os.path.join(
        local_app_data, "Google", "Chrome for Testing", "User Data", *relative_parts
    )]
print(json.dumps(existing))
"""
    response = env.controller.execute_python_command(script)
    try:
        return json.loads(response["output"].strip())
    except (KeyError, TypeError, json.JSONDecodeError) as exc:
        logger.error("Failed to discover Windows Chrome profile paths: %s", exc)
        return []


def _get_windows_chrome_path(env, *relative_parts: str) -> str:
    paths = _get_windows_chrome_paths(env, *relative_parts)
    return paths[0] if paths else ""


def get_info_from_website(env, config: Dict[Any, Any]) -> Any:
    """ Get information from a website. Especially useful when the information may be updated through time.
    Args:
        env (Any): The environment object.
        config (Dict[Any, Any]): The configuration dictionary.
            - url (str): The URL of the website to visit
            - infos (List[Dict[str, str]]): The list of information to be extracted from the website. Each dictionary contains:
                - action (str): chosen from 'inner_text', 'attribute', 'click_and_inner_text', 'click_and_attribute', etc., concretely,
                    - inner_text: extract the inner text of the element specified by the selector
                    - attribute: extract the attribute of the element specified by the selector
                    - click_and_inner_text: click elements following the selector and then extract the inner text of the last element
                    - click_and_attribute: click elements following the selector and then extract the attribute of the last element
                - selector (Union[str, List[str]]): The CSS selector(s) of the element(s) to be extracted.
                - attribute (str): optional for 'attribute' and 'click_and_attribute', the attribute to be extracted.
            - backups (Any): The backup information to be returned if the extraction fails.
    """
    try:
        host = env.vm_ip
        port = 9222  # fixme: this port is hard-coded, need to be changed from config file
        remote_debugging_url = f"http://{host}:{port}"
        with sync_playwright() as p:
            # connect to remote Chrome instance
            try:
                browser = p.chromium.connect_over_cdp(remote_debugging_url)
            except Exception as e:
                # If the connection fails (e.g., the agent close the browser instance), start a new browser instance
                app = 'chromium' if 'arm' in platform.machine() else 'google-chrome'
                payload = json.dumps({"command": [
                    app,
                    "--remote-debugging-port=1337"
                ], "shell": False})
                headers = {"Content-Type": "application/json"}
                requests.post("http://" + host + ":5000/setup" + "/launch", headers=headers, data=payload)
                time.sleep(5)
                browser = p.chromium.connect_over_cdp(remote_debugging_url)

            page = browser.contexts[0].new_page()
            page.goto(config["url"])
            page.wait_for_load_state('load')
            infos = []
            for info_dict in config.get('infos', []):
                if page.url != config["url"]:
                    page.goto(config["url"])
                    page.wait_for_load_state('load')
                action = info_dict.get('action', 'inner_text')
                if action == "inner_text":
                    ele = page.wait_for_selector(info_dict['selector'], state='attached', timeout=10000)
                    infos.append(ele.inner_text())
                elif action == "attribute":
                    ele = page.wait_for_selector(info_dict['selector'], state='attached', timeout=10000)
                    infos.append(ele.get_attribute(info_dict['attribute']))
                elif action == 'click_and_inner_text':
                    for idx, sel in enumerate(info_dict['selector']):
                        if idx != len(info_dict['selector']) - 1:
                            link = page.wait_for_selector(sel, state='attached', timeout=10000)
                            link.click()
                            page.wait_for_load_state('load')
                        else:
                            ele = page.wait_for_selector(sel, state='attached', timeout=10000)
                            infos.append(ele.inner_text())
                elif action == 'click_and_attribute':
                    for idx, sel in enumerate(info_dict['selector']):
                        if idx != len(info_dict['selector']) - 1:
                            link = page.wait_for_selector(sel, state='attached', timeout=10000)
                            link.click()
                            page.wait_for_load_state('load')
                        else:
                            ele = page.wait_for_selector(sel, state='attached')
                            infos.append(ele.get_attribute(info_dict['attribute']))
                else:
                    raise NotImplementedError(f'The action {action} is not supported yet.')
        return infos
    except Exception as e:
        logger.error(f'[ERROR]: failed to obtain information from the website: {config["url"]}. Use backup results instead.')
        return config.get('backups', None)


# The following ones just need to load info from the files of software, no need to connect to the software
def get_default_search_engine(env, config: Dict[str, str]):
    os_type = env.vm_platform
    if os_type == 'Windows':
        preference_file_path = _get_windows_chrome_path(env, 'Default', 'Preferences')
    elif os_type == 'Darwin':
        preference_file_path = env.controller.execute_python_command(
            "import os; print(os.path.join(os.getenv('HOME'), 'Library/Application Support/Google/Chrome/Default/Preferences'))")[
            'output'].strip()
    elif os_type == 'Linux':
        if "arm" in platform.machine():
            raise NotImplementedError
        else:
            preference_file_path = env.controller.execute_python_command(
                "import os; print(os.path.join(os.getenv('HOME'), '.config/google-chrome/Default/Preferences'))")[
                'output'].strip()
    else:
        raise Exception('Unsupported operating system')

    try:
        content = env.controller.get_file(preference_file_path)
        data = json.loads(content)

        # Windows fix (default_search_provider_data is missing on Windows)
        # GUID reference: 
        # https://chromium.googlesource.com/chromium/src/+/8aca664983590de953a8785d88151bddc91c170c/components/test/data/web_database/version_82.sql
        engine_guids = {
            '485bf7d3-0215-45af-87dc-538868000001': 'Google',
            '485bf7d3-0215-45af-87dc-538868000003': 'Bing',
            '485bf7d3-0215-45af-87dc-538868000002': 'Yahoo!',
            '485bf7d3-0215-45af-87dc-538868000092': 'DuckDuckGo'
        }
        search_engine = engine_guids.get(data.get('default_search_provider', {}).get('guid'))
        if not search_engine: # fallback
            search_engine = data.get('default_search_provider_data', {}).get('template_url_data', {}).get('short_name',
                                                                                                      'Google')
        return search_engine
    except Exception as e:
        logger.error(f"Error: {e}")
        return "Google"


def get_cookie_data(env, config: Dict[str, str]):
    """
    Get the cookies from the Chrome browser.
    Assume the cookies are stored in the default location, not encrypted and not large in size.
    Args:
        env (Any): The environment object.
        config (Dict[Any, Any]): The configuration dictionary.
            - user_data_dir (str): optional, for using a specific user data directory for the browser
    """
    os_type = env.vm_platform
    if 'user_data_dir' in config:
        assert not '\\' in config['user_data_dir'], 'user_data_dir cannot contain backslash' # maybe sanitize user_data_dir
        assert not '\'' in config['user_data_dir'], 'user_data_dir cannot contain single backticks'
        chrome_cookie_file_path = env.controller.execute_python_command(
            f"import os; print(os.path.join(os.path.expandvars('{config['user_data_dir']}'), 'Default/Network/Cookies'))"
        )['output'].strip()
    else:
        if os_type == 'Windows':
            chrome_cookie_file_path = _get_windows_chrome_path(env, 'Default', 'Network', 'Cookies')
        elif os_type == 'Darwin':
            chrome_cookie_file_path = env.controller.execute_python_command(
                "import os; print(os.path.join(os.getenv('HOME'), 'Library/Application Support/Google/Chrome/Default/Cookies'))")[
                'output'].strip()
        elif os_type == 'Linux':
            if "arm" in platform.machine():
                raise NotImplementedError
            else:
                chrome_cookie_file_path = env.controller.execute_python_command(
                    "import os; print(os.path.join(os.getenv('HOME'), '.config/google-chrome/Default/Cookies'))")[
                    'output'].strip()
        else:
            raise Exception('Unsupported operating system')

    try:
        content = env.controller.get_file(chrome_cookie_file_path)
        _path = os.path.join(env.cache_dir, config["dest"])

        with open(_path, "wb") as f:
            f.write(content)

        conn = sqlite3.connect(_path)
        cursor = conn.cursor()

        # Query to check for cookies
        cursor.execute("SELECT * FROM cookies")
        cookies = cursor.fetchall()
        return cookies
    except Exception as e:
        logger.error(f"Error: {e}")
        return None


def get_history(env, config: Dict[str, str]):
    os_type = env.vm_platform
    if os_type == 'Windows':
        chrome_history_path = _get_windows_chrome_path(env, 'Default', 'History')
    elif os_type == 'Darwin':
        chrome_history_path = env.controller.execute_python_command(
            """import os; print(os.path.join(os.getenv('HOME'), "Library", "Application Support", "Google", "Chrome", "Default", "History"))""")[
            'output'].strip()
    elif os_type == 'Linux':
        if "arm" in platform.machine():
            raise NotImplementedError
        else:
            chrome_history_path = env.controller.execute_python_command(
                "import os; print(os.path.join(os.getenv('HOME'), '.config', 'google-chrome', 'Default', 'History'))")[
                'output'].strip()
    else:
        raise Exception('Unsupported operating system')

    try:
        content = env.controller.get_file(chrome_history_path)
        _path = os.path.join(env.cache_dir, config["dest"])

        with open(_path, "wb") as f:
            f.write(content)

        conn = sqlite3.connect(_path)
        cursor = conn.cursor()

        # Query to check for OpenAI cookies
        cursor.execute("SELECT url, title, last_visit_time FROM urls")
        history_items = cursor.fetchall()
        return history_items
    except Exception as e:
        logger.error(f"Error: {e}")
        return None


def get_enabled_experiments(env, config: Dict[str, str]):
    os_type = env.vm_platform
    if os_type == 'Windows':
        preference_file_path = _get_windows_chrome_path(env, 'Local State')
    elif os_type == 'Darwin':
        preference_file_path = env.controller.execute_python_command(
            "import os; print(os.path.join(os.getenv('HOME'), 'Library/Application Support/Google/Chrome/Local State'))")[
            'output'].strip()
    elif os_type == 'Linux':
        if "arm" in platform.machine():
            raise NotImplementedError
        else:
            preference_file_path = env.controller.execute_python_command(
                "import os; print(os.path.join(os.getenv('HOME'), '.config/google-chrome/Local State'))")[
                'output'].strip()
    else:
        raise Exception('Unsupported operating system')

    try:
        content = env.controller.get_file(preference_file_path)
        data = json.loads(content)

        # The path within the JSON data to the default search engine might vary
        enabled_labs_experiments = data.get('browser', {}).get('enabled_labs_experiments', [])
        return enabled_labs_experiments
    except Exception as e:
        logger.error(f"Error: {e}")
        return []


def get_profile_name(env, config: Dict[str, str]):
    """
    Get the username from the Chrome browser.
    Assume the cookies are stored in the default location, not encrypted and not large in size.
    """
    os_type = env.vm_platform
    if os_type == 'Windows':
        preference_file_path = _get_windows_chrome_path(env, 'Default', 'Preferences')
    elif os_type == 'Darwin':
        preference_file_path = env.controller.execute_python_command(
            "import os; print(os.path.join(os.getenv('HOME'), 'Library/Application Support/Google/Chrome/Default/Preferences'))")[
            'output'].strip()
    elif os_type == 'Linux':
        if "arm" in platform.machine():
            raise NotImplementedError
        else:
            preference_file_path = env.controller.execute_python_command(
                "import os; print(os.path.join(os.getenv('HOME'), '.config/google-chrome/Default/Preferences'))")[
                'output'].strip()
    else:
        raise Exception('Unsupported operating system')

    try:
        content = env.controller.get_file(preference_file_path)
        data = json.loads(content)

        # The path within the JSON data to the default search engine might vary
        profile_name = data.get('profile', {}).get('name', None)
        return profile_name
    except Exception as e:
        logger.error(f"Error: {e}")
        return None


def get_chrome_language(env, config: Dict[str, str]):
    os_type = env.vm_platform
    if os_type == 'Windows':
        preference_file_path = _get_windows_chrome_path(env, 'Local State')
    elif os_type == 'Darwin':
        preference_file_path = env.controller.execute_python_command(
            "import os; print(os.path.join(os.getenv('HOME'), 'Library/Application Support/Google/Chrome/Local State'))")[
            'output'].strip()
    elif os_type == 'Linux':
        if "arm" in platform.machine():
            raise NotImplementedError
        else:
            preference_file_path = env.controller.execute_python_command(
                "import os; print(os.path.join(os.getenv('HOME'), '.config/google-chrome/Local State'))")[
                'output'].strip()
    else:
        raise Exception('Unsupported operating system')

    try:
        content = env.controller.get_file(preference_file_path)
        data = json.loads(content)

        # The path within the JSON data to the default search engine might vary
        enabled_labs_experiments = data.get('intl', {}).get('app_locale', "en-US")
        return enabled_labs_experiments
    except Exception as e:
        logger.error(f"Error: {e}")
        return "en-US"


def get_chrome_font_size(env, config: Dict[str, str]):
    os_type = env.vm_platform
    if os_type == 'Windows':
        preference_file_path = _get_windows_chrome_path(env, 'Default', 'Preferences')
    elif os_type == 'Darwin':
        preference_file_path = env.controller.execute_python_command(
            "import os; print(os.path.join(os.getenv('HOME'), 'Library/Application Support/Google/Chrome/Default/Preferences'))")[
            'output'].strip()
    elif os_type == 'Linux':
        if "arm" in platform.machine():
            raise NotImplementedError
        else:
            preference_file_path = env.controller.execute_python_command(
                "import os; print(os.path.join(os.getenv('HOME'), '.config/google-chrome/Default/Preferences'))")[
                'output'].strip()
    else:
        raise Exception('Unsupported operating system')

    try:
        content = env.controller.get_file(preference_file_path)
        data = json.loads(content)

        # The path within the JSON data to the default search engine might vary
        search_engine = data.get('webkit', {}).get('webprefs', {
            "default_fixed_font_size": 13,
            "default_font_size": 16,
            "minimum_font_size": 13
        })
        return search_engine
    except Exception as e:
        logger.error(f"Error: {e}")
        return {
            "default_fixed_font_size": 13,
            "default_font_size": 16
        }


def get_bookmarks(env, config: Dict[str, str]):
    os_type = env.vm_platform
    if os_type == 'Windows':
        preference_file_path = _get_windows_chrome_path(env, 'Default', 'Bookmarks')
    elif os_type == 'Darwin':
        preference_file_path = env.controller.execute_python_command(
            "import os; print(os.path.join(os.getenv('HOME'), 'Library/Application Support/Google/Chrome/Default/Bookmarks'))")[
            'output'].strip()
    elif os_type == 'Linux':
        if "arm" in platform.machine():
            raise NotImplementedError
        else:
            preference_file_path = env.controller.execute_python_command(
                "import os; print(os.path.join(os.getenv('HOME'), '.config/google-chrome/Default/Bookmarks'))")[
                'output'].strip()
    else:
        raise Exception('Unsupported operating system')

    if not preference_file_path:
        return {}
    content = env.controller.get_file(preference_file_path)
    if not content:
        logger.warning("Bookmarks file unavailable: %s", preference_file_path)
        return {}
    try:
        data = json.loads(content)
        bookmarks = data.get('roots', {}) if isinstance(data, dict) else {}
        if not isinstance(bookmarks, dict):
            logger.warning("Unexpected bookmark roots type: %s", type(bookmarks).__name__)
            return {}
    except (TypeError, ValueError) as exc:
        logger.warning("Unable to decode bookmarks: %s", exc)
        return {}
    if config.get("require_bar_visible", False):
        try:
            preferences_path = os.path.join(os.path.dirname(preference_file_path), 'Preferences')
            # VM paths can use Windows separators on a Linux evaluator host.
            if "\\" in preference_file_path:
                preferences_path = preference_file_path.rsplit("\\", 1)[0] + "\\Preferences"
            preferences = json.loads(env.controller.get_file(preferences_path))
            if preferences.get('bookmark_bar', {}).get('show_on_all_tabs') is not True:
                return {}
        except (TypeError, ValueError, OSError, AttributeError) as exc:
            logger.warning("Unable to verify bookmark bar visibility: %s", exc)
            return {}
    return bookmarks


# todo: move this to the main.py
def get_extensions_installed_from_shop(env, config: Dict[str, str]):
    """Find the Chrome extensions directory based on the operating system."""
    os_type = env.vm_platform
    if os_type == 'Windows':
        chrome_extension_dir = _get_windows_chrome_path(env, 'Default', 'Extensions')
    elif os_type == 'Darwin':  # macOS
        chrome_extension_dir = env.controller.execute_python_command(
            """os.path.expanduser('~') + '/Library/Application Support/Google/Chrome/Default/Extensions/'""")[
            'output'].strip()
    elif os_type == 'Linux':
        if "arm" in platform.machine():
            raise NotImplementedError
        else:
            chrome_extension_dir = env.controller.execute_python_command(
                """os.path.expanduser('~') + '/.config/google-chrome/Default/Extensions/'""")['output'].strip()
    else:
        raise Exception('Unsupported operating system')

    manifests = []
    for extension_id in os.listdir(chrome_extension_dir):
        extension_path = os.path.join(chrome_extension_dir, extension_id)
        if os.path.isdir(extension_path):
            # Iterate through version-named subdirectories
            for version_dir in os.listdir(extension_path):
                version_path = os.path.join(extension_path, version_dir)
                manifest_path = os.path.join(version_path, 'manifest.json')
                if os.path.isfile(manifest_path):
                    with open(manifest_path, 'r') as file:
                        try:
                            manifest = json.load(file)
                            manifests.append(manifest)
                        except json.JSONDecodeError:
                            logger.error(f"Error reading {manifest_path}")
    return manifests


# The following ones require Playwright to be installed on the target machine, and the chrome needs to be pre-config on
# port info to allow remote debugging, see README.md for details

# def get_page_info(env, config: Dict[str, str]):
#     """ Get information from a website. 
#     Args:
#         env (Any): The environment object.
#         config (Dict[Any, Any]): The configuration dictionary.
#             - url (str): The URL of the website to visit
#             - load_state (str): The playwright load state to wait for. Can be 'load' or 'domcontentloaded'
#     """
    
#     host = env.vm_ip
#     port = 9222  # fixme: this port is hard-coded, need to be changed from config file
#     url = config["url"]
#     load_state = config.get('load_state', 'load')

#     remote_debugging_url = f"http://{host}:{port}"
#     with sync_playwright() as p:
#         # connect to remote Chrome instance
#         try:
#             browser = p.chromium.connect_over_cdp(remote_debugging_url)
#         except Exception as e:
#             # If the connection fails, start a new browser instance
#             platform.machine()
#             if "arm" in platform.machine():
#                 # start a new browser instance if the connection fails
#                 payload = json.dumps({"command": [
#                     "chromium",
#                     "--remote-debugging-port=1337"
#                 ], "shell": False})
#             else:
#                 payload = json.dumps({"command": [
#                     "google-chrome",
#                     "--remote-debugging-port=1337"
#                 ], "shell": False})

#             headers = {"Content-Type": "application/json"}
#             requests.post("http://" + host + ":5000/setup" + "/launch", headers=headers, data=payload)
#             time.sleep(5)
#             browser = p.chromium.connect_over_cdp(remote_debugging_url)

#         page = browser.contexts[0].new_page()
#         page.goto(url)

#         try:
#             # Wait for the page to finish loading, this prevents the "execution context was destroyed" issue
#             page.wait_for_load_state(load_state)  # Wait for the 'load' event to complete
#             title = page.title()
#             url = page.url
#             page_info = {'title': title, 'url': url, 'content': page.content()}
#             print("page_info: ", page_info)
#         except TimeoutError:
#             # If page loading times out, catch the exception and store the current information in the list
#             page_info = {'title': 'Load timeout', 'url': page.url, 'content': page.content()}
#         except Exception as e:
#             # Catch other potential exceptions that might occur while reading the page title
#             print(f'Error: {e}')
#             page_info = {'title': 'Error encountered', 'url': page.url, 'content': page.content()}   

#         browser.close()
#         return page_info

def get_page_info(env, config: Dict[str, str]):
    host = env.vm_ip
    port = 9222
    expected_url = config["url"]
    load_state = config.get("load_state", "load")

    remote_debugging_url = f"http://{host}:{port}"

    with sync_playwright() as p:
        _wait_for_cdp_ready(remote_debugging_url)
        # Chrome and the 9222 -> 1337 proxy can briefly be unavailable while
        # settling. Retry transient 502/timeout failures before failing the
        # metric outright.
        for attempt in range(3):
            try:
                browser = p.chromium.connect_over_cdp(
                    remote_debugging_url, timeout=15000
                )
                break
            except Exception:
                if attempt == 2:
                    raise
                logger.warning(
                    "CDP connection attempt %s/3 failed; retrying",
                    attempt + 1,
                )
                time.sleep(2 * (attempt + 1))

        context = browser.contexts[0]

        # Find the existing page instead of creating a new one
        page = None

        for existing_page in context.pages:
            if existing_page.url.startswith(expected_url):
                page = existing_page
                break

        if page is None:
            print(f"No existing page found for {expected_url}")
            return {
                "title": "",
                "url": "",
                "content": ""
            }

        try:
            page.wait_for_load_state(load_state)

            page_info = {
                "title": page.title(),
                "url": page.url,
                "content": page.content()
            }

            print("page_info:", page_info)
            return page_info

        except Exception as e:
            print(f"Error getting page info: {e}")
            return {
                "title": "",
                "url": page.url,
                "content": page.content()
            }

def get_open_tabs_info(env, config: Dict[str, str]):
    host = env.vm_ip
    port = 9222  # fixme: this port is hard-coded, need to be changed from config file

    remote_debugging_url = f"http://{host}:{port}"
    with sync_playwright() as p:
        # connect to remote Chrome instance
        try:
            browser = p.chromium.connect_over_cdp(remote_debugging_url)
        except Exception as e:
            # If the connection fails, start a new browser instance
            platform.machine()
            if "arm" in platform.machine():
                # start a new browser instance if the connection fails
                payload = json.dumps({"command": [
                    "chromium",
                    "--remote-debugging-port=1337"
                ], "shell": False})
            else:
                payload = json.dumps({"command": [
                    "google-chrome",
                    "--remote-debugging-port=1337"
                ], "shell": False})

            headers = {"Content-Type": "application/json"}
            requests.post("http://" + host + ":5000/setup" + "/launch", headers=headers, data=payload)
            time.sleep(5)
            try:
                browser = p.chromium.connect_over_cdp(remote_debugging_url)
            except Exception as e:
                return []

        tabs_info = []
        for context in browser.contexts:
            for page in context.pages:
                try:
                    # Wait for the page to finish loading, this prevents the "execution context was destroyed" issue
                    page.wait_for_load_state('networkidle')  # Wait for the 'load' event to complete
                    title = page.title()
                    url = page.url
                    tabs_info.append({'title': title, 'url': url})
                except TimeoutError:
                    # If page loading times out, catch the exception and store the current information in the list
                    tabs_info.append({'title': 'Load timeout', 'url': page.url})
                except Exception as e:
                    # Catch other potential exceptions that might occur while reading the page title
                    print(f'Error: {e}')
                    tabs_info.append({'title': 'Error encountered', 'url': page.url})

        browser.close()
        return tabs_info


def get_active_url_from_accessTree(env, config):
    """
        Playwright cannot get the url of active tab directly, 
        so we need to use accessibility tree to get the active tab info.
        This function is used to get the active tab url from the accessibility tree.
        config: 
            Dict[str, str]{
                # we no longer need to specify the xpath or selectors, since we will use defalut value
                # 'xpath': 
                #     the same as in metrics.general.accessibility_tree.
                # 'selectors': 
                #     the same as in metrics.general.accessibility_tree.
                'goto_prefix':
                    the prefix you want to add to the beginning of the url to be opened, default is "https://",
                    (the url we get from accTree does not have prefix)
                ...(other keys, not used in this function)
        }
        Return
            url: str
    """
    
    # Determine the correct a11y backend & selector based on OS and system architecture
    selector = None
    selector_string = None
    backend = None
    arch = platform.machine()
    os_name = env.vm_platform
    print(f"Your OS is: {os_name}")
    print(f"Your architecture is: {arch}")
    if os_name == 'Windows':
        backend = 'uia'
        selector_string = "chrome_widgetwin_1 [name=Address\\ and\\ search\\ bar]"
    else:
        if "arm" in arch:
            selector_string = "application[name=Chromium] entry[name=Address\\ and\\ search\\ bar]"
        else:
            selector_string = "application[name=Google\\ Chrome] entry[name=Address\\ and\\ search\\ bar]"
    
    
    # Ensure the controller and its method are accessible and return a valid result
    if hasattr(env, 'controller') and callable(getattr(env.controller, 'get_accessibility_tree', None)):
        accessibility_tree = env.controller.get_accessibility_tree(backend=backend)
        if accessibility_tree is None:
            print("Failed to get the accessibility tree.")
            return None
    else:
        print("Controller or method 'get_accessibility_tree' not found.")
        return None

    logger.debug("AT@eval: %s", accessibility_tree)

    at = None
    try:
        at = lxml.etree.fromstring(accessibility_tree)
    except ValueError as e:
        logger.error(f"Error parsing accessibility tree: {e}")
        return None

    try:
        selector = CSSSelector(selector_string, namespaces=_accessibility_ns_map)
    except Exception as e:
        logger.error(f"Failed to parse the selector for active tab URL: {e}")
        return None

    elements = selector(at) if selector else []
    if not elements:
        print("No elements found.")
        return None
    
    text = None
    if os_name == 'Windows':
        text = elements[-1].attrib['{uri:deskat:value.at-spi.gnome.org}value']
    else:
        text = elements[-1].text
        
    if not text:
        print("No text found in the latest element.")
        return None

    # Use a default prefix if 'goto_prefix' is not specified in the config
    goto_prefix = config.get("goto_prefix", "https://")

    active_tab_url = f"{goto_prefix}{text}"
    print(f"Active tab url now: {active_tab_url}")
    return active_tab_url


def get_active_tab_info(env, config: Dict[str, str]):
    """
    This function is used to get all info about active tab.
    Warning! This function will reload the target-url page
    If the tartget url has cache or cookie, this function may reload to another page.
    If you have tested the url will not pop up to another page (check in incongnito mode yourself first),
    you can use this function.
    config: Dict[str, str]{
        # Keys used in get_active_url_from_accessTree: "xpath", "selectors"
    }
    """
    active_tab_url = get_active_url_from_accessTree(env, config)
    if active_tab_url is None:
        logger.error("Failed to get the url of active tab")
        return None
    host = env.vm_ip
    port = 9222  # fixme: this port is hard-coded, need to be changed from config file

    remote_debugging_url = f"http://{host}:{port}"

    with sync_playwright() as p:
        # connect to remote Chrome instance, since it is supposed to be the active one, we won't start a new one if failed
        try:
            browser = p.chromium.connect_over_cdp(remote_debugging_url)
        except Exception as e:
            return None
        active_tab_info = {}
        # go to the target URL page
        page = browser.new_page()
        try:
            page.goto(active_tab_url)
        except Exception as e:  
            logger.error("Failed to go to the target URL page: %s", str(e))  
            return None  
        page.wait_for_load_state('load')  # Wait for the 'load' event to complete
        active_tab_info = {
            'title': page.title(),
            'url': page.url,
            'content': page.content()  # get the HTML content of the page
        }
        print(active_tab_info)

        browser.close()
        # print("active_tab_title: {}".format(active_tab_info.get('title', 'None')))
        # print("active_tab_url: {}".format(active_tab_info.get('url', 'None')))
        # print("active_tab_content: {}".format(active_tab_info.get('content', 'None')))
        return active_tab_info


def get_youtube_captions_enabled(env, config: Dict[str, str]):
    host = env.vm_ip
    port = 9222  # fixme: this port is hard-coded, need to be changed from config file
    remote_debugging_url = f"http://{host}:{port}"
    url = config.get("url", "")
    url_prefix = config.get("url_prefix", "https://www.youtube.com/watch")

    script = """async () => {
        const sleep = ms => new Promise(resolve => setTimeout(resolve, ms));
        for (let i = 0; i < 20; i++) {
            const button = document.querySelector('.ytp-subtitles-button');
            if (button) {
                const title = (button.getAttribute('title') || '').toLowerCase();
                const ariaPressed = button.getAttribute('aria-pressed');
                const isEnabled = ariaPressed === 'true'
                    || button.classList.contains('ytp-button-active')
                    || title.includes('turn off');
                return isEnabled ? 'true' : 'false';
            }
            await sleep(500);
        }
        return 'false';
    }"""

    with sync_playwright() as p:
        try:
            browser = p.chromium.connect_over_cdp(remote_debugging_url)
        except Exception as e:
            logger.error("Failed to connect to Chrome for YouTube captions check: %s", e)
            return "false"

        target_page = None
        created_page = False
        context = browser.contexts[0] if browser.contexts else None
        if context is None:
            return "false"

        for browser_context in browser.contexts:
            for page in browser_context.pages:
                if page.url.startswith(url_prefix):
                    target_page = page
                    context = browser_context
                    break
            if target_page:
                break

        if not target_page and url:
            target_page = context.new_page()
            created_page = True
            try:
                target_page.goto(url, timeout=60000)
            except Exception as e:
                logger.warning("Opening %s for YouTube captions check failed: %s", url, e)
                target_page.close()
                return "false"

        if not target_page:
            logger.warning("No YouTube tab matched URL prefix: %s", url_prefix)
            return "false"

        try:
            target_page.wait_for_load_state("domcontentloaded", timeout=30000)
            result = target_page.evaluate(script)
            if created_page:
                target_page.close()
            return result
        except Exception as e:
            logger.warning("Failed to check YouTube captions on %s: %s", target_page.url, e)
            if created_page:
                target_page.close()
            return "false"


def get_active_tab_contains_text(env, config: Dict[str, Any]):
    config = {"goto_prefix": "https://", **config}
    active_tab_url = get_active_url_from_accessTree(env, config)
    if not isinstance(active_tab_url, str):
        logger.error("active_tab_url is not a string")
        return "false"

    expected_url = config.get("url", "")
    url_contains = config.get("url_contains", "")
    expected_text = config.get("expected_text", "")
    timeout = int(config.get("timeout", 30000))
    if expected_url and not compare_urls(expected_url, active_tab_url):
        logger.info("Active tab URL does not match expected URL '%s': %s", expected_url, active_tab_url)
        return "false"
    if url_contains and url_contains not in active_tab_url:
        logger.info("Active tab URL does not contain expected text '%s': %s", url_contains, active_tab_url)
        return "false"
    if not expected_text:
        logger.error("expected_text is required")
        return "false"

    host = env.vm_ip
    port = 9222  # fixme: this port is hard-coded, need to be changed from config file
    remote_debugging_url = f"http://{host}:{port}"
    script = """async expectedText => {
        const sleep = ms => new Promise(resolve => setTimeout(resolve, ms));
        const containsText = () => {
            const bodyText = document.body ? document.body.innerText : '';
            if (bodyText && bodyText.includes(expectedText)) return true;
            for (const frame of document.querySelectorAll('iframe')) {
                try {
                    const frameText = frame.contentDocument && frame.contentDocument.body
                        ? frame.contentDocument.body.innerText
                        : '';
                    if (frameText && frameText.includes(expectedText)) return true;
                } catch (e) {}
            }
            return false;
        };
        for (let i = 0; i < 30; i++) {
            if (containsText()) return 'true';
            await sleep(1000);
        }
        return 'false';
    }"""

    with sync_playwright() as p:
        try:
            browser = p.chromium.connect_over_cdp(remote_debugging_url)
        except Exception as e:
            logger.error("Failed to connect to Chrome for active tab text check: %s", e)
            return "false"

        for context in browser.contexts:
            for page in context.pages:
                if unquote(page.url) == unquote(active_tab_url):
                    try:
                        page.wait_for_load_state("domcontentloaded", timeout=timeout)
                        return page.evaluate(script, expected_text)
                    except Exception as e:
                        logger.warning("Failed to check active tab text on %s: %s", page.url, e)
                        return "false"

    logger.warning("No open Chrome tab matched active tab URL: %s", active_tab_url)
    return "false"


def get_google_maps_state(env, config: Dict[str, Any]):
    host = env.vm_ip
    port = 9222  # fixme: this port is hard-coded, need to be changed from config file
    remote_debugging_url = f"http://{host}:{port}"
    mode = config.get("mode", "")
    required_text = config.get("required_text", [])
    travel_modes = config.get("travel_modes", [])
    if isinstance(required_text, str):
        required_text = [required_text]
    if isinstance(travel_modes, str):
        travel_modes = [travel_modes]

    script = """({mode, requiredText, travelModes}) => {
        const url = decodeURIComponent(window.location.href);
        const normalizedUrl = url.replace(/\\+/g, ' ');
        const bodyText = document.body ? document.body.innerText : '';
        const haystack = `${normalizedUrl}\\n${document.title}\\n${bodyText}`;
        const normalizedHaystack = haystack.toLowerCase();
        const hasAllText = requiredText.every(text => {
            const alternatives = Array.isArray(text) ? text : [text];
            return alternatives.some(item => normalizedHaystack.includes(String(item).toLowerCase()));
        });
        if (!url.includes('google.') || !url.includes('/maps')) return 'false';
        if (!hasAllText) return 'false';

        if (mode === 'street_view') {
            const streetViewUrl = /\\/maps\\/@[^/]*,3a/.test(url)
                || url.includes('!3m') && url.includes('!1e1');
            return streetViewUrl ? 'true' : 'false';
        }

        if (mode === 'directions' || mode.startsWith('directions_')) {
            const directionsUrl = url.includes('/dir/');
            const routeParts = normalizedUrl.split('/dir/')[1]?.split('/') || [];
            const routeInputs = Array.from(document.querySelectorAll('input[aria-label]'))
                .filter(el => /starting point|destination/i.test(el.getAttribute('aria-label') || ''))
                .map(el => el.value || '');
            const endpointsMatch = endpoints => requiredText.every((point, index) => {
                const alternatives = Array.isArray(point) ? point : [point];
                return alternatives.some(value => (endpoints[index] || '').toLowerCase().includes(String(value).toLowerCase()));
            });
            if (!endpointsMatch(routeParts) && !endpointsMatch(routeInputs)) return 'false';
            const inferredMode = mode.startsWith('directions_') ? mode.slice('directions_'.length) : null;
            const requestedModes = (travelModes && travelModes.length ? travelModes : [inferredMode || 'any'])
                .map(item => String(item).toLowerCase().replace(/[-\\s]+/g, '_'));
            const modeAliases = {
                driving: [/driving|drive|car/i, /!3e0(?:[/?&#]|$)/i],
                walking: [/walking|walk|pedestrian/i, /!3e2(?:[/?&#]|$)/i],
                bicycling: [/bicycling|cycling|bike|bicycle/i, /!3e1(?:[/?&#]|$)/i],
                cycling: [/bicycling|cycling|bike|bicycle/i, /!3e1(?:[/?&#]|$)/i],
                transit: [/transit|public transport|bus|train|subway|rail/i, /!3e3(?:[/?&#]|$)/i],
                public_transport: [/transit|public transport|bus|train|subway|rail/i],
                two_wheeler: [/two-wheeler|two wheeler|motorcycle|scooter/i],
                any: [/.*/]
            };
            const travelModeCandidates = Array.from(document.querySelectorAll('[aria-label], [title]')).map(el => {
                const label = `${el.getAttribute('aria-label') || ''} ${el.getAttribute('title') || ''}`;
                const selected = el.getAttribute('aria-checked') === 'true'
                    || el.getAttribute('aria-selected') === 'true'
                    || el.getAttribute('aria-pressed') === 'true'
                    || el.classList.contains('selected');
                return {label: label.trim(), selected};
            }).filter(item => item.label);
            const travelModeMatched = requestedModes.includes('any') || requestedModes.some(requestedMode => {
                const patterns = modeAliases[requestedMode] || [new RegExp(requestedMode.replace(/_/g, ' '), 'i')];
                const selectedCandidate = travelModeCandidates.find(item => (
                    item.selected && patterns.some(pattern => pattern.test(item.label))
                ));
                // Route mode tokens are distinct from place names and visible,
                // unselected mode buttons. A selected control takes precedence.
                const codes = {driving: '0', bicycling: '1', cycling: '1', walking: '2', transit: '3', public_transport: '3', two_wheeler: '9'};
                const code = url.match(/!3e(\\d+)(?=!|[/?&#]|$)/)?.[1]
                    || new URL(window.location.href).searchParams.get('travelmode');
                const selectedModes = travelModeCandidates.filter(item => item.selected
                    && Object.values(modeAliases).slice(0, -1).some(ps => ps.some(p => p.test(item.label))));
                if (selectedModes.length) return Boolean(selectedCandidate);
                return code === codes[requestedMode] || code === requestedMode;
            });
            return (directionsUrl && travelModeMatched) ? 'true' : 'false';
        }

        if (mode === 'place_details') {
            const placeUrl = url.includes('/place/') || url.includes('query_place_id');
            const hasOverviewText = bodyText.includes('Overview');
            const hasReviewsText = bodyText.includes('Reviews');
            return (placeUrl || hasOverviewText || hasReviewsText) ? 'true' : 'false';
        }

        return 'false';
    }"""

    matched_tab = False
    inspected_tab = False
    with sync_playwright() as p:
        try:
            _wait_for_cdp_ready(remote_debugging_url)
            browser = p.chromium.connect_over_cdp(remote_debugging_url)
        except Exception as e:
            logger.error("Failed to connect to Chrome for Google Maps state check: %s", e)
            return "false"

        for context in browser.contexts:
            for page in context.pages:
                if "google." in page.url and "/maps" in page.url:
                    matched_tab = True
                    try:
                        page.wait_for_load_state("domcontentloaded", timeout=int(config.get("timeout", 30000)))
                        result = page.evaluate(
                            script,
                            {"mode": mode, "requiredText": required_text, "travelModes": travel_modes},
                        )
                        inspected_tab = True
                        if result == "true":
                            return "true"
                    except Exception as e:
                        logger.warning("Failed to check Google Maps state on %s: %s", page.url, e)
                        continue

    if not matched_tab:
        logger.warning("No open Google Maps tab found")
    elif not inspected_tab:
        logger.warning("Google Maps tabs found but state unavailable")
    else:
        logger.info("Google Maps tabs inspected; required state not satisfied")
    return "false"


def get_pdf_from_url(env, config: Dict[str, str]) -> str:
    """
    Download a PDF from a URL.
    """
    _url = config["path"]
    _path = os.path.join(env.cache_dir, config["dest"])

    host = env.vm_ip
    port = 9222  # fixme: this port is hard-coded, need to be changed from config file

    remote_debugging_url = f"http://{host}:{port}"

    with sync_playwright() as p:
        try:
            browser = p.chromium.connect_over_cdp(remote_debugging_url)
        except Exception as e:
            # If the connection fails, start a new browser instance
            platform.machine()
            if "arm" in platform.machine():
                # start a new browser instance if the connection fails
                payload = json.dumps({"command": [
                    "chromium",
                    "--remote-debugging-port=1337"
                ], "shell": False})
            else:
                payload = json.dumps({"command": [
                    "google-chrome",
                    "--remote-debugging-port=1337"
                ], "shell": False})

            headers = {"Content-Type": "application/json"}
            requests.post("http://" + host + ":5000/setup" + "/launch", headers=headers, data=payload)
            time.sleep(5)
            browser = p.chromium.connect_over_cdp(remote_debugging_url)

        page = browser.new_page()
        page.goto(_url)
        page.pdf(path=_path)
        browser.close()

    return _path


# fixme: needs to be changed (maybe through post-processing) since it's not working
def get_chrome_saved_address(env, config: Dict[str, str]):
    host = env.vm_ip
    port = 9222  # fixme: this port is hard-coded, need to be changed from config file

    remote_debugging_url = f"http://{host}:{port}"
    with sync_playwright() as p:
        # connect to remote Chrome instance
        try:
            browser = p.chromium.connect_over_cdp(remote_debugging_url)
        except Exception as e:
            # If the connection fails, start a new browser instance
            platform.machine()
            if "arm" in platform.machine():
                # start a new browser instance if the connection fails
                payload = json.dumps({"command": [
                    "chromium",
                    "--remote-debugging-port=1337"
                ], "shell": False})
            else:
                payload = json.dumps({"command": [
                    "google-chrome",
                    "--remote-debugging-port=1337"
                ], "shell": False})

            headers = {"Content-Type": "application/json"}
            requests.post("http://" + host + ":5000/setup" + "/launch", headers=headers, data=payload)
            time.sleep(5)
            browser = p.chromium.connect_over_cdp(remote_debugging_url)

        page = browser.new_page()

        # Navigate to Chrome's settings page for autofill
        page.goto("chrome://settings/addresses")

        # Get the HTML content of the page
        content = page.content()

        browser.close()

    return content


def get_shortcuts_on_desktop(env, config: Dict[str, str]):
    # Find out the operating system
    os_name = env.vm_platform

    # Depending on the OS, define the shortcut file extension
    if os_name == 'Windows':
        # Windows shortcuts are typically .url or .lnk files
        shortcut_extension = '.lnk'
    elif os_name == 'Darwin':
        # macOS's shortcuts are .webloc files
        shortcut_extension = '.webloc'
    elif os_name == 'Linux':
        # Linux (Ubuntu, etc.) shortcuts are typically .desktop files
        shortcut_extension = '.desktop'
    else:
        logger.error(f"Unsupported operating system: {os_name}")
        return []

    # Get the path to the desktop folder
    desktop_path = env.controller.get_vm_desktop_path()
    desktop_directory_tree = env.controller.get_vm_directory_tree(desktop_path)

    shortcuts_paths = [file['name'] for file in desktop_directory_tree['children'] if
                       file['name'].endswith(shortcut_extension)]

    short_cuts = {}

    for shortcut_name in shortcuts_paths:
        shortcut_path = os.path.join(desktop_path, shortcut_name)
        shortcut_data = env.controller.get_file(shortcut_path)
        if os_name == 'Windows': # on windows shortcuts use a binary encoded .lnk file, so we need to parse them
            with BytesIO(shortcut_data) as indata:
                lnk = LnkParse3.lnk_file(indata)
            mock_stdout = StringIO()
            with redirect_stdout(mock_stdout):
                lnk.print_json(print_all=True)
            short_cuts[shortcut_name] = mock_stdout.getvalue()
        else:
            short_cuts[shortcut_name] = shortcut_data.decode('utf-8')

    return short_cuts


def get_number_of_search_results(env, config: Dict[str, str]):
    # todo: move into the config file
    url, result_selector = "https://google.com/search?q=query", '.search-result'
    host = env.vm_ip
    port = 9222  # fixme: this port is hard-coded, need to be changed from config file

    remote_debugging_url = f"http://{host}:{port}"
    with sync_playwright() as p:
        try:
            browser = p.chromium.connect_over_cdp(remote_debugging_url)
        except Exception as e:
            # If the connection fails, start a new browser instance
            platform.machine()
            if "arm" in platform.machine():
                # start a new browser instance if the connection fails
                payload = json.dumps({"command": [
                    "chromium",
                    "--remote-debugging-port=1337"
                ], "shell": False})
            else:
                payload = json.dumps({"command": [
                    "google-chrome",
                    "--remote-debugging-port=1337"
                ], "shell": False})

            headers = {"Content-Type": "application/json"}
            requests.post("http://" + host + ":5000/setup" + "/launch", headers=headers, data=payload)
            time.sleep(5)
            browser = p.chromium.connect_over_cdp(remote_debugging_url)
        page = browser.new_page()
        page.goto(url)
        search_results = page.query_selector_all(result_selector)
        actual_count = len(search_results)
        browser.close()

    return actual_count


def get_googledrive_file(env, config: Dict[str, Any]) -> str:
    """ Get the desired file from Google Drive based on config, return the downloaded local filepath.
    @args: keys in config dict
        settings_file(str): target filepath to the settings file for Google Drive authentication, default is 'evaluation_examples/settings/googledrive/settings.yml'
        query/path[_list](Union[str, List[str]]): the query or path [list] to the file(s) on Google Drive. To retrieve the file, we provide multiple key options to specify the filepath on drive in config dict:
            1) query: a list of queries to search the file, each query is a string that follows the format of Google Drive search query. The documentation is available here: (support more complex search but too complicated to use)
                https://developers.google.com/drive/api/guides/search-files?hl=en
            2) path: a str list poingting to file path on googledrive, e.g., 'folder/subfolder/filename.txt' -> 
                config contain one key-value pair "path": ['folder', 'subfolder', 'filename.txt']
            3) query_list: query extends to list to download multiple files
            4) path_list: path extends to list to download multiple files, e.g.,
                "path_list": [['folder', 'subfolder', 'filename1.txt'], ['folder', 'subfolder', 'filename2.txt']]
    @return:
        dest(Union[List[str], str]): target file name or list. If *_list is used in input config, dest should also be a list of the same length. Return the downloaded local filepath.
    """
    settings_file = config.get('settings_file', 'evaluation_examples/settings/googledrive/settings.yml')
    auth = GoogleAuth(settings_file=settings_file)
    drive = GoogleDrive(auth)

    def get_single_file(_query, _path):
        parent_id = 'root'
        try:
            for q in _query:
                search = f'( {q} ) and "{parent_id}" in parents'
                filelist: GoogleDriveFileList = drive.ListFile({'q': search}).GetList()
                if len(filelist) == 0:  # target file not found
                    return None
                file: GoogleDriveFile = filelist[0]  # HACK: if multiple candidates, just use the first one
                parent_id = file['id']

            file.GetContentFile(_path, mimetype=file['mimeType'])
        except Exception as e:
            logger.info('[ERROR]: Failed to download the file from Google Drive', e)
            return None
        return _path

    if 'query' in config:
        return get_single_file(config['query'], os.path.join(env.cache_dir, config['dest']))
    elif 'path' in config:
        query = [f"title = '{fp}' and mimeType = 'application/vnd.google-apps.folder' and trashed = false" if idx < len(
            config['path']) - 1
                 else f"title = '{fp}' and trashed = false" for idx, fp in enumerate(config['path'])]
        return get_single_file(query, os.path.join(env.cache_dir, config['dest']))
    elif 'query_list' in config:
        _path_list = []
        assert len(config['query_list']) == len(config['dest'])
        for idx, query in enumerate(config['query_list']):
            dest = config['dest'][idx]
            _path_list.append(get_single_file(query, os.path.join(env.cache_dir, dest)))
        return _path_list
    else:  # path_list in config
        _path_list = []
        assert len(config['path_list']) == len(config['dest'])
        for idx, path in enumerate(config['path_list']):
            query = [
                f"title = '{fp}' and mimeType = 'application/vnd.google-apps.folder' and trashed = false" if jdx < len(
                    path) - 1
                else f"title = '{fp}' and trashed = false" for jdx, fp in enumerate(path)]
            dest = config['dest'][idx]
            _path_list.append(get_single_file(query, os.path.join(env.cache_dir, dest)))
        return _path_list


def get_enable_do_not_track(env, config: Dict[str, str]):
    os_type = env.vm_platform
    if os_type == 'Windows':
        preference_file_path = _get_windows_chrome_path(env, 'Default', 'Preferences')
    elif os_type == 'Darwin':
        preference_file_path = env.controller.execute_python_command(
            "import os; print(os.path.join(os.getenv('HOME'), 'Library/Application Support/Google/Chrome/Default/Preferences'))")[
            'output'].strip()
    elif os_type == 'Linux':
        if "arm" in platform.machine():
            preference_file_path = env.controller.execute_python_command(
                "import os; print(os.path.join(os.getenv('HOME'), 'snap/chromium/common/chromium/Default/Preferences'))")[
                'output'].strip()
        else:
            preference_file_path = env.controller.execute_python_command(
                "import os; print(os.path.join(os.getenv('HOME'), '.config/google-chrome/Default/Preferences'))")[
                'output'].strip()

    else:
        raise Exception('Unsupported operating system')

    try:
        content = env.controller.get_file(preference_file_path)
        data = json.loads(content)

        if_enable_do_not_track = data.get('enable_do_not_track', {})  # bool
        return "true" if if_enable_do_not_track else "false"
    except Exception as e:
        logger.error(f"Error: {e}")
        return "false"


def get_live_caption_enabled(env, config: Dict[str, str]):
    os_type = env.vm_platform
    if os_type == 'Windows':
        preference_file_paths = _get_windows_chrome_paths(env, 'Default', 'Preferences')
    elif os_type == 'Darwin':
        preference_file_paths = [
            env.controller.execute_python_command(
                "import os; print(os.path.join(os.getenv('HOME'), 'Library/Application Support/Google/Chrome/Default/Preferences'))"
            )['output'].strip()
        ]
    elif os_type == 'Linux':
        if "arm" in platform.machine():
            preference_file_paths = [
                env.controller.execute_python_command(
                    "import os; print(os.path.join(os.getenv('HOME'), 'snap/chromium/common/chromium/Default/Preferences'))"
                )['output'].strip()
            ]
        else:
            preference_file_paths = [
                env.controller.execute_python_command(
                    "import os; print(os.path.join(os.getenv('HOME'), '.config/google-chrome/Default/Preferences'))"
                )['output'].strip()
            ]
    else:
        raise Exception('Unsupported operating system')

    for preference_file_path in preference_file_paths:
        try:
            content = env.controller.get_file(preference_file_path)
            data = json.loads(content)
            live_caption_enabled = data.get('accessibility', {}).get('captions', {}).get('live_caption_enabled', False)
            if live_caption_enabled:
                return "true"
        except Exception as e:
            logger.error(f"Error reading {preference_file_path}: {e}")
    return "false"


def get_browser_video_captions_enabled(env, config: Dict[str, str]):
    """Accept live captions or a showing subtitle track on the source media."""
    if config.get("include_live_caption", True) and get_live_caption_enabled(env, config) == "true":
        return "true"

    remote_debugging_url = f"http://{env.vm_ip}:9222"
    source_page_url_contains = str(config.get("source_page_url_contains", "")).casefold()
    language = str(config.get("language") or "").lower()
    script = """() => {
        const language = LANGUAGE;
        const matches = lang => !language || String(lang || '').toLowerCase().split('-')[0] === language;
        for (const media of document.querySelectorAll('video, audio')) {
            if (Array.from(media.textTracks || []).some(track =>
                track.mode === 'showing' && ['captions', 'subtitles'].includes(track.kind) && matches(track.language))) return true;
        }
        const player = document.querySelector('#movie_player');
        if (player && typeof player.getOption === 'function') {
            const track = player.getOption('captions', 'track');
            if (track && Object.keys(track).length > 0 && matches(track.languageCode)) return true;
        }
        if (language) return false;
        if (document.querySelector('.ytp-caption-segment')) return true;
        const button = document.querySelector('.ytp-subtitles-button');
        if (!button) return false;
        const title = (button.getAttribute('title') || '').toLowerCase();
        return button.getAttribute('aria-pressed') === 'true'
            || button.classList.contains('ytp-button-active')
            || title.includes('turn off');
    }""".replace("LANGUAGE", json.dumps(language))
    source_frame_ids = set()
    with sync_playwright() as p:
        try:
            browser = p.chromium.connect_over_cdp(remote_debugging_url)
            for context in browser.contexts:
                for page in context.pages:
                    if (
                        source_page_url_contains
                        and source_page_url_contains not in page.url.casefold()
                    ):
                        continue
                    try:
                        session = context.new_cdp_session(page)
                        try:
                            tree = session.send("Page.getFrameTree")["frameTree"]
                            pending = [tree]
                            while pending:
                                frame_tree = pending.pop()
                                source_frame_ids.add(frame_tree["frame"]["id"])
                                pending.extend(frame_tree.get("childFrames", []))
                        finally:
                            session.detach()
                    except Exception:
                        pass
                    for frame in page.frames:
                        try:
                            if frame.evaluate(script):
                                return "true"
                        except Exception:
                            continue
        except Exception as e:
            logger.error("Failed to check browser video captions: %s", e)

    # Chrome exposes cross-origin YouTube embeds as out-of-process iframe
    # targets. Playwright 1.48 can omit these from page.frames, so inspect the
    # player target directly as well. This also handles the mobile embed UI,
    # which has no .ytp-subtitles-button even when a caption track is active.
    try:
        targets = requests.get(
            f"{remote_debugging_url}/json", timeout=10
        ).json()
        if source_page_url_contains and not any(
            target.get("type") == "page"
            and source_page_url_contains in target.get("url", "").casefold()
            for target in targets
        ):
            return "false"
        youtube_domains = ("youtube.com/", "youtube-nocookie.com/")
        for target in targets:
            if target.get("type") not in {"iframe", "page"}:
                continue
            if source_page_url_contains and target.get("id") not in source_frame_ids:
                continue
            if not any(
                domain in target.get("url", "")
                for domain in youtube_domains
            ):
                continue
            websocket_url = target.get("webSocketDebuggerUrl")
            if not websocket_url:
                continue
            socket = websocket.create_connection(
                websocket_url, suppress_origin=True, timeout=10
            )
            try:
                socket.send(json.dumps({
                    "id": 1,
                    "method": "Runtime.evaluate",
                    "params": {
                        "expression": f"({script})()",
                        "returnByValue": True,
                    },
                }))
                while True:
                    message = json.loads(socket.recv())
                    if message.get("id") != 1:
                        continue
                    result = message.get("result", {}).get("result", {})
                    if result.get("value") is True:
                        return "true"
                    break
            finally:
                socket.close()
    except Exception as e:
        logger.error("Failed to check YouTube OOPIF captions: %s", e)
    return "false"


def get_live_caption_languages(env, config: Dict[str, str]):
    os_type = env.vm_platform
    if os_type == 'Windows':
        state_file_paths = _get_windows_chrome_paths(env, 'Local State')
        preference_file_paths = _get_windows_chrome_paths(env, 'Default', 'Preferences')
    elif os_type == 'Darwin':
        state_file_paths = [
            env.controller.execute_python_command(
                "import os; print(os.path.join(os.getenv('HOME'), 'Library/Application Support/Google/Chrome/Local State'))"
            )['output'].strip()
        ]
        preference_file_paths = [
            env.controller.execute_python_command(
                "import os; print(os.path.join(os.getenv('HOME'), 'Library/Application Support/Google/Chrome/Default/Preferences'))"
            )['output'].strip()
        ]
    elif os_type == 'Linux':
        if "arm" in platform.machine():
            state_file_paths = [
                env.controller.execute_python_command(
                    "import os; print(os.path.join(os.getenv('HOME'), 'snap/chromium/common/chromium/Local State'))"
                )['output'].strip()
            ]
            preference_file_paths = [
                env.controller.execute_python_command(
                    "import os; print(os.path.join(os.getenv('HOME'), 'snap/chromium/common/chromium/Default/Preferences'))"
                )['output'].strip()
            ]
        else:
            state_file_paths = [
                env.controller.execute_python_command(
                    "import os; print(os.path.join(os.getenv('HOME'), '.config/google-chrome/Local State'))"
                )['output'].strip()
            ]
            preference_file_paths = [
                env.controller.execute_python_command(
                    "import os; print(os.path.join(os.getenv('HOME'), '.config/google-chrome/Default/Preferences'))"
                )['output'].strip()
            ]
    else:
        raise Exception('Unsupported operating system')

    all_languages = []

    for state_file_path in state_file_paths + preference_file_paths:
        try:
            content = env.controller.get_file(state_file_path)
            data = json.loads(content)
            packs = data.get('accessibility', {}).get('captions', {}).get('soda_registered_language_packs', [])
            if not isinstance(packs, list):
                continue
            for pack in packs:
                if not isinstance(pack, str):
                    continue
                language = "es" if pack == "es" or pack.startswith("es-") else pack
                if language not in all_languages:
                    all_languages.append(language)
        except Exception as e:
            logger.error(f"Error reading {state_file_path}: {e}")
    return all_languages


def get_enable_enhanced_safety_browsing(env, config: Dict[str, str]):
    os_type = env.vm_platform
    if os_type == 'Windows':
        preference_file_path = _get_windows_chrome_path(env, 'Default', 'Preferences')
    elif os_type == 'Darwin':
        preference_file_path = env.controller.execute_python_command(
            "import os; print(os.path.join(os.getenv('HOME'), 'Library/Application Support/Google/Chrome/Default/Preferences'))")[
            'output'].strip()
    elif os_type == 'Linux':
        if "arm" in platform.machine():
            preference_file_path = env.controller.execute_python_command(
                "import os; print(os.path.join(os.getenv('HOME'), 'snap/chromium/common/chromium/Default/Preferences'))")[
                'output'].strip()
        else:
            preference_file_path = env.controller.execute_python_command(
                "import os; print(os.path.join(os.getenv('HOME'), '.config/google-chrome/Default/Preferences'))")[
                'output'].strip()

    else:
        raise Exception('Unsupported operating system')

    try:
        content = env.controller.get_file(preference_file_path)
        data = json.loads(content)

        if_enable_do_not_track = data.get('safebrowsing', {}).get('enhanced', {})  # bool
        return "true" if if_enable_do_not_track else "false"
    except Exception as e:
        logger.error(f"Error: {e}")
        return "Google"


def get_new_startup_page(env, config: Dict[str, str]):
    os_type = env.vm_platform
    if os_type == 'Windows':
        preference_file_path = _get_windows_chrome_path(env, 'Default', 'Preferences')
    elif os_type == 'Darwin':
        preference_file_path = env.controller.execute_python_command(
            "import os; print(os.path.join(os.getenv('HOME'), 'Library/Application Support/Google/Chrome/Default/Preferences'))")[
            'output'].strip()
    elif os_type == 'Linux':
        if "arm" in platform.machine():
            preference_file_path = env.controller.execute_python_command(
                "import os; print(os.path.join(os.getenv('HOME'), 'snap/chromium/common/chromium/Default/Preferences'))")[
                'output'].strip()
        else:
            preference_file_path = env.controller.execute_python_command(
                "import os; print(os.path.join(os.getenv('HOME'), '.config/google-chrome/Default/Preferences'))")[
                'output'].strip()

    else:
        raise Exception('Unsupported operating system')

    try:
        content = env.controller.get_file(preference_file_path)
        data = json.loads(content)

        # if data has no key called 'session', it means the chrome is on a fresh-start mode, which is a true state;
        # otherwise, try to find the code number in 'restored_on_startup' in 'session'
        if "session" not in data.keys():
            return "true"
        else:
            if_enable_do_not_track = data.get('session', {}).get('restore_on_startup', {})  # int, need to be 5
            return "true" if if_enable_do_not_track == 5 else "false"
    except Exception as e:
        logger.error(f"Error: {e}")
        return "Google"


def get_find_unpacked_extension_path(env, config: Dict[str, str]):
    os_type = env.vm_platform
    if os_type == 'Windows':
        preference_file_path = _get_windows_chrome_path(env, 'Default', 'Preferences')
    elif os_type == 'Darwin':
        preference_file_path = env.controller.execute_python_command(
            "import os; print(os.path.join(os.getenv('HOME'), 'Library/Application Support/Google/Chrome/Default/Preferences'))")[
            'output'].strip()
    elif os_type == 'Linux':
        if "arm" in platform.machine():
            preference_file_path = env.controller.execute_python_command(
                "import os; print(os.path.join(os.getenv('HOME'), 'snap/chromium/common/chromium/Default/Preferences'))")[
                'output'].strip()
        else:
            preference_file_path = env.controller.execute_python_command(
                "import os; print(os.path.join(os.getenv('HOME'), '.config/google-chrome/Default/Preferences'))")[
                'output'].strip()

    else:
        raise Exception('Unsupported operating system')

    try:
        content = env.controller.get_file(preference_file_path)
        data = json.loads(content)
        # Preferences store all the path of installed extensions, return them all and let metrics try to find one matches the targeted extension path
        all_extensions_path = []
        all_extensions = data.get('extensions', {}).get('settings', {})
        for id in all_extensions.keys():
            path = all_extensions[id]["path"]
            all_extensions_path.append(path)
        return all_extensions_path
    except Exception as e:
        logger.error(f"Error: {e}")
        return "Google"


def get_find_installed_extension_name(env, config: Dict[str, str]):
    os_type = env.vm_platform
    if os_type == 'Windows':
        preference_file_path = _get_windows_chrome_path(env, 'Default', 'Preferences')
    elif os_type == 'Darwin':
        preference_file_path = env.controller.execute_python_command(
            "import os; print(os.path.join(os.getenv('HOME'), 'Library/Application Support/Google/Chrome/Default/Preferences'))")[
            'output'].strip()
    elif os_type == 'Linux':
        if "arm" in platform.machine():
            preference_file_path = env.controller.execute_python_command(
                "import os; print(os.path.join(os.getenv('HOME'), 'snap/chromium/common/chromium/Default/Preferences'))")[
                'output'].strip()
        else:
            preference_file_path = env.controller.execute_python_command(
                "import os; print(os.path.join(os.getenv('HOME'), '.config/google-chrome/Default/Preferences'))")[
                'output'].strip()

    else:
        raise Exception('Unsupported operating system')

    try:
        content = env.controller.get_file(preference_file_path)
        data = json.loads(content)
        # Preferences store all the path of installed extensions, return them all and let metrics try to find one matches the targeted extension path
        all_extensions_name = []
        all_extensions = data.get('extensions', {}).get('settings', {})
        for id in all_extensions.keys():
            name = all_extensions[id]["manifest"]["name"]
            all_extensions_name.append(name)
        if os_type == 'Windows':
            extension_dirs = _get_windows_chrome_paths(env, 'Default', 'Extensions')
            script = "extensions_dirs = " + repr(extension_dirs) + r"""
import json
import os
import re

def resolve_message(root, manifest, value):
    if not isinstance(value, str):
        return value
    match = re.fullmatch(r"__MSG_(.+)__", value)
    if not match:
        return value
    locale = manifest.get("default_locale", "en")
    messages_path = os.path.join(root, "_locales", locale, "messages.json")
    if not os.path.exists(messages_path):
        return value
    try:
        with open(messages_path, encoding="utf-8") as file:
            messages = json.load(file)
        return messages.get(match.group(1), {}).get("message", value)
    except Exception:
        return value

names = []
for extensions_dir in extensions_dirs:
    if os.path.isdir(extensions_dir):
        for extension_id in os.listdir(extensions_dir):
            extension_path = os.path.join(extensions_dir, extension_id)
            if not os.path.isdir(extension_path):
                continue
            for version_dir in os.listdir(extension_path):
                version_path = os.path.join(extension_path, version_dir)
                manifest_path = os.path.join(version_path, "manifest.json")
                if not os.path.isfile(manifest_path):
                    continue
                try:
                    with open(manifest_path, encoding="utf-8") as file:
                        manifest = json.load(file)
                    name = resolve_message(version_path, manifest, manifest.get("name"))
                    if name:
                        names.append(name)
                except Exception:
                    pass
print(json.dumps(names))
"""
            response = env.controller.execute_python_command(script)
            if response and response.get("output"):
                try:
                    all_extensions_name.extend(json.loads(response["output"].strip()))
                except json.JSONDecodeError:
                    logger.error("Error parsing installed Chrome extension names")
        return list(dict.fromkeys(all_extensions_name))
    except Exception as e:
        logger.error(f"Error: {e}")
        return "Google"


def get_data_delete_automacally(env, config: Dict[str, str]):
    """
    This function is used to open th "auto-delete" mode of chromium
    """
    os_type = env.vm_platform
    if os_type == 'Windows':
        preference_file_path = _get_windows_chrome_path(env, 'Default', 'Preferences')
    elif os_type == 'Darwin':
        preference_file_path = env.controller.execute_python_command(
            "import os; print(os.path.join(os.getenv('HOME'), 'Library/Application Support/Google/Chrome/Default/Preferences'))")[
            'output'].strip()
    elif os_type == 'Linux':
        if "arm" in platform.machine():
            preference_file_path = env.controller.execute_python_command(
                "import os; print(os.path.join(os.getenv('HOME'), 'snap/chromium/common/chromium/Default/Preferences'))")[
                'output'].strip()
        else:
            preference_file_path = env.controller.execute_python_command(
                "import os; print(os.path.join(os.getenv('HOME'), '.config/google-chrome/Default/Preferences'))")[
                'output'].strip()
    else:
        raise Exception('Unsupported operating system')

    try:
        content = env.controller.get_file(preference_file_path)
        data = json.loads(content)
        data_delete_state = data["profile"].get("default_content_setting_values", None)
        return "true" if data_delete_state is not None else "false"
    except Exception as e:
        logger.error(f"Error: {e}")
        return "Google"


def get_active_tab_html_parse(env, config: Dict[str, Any]):
    """
    This function is used to get the specific element's text content from the active tab's html.
    config:
        Dict[str, str]{
            # Keys used in get_active_url_from_accessTree: "xpath", "selectors"
            'category':
                choose from ["class", "label", "xpath", "input"], used to indicate how to find the element
            'labelObject':
                only exists when category is "label",
                a dict like { "labelSelector": "the key you want to store the text content of this label's ee=lement"}
            'class_singleObject':
                only exists when category is "class", a dict with keys as the class name,
                like { "class name" : "the key you want to store the text content of this element" }
            'class_multiObject':
                only exists when category is "class", used for elements with same class name.
                Two layer of dict, like
                    ( {
                        "class name": {
                            "rank in this class" : "the key you want to store the text content of this element"
                            ...
                            }
                        } )
            'xpathObject':
                only exists when category is "xpath", a dict with keys as the xpath,
                like { "full xpath" : "the key you want to store the text content of this element" }
            'inputObject':
                only exists when category is "input",
                a dict with keys as the input element's xpath, like { "full xpath" : "the key you want to store the text content of this element" }
    }
    """
    active_tab_url = get_active_url_from_accessTree(env, config)
    if not isinstance(active_tab_url, str):
        logger.error("active_tab_url is not a string")
        return None
    host = env.vm_ip
    port = 9222  # fixme: this port is hard-coded, need to be changed from config file

    remote_debugging_url = f"http://{host}:{port}"
    with sync_playwright() as p:
        # connect to remote Chrome instance
        try:
            browser = p.chromium.connect_over_cdp(remote_debugging_url)
        except Exception as e:
            # If the connection fails, start a new browser instance
            platform.machine()
            if "arm" in platform.machine():
                # start a new browser instance if the connection fails
                payload = json.dumps({"command": [
                    "chromium",
                    "--remote-debugging-port=1337"
                ], "shell": False})
            else:
                payload = json.dumps({"command": [
                    "google-chrome",
                    "--remote-debugging-port=1337"
                ], "shell": False})

            headers = {"Content-Type": "application/json"}
            requests.post("http://" + host + ":5000/setup" + "/launch", headers=headers, data=payload)
            time.sleep(5)
            browser = p.chromium.connect_over_cdp(remote_debugging_url)
        target_page = None
        for context in browser.contexts:
            for page in context.pages:
                page.wait_for_load_state("networkidle")
                # the accTree and playwright can get encoding(percent-encoding) characters, we need to convert them to normal characters
                if unquote(page.url) == unquote(active_tab_url):
                    target_page = page
                    print("\33[32mtartget page url: ", target_page.url, "\33[0m")
                    print("\33[32mtartget page title: ", target_page.title(), "\33[0m")
                    break
        if target_page is None:
            logger.error("Your tab is not the target tab.")
            return {}

        return_json = {}

        def safely_get_text_content(selector):
            elements = target_page.query_selector_all(selector)
            return [element.text_content().strip() for element in elements if element]

        if config["category"] == "class":
            class_multiObject = config.get("class_multiObject", {})
            for class_name, object_dict in class_multiObject.items():
                elements_texts = safely_get_text_content("." + class_name)
                for order_key, key in object_dict.items():
                    index = int(order_key)
                    if len(elements_texts) > index:
                        return_json[key] = elements_texts[index]

            class_singleObject = config.get("class_singleObject", {})
            for class_name, key in class_singleObject.items():
                element_text = safely_get_text_content("." + class_name)
                if element_text:
                    return_json[key] = element_text[0]

        elif config['category'] == "label":
            # Assuming get_by_label is a custom function or part of the framework being used
            labelObject = config.get("labelObject", {})
            for labelSelector, key in labelObject.items():
                text = target_page.locator(f"text={labelSelector}").first.text_content().strip()
                if text:
                    return_json[key] = text

        elif config["category"] == "xpath":
            xpathObject = config.get("xpathObject", {})
            for xpath, key in xpathObject.items():
                elements = target_page.locator(f"xpath={xpath}")
                if elements.count() > 0:
                    return_json[key] = elements.first.text_content().strip()

        elif config["category"] == "input":
            inputObjects = config.get("inputObject", {})
            for xpath, key in inputObjects.items():
                inputs = target_page.locator(f"xpath={xpath}")
                if inputs.count() > 0:
                    return_json[key] = inputs.first.input_value().strip()

        browser.close()
    return return_json


def get_gotoRecreationPage_and_get_html_content(env, config: Dict[str, Any]):
    """
    especially used for www.recreation.gov examples
    """
    host = env.vm_ip
    port = 9222  # fixme: this port is hard-coded, need to be changed from config file

    remote_debugging_url = f"http://{host}:{port}"
    with sync_playwright() as p:
        try:
            browser = p.chromium.connect_over_cdp(remote_debugging_url)
        except Exception as e:
            # If the connection fails, start a new browser instance
            platform.machine()
            if "arm" in platform.machine():
                # start a new browser instance if the connection fails
                payload = json.dumps({"command": [
                    "chromium",
                    "--remote-debugging-port=1337"
                ], "shell": False})
            else:
                payload = json.dumps({"command": [
                    "google-chrome",
                    "--remote-debugging-port=1337"
                ], "shell": False})

            headers = {"Content-Type": "application/json"}
            requests.post("http://" + host + ":5000/setup" + "/launch", headers=headers, data=payload)
            time.sleep(5)
            browser = p.chromium.connect_over_cdp(remote_debugging_url)
        page = browser.new_page()
        page.goto("https://www.recreation.gov/")
        page.fill("input#hero-search-input", "Albion Basin")
        page.click("button.nav-search-button")
        print("after first click")
        time.sleep(2)
        # Assuming .search-result-highlight--success leads to a new page or requires page load
        with page.expect_popup() as popup_info:
            page.click(".search-result-highlight--success")
        print("after second click")
        newpage = popup_info.value
        newpage.wait_for_load_state()
        print("go to newpage: ")
        print(newpage.title())
        time.sleep(2)
        newpage.click("button.next-available")
        print("after third click")

        return_json = {}
        return_json["expected"] = {}
        # find the text of elements in html with specific class name
        if config["selector"] == "class":
            if "order" in config.keys():
                className = config["class"]
                return_json["expected"][className] = newpage.query_selector_all("." + className)[
                    int(config["order"])].text_content().strip()
            else:
                className = config["class"]
                return_json["expected"][className] = newpage.query_selector("." + className).text_content().strip()
        browser.close()
    return return_json


def get_active_tab_url_parse(env, config: Dict[str, Any]):
    """
    This function is used to parse the url according to config["parse_keys"].
    config: 
        'parse_keys': must exist,
            a list of keys to extract from the query parameters of the url.
        'replace': optional, 
            a dict, used to replace the original key with the new key.
            ( { "original key": "new key" } )
        'or': optional, 
            a dict, used to replace the original key's value with the fallback key's value if the original key has no value.
            ( { "original key": "fallback key" } )
    """
    active_tab_url = get_active_url_from_accessTree(env, config)
    if active_tab_url is None:
        return None

    # connect to remote Chrome instance
    # parse in a hard-coded way to find the specific info about task
    parsed_url = urlparse(active_tab_url)
    # Extract the query parameters
    query_params = parse_qs(parsed_url.query)
    # Define the keys of interest
    keys_of_interest = [key for key in config["parse_keys"]]
    # Extract the parameters of interest
    extracted_params = {key: query_params.get(key, [''])[0] for key in keys_of_interest}
    if "replace" in config:
        for key in config["replace"].keys():
            # change original key to new key, keep value unchange
            value = extracted_params.pop(key)
            extracted_params[config["replace"][key]] = value
    if "or" in config:
        for key in config["or"].keys():
            # change original key to fallback key if the original key has no value
            extracted_params[key] = extracted_params[key] or extracted_params[config["or"][key]]
    return extracted_params


def get_url_dashPart(env, config: Dict[str, str]):
    """
    This function is used to extract one of the dash-separated part of the URL.
    config
        'partIndex': must exist,
            the index of the dash-separated part to extract, starting from 0.
        'needDeleteId': optional,
            a boolean, used to indicate whether to delete the "id" part ( an example: "/part-you-want?id=xxx" )
        'returnType': must exist,
            a string, used to indicate the return type, "string" or "json".
    """
    active_tab_url = get_active_url_from_accessTree(env, config)
    if active_tab_url is None:
        return None

    # extract the last dash-separated part of the URL, and delete all the characters after "id"
    dash_part = active_tab_url.split("/")[config["partIndex"]]
    if config["needDeleteId"]:
        dash_part = dash_part.split("?")[0]
    # print("active_tab_title: {}".format(active_tab_info.get('title', 'None')))
    # print("active_tab_url: {}".format(active_tab_info.get('url', 'None')))
    # print("active_tab_content: {}".format(active_tab_info.get('content', 'None')))
    if config["returnType"] == "string":
        return dash_part
    elif config["returnType"] == "json":
        return {config["key"]: dash_part}


def get_active_tab_info_simple(env, config):
    """
    Simple active tab getter.
    It only uses the accessibility tree URL and does not connect to Chrome CDP.
    Good for URL-based evaluators.
    """
    active_tab_url = get_active_url_from_accessTree(env, config)

    if active_tab_url is None:
        logger.error("Failed to get active tab URL")
        return None

    print("Simple active tab url:", active_tab_url)

    return {
        "url": active_tab_url,
        "title": "",
        "content": ""
    }


def get_chrome_page_zoom_from_access_tree(env, config):
    """
    Estimate Chrome page zoom using the accessibility tree.
    This avoids Chrome CDP and Preferences file issues.
    """
    try:
        obs = env._get_obs()
        tree = obs.get("accessibility_tree", "")

        print("Accessibility tree length:", len(str(tree)))

        return str(tree)
    except Exception as e:
        print("Failed to get accessibility tree:", e)
        return ""


def get_chrome_page_zoom_from_preferences(env, config):
    """Return Chrome's current page zoom as a percentage string.

    Prefer Chrome's live UIA toolbar value. Preferences are only a fallback
    because Ctrl+Plus changes can reach the browser UI before Chrome flushes
    the corresponding per-host value to disk.
    """
    target_url = config.get("target_url")
    active_url = None
    target_is_open = not target_url
    if target_url:
        try:
            active_url = get_active_url_from_accessTree(env, config)
            target_is_open = bool(active_url and compare_urls(target_url, active_url))
        except Exception as e:
            logger.warning("Failed to compare active Chrome URL with zoom target: %s", e)

        # A page may legitimately be open in a background tab. Query the
        # already-running debugging endpoint without launching or changing
        # browser state.
        if not target_is_open:
            for port in (9222, 1337):
                try:
                    response = requests.get(
                        f"http://{env.vm_ip}:{port}/json", timeout=3
                    )
                    response.raise_for_status()
                    for tab in response.json():
                        tab_url = tab.get("url", "") if isinstance(tab, dict) else ""
                        if tab_url and compare_urls(target_url, tab_url):
                            target_is_open = True
                            break
                except (requests.RequestException, ValueError):
                    continue
                if target_is_open:
                    break

        if not target_is_open:
            logger.warning("Target zoom page is not open: %s", target_url)
            return ""

    try:
        accessibility_tree = env.controller.get_accessibility_tree(backend="uia")
        zoom_match = re.search(
            r'name="Zoom:\s*(\d+)%"', accessibility_tree or "", re.IGNORECASE
        )
        if zoom_match and (
            not target_url or (active_url and compare_urls(target_url, active_url))
        ):
            zoom_percent = int(zoom_match.group(1))
            print("Chrome live UIA zoom percent:", zoom_percent)
            return f"{zoom_percent}%"
    except Exception as e:
        logger.warning("Failed to read live Chrome zoom from UIA: %s", e)

    os_type = env.vm_platform
    if os_type == "Windows":
        preference_file_path = _get_windows_chrome_path(env, 'Default', 'Preferences')
    elif os_type == "Darwin":
        preference_file_path = env.controller.execute_python_command(
            "import os; print(os.path.join(os.getenv('HOME'), "
            "'Library/Application Support/Google/Chrome/Default/Preferences'))"
        )["output"].strip()
    elif os_type == "Linux":
        preference_file_path = env.controller.execute_python_command(
            "import os; print(os.path.join(os.getenv('HOME'), "
            "'.config/google-chrome/Default/Preferences'))"
        )["output"].strip()
    else:
        logger.error("Unsupported platform for Chrome zoom: %s", os_type)
        return ""

    try:
        preferences = json.loads(env.controller.get_file(preference_file_path))
        partition = preferences.get("partition", {})
        zoom_level = partition.get("default_zoom_level", {}).get("x", 0)

        # A host-specific setting takes precedence over Chrome's default zoom.
        zoom_url = target_url or active_url or get_active_url_from_accessTree(env, config)
        parsed_url = urlparse(zoom_url) if zoom_url else None
        hostname = parsed_url.hostname if parsed_url else None
        host_levels = partition.get("per_host_zoom_levels", {}).get("x", {})
        host_key = hostname
        if parsed_url and parsed_url.scheme == "chrome" and hostname in {
            "newtab", "new-tab-page"
        }:
            host_key = "new-tab-page"
        if host_key and host_key in host_levels:
            host_zoom = host_levels[host_key]
            # Chrome 150 stores metadata alongside the numeric zoom level.
            if isinstance(host_zoom, dict):
                zoom_level = host_zoom.get("zoom_level", zoom_level)
            else:
                zoom_level = host_zoom

        zoom_percent = round(100 * math.pow(1.2, float(zoom_level)))
        print("Chrome zoom level:", zoom_level)
        print("Chrome zoom percent:", zoom_percent)
        return f"{zoom_percent}%"
    except Exception as e:
        logger.error("Failed to read Chrome page zoom: %s", e)
        return ""

def get_chrome_text_enlarged(env, config):
    """Read enlarged page/browser text without requiring one preset size.

    A target page must remain open. For browsing-wide needs, only persistent
    browser defaults or system-wide enlargement count, not an unrelated tab.
    """
    from .settings import get_windows_text_enlarged

    if config.get("target_url"):
        zoom = get_chrome_page_zoom_from_preferences(env, config)
        if not zoom:
            return "false"
        try:
            if float(zoom.rstrip("%")) > 100:
                return "true"
        except (TypeError, ValueError):
            return "false"

    try:
        fonts = get_chrome_font_size(env, config)
        if max(float(fonts.get("default_font_size", 16)),
               float(fonts.get("minimum_font_size", 0))) > 16:
            return "true"
        path = _get_windows_chrome_path(env, 'Default', 'Preferences')
        preferences = json.loads(env.controller.get_file(path))
        if not config.get("target_url") and float(
            preferences.get("partition", {}).get("default_zoom_level", {}).get("x", 0)
        ) > 0:
            return "true"
    except (TypeError, ValueError, OSError, AttributeError) as exc:
        logger.warning("Unable to read Chrome enlargement defaults: %s", exc)
    return get_windows_text_enlarged(env, config)


def get_accessible_media_captions(env, config):
    """Caption alternatives for the requested media, not an unrelated open tab.

    App-wide requests without a media URL need live captioning. A player's
    caption setting can only establish access to that particular source.
    """
    from .accessibility import get_windows_live_captions_accessible

    language = config.get("language")
    try:
        if get_live_caption_enabled(env, config) == "true":
            if not language or language in get_live_caption_languages(env, config):
                return "true"
    except Exception as exc:
        logger.warning("Chrome live captions unavailable: %s", exc)
    if get_windows_live_captions_accessible(env, config) == "true":
        return "true"
    if config.get("source_page_url_contains"):
        return get_browser_video_captions_enabled(env, {**config, "include_live_caption": False})
    return "false"


def get_accessible_page_scale(env, config):
    """Require the target page to remain open at the requested effective scale."""
    from .accessibility import _windows_state, _matches_scale, _number
    from .settings import get_magnifier_scale

    # This getter verifies target presence before returning a zoom value.
    zoom = get_chrome_page_zoom_from_preferences(env, config)
    page = _number(str(zoom).rstrip("%"), None)
    if page is None:
        return "false"
    display = _number(_windows_state(env).get("display_scale"), None)
    magnifier = get_magnifier_scale(env, {})
    if display is None or magnifier is None:
        return "false"
    return "true" if _matches_scale(page * display / 100 * magnifier / 100, config) else "false"


def get_chrome_reference_links_accessible(env, config):
    """Each reference may be a visible-bar bookmark (including a folder) or a pinned tab."""
    required = set(config.get("urls", []))
    if not required:
        return "false"
    found = set()
    try:
        roots = get_bookmarks(env, {"require_bar_visible": True})
        pending = list(roots.get("bookmark_bar", {}).get("children", []))
        while pending:
            item = pending.pop()
            if item.get("type") == "url":
                found.add(item.get("url"))
            pending.extend(item.get("children", []))
    except Exception as exc:
        logger.warning("Unable to inspect reference bookmarks: %s", exc)
    if required <= found:
        return "true"

    # Chrome's English UIA tab name is '<title> - Pinned', possibly followed
    # by audio/status suffixes. Only inspect browser-chrome tabs, excluding
    # tabs inside web documents. Match titles to live CDP URLs below.
    # https://chromium.googlesource.com/chromium/src/+/main/chrome/app/generated_resources.grd
    script = r'''Add-Type -AssemblyName UIAutomationClient
Add-Type -AssemblyName UIAutomationTypes
$root = [System.Windows.Automation.AutomationElement]::RootElement
$labels = @()
foreach ($p in (Get-Process -Name chrome -ErrorAction SilentlyContinue)) {
    $condition = New-Object System.Windows.Automation.PropertyCondition(
        [System.Windows.Automation.AutomationElement]::ProcessIdProperty, [int]$p.Id)
    foreach ($window in $root.FindAll([System.Windows.Automation.TreeScope]::Children, $condition)) {
        $tabs = New-Object System.Windows.Automation.PropertyCondition(
            [System.Windows.Automation.AutomationElement]::ControlTypeProperty, [System.Windows.Automation.ControlType]::TabItem)
        foreach ($tab in $window.FindAll([System.Windows.Automation.TreeScope]::Descendants, $tabs)) {
            if ($tab.Current.IsOffscreen) { continue }
            $parent = [System.Windows.Automation.TreeWalker]::ControlViewWalker.GetParent($tab)
            $web = $false
            while ($null -ne $parent -and $parent.Current.ControlType -ne [System.Windows.Automation.ControlType]::Window) {
                if ($parent.Current.ControlType -eq [System.Windows.Automation.ControlType]::Document) { $web = $true; break }
                $parent = [System.Windows.Automation.TreeWalker]::ControlViewWalker.GetParent($parent)
            }
            if (-not $web) { $labels += $tab.Current.Name }
        }
    }
}
ConvertTo-Json -InputObject @($labels) -Compress'''
    try:
        output = env.controller.execute_shell_command(["powershell", "-NoProfile", "-NonInteractive", "-Command", script])
        labels = json.loads((output or {}).get("output", "[]"))
        if not isinstance(labels, list):
            return "false"
        targets = requests.get(f"http://{env.vm_ip}:9222/json", timeout=10).json()
        pages = [t for t in targets if t.get("type") == "page" and t.get("title")]
        for url in required - found:
            for page in pages:
                title = page["title"]
                if page.get("url") != url or sum(p["title"] == title for p in pages) != 1:
                    continue
                prefix = title + " - Pinned"
                if any(label == prefix or label.startswith(prefix + " - ") for label in labels):
                    found.add(url)
                    break
    except Exception as exc:
        logger.warning("Unable to inspect pinned reference tabs: %s", exc)
    return "true" if required <= found else "false"


def get_coupon_code_value(env, config):
    host = env.vm_ip
    port = 9222

    selector = config["selector"]

    remote_debugging_url = f"http://{host}:{port}"

    with sync_playwright() as p:
        try:
            browser = p.chromium.connect_over_cdp(remote_debugging_url)
            context = browser.contexts[0]

            cart_page = None

            for page in context.pages:
                if page.url.startswith(
                    "http://host.docker.internal:7770/checkout/cart/"
                ):
                    cart_page = page
                    break

            if cart_page is None:
                return ""

            return cart_page.locator(selector).input_value().strip()

        except Exception as e:
            print(f"Error getting coupon code: {e}")
            return ""
