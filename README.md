# A11yNeedBench

**Benchmarking GUI Agents for Users with Diverse Accessibility Needs**

A11yNeedBench is, to our knowledge, the first executable GUI agent benchmark focused on accessibility needs. Built on [Windows Agent Arena (WAA)](https://github.com/microsoft/WindowsAgentArena), it evaluates whether GUI agents accomplish everyday tasks and enable users with diverse accessibility needs to continue working independently after handoff.

This repository provides the benchmark tasks, Windows execution environment, deterministic evaluators, and **CondiGUI**, our training-free condition-driven GUI agent framework.

## A11yNeedBench

A11yNeedBench contains **159 executable Windows tasks** covering **14 accessibility needs** grounded in ISO/IEC 29138-1:2018, across four functional groups (visual, hearing, motor, and cognitive), seven workflow domains, and eight desktop and web applications. Each task pairs an everyday goal with a *handoff contract* specifying the observable accessibility requirements that must hold when the agent returns control to the user.

![A11yNeedBench task gallery showing eight representative tasks and their handoff contracts](misc/benchmark_gallery.png)

*Benchmark task gallery. Eight representative tasks span all four functional groups and seven workflow domains.*

- **Functional groups:** 39 visual, 39 hearing, 39 motor, and 42 cognitive tasks.
- **Workflow domains:** communication, consumption, health, information, management, mobility, and service.
- **Evaluation:** two deterministic evaluators independently check the task goal and the handoff contract. Joint success requires both checks to pass.
- **Validation:** over 800 person-hours of construction and quality control, four rounds of manual validation, and an accessibility expert review of 51 tasks with a mean rating of 2.93/3.

## CondiGUI

Across four representative GUI agent frameworks, only 46.3–55.6% of completed tasks satisfy the handoff contract. Our analysis of failed trajectories identifies five categories of delivery failures involving requirement interpretation, information acquisition, implementation, preservation, and verification.

CondiGUI is a training-free framework built on LocalLoop that addresses these failures through three components.

![CondiGUI framework illustrated through an appointment scheduling task](misc/method.png)

*Overview of CondiGUI, illustrated through an appointment scheduling task.*

1. **Condition decomposition.** Decompose the instruction into an ordered sequence of individually verifiable delivery conditions covering both task goals and accessibility requirements.
2. **Condition-aware execution.** Select relevant APIs and execution history using JEV, retain shared information in a global fact map, and carry previously verified conditions forward as preservation constraints.
3. **Condition-level verification and repair.** Verify each condition when completion is proposed, provide feedback for repair, and monitor previously satisfied conditions for unintended changes.

## Main Results

All frameworks use Qwen3.8-27B as the planning backbone with a 50-step interaction budget. Results are means ± sample standard deviations over two runs (seeds 42 and 43), as reported in the paper.

| Framework | SR (%) ↑ | TSR (%) ↑ | HSR (%) ↑ | HG (pp) ↓ | CHR (%) ↑ |
| --- | ---: | ---: | ---: | ---: | ---: |
| CoAct-1 | 8.8 ± 1.8 | 18.9 ± 2.7 | 34.9 ± 4.0 | **10.1 ± 0.9** | 46.5 ± 2.9 |
| Agent S3 | 20.4 ± 0.4 | 44.3 ± 4.0 | 51.6 ± 7.1 | 23.9 ± 4.4 | 46.3 ± 5.2 |
| HiSA | 25.2 ± 1.8 | 52.8 ± 5.3 | 51.3 ± 0.4 | 27.7 ± 3.6 | 47.7 ± 1.5 |
| LocalLoop | 28.3 ± 2.7 | 50.9 ± 5.3 | 55.3 ± 4.4 | 22.6 ± 2.7 | 55.6 ± 0.6 |
| **CondiGUI** | **48.1 ± 1.3** | **60.7 ± 0.4** | **70.8 ± 1.3** | 12.6 ± 1.8 | **79.3 ± 2.8** |

CondiGUI improves joint success from 28.3% to 48.1% over LocalLoop (+19.8 percentage points) and reduces the handoff gap from 22.6 to 12.6 percentage points. It also improves success rates on OSWorld-Verified (+5.4 pp) and WindowsAgentArena (+1.7 pp).

## Browse the supplementary task gallery

The review repository includes a self-contained website with task screenshots, complete user instructions, and a sortable benchmark results table. It can be viewed locally without setting up the benchmark environment.

From the root of the downloaded or extracted repository, start a local HTTP server:

```bash
python3 -m http.server 8080 --bind 127.0.0.1 --directory docs
```

Open [http://127.0.0.1:8080/](http://127.0.0.1:8080/) in your browser. Select a task screenshot to view the original image and full instruction. Use the Previous and Next buttons to browse the gallery, or return to the homepage to filter tasks and sort the results table.

Press Ctrl+C in the terminal to stop the server.

## Getting Started

The deployment workflow consists of preparing the Windows VM, starting the self-hosted websites and model services, and running the benchmark.

### 1. Prerequisites

- A Linux host (or WSL 2) with Docker installed and running, preferably with KVM acceleration.
- Python 3.9 for host-side benchmark scripts, with `qemu-img` (from `qemu-utils`) and `flock` (from `util-linux`) installed.
- At least 8 GB of RAM and 8 CPU cores available per Windows VM by default, plus sufficient disk space for the Windows image, task overlays, and self-hosted website assets.
- A Windows 11 Enterprise Evaluation ISO (English, United States).
- An OpenAI-compatible model server and the auxiliary inference services described below for running CondiGUI. GPU memory requirements depend on the models and the number of concurrent inference requests.

From the root of the downloaded repository, create a Python environment and install the host dependencies.

```bash
conda create -n winarena python=3.9 -y
conda activate winarena
pip install -r requirements.txt
```

On Ubuntu or Debian, install the VM isolation utilities if they are missing.

```bash
sudo apt-get install qemu-utils util-linux
```

### 2. Build the Docker Image

A11yNeedBench uses the WAA Docker and QEMU infrastructure. Pull the base image and build the development image with the benchmark code and dependencies.

```bash
docker pull windowsarena/winarena-base:latest
(cd scripts && ./build-container-image.sh --mode dev)
```

The resulting image is `windowsarena/winarena-dev:latest`. If you need to rebuild the base image as well, use `--build-base-image true`.

### 3. Prepare the Windows VM

1. Download the Windows 11 Enterprise Evaluation ISO from the [Microsoft Evaluation Center](https://info.microsoft.com/ww-landing-windows-11-enterprise.html).
2. Rename it to `setup.iso` and place it under `src/win-arena-container/vm/image/`.
3. Run the automated provisioning command once. This installs Windows, benchmark applications, and the Python server used to execute GUI actions and evaluate tasks.

```bash
mkdir -p src/win-arena-container/vm/storage
(cd scripts && ./run.sh --mode dev --prepare-image true \
  --skip-build true --start-client false --browser-port 8006 \
  --container-name winarena)
```

Monitor the installation at <http://localhost:8006>. Let the provisioning process complete and shut down automatically. The golden VM image is saved under `src/win-arena-container/vm/storage/`, including `data.img` and its associated VM state files.

Each benchmark task runs with an isolated VM storage overlay backed by the golden image. Keep a backup of the prepared storage to reuse across experiments. If Windows-side installation scripts change, prepare a new golden image after backing up the existing storage.

## Self-Hosted Services

To reproduce web-based tasks consistently, A11yNeedBench uses local website snapshots inherited from [WebArena](https://github.com/web-arena-x/webarena). Start these services on the host running the Windows VM.

| Service | URL inside the Windows VM | Required asset |
| --- | --- | --- |
| OneStopShop | `http://host.docker.internal:7770/` | `shopping_final_0712.tar` |
| E-commerce CMS | `http://host.docker.internal:7780/admin` | `shopping_admin_final_0719.tar` |
| Wikipedia | `http://host.docker.internal:8888/` | `wikipedia_en_all_maxi_2022-05.zim` |
| Reddit-style forum | `http://host.docker.internal:9999/` | `postmill-populated-exposed-withimg.tar` |

The shopping service also exposes MySQL on port `13306` for task-specific cart resets. The CMS benchmark login is `admin` / `admin1234`.

### 1. Obtain the Website Assets

Obtain the listed Docker image archives and the Wikipedia ZIM snapshot using WebArena's self-hosting resources. Place the four files in `~/docker-images/` (or another directory of your choice).

### 2. Start the Services

Deploy the four website services using the commands below. Run them from the directory containing the website assets.

```bash
cd ~/docker-images

# OneStopShop
docker load --input shopping_final_0712.tar
docker run --name shopping -p 7770:80 -p 13306:3306 -d shopping_final_0712

# E-commerce CMS
docker load --input shopping_admin_final_0719.tar
docker run --name shopping_admin -p 7780:80 -d shopping_admin_final_0719

# Wikipedia
docker run --name wikipedia -d -v "$PWD:/data:ro" -p 8888:80 \
  ghcr.io/kiwix/kiwix-serve:3.3.0 wikipedia_en_all_maxi_2022-05.zim

# Reddit-style forum
docker load --input postmill-populated-exposed-withimg.tar
docker run --name forum -p 9999:80 -d postmill-populated-exposed-withimg
```

Once Magento has initialized (allow approximately one minute), run these commands from the repository root to configure both Magento services for the VM and enable cart resets.

```bash
bash scripts/magento-base-url.sh shopping 7770
bash scripts/magento-base-url.sh shopping_admin 7780

docker exec shopping mysql -uroot -p1234567890 -e \
  "GRANT ALL ON magentodb.* TO 'magentouser'@'%' IDENTIFIED BY 'MyPassword'; FLUSH PRIVILEGES;"
```

Verify that the services are reachable from the Windows guest using the URLs in the table. The Magento base URLs use `host.docker.internal` so that redirects remain accessible inside the VM. For the full setup reference, see [Self-Hosted Services](paper/README.md#self-hosted-services).

## Model Services

CondiGUI uses Qwen3.8-27B for global planning, visual grounding, and state management. It also uses Parakeet for audio transcription and Decider for JEV API selection and memory filtering.

Create a separate inference environment on the host (or use an existing compatible environment) and install the model service dependencies.

```bash
conda create -n winarena-inference python=3.11 -y
conda activate winarena-inference
pip install -r requirements-vllm.txt
```

### 1. Qwen3.8-27B

Serve the planning model through an OpenAI-compatible vLLM endpoint on port `30000`, using the model name expected by the agent. Set `LOCAL_API_KEY` to a key of your choice and keep the server running in a separate terminal.

```bash
export LOCAL_API_KEY='<your-local-api-key>'
vllm serve Qwen/Qwen3.8-27B \
  --served-model-name qwen3.8-27b \
  --host 0.0.0.0 --port 30000 --api-key "$LOCAL_API_KEY"
```

Adjust the vLLM deployment options to suit your GPU configuration. The benchmark container accesses this service at `http://host.docker.internal:30000/v1`.

### 2. Parakeet ASR and Decider

Download the `parakeet-tdt-0.6b-v2.nemo` checkpoint from [NVIDIA Parakeet](https://huggingface.co/nvidia/parakeet-tdt-0.6b-v2) and the [Mapika/decider-2b](https://huggingface.co/Mapika/decider-2b) model into local directories. From the repository root, start the following services in separate terminals with the inference environment activated.

```bash
PARAKEET_MODEL=/path/to/parakeet-tdt-0.6b-v2.nemo \
PARAKEET_DEVICE=auto \
python -m uvicorn mm_agents.parakeet_asr.server:app \
  --app-dir src/win-arena-container/client --host 0.0.0.0 --port 18765
```

```bash
DECIDER_MODEL=/path/to/decider-2b \
DECIDER_DEVICE=auto \
DECIDER_USE_GRAPHS=false DECIDER_SHARED_FORK_GB=1 \
python -m uvicorn mm_agents.decider_service.server:app \
  --app-dir src/win-arena-container/client --host 0.0.0.0 --port 18766
```

Check the inference endpoints before starting an experiment.

```bash
curl -f http://localhost:30000/v1/models -H "Authorization: Bearer $LOCAL_API_KEY"
curl -f http://localhost:18765/healthz
curl -f http://localhost:18766/healthz
```

See the [Parakeet ASR](src/win-arena-container/client/mm_agents/parakeet_asr/README.md) and [Decider](src/win-arena-container/client/mm_agents/decider_service/README.md) service documentation for additional options, including device and GPU memory settings.

## Run the Benchmark

### 1. Select a Task Set

Task manifests reside in [`evaluation_examples_windows/`](src/win-arena-container/client/evaluation_examples_windows/).

| Manifest | Tasks | Usage |
| --- | ---: | --- |
| `test_one.json` | 1 | Smoke test |
| `test_small.json` | 53 | Smaller evaluation subset |
| `test_all.json` | 159 | Full A11yNeedBench evaluation |

### 2. Run CondiGUI

Use [`scripts/run_condigui.sh`](scripts/run_condigui.sh), which selects CondiGUI and configures all three model roles, a 2,048-token thinking budget, and a 50-step interaction budget. By default, it evaluates `test_small.json` with one worker and preserves existing results.

From the repository root, activate the host environment and export the API key used by your vLLM server (alternatively, put `LOCAL_API_KEY` in `.env.vllm` in the repository root).

```bash
conda activate winarena
export LOCAL_API_KEY='<your-local-api-key>'

# Single-task smoke test
bash scripts/run_condigui.sh \
  --json-name evaluation_examples_windows/test_one.json \
  --result-dir /client/results/condigui_smoke \
  --browser-port 8006
```

To reproduce the full benchmark run, select `test_all.json` and a fresh result directory.

```bash
bash scripts/run_condigui.sh \
  --json-name evaluation_examples_windows/test_all.json \
  --result-dir /client/results/condigui_full
```

Both commands launch a background process. Monitor progress with `tail -f scripts/nohup_condigui.out`. Wait for the smoke test to finish before launching the full run. The smoke test VM is visible at <http://localhost:8006> while running.

Results under `/client/results/` are stored on the host in `src/win-arena-container/client/results/`. The commands explicitly set this path so that they work regardless of the repository's location.

### 3. Parallel Runs and Other Agents

The launcher accepts `--num-workers <N>` for concurrent tasks, `--ram-size` and `--cpu-cores` for VM resource allocation, and `--clean-results false` to resume a run from the selected result directory. Each worker uses a fresh task overlay. The scheduler coordinates tasks that share mutable self-hosted services.

For example, to run the full benchmark with four workers:

```bash
bash scripts/run_condigui.sh \
  --json-name evaluation_examples_windows/test_all.json \
  --result-dir /client/results/condigui_full --num-workers 4
```

The repository also includes launch scripts for the evaluated baseline frameworks ([Agent S3](scripts/run_agents3.sh), [CoAct-1](scripts/run_coact.sh), [HiSA](scripts/run_hisa.sh), and [LocalLoop](scripts/run_localloop.sh)) and CondiGUI ablations in [`scripts/`](scripts/). Set up the corresponding model endpoints and override `--json-name` and `--result-dir` as needed.

For agent development and the underlying VM and cloud infrastructure, see the [WAA agent development guide](docs/Develop-Agent.md) and [WAA deployment documentation](https://github.com/microsoft/WindowsAgentArena). Self-hosted services must be reachable from the workers when deploying on other hosts.

## Evaluation Results

The benchmark reports five success and handoff metrics.

- **TSR** (task success rate) measures the proportion of tasks whose goal is achieved.
- **HSR** (handoff success rate) measures the proportion of tasks whose handoff contract is satisfied.
- **SR** (joint success rate) measures the proportion of tasks for which both checks pass in the same episode. This is the primary metric.
- **HG** (handoff gap = TSR − SR) measures the proportion of all evaluated tasks completed without satisfying the handoff contract, expressed in percentage points.
- **CHR** (conditional handoff rate = SR / TSR) measures the proportion of completed tasks that also satisfy the handoff contract.

Each task produces a `result.txt` score and an `execution_log.json` containing the evaluation results, trajectory, and available execution statistics. Results are grouped by user group and task ID.

To aggregate task outcome, accessibility requirement satisfaction, overall success rate, and efficiency statistics, use the benchmark's `summary` function. The following command runs it with the dependencies installed in the Docker image.

```bash
docker run --rm -v "$PWD/src/win-arena-container/client:/client" \
  -w /client --entrypoint python3 windowsarena/winarena-dev:latest \
  -c 'from mm_agents.utils import summary; summary("results/condigui_full", "evaluation_examples_windows/test_all.json")'
```

Use the same manifest and result directory as the experiment being summarized. The summary also reports remaining tasks and execution errors.

## Repository Structure

```text
misc/                                         # Benchmark task gallery and CondiGUI method figure
docs/                                         # Supplementary task gallery website
scripts/                                      # Build, deployment, and experiment launchers
src/win-arena-container/
├── client/
│   ├── evaluation_examples_windows/          # Task definitions and manifests
│   │   └── examples/                         # Visual, hearing, motor, and cognitive tasks
│   ├── desktop_env/                          # Execution environment and deterministic evaluators
│   └── mm_agents/                            # Agent implementations
│       ├── condigui/                          # CondiGUI
│       ├── parakeet_asr/                      # Audio transcription service
│       └── decider_service/                   # Decider inference service
└── vm/                                      # Windows VM provisioning and server
paper/                                       # Benchmark annotations and construction guidelines
```

## Acknowledgements

A11yNeedBench builds on [Windows Agent Arena](https://github.com/microsoft/WindowsAgentArena), [OSWorld](https://github.com/xlang-ai/OSWorld), and [WebArena](https://github.com/web-arena-x/webarena). We thank the authors of these projects for their open-source infrastructure.

## License

This repository is distributed under the [MIT License](LICENSE).
