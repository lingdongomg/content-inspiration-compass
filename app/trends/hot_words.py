"""赛道热词周报计算与查询（T4-F3）。

口径（详见 docs/research/T4-F3.md）：

- 周粒度：`stat_week` = 该周周一日期（Asia/Shanghai 自然日）；一周区间 [周一 00:00, 下周一 00:00) 转 UTC 比较 `works.publish_time`；
- 语料：`accounts.track_id = 赛道` 且 `role <> 'dropped'` 的账号的已采作品（要求 `publish_time` 非空）；
- 候选生成（选项 A：jieba 分词 + 词级 2–4 元组 + 停用词/白名单）：
  1) 清洗：NFKC、英文小写、去 URL、去 @用户、去标点与表情符号，保留中文/字母/数字连续片段；
  2) 话题标签（`works.hashtags` 与标题/文案中的 `#话题`）：清洗后的完整话题本身作为候选（来源 hashtag），同时把话题文本按下方规则切词；
  3) 标题 / 文案：jieba 精确分词后，单个词（长度 ≥ 2）与连续 2–4 个有效词组成的短语（总长 ≤ 12）作为候选；停用词/单字词作断点不进入候选；
  4) 过滤：纯数字、含阿拉伯数字、停用词、以虚词/代词等「边界停用字」开头或结尾的候选丢弃（白名单词不受停用词/边界字限制）；候选长度 2–20；
- 提及次数 `mentions` = 本周提及该词的作品数（同一作品内重复出现只计 1 次）；`prev_mentions` = 上周提及作品数；
- 增长率 `growth = (mentions - prev_mentions) / prev_mentions`（保留 4 位小数）；上周为 0 时 `growth = NULL, is_new = true`；
- 入榜门槛：普通候选本周提及 ≥ 2 次；话题标签完整词本周提及 ≥ 1 次；每赛道每周最多存 200 个词；
- `sample_work_ids`：本周提及该词的作品按 (engagement DESC, publish_time DESC, id) 取前 10 个；
- 重算幂等：同一赛道同一周先删后插；停用词/白名单来自内置默认 + `app/trends/stopwords_zh.txt` / `whitelist_zh.txt` + `app_settings`（`hot_words.stopwords` / `hot_words.whitelist` JSON 数组），修改后重算即生效。
"""

from __future__ import annotations

import logging
import re
import unicodedata
from collections import defaultdict
from datetime import date as date_cls
from datetime import datetime, time, timedelta, timezone
from pathlib import Path
from typing import Any, Iterable
from urllib.parse import quote
from zoneinfo import ZoneInfo

from app.jobs.handlers import HandlerResult, PermanentJobError
from app.jobs.queue import JobRow, ensure_utc
from app.trends import keywords as keyword_service

logger = logging.getLogger("tracklens.hot_words")

SHANGHAI = ZoneInfo("Asia/Shanghai")
PLATFORM = "douyin"

HOT_WORD_MIN_MENTIONS = 2
HOT_WORD_MAX_PER_WEEK = 200
HOT_WORD_SAMPLE_LIMIT = 10
HOT_WORD_MAX_NGRAM_TOKENS = 4
HOT_WORD_MAX_CANDIDATE_CHARS = 12
HOT_WORD_MAX_WORD_CHARS = 20
HOT_WORD_MIN_WORD_CHARS = 2

STOPWORDS_FILE = Path(__file__).with_name("stopwords_zh.txt")
WHITELIST_FILE = Path(__file__).with_name("whitelist_zh.txt")

