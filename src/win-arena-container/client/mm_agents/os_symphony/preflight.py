"""Check local model IDs, upstream code, and the search desktop before execution."""

import importlib.util
import json
import os
from pathlib import Path
from urllib import request
from urllib.error import URLError

from .local_engine import validate_local_url
from .runtime import load_upstream
from .search_env import RemoteSearchEnv


def check_models(url, model):
    validate_local_url(url)
    opener = request.build_opener(request.ProxyHandler({}))
    try:
        with opener.open(url.rstrip("/") + "/models", timeout=15) as response:
            names = [record["id"] for record in json.load(response)["data"]]
    except URLError as exc:
        raise RuntimeError(
            f"Cannot reach model {model!r} at {url}: {exc.reason}. "
            "Check that the model server is running and its API URL is correct."
        ) from exc
    if model not in names:
        raise ValueError(f"{url} serves {names}, expected {model!r}")
    return names


def check(args):
    for name in ("openai", "PIL", "numpy", "easyocr", "imagehash", "skimage",
                 "pytesseract", "yaml", "backoff", "requests"):
        if importlib.util.find_spec(name) is None:
            raise RuntimeError(f"Missing dependency {name}; use the Arena client environment")
    source = load_upstream()
    # Fail on incompatible upstream imports before resetting a benchmark task.
    from mm_agents.os_symphony_fix.agents.os_symphony import OSSymphony
    from mm_agents.os_symphony_fix.agents.os_aci import OSACI
    from mm_agents.os_symphony.llm import MODEL_CONFIGS, LOCAL_API_URL, GTA1_API_URL, UITARS_API_URL

    if getattr(MODEL_CONFIGS.get(args.model), "client_class", None) != "LocalLLM":
        raise ValueError("OS-Symphony requires a locally configured language model")
    qwen_url = LOCAL_API_URL
    if args.symphony_grounder_model == "gta1-7b":
        ground_url = GTA1_API_URL
    else:
        ground_url = UITARS_API_URL
    check_models(qwen_url, args.model)
    check_models(ground_url, args.symphony_grounder_model)
    if args.symphony_search_mode == "windows":
        # Guest browser availability is checked when the live Windows VM is used.
        # There is deliberately no Linux controller import or service connection.
        return source, None
    token = Path(args.symphony_search_token_file).read_text().strip()
    search = RemoteSearchEnv(args.symphony_search_url, token)
    health = search.call("/health")
    if health.get("platform") != "linux" or health.get("protocol") != 1:
        raise ValueError("Expected a compatible dedicated Linux search service")
    return source, search


def main():
    import sys
    from mm_agents.cli import parse_agent_args
    args = parse_agent_args(["--agent", "os_symphony"] + sys.argv[1:])
    source, _ = check(args)
    print(json.dumps({"ok": True, "source": source, "language_model": args.model,
                      "grounder": args.symphony_grounder_model,
                      "search_mode": args.symphony_search_mode,
                      "note": "Connectivity/import checks only; run one task to verify vision and grounding."}, indent=2))


if __name__ == "__main__":
    main()
