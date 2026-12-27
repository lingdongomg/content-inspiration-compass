#!/usr/bin/env python3
"""TrackLens W1 · 采集器能力探测脚本（只读、仅公开数据、仅本机自用）

用途
  1) --discover：读取采集器的 OpenAPI（/openapi.json）列出可用端点，帮助填写能力映射；
  2) 探测：对给定账号依次验证 profile / works / work_detail / comments / hot_board 五项能力，
     输出每项的可达性、耗时、取到的条目数，并写出 JSON 报告，作为 W1 选型依据。

依赖
  仅 Python 3.9+ 标准库（urllib / json）。不读写 Cookie，不打印 API Key。

用法
  # 1) 发现端点（默认从 http://127.0.0.1:8000 读取 /openapi.json）
  python probe_collector.py --discover --grep douyin

  # 2) 探测 3 个账号（sec_uid 用逗号分隔；亦可用 --accounts-file accounts.txt，每行一个）
  export COLLECTOR_BASE_URL=http://127.0.0.1:8000
  export COLLECTOR_API_KEY=dtk_xxxxxxxx
  python probe_collector.py --config collector_endpoints.json \
      --accounts "MS4wLjABAAAA...1,MS4wLjABAAAA...2,MS4wLjABAAAA...3" \
      --out w1_probe_report.json

注意
  - 采集器接口默认可能是异步（返回 202 + task_id）；本脚本会附带配置里的 sync_wait_param（如 wait=1）
    以请求同步返回。若仍返回 202，报告会标记 http=202，请按 /docs 调整该参数或改轮询模式。
  - 请先低速、少量（1–3 个账号）验证；默认请求间 sleep 2–5 秒，勿并发压测。
"""

from __future__ import annotations

import argparse
import json
import os
import random
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

TIMEOUT_SEC = 30
PLACEHOLDERS = ("{sec_uid}", "{work_id}", "{cursor}")


def now_iso() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def load_json(path: Path) -> dict:
    with path.open("r", encoding="utf-8") as f:
        return json.load(f)


def http_json(url: str, headers: dict, timeout: int = TIMEOUT_SEC):
    """返回 (status, parsed_json_or_text, elapsed_ms, error_text)。"""
    req = urllib.request.Request(url, headers=headers, method="GET")
    t0 = time.perf_counter()
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
            status = resp.status
    except urllib.error.HTTPError as e:
        raw = e.read().decode("utf-8", errors="replace") if hasattr(e, "read") else ""
        return e.code, safe_json(raw), int((time.perf_counter() - t0) * 1000), f"HTTPError: {e.code}"
    except Exception as e:  # noqa: BLE001 - 探测脚本需要把网络错误原样报告
        return None, None, int((time.perf_counter() - t0) * 1000), f"{type(e).__name__}: {e}"
    ms = int((time.perf_counter() - t0) * 1000)
    return status, safe_json(raw), ms, None


def safe_json(text: str):
    try:
        return json.loads(text)
    except Exception:  # noqa: BLE001
        return text


def get_path(obj, dotted: str):
    """按点号路径取值；路径为空返回原对象。取不到返回 None。"""
    if not dotted:
        return obj
    cur = obj
    for part in dotted.split("."):
        if isinstance(cur, dict):
            cur = cur.get(part)
        elif isinstance(cur, list) and part.isdigit():
            idx = int(part)
            cur = cur[idx] if 0 <= idx < len(cur) else None
        else:
            return None
        if cur is None:
            return None
    return cur


def render_url(base_url: str, cap: dict, ctx: dict, wait_param: str) -> str:
    path = (cap.get("path") or "").strip()
    params: dict = {}
    for k, v in (cap.get("params") or {}).items():
        if not isinstance(v, str):
            params[k] = str(v)
            continue
        if v in PLACEHOLDERS:
            # 未提供的占位符（例如首轮没有 cursor）直接跳过
            val = ctx.get(v.strip("{}"))
            if val in (None, ""):
                continue
            params[k] = str(val)
        else:
            params[k] = v
    if wait_param:
        wk, _, wv = wait_param.partition("=")
        params.setdefault(wk, wv or "1")
    query = urllib.parse.urlencode({k: v for k, v in params.items() if v != ""})
    url = base_url.rstrip("/") + "/" + path.lstrip("/")
    return url + ("?" + query if query else "")


def extract_list(body, cap: dict):
    """从响应里取出条目列表与下一游标。拿不到返回 (None, None)。"""
    node = get_path(body, cap.get("list_path") or "")
    items = node if isinstance(node, list) else None
    next_cursor = None
    cf = cap.get("cursor_field")
    if cf:
        cursor_source = node[0] if isinstance(node, list) and node and isinstance(node[0], dict) and cf in node[0] else body
        if isinstance(cursor_source, dict):
            next_cursor = cursor_source.get(cf)
        if next_cursor is None and isinstance(body, dict):
            next_cursor = body.get(cf)
    return items, next_cursor