DEFAULT_STOPWORDS: frozenset[str] = frozenset(
    {
        "我们", "你们", "他们", "她们", "它们", "自己", "这个", "那个", "这些", "那些", "什么", "怎么",
        "为什么", "可以", "不是", "没有", "还是", "然后", "但是", "因为", "所以", "如果", "已经", "现在",
        "今天", "大家", "一个", "一些", "各种", "以及", "或者", "不过", "其实", "真的", "非常", "特别",
        "比较", "时候", "这样", "那样", "如何", "多少", "哪里", "哪个", "起来", "出来", "一下", "一起",
        "知道", "觉得", "喜欢", "分享", "视频", "作品", "关注", "点赞", "评论", "收藏", "抖音", "还有",
        "只有", "所有", "很多", "更多", "东西", "感觉", "就是", "这是", "一定", "直接", "完全", "居然",
        "竟然", "终于", "绝对", "建议", "记得", "最后", "开始", "发现", "看到", "看完", "告诉", "需要",
        "应该", "能够", "一直", "一样", "这种", "那种", "这里", "那里", "这么", "那么", "不用", "不能",
        "不会", "不要", "可能", "也许", "而且", "并且", "另外", "同时", "之后", "之前", "以后", "以前",
        "每天", "每周", "今年", "去年", "明年", "当时", "最近", "赶紧", "马上", "必须", "千万", "一定",
        "真的", "有点", "有些", "这么多", "这么多", "一下子", "一下子", "到底", "究竟", "其实", "确实",
        "当然", "虽然", "即使", "无论", "不管", "只要", "除了", "关于", "对于", "通过", "根据", "按照",
        "带来", "看看", "试试", "记住", "学会", "教你", "告诉", "知道", "相信", "希望", "感谢", "欢迎",
        "喜欢", "爱看", "收藏", "转发", "评论", "弹幕", "三连", "关注", "主页", "置顶", "下期", "本期",
        "今天", "明天", "昨天", "晚上", "早上", "中午", "下午", "上午", "时间", "问题", "方法", "方式",
        "时候", "地方", "内容", "过程", "结果", "原因", "情况", "方面", "部分", "东西", "事情", "生活",
        "真的", "好好", "一下", "一点", "一次", "一种", "两个", "三个", "几个", "很多", "不少", "全部",
    }
)

DEFAULT_WHITELIST: frozenset[str] = frozenset(
    {
        "改造", "装修", "收纳", "家装", "老破小", "全屋定制", "装修避坑", "旧房改造", "空气炸锅",
        "早餐", "一人食", "探店", "测评", "口播", "剧情", "美食", "小户型", "旧房", "定制",
    }
)

_STOP_EDGE_CHARS = set("的了是在我你他她它这那有和与就都也很吗呢啊吧呀着过把被让给对从到而但却还又再最更哪谁个么一不没")

_URL_RE = re.compile(r"(?:https?://|www\.)\S+", re.IGNORECASE)
_MENTION_RE = re.compile(r"@[^\s@]+")
_HASHTAG_RE = re.compile(r"#([^\s#]+)")
_RUN_RE = re.compile(r"[\u4e00-\u9fff]+|[a-z0-9]+", re.IGNORECASE)
_CJK_RE = re.compile(r"^[\u4e00-\u9fff]+$")

_jieba_ready = False


class HotWordQueryError(ValueError):
    """热词查询/重算参数非法。"""


class HotWordTrackNotFound(LookupError):
    """赛道不存在。"""


def _jieba(whitelist: frozenset[str] = frozenset()):
    """惰性加载 jieba（首次加载词典约 0.5–1s），仅在实际计算时触发；白名单词加入分词词典以免被切碎。"""
    global _jieba_ready
    if not _jieba_ready:
        import warnings

        with warnings.catch_warnings():
            warnings.simplefilter("ignore", SyntaxWarning)
            import jieba

        jieba.setLogLevel(logging.WARNING)
        _jieba_ready = True
    else:
        import jieba
    for word in whitelist:
        if len(word) >= 2:
            jieba.add_word(word)
    return jieba


def _normalize_term(raw: Any) -> str | None:
    if raw is None:
        return None
    text = unicodedata.normalize("NFKC", str(raw)).strip().lower().lstrip("#")
    text = re.sub(r"\s+", " ", text).strip()
    return text or None


def _read_terms_file(path: Path | None) -> set[str]:
    terms: set[str] = set()
    if path is not None and path.is_file():
        for line in path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            normalized = _normalize_term(line)
            if normalized:
                terms.add(normalized)
    return terms


