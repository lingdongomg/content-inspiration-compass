"""账号输入解析（T2-F1）。

支持：sec_uid、抖音主页链接（https://www.douyin.com/user/<sec_uid>）、含链接的分享文案（含无协议形式）。
短链/视频链接等无法本地提取 sec_uid 的输入返回 source_kind="resolve_url"，由服务层调用采集器
`parse-url` 解析（或提示用户粘贴最终主页链接）。
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from urllib.parse import urlparse

SEC_UID_PATTERN = re.compile(r"^MS4wLjABAAAA[A-Za-z0-9_-]{16,}$")
_SEC_UID_ANY = re.compile(r"MS4wLjABAAAA[A-Za-z0-9_-]{16,}")
_USER_PATH_RE = re.compile(r"/user/(MS4wLjABAAAA[A-Za-z0-9_-]{16,})")
_URL_RE = re.compile(r"https?://[A-Za-z0-9\-._~:/?#\[\]@!$&'()*+,;=%]+", re.IGNORECASE)
_SHORT_RE = re.compile(r"(?<![/\w])v\.douyin\.com/[A-Za-z0-9]+")
_DOUYIN_NO_SCHEME_RE = re.compile(r"(?:www\.|m\.)?douyin\.com/\S+", re.IGNORECASE)


class AccountInputError(ValueError):
    """无法从输入中识别账号（API 层映射为 400 INVALID_ACCOUNT_INPUT）。"""


@dataclass(frozen=True)
class ParsedAccountRef:
    sec_uid: str | None
    source_kind: str  # "sec_uid" | "user_url" | "resolve_url"
    raw_url: str | None = None


def _strip_trailing_punct(url: str) -> str:
    return url.rstrip(".,;:!?)]}>\"'，。；：！？）】》")


def _is_douyin_host(host: str) -> bool:
    host = host.lower()
    return host == "douyin.com" or host.endswith(".douyin.com") or host == "iesdouyin.com" or host.endswith(".iesdouyin.com")


def parse_account_input(raw: str) -> ParsedAccountRef:
    """把用户输入解析为账号引用；无法识别时抛 AccountInputError。"""
    text = (raw or "").strip()
    if not text:
        raise AccountInputError("输入不能为空：请粘贴抖音主页链接、分享口令或 sec_uid")

    if SEC_UID_PATTERN.fullmatch(text):
        return ParsedAccountRef(sec_uid=text, source_kind="sec_uid")

    # 含协议链接（整段分享文案中也适用）
    url_match = _URL_RE.search(text)
    if url_match:
        url = _strip_trailing_punct(url_match.group(0))
        host = (urlparse(url).hostname or "").lower()
        if not _is_douyin_host(host):
            raise AccountInputError("仅支持抖音账号：请粘贴抖音主页链接（含 /user/）、抖音分享口令或 sec_uid")
        path_match = _USER_PATH_RE.search(urlparse(url).path or "")
        if path_match:
            return ParsedAccountRef(sec_uid=path_match.group(1), source_kind="user_url")
        return ParsedAccountRef(sec_uid=None, source_kind="resolve_url", raw_url=url)

    # 无协议链接：主页链接 / 短链
    path_match = _USER_PATH_RE.search(text)
    if path_match:
        return ParsedAccountRef(sec_uid=path_match.group(1), source_kind="user_url")

    short_match = _SHORT_RE.search(text)
    if short_match:
        return ParsedAccountRef(sec_uid=None, source_kind="resolve_url", raw_url="https://" + _strip_trailing_punct(short_match.group(0)))

    no_scheme = _DOUYIN_NO_SCHEME_RE.search(text)
    if no_scheme:
        return ParsedAccountRef(sec_uid=None, source_kind="resolve_url", raw_url="https://" + _strip_trailing_punct(no_scheme.group(0)))

    # 文本中独立的 sec_uid
    loose = _SEC_UID_ANY.search(text)
    if loose:
        return ParsedAccountRef(sec_uid=loose.group(0), source_kind="sec_uid")

    raise AccountInputError("无法识别：请粘贴抖音主页链接（含 /user/）、分享口令或 sec_uid")
