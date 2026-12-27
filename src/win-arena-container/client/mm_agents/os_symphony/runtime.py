"""Load the upstream algorithm with narrowly scoped Arena compatibility hooks."""

import json
from pathlib import Path
import sys

from .local_engine import LocalEngine, local_engine_module
from .python_compat import install_annotation_compatibility

PACKAGE = Path(__file__).resolve().parent


def load_upstream():
    source = PACKAGE / "_vendor" / "os_symphony"
    if not (source / "agents/os_symphony.py").is_file():
        raise RuntimeError(
            "Install upstream first: python -m mm_agents.os_symphony_fix.install_upstream "
            "[--source /path/to/clean/OS-Symphony]"
        )
    import mm_agents.os_symphony as package
    if str(source) not in package.__path__:
        package.__path__.append(str(source))
    # Upstream uses Python 3.10 union annotations; Arena's image runs Python 3.9.
    # Postpone only vendor annotations without modifying its recorded source.
    install_annotation_compatibility(source)
    engine_name = "mm_agents.os_symphony_fix.core.engine"
    if engine_name not in sys.modules:
        # All six model roles use local clients. Never initialize the vendor cloud engine.
        sys.modules[engine_name] = local_engine_module()
    elif getattr(sys.modules[engine_name], "LMMEngineOpenAI", None) is not LocalEngine:
        raise RuntimeError("Symphony's cloud engine was imported before local initialization")
    return json.loads((PACKAGE / "_vendor/SOURCE.json").read_text())


class WindowsController:
    """Keep upstream coder calls away from Bash on a Windows guest."""

    def __init__(self, controller):
        self.controller = controller

    def run_python_script(self, code):
        result = self.controller.run_python_script(code)
        if not isinstance(result, dict):
            return {"status": "error", "error": "Windows returned no execution result", "return_code": -1}
        return result

    def run_bash_script(self, code, timeout=30):
        # Do not reinterpret Bash as PowerShell. Tell the coder to retry using Python.
        return {"status": "error", "return_code": -1,
                "error": "This is Windows without Bash. Rewrite the operation as Python; "
                         "use subprocess for Windows commands if needed."}

    def __getattr__(self, name):
        return getattr(self.controller, name)


class WindowsEnv:
    def __init__(self, env):
        self.env = env
        self.controller = WindowsController(env.controller)

    def __getattr__(self, name):
        return getattr(self.env, name)


def build_agent(env, search_env, args):
    from mm_agents.os_symphony_fix.agents.os_aci import OSACI
    from mm_agents.os_symphony_fix.agents.os_symphony import OSSymphony

    def role(name):
        # "openai" selects upstream's message format, not a cloud backend: runtime
        # replaces that engine only inside the OS-Symphony namespace.
        return dict(engine_type="openai", model=args.model, agent_name=name,
                    temperature=args.temperature, max_tokens=args.max_tokens,
                    seed=args.seed, top_p=args.top_p, top_k=args.top_k)

    orchestrator, memoryer = role("orchestrator"), role("memoryer")
    orchestrator.update(tool_config=str(PACKAGE / "_vendor/os_symphony/tool/all_tool_config.yaml"),
                        keep_first_image=True)
    memoryer["max_images"] = args.symphony_memory_images
    coder, searcher = role("coder"), role("searcher")
    coder["budget"] = args.symphony_coder_budget
    searcher.update(budget=args.symphony_search_budget, type="vlm", engine="duckduckgo")
    grounder = role("grounder")
    grounder.update(model="ui-tars-1.5-7b", backend_model=args.symphony_grounder_model,
                    grounding_width=1000, grounding_height=1000,
                    grounding_smart_resize=args.symphony_grounding_space == "resized",
                    grounder_zoom_in_time=1)
    aci = OSACI(env=WindowsEnv(env), search_env=search_env, platform="windows",
                client_password="", engine_params_for_ocr=role("ocr"),
                engine_params_for_grounder=grounder, engine_params_for_coder=coder,
                engine_params_for_searcher=searcher, screen_width=args.screen_width,
                screen_height=args.screen_height)
    if args.symphony_search_mode == "windows":
        from .windows_search import adapt_searcher
        adapt_searcher(aci.searcher_agent, search_env)

    # Search and task screenshots can have different actual resolutions.
    # Upstream caches the main screen dimensions; refresh them from each image.
    original_ground = aci.grounder_agent.generate_coords

    def ground(ref_expr, obs, *positional, **kwargs):
        import io
        from PIL import Image
        with Image.open(io.BytesIO(obs["screenshot"])) as screenshot:
            aci.grounder_agent.screen_width, aci.grounder_agent.screen_height = screenshot.size
            if args.symphony_grounder_model == "gta1-7b":
                # GTA1 returns pixels in its preprocessed image; the private adapter
                # maps those pixels back using the recorded resize dimensions.
                from mm_agents.os_symphony.llm import SingleCallGroundingAdapter
                adapter = SingleCallGroundingAdapter(
                    aci.grounder_agent.grounding_model.engine.client)
                detail = positional[0] if positional else kwargs.get("detail", False)
                if detail:
                    return [obs["screenshot"], 0, 0]
                try:
                    return list(adapter.ground_point(ref_expr, screenshot.convert("RGB")))
                finally:
                    result_dir = getattr(aci, "result_dir", None)
                    trace = getattr(aci.grounder_agent.grounding_model.engine.client,
                                    "last_gta1_trace", None)
                    if isinstance(result_dir, (str, Path)) and isinstance(trace, dict) and trace:
                        with (Path(result_dir) / "grounding.jsonl").open("a", encoding="utf-8") as stream:
                            stream.write(json.dumps(dict(target=ref_expr, **trace), default=str) + "\n")
        return original_ground(ref_expr, obs, *positional, **kwargs)

    aci.grounder_agent.generate_coords = ground
    agent = OSSymphony(orchestrator, memoryer, aci, platform="windows", client_password="",
                       max_trajectory_length=args.max_trajectory_length, enable_reflection=True)
    return agent
