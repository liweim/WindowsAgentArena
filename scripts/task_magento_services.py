"""Host-side Magento service selection for automated and human task runs."""

import json
import re
from pathlib import Path

MAGENTO_PORTS = {"shopping": 7770, "shopping_admin": 7780}
_URL = re.compile(
    r"https?://(?:host\.docker\.internal|host\.lan|localhost|127\.0\.0\.1):"
    r"(7770|7780)(?=[/?#\s\"']|$)", re.IGNORECASE
)


def _strings(value):
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for child in value.values():
            yield from _strings(child)
    elif isinstance(value, list):
        for child in value:
            yield from _strings(child)


def task_magento_services(task_path: Path, manifest: dict) -> list[str]:
    """Select lanes from the actual task setup and declared dependencies.

    The manifest preserves dependencies that are not exposed by a setup URL
    (e.g. a task that navigates to a service only after setup).
    """
    task = json.loads(task_path.read_text(encoding="utf-8"))
    ports = {
        int(match.group(1))
        for value in _strings(task.get("config", []))
        for match in _URL.finditer(value)
    }
    return [
        service for service, port in MAGENTO_PORTS.items()
        if port in ports or task["id"] in manifest.get(service, [])
    ]
