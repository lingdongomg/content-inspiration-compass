"""账号输入解析（T2-F1；P1-F1 扩展快手 / 小红书）。

支持：
- 抖音：sec_uid、主页链接（https://www.douyin.com/user/<sec_uid>）、含链接的分享文案（含无协议形式）；
- 快手：主页链接（https://www.kuaishou.com/profile/<user_id>）、短链/分享文案（v.kuaishou.com）；
- 小红书：主页链接（https://www.xiaohongshu.com/user/profile/<24位hex>）、短链/分享文案（xhslink.com）。
短链/视频链接等无法本地提取账号 ID 的输入返回 source_kind="resolve_url"，由服务层调用对应平台
采集适配器的解析方法（或提示用户粘贴最终主页链接）。
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from urllib.parse import urlparse

SEC_UID_PATTERN = re.compile(r"^MS4wLjABAAAA[A-Za-z0-9_-]{16,}$")
_SEC_UID_ANY = re.compile(r"MS4wLjABAAAA[A-Za-z0-9_-]{16,}")
_USER_PATH_RE = re.compile(r"/user/(MS4wLjABAAAA[A-Za-z0-9_-]{16,})")
_KUAISHOU_PROFILE_RE = re.compile(r"/profile/([A-Za-z0-9_-]{3,64})")
_XHS_PROFILE_RE = re.compile(r"/user/profile/([0-9a-fA-F]{24})")
_URL_RE = re.compile(r"https?://[A-Za-z0-9\-._~:/?#\[\]@!$&'()*+,;=%]+", re.IGNORECASE)
_SHORT_RE = re.compile(r"(?<![/\w])v\.douyin\.com/[A-Za-z0-9]+")
_DOUYIN_NO_SCHEME_RE = re.compile(r"(?:www\.|m\.)?douyin\.com/\S+", re.IGNORECASE)
_KUAISHOU_SHORT_RE = re.compile(r"(?<![/\w])v\.kuaishou\.com/[A-Za-z0-9]+")
_KUAISHOU_NO_SCHEME_RE = re.compile(r"(?:www\.|m\.)?kuaishou\.com/\S+", re.IGNORECASE)
_XHS_SHORT_RE = re.compile(r"(?<![/\w])xhslink\.com/[A-Za-z0-9/]+", re.IGNORECASE)
_XHS_NO_SCHEME_RE = re.compile(r"(?:www\.)?xiaohongshu\.com/\S+", re.IGNORECASE)

SUPPORTED_PLATFORMS: tuple[str, ...] = ("douyin", "kuaishou", "xiaohongshu")
SUPPORT_HINT = "支持抖音/快手/小红书的主页链接、分享口令或账号 ID"


class AccountInputError(ValueError):
    """无法从输入中识别账号（API 层映射为 400 INVALID_ACCOUNT_INPUT）。"""


@dataclass(frozen=True)
class ParsedAccountRef:
    sec_uid: str | None
    source_kind: str  # "sec_uid" | "user_url" | "resolve_url"
    raw_url: str | None = None
    platform: str = "douyin"

    @property
    def platform_uid(self) -> str | None:
        """平台账号唯一标识（抖音 sec_uid / 快手 user_id / 小红书 user_id）。"""
        return self.sec_uid


def _strip_trailing_punct(url: str) -> str:
    return url.rstrip(".,;:!?)]}>\"'，。；：！？）】》")


def _is_douyin_host(host: str) -> bool:
    host = host.lower()
    return host == "douyin.com" or host.endswith(".douyin.com") or host == "iesdouyin.com" or host.endswith(".iesdouyin.com")


def _is_kuaishou_host(host: str) -> bool:
    host = host.lower()
    return host == "kuaishou.com" or host.endswith(".kuaishou.com") or host == "kuaishou.cn" or host.endswith(".kuaishou.cn")


def _is_xhs_host(host: str) -> bool:
    host = host.lower()
    return host == "xiaohongshu.com" or host.endswith(".xiaohongshu.com") or host == "xhslink.com" or host.endswith(".xhslink.com")


def _parse_url(url: str) -> ParsedAccountRef | None:
    parsed_url = urlparse(url)
    host = (parsed_url.hostname or "").lower()
    path = parsed_url.path or ""
    if _is_douyin_host(host):
        path_match = _USER_PATH_RE.search(path)
        if path_match:
            return ParsedAccountRef(sec_uid=path_match.group(1), source_kind="user_url", platform="douyin")
        return ParsedAccountRef(sec_uid=None, source_kind="resolve_url", raw_url=url, platform="douyin")
    if _is_kuaishou_host(host):
        if host.startswith("v.") or host == "v.kuaishou.com":
            return ParsedAccountRef(sec_uid=None, source_kind="resolve_url", raw_url=url, platform="kuaishou")
        path_match = _KUAISHOU_PROFILE_RE.search(path)
        if path_match:
            return ParsedAccountRef(sec_uid=path_match.group(1), source_kind="user_url", platform="kuaishou")
        return ParsedAccountRef(sec_uid=None, source_kind="resolve_url", raw_url=url, platform="kuaishou")
    if _is_xhs_host(host):
        if host == "xhslink.com" or host.endswith(".xhslink.com"):
            return ParsedAccountRef(sec_uid=None, source_kind="resolve_url", raw_url=url, platform="xiaohongshu")
        path_match = _XHS_PROFILE_RE.search(path)
        if path_match:
            return ParsedAccountRef(sec_uid=path_match.group(1), source_kind="user_url", platform="xiaohongshu")
        return ParsedAccountRef(sec_uid=None, source_kind="resolve_url", raw_url=url, platform="xiaohongshu")
    return None


def parse_account_input(raw: str) -> ParsedAccountRef:
    """把用户输入解析为账号引用；无法识别时抛 AccountInputError。"""
    text = (raw or "").strip()
    if not text:
        raise AccountInputError(f"输入不能为空：请粘贴主页链接、分享口令或账号标识（{SUPPORT_HINT}）")

    if SEC_UID_PATTERN.fullmatch(text):
        return ParsedAccountRef(sec_uid=text, source_kind="sec_uid", platform="douyin")

    # 含协议链接（整段分享文案中也适用）
    url_match = _URL_RE.search(text)
    if url_match:
        url = _strip_trailing_punct(url_match.group(0))
        parsed = _parse_url(url)
        if parsed is None:
            raise AccountInputError("仅支持抖音/快手/小红书账号：请粘贴对应平台主页链接、分享口令或账号 ID")
        return parsed

    # 无协议链接：主页链接 / 短链
    path_match = _USER_PATH_RE.search(text)
    if path_match:
        return ParsedAccountRef(sec_uid=path_match.group(1), source_kind="user_url", platform="douyin")

    lower = text.lower()
    if "kuaishou" in lower:
        matched = _KUAISHOU_PROFILE_RE.search(text)
        if matched:
            return ParsedAccountRef(sec_uid=matched.group(1), source_kind="user_url", platform="kuaishou")
    if "xiaohongshu" in lower or "xhslink" in lower:
        matched = _XHS_PROFILE_RE.search(text)
        if matched:
            return ParsedAccountRef(sec_uid=matched.group(1), source_kind="user_url", platform="xiaohongshu")

    for regex, platform in (
        (_SHORT_RE, "douyin"),
        (_KUAISHOU_SHORT_RE, "kuaishou"),
        (_XHS_SHORT_RE, "xiaohongshu"),
    ):
        short_match = regex.search(text)
        if short_match:
            return ParsedAccountRef(
                sec_uid=None,
                source_kind="resolve_url",
                raw_url="https://" + _strip_trailing_punct(short_match.group(0)),
                platform=platform,
            )

    for regex, platform in (
        (_DOUYIN_NO_SCHEME_RE, "douyin"),
        (_KUAISHOU_NO_SCHEME_RE, "kuaishou"),
        (_XHS_NO_SCHEME_RE, "xiaohongshu"),
    ):
        no_scheme = regex.search(text)
        if no_scheme:
            return ParsedAccountRef(
                sec_uid=None,
                source_kind="resolve_url",
                raw_url="https://" + _strip_trailing_punct(no_scheme.group(0)),
                platform=platform,
            )

    # 文本中独立的 sec_uid（抖音）
    loose = _SEC_UID_ANY.search(text)
    if loose:
        return ParsedAccountRef(sec_uid=loose.group(0), source_kind="sec_uid", platform="douyin")

    raise AccountInputError("无法识别：请粘贴抖音/快手/小红书主页链接、分享口令或账号 ID")