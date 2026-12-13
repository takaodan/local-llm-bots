"""独立したOllamaで短い投稿解説と履歴付き質問を比較。"""

import argparse
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from local_llm_bots.model.prompts import messages_for_mode


def cases():
    post = {"targetPost": {"body": "投稿一覧の画像を遅延読み込みに変更した。"},
            "parentPost": None}
    yield "post", messages_for_mode(post, "explain"), 350
    history = []
    for topic in ("画像配信", "通知", "全文検索", "投稿一覧", "添付ファイル", "アクセス集計"):
        history.extend([
            {"role": "user", "content": f"{topic}の移行メモを整理したい。旧版との比較項目は？"},
            {"role": "assistant", "content": f"{topic}では段階配信前後の失敗率と応答時間を記録します。"
             "障害を検知した場合の切り戻し担当と判定条件も引き継ぎに含めます。"},
        ])
    job = dict(post, schemaVersion=2, kind="followup", history=history,
               truncation={}, question="通知の移行メモで記録する指標を二つだけ挙げて。")
    yield "followup", messages_for_mode(job, "evaluate"), 550


def measure(args, phase, case, messages, limit, trial, output):
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    host = f"127.0.0.1:{port}"
    env = dict(os.environ, OLLAMA_HOST=host, OLLAMA_MODELS=str(args.models),
               OLLAMA_NUM_PARALLEL="1", OLLAMA_NO_CLOUD="1")
    for key in ("OLLAMA_FLASH_ATTENTION", "OLLAMA_KV_CACHE_TYPE"):
        env.pop(key, None)
    if phase != "auto":
        env["OLLAMA_FLASH_ATTENTION"] = "1"
    if phase == "flash-q8":
        env["OLLAMA_KV_CACHE_TYPE"] = "q8_0"
    log = output / f"{phase}-{case}-{trial}.log"
    with log.open("x") as stream:
        server = subprocess.Popen(["ollama", "serve"], env=env, stdout=stream, stderr=stream)
        try:
            for _ in range(100):
                if server.poll() is not None:
                    raise RuntimeError(f"Ollama startup failed: {log}")
                try:
                    with urllib.request.urlopen(f"http://{host}/api/version", timeout=15) as response:
                        version = json.load(response)["version"]
                    break
                except (urllib.error.URLError, TimeoutError):
                    time.sleep(0.1)
            else:
                raise TimeoutError(host)
            payload = dict(model=args.model, messages=messages, stream=False, think=False,
                           options=dict(num_ctx=4096, num_predict=limit, seed=42,
                                        temperature=0.2, repeat_penalty=1.1))
            req = urllib.request.Request(f"http://{host}/api/chat", json.dumps(payload).encode(),
                                         {"Content-Type": "application/json"})
            with urllib.request.urlopen(req, timeout=300) as response:
                result = json.load(response)
            with urllib.request.urlopen(f"http://{host}/api/ps") as response:
                placement = json.load(response)["models"]
            return dict(phase=phase, case=case, trial=trial, version=version,
                        placement=placement, result=result)
        finally:
            server.terminate()
            server.wait(timeout=30)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--models", type=Path, required=True)
    parser.add_argument("--model", required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--trials", type=int, default=3)
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=False)
    with (args.output / "results.jsonl").open("x") as stream:
        for phase in ("auto", "flash", "flash-q8"):
            for trial in range(1, args.trials + 1):
                for case, messages, limit in cases():
                    row = measure(args, phase, case, messages, limit, trial, args.output)
                    print(json.dumps(row, ensure_ascii=False), file=stream, flush=True)
                    print(phase, case, trial, flush=True)


if __name__ == "__main__":
    main()
