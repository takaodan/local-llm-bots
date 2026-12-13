"""同じ投稿とseedで従来・現行の解説を比較。"""
import argparse
import json
from pathlib import Path
import sys
import urllib.request

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from local_llm_bots.model.prompts import build_messages

CASES = {
    "image": "投稿一覧の画像を遅延読み込みに変更した。",
    "cache": "KVキャッシュをq8_0に変更。今回のGPUでは128 MiBから68 MiBになった。モデル本体は同じ。生成速度は未測定。",
    "code": 'import Search from "./Search";\ntype Result = { id: number; deleted: boolean };',
    "deadline": "全員の移行は木曜。訂正、対象は試験参加者だけで金曜に変更。一般公開日は未定。",
    "latency": "検索の中央値は120msから80msに改善したが、95パーセンタイルは300msから410msに悪化。比較対象はキャッシュが温まった場合のみ。",
    "plan": "通知の重複を減らすため、来月から一部の端末で再送間隔を延ばす予定。効果はまだ検証していない。",
    "function": "function price(n: number) { return n >= 10 ? n * 90 : n * 100; }",
    "scope": "全店舗で返品を受け付けると告知した。訂正、対象は直営店のみ。受付は購入後14日以内で、開封済みの商品は対象外。",
}


HOLDOUT = {
    "rollout": "対象を全支店から北支店に訂正。開始日も火曜から水曜に変更した。理由は非公表。",
    "timing": "平日の測定で初回は7秒から9秒に悪化、2回目は3秒から1秒に改善。休日は測定していない。",
    "limit": "function fee(x: number) { return x > 5 ? x * 7 : x * 12; }",
    "trial": "一部の利用者に限り新しい画面を試す。公開日は未定。操作時間の短縮は目標で、実測値はまだない。",
}


LONG_CASES = {
    "services": "平日ピーク時の更新前後の中央値と95パーセンタイル。単位はミリ秒。"
    "検索は120→80、300→410。通知は62→53、211→178。ログインは140→160、490→530。"
    "画像は310→270、820→790。一覧は113→102、350→319。返信は94→91、256→280。"
    "添付は512→421、997→899。集計は750→640、1800→1530。"
    "ただし集計だけ検証環境。他は本番。休日は未測定。全体展開の判断は保留。",
    "policies": "機能ごとの公開条件を更新した。検索は有料会員のみ、月100回まで。"
    "通知は無料会員も利用可能だが22時から翌7時は停止。画像は1枚8MBまでで動画は対象外。"
    "添付は1投稿3件まで。返信は投稿後48時間まで編集可能。削除済みの返信は復元不可。"
    "エクスポートは管理者のみ、直近90日まで。共有リンクは発行から72時間で失効。"
    "集計は毎朝6時に更新する予定で開始日は未定。訂正、検索上限は月80回。"
    "試験参加者の検索だけは月150回まで。既存の共有リンクは従来通り24時間で失効。",
    "branches": """function shipping(weight, zone, express, member) {
  if (weight <= 0) return null;
  if (zone === 'island' && express) return null;
  if (weight > 30) return 'quote';
  let fee = weight <= 2 ? 430 : weight <= 10 ? 790 : 1320;
  if (zone === 'island') fee += 620;
  if (express) fee += 350;
  if (member && weight <= 10) fee -= 120;
  return Math.max(400, fee);
}""",
}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("url")
    parser.add_argument("output", type=Path)
    parser.add_argument("seed", type=int)
    parser.add_argument("--holdout", action="store_true")
    parser.add_argument("--limits", action="store_true")
    parser.add_argument("--final", action="store_true")
    args = parser.parse_args()
    cases = HOLDOUT if args.holdout else CASES
    variants = [("baseline", 350), ("candidate", 350)]
    if args.limits:
        cases = {**LONG_CASES, **CASES, **HOLDOUT}
        variants = [("candidate", 350), ("candidate", 1024)]
    if args.final:
        cases = {**LONG_CASES, **CASES, **HOLDOUT}
        variants = [("candidate", 1024)]
    baseline = (ROOT / "benchmarks/explanation-quality/baseline.txt").read_text()
    with args.output.open("x") as output:
        for name, body in cases.items():
            for variant, limit in variants:
                job = dict(targetPost={"body":body}, parentPost=None, schemaVersion=2,
                           kind="explanation", truncation={})
                messages = build_messages(job, "explain")
                if variant == "baseline":
                    messages[0]["content"] = baseline + "省略された本文の内容を推測しないでください。"
                options = dict(num_ctx=16384, num_predict=limit, temperature=0.2,
                               repeat_penalty=1.1, seed=args.seed)
                payload = dict(model="gemma4:e4b-it-qat", messages=messages,
                               stream=False, think=False, options=options)
                request = urllib.request.Request(args.url + "/api/chat", json.dumps(payload).encode(),
                                                 {"Content-Type":"application/json"})
                with urllib.request.urlopen(request, timeout=90) as response:
                    result = json.load(response)
                result.update(limit=limit, case=name, variant=variant, seed=args.seed, prompt=messages[0]["content"])
                print(json.dumps(result, ensure_ascii=False), file=output, flush=True)
                print(name, variant, limit, result["eval_count"], result["done_reason"], flush=True)


if __name__ == "__main__":
    main()
