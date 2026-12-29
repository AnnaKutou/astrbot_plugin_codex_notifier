"""公开字段解析与纯文本模板。上游消息始终作为数据，不能生成 QQ 控制段。"""

import re
from datetime import datetime, timedelta, timezone
from urllib.parse import urlparse

TZ = timezone(timedelta(hours=8))
SOURCE = "📊 数据来源：https://codex-reset.com/"
NAMES = {
    "01": "全局额度重置",
    "02": "官方重置预告",
    "03": "Banked Reset 发放",
    "04": "额度提升及补偿",
    "05": "重置暗示",
    "06": "每日重置预测",
    "08": "服务故障与恢复",
}
CODES = set(NAMES)
TEMPLATES = {
    "01": "🎉 Codex 全局额度已重置\n\n{mentions}\n\n🕐 重置时间：{reset_time}\n⏳ 距上次重置：{reset_interval}\n\n本次全局额度重置已确认，请检查个人额度。",
    "02": "📢 Codex 官方重置预告\n{mentions}\n\n💬 {translated_text}\n🕐 预计最晚：{deadline}\n📌 当前状态：等待重置\n\n🔗 原文：{tweet_url}",
    "03": "🎁 Codex 存储式重置动态\n{mentions}\n\n📌 发放状态：{banked_state}\n{summary}\n请在个人用量页面确认可用情况。\n🔗 原文：{tweet_url}",
    "04": "🚀 Codex 额度调整与补偿\n{mentions}\n\n{summary}\n🔗 原文：{tweet_url}",
    "05": "👀 Codex 重置暗示\n{mentions}\n\n💬 {translated_text}\n目前尚未确认重置，请等待后续消息。\n🔗 原文：{tweet_url}",
    "06": "📊 Codex 每日重置预测\n📅 {date}\n{mentions}\n\n未来24小时\n{progress_24h} {probability_24h}%\n\n未来48小时\n{progress_48h} {probability_48h}%\n\n⏳ 距上次重置：{elapsed}\n📈 近期平均间隔：{average_interval}\n🎯 预测置信度：{confidence}\n\n预测仅供参考，以实际重置为准。",
    "08": "🔴 Codex 服务异常\n{mentions}\n\n{incident_title}\n当前状态：{service_status}\n影响范围：{affected_services}\n更新时间：{event_time}",
    "08r": "🟢 Codex 服务恢复\n{mentions}\n\n{incident_title}\n恢复范围：{affected_services}\n更新时间：{event_time}",
}
FIELDS = {
    k: sorted(
        set(re.findall(r"\{(\w+)\}", v))
        | {"date", "time", "mentions", "event_time"}
        | (
            {"summary", "translated_text", "original_text", "tweet_url"}
            if k in ("02", "03", "04", "05")
            else set()
        )
        | ({"service_status"} if k == "08r" else set())
    )
    for k, v in TEMPLATES.items()
}
EXAMPLE = {
    "mentions": "@小明 @小红",
    "date": "2026-12-29",
    "time": "08:00",
    "reset_time": "12-29 07:32",
    "reset_interval": "23小时30分钟",
    "deadline": "12-30 16:00",
    "translated_text": "明天将再次重置。",
    "original_text": "Another reset tomorrow.",
    "tweet_url": "https://x.com/thsottiaux",
    "summary": "额度调整已公布，请查看个人账户。",
    "banked_state": "已可用",
    "probability_24h": "60",
    "probability_48h": "80",
    "progress_24h": "▰▰▰▰▰▰▱▱▱▱",
    "progress_48h": "▰▰▰▰▰▰▰▰▱▱",
    "elapsed": "2天8小时",
    "average_interval": "3.4天",
    "confidence": "中等",
    "incident_title": "Codex 请求延迟",
    "service_status": "部分服务异常",
    "affected_services": "Codex Cloud",
    "event_time": "12-29 08:00",
}
MARK = "\x1f"
PAT = re.compile(r"\{([a-z0-9_]+)\}")


def validate(k, t):
    if (
        k not in TEMPLATES
        or not isinstance(t, str)
        or not 1 <= len(t.strip()) <= 1600
        or MARK in t
        or "[cq:" in t.lower()
    ):
        raise ValueError("请选择有效模板，正文限 1–1600 字，不支持 CQ 码。")
    rest = PAT.sub("", t)
    if (
        "{" in rest
        or "}" in rest
        or set(PAT.findall(t)) - set(FIELDS[k])
        or t.count("{mentions}") > 1
        or not t.replace("{mentions}", "").strip()
    ):
        raise ValueError("变量无效、括号不匹配、重复 @ 或正文为空。")
    return t.strip()