def _settings_terms(conn: Any, key: str) -> set[str]:
    if conn is None:
        return set()
    try:
        row = conn.execute("SELECT value FROM app_settings WHERE key = %s", (key,)).fetchone()
    except Exception:  # noqa: BLE001 - 读取配置失败不阻断计算
        return set()
    if row is None or not isinstance(row[0], list):
        return set()
    result: set[str] = set()
    for item in row[0]:
        normalized = _normalize_term(item)
        if normalized:
            result.add(normalized)
    return result


def load_stopwords(conn: Any = None, *, extra: Iterable[str] = (), path: Path | None = STOPWORDS_FILE) -> frozenset[str]:
    """内置默认 + 停用词文件 + app_settings(`hot_words.stopwords`) + 调用方额外追加。"""
    terms = set(DEFAULT_STOPWORDS)
    terms.update(_read_terms_file(path))
    terms.update(_settings_terms(conn, "hot_words.stopwords"))
    for item in extra:
        normalized = _normalize_term(item)
        if normalized:
            terms.add(normalized)
    return frozenset(terms)


def load_whitelist(conn: Any = None, *, extra: Iterable[str] = (), path: Path | None = WHITELIST_FILE) -> frozenset[str]:
    """内置默认 + 白名单文件 + app_settings(`hot_words.whitelist`) + 调用方额外追加。"""
    terms = set(DEFAULT_WHITELIST)
    terms.update(_read_terms_file(path))
    terms.update(_settings_terms(conn, "hot_words.whitelist"))
    for item in extra:
        normalized = _normalize_term(item)
        if normalized:
            terms.add(normalized)
    return frozenset(terms)


# --------------------------------------------------------------------------- 候选生成


def normalize_text(raw: Any) -> str:
    """NFKC + 小写 + 去 URL/@用户；保留 # 以便后续识别话题。"""
    text = unicodedata.normalize("NFKC", str(raw or "")).lower()
    text = _URL_RE.sub(" ", text)
    text = _MENTION_RE.sub(" ", text)
    return text


def _clean_hashtag(raw: Any) -> str | None:
    normalized = unicodedata.normalize("NFKC", str(raw or "")).lower().strip().lstrip("#").rstrip("#")
    runs = _RUN_RE.findall(normalized)
    if not runs:
        return None
    tag = "".join(runs)
    if not (HOT_WORD_MIN_WORD_CHARS <= len(tag) <= HOT_WORD_MAX_WORD_CHARS):
        return None
    return tag


def _valid_word(word: str, stopwords: frozenset[str], whitelist: frozenset[str]) -> bool:
    if not word or not (HOT_WORD_MIN_WORD_CHARS <= len(word) <= HOT_WORD_MAX_WORD_CHARS):
        return False
    if word in whitelist:
        return True
    if word in stopwords:
        return False
    if any(ch.isdigit() for ch in word):
        return False
    if word[0] in _STOP_EDGE_CHARS or word[-1] in _STOP_EDGE_CHARS:
        return False
    if all(ch in _STOP_EDGE_CHARS for ch in word):
        return False
    return True


def _valid_token(token: str, stopwords: frozenset[str], whitelist: frozenset[str]) -> bool:
    if len(token) < 2:
        return False
    if token in whitelist:
        return True
    return _valid_word(token, stopwords, whitelist)


def _token_candidates(text: str, source: str, stopwords: frozenset[str], whitelist: frozenset[str]) -> dict[str, set[str]]:
    """对一段已清洗文本切词并产出候选：单 token（≥2 字）与连续 2–4 个有效 token 的短语。"""
    found: dict[str, set[str]] = defaultdict(set)
    jieba = _jieba(whitelist)

    def add(word: str) -> None:
        if _valid_word(word, stopwords, whitelist):
            found[word].add(source)

    for run in _RUN_RE.findall(text):
        if _CJK_RE.match(run):
            tokens: list[str | None] = []
            for raw_token in jieba.lcut(run):
                token = raw_token.strip()
                if not token:
                    continue
                if _valid_token(token, stopwords, whitelist):
                    tokens.append(token)
                    add(token)
                else:
                    tokens.append(None)  # 停用词/单字词作为短语断点
            n = len(tokens)
            for i in range(n):
                if tokens[i] is None:
                    continue
                joined = ""
                count = 0
                for j in range(i, min(n, i + HOT_WORD_MAX_NGRAM_TOKENS)):
                    token = tokens[j]
                    if token is None:
                        break
                    joined += token
                    count += 1
                    if count >= 2 and len(joined) <= HOT_WORD_MAX_CANDIDATE_CHARS:
                        add(joined)
        else:
            add(run)
    return found


