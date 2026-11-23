import argparse
import json
import sys
import time
import urllib.error

from ..model.ollama import generate


def answer(history, text, args):
    # 成功するまで元の履歴は変更しない
    candidate = history + [{"role": "user", "content": text}]
    if args.debug:
        print("Ollamaへ送信する履歴:", file=sys.stderr)
        print(json.dumps(candidate, ensure_ascii=False, indent=2), file=sys.stderr)
    started = time.monotonic()

    result = generate(
        candidate,
        model=args.model,
        base_url=args.base_url,
        timeout=args.timeout,
    )
    content = result["message"]["content"]

    print(f"\nAI: {content}")
    print(f"モデル: {result.get('model', args.model)}")
    print(f"リクエスト全体: {time.monotonic() - started:.2f}秒")

    count = result.get("eval_count", 0)
    duration = result.get("eval_duration", 0)
    if (
        isinstance(count, (int, float))
        and isinstance(duration, (int, float))
        and duration > 0
    ):
        print(f"生成速度: {count / (duration / 1_000_000_000):.2f} tokens/s")

    return candidate + [{"role": "assistant", "content": content}]


def main() -> int:
    parser = argparse.ArgumentParser(description="ローカルLLMと会話する")
    parser.add_argument("--message", help="指定時は1回だけ生成する")
    parser.add_argument("--model", default="gemma3:4b")
    parser.add_argument("--base-url", default="http://127.0.0.1:11434")
    parser.add_argument("--timeout", type=float, default=120)
    parser.add_argument("--debug", action="store_true", help="Ollamaへ送る履歴を表示する")
    args = parser.parse_args()

    if args.message is not None and not args.message.strip():
        parser.error("--message に空でない質問を指定してください")
    if not 0 < args.timeout < float("inf"):
        parser.error("--timeout は正の有限の秒数を指定してください")

    history = []
    if args.message is None:
        print("対話モード。/exit で終了、/clear で履歴を消去します")

    try:
        while True:
            if args.message is not None:
                text = args.message
            else:
                try:
                    text = input("\nあなた: ").strip()
                except EOFError:
                    return 0

                if text == "/exit":
                    return 0
                if text == "/clear":
                    history = []
                    print("履歴を消去しました")
                    continue
                if not text:
                    continue

            try:
                history = answer(history, text, args)
            except (urllib.error.URLError, TimeoutError, ValueError) as error:
                print(f"生成に失敗しました: {error}", file=sys.stderr)
                if args.message is not None:
                    return 1
                print("履歴は更新していません。再入力できます", file=sys.stderr)
                continue

            if args.message is not None:
                return 0
    except KeyboardInterrupt:
        print("\n中断しました", file=sys.stderr)
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
