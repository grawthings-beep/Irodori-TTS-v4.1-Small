#!/usr/bin/env bash
set -Eeuo pipefail
umask 077
ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"
if (($# > 1)) || [[ "${1:-}" != "" && "${1:-}" != "--ui-only" ]]; then
    echo "Usage: bash scripts/runpod_drama_start.sh [--ui-only]" >&2
    exit 2
fi
STATE="$ROOT/.runtime/drama"
mkdir -p "$STATE" "$ROOT/.tools" "$ROOT/logs" "$ROOT/outputs/drama"
exec 9>"$STATE/server.lock"
if ! flock -n 9; then
    echo "Drama is already starting or running. See logs/drama.log."
    exit 0
fi
trap 'echo "Drama startup failed at line $LINENO. See logs/drama.log." >&2' ERR
stage() { printf '\n[%s] %s (elapsed %ss)\n' "$(date '+%H:%M:%S')" "$1" "$SECONDS"; }
port="${DRAMA_PORT:-7862}"
python3 scripts/check_ui_port.py "$port"
export PATH="$ROOT/.tools:$PATH"
export UV_CACHE_DIR="$ROOT/.cache/drama-uv"
export UV_PYTHON_INSTALL_DIR="$ROOT/.tools/python"
export UV_PROJECT_ENVIRONMENT="$STATE/venv"
export GRADIO_TEMP_DIR="$STATE/gradio"
export GRADIO_ANALYTICS_ENABLED=False
export PYTHONUNBUFFERED=1
export PYTHONUTF8=1
# Preserve intentional pauses by default. Set 18 explicitly to try the pack's pause clamp.
export SPEECH_DRAMA3_MAX_PAUSE_FRAMES="${DRAMA_MAX_PAUSE_FRAMES:-0}"
export SPEECH_DRAMA3_SILENCE_CODES="$STATE/assets/silence_codes.json"
launch_ui() {
    exec "$STATE/venv/bin/python" -m drama.app --server-name 0.0.0.0 --server-port "$port"
}
if [[ "${1:-}" == "--ui-only" ]]; then
    for required in "$STATE/venv/bin/python" "$STATE/speech.cpp/build/speech" \
        "$STATE/assets/Drama-35B-A3B-Japanese-v3-small-IQ3_XXS.gguf"; do
        [[ -s "$required" ]] || { echo "Setup is incomplete: $required. Run without --ui-only." >&2; exit 1; }
    done
    stage "Starting the installed Drama UI on port $port (no download or build)"
    launch_ui
fi
stage "1/6 Checking GPU and CUDA compiler"
command -v nvidia-smi >/dev/null || { echo "Use an NVIDIA GPU Pod." >&2; exit 1; }
command -v nvcc >/dev/null || { echo "CUDA compiler missing. Use the RunPod PyTorch CUDA devel image." >&2; exit 1; }
nvidia-smi --query-gpu=name,driver_version,memory.total --format=csv
nvcc --version

stage "2/6 Checking OS packages"
missing=()
for package in git curl aria2 ca-certificates ffmpeg build-essential cmake ninja-build; do
    if ! dpkg-query -W -f='${Status}' "$package" 2>/dev/null | grep -q 'install ok installed'; then
        missing+=("$package")
    fi
done
if ((${#missing[@]})); then
    ((EUID == 0)) || { echo "Install these OS packages as root: ${missing[*]}" >&2; exit 1; }
    apt-get update -qq
    DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends "${missing[@]}"
fi
if ! command -v uv >/dev/null; then
    curl -fsSL --retry 3 https://astral.sh/uv/install.sh -o "$STATE/install-uv.sh"
    UV_INSTALL_DIR="$ROOT/.tools" UV_NO_MODIFY_PATH=1 sh "$STATE/install-uv.sh"
fi

stage "3/6 Preparing Python environment"
uv sync --project drama --frozen --python 3.11
stage "4/6 Preparing model and source (first download: 9.76 GB)"
"$STATE/venv/bin/python" -m drama.bootstrap
jobs="${DRAMA_BUILD_JOBS:-$("$STATE/venv/bin/python" -m drama.build_resources)}"
[[ "$jobs" =~ ^[1-9][0-9]*$ ]] || { echo "DRAMA_BUILD_JOBS must be a positive integer." >&2; exit 1; }
stage "5/6 Building CUDA engine with $jobs jobs (first build takes time; later builds are incremental)"
cmake -S "$STATE/speech.cpp" -B "$STATE/speech.cpp/build" -G Ninja \
    -DCMAKE_BUILD_TYPE=Release -DGGML_CUDA=ON -DGGML_CUDA_GRAPHS=ON -DGGML_VULKAN=OFF \
    -DCMAKE_CUDA_ARCHITECTURES=native
cmake --build "$STATE/speech.cpp/build" --target speech-cli -j "$jobs"
stage "6/6 Checking engine and opening Drama UI"
"$STATE/speech.cpp/build/speech" devices --json
"$STATE/speech.cpp/build/speech" info "$STATE/assets/Drama-35B-A3B-Japanese-v3-small-IQ3_XXS.gguf" --json
launch_ui
