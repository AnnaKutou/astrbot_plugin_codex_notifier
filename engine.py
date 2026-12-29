"""单一限频器、可恢复事件队列和独立投递任务。"""

import asyncio
import json
import re
from datetime import datetime
from email.utils import parsedate_to_datetime
from time import time

import aiohttp
from aiocqhttp.exceptions import ActionFailed, ApiNotAvailable, NetworkError

from .content import (
    MARK,
    NAMES,
    SOURCE,
    TZ,
    clean,
    daily,
    discover,
    fmt,
    post,
    render,
    reset_times,
    service,
    ts,
    verify,
)
from .state import SOURCES


def retry_at(header, now):
    try:
        return now + max(60, int(header))
    except (TypeError, ValueError):
        try:
            return max(now + 60, parsedate_to_datetime(header).timestamp())
        except (TypeError, ValueError, OverflowError):
            return now + 60


class Engine:
    def __init__(self, store, send, alert, translate):
        self.s = store
        self.c = store.c
        self.net = self.c["network"]
        self.send, self.alert, self.translate = send, alert, translate
        self.http = None
        self.busy = None
        self.wanted = {}
        self.prepare_daily = False
        self.cool = {}
        self.start = time()
        self.next_allowed = store.read("gate", 0)
        self.meta = store.read("metrics", {})
        self.cache = {k: store.read("cache:" + k, {}) for k in SOURCES}
        self.due = {}
        self.step = self.net["cycle"]
        self.previous = ()
        self.pruned = 0
        self.translation = {}
        self.contact = self.c["basic"]["contact"].strip()
        self.ready = (
            bool(
                re.fullmatch(
                    r"(?:https?://[^\s()]+|[^\s()@]+@[^\s()@]+\.[^\s()@]+)",
                    self.contact,
                )
            )
            and self.contact.isascii()
        )
        self.closed = False
        self.finished = asyncio.Event()

    def enqueue(self, event, now, back=False):
        """在同一事务内持久化已见标识和所有符合条件的目标。"""
        db = self.s.db
        if not db.execute(
            "INSERT OR IGNORE INTO seen VALUES(?,?)", (event["id"], now)
        ).rowcount:
            return False
        k = event["kind"][:2]
        for r in self.s.rooms.values():
            if r["since"].get(k, float("inf")) > event["at"]:
                continue
            batch = min(100, max(1, self.s.effective(r)["batch"]))
            users = self.s.mentions(r, k, event["at"])
            for start in range(0, max(1, len(users)), batch):
                item = {
                    **event,
                    "back": back,
                    "part": start // batch,
                    "users": users[start : start + batch],
                }
                db.execute(
                    "INSERT INTO queue VALUES(?,?,?,?)",
                    (
                        f"{event['id']}|{r['key']}|{start}",
                        r["key"],
                        now,
                        json.dumps(item, ensure_ascii=False),
                    ),
                )
        return True

    def ingest(self, src, data, now):
        stamp = verify(src, data, now)
        old = self.s.read("checkpoint:" + src, {})
        if stamp < old.get("stamp", 0):
            raise ValueError("快照时间回退")
        state, events = discover(src, data, old, now)
        last = old.get("ok", 0)
        missed = last and (
            last < self.start
            or bool(self.meta.get(src, {}).get("error"))
            or now - last > self.step * 2 + 60
        )
        horizon = self.net["catchup"] * 3600
        if src == "forecast":
            forecasts = reset_times(self.cache["feed"])
            for ev in events:
                if ev["kind"] == "01" and not ev["fields"]["reset_interval"]:
                    prior = next((t for t in forecasts if t < ev["at"]), None)
                    if prior:
                        from .content import duration

                        ev["fields"]["reset_interval"] = duration(ev["at"] - prior)
        with self.s.db:
            for ev in events:
                # 首次连通仅建立基线。之后以原始事件时间过滤首次订阅前的历史。
                back = bool(
                    missed
                    and ev["at"] < self.start
                    or missed
                    and self.meta.get(src, {}).get("error")
                    or missed
                    and now - ev["at"] > self.step
                )
                if (
                    not last
                    or (back and (not horizon or now - ev["at"] > horizon))
                    or (not back and now - ev["at"] > max(2 * self.step, horizon, 600))
                ):
                    self.s.db.execute(
                        "INSERT OR IGNORE INTO seen VALUES(?,?)", (ev["id"], now)
                    )
                    continue
                if not self.enqueue(ev, now, back) and self.c["ops"]["debug"]:
                    self.s.log("", ev["kind"], "去重", ev["id"])
            self.s.put("checkpoint:" + src, {**state, "ok": now, "stamp": stamp})
            self.s.put("cache:" + src, data)
        self.cache[src] = data

    async def request(self, src):
        if not self.http:
            self.http = aiohttp.ClientSession()
        async with self.http.get(
            "https://codex-reset.com/api/" + src,
            params={"locale": "zh"},
            headers={
                "User-Agent": f"astrbot_plugin_codex_reset/1.0.0 (+{self.contact})"
            },
            proxy=self.net["proxy"] or None,
            timeout=aiohttp.ClientTimeout(total=self.net["timeout"]),
            allow_redirects=False,
        ) as res:
            if res.status == 429:
                self.next_allowed = retry_at(res.headers.get("Retry-After"), time())
                self.s.commit("gate", self.next_allowed)
            if res.status != 200:
                raise ValueError(f"HTTP {res.status}")
            return await res.json()

    async def refresh(self, src):
        now = time()
        if self.busy or now < self.next_allowed or not self.ready or self.closed:
            return False
        self.busy = src
        self.finished.clear()
        self.wanted.pop(src, None)
        self.next_allowed = now + 60
        info = self.meta.setdefault(src, {})
        was_bad = info.get("error")
        info["try"] = now
        notice = ""
        ops = self.c["ops"]
        try:
            self.s.commit("gate", self.next_allowed)
            try:
                data = await self.request(src)
                self.ingest(src, data, time())
                info.update(ok=time(), error="", ms=round((time() - now) * 1000))
                if was_bad:
                    notice = f"✅ Codex 数据源已恢复 · {src}"
                    self.s.record("", src, "恢复", notice)
                    if not ops["recover"]:
                        notice = ""
                if ops["debug"]:
                    self.s.record("", src, "检查", f"{info['ms']} ms")
            except (
                aiohttp.ClientError,
                OSError,
                ValueError,
                TypeError,
                KeyError,
                AttributeError,
                OverflowError,
            ) as exc:
                err = str(exc) if type(exc) is ValueError else type(exc).__name__
                info.update(error=err[:100], ms=round((time() - now) * 1000))
                self.s.record("", src, "异常", info["error"])
                if ops["alert"] and (
                    not was_bad
                    or now - info.get("alert", 0) >= max(1, ops["interval"]) * 60
                ):
                    info["alert"] = now
                    notice = f"⚠️ Codex 数据源异常 · {src}\n{info['error']} · {fmt(now)}\n上次成功：{fmt(info.get('ok')) or '暂无'}"
            self.s.commit("metrics", self.meta)
            if notice:
                await self.alert(notice)
            return not info["error"]
        finally:
            self.busy = None
            self.finished.set()
            if src in self.due:
                self.due[src] = now + self.step

    def plan(self, now):
        active = self.s.projects()
        regular = tuple(src for src, kinds in SOURCES.items() if kinds & active)
        self.step = max(self.net["cycle"], 60 * len(regular))
        if regular != self.previous:
            self.due = {
                src: max(
                    self.meta.get(src, {}).get("try", 0) + self.step,
                    now + i * self.step / len(regular),
                )
                for i, src in enumerate(regular)
            }
            self.previous = regular
        dt = datetime.fromtimestamp(now, TZ)
        h, m = map(int, self.c["basic"]["clock"].split(":"))
        target = dt.replace(hour=h, minute=m, second=0, microsecond=0).timestamp()
        if target < now - 60:
            target += 86400
        self.prepare_daily = (
            "06" in active
            and 0 < target - now <= 160
            and "forecast" not in self.due
            and now - self.meta.get("forecast", {}).get("try", 0)
            > max(300, self.step) - (target - now)
        )
        if "06" in active and 0 <= now - target < 60 and self.start <= target:
            day = fmt(now, "%Y-%m-%d")
            if self.s.read("report") != day:
                f = self.cache["forecast"]
                if f and now - self.meta.get("forecast", {}).get("ok", 0) <= max(
                    300, self.step
                ):
                    with self.s.db:
                        self.enqueue(
                            {
                                "kind": "06",
                                "id": "06:" + day,
                                "at": target,
                                "fields": daily(f, now),
                            },
                            now,
                        )
                        self.s.put("report", day)
                elif now - target < 50:
                    if (
                        "forecast" not in self.due
                        and self.meta.get("forecast", {}).get("try", 0) < target - 160
                    ):
                        self.prepare_daily = True
                else:
                    self.s.record("", "06", "跳过", "日报未取得有效预测")
                    self.s.commit("report", day)
        choices = {k: v for k, v in self.due.items() if v <= now}
        if self.prepare_daily:
            choices["forecast"] = now - 3600
        for k, v in self.wanted.items():
            choices[k] = min(choices.get(k, v), v)
        if choices:
            return min(choices, key=choices.get)

    async def poll(self):
        while True:
            try:
                now = time()
                if now > self.pruned + 86400:
                    self.s.prune(now)
                    self.pruned = now
                src = self.plan(now)
                if src and self.ready and now >= self.next_allowed:
                    await self.refresh(src)
            except Exception as exc:  # noqa: BLE001 - 单轮异常不能终止常驻调度
                self.s.record("", "调度", "异常", type(exc).__name__)
            await asyncio.sleep(2)

    async def query(self, op, key):
        src = {
            "预测": "forecast",
            "最新": "forecast",
            "状态": "status",
            "历史": "feed",
        }[op]
        now = time()
        if now - self.cool.get(key, 0) < self.net["cooldown"]:
            return "查询较频繁，请稍后再试。"
        self.cool[key] = now
        if len(self.cool) > 2048:
            self.cool = {key: now}
        if not self.ready:
            return "请管理员先在插件配置中填写项目联系方式。"
        info = self.meta.get(src, {})
        if not self.cache[src] or now - info.get("ok", 0) >= self.net["cache"]:
            if not self.busy and now >= self.next_allowed:
                await self.refresh(src)
            elif self.busy == src:
                await self.finished.wait()
            else:
                self.wanted.setdefault(src, now)
        info = self.meta.get(src, {})
        data = self.cache[src]
        if not data:
            return (
                "数据获取失败，请稍后再试。"
                if info.get("error")
                else "已排队刷新，请稍后再查。"
            )
        prefix = (
            ("⚠️ 缓存数据 · " + fmt(info.get("ok")) + "\n")
            if info.get("error") or now - info.get("ok", 0) >= self.net["cache"]
            else ""
        )
        if op == "预测":
            fields = daily(data, time())
            return prefix + render(
                self.s.templates["06"],
                {
                    **fields,
                    "date": fmt(now, "%Y-%m-%d"),
                    "time": fmt(now, "%H:%M"),
                    "event_time": fmt(now),
                },
            )
        if op == "历史":
            rows = reset_times(data)[:5]
            msg = "最近的全局重置（北京时间）\n" + (
                "\n".join(fmt(t, "%Y-%m-%d %H:%M") for t in rows) or "暂无已确认记录"
            )
        elif op == "状态":
            d = service(data)
            msg = (
                "Codex 服务 · "
                + ("异常" if data["degraded"] else "运行正常")
                + "\n"
                + d["service_status"]
                + "\n"
                + fmt(ts(data["checked_at"]))
            )
        else:
            a = data.get("latest_alert") or {}
            msg = "最近全局重置：" + (fmt(ts(data.get("last_reset_at"))) or "暂无")
            if a:
                fields = await self.fields({"fields": post(a), "at": now})
                label = {
                    "expired": "预告已过期",
                    "active": "等待确认",
                    "confirmed": "已确认",
                }.get(a.get("state"), "最近动态")
                msg += "\n" + label + " · " + fields["summary"]
                if fields["tweet_url"]:
                    msg += "\n" + fields["tweet_url"]
        return prefix + msg + "\n" + SOURCE

    async def fields(self, ev):
        d = dict(ev["fields"])
        opts = self.c["send"]
        raw = d.get("original_text")
        if raw and opts["mode"] == "original":
            d["summary"] = d["translated_text"] = raw
        if (
            raw
            and opts["mode"] == "llm"
            and opts["model"]
            and d["translated_text"] == raw
        ):
            if raw not in self.translation:
                if len(self.translation) > 100:
                    self.translation.clear()
                try:
                    text = await asyncio.wait_for(self.translate(raw), 25)
                    self.translation[raw] = clean(text) or raw
                except Exception:  # noqa: BLE001 - 第三方模型异常统一降级，避免记录敏感内容
                    self.translation[raw] = raw
                    self.s.record("", "翻译", "异常", "已使用原文")
            d["summary"] = d["translated_text"] = self.translation[raw]
        if not opts["links"]:
            d["tweet_url"] = ""
        d.update(
            date=fmt(ev["at"], "%Y-%m-%d"),
            time=fmt(ev["at"], "%H:%M"),
            event_time=fmt(ev["at"]),
        )
        return d

    async def deliver(self, row):
        # 发送前重查订阅。队列只保存事件和当时的候选人，退订即时生效。
        r = self.s.rooms[row["room"]]
        ev = json.loads(row["body"])
        k = ev["kind"][:2]
        d = await self.fields(ev)
        opts = self.c["send"]
        for attempt in range(1 + int(opts["retry"])):
            if ev["at"] < r["since"].get(k, float("inf")):
                return "跳过", "会话已暂停或重新订阅"
            if k == "06" and (
                ev["at"] < self.start
                or fmt(ev["at"], "%Y%m%d") != fmt(time(), "%Y%m%d")
            ):
                return "跳过", "日报已过期"
            if ev.get("expires") and time() >= ev["expires"]:
                return "跳过", "预告已过期"
            if k != "06" and time() - row["created"] > max(
                600, 3600 * self.net["catchup"]
            ):
                return "跳过", "已超过投递窗口"
            if (
                k in ("02", "05")
                and ts(self.cache["forecast"].get("last_reset_at")) >= ev["at"]
            ):
                return "跳过", "重置已完成"
            eligible = set(self.s.mentions(r, k, ev["at"]))
            users = [u for u in ev["users"] if u in eligible]
            if ev["part"] and not users:
                return "跳过", "此批已没有订阅者"
            msg = (
                render(self.s.templates[ev["kind"]], d, bool(users))
                if not ev["part"]
                else "🔔 " + NAMES[k] + " · 续提醒\n" + MARK + "\n" + SOURCE
            )
            if ev["back"] or row["created"] < self.start:
                if time() - ev["at"] > 3600 * self.net["catchup"]:
                    return "跳过", "已超过补发窗口"
                msg = "【补发 · " + fmt(ev["at"]) + "】\n" + msg
            try:
                await asyncio.wait_for(self.send(r, msg, users), 20)
                return "成功", msg.replace(MARK, f"@ {len(users)} 人")
            except (OSError, NetworkError):
                return "未知", "发送结果未知，未重复投递"
            except (RuntimeError, ApiNotAvailable, ActionFailed) as exc:
                if not opts["retry"] or attempt:
                    if (
                        users
                        and not ev["part"]
                        and isinstance(exc, ActionFailed)
                        and ev["at"] >= r["since"].get(k, float("inf"))
                    ):
                        try:
                            await asyncio.wait_for(
                                self.send(r, msg.replace(MARK, ""), []), 20
                            )
                            return "降级", "@ 失败，仅发正文"
                        except (OSError, NetworkError):
                            return "未知", "正文降级发送结果未知"
                        except (
                            RuntimeError,
                            ApiNotAvailable,
                            ActionFailed,
                        ) as fallback:
                            return "失败", "正文降级失败 " + type(fallback).__name__
                    return "失败", type(exc).__name__
                await asyncio.sleep(max(1, opts["gap"]))

    async def dispatch(self):
        while True:
            row = self.s.db.execute(
                "SELECT * FROM queue ORDER BY rowid LIMIT 1"
            ).fetchone()
            if not row:
                await asyncio.sleep(1)
                continue
            ev = json.loads(row["body"])
            if row["created"] < self.start and ev["kind"] != "06":
                ev["back"] = True
            label = f"{ev['id']} · 第{ev['part'] + 1}批 · {fmt(ev['at'])} {'补发' if ev['back'] else ''}\n"
            # 先落盘标记，进程在发送过程中退出时不再次盲发。
            with self.s.db:
                self.s.db.execute("DELETE FROM queue WHERE id=?", (row["id"],))
                self.s.log(
                    row["room"], ev["kind"], "未知", label + "正在投递或进程已中断"
                )
                log_id = self.s.db.execute("SELECT last_insert_rowid()").fetchone()[0]
            try:
                result, detail = await self.deliver(row)
            except Exception as exc:  # noqa: BLE001 - 隔离单批异常，继续处理其他会话
                result, detail = "失败", type(exc).__name__
            with self.s.db:
                if ev["kind"] == "06" and result in ("成功", "降级"):
                    self.s.put("daily:" + row["room"], fmt(ev["at"], "%Y-%m-%d"))
                self.s.db.execute(
                    "UPDATE logs SET result=?,detail=? WHERE rowid=?",
                    (result, label + detail, log_id),
                )
            await asyncio.sleep(self.c["send"]["batch_gap" if ev["users"] else "gap"])
