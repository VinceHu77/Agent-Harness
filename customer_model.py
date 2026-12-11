"""在编辑器中启动本机客服推理服务，保持此运行窗口打开。"""
import os
import shutil
import subprocess

from customer_eval import model_identity


def main():
    try:
        identity = model_identity()
    except ConnectionRefusedError:
        pass
    else:
        print("客服推理服务已就绪，模型摘要", identity)
        return
    settings = {"OLLAMA_HOST":"127.0.0.1:11434","OLLAMA_NO_CLOUD":"1","OLLAMA_KEEP_ALIVE":"15m"}
    native = shutil.which("ollama")
    if native:
        command = [native,"serve"]
    elif os.name == "nt" and shutil.which("wsl.exe"):
        distro = os.environ.get("CUSTOMER_OLLAMA_DISTRO","Ubuntu-22.04")
        command = ["wsl.exe","-d",distro,"--","env",*[k+"="+v for k,v in settings.items()],"ollama","serve"]
    else:
        raise SystemExit("请先在本机安装 Ollama 和 qwen2.5:7b-instruct-q4_K_M 模型。")
    print("正在启动本机 Ollama。服务就绪后可在另一个编辑器运行窗口打开 customer.py 或 customer_eval.py。",flush=True)
    try:
        subprocess.run(command,env={**os.environ,**settings},check=True)
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
