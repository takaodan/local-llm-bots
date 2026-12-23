import os
from dataclasses import dataclass
from pathlib import Path

from ..model.ollama import configured_num_ctx


def load_persona(directory):
    root = Path(directory)
    system = root / "system.md"
    knowledge = root / "knowledge"
    paths = [system]
    if knowledge.is_dir() and not knowledge.is_symlink():
        paths.extend(sorted(
            path for path in knowledge.iterdir()
            if path.suffix == ".md" and not path.name.startswith(".")
            and not path.is_symlink() and path.is_file()
        ))

    parts = []
    remaining = configured_num_ctx()
    for path in paths:
        if path.is_symlink() or not path.is_file() or path.stat().st_size > 32768:
            raise ValueError("人格ファイルの形式またはサイズが不正です")
        text = path.read_text(encoding="utf-8").strip()
        if not text and path == system:
            raise ValueError("system.md が空です")
        if text:
            remaining -= len(text.encode()) + (2 if parts else 0)
            if remaining < 0:
                raise ValueError("人格ファイルがコンテキスト上限を超えます")
            parts.append(text)
    return "\n\n".join(parts)


@dataclass(frozen=True)
class Settings:
    system: str
    predict: int = 128
    temperature: float = 0.6
    timeout: int = 45
    history: int = 6
    chars: int = 300
    assistant_chars: int = 1000
    body_bytes: int = 16384
    think: bool = False

    @classmethod
    def load(cls):
        directory = os.environ.get("ASSISTANT_PERSONA_DIR")
        if not directory:
            raise ValueError("ASSISTANT_PERSONA_DIR が必要です")
        think = os.getenv("ASSISTANT_THINK", "false").strip().lower()
        if think not in ("true", "false"):
            raise ValueError("ASSISTANT_THINK は true または false を指定してください")
        return cls(
            system=load_persona(directory),
            predict=int(os.getenv("ASSISTANT_NUM_PREDICT", "128")),
            temperature=float(os.getenv("ASSISTANT_TEMPERATURE", "0.6")),
            timeout=int(os.getenv("ASSISTANT_TIMEOUT", "45")),
            history=int(os.getenv("ASSISTANT_MAX_HISTORY", "6")),
            chars=int(os.getenv("ASSISTANT_MAX_INPUT_CHARS", "300")),
            assistant_chars=int(os.getenv("ASSISTANT_MAX_ASSISTANT_CHARS", "1000")),
            body_bytes=int(os.getenv("ASSISTANT_MAX_BODY_BYTES", "16384")),
            think=think == "true",
        )

    def __post_init__(self):
        if not 1 <= self.predict <= 1024 or not 0 <= self.temperature <= 2:
            raise ValueError("生成設定が範囲外です")
        if not 1 <= self.timeout <= 120 or not 1 <= self.chars <= 2000:
            raise ValueError("期限または入力上限が範囲外です")
        if not 0 <= self.history <= 20 or self.history % 2:
            raise ValueError("履歴上限には0〜20の偶数を指定してください")
        if not 1 <= self.assistant_chars <= 4000 or not 1 <= self.body_bytes <= 65536:
            raise ValueError("過去回答またはHTTP本文の上限が範囲外です")
        if len(self.system.encode()) + self.predict + 256 >= configured_num_ctx():
            raise ValueError("人格ファイルがコンテキスト上限を超えます")