def extract_candidates(
    title: Any,
    description: Any,
    hashtags: Iterable[Any] | None,
    *,
    stopwords: frozenset[str],
    whitelist: frozenset[str],
) -> dict[str, set[str]]:
    """单条作品 → {候选词: {来源 title/desc/hashtag}}（同一作品内同一词只保留一个条目）。"""
    result: dict[str, set[str]] = defaultdict(set)

    def merge(found: dict[str, set[str]]) -> None:
        for word, sources in found.items():
            result[word].update(sources)

    def add_hashtag(raw_tag: Any) -> None:
        # 话题完整词直接作为候选（来源 hashtag）；不对话题文本再做切词，避免标签子词以 1 次提及混入榜单
        tag = _clean_hashtag(raw_tag)
        if tag and _valid_word(tag, stopwords, whitelist):
            result[tag].add("hashtag")

    for raw_tag in hashtags or []:
        add_hashtag(raw_tag)

    for raw_text, source in ((title, "title"), (description, "desc")):
        if not raw_text:
            continue
        normalized = normalize_text(raw_text)
        for match in _HASHTAG_RE.findall(normalized):
            add_hashtag(match)
        plain = normalized.replace("#", " ")
        merge(_token_candidates(plain, source, stopwords, whitelist))
    return dict(result)


# --------------------------------------------------------------------------- 周粒度工具


def monday_of(day: date_cls) -> date_cls:
    return day - timedelta(days=day.weekday())


def current_week_start(now: datetime | None = None) -> date_cls:
    return monday_of(ensure_utc(now).astimezone(SHANGHAI).date())


def week_bounds(stat_week: date_cls) -> tuple[datetime, datetime]:
    """周一 00:00（Asia/Shanghai）到下周一 00:00 → UTC [start, end)。"""
    start_local = datetime.combine(stat_week, time(0, 0), tzinfo=SHANGHAI)
    end_local = start_local + timedelta(days=7)
    return start_local.astimezone(timezone.utc), end_local.astimezone(timezone.utc)


def parse_week(raw: Any, *, field: str = "week") -> date_cls | None:
    if raw is None:
        return None
    if isinstance(raw, date_cls) and not isinstance(raw, datetime):
        return monday_of(raw)
    text = str(raw).strip()
    if not text:
        return None
    try:
        if len(text) != 10:
            raise ValueError
        parsed = date_cls.fromisoformat(text)
    except ValueError:
        raise HotWordQueryError(f"{field} 不是合法日期（YYYY-MM-DD）：{raw!r}") from None
    return monday_of(parsed)


def _load_week_works(conn: Any, track_id: str, start_utc: datetime, end_utc: datetime) -> list[tuple[Any, ...]]:
    return conn.execute(
        """
        SELECT w.id::text, w.title, w.description, w.hashtags, w.engagement, w.publish_time
        FROM works w
        JOIN accounts a ON a.id = w.account_id
        WHERE a.track_id = %s AND a.role <> 'dropped'
          AND w.publish_time IS NOT NULL
          AND w.publish_time >= %s AND w.publish_time < %s
        ORDER BY w.id
        """,
        (track_id, start_utc, end_utc),
    ).fetchall()