def clean(v):
    return str(v or "").replace(MARK, "").replace("[CQ:", "［CQ:").strip()[:620]


def render(t, d, mention=False):
    # 用内部标记分隔文本与真实 At 段，禁止递归替换外部内容。
    d = {**d, "mentions": MARK if mention else ""}
    if mention and "{mentions}" not in t:
        lines = t.splitlines()
        lines.insert(1, "{mentions}")
        t = "\n".join(lines)
    out = []
    for line in t.splitlines():
        if any(d.get(k) in (None, "") for k in PAT.findall(line) if k != "mentions"):
            continue
        out.append(PAT.sub(lambda m: str(d[m[1]]), line))
    text = re.sub(r"\n{3,}", "\n\n", "\n".join(out)).strip(" \n\r\t")
    if mention and MARK not in text:
        text += "\n" + MARK
    return (text or "Codex 通知") + "\n\n" + SOURCE


def ts(v):
    if not isinstance(v, str):
        return 0
    try:
        x = datetime.fromisoformat(v)
        return int(x.timestamp()) if x.tzinfo else 0
    except (ValueError, OSError, OverflowError):
        return 0


def fmt(t, pattern="%m-%d %H:%M"):
    return datetime.fromtimestamp(t, TZ).strftime(pattern) if t else ""


