"""Install an auditable upstream checkout without replacing Arena packages."""

import argparse
import json
from pathlib import Path
import shutil
import subprocess
import tempfile

PACKAGE = Path(__file__).resolve().parent
UPSTREAM = "https://github.com/OS-Copilot/OS-Symphony.git"


def install(source=None, revision="main"):
    destination = PACKAGE / "_vendor"
    if destination.exists():
        raise FileExistsError(f"Refusing to overwrite {destination}; inspect/remove it explicitly")
    with tempfile.TemporaryDirectory(prefix="symphony-source-") as temp:
        checkout = Path(source).resolve() if source else Path(temp) / "source"
        if source is None:
            subprocess.run(["git", "clone", UPSTREAM, str(checkout)], check=True)
            subprocess.run(["git", "-C", str(checkout), "checkout", "--detach", revision], check=True)
        commit = subprocess.check_output(["git", "-C", str(checkout), "rev-parse", "HEAD"], text=True).strip()
        if subprocess.check_output(["git", "-C", str(checkout), "status", "--porcelain"], text=True).strip():
            raise ValueError("Use a clean upstream checkout so the recorded revision is reproducible")
        package = checkout / "mm_agents" / "os_symphony"
        required = ("agents/os_symphony.py", "agents/os_aci.py", "core/mllm.py",
                    "utils/process_context.py", "tool/all_tool_config.yaml")
        for name in required:
            if not (package / name).is_file():
                raise FileNotFoundError(f"Unsupported upstream layout: missing {name}")
        staged = Path(temp) / "staged"
        shutil.copytree(package, staged / "os_symphony",
                        ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
        shutil.copy2(checkout / "LICENSE", staged / "LICENSE")
        (staged / "SOURCE.json").write_text(json.dumps({"repository": UPSTREAM, "commit": commit}, indent=2) + "\n")
        shutil.move(str(staged), destination)
    print(f"Installed OS-Symphony {commit} into {destination}")
    print("Record SOURCE.json with your experiment; use --revision COMMIT to reproduce it.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", help="Existing clean upstream checkout (offline installation)")
    parser.add_argument("--revision", default="main", help="Git revision for a fresh clone; prefer a commit SHA")
    args = parser.parse_args()
    if args.source and args.revision != "main":
        parser.error("--revision applies to a clone; check out the desired commit in --source first")
    install(args.source, args.revision)


if __name__ == "__main__":
    main()