def _extract_week_stats(
    works: list[tuple[Any, ...]], *, stopwords: frozenset[str], whitelist: frozenset[str]
) -> dict[str, dict[str, Any]]:
    stats: dict[str, dict[str, Any]] = {}
    for work_id, title, description, hashtags, engagement, publish_time in works:
        candidates = extract_candidates(title, description, hashtags or [], stopwords=stopwords, whitelist=whitelist)
        for word, sources in candidates.items():
            entry = stats.get(word)
            if entry is None:
                entry = {"mentions": 0, "sources": set(), "samples": []}
                stats[word] = entry
            entry["mentions"] += 1
            entry["sources"].update(sources)
            entry["samples"].append((int(engagement or 0), publish_time, str(work_id)))
    return stats


def _source_label(sources: set[str]) -> str:
    clean = {s for s in sources if s in ("title", "desc", "hashtag")}
    if len(clean) == 1:
        return next(iter(clean))
    if not clean:
        return "mixed"
    return "mixed"


def compute_hot_words_for_track(
    conn: Any,
    track_id: str,
    stat_week: date_cls | str,
    *,
    stopwords: frozenset[str] | None = None,
    whitelist: frozenset[str] | None = None,
    min_mentions: int = HOT_WORD_MIN_MENTIONS,
    max_words: int = HOT_WORD_MAX_PER_WEEK,
) -> dict[str, Any]:
    """计算并写入某赛道某周的 hot_words（先删后插幂等）。"""
    resolved_week = parse_week(stat_week, field="stat_week")
    if resolved_week is None:
        raise HotWordQueryError("stat_week 不能为空")
    resolved_sw = stopwords if stopwords is not None else load_stopwords(conn)
    resolved_wl = whitelist if whitelist is not None else load_whitelist(conn)

    week_start, week_end = week_bounds(resolved_week)
    prev_start, prev_end = week_bounds(resolved_week - timedelta(days=7))
    works_target = _load_week_works(conn, track_id, week_start, week_end)
    works_prev = _load_week_works(conn, track_id, prev_start, prev_end)
    stats_target = _extract_week_stats(works_target, stopwords=resolved_sw, whitelist=resolved_wl)
    stats_prev = _extract_week_stats(works_prev, stopwords=resolved_sw, whitelist=resolved_wl)

    rows: list[dict[str, Any]] = []
    for word, entry in stats_target.items():
        mentions = int(entry["mentions"])
        is_hashtag = "hashtag" in entry["sources"]
        if mentions < min_mentions and not (is_hashtag and mentions >= 1):
            continue
        prev_mentions = int(stats_prev.get(word, {}).get("mentions", 0))
        if prev_mentions > 0:
            growth: float | None = round((mentions - prev_mentions) / prev_mentions, 4)
            growth = max(-9999.9999, min(9999.9999, growth))
            is_new = False
        else:
            growth = None
            is_new = True
        samples = sorted(entry["samples"], key=lambda item: (-item[0], -(item[1].timestamp() if item[1] else 0.0), item[2]))
        sample_ids = [item[2] for item in samples[:HOT_WORD_SAMPLE_LIMIT]]
        rows.append(
            {
                "word": word,
                "mentions": mentions,
                "prev_mentions": prev_mentions,
                "growth": growth,
                "is_new": is_new,
                "source": _source_label(entry["sources"]),
                "sample_work_ids": sample_ids,
            }
        )
    rows.sort(key=lambda item: (-item["mentions"], item["growth"] is None, -(item["growth"] or 0.0), item["word"]))
    rows = rows[: max(0, int(max_words))]

    with conn.transaction():
        conn.execute("DELETE FROM hot_words WHERE track_id = %s AND stat_week = %s", (track_id, resolved_week))
        if rows:
            with conn.cursor() as cur:
                cur.executemany(
                    """
                    INSERT INTO hot_words
                        (track_id, platform, word, stat_week, mentions, prev_mentions, growth, is_new, source, sample_work_ids)
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s::uuid[])
                    """,
                    [
                        (
                            track_id,
                            PLATFORM,
                            row["word"],
                            resolved_week,
                            row["mentions"],
                            row["prev_mentions"],
                            row["growth"],
                            row["is_new"],
                            row["source"],
                            row["sample_work_ids"],
                        )
                        for row in rows
                    ],
                )

    return {
        "track_id": track_id,
        "stat_week": resolved_week.isoformat(),
        "week_start": week_start.isoformat(),
        "week_end": week_end.isoformat(),
        "words": len(rows),
        "works_target": len(works_target),
        "works_prev": len(works_prev),
        "candidates": len(stats_target),
        "min_mentions": min_mentions,
    }


