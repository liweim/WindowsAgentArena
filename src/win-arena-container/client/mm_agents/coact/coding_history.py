"""Save coding conversations without serializing in-memory screenshots."""

import json
import os
import tempfile
from pathlib import Path


def save_coding_history(path, history):
    def without_images(value):
        if isinstance(value, dict):
            if value.get("type") == "image_url":
                return {"type": "image_url", "image_url": {"url": "<image>"}}
            return {key: without_images(item) for key, item in value.items()}
        if isinstance(value, list):
            return [without_images(item) for item in value]
        return value

    # Serialize before touching disk, then replace atomically so readers never
    # observe a partial JSON document, even if serialization or writing fails.
    payload = json.dumps(without_images(history))
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", dir=path.parent, delete=False) as stream:
            temporary = stream.name
            stream.write(payload)
        os.replace(temporary, path)
    finally:
        if temporary is not None and os.path.exists(temporary):
            os.unlink(temporary)
