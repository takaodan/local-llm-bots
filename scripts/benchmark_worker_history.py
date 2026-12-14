"""合成した追加質問を実ワーカーで処理し、試験時だけコンテキスト長を変更。"""
import argparse
import json
import os
from pathlib import Path
import sys
import time
from unittest.mock import patch
import urllib.request

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from local_llm_bots.worker.api import validate_job
from local_llm_bots.worker.runner import generate_explanation


def cases():
    turns = [
        ("最初の方式は？", "方式Aは差分同期です。"),
        ("必須条件は暗号化、期限は木曜です。", "条件を記録しました。"),
        ("訂正。期限は金曜です。", "金曜に更新しました。"),
        ("監視対象は？", "転送量とエラー率です。"),
        ("次の方式は？", "方式Bは全件同期です。"),
        ("復旧の順序は？", "1. 停止、2. 復元、3. 再開です。"),
    ]
    post = "同期の試験計画。保存期間は14日。"
    yield "second", post, turns, "さっきの2番目の操作名だけ答えて。", ["復元"]
    yield "first", post, turns, "最初の方式と次の方式の同期方法を順に二つだけ答えて。", ["差分", "全件"]
    yield "constraint", post, turns, "最初に指定した必須条件を一語で答えて。", ["暗号化"]
    yield "revision", post, turns, "訂正後の期限を曜日だけで答えて。", ["金曜"]
    wrong = turns[:-1] + [("保存期間は？", "30日です。")]
    yield "correct", post, wrong, "先ほどの回答の誤りを元投稿に基づき修正し日数だけ答えて。", ["14"]
    code = "export function decode(value: string) { return value.trim(); }\n"
    code += "".join(f"const flag{i} = {i};\n" for i in range(240))
    code = code[:4950] + "\nexport function finish() { return 731; }"
    yield "code", code, turns, "元投稿の最後の関数名と戻り値だけ答えて。", ["finish", "731"]
    text = "".join(f"試験{i}では投稿の表示時間と失敗件数を記録し、遅延時の表示内容を確認した。" for i in range(180))
    tail = "最終決定は藍色案。"
    long_post = text[:5000-len(tail)] + tail
    yield "tail", long_post, turns, "投稿末尾の最終決定の色だけ答えて。", ["藍色"]
    long_turns = [(q, a + text[i*200:i*200+300]) for i, (q,a) in enumerate(turns)]
    yield "stress", long_post, long_turns, "最初の方式と投稿末尾の色だけ答えて。", ["差分", "藍色"]


def make_job(case, count):
    name, body, turns, question, expected = case
    history = [dict(role=role, content=content) for pair in turns
               for role, content in zip(("user", "assistant"), pair)]
    size = len(body.encode())
    return validate_job(dict(
        schemaVersion=2, kind="followup", jobId=name, roomId=1, postId=1,
        leaseToken="fixture", leaseExpiresAt="2099-01-01T00:00:00Z",
        targetPost=dict(id=1, body=body), parentPost=None, question=question,
        history=history[-count:], truncation=dict(
            targetPost=dict(originalBytes=size, retainedBytes=size, omitted=False, cut=None),
            parentPost=None, history=dict(omittedMessages=len(history)-count, messages=[]))))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("url")
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=False)
    os.environ.pop("WORKER_EVALUATION_LOG", None)
    open_url = urllib.request.urlopen
    model = "gemma4:e4b-it-qat"
    with (args.output / "results.jsonl").open("x") as output:
        for ctx in (4096, 8192, 16384):
            for count in (6, 12):
                for case in cases():
                    job = make_job(case, count)
                    row = dict(case=case[0], history=count, ctx=ctx, expected=case[-1])

                    def send(request, timeout):
                        payload = json.loads(request.data)
                        payload["options"].update(num_ctx=ctx, seed=42)
                        # 先頭の識別子で試行間の長い共通接頭辞の再利用を抑制
                        prefix = f"[{ctx}-{count}-{case[0]}]\n"
                        payload["messages"][0]["content"] = prefix + payload["messages"][0]["content"]
                        request.data = json.dumps(payload).encode()
                        with open_url(request, timeout=timeout) as response:
                            data = response.read()
                        import io
                        result = json.loads(data)
                        row.update({k:v for k,v in result.items() if k.endswith(("_duration","_count"))})
                        row.update(answer=result["message"]["content"], reason=result["done_reason"])
                        return io.BytesIO(data)

                    start = time.monotonic()
                    try:
                        with patch("urllib.request.urlopen", send):
                            generate_explanation(job, model=model, ollama_url=args.url, timeout=90)
                    except (OSError, ValueError) as error:
                        row["error"] = str(error)
                    row["elapsed"] = round(time.monotonic()-start, 3)
                    with open_url(args.url + "/api/ps", timeout=10) as response:
                        loaded = json.load(response)["models"][0]
                    for key in ("size", "size_vram", "context_length"):
                        row[key] = loaded[key]
                    print(json.dumps(row, ensure_ascii=False), file=output, flush=True)
                    print(ctx, count, case[0], row["elapsed"], row.get("answer","")[:60], flush=True)


if __name__ == "__main__":
    main()
