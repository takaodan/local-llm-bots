"""明示的に有効化した開発用の生成評価記録。"""

from contextlib import contextmanager
from datetime import datetime, timezone
import json
import logging
from logging.handlers import RotatingFileHandler
import os
from pathlib import Path
import time


class EvaluationFileHandler(RotatingFileHandler):
    def _open(self):
        # ローテーション後の新規ファイルにも同じ権限を適用
        descriptor = os.open(self.baseFilename, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
        return os.fdopen(descriptor, "a", encoding="utf-8")


def _sanitize_messages(messages):
    sanitized = []
    for message in messages:
        if "images" not in message:
            sanitized.append(message)
            continue
        cleaned = {key: value for key, value in message.items() if key != "images"}
        cleaned["image_count"] = len(message["images"])
        sanitized.append(cleaned)
    return sanitized


@contextmanager
def evaluation_record(job, model, messages, settings):
    path = os.getenv("WORKER_EVALUATION_LOG")
    if not path:
        yield {}
        return
    started = time.monotonic()
    record = {
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "job_id": job.get("jobId"),
        "model": model,
        "messages": _sanitize_messages(messages),
        "settings": settings,
    }
    try:
        yield record
    except Exception as error:
        record["status"] = "failed"
        record["error_type"] = type(error).__name__
        # 固定の検証エラーだけを記録し、接続情報の混入を防止
        if type(error) is ValueError:
            record["validation_error"] = str(error)
        raise
    else:
        record["status"] = "succeeded"
    finally:
        record["elapsed_seconds"] = round(time.monotonic() - started, 3)
        try:
            if "retry_messages" in record:
                record["retry_messages"] = _sanitize_messages(record["retry_messages"])
            target = Path(path).expanduser()
            target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            # 新規ファイルを所有者だけが読める権限で作成
            handler = EvaluationFileHandler(target, maxBytes=5 * 1024 * 1024,
                                          backupCount=3, encoding="utf-8")
            try:
                payload = json.dumps(record, ensure_ascii=False)
                event = logging.LogRecord("worker.evaluation", logging.INFO, "", 0,
                                          payload, (), None)
                handler.emit(event)
            finally:
                handler.close()
        except OSError:
            logging.getLogger(__name__).warning("評価ログの保存に失敗しました")
