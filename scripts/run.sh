#!/bin/bash
set -e

SCRIPT_DIR=$( cd -- "$( dirname -- "${BASH_SOURCE[0]}" )" &> /dev/null && pwd )
source "$SCRIPT_DIR/shared.sh"

mode="azure"
prepare_image=false
skip_build=false
interactive=false
connect=false
use_kvm=true
ram_size=8G
cpu_cores=8
mount_vm_storage=true
vm_storage_path=""
ephemeral_vm_storage=false
mount_client=true
mount_server=true
container_name=""
browser_port=""
rdp_port=""
start_client=true
agent="navi"
model="gpt-4-vision-preview"
temperature=0
seed=42
top_p=0.95
top_k=20
som_origin="oss"
a11y_backend="uia"
gpu_enabled=false
clean_results=true
worker_id=0
num_workers=1
result_dir="./results"
json_name="evaluation_examples_windows/test_all.json"
diff_lvl="normal"
remove_container=true
storage_base_path=""
OPENAI_API_KEY=""
AZURE_API_KEY=""
AZURE_ENDPOINT=""
method_cli_args=()

while [[ $# -gt 0 ]]; do
    case "$1" in
        --container-name) container_name="$2"; shift 2 ;;
        --prepare-image) prepare_image=$2; shift 2 ;;
        --skip-build) skip_build=$2; shift 2 ;;
        --interactive) interactive=$2; shift 2 ;;
        --connect) connect=$2; shift 2 ;;
        --use-kvm) use_kvm=$2; shift 2 ;;
        --ram-size) ram_size=$2; shift 2 ;;
        --cpu-cores) cpu_cores=$2; shift 2 ;;
        --mount-vm-storage) mount_vm_storage=$2; shift 2 ;;
        --vm-storage-path) vm_storage_path=$2; shift 2 ;;
        --ephemeral-vm-storage) ephemeral_vm_storage=$2; shift 2 ;;
        --mount-client) mount_client=$2; shift 2 ;;
        --mount-server) mount_server=$2; shift 2 ;;
        --browser-port) browser_port="$2"; shift 2 ;;
        --rdp-port) rdp_port="$2"; shift 2 ;;
        --start-client) start_client=$2; shift 2 ;;
        --agent) agent=$2; shift 2 ;;
        --model) model=$2; shift 2 ;;
        --temperature) temperature=$2; shift 2 ;;
        --seed) seed=$2; shift 2 ;;
        --top-p|--top_p) top_p=$2; shift 2 ;;
        --top-k|--top_k) top_k=$2; shift 2 ;;
        --som-origin) som_origin=$2; shift 2 ;;
        --a11y-backend) a11y_backend=$2; shift 2 ;;
        --gpu-enabled) gpu_enabled=$2; shift 2 ;;
        --clean-results) clean_results=$2; shift 2 ;;
        --worker-id) worker_id=$2; shift 2 ;;
        --num-workers) num_workers=$2; shift 2 ;;
        --result-dir) result_dir=$2; shift 2 ;;
        --json-name) json_name=$2; shift 2 ;;
        --diff-lvl) diff_lvl=$2; shift 2 ;;
        --remove-container) remove_container=$2; shift 2 ;;
        --isolate-*) log_error_exit "Task-isolation options do not exist; task execution is always isolated." ;;
        --storage-base-path) storage_base_path=$2; shift 2 ;;
        --openai-api-key) OPENAI_API_KEY="$2"; shift 2 ;;
        --azure-api-key) AZURE_API_KEY="$2"; shift 2 ;;
        --azure-endpoint) AZURE_ENDPOINT="$2"; shift 2 ;;
        --mode) mode=$2; shift 2 ;;
        --help) echo "Usage: $0 [options]"; exit 0 ;;
        *) method_cli_args+=("$1"); shift ;;
    esac
done

if [[ -z ${LOCAL_API_KEY:-} && -r "$SCRIPT_DIR/../.env.qwen-vllm" ]]; then
    source "$SCRIPT_DIR/../.env.qwen-vllm"
    export LOCAL_API_KEY
fi

task_execution=false
if [ "$start_client" = true ] && [ "$prepare_image" = false ] && \
   [ "$connect" = false ] && [ "$interactive" = false ]; then
    task_execution=true
fi

if [ "$task_execution" = true ]; then
    if [ "$ephemeral_vm_storage" = true ]; then
        log_error_exit "Task execution only supports per-task isolation; --ephemeral-vm-storage is not allowed."
    fi
fi

if ! [[ "$num_workers" =~ ^[1-9][0-9]*$ ]]; then
    log_error_exit "--num-workers must be a positive integer."
fi
if ! [[ "$worker_id" =~ ^[0-9]+$ ]]; then
    log_error_exit "--worker-id must be a non-negative integer."
fi
if ! [[ "$cpu_cores" =~ ^[1-9][0-9]*$ ]]; then
    log_error_exit "--cpu-cores must be a positive integer."
