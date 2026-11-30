"""サービス起動前に環境の取り違えを検査。"""

import argparse
import os


def validate_environment(environment, values):
    port = {"dev": 13000, "prod": 3000}[environment]
    if values.get("CHABOT_API_URL") != f"http://127.0.0.1:{port}":
        raise ValueError("環境に対応するChabot APIの接続先を設定してください")
    if values.get("OLLAMA_URL") != "http://127.0.0.1:11434":
        raise ValueError("共有Ollamaの接続先を設定してください")
    if len(values.get("WORKER_TOKEN", "")) < 32:
        raise ValueError("32文字以上の環境専用トークンを設定してください")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("environment", choices=("dev", "prod"))
    args = parser.parse_args()
    try:
        validate_environment(args.environment, os.environ)
    except ValueError as error:
        parser.exit(1, f"設定エラー: {error}\n")


if __name__ == "__main__":
    main()