def duration(seconds):
    if seconds <= 0:
        return ""
    h, m = divmod(int(seconds) // 60, 60)
    return (
        (f"{h // 24}天" if h >= 24 else "")
        + (f"{h % 24}小时" if h % 24 else "")
        + (f"{m}分钟" if m or not h else "")
    )


def daily(data, now):
    p = data["probabilities"]
    d = {
        "confidence": {"high": "高", "medium": "中等", "low": "低"}.get(
            data.get("confidence"), "未知"
        )
    }
    for n in ("24h", "48h"):
        v = p["rounded_" + n]
        count = (v + 5) // 10
        d["probability_" + n] = str(v)
        d["progress_" + n] = "▰" * count + "▱" * (10 - count)
    last = ts(data.get("last_reset_at"))
    d["elapsed"] = duration(now - last) if last else ""
    avg = (data.get("wait_comparison") or {}).get("mean_days")
    if isinstance(avg, (int, float)) and avg > 0:
        d["average_interval"] = f"{avg:.1f}天"
    return d


def post(row):
    raw = clean(row.get("summary") or row.get("text") or row.get("title"))
    zh = clean(row.get("localized_summary") or row.get("localized_text"))
    url = clean(row.get("url"))
    if not url.startswith("https://") or urlparse(url).hostname not in (
        "x.com",
        "twitter.com",
        "www.x.com",
    ):
        url = ""
    return {
        "original_text": raw,
        "translated_text": zh or raw,
        "summary": zh or raw,
        "tweet_url": url,
    }


def reset_times(data):
    return sorted(
        {
            ts(x.get("confirmed_at") or x.get("announced_at"))
            for x in data.get("events", [])
            if x.get("group") == "reset"
            and (
                x.get("confirmed") is True
                or (x.get("confirmed") is None and x.get("confirmed_at"))
            )
        }
        - {0},
        reverse=True,
    )


def service(data):
    inc = data.get("active_incident") or {}
    affected = sorted(
        str(s.get("label") or s.get("id"))
        for s in data.get("surfaces", [])
        if s.get("status")
        not in ("operational", "normal", "ok", "available", "healthy")
    )
    return {
        "incident_title": clean(inc.get("title") or inc.get("name")),
        "service_status": clean(data.get("description") or data.get("indicator")),
        "affected_services": clean("、".join(affected)) or "Codex",
    }


def verify(src, data, now):
    if not isinstance(data, dict) or data.get("stale"):
        raise ValueError("数据源标记为陈旧或格式错误")
    stamp = ts(
        data.get(
            {"forecast": "updated_at", "feed": "fetched_at", "status": "checked_at"}[
                src
            ]
        )
    )
    if not stamp or stamp > now + 120:
        raise ValueError("上游更新时间异常")
    if src == "forecast":
        if not all(
            type(data.get("probabilities", {}).get("rounded_" + n)) is int
            and 0 <= data["probabilities"]["rounded_" + n] <= 100
            for n in ("24h", "48h")
        ):
            raise ValueError("预测字段异常")
        if "last_reset_at" not in data or (
            data["last_reset_at"] is not None
            and not 0 < ts(data["last_reset_at"]) <= now + 120
        ):
            raise ValueError("重置时间异常")
    if src == "feed" and not all(
        isinstance(data.get(k), list) and all(isinstance(x, dict) for x in data[k])
        for k in ("events", "tweets", "banked_observations")
    ):
        raise ValueError("事件结构异常")
    if src == "status" and (
        type(data.get("degraded")) is not bool
        or not isinstance(data.get("surfaces"), list)
        or not data.get("indicator")
    ):
        raise ValueError("状态结构异常")
    return stamp


def discover(src, data, old, now):
    """每类事件只有一个权威入口，避免多接口同一事件重复发。返回新检查点及增量。"""
    out = []
    state = dict(old)

    def emit(k, key, at, fields):
        if key and 0 < at <= now + 120:
            out.append({"kind": k, "id": f"{k}:{key}", "at": at, "fields": fields})

    if src == "forecast":
        last = ts(data.get("last_reset_at"))
        prev = old.get("last", 0)
        if last < prev:
            raise ValueError("重置时间回退")
        if last > prev:
            state["last"] = last
            state.pop("stage", None)
            state.pop("until", None)
            emit(
                "01",
                last,
                last,
                {
                    "reset_time": fmt(last),
                    "reset_interval": duration(last - prev) if prev else "",
                },
            )
        a = data.get("latest_alert") or {}
        signal = data.get("official_signal") or {}
        if a.get("kind") == "watch" and a.get("state") == "active":
            signal = {**signal, **a}
        window = signal.get("window") or {}
        end = ts(window.get("end_at"))
        at = ts(signal.get("source_at") or signal.get("at"))
        if state.get("until") and state["until"] <= now:
            state.pop("stage", None)
            state.pop("until", None)
        if (
            signal
            and signal.get("state") not in ("confirmed", "expired", "cancelled")
            and last < at <= now + 120
            and state.get("stage") != "02"
            and (not end or end > now)
            and not signal.get("pending")
            and not signal.get("corrected")
        ):
            state.update(stage="02", until=end)
            emit(
                "02",
                signal.get("tweet_id") or signal.get("id") or at,
                at,
                {**post(signal), "deadline": fmt(end)},
            )
            out[-1]["expires"] = end
        ctx = data.get("context") or {}
        hint = ctx.get("primary_post") or data.get("tease_signal") or {}
        if (
            not signal
            and not state.get("stage")
            and ctx.get("state") == "TEASE"
            and isinstance(hint, dict)
        ):
            at = ts(hint.get("at") or hint.get("source_at"))
            if last < at <= now + 120 and post(hint)["original_text"]:
                state["stage"] = "05"
                emit("05", hint.get("id") or hint.get("tweet_id") or at, at, post(hint))
    elif src == "feed":
        stages = {"announced": "已公告", "arriving": "发放中", "available": "已可用"}
        ranks = dict(old.get("ranks", {}))
        rows = [*data["events"], *data["banked_observations"]]
        for row in sorted(
            rows, key=lambda r: ts(r.get("announced_at") or r.get("at")), reverse=True
        ):
            at = ts(row.get("announced_at") or row.get("at"))
            key = str(row.get("id") or "")
            if not key or not at or at > now + 120:
                continue
            stage = row.get("banked_state")
            if row.get("group") == "credits" or row.get("kind") == "banked":
                if stage not in stages:
                    continue
                grant = str(row.get("grant_id") or row.get("banked_grant_id") or key)
                rank = list(stages).index(stage) + 1
                if rank <= ranks.get(grant, 0):
                    continue
                ranks[grant] = rank
                emit(
                    "03",
                    grant + ":" + stage,
                    at,
                    {**post(row), "banked_state": stages[stage]},
                )
            elif row.get("group") in ("boost", "unlock") or row.get("type") in (
                "compensation",
                "limit_increase",
            ):
                emit("04", key, at, post(row))
        state["ranks"] = ranks
    else:
        d = service(data)
        inc = data.get("active_incident") or {}
        sig = [
            inc.get("id"),
            data["indicator"],
            inc.get("status"),
            sorted((str(x.get("id")), str(x.get("status"))) for x in data["surfaces"]),
        ]
        sig[-1] = [list(x) for x in sig[-1]]
        bad = data["degraded"]
        at = ts(data["checked_at"])
        if bad and (not old.get("bad") or sig != old.get("sig")):
            emit("08", at, at, d)
        if not bad and old.get("bad"):
            emit("08r", at, at, {**old["detail"], "service_status": "运行正常"})
        state.update(bad=bad, sig=sig, detail=d)
    return state, sorted(out, key=lambda x: x["at"])