fi
num_workers=$((10#$num_workers))
cpu_cores=$((10#$cpu_cores))

memory_to_bytes() {
    local value=${1^^}
    local number unit multiplier

    value=${value%B}
    if ! [[ "$value" =~ ^([1-9][0-9]*)([KMGT]?)$ ]]; then
        log_error_exit "--ram-size must be an integer optionally followed by K, M, G, or T."
    fi
    number=$((10#${BASH_REMATCH[1]}))
    unit=${BASH_REMATCH[2]}
    case "$unit" in
        K) multiplier=$((1024)) ;;
        M) multiplier=$((1024 ** 2)) ;;
        G) multiplier=$((1024 ** 3)) ;;
        T) multiplier=$((1024 ** 4)) ;;
        '') multiplier=1 ;;
    esac
    echo $((number * multiplier))
}

format_gib() {
    awk -v bytes="$1" 'BEGIN { printf "%.1f GiB", bytes / 1024 / 1024 / 1024 }'
}

ram_bytes=$(memory_to_bytes "$ram_size")

check_host_resources() {
    local concurrent_workers=$1
    local required_memory_bytes required_cpu_cores
    local available_memory_kib available_memory_bytes
    local available_cpu_cores

    required_memory_bytes=$((concurrent_workers * ram_bytes))
    required_cpu_cores=$((concurrent_workers * cpu_cores))
    available_memory_kib=$(awk '/^MemAvailable:/ { print $2; exit }' /proc/meminfo)
    available_cpu_cores=$(nproc 2>/dev/null) || \
        log_error_exit "Unable to determine available CPU cores with nproc."

    if ! [[ "$available_memory_kib" =~ ^[1-9][0-9]*$ ]]; then
        log_error_exit "Unable to determine available memory from /proc/meminfo."
    fi
    if ! [[ "$available_cpu_cores" =~ ^[1-9][0-9]*$ ]]; then
        log_error_exit "Unable to determine available CPU cores with nproc."
    fi
    available_memory_bytes=$((available_memory_kib * 1024))

    echo "Host resource check: ${concurrent_workers} concurrent worker(s)"
    echo "  Memory: need $(format_gib "$required_memory_bytes") (${ram_size} each), available $(format_gib "$available_memory_bytes")"
    echo "  CPU: need ${required_cpu_cores} core(s) (${cpu_cores} each), available ${available_cpu_cores}"

    if [ "$available_memory_bytes" -lt "$required_memory_bytes" ]; then
        echo "Error: Insufficient available memory for $concurrent_workers concurrent worker(s)." >&2
        log_error_exit "Reduce --num-workers or --ram-size and try again."
    fi
}

if [ "$connect" != true ]; then
    concurrent_workers=1
    if [ "$task_execution" = true ]; then
        concurrent_workers=$num_workers
    fi
    check_host_resources "$concurrent_workers"
fi

# Task runs consist of automatically named worker containers. Keep the old
# default name for setup and interactive sessions, where there is one container.
run_id="$(date +%Y%m%d-%H%M%S)-$$"
safe_agent=${agent//[^a-zA-Z0-9_.-]/-}
if [ -z "$container_name" ]; then
    if [ "$task_execution" = true ]; then
        container_name="a11yarena-${safe_agent}-${run_id}"
    else
        container_name="a11yarena"
    fi
fi
container_name_base="$container_name"

# The outer launcher owns only container/VM options. Preserve every other
# token for the selected agent's parser inside the client.
WAA_TASK_CONFIG_BASE_DIR=$(dirname -- "$json_name")
export WAA_TASK_CONFIG_BASE_DIR
if [ ${#method_cli_args[@]} -gt 0 ]; then
    printf -v method_cli_serialized '%q ' "${method_cli_args[@]}"
    MM_AGENTS_EXTRA_ARGS="${MM_AGENTS_EXTRA_ARGS:+$MM_AGENTS_EXTRA_ARGS }$method_cli_serialized"
    export MM_AGENTS_EXTRA_ARGS
fi

if [ "$mode" = "dev" ]; then
  winarena_image_name="winarena-$mode"
else
  winarena_image_name="winarena"
fi
winarena_image_tag="${WINARENA_IMAGE_TAG:-latest}"
winarena_full_image_name="windowsarena/$winarena_image_name"

if ! docker info >/dev/null 2>&1; then
    log_error_exit "Docker daemon is not running. Please start Docker and try again."
fi

if ! docker image inspect "${winarena_full_image_name}:${winarena_image_tag}" >/dev/null 2>&1; then
    echo "Docker image ${winarena_full_image_name}:${winarena_image_tag} not found."
    if [ "$skip_build" = true ]; then
        log_error_exit "The skip_build flag is set to true, but the image was not found."
    fi
fi

vm_setup_image_path=$(getrealpath "$SCRIPT_DIR/../src/win-arena-container/vm/image")
vm_storage_mount_path=$(getrealpath "$SCRIPT_DIR/../src/win-arena-container/vm/storage")
if [ -n "$vm_storage_path" ]; then
    vm_storage_mount_path=$(getrealpath "$vm_storage_path")
fi
if [ -n "$storage_base_path" ]; then
    vm_storage_base_path=$(getrealpath "$storage_base_path")
else
    vm_storage_base_path="$vm_storage_mount_path"
fi
server_mount_path=$(getrealpath "$SCRIPT_DIR/../src/win-arena-container/vm/setup")
client_mount_path=$(getrealpath "$SCRIPT_DIR/../src/win-arena-container/client")
locallstc_root_path=$(getrealpath "$SCRIPT_DIR/../../..")
entry_script_path=$(getrealpath "$SCRIPT_DIR/../src/win-arena-container/entry.sh")
entry_setup_script_path=$(getrealpath "$SCRIPT_DIR/../src/win-arena-container/entry_setup.sh")
start_client_script_path=$(getrealpath "$SCRIPT_DIR/../src/win-arena-container/start_client.sh")
network_script_path=$(getrealpath "$SCRIPT_DIR/../src/win-arena-container/fix_az_network.sh")
task_json_mount_path=""

echo "Using VM Setup Image path: $vm_setup_image_path"
echo "Using VM storage mount path: $vm_storage_mount_path"
echo "Using server mount path: $server_mount_path"
echo "Using client mount path: $client_mount_path"

if [ ! -e /dev/kvm ]; then
    echo "/dev/kvm not found. Setting use_kvm to false."
    use_kvm=false
fi

build_container_image() {
    echo "Building Container Image..."
    source "$SCRIPT_DIR/build-container-image.sh" --mode $mode --image-tag "$winarena_image_tag"
}

ephemeral_vm_storage_dir=""

cleanup_ephemeral_vm_storage() {
    if [ -n "$ephemeral_vm_storage_dir" ] && [ -d "$ephemeral_vm_storage_dir" ]; then
        echo "Removing ephemeral VM storage directory: $ephemeral_vm_storage_dir"
        rm -rf "$ephemeral_vm_storage_dir"
    fi
}

prepare_vm_storage_mount_path() {
    if [ "$mount_vm_storage" != true ] || [ "$ephemeral_vm_storage" != true ]; then
        return
    fi
    if [ "$prepare_image" = true ]; then
        log_error_exit "--ephemeral-vm-storage true is incompatible with --prepare-image true."
    fi
    if [ "$connect" = true ]; then
        log_error_exit "--ephemeral-vm-storage true is incompatible with --connect true."
    fi
    ephemeral_vm_storage_dir=$(mktemp -d -t winarena-storage-XXXXXX)
    trap cleanup_ephemeral_vm_storage EXIT
    echo "Creating ephemeral VM storage copy at: $ephemeral_vm_storage_dir"
    cp -a --reflink=auto "$vm_storage_mount_path/." "$ephemeral_vm_storage_dir/"
    vm_storage_mount_path="$ephemeral_vm_storage_dir"
}

invoke_docker_container() {
    if [ "$task_execution" = true ]; then
        local overlay_root overlay_path base_path
        overlay_root=$(realpath -- "$storage_run_root")
        overlay_path=$(realpath -- "$vm_storage_mount_path")
        base_path=$(realpath -- "$vm_storage_base_path")
        case "$overlay_path" in
            "$overlay_root"/storage-*) ;;
            *)
                log_error_exit "Refusing task run: /storage must be a per-task overlay, not shared VM storage ($vm_storage_mount_path)."
                ;;
        esac
        if [ "$overlay_path" = "$base_path" ]; then
            log_error_exit "Refusing task run: golden VM storage cannot be mounted read-write at /storage."
        fi
    fi

    docker_command="docker run"
    if [ "$interactive" = true ] && [ -t 1 ]; then docker_command+=" -it"; fi
    # No host ports by default. Explicit debug ports bind only to loopback.
    if [ -n "$browser_port" ]; then
        [[ "$browser_port" =~ ^[1-9][0-9]{0,4}$ ]] && (( browser_port <= 65535 )) || log_error_exit "Invalid --browser-port (expected 1-65535)."
        docker_command+=" -p 127.0.0.1:${browser_port}:8006"
    fi
    if [ -n "$rdp_port" ]; then
        [[ "$rdp_port" =~ ^[1-9][0-9]{0,4}$ ]] && (( rdp_port <= 65535 )) || log_error_exit "Invalid --rdp-port (expected 1-65535)."
        docker_command+=" -p 127.0.0.1:${rdp_port}:3389"
    fi
    docker_command+=" --name $container_name --platform linux/amd64"
    if [ "$task_execution" = true ]; then
        docker_command+=" --label waa.managed=true --label waa.run-id=$run_id --label waa.agent=$safe_agent --label waa.worker-id=${worker_slot:-0}"
    fi
    if [ "$remove_container" = true ] && [ "$interactive" = true ]; then docker_command+=" --rm"; fi
    if [ "$interactive" != true ]; then docker_command+=" -d"; fi
    if [ "$use_kvm" = true ]; then docker_command+=" --device=/dev/kvm"; else docker_command+=" -e KVM=N"; fi
    docker_command+=" -e RAM_SIZE=$ram_size -e CPU_CORES=$cpu_cores"
    if [ "$prepare_image" = true ]; then docker_command+=" --mount type=bind,source=${vm_setup_image_path}/setup.iso,target=/custom.iso"; fi
    if [ "$mount_vm_storage" = true ]; then docker_command+=" -v ${vm_storage_mount_path}/.:/storage"; fi
    if [ "$task_execution" = true ]; then
        docker_command+=" -e WAA_BATCH_TOTAL=${#task_entries[@]} -e WAA_BATCH_INDEX=$((index + 1))"
        # Keep the backing filename identical on host and guest. Mount only the
        # disk read-only; firmware and TPM files belong to each task's storage.
        printf -v backing_mount '%q' "$vm_storage_base_path/data.img:$vm_storage_base_path/data.img:ro"
        docker_command+=" -v $backing_mount -e DISK_FMT=qcow2 -e ALLOCATE=N -e DISK_SIZE=${golden_disk_kib}K"
    fi
    if [ -n "$task_json_mount_path" ]; then docker_command+=" -v ${task_json_mount_path}:/winarena-task.json:ro"; fi
    if [ "$mount_server" = true ]; then docker_command+=" -v ${server_mount_path}/.:/shared"; fi
    if [ "$mount_client" = true ]; then docker_command+=" -v ${client_mount_path}/.:/client"; fi
    docker_command+=" -v ${entry_script_path}:/entry.sh:ro -v ${entry_setup_script_path}:/entry_setup.sh:ro -v ${start_client_script_path}:/start_client.sh:ro -v ${network_script_path}:/run/network.sh:ro"
    docker_command+=" -v ${locallstc_root_path}/.:/locallstc -e PYTHONPATH=/locallstc:/client"
    docker_command+=" --add-host=host.docker.internal:host-gateway"
    docker_command+=" -e LOCAL_API_URL=http://host.docker.internal:30000/v1 -e GTA1_API_URL=http://host.docker.internal:1234/v1 -e UITARS_API_URL=http://host.docker.internal:1235/v1"
    docker_command+=" -e LOCAL_API_KEY"
    docker_command+=" -e WAA_TASK_CONFIG_BASE_DIR"
    if [ -n "${MM_AGENTS_EXTRA_ARGS:-}" ]; then docker_command+=" -e MM_AGENTS_EXTRA_ARGS"; fi
    if [ -n "${LOCALLSTC_EXTRA_ARGS:-}" ]; then docker_command+=" -e LOCALLSTC_EXTRA_ARGS"; fi
    if [ -n "${PARAKEET_ASR_URL:-}" ]; then docker_command+=" -e PARAKEET_ASR_URL"; fi
    if [ -n "${PARAKEET_ASR_TIMEOUT:-}" ]; then docker_command+=" -e PARAKEET_ASR_TIMEOUT"; fi
    if [ -n "${DECIDER_URL:-}" ]; then docker_command+=" -e DECIDER_URL"; fi
    if [ -n "${DECIDER_TIMEOUT:-}" ]; then docker_command+=" -e DECIDER_TIMEOUT"; fi
    if [ -n "${LOCALLSTC_HOST_UID:-}" ]; then docker_command+=" -e LOCALLSTC_HOST_UID"; fi
    if [ -n "${LOCALLSTC_HOST_GID:-}" ]; then docker_command+=" -e LOCALLSTC_HOST_GID"; fi
    docker_command+=" --cap-add NET_ADMIN --stop-timeout 120 --entrypoint /bin/bash"
    if [ "$gpu_enabled" = true ] && [ "$(command -v nvidia-smi)" ]; then docker_command+=" --gpus all"; fi
    if [ -n "$OPENAI_API_KEY" ]; then
        docker_command+=" -e OPENAI_API_KEY=$OPENAI_API_KEY"
    else
        if [ -n "$AZURE_API_KEY" ]; then docker_command+=" -e AZURE_API_KEY=$AZURE_API_KEY"; fi
        if [ -n "$AZURE_ENDPOINT" ]; then docker_command+=" -e AZURE_ENDPOINT=$AZURE_ENDPOINT"; fi
    fi
    docker_command+=" $winarena_full_image_name:$winarena_image_tag"
    client_worker_id="$worker_id"
    client_num_workers="$num_workers"
    if [ "$task_execution" = true ]; then
        # The outer launcher already sliced the batch and mounts one task.
        client_worker_id=0
        client_num_workers=1
    fi
    entrypoint_args=" -c 'bash /entry.sh --prepare-image $prepare_image --start-client $start_client --agent $agent --model $model --temperature $temperature --seed $seed --top-p $top_p --top-k $top_k --som-origin $som_origin --a11y-backend $a11y_backend --clean-results $clean_results --worker-id $client_worker_id --num-workers $client_num_workers --result-dir $result_dir --json-name $json_name --diff-lvl $diff_lvl; status=\$?; if [ -n "\${LOCALLSTC_HOST_UID:-}" ] && [ -n "\${LOCALLSTC_HOST_GID:-}" ] && [ -d "$result_dir" ]; then chown -R \"\$LOCALLSTC_HOST_UID:\$LOCALLSTC_HOST_GID\" "$result_dir"; fi; exit \$status'"
    if [ "$interactive" = true ]; then entrypoint_args=""; fi
    docker_command+=$entrypoint_args
    echo "Invoking Docker Container with the command:"
    echo "$docker_command"
    if [ "$interactive" = true ]; then
        eval $docker_command
        return
    fi

    container_id=$(eval $docker_command)
    echo "Started container: $container_id"
    echo "noVNC: ${browser_port:+127.0.0.1:}${browser_port:-unpublished}"
    echo "RDP: ${rdp_port:+127.0.0.1:}${rdp_port:-unpublished}"

    docker logs -f "$container_name" &
    log_pid=$!

    wait_status=0
    status=$(docker wait "$container_name") || wait_status=$?
    wait "$log_pid" >/dev/null 2>&1 || true

    if [ $wait_status -ne 0 ] || ! [[ "$status" =~ ^[0-9]+$ ]]; then
        log_error_exit "Failed to wait for container $container_name to exit cleanly."
    fi

    echo "Container $container_name exited with status $status."
    if [ "$remove_container" = true ] && [ "$task_execution" != true ]; then
        docker rm "$container_name" >/dev/null
    fi
    return "$status"
}

if [ "$connect" = true ]; then
    echo "Connecting to existing container $container_name..."
    docker_exec_command="docker exec"
    if [ -t 1 ]; then docker_exec_command+=" -it"; fi
    docker_exec_command+=" $container_name /bin/bash"
    echo "Invoking docker exec with the command:"
    echo "$docker_exec_command"
    eval $docker_exec_command
    exit 0
fi

if [ "$skip_build" = false ]; then build_container_image; fi

prepare_task_storage() {
    local destination=$1
    local started_at finished_at

    mkdir -p "$destination"
    started_at=$(date +%s)
    echo "Preparing isolated VM storage: $destination"
    "$SCRIPT_DIR/prepare-task-overlay.sh" "$vm_storage_base_path" "$destination" "$winarena_full_image_name:$winarena_image_tag"
    finished_at=$(date +%s)
    echo "Prepared isolated VM storage in $((finished_at - started_at)) seconds: $destination"
}

write_single_task_json() {
    local domain=$1
    local example_id=$2
    local output_path=$3

    python3 - "$domain" "$example_id" "$output_path" <<'PY'
import json
import sys

domain, example_id, output_path = sys.argv[1:]
with open(output_path, "w", encoding="utf-8") as output_file:
    json.dump({domain: [example_id]}, output_file)
PY
}

summarize_batch() {
    local batch_json=$1
    echo "Batch finished. Summarizing all tasks from the original task list..."
    # Reuse the client dependencies without starting another Windows VM.
    docker run --rm --network none --entrypoint python3 \
        --user "${LOCALLSTC_HOST_UID:-$(id -u)}:${LOCALLSTC_HOST_GID:-$(id -g)}" \
        -v "$client_mount_path:/client" \
        -v "$locallstc_root_path:/locallstc" \
        -v "$batch_json:/winarena-batch.json:ro" \
        -w /client -e PYTHONPATH=/client:/locallstc \
        "$winarena_full_image_name:$winarena_image_tag" \
        -c 'import sys; from mm_agents.utils import summary; summary(sys.argv[1], "/winarena-batch.json")' \
        "$result_dir"
}

run_isolated_tasks() {
    local source_json_path manifest_path service_manifest_path task_config_root storage_run_root result_host_dir
    local original_json_name original_storage_mount_path original_clean_results
    local line domain example_id current_storage next_storage
    local index next_index copy_pid task_status overall_status golden_signature current_golden_signature
    local -a task_entries

    if [ "$mount_vm_storage" != true ]; then
        log_error_exit "Task execution requires --mount-vm-storage true."
    fi
    if [ "$start_client" != true ] || [ "$prepare_image" = true ] || [ "$interactive" = true ] || [ "$connect" = true ]; then
        log_error_exit "Task isolation requires a non-interactive client run with --prepare-image false and --connect false."
    fi
    if [ ! -f "$vm_storage_base_path/data.img" ]; then
        log_error_exit "Golden VM storage is missing data.img: $vm_storage_base_path"
    fi
    command -v qemu-img >/dev/null || log_error_exit "Task isolation requires qemu-img on the host (qemu-utils)."
    command -v flock >/dev/null || log_error_exit "Task isolation requires flock on the host (util-linux)."
    golden_disk_kib=$(python3 - "$vm_storage_base_path/data.img" <<'PY'
import json
import subprocess
import sys

info = json.loads(subprocess.check_output(["qemu-img", "info", "--output=json", sys.argv[1]]))
if info["format"] != "raw":
    raise SystemExit("Task isolation requires a raw data.img baseline.")
size = info["virtual-size"]
if size < 100 * 1024 * 1024 or size % 1024:
    raise SystemExit("Baseline must be at least 100 MiB and aligned to 1 KiB.")
print(size // 1024)
PY
    )

    if [[ "$json_name" = /* ]]; then
        source_json_path="$json_name"
    else
        source_json_path="$client_mount_path/$json_name"
    fi
    if [ ! -f "$source_json_path" ]; then
        log_error_exit "Task JSON not found on host: $source_json_path"
    fi
    service_manifest_path="$client_mount_path/evaluation_examples_windows/task_service_manifest.json"
    if [ ! -f "$service_manifest_path" ]; then
        log_error_exit "Task service manifest not found: $service_manifest_path"
    fi

    result_host_dir=""
    if [[ "$result_dir" == /locallstc/* ]]; then
        result_host_dir="$locallstc_root_path/${result_dir#/locallstc/}"
    elif [[ "$result_dir" == /client/* ]]; then
        result_host_dir="$client_mount_path/${result_dir#/client/}"
    elif [[ "$result_dir" != /* ]]; then
        result_host_dir="$client_mount_path/${result_dir#./}"
    fi

    task_config_root=$(dirname -- "$source_json_path")
    storage_run_root=$(mktemp -d "$SCRIPT_DIR/../src/win-arena-container/vm/task-storage.${container_name}.XXXXXX")
    cp -- "$source_json_path" "$storage_run_root/batch.json"
    source_json_path="$storage_run_root/batch.json"
    manifest_path="$storage_run_root/tasks.tsv"
    python3 - "$source_json_path" "$manifest_path" "$service_manifest_path" "$result_host_dir" "${LOCALLSTC_EXTRA_ARGS:-}" "${MM_AGENTS_EXTRA_ARGS:-}" "$clean_results" "$task_config_root" "$diff_lvl" "$SCRIPT_DIR" <<'PY'
import json
import os
import shlex
import shutil
import sys
from pathlib import Path

source_path, manifest_path, service_manifest_path, result_dir, legacy_args, method_args, clean_results, task_config_root, diff_lvl, script_dir = sys.argv[1:]
sys.path.insert(0, script_dir)
from task_magento_services import MAGENTO_PORTS, task_magento_services

if diff_lvl not in {"normal", "hard"}:
    raise ValueError(f"Unknown task difficulty: {diff_lvl}")
examples_dir = Path(task_config_root) / ("examples" if diff_lvl == "normal" else "examples_noctxt")
extra_argv = shlex.split(legacy_args) + shlex.split(method_args)
rerun = "--rerun" in extra_argv or clean_results == "true"
rerun_fail = "--rerun_fail" in extra_argv or "--rerun-fail" in extra_argv

# Clear error results across the entire run directory before planning tasks,
# including tasks absent from the selected JSON batch.
removed_error_result_count = 0
if result_dir and os.path.isdir(result_dir):
    for task_dir, _, filenames in os.walk(result_dir):
        if "err_reason.txt" in filenames and "result.txt" in filenames:
            os.remove(os.path.join(task_dir, "result.txt"))
            removed_error_result_count += 1
print(f"Startup cleanup: removed {removed_error_result_count} error result.txt files")

if clean_results == "true" and result_dir:
    target = os.path.realpath(os.path.abspath(result_dir))
    current = os.path.realpath(os.getcwd())
    if target == os.path.realpath(os.sep) or target == current or current.startswith(target + os.sep):
        raise ValueError(f"Refusing to clean protected result directory: {target}")
    os.makedirs(target, exist_ok=True)
    for name in os.listdir(target):
        path = os.path.join(target, name)
        if os.path.isdir(path) and not os.path.islink(path):
            shutil.rmtree(path)
        else:
            os.unlink(path)

def should_run(domain, example_id):
    if not result_dir or rerun:
        return True
    task_result_dir = os.path.join(result_dir, domain, example_id)
    result_path = os.path.join(task_result_dir, "result.txt")
    error_path = os.path.join(task_result_dir, "err_reason.txt")
    if os.path.exists(error_path) or not os.path.exists(result_path):
        return True
    try:
        with open(result_path, "r", encoding="utf-8") as result_file:
            score = float(result_file.read().strip())
    except (OSError, ValueError):
        return True
    return rerun_fail and score <= 0.0

with open(source_path, "r", encoding="utf-8") as source_file:
    tasks = json.load(source_file)
with open(service_manifest_path, "r", encoding="utf-8") as service_manifest_file:
    service_manifest = json.load(service_manifest_file)
exclusive_services = set(MAGENTO_PORTS)
task_services = {}
for service, example_ids in service_manifest.items():
    for example_id in example_ids:
        task_services.setdefault(example_id, []).append(service)
total_task_count = sum(len(example_ids) for example_ids in tasks.values())
scheduled_task_count = 0
removed_result_count = 0
scheduled_by_domain = {}
with open(manifest_path, "w", encoding="utf-8") as manifest_file:
    for domain, example_ids in tasks.items():
        for example_id in example_ids:
            if "\t" in domain or "\t" in example_id or "\n" in domain or "\n" in example_id:
                raise ValueError("Task domain and ID cannot contain tabs or newlines")
            if should_run(domain, example_id):
                scheduled_task_count += 1
                scheduled_by_domain[domain] = scheduled_by_domain.get(domain, 0) + 1
                task_path = examples_dir / domain / f"{example_id}.json"
                magento_lanes = task_magento_services(task_path, service_manifest)
                if result_dir:
                    result_path = os.path.join(result_dir, domain, example_id, "result.txt")
                    if os.path.exists(result_path):
                        os.remove(result_path)
                        removed_result_count += 1
                services_for_task = [
                    service for service in task_services.get(example_id, [])
                    if service not in exclusive_services
                ] + magento_lanes
                lanes = ",".join(magento_lanes) or "-"
                services = ",".join(services_for_task) or "-"
                manifest_file.write(f"{domain}\t{example_id}\t{lanes}\t{services}\n")
print(
    f"Task plan: total={total_task_count}, scheduled={scheduled_task_count}, "
    f"removed_result_files={removed_result_count}"
)
print(f"Left tasks (batch): {scheduled_task_count}")
for domain, count in scheduled_by_domain.items():
    print(f"  {domain}: {count}")
PY
    mapfile -t task_entries < "$manifest_path"
    if [ "${#task_entries[@]}" -eq 0 ]; then
        echo "No tasks need execution. Summarizing existing results."
        task_status=0
        summarize_batch "$source_json_path" || task_status=$?
        rm -rf "$storage_run_root"
        return "$task_status"
    fi

    original_json_name="$json_name"
    original_storage_mount_path="$vm_storage_mount_path"
    original_clean_results="$clean_results"
    overall_status=0
    golden_signature=$(stat -c '%s:%b:%Y:%Z' "$vm_storage_base_path/data.img")
    worker_pids=()
    main_shell_pid=$BASHPID
    run_state_dir="${WAA_RUN_STATE_DIR:-/tmp/windows-agent-arena-runs-$(id -u)}"
    mkdir -p "$run_state_dir"
    run_state_file="$run_state_dir/$run_id.tsv"
    process_group=$(ps -o pgid= -p $$ | tr -d ' ')
    printf '%s\t%s\t%s\t%s\t%s\n' "$run_id" "$$" "$process_group" "$container_name_base" "$safe_agent" > "$run_state_file"
    queue_claim_dir="$storage_run_root/claimed"
    queue_lock_path="$storage_run_root/queue.lock"
    service_lane_dir="${WAA_SERVICE_LANE_DIR:-/tmp/windows-agent-arena-service-lanes-$(id -u)}"
    service_queue_lock_path="$service_lane_dir/waiters.lock"
    mkdir -p "$queue_claim_dir" "$service_lane_dir/shopping.waiters" "$service_lane_dir/shopping_admin.waiters"
    echo "Global service lane directory: $service_lane_dir"

    cleanup_isolated_run() {
        [ "$BASHPID" = "$main_shell_pid" ] || return 0
        trap - EXIT INT TERM
        local pid running_container
        for pid in "${worker_pids[@]:-}"; do
            [[ "$pid" =~ ^[0-9]+$ ]] || continue
            kill "$pid" >/dev/null 2>&1 || true
        done
        while read -r running_container; do
            [ -n "$running_container" ] || continue
            docker rm -f "$running_container" >/dev/null 2>&1 || true
        done < <(docker ps -aq --filter "label=waa.run-id=$run_id")
        if [[ -n "$storage_run_root" && "$storage_run_root" == */task-storage.* ]]; then
            rm -rf "$storage_run_root"
        fi
        rm -f "$service_lane_dir/shopping.waiters/$run_id" "$service_lane_dir/shopping_admin.waiters/$run_id"
        rm -f "$run_state_file"
    }
    trap cleanup_isolated_run EXIT
    trap 'cleanup_isolated_run; exit 130' INT
    trap 'cleanup_isolated_run; exit 143' TERM

    run_isolated_worker() (
        local worker_slot=$1
        local line domain example_id current_storage
        local index task_status worker_status=0 claim_status
        local claimed_index claimed_domain claimed_example_id claimed_lanes claimed_services
        local candidate_index candidate_domain candidate_example_id candidate_lanes candidate_services
        local current_golden_signature lane_fd lane_wait_seconds=0 pending_tasks blocked_lanes
        local lane waiter_file waiter_run waiter_dir waiter_head
        local -a acquired_lanes requested_lanes
        local container_name="${container_name_base}-w${worker_slot}"
        local json_name="/winarena-task.json"
        local clean_results=false
        local task_json_mount_path
        local vm_storage_mount_path
        local queue_fd service_queue_fd shopping_lane_fd shopping_admin_lane_fd

        exec {queue_fd}> "$queue_lock_path"
        exec {service_queue_fd}> "$service_queue_lock_path"
        exec {shopping_lane_fd}> "$service_lane_dir/shopping.lock"
        exec {shopping_admin_lane_fd}> "$service_lane_dir/shopping_admin.lock"

        set_waiter_dir() {
            case "$1" in
                shopping) waiter_dir="$service_lane_dir/shopping.waiters" ;;
                shopping_admin) waiter_dir="$service_lane_dir/shopping_admin.waiters" ;;
                *) log_error_exit "Unknown service lane: $1" ;;
            esac
        }

        prune_stale_waiters() {
            local stale_lane=$1
            set_waiter_dir "$stale_lane"
            for waiter_file in "$waiter_dir"/*; do
                [ -e "$waiter_file" ] || continue
                IFS= read -r waiter_run < "$waiter_file" || waiter_run=""
                [ -n "$waiter_run" ] && [ -f "$waiter_run" ] || rm -f "$waiter_file"
            done
        }

        find_waiter_head() {
            local head_lane=$1 head_line
            set_waiter_dir "$head_lane"
            head_line=$(find "$waiter_dir" -mindepth 1 -maxdepth 1 -type f -printf '%T@\t%f\n' | sort -n | head -1)
            waiter_head=${head_line#*$'\t'}
            [ "$waiter_head" != "$head_line" ] || waiter_head=""
        }

        remove_run_waiters() {
            flock "$service_queue_fd"
            rm -f "$service_lane_dir/shopping.waiters/$run_id" "$service_lane_dir/shopping_admin.waiters/$run_id"
            flock -u "$service_queue_fd"
        }

        register_lane_waiter() {
            local lanes=$1 queued_lane
            [ "$lanes" != "-" ] || return 0
            flock "$service_queue_fd"
            if [ -e "$service_lane_dir/shopping.waiters/$run_id" ] || [ -e "$service_lane_dir/shopping_admin.waiters/$run_id" ]; then
                flock -u "$service_queue_fd"
                return 0
            fi
            for queued_lane in "shopping" "shopping_admin"; do
                [[ ",${lanes}," == *",${queued_lane},"* ]] || continue
                prune_stale_waiters "$queued_lane"
                set_waiter_dir "$queued_lane"
                printf '%s\n' "$run_state_file" > "$waiter_dir/$run_id"
                echo "Worker $worker_slot: queued run $run_id for global service lane $queued_lane."
                flock -u "$service_queue_fd"
                return 0
            done
            flock -u "$service_queue_fd"
        }

        release_task_lanes() {
            local lane
            for lane in "${acquired_lanes[@]:-}"; do
                case "$lane" in
                    shopping) flock -u "$shopping_lane_fd" ;;
                    shopping_admin) flock -u "$shopping_admin_lane_fd" ;;
                esac
            done
            acquired_lanes=()
        }

        try_acquire_task_lanes() {
            local lanes=$1 lane
            acquired_lanes=()
            [ "$lanes" != "-" ] || return 0
            IFS=',' read -r -a requested_lanes <<< "$lanes"
            flock "$service_queue_fd"
            for lane in "shopping" "shopping_admin"; do
                [[ ",${lanes}," == *",${lane},"* ]] || continue
                prune_stale_waiters "$lane"
                find_waiter_head "$lane"
                if [ -n "$waiter_head" ] && [ "$waiter_head" != "$run_id" ]; then
                    flock -u "$service_queue_fd"
                    release_task_lanes
                    return 1
                fi
                case "$lane" in
                    shopping) lane_fd=$shopping_lane_fd ;;
                    shopping_admin) lane_fd=$shopping_admin_lane_fd ;;
                esac
                if flock -n "$lane_fd"; then
                    acquired_lanes+=("$lane")
                    set_waiter_dir "$lane"
                    rm -f "$waiter_dir/$run_id"
                else
                    flock -u "$service_queue_fd"
                    release_task_lanes
                    return 1
                fi
            done
            flock -u "$service_queue_fd"
            if [ "${#acquired_lanes[@]}" -ne "${#requested_lanes[@]}" ]; then
                release_task_lanes
                log_error_exit "Unknown exclusive service lane in task manifest: $lanes"
            fi
        }

        claim_next_task() {
            pending_tasks=false
            blocked_lanes=""
            flock "$queue_fd"
            for ((candidate_index = 0; candidate_index < ${#task_entries[@]}; candidate_index++)); do
                [ ! -e "$queue_claim_dir/$candidate_index" ] || continue
                pending_tasks=true
                line=${task_entries[$candidate_index]}
                IFS=$'\t' read -r candidate_domain candidate_example_id candidate_lanes candidate_services <<< "$line"
                if try_acquire_task_lanes "$candidate_lanes"; then
                    : > "$queue_claim_dir/$candidate_index"
                    claimed_index=$candidate_index
                    claimed_domain=$candidate_domain
                    claimed_example_id=$candidate_example_id
                    claimed_lanes=$candidate_lanes
                    claimed_services=$candidate_services
                    flock -u "$queue_fd"
                    return 0
                fi
                if [ "$candidate_lanes" != "-" ] && [[ ",${blocked_lanes}," != *",${candidate_lanes},"* ]]; then
                    blocked_lanes="${blocked_lanes:+$blocked_lanes,}$candidate_lanes"
                fi
            done
            flock -u "$queue_fd"
            if [ "$pending_tasks" = true ]; then
                return 2
            fi
            return 1
        }

        cleanup_worker() {
            docker rm -f "$container_name" >/dev/null 2>&1 || true
            release_task_lanes
        }
        trap cleanup_worker EXIT
        trap 'exit 130' INT
        trap 'exit 143' TERM

        if [ -n "$browser_port" ]; then
            [[ "$browser_port" =~ ^[0-9]+$ ]] || log_error_exit "--browser-port must be numeric for parallel task runs."
            local browser_port=$((browser_port + worker_slot))
        fi
        if [ -n "$rdp_port" ]; then
            [[ "$rdp_port" =~ ^[0-9]+$ ]] || log_error_exit "--rdp-port must be numeric for parallel task runs."
            local rdp_port=$((rdp_port + worker_slot))
        fi
        if docker container inspect "$container_name" >/dev/null 2>&1; then
            log_error_exit "Container $container_name already exists; stop it before starting this run."
        fi

        while true; do
            if claim_next_task; then
                claim_status=0
            else
                claim_status=$?
            fi
            if [ "$claim_status" -eq 1 ]; then
                remove_run_waiters
                break
            fi
            if [ "$claim_status" -eq 2 ]; then
                register_lane_waiter "$blocked_lanes"
                sleep 1
                lane_wait_seconds=$((lane_wait_seconds + 1))
                if [ "$lane_wait_seconds" -eq 1 ] || [ $((lane_wait_seconds % 30)) -eq 0 ]; then
                    echo "Worker $worker_slot: waiting ${lane_wait_seconds}s for queued global service lane(s): $blocked_lanes"
                fi
                continue
            fi

            index=$claimed_index
            domain=$claimed_domain
            example_id=$claimed_example_id
            current_storage="$storage_run_root/storage-${worker_slot}-${index}"
            prepare_task_storage "$current_storage"
            task_json_mount_path="$storage_run_root/task-$index.json"
            write_single_task_json "$domain" "$example_id" "$task_json_mount_path"
            vm_storage_mount_path="$current_storage"

            echo "Worker $worker_slot: running isolated task $((index + 1))/${#task_entries[@]}: $domain/$example_id (services=$claimed_services, lanes=$claimed_lanes)"
            # claim_next_task already holds the matching global service lanes.
            # Reset only the selected task's Magento instances before VM/task setup.
            if [[ ",${claimed_lanes}," == *",shopping,"* ]]; then
                bash "$SCRIPT_DIR/magento-base-url.sh" shopping 7770
            fi
            if [[ ",${claimed_lanes}," == *",shopping_admin,"* ]]; then
                bash "$SCRIPT_DIR/magento-base-url.sh" shopping_admin 7780
            fi
            task_status=0
            invoke_docker_container || task_status=$?

            docker rm -f "$container_name" >/dev/null 2>&1 || true
            rm -rf "$current_storage"
            release_task_lanes

            current_golden_signature=$(stat -c '%s:%b:%Y:%Z' "$vm_storage_base_path/data.img")
            if [ "$current_golden_signature" != "$golden_signature" ]; then
                log_error_exit "Golden VM storage changed while running isolated task $domain/$example_id."
            fi
            if [ "$task_status" -ne 0 ]; then
                worker_status="$task_status"
                echo "WARNING: Worker $worker_slot task $domain/$example_id exited with status $task_status; continuing with a fresh storage copy." >&2
            fi
        done
        printf '%s\n' "$lane_wait_seconds" > "$storage_run_root/lane-wait-$worker_slot.txt"
        echo "Worker $worker_slot: global service lane wait=${lane_wait_seconds}s (excluded from task execution_time)."
        trap - INT TERM
        return "$worker_status"
    )

    task_count=${#task_entries[@]}
    active_workers=$num_workers
    if [ "$active_workers" -gt "$task_count" ]; then
        active_workers=$task_count
    fi
    echo "Run ID: $run_id"
    echo "Running $task_count isolated tasks across $active_workers worker(s)."

    for ((worker_slot = 0; worker_slot < active_workers; worker_slot++)); do
        run_isolated_worker "$worker_slot" &
        worker_pids+=("$!")
    done

    for worker_slot in "${!worker_pids[@]}"; do
        if ! wait "${worker_pids[$worker_slot]}"; then
            overall_status=1
            echo "WARNING: Worker $worker_slot failed." >&2
        fi
    done
    worker_pids=()

    if [ -n "$result_host_dir" ]; then
        mkdir -p "$result_host_dir"
        python3 - "$storage_run_root" "$result_host_dir/scheduler_lane_wait.json" "$run_id" "$active_workers" <<'PY'
import json
import pathlib
import sys

storage_root, output_path, run_id, worker_count = sys.argv[1:]
waits = {}
for worker in range(int(worker_count)):
    path = pathlib.Path(storage_root) / f"lane-wait-{worker}.txt"
    waits[str(worker)] = int(path.read_text().strip()) if path.exists() else None
payload = {
    "run_id": run_id,
    "poll_interval_seconds": 1,
    "worker_lane_wait_seconds": waits,
    "total_worker_lane_wait_seconds": sum(value or 0 for value in waits.values()),
    "included_in_task_execution_time": False,
}
pathlib.Path(output_path).write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
print(f"Scheduler lane wait stats: {output_path}")
PY
    fi

    json_name="$original_json_name"
    vm_storage_mount_path="$original_storage_mount_path"
    clean_results="$original_clean_results"
    task_json_mount_path=""
    task_status=0
    summarize_batch "$source_json_path" || task_status=$?
    if [ "$task_status" -ne 0 ]; then
        echo "ERROR: Batch summary failed with status $task_status." >&2
        if [ "$overall_status" -eq 0 ]; then
            overall_status=$task_status
        fi
    fi
    trap - EXIT INT TERM
    cleanup_isolated_run
    return "$overall_status"
}

if [ "$task_execution" = true ]; then
    run_isolated_tasks
else
    prepare_vm_storage_mount_path
    invoke_docker_container
fi