def first_id(items, id_field: str | None):
    if not id_field or not items:
        return None
    for it in items:
        if isinstance(it, dict) and it.get(id_field) not in (None, ""):
            return it.get(id_field)
    return None


def call(base: str, cfg: dict, headers: dict, cap_name: str, ctx: dict, wait_param: str):
    cap = (cfg.get("capabilities") or {}).get(cap_name) or {}
    if not (cap.get("path") or "").strip():
        return {"ok": False, "status": None, "ms": 0, "count": 0, "error": "capability path 未配置（请先 --discover 后填写）"}
    url = render_url(base, cap, ctx, wait_param)
    status, body, ms, err = http_json(url, headers)
    if err:
        return {"ok": False, "status": status, "ms": ms, "count": 0, "error": err}
    if status == 202:
        return {"ok": False, "status": status, "ms": ms, "count": 0,
                "error": "202 异步返回：检查 sync_wait_param 配置或改用轮询 task_id"}
    if status != 200:
        error_obj = body.get("error") if isinstance(body, dict) else None
        if isinstance(error_obj, dict):
            detail = f"{error_obj.get('code')}: {error_obj.get('message')}"
        else:
            detail = body.get("detail") if isinstance(body, dict) else None
        return {"ok": False, "status": status, "ms": ms, "count": 0,
                "error": f"HTTP {status}: {detail or str(body)[:200]}"}
    items, next_cursor = extract_list(body, cap)
    list_detected = isinstance(items, list)
    count = len(items) if list_detected else (1 if body is not None else 0)
    return {
        "ok": True, "status": status, "ms": ms, "count": count, "list_detected": list_detected,
        "next_cursor": next_cursor, "items": items if list_detected else None,
        "body": None if list_detected else body, "error": None,
    }


