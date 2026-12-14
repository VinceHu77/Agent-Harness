# Run by public_eval.py inside fresh user, PID, IPC, mount and network namespaces.
set -euo pipefail
umask 077
repo="$PWD"
models="$HOME/.ollama/models"
tau_python="$HOME/.cache/tau2-runtime/venv/bin/python"
if [ "${1:-}" = dojo ]; then
    export LOCAL_CONTEXT_LENGTH=16384
    dojo_python="$HOME/.cache/dojo-qwen-v1/bin/python"
    exec 9>"$repo/.cache/dojo-qwen.lock"
    flock -n 9 || exit 1
fi
if [ "${1:-}" = tau2 ]; then
    export LOCAL_CONTEXT_LENGTH=32768
    exec 9>"$repo/.cache/tau2-retail.lock"
    flock -n 9 || { echo 'The retail evaluation is already running' >&2; exit 1; }
fi
test -d "$models" || { echo 'Local Ollama model store missing' >&2; exit 1; }
mount --make-rprivate /
mount -t tmpfs -o mode=0700,size=512m tmpfs /tmp
jail=/tmp/model
mkdir -p "$jail"/{usr/bin,usr/lib,usr/lib64,usr/local/bin,usr/local/lib/ollama,sys,proc,dev,etc,home/ollama,tmp,models}
ln -s usr/bin "$jail/bin"
ln -s usr/lib "$jail/lib"
ln -s usr/lib64 "$jail/lib64"
readonly_bind() {
    mount --rbind "$1" "$2"
    mount -o remount,bind,ro "$2"
}
for dir in /usr/bin /usr/lib /usr/lib64 /usr/local/lib/ollama; do readonly_bind "$dir" "$jail$dir"; done
touch "$jail/usr/local/bin/ollama"
readonly_bind "$(command -v ollama)" "$jail/usr/local/bin/ollama"
readonly_bind "$models" "$jail/models"
for device in null zero random urandom dxg; do
    if [ -e "/dev/$device" ]; then
        touch "$jail/dev/$device"
        mount --bind "/dev/$device" "$jail/dev/$device"
    fi
done
ln -s /proc/self/fd "$jail/dev/fd"
readonly_bind /sys "$jail/sys"
cp /etc/ld.so.cache "$jail/etc/"
ip link set lo up
test -z "$(ip -4 route show default)"
test -z "$(ip -6 route show default)"
python3 -c 'import socket; assert [n for _,n in socket.if_nameindex()]==["lo"]'
# The model has only its weights, runtime libraries and private scratch space.
# A second PID namespace keeps controller processes out of the model's /proc.
unshare --mount --pid --fork --kill-child bash -ec '
    mount --make-rprivate /
    mount -t proc -o nosuid,nodev,noexec proc "$1/proc"
    cd "$1"
    exec env -i PATH=/usr/local/bin:/usr/bin:/bin HOME=/home/ollama TMPDIR=/tmp \
        LD_LIBRARY_PATH=/usr/lib/wsl/lib OLLAMA_HOST=127.0.0.1:11434 \
        OLLAMA_MODELS=/models OLLAMA_NO_CLOUD=1 OLLAMA_NOPRUNE=1 OLLAMA_NUM_PARALLEL=1 \
        OLLAMA_CONTEXT_LENGTH="${LOCAL_CONTEXT_LENGTH:-4096}" \
        /usr/sbin/chroot . /usr/bin/setpriv --no-new-privs --bounding-set=-all \
        --inh-caps=-all --ambient-caps=-all /usr/local/bin/ollama serve
' model "$jail" >/tmp/model.log 2>&1 &
server=$!
trap 'kill "$server" 2>/dev/null || true' EXIT
for i in $(seq 1 60); do
    if curl --noproxy '*' --silent --fail --max-time 2 http://127.0.0.1:11434/api/tags -o /dev/null; then break; fi
    kill -0 "$server" 2>/dev/null || { echo 'Isolated Ollama failed to start' >&2; exit 1; }
    sleep 0.5
done
curl --noproxy '*' --silent --fail --max-time 3 http://127.0.0.1:11434/api/tags -o /dev/null
cd "$repo"
if [ "${1:-}" = dojo ]; then
    env -i HOME=/tmp TMPDIR=/tmp PATH=/usr/bin:/bin LANG=C.UTF-8 PYTHONNOUSERSITE=1 \
        "$dojo_python" -B -u -m benchmarks.dojo_qwen
    exit
fi
if [ "${1:-}" = tau2 ]; then
    env -i HOME=/tmp TMPDIR=/tmp PATH=/usr/bin:/bin LANG=C.UTF-8 PYTHONNOUSERSITE=1 \
        PYTHONUTF8=1 LITELLM_LOCAL_MODEL_COST_MAP=True HF_HUB_OFFLINE=1 \
        OPENAI_API_KEY=local-only OPENAI_API_BASE=http://127.0.0.1:11434/v1 \
        "$tau_python" -B -m benchmarks.tau2_local
    exit
fi
env -i HOME=/tmp TMPDIR=/tmp PATH=/usr/bin:/bin LANG=C.UTF-8 PYTHONNOUSERSITE=1 \
    /usr/bin/python3 -B -m benchmarks.agentdojo_live
