import argparse
import os
import sys

from .chat import events
from .persona import Settings
from .server import AssistantServer
from .validation import validate


def main():
    parser = argparse.ArgumentParser(description="対話用の内部API")
    parser.add_argument("--ask", help="サーバーを起動せず1問だけ試行")
    args = parser.parse_args()
    settings = Settings.load()
    if args.ask is not None:
        payload = {"messages": [{"role": "user", "content": args.ask}]}
        for event, data in events(settings, validate(payload, settings)):
            if event == "delta":
                print(data["content"], end="", flush=True)
            else:
                print()
                print(data, file=sys.stderr)
        return

    address = (os.getenv("ASSISTANT_BIND_HOST", "127.0.0.1"), int(os.getenv("ASSISTANT_PORT", "11500")))
    if address[0] in ("", "0.0.0.0", "::"):
        parser.error("内部通信用のアドレスを指定してください")
    with AssistantServer(address, settings, os.getenv("ASSISTANT_API_TOKEN")) as server:
        server.serve_forever()


if __name__ == "__main__":
    main()
