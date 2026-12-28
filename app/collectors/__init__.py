"""采集适配层（T1-F2，design.md D3）。

业务层使用方式：
    from app.collectors import get_registry, CAP_PROFILE
    profile = get_registry().backend_for(CAP_PROFILE).fetch_profile(sec_uid)
"""

from app.collectors.base import (
    ALL_CAPABILITIES,
    CAP_COMMENTS,
    CAP_COMMENT_REPLIES,
    CAP_HOT_BOARD,
    CAP_PROFILE,
    CAP_WORK_DETAIL,
    CAP_WORKS,
    CollectorAdapter,
)
from app.collectors.douyin_api import DouyinAPIBackend
from app.collectors.collection_gateway import CollectionGatewayBackend
from app.collectors.errors import (
    CapabilityNotConfiguredError,
    CollectorConfigError,
    CollectorError,
    CollectorRequestError,
    CollectorResponseError,
    CollectorTimeoutError,
    CollectorUnavailableError,
    error_from_response,
)
from app.collectors.models import (
    AccountProfile,
    CommentItem,
    HotBoard,
    HotItem,
    Page,
    WorkBrief,
    WorkDetail,
    WorkStats,
)
from app.collectors.mock import MockBackend
from app.collectors.registry import CollectorRegistry, expand_env_placeholders, get_registry
from app.collectors.tiktok_downloader import TikTokDownloaderBackend

__all__ = [
    "ALL_CAPABILITIES",
    "CAP_COMMENTS",
    "CAP_COMMENT_REPLIES",
    "CAP_HOT_BOARD",
    "CAP_PROFILE",
    "CAP_WORK_DETAIL",
    "CAP_WORKS",
    "CollectorAdapter",
    "DouyinAPIBackend",
    "CollectionGatewayBackend",
    "TikTokDownloaderBackend",
    "MockBackend",
    "CollectorRegistry",
    "get_registry",
    "expand_env_placeholders",
    "CapabilityNotConfiguredError",
    "CollectorConfigError",
    "CollectorError",
    "CollectorRequestError",
    "CollectorResponseError",
    "CollectorTimeoutError",
    "CollectorUnavailableError",
    "error_from_response",
    "AccountProfile",
    "CommentItem",
    "HotBoard",
    "HotItem",
    "Page",
    "WorkBrief",
    "WorkDetail",
    "WorkStats",
]