def run_hot_words_week(conn: Any, job: JobRow, *, now: datetime | None = None) -> HandlerResult:
    """hot_words_compute 任务：计算指定周（缺省为上一完整周）全部赛道或单个赛道的热词。"""
    current = ensure_utc(now)
    payload = job.payload if isinstance(job.payload, dict) else {}
    raw_week = payload.get("stat_week")
    if raw_week:
        try:
            stat_week = parse_week(raw_week, field="stat_week")
        except HotWordQueryError as exc:
            raise PermanentJobError(str(exc)) from None
    else:
        stat_week = current_week_start(current) - timedelta(days=7)
    if stat_week is None:  # pragma: no cover
        raise PermanentJobError("hot_words_compute job has empty stat_week")
    if stat_week > current_week_start(current):
        raise PermanentJobError(f"hot_words_compute stat_week is in the future: {stat_week.isoformat()}")

    track_filter = payload.get("track_id")
    if track_filter:
        rows = conn.execute("SELECT id::text FROM tracks WHERE id::text = %s", (str(track_filter),)).fetchall()
        if not rows:
            raise PermanentJobError(f"track not found: {track_filter}")
        track_ids = [str(rows[0][0])]
    else:
        track_ids = [str(row[0]) for row in conn.execute("SELECT id::text FROM tracks ORDER BY created_at ASC, id ASC").fetchall()]

    summaries: list[dict[str, Any]] = []
    total_words = 0
    for track_id in track_ids:
        summary = compute_hot_words_for_track(conn, track_id, stat_week)
        total_words += int(summary["words"])
        summaries.append(
            {
                "track_id": summary["track_id"],
                "words": summary["words"],
                "works_target": summary["works_target"],
                "works_prev": summary["works_prev"],
            }
        )
    info = {"stat_week": stat_week.isoformat(), "tracks": len(track_ids), "words": total_words, "per_track": summaries}
    logger.info("hot_words.computed", extra={"event": "hot_words_computed", **{k: v for k, v in info.items() if k != "per_track"}})
    return HandlerResult(items_count=total_words, request_info={"hot_words": info})


# --------------------------------------------------------------------------- 查询


def _shape_work_row(row: tuple[Any, ...]) -> dict[str, Any]:
    return {
        "id": str(row[0]),
        "title": row[1],
        "cover_url": row[2],
        "publish_time": row[3],
        "digg": int(row[4] or 0),
        "engagement": int(row[5]) if row[5] is not None else None,
        "viral_index": float(row[6]) if row[6] is not None else None,
        "is_viral": bool(row[7]),
        "author_nickname": row[8],
    }