def discover(base: str, headers: dict, grep: str | None) -> int:
    url = base.rstrip("/") + "/openapi.json"
    status, body, ms, err = http_json(url, headers)
    if err or status != 200 or not isinstance(body, dict):
        print(f"[discover] 读取 {url} 失败：status={status} err={err}（可尝试改用 /docs 手工查看）")
        return 1
    print(f"[discover] {url} ok, {ms} ms, paths={len(body.get('paths') or {})}")
    for path, methods in sorted((body.get("paths") or {}).items()):
        if grep and grep.lower() not in path.lower():
            continue
        verbs = ",".join(k.upper() for k in (methods or {}).keys() if k in ("get", "post"))
        if not verbs:
            continue
        params = []
        for m in (methods or {}).values():
            for p in (m.get("parameters") or []):
                if isinstance(p, dict) and p.get("name"):
                    params.append(p["name"])
        uniq = sorted(set(params))
        print(f"  {verbs:8s} {path}  params={','.join(uniq[:8])}")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description="TrackLens W1 采集器能力探测（只读）")
    ap.add_argument("--base-url", default=os.environ.get("COLLECTOR_BASE_URL", "http://127.0.0.1:8000"))
    ap.add_argument("--config", default="collector_endpoints.json", help="能力映射 JSON（由 example 复制后填写）")
    ap.add_argument("--discover", action="store_true", help="读取 /openapi.json 列出端点")
    ap.add_argument("--grep", default=None, help="--discover 时过滤路径关键字")
    ap.add_argument("--accounts", default="", help="sec_uid 列表，逗号分隔")
    ap.add_argument("--accounts-file", default=None, help="每行一个 sec_uid 的文本文件")
    ap.add_argument("--out", default="w1_probe_report.json")
    ap.add_argument("--sleep-max", type=float, default=5.0, help="请求之间的最大随机间隔秒数（默认 5）")
    ap.add_argument("--sleep-min", type=float, default=2.0, help="请求之间的最小随机间隔秒数（默认 2；真实登录态建议调大）")
    args = ap.parse_args()

    cfg = load_json(Path(args.config)) if Path(args.config).exists() else {}
    auth = cfg.get("auth") or {}
    headers = {"Accept": "application/json", "User-Agent": "TrackLens-W1-Probe/0.1 (local, read-only)"}
    key_env = auth.get("api_key_env") or "COLLECTOR_API_KEY"
    api_key = os.environ.get(key_env, "")
    if api_key and auth.get("header"):
        headers[auth["header"]] = f"{auth.get('prefix', '')}{api_key}"

    if args.discover:
        return discover(args.base_url, headers, args.grep)

    accounts = [a.strip() for a in args.accounts.split(",") if a.strip()]
    if args.accounts_file:
        accounts += [ln.strip() for ln in Path(args.accounts_file).read_text(encoding="utf-8").splitlines()
                     if ln.strip() and not ln.startswith("#")]
    if not accounts:
        print("没有待探测账号：请传 --accounts 或 --accounts-file", file=sys.stderr)
        return 2
    if not cfg.get("capabilities"):
        print(f"未找到有效配置 {args.config}：请先复制 collector_endpoints.example.json 并填写路径", file=sys.stderr)
        return 2

    wait_param = cfg.get("sync_wait_param", "wait=1")
    report = {"generated_at": now_iso(), "base_url": args.base_url, "accounts": [], "summary": {}}
    tally = {}

    def note(cap_name: str, ok: bool):
        t = tally.setdefault(cap_name, {"ok": 0, "fail": 0})
        t["ok" if ok else "fail"] += 1

    for idx, sec_uid in enumerate(accounts):
        entry = {"sec_uid": sec_uid, "capabilities": {}}
        ctx = {"sec_uid": sec_uid}

        r = call(args.base_url, cfg, headers, "profile", ctx, wait_param)
        profile_ok = r["ok"] and r["count"] >= 1
        body = r.pop("items", None) or r.pop("body", None)
        # 尽量判断关键字段是否齐全（字段名因采集器而异，故只做宽松统计）
        fields_hint = []
        if isinstance(body, dict):
            blob = json.dumps(body, ensure_ascii=False)
            for kw in ("nickname", "follower", "total_favorited", "aweme_count", "sec_uid", "unique_id", "signature"):
                if kw in blob:
                    fields_hint.append(kw)
        entry["capabilities"]["profile"] = {**r, "ok": profile_ok, "field_hints": fields_hint}
        note("profile", profile_ok)

        time.sleep(random.uniform(args.sleep_min, max(args.sleep_min + 0.5, args.sleep_max)))

        r = call(args.base_url, cfg, headers, "works", ctx, wait_param)
        works_ok = r["ok"] and bool(r.get("list_detected")) and (r["count"] or 0) >= 1
        items = r.pop("items", None) or []
        r.pop("body", None)
        work_id = first_id(items, ((cfg["capabilities"].get("works") or {}).get("id_field")))
        entry["capabilities"]["works"] = {**r, "ok": works_ok, "first_work_id": work_id}
        note("works", works_ok)

        time.sleep(random.uniform(args.sleep_min, max(args.sleep_min + 0.5, args.sleep_max)))

        if work_id:
            r = call(args.base_url, cfg, headers, "work_detail", {**ctx, "work_id": work_id}, wait_param)
            detail_ok = r["ok"] and r["count"] >= 1
            r.pop("items", None); r.pop("body", None)
            entry["capabilities"]["work_detail"] = {**r, "ok": detail_ok, "work_id": work_id}
            note("work_detail", detail_ok)
            time.sleep(random.uniform(args.sleep_min, max(args.sleep_min + 0.5, args.sleep_max)))

            r = call(args.base_url, cfg, headers, "comments", {**ctx, "work_id": work_id}, wait_param)
            comments_ok = r["ok"] and bool(r.get("list_detected")) and (r["count"] or 0) >= 1
            citems = r.pop("items", None) or []
            reply_like = 0
            for c in citems[:60]:
                if isinstance(c, dict) and (c.get("reply_id") or c.get("reply_comment") or c.get("reply_to_reply_id")):
                    reply_like += 1
            r.pop("body", None)
            entry["capabilities"]["comments"] = {**r, "ok": comments_ok, "work_id": work_id,
                                                 "reply_like_in_first_page": reply_like}
            note("comments", comments_ok)
        else:
            entry["capabilities"]["work_detail"] = {"ok": False, "error": "跳过：works 未返回可用 work_id", "count": 0, "status": None, "ms": 0}
            entry["capabilities"]["comments"] = {"ok": False, "error": "跳过：works 未返回可用 work_id", "count": 0, "status": None, "ms": 0}
            note("work_detail", False); note("comments", False)

        report["accounts"].append(entry)
        if idx < len(accounts) - 1:
            time.sleep(random.uniform(args.sleep_min, max(args.sleep_min + 0.5, args.sleep_max)))

    # 热榜：全局能力，只探一次
    r = call(args.base_url, cfg, headers, "hot_board", {}, wait_param)
    hot_ok = r["ok"] and bool(r.get("list_detected")) and (r["count"] or 0) >= 1
    r.pop("items", None); r.pop("body", None)
    report["hot_board"] = {**r, "ok": hot_ok}
    note("hot_board", hot_ok)

    report["summary"] = tally
    Path(args.out).write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")

    print(f"\n探测完成（{len(accounts)} 个账号），报告：{Path(args.out).resolve()}")
    print(f"{'capability':<14}{'ok':>4}{'fail':>6}")
    for k, v in tally.items():
        print(f"{k:<14}{v['ok']:>4}{v['fail']:>6}")
    for e in report["accounts"]:
        for k, v in e["capabilities"].items():
            flag = "OK " if v.get("ok") else "ERR"
            print(f"  [{flag}] {e['sec_uid'][:18]:<18} {k:<12} count={v.get('count')} status={v.get('status')} {v.get('ms')}ms {v.get('error') or ''}")
    hb = report["hot_board"]
    print(f"  [{'OK ' if hb['ok'] else 'ERR'}] hot_board        count={hb.get('count')} status={hb.get('status')} {hb.get('ms')}ms {hb.get('error') or ''}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
