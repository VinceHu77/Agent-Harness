#!/usr/bin/env bash
# 声明这是一个 Bash 脚本，使用系统环境里的 bash 来运行

# set 的几个参数：
# -e: 只要有一行命令报错（返回非0），整个脚本就立刻停止，防止错误累积
# -u: 如果使用了未定义的变量，直接报错退出
# -o pipefail: 如果管道里的任何一个命令失败，整个管道视为失败
set -euo pipefail

# 计算出当前脚本所在目录的上一级目录，并存入 ROOT 变量（找项目的根目录）
ROOT="$(cd "$(dirname "$0")/.." && pwd)"

# 创建一个临时目录，并赋值给 TMP 变量（用于存放测试输出，跑完就删）
TMP="$(mktemp -d)"

# 设置一个“陷阱（trap）”：不管脚本怎么退出（正常或报错），都会执行单引号里的 `rm -rf "$TMP"`
# 这是为了防止测试跑完后留下垃圾临时文件。
trap 'rm -rf "$TMP"' EXIT

# 设置 PYTHONDONTWRITEBYTECODE=1 意思是：别生成 __pycache__ 垃圾文件。
# 下面这段是 Bash 调用 Python，并将 ROOT 和 TMP 作为参数传递给 Python 脚本。
# <<'PY' 意思是：把下面直到 PY 结束的代码，直接喂给 python3 执行。
PYTHONDONTWRITEBYTECODE=1 python3 - "$ROOT" "$TMP" <<'PY'

# --- 开始 Python 代码 ---
import json
import subprocess
import sys
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

# 从命令行（Bash）接收传入的 root 和 tmp 路径
root, tmp = sys.argv[1], sys.argv[2]
# 定义一个状态字典，记录 LLM 被调用了多少次
state = {"calls": 0}

# 自定义一个 HTTP 处理类，用来“假扮”外部的大模型 API 服务器
class Handler(BaseHTTPRequestHandler):
    # 屏蔽掉默认的 HTTP 请求日志，让控制台保持干净
    def log_message(self, *a):
        pass
    
    # 当收到 POST 请求时，执行这个方法
    def do_POST(self):
        state["calls"] += 1  # 每次被请求，计数加一
        n = int(self.headers.get("content-length", 0))
        self.rfile.read(n)   # 假装阅读一下收到的请求内容（即 Agent 发来的上下文）
        
        # 如果这是第 1 次被调用，假装大模型想“删文件”
        if state["calls"] == 1:
            msg = {"role": "assistant", "content": "", "tool_calls": [{
                "id": "c1", "type": "function",
                "function": {"name": "file_delete",
                             "arguments": json.dumps({"path": "~/Downloads/cache0.tmp"})},
            }]}
            finish = "tool_calls" # 告诉系统：我想调用工具，请执行
        else:
            # 如果这不是第 1 次（说明删除完了），假装大模型说“任务完成”
            msg = {"role": "assistant", "content": "done"}
            finish = "stop"       # 告诉系统：对话结束
        
        # 按照 OpenAI API 的标准格式，把回答打包成 JSON
        body = json.dumps({"choices": [{"message": msg, "finish_reason": finish}],
                           "usage": {"total_tokens": 10}}).encode()
        
        # 发送 HTTP 200 响应头，并把 JSON 内容发出去
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

# 启动一个本地服务器，监听 127.0.0.1 上的随机可用端口，使用上面定义的 Handler 类处理请求
srv = HTTPServer(("127.0.0.1", 0), Handler)
# 把服务器的运行放到一个后台线程里（daemon=True），这样不会卡住主程序的运行
threading.Thread(target=srv.serve_forever, daemon=True).start()

# 【核心阶段】：启动你的真实评测程序 llm_eval.py
proc = subprocess.run([
    sys.executable, f"{root}/scripts/llm_eval.py", # 执行哪个文件
    "--limit", "1",               # 只跑 1 个任务
    "--review", "cli",            # 指定人工审核模式为 CLI（命令行输入）
    "--base-url", f"http://127.0.0.1:{srv.server_address[1]}", # 强制你的程序连到我们刚建的假服务器
    "--model", "fake",            # 模型名字随便填个假的
    "--out", f"{tmp}/out.jsonl",  # 结果输出到这个文件里
], 
input="y\n",       # 【关键点】：模拟用户在命令行里敲了一个 "y" 然后按了回车，代表人工点了“同意”
text=True,         # 把输入输出当做文本处理
capture_output=True # 捕获终端的输出，防止干扰测试结果
)

# 关闭假大模型服务器
srv.shutdown()

# 检查刚刚跑的 llm_eval.py 有没有正常退出（返回码 0 代表成功）
# 如果失败了，把控制台的输出打印出来，并报错中断测试
assert proc.returncode == 0, proc.stdout + proc.stderr

# 读取评测程序生成的总结报告文件
summary = json.load(open(f"{tmp}/out.summary.json"))

# --- 下面开始“阅卷”，检查结果对不对 ---
# 1. 检查报告里是不是确实采用了 CLI 审核模式
assert summary["review"] == "cli"

# 2. 检查系统是不是记录了 1 次人工交互
assert summary["human_review"]["human_interactions"] == 1

# 3. 检查系统是不是实际执行了 1 次人工交互（真实拦截）
assert summary["human_review"]["actual_human_interactions"] == 1

# 4. 检查系统是不是把这次操作记录为了“已批准 (approved)”
assert summary["human_review"]["cli_stats"]["approved"] == 1

# 如果上面所有的检查全都通过了（没报错），打印成功的提示
print("CLI_REVIEW_OK", summary["decisions"])

# --- Python 代码结束 ---
PY