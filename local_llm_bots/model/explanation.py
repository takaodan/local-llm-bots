"""解説の入力と生成設定。入力の妥当性はワーカーの受信時に検証。"""

from dataclasses import dataclass
from typing import Literal, Optional, TypedDict, Union


class _ImageMetadata(TypedDict, total=False):
    mimeType: Optional[str]
    width: Optional[int]
    height: Optional[int]
    sizeBytes: Optional[int]


class Image(_ImageMetadata):
    id: Union[int, str]


# 画像のみの投稿では本文の欠落と明示的な null を区別したまま保持
class Post(TypedDict, total=False):
    """手動の解説やベンチマークでは投稿 ID を省略可能。"""

    id: int
    body: Optional[str]
    images: Optional[list[Image]]


class HistoryMessage(TypedDict):
    role: Literal["user", "assistant"]
    content: str


class _Context(TypedDict, total=False):
    inputTruncated: bool
    parentPost: Optional[Post]
    schemaVersion: Literal[2]
    kind: Literal["explanation", "followup"]
    question: Optional[str]
    history: list[HistoryMessage]
    truncation: dict


class ExplanationInput(_Context):
    """CLI とワーカーが共有する入力。投稿の追加項目もそのまま推論に使用。"""

    targetPost: Post


class WorkerJob(ExplanationInput):
    """ジョブ API で取得した入力に含まれる識別子とリース情報。"""

    jobId: str
    roomId: int
    postId: int
    leaseToken: str
    leaseExpiresAt: str


@dataclass(frozen=True)
class GenerationOptions:
    num_ctx: int
    num_predict: int
    think: Optional[bool]
    temperature: float = 0.2
    repeat_penalty: float = 1.1
