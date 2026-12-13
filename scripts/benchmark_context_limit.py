"""履歴12件の合成入力でコンテキスト境界を測定。"""
import argparse
import json
from pathlib import Path
import time
import urllib.error
import urllib.request

from benchmark_worker_history import cases, make_job
from local_llm_bots.model.prompts import build_messages


def messages(rows, extra):
    job = make_job(next(cases()), 12)
    job["question"] = "監査記録の冒頭・中間・末尾の承認番号を順に3つ答え、各番号がどの位置にあったか説明して。"
    for i, message in enumerate(job["history"]):
        start = rows * i // 12
        end = rows * (i + 1) // 12
        message["content"] = "".join(
            f"点検{n:04d}：検索と通知の応答時間を比較し、異常なしと記録。\n"
            for n in range(start, end)
        )
    history = job["history"]
    history[0]["content"] = "冒頭の承認番号は7153。\n" + history[0]["content"]
    history[6]["content"] = "中間の承認番号は4826。\n" + history[6]["content"]
    history[-1]["content"] += " a" * extra + "\n末尾の承認番号は9362。"
    return build_messages(job)


def run(ctx, rows, extra, label):
    payload = dict(model="gemma4:e4b-it-qat", messages=messages(rows, extra),
                   stream=False, think=False, options=dict(num_ctx=ctx, seed=42,
                   num_predict=1 if label=="calibration" else 550,
                   temperature=0.2, repeat_penalty=1.1))
    # 各試行の先頭に異なる1桁を付けて接頭辞の再利用を抑制
    payload["messages"][0]["content"] = str(run.index % 10) + "\n" + payload["messages"][0]["content"]
    run.index += 1
    request = urllib.request.Request(args.url+"/api/chat", json.dumps(payload).encode(),
                                     {"Content-Type":"application/json"})
    started = time.monotonic()
    try:
        with urllib.request.urlopen(request, timeout=90) as response:
            result = json.load(response)
    except urllib.error.HTTPError as error:
        result = {"error":error.read().decode()}
    except OSError as error:
        result = {"error":str(error)}
    result.update(ctx=ctx, rows=rows, extra=extra, case=label,
                  seconds=round(time.monotonic()-started,3))
    print(json.dumps(result,ensure_ascii=False),file=output,flush=True)
    print(ctx,label,result.get("prompt_eval_count"),result.get("eval_count"),
          result["seconds"],result.get("message",{}).get("content","")[:120],
          result.get("error",""),flush=True)
    return result.get("prompt_eval_count")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("url")
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    run.index = 0
    with args.output.open("x") as output:
        base = run(4096,24,0,"calibration")
        slope = (run(4096,48,0,"calibration")-base)//24
        intercept = base - 24*slope
        print(slope,intercept,flush=True)
        for ctx in (4096,8192,16384):
            for label, target in (("reserve",ctx-550),("edge",ctx-8),("overflow",ctx+128)):
                rows, extra = divmod(target-intercept,slope)
                run(ctx,rows,extra,label)
