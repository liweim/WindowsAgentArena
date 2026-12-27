# OS-Symphony with local models and the existing Windows VM

The default search mode is now `windows`: the Searcher temporarily uses a
separate Chrome window/profile on the same Windows VM as the benchmark task.
No Linux image, search virtual environment, search-service process, or token is
required in this mode. Keep the upstream agent package already installed in
`_vendor`; the algorithm still comes from the official OS-Symphony repository.

All language-model roles use local `qwen3.8-27b`, including coder, summaries,
and OCR text selection. Grounding uses local `gta1-7b` through Arena’s normalized-coordinate grounding adapter. No cloud key or
cloud fallback is used. Model servers must already be running on host ports
30000 and 1235; the existing Arena launcher supplies their container URLs.

## What happens during a search

1. The task pauses while Symphony calls its Searcher.
2. The adapter records the foreground task window and creates a temporary,
   separate Chrome profile inside the Windows guest.
3. It opens the search URL without resetting the task VM, launching Linux tools,
   or reusing the task's browser profile.
4. The Searcher sees screenshots and uses local Qwen/GTA1 to operate that
   browser. Each action requires the owned browser to be focused first.
5. It closes only Chrome processes belonging to that temporary profile, removes
   its temporary profile where possible, and returns focus to the original window.
6. The main agent receives the tutorial and resumes with a fresh screenshot.

Search typing uses Windows Unicode keyboard events. It does not install Linux
clipboard tools or change the clipboard to paste text. Search action execution
uses the existing controller and does not reset the task or consume its outer
step counter. Search has its own budget (default 20 turns).

This is a shared-desktop adaptation of OS-Symphony, not its original separate
search-VM deployment. Browser cookies/tabs are separated by profile, but desktop
and operating-system effects are shared. A mistaken model hotkey can still
change the desktop. Test task resumption on a small sample before a full run.
Live Windows focus/keyboard handling has not been verified in the restricted
assistant environment. The adapter stops on focus failures instead of blindly
continuing actions in another application.

## Apply and run

After applying the Windows-search patch, keep the two model servers and your
normal Windows benchmark services running. From the Arena repository root:

```bash
bash scripts/run_os_symphony.sh --symphony-search-smoke
```

The smoke option opens and closes the actual guest search browser before the
selected task begins and saves `windows_search_smoke.png` in the task result
directory. It tests guest window handling; inspect the screenshot to confirm
website loading. It does not make model inference calls for the smoke itself.
The existing `test_one.json` selects the first task.

Once that succeeds, a normal one-task run is:

```bash
bash scripts/run_os_symphony.sh
```

For the existing full task manifest, preferably use a fresh output directory:

```bash
bash scripts/run_os_symphony.sh \
  --json-name evaluation_examples_windows/test_all.json \
  --result-dir /client/results/os_symphony_windows_trial_1
```

The launcher still uses your existing Windows VM storage and Arena Docker image.
No shared environment/controller/evaluator code is changed. Chrome, Python,
PyAutoGUI and PowerShell must already work in the Windows guest. Process/window
handling uses built-in Windows APIs and PowerShell; no additional guest Python
package is installed.

## Outputs and configuration

Results are under `client/results/os_symphony/<domain>/<task-id>/`, including
`result.txt`, `execution_log.json`, `traj.jsonl`, screenshots, optional recording,
and upstream `search_N/` artifacts. Logs record `search_mode` so shared-Windows
runs can be distinguished from the separate-Linux setup.

`--symphony-search-mode windows` is the default. The optional old Linux mode is
selected with `--symphony-search-mode linux` and still requires its service URL
and token-file arguments. The earlier Linux import fix is relevant only to that
optional service; it is unnecessary for Windows search.

The grounder's default coordinate space is normalized 0..1000. Use
`--symphony-grounding-space resized` only if your local UI-TARS deployment emits
smart-resized-image pixels. Verify accurate clicking before running all tasks.

If upstream has not yet been installed, use `python -m
mm_agents.os_symphony.install_upstream --source /path/to/clean/upstream` from the
client directory. Its installer records the source commit and preserves the
upstream license. Existing installations should be kept.

Offline tests from the client directory:

```bash
python -m unittest mm_agents.os_symphony.test_integration -v
```

These validate configuration, state cleanup, generated guest-code syntax and
mocked action routing. A real Windows smoke run is still required.
