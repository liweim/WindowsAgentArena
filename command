sudo npm install -g @openai/codex@latest

通过防火墙限制 1234、1235、30000 端口，仅允许本机和 Docker 网络访问，同时保留 API key：sudo iptables -I INPUT 1 -i enp130s0 -p tcp -m multiport --dports 1234,1235,30000 -j DROP

给权限：sudo chmod -R a+rwX /home/weimingli/projects/WindowsAgentArena

cd /home/weimingli/projects/LocalLoop/benchmarks/WindowsAgentArena/scripts
build win11: ./run-local.sh --prepare-image true (监听：http://localhost:3380/，日志：/shared/ps_script_log.txt和/shared/server.log)
手动启动服务：& "C:\Users\Docker\AppData\Local\Programs\Python\Python310\python.exe" "C:\oem\server\main.py" --port 5000
手动更新软件并关闭保存：./run.sh --mode dev --prepare-image false --skip-build true --start-client false --container-name a11yarena-lwm --browser-port 9005 --rdp-port 3370 （每个软件都打开一下，xlsx需要新建一个然后保存成xlsx格式，打开chrome live caption下降语言包）
build env: ./build-container-image.sh --mode dev --image-tag localloop-stable
bash run_win.sh

人工验证：
conda activate winarena
cd /home/weimingli/projects/WindowsAgentArena/scripts
python run_human.py \
    --example /home/weimingli/projects/WindowsAgentArena/src/win-arena-container/client/evaluation_examples_windows_new/examples/cognitive/health-morning_care_reminders.json \
    --container-name winarena-human \
    --browser-port 9016 \
    --rdp-port 3400

llm服务：
source /home/weimingli/projects/WindowsAgentArena/.env.vllm && \
VLLM_API_KEY="${LOCAL_API_KEY:?LOCAL_API_KEY is required}" \
nohup python -m vllm.entrypoints.openai.api_server --served-model-name uitars-1.5-7b --model /home/weimingli/models/UI-TARS-1.5-7B --gpu-memory-utilization 0.25 --max-model-len 8192 --host 0.0.0.0 --port 1235 > uitars.log 2>&1 &

source /home/weimingli/projects/WindowsAgentArena/.env.vllm && \
VLLM_API_KEY="${LOCAL_API_KEY:?LOCAL_API_KEY is required}" \
nohup python -m vllm.entrypoints.openai.api_server --served-model-name gta1-7b --model /home/weimingli/models/GTA1-7B --gpu-memory-utilization 0.25 --max-model-len 8192 --host 0.0.0.0 --port 1234 > gta1.log 2>&1 &

source /home/weimingli/projects/WindowsAgentArena/.env.vllm && \
VLLM_API_KEY="${LOCAL_API_KEY:?LOCAL_API_KEY is required}" \
nohup python -m vllm.entrypoints.openai.api_server \
    --served-model-name qwen3.8-27b \
    --model /home/weimingli/models/Qwen3.8-27B \
    --gpu-memory-utilization 0.7 \
    --max-model-len 131072 \
    --max-num-seqs 8 \
    --reasoning-parser qwen3 \
    --host 0.0.0.0 \
    --port 30000 \
    > qwen.log 2>&1 &

source /home/weimingli/projects/WindowsAgentArena/.env.vllm && \
VLLM_API_KEY="${LOCAL_API_KEY:?LOCAL_API_KEY is required}" \
nohup python -m vllm.entrypoints.openai.api_server \
  --served-model-name qwen3.5-9b \
  --model /home/weimingli/models/Qwen3.5-9B \
  --gpu-memory-utilization 0.6 \
  --max-model-len 131072 \
  --max-num-seqs 8 \
  --reasoning-parser qwen3 \
  --host 0.0.0.0 \
  --port 30000 \
  > qwen.log 2>&1 &

source /home/weimingli/projects/WindowsAgentArena/.env.vllm && \
VLLM_API_KEY="${LOCAL_API_KEY:?LOCAL_API_KEY is required}" \
nohup python -m vllm.entrypoints.openai.api_server \
    --served-model-name qwen3.6-27b \
    --model /home/weimingli/models/Qwen3.6-27B \
    --gpu-memory-utilization 0.7 \
    --max-model-len 131072 \
    --max-num-seqs 8 \
    --reasoning-parser qwen3 \
    --host 0.0.0.0 \
    --port 30000 \
    > qwen.log 2>&1 &

source /home/weimingli/projects/WindowsAgentArena/.env.vllm && \
VLLM_API_KEY="${LOCAL_API_KEY:?LOCAL_API_KEY is required}" \
nohup python -m vllm.entrypoints.openai.api_server \
  --served-model-name gemma-4-4b\
  --model /home/weimingli/models/gemma-4-E4B-it \
  --gpu-memory-utilization 0.6 \
  --max-model-len 131072 \
  --max-num-seqs 8 \
  --reasoning-parser gemma4 \
  --host 0.0.0.0 \
  --port 30000 \
  > gemma.log 2>&1 &

source /home/weimingli/projects/WindowsAgentArena/.env.vllm && \
VLLM_API_KEY="${LOCAL_API_KEY:?LOCAL_API_KEY is required}" \
nohup python -m vllm.entrypoints.openai.api_server \
  --served-model-name gemma-4-26b\
  --model /home/weimingli/models/gemma-4-26B-A4B-it \
  --gpu-memory-utilization 0.7 \
  --max-model-len 131072 \
  --max-num-seqs 8 \
  --reasoning-parser gemma4 \
  --host 0.0.0.0 \
  --port 30000 \
  > gemma.log 2>&1 &

测试llm: cd ~/projects/WindowsAgentArena/src/win-arena-container/client && python -m mm_agents.llm

Jev服务：
DECIDER_DEVICE=cuda \
DECIDER_CUDA_MEMORY_FRACTION=0.1 \
DECIDER_USE_GRAPHS=false \
DECIDER_SHARED_FORK_GB=1 \
PYTHONPATH=/home/weimingli/projects/WindowsAgentArena/src/win-arena-container/client \
nohup python -m uvicorn \
  mm_agents.decider_service.server:app \
  --host 0.0.0.0 \
  --port 18766 \
  --workers 1 \
  > decider.log 2>&1 &

语音识别服务：
PARAKEET_DEVICE=auto nohup python -m uvicorn \
  mm_agents.parakeet_asr.server:app \
  --app-dir /home/weimingli/projects/WindowsAgentArena/src/win-arena-container/client \
  --host 0.0.0.0 --port 18765 --workers 1 &
杀服务：systemctl --user stop parakeet-asr.service

跑框架：cd scripts & ./run_localloop.sh
杀进程：./stop_run.sh a11yarena-localloop
看结果：python -m src.win-arena-container.client.mm_agents.utils

git部分添加：git -C /home/weimingli/projects/WindowsAgentArena add -A -- . ':(exclude)src/win-arena-container/client/evaluation_examples_windows/examples/motor/**' ':(exclude)src/win-arena-container/client/evaluation_examples_windows/examples/visual/**'

ssh -N -L 13400:127.0.0.1:3400 -L 19005:127.0.0.1:9005 weimingli@129.94.175.253

编译pdf：cd /home/weimingli/projects/WindowsAgentArena/paper/acl2027 && latexmk -pdf main.tex

打包轨迹：zip -r results.zip results_new/localloop_qwen3.8-27b results_new/condigui_qwen3.8-27b -x "*.png"

创建 GitHub Pages 发布工作流，仅发布 website/ 目录。在匿名 GitHub 仓库中：
1. 在原 GitHub 仓库的 Settings → Pages 中选择 Deploy from a branch → main → /docs。
2. 在 Anonymous GitHub 的匿名仓库设置中勾选 GitHub Pages，保持匿名分支为 main。
