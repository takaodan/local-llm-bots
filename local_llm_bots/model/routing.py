"""解説モード、一般的な話題、思考の要否を判定。"""

import re

from .explanation import ExplanationInput


QUESTION_SUFFIXES = (
    "について", "評価して", "評価してください", "どう評価する", "どう評価しますか",
    "技術力は", "どう思う", "どう思いますか", "方法", "方法は", "やり方は",
    "どうやって", "理由は", "なぜ", "とは", "違い", "違いは", "おすすめ",
    "おすすめは", "対策は", "コツは", "教えて", "教えてください", "ですか", "ますか",
)

# 手順共有の投稿（実行してください等）を誤分類しないよう、回答・推論・コード依頼に限定
REQUEST_SUFFIXES = (
    "を列挙", "で提示", "証明して", "証明してください", "説明して", "説明してください",
    "解説して", "解説してください", "計算して", "計算してください",
    "求めて", "求めてください", "示して", "示してください",
    "比較して", "比較してください", "答えて", "答えてください",
    "書いて", "書いてください", "実装して", "実装してください",
    "作成して", "作成してください", "修正して", "修正してください",
    "直して", "直してください", "レビューして", "レビューしてください",
)

REASONING_KEYWORDS_RE = re.compile(
    r"証明|背理法|帰納法|導出|アルゴリズム|計算量"
)

FORMAT_SUFFIX_RE = re.compile(
    r"(?:\d+\s*(?:行|文字|字|文|語|個|つ)(?:以内)?|[\wー]+形式|箇条書き|JSON|YAML|SQL)"
    r"(?:で|に)?(?:してください|お願いします)?$",
    re.IGNORECASE,
)

STRICT_FORMAT_RE = re.compile(
    r"箇条書きで\s*\d+|(?:JSON|YAML|SQL|正規表現)(?:形式)?で",
    re.IGNORECASE,
)

CODE_REQUEST_RE = re.compile(
    r"(?:コード|スクリプト|関数|クエリ|SQL|正規表現).*(?:書いて|実装して|作成して|修正して|直して|レビューして)"
    r"|(?:バグ|エラー).*(?:原因|直して|修正して|見つけて)",
    re.IGNORECASE,
)

CODE_FOLLOWUP_RE = re.compile(
    r"バグ|エラー|原因|なぜ|動かない|修正|直して|レビュー|コード|実装|計算量"
)


def is_evaluation_request(body):
    text = body.strip().rstrip("。．！？!?").rstrip()
    return text.endswith(("について", "評価して", "評価してください", "どう評価する",
                          "どう評価しますか", "技術力は", "どう思う", "どう思いますか"))


def resolve_mode(body, mode="auto"):
    if mode != "auto":
        if mode not in ("explain", "evaluate"):
            raise ValueError("不明なモードです")
        return mode
    raw = body.strip()
    if raw.endswith(("?", "？")):
        return "evaluate"
    text = raw.rstrip("。．！？!?").rstrip()
    if text.endswith(QUESTION_SUFFIXES) or text.endswith(REQUEST_SUFFIXES):
        return "evaluate"
    # 末尾が形式指定の場合のみ、直前の依頼を判定
    clauses = re.split(r"(?:[。．！？!?\n]\s*)+", text)
    if (len(clauses) >= 2 and clauses[-2].rstrip().endswith(REQUEST_SUFFIXES)
            and FORMAT_SUFFIX_RE.search(clauses[-1])):
        return "evaluate"
    return "explain"


def requires_thinking(job: ExplanationInput, mode):
    """通常要約の速度を維持しつつ、多段推論や厳密制約が必要な依頼のみ思考を有効化。"""
    if mode == "explain":
        return False
    if job.get("schemaVersion") == 2 and job.get("kind") == "followup":
        text = job.get("question") or ""
        target_body = job.get("targetPost", {}).get("body") or ""
        if "```" in target_body and CODE_FOLLOWUP_RE.search(text):
            return True
    else:
        text = job.get("targetPost", {}).get("body") or ""
    if "```" in text:
        return True
    return bool(
        REASONING_KEYWORDS_RE.search(text)
        or STRICT_FORMAT_RE.search(text)
        or CODE_REQUEST_RE.search(text)
    )


GENERAL_TOPIC_LIMIT = 50
TOPIC_END_RE = re.compile(
    r".+(?:推移|変遷|歴史|動向|概要|特徴|仕組み|使い方|比較|違い|利点|欠点|メリット|"
    r"デメリット|問題点|原因|シェア|とは|とは何か|方法|コツ|選び方|役割|種類|関係)(?:は)?$"
)
CONTEXT_OR_CODE_RE = re.compile(
    r"この|その|あの|これ|それ|あれ|ここ|そこ|上記|前述|先ほど|さっき|昨日|今回|当社|弊社|"
    r"自分の|私の|うちの|添付|画像内|スクショ|前回|返信|^なぜ|^どうして|"
    r"://|www\.|[a-z0-9-]+\.(?:com|org|net|jp|io)|[a-z0-9-]+\.[a-z]{2,}/|[\r\n`~{};=<>$]|"
    r"\b(?:import|return|function|class|def|const|let|select)\s|\w+\(",
    re.IGNORECASE,
)


def is_general_topic(job: ExplanationInput):
    target = job["targetPost"]
    text = (target.get("body") or "").strip()
    if not text or len(text) > GENERAL_TOPIC_LIMIT or CONTEXT_OR_CODE_RE.search(text):
        return False
    if job.get("parentPost") is not None or job.get("history") or job.get("question"):
        return False
    if job.get("kind") == "followup" or job.get("inputTruncated"):
        return False
    if any(source.get(key) for source in (job, target)
           for key in ("attachments", "hasAttachments", "images", "attachment")):
        return False
    truncation = job.get("truncation", {})
    for key in ("targetPost", "parentPost"):
        metadata = truncation.get(key)
        if metadata and (not isinstance(metadata, dict) or metadata.get("omitted")):
            return False
    # 短い報告や作業指示を一般論に置き換えないよう、話題を示す語尾に限定
    return bool(TOPIC_END_RE.fullmatch(text.rstrip("。．！？!?").rstrip()))


def resolve_job_mode(job: ExplanationInput, mode="auto"):
    if mode == "auto" and is_general_topic(job):
        return "general_topic"
    if job.get("schemaVersion") == 2:
        if job["kind"] == "followup":
            return "followup"
        return resolve_mode(job["targetPost"].get("body") or "", mode)
    parent = job.get("parentPost")
    # Chabotの追加質問では親文脈と対象投稿に同じ投稿IDを設定
    if (mode in ("auto", "evaluate") and parent is not None
            and parent.get("id") is not None and parent["id"] == job["targetPost"].get("id")):
        return "followup"
    return resolve_mode(job["targetPost"].get("body") or "", mode)


def is_historical_topic(body: str) -> bool:
    return bool(re.search(r"推移|歴史|変遷", body))