def get_hot_words(
    conn: Any,
    *,
    track: str | None = None,
    week: str | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    """查询某赛道某周热词（缺省赛道 = 最早创建的赛道；缺省周 = 该赛道最近有数据的周，无数据则为本周）。"""
    current = ensure_utc(now)
    track_rows = conn.execute("SELECT id::text, name FROM tracks ORDER BY created_at ASC, id ASC").fetchall()
    tracks = [{"id": str(row[0]), "name": row[1]} for row in track_rows]

    selected: dict[str, Any] | None = None
    if track is not None and str(track).strip():
        try:
            import uuid as _uuid

            normalized = str(_uuid.UUID(str(track).strip()))
        except (ValueError, AttributeError, TypeError):
            raise HotWordQueryError(f"track 不是合法的 UUID：{track!r}") from None
        selected = next((item for item in tracks if item["id"] == normalized), None)
        if selected is None:
            raise HotWordTrackNotFound(f"track not found: {track}")
    elif tracks:
        selected = tracks[0]

    week_param = parse_week(week, field="week") if week is not None and str(week).strip() else None

    if selected is None:
        result_week = week_param or current_week_start(current)
        return {
            "track_id": None,
            "track_name": None,
            "stat_week": result_week.isoformat(),
            "week_start": result_week.isoformat(),
            "week_end": (result_week + timedelta(days=6)).isoformat(),
            "tracks": [],
            "available_weeks": [],
            "generated_at": current.isoformat(),
            "total": 0,
            "items": [],
        }

    track_id = selected["id"]
    week_rows = conn.execute(
        "SELECT DISTINCT stat_week FROM hot_words WHERE track_id = %s ORDER BY stat_week DESC LIMIT 12",
        (track_id,),
    ).fetchall()
    available_weeks = [row[0].isoformat() for row in week_rows]
    if week_param is not None:
        stat_week = week_param
    elif week_rows:
        stat_week = week_rows[0][0]
    else:
        stat_week = current_week_start(current)

    rows = conn.execute(
        """
        SELECT word, mentions, prev_mentions, growth, is_new, source, sample_work_ids
        FROM hot_words
        WHERE track_id = %s AND stat_week = %s
        ORDER BY mentions DESC, growth DESC NULLS LAST, word ASC
        LIMIT %s
        """,
        (track_id, stat_week, HOT_WORD_MAX_PER_WEEK),
    ).fetchall()

    # T4-F4：热词命中按「当前赛道关键词 + 全部订阅词」在查询时匹配（改/加词后即时生效）
    matcher = keyword_service.load_matcher(conn, track_id=track_id)
    items: list[dict[str, Any]] = []
    all_sample_ids: set[str] = set()
    for index, row in enumerate(rows, start=1):
        sample_ids = [str(x) for x in (row[6] or [])]
        all_sample_ids.update(sample_ids)
        items.append(
            {
                "rank": index,
                "word": row[0],
                "mentions": int(row[1] or 0),
                "prev_mentions": int(row[2] or 0),
                "growth": float(row[3]) if row[3] is not None else None,
                "is_new": bool(row[4]),
                "source": row[5],
                "matched_keyword": matcher.match_topic(row[0]) if matcher else None,
                "sample_work_ids": sample_ids,
            }
        )
    works_by_id: dict[str, dict[str, Any]] = {}
    if all_sample_ids:
        work_rows = conn.execute(
            """
            SELECT w.id::text, w.title, w.cover_url, w.publish_time, w.digg, w.engagement, w.viral_index, w.is_viral, a.nickname
            FROM works w JOIN accounts a ON a.id = w.account_id
            WHERE w.id = ANY(%s::uuid[])
            """,
            (sorted(all_sample_ids),),
        ).fetchall()
        works_by_id = {str(row[0]): _shape_work_row(row) for row in work_rows}
    for item in items:
        item["sample_works"] = [works_by_id[wid] for wid in item["sample_work_ids"] if wid in works_by_id]

    return {
        "track_id": track_id,
        "track_name": selected["name"],
        "stat_week": stat_week.isoformat(),
        "week_start": stat_week.isoformat(),
        "week_end": (stat_week + timedelta(days=6)).isoformat(),
        "tracks": tracks,
        "available_weeks": available_weeks,
        "generated_at": current.isoformat(),
        "total": len(items),
        "items": items,
    }


def hot_word_source_url(word: str) -> str:
    """热词灵感卡的来源回链（站内热词页 + 高亮该词）。"""
    return f"/trends?tab=words&word={quote(word)}"


__all__ = [
    "HOT_WORD_MIN_MENTIONS",
    "HOT_WORD_MAX_PER_WEEK",
    "HOT_WORD_SAMPLE_LIMIT",
    "HotWordQueryError",
    "HotWordTrackNotFound",
    "load_stopwords",
    "load_whitelist",
    "normalize_text",
    "extract_candidates",
    "monday_of",
    "current_week_start",
    "week_bounds",
    "parse_week",
    "compute_hot_words_for_track",
    "run_hot_words_week",
    "get_hot_words",
    "hot_word_source_url",
]
