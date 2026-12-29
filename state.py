"""按机器人、群和好友保存选择。所有变更在同一个事件循环中提交。"""

import json
import re
import sqlite3
from pathlib import Path
from time import time

from .content import CODES, NAMES, TEMPLATES, validate

NAME = "astrbot_plugin_codex_notifier"
SCHEMA = json.loads(Path(__file__).with_name("_conf_schema.json").read_text("utf8"))
FALLBACK = {
    g: {k: v["default"] for k, v in s["items"].items()} for g, s in SCHEMA.items()
}
SOURCES = {"forecast": {"01", "02", "05"}, "feed": {"03", "04"}, "status": {"08"}}


def qq(q):
    return bool(re.fullmatch(r"[1-9][0-9]{4,14}", str(q)))


def settings(config):
    c = {g: {**v, **(config.get(g) or {})} for g, v in FALLBACK.items()}
    for g, vals in FALLBACK.items():
        for k, d in vals.items():
            if type(d) is int:
                try:
                    c[g][k] = max(0, int(c[g][k]))
                except (ValueError, TypeError):
                    c[g][k] = d
    if not re.fullmatch(r"(?:[01]\d|2[0-3]):[0-5]\d", str(c["basic"]["clock"])):
        c["basic"]["clock"] = "08:00"
    for k in ("events", "allowed", "starter"):
        c["defaults"][k] = sorted(CODES.intersection(c["defaults"][k]))
    c["network"]["timeout"] = min(55, max(2, c["network"]["timeout"]))
    c["network"]["cycle"] = max(60, c["network"]["cycle"])
    return c


def parse_codes(args):
    if args == ["全部"]:
        return set(CODES)
    if not args or any(not re.fullmatch(r"0?[1-68]", s) for s in args):
        raise ValueError("请用空格分隔 01、02、03、04、05、06、08，或输入“全部”。")
    return {s.zfill(2) for s in args}


class Store:
    def __init__(self, path, config):
        self.c = settings(config)
        path = Path(path)
        path.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(path / "codex.sqlite3")
        self.db.row_factory = sqlite3.Row
        self.db.executescript("""
        PRAGMA journal_mode=WAL;
        CREATE TABLE IF NOT EXISTS kv(k TEXT PRIMARY KEY,v TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS seen(id TEXT PRIMARY KEY,at REAL);
        CREATE TABLE IF NOT EXISTS queue(id TEXT PRIMARY KEY,room TEXT,created REAL,body TEXT);
        CREATE TABLE IF NOT EXISTS logs(at REAL,room TEXT,kind TEXT,result TEXT,detail TEXT);
        CREATE INDEX IF NOT EXISTS recent ON logs(at);
        """)
        self.rooms = {
            r["k"][2:]: json.loads(r["v"])
            for r in self.db.execute("SELECT * FROM kv WHERE k LIKE 'r:%'")
        }
        self.templates = {**TEMPLATES, **self.read("templates", {})}
        for room in self.rooms.values():
            self.save(room)

    def read(self, key, default=None):
        row = self.db.execute("SELECT v FROM kv WHERE k=?", (key,)).fetchone()
        return json.loads(row[0]) if row else default

    def put(self, key, value):
        self.db.execute(
            "REPLACE INTO kv VALUES(?,?)", (key, json.dumps(value, ensure_ascii=False))
        )

    def commit(self, key, value):
        with self.db:
            self.put(key, value)

    def log(self, room, k, result, detail):
        self.db.execute(
            "INSERT INTO logs VALUES(?,?,?,?,?)",
            (time(), room, k, result, str(detail)[:2800]),
        )

    def record(self, *args):
        with self.db:
            self.log(*args)

    def logs(self, room="", kind="", result="", page=0, start=0, end=1e12):
        rows = self.db.execute(
            """SELECT * FROM logs WHERE at>=? AND at<? AND (?='' OR room=?) AND (?='' OR substr(kind,1,2)=?) AND (?='' OR result=?) ORDER BY rowid DESC LIMIT 51 OFFSET ?""",
            (start, end, room, room, kind, kind, result, result, page * 50),
        )
        return [dict(r) for r in rows]

    def prune(self, now):
        with self.db:
            for pred, field in (("room=''", "log_days"), ("room<>''", "history_days")):
                self.db.execute(
                    "DELETE FROM logs WHERE " + pred + " AND at<?",
                    (now - 86400 * max(1, self.c["ops"][field]),),
                )
            self.db.execute(
                "DELETE FROM seen WHERE at<?",
                (now - 86400 * max(180, self.c["network"]["catchup"] / 24 + 1),),
            )

    def touch(self, pid, bot, group, uid, umo):
        kind = "群" if group else "好友"
        target = group or uid
        key = f"{pid}:{bot}:{kind}:{target}"
        r = self.rooms.get(key)
        if not r:
            r = {
                "key": key,
                "pid": pid,
                "bot": bot,
                "group": bool(group),
                "target": target,
                "umo": umo,
                "enabled": not group,
                "over": {},
                "members": {},
                "since": {},
            }
            self.rooms[key] = r
            self.save(r)
        elif r["umo"] != umo:
            r["umo"] = umo
            self.save(r)
        return r

    def effective(self, r):
        return {**self.c["defaults"], **r["over"]}

    def save(self, r):
        b = self.c["basic"]
        active = set()
        if r["enabled"] and b["auto"]:
            if r["group"] and b["groups"]:
                active = set(self.effective(r)["events"])
            elif not r["group"] and b["private"]:
                active = set(r["members"].get(r["target"], {}))
        if not b["daily"]:
            active.discard("06")
        now = time()
        r["since"] = {k: r["since"].get(k, now) for k in sorted(active)}
        self.commit("r:" + r["key"], r)

    def override(self, r, values):
        if not r["group"] or not isinstance(values, dict):
            raise ValueError("无效群配置")
        result = {}
        for k, v in values.items():
            default = FALLBACK["defaults"].get(k)
            if default is None or type(v) != type(default):
                raise ValueError("无效设置 " + k)
            if isinstance(v, list):
                if not all(isinstance(i, str) and i in CODES for i in v):
                    raise ValueError("项目编号不正确")
                v = sorted(set(v))
            if k == "batch" and not 1 <= v <= 100:
                raise ValueError("每批人数为 1–100")
            result[k] = v
        r["over"] = result
        self.save(r)

    def choose(self, r, uid, codes):
        if (
            not qq(uid)
            or (not r["group"] and uid != r["target"])
            or not set(codes) <= CODES
        ):
            raise ValueError("无效的成员或项目")
        old = r["members"].get(uid, {})
        if codes:
            r["members"][uid] = {k: old.get(k, time()) for k in sorted(set(codes))}
        else:
            r["members"].pop(uid, None)
        self.save(r)

    def mentions(self, r, kind, at):
        cfg = self.effective(r)
        if (
            not r["group"]
            or not self.c["basic"]["at"]
            or not cfg["mention"]
            or kind not in cfg["allowed"]
        ):
            return []
        return [u for u, v in r["members"].items() if v.get(kind, float("inf")) <= at]

    def edit_templates(self, items):
        if not isinstance(items, dict) or not items:
            raise ValueError("请选择模板")
        upd = {k: validate(k, v) for k, v in items.items()}
        templates = {**self.templates, **upd}
        with self.db:
            self.put("templates", templates)
            self.put(
                "template_times",
                {**self.read("template_times", {}), **dict.fromkeys(upd, time())},
            )
        self.templates = templates

    def projects(self):
        return {k for r in self.rooms.values() for k in r["since"]}

    def info(self, r, uid):
        mine = r["members"].get(uid, {})
        g = r["group"]
        c = self.effective(r)
        lines = ["🔔 " + ("本群个人 @ 提醒" if g else "好友私聊订阅")]
        for k, n in NAMES.items():
            paused = (
                k not in r["since"]
                if g
                else not self.c["basic"]["auto"]
                or not self.c["basic"]["private"]
                or (k == "06" and not self.c["basic"]["daily"])
            )
            if g and (
                not c["mention"] or not self.c["basic"]["at"] or k not in c["allowed"]
            ):
                paused = True
            lines.append(
                ("✅ " if k in mine else "⬜ ")
                + k
                + " · "
                + n
                + ("（暂停）" if paused else "")
            )
        return (
            "\n".join(lines)
            + f"\n已订阅 {len(mine)}/7 项\n/codex 订阅 01 03 或 /codex 退订 03\n/codex 订阅 全部 或 /codex 退订 全部"
        )

    def command(self, r, uid, role, root, argv, ats):
        g = r["group"]
        cfg = self.effective(r)
        controls = {}
        if g:
            for action, key in (
                ("开启", role),
                ("关闭", role),
                ("配置", "list"),
                ("列表", "list"),
                ("移除", "remove"),
            ):
                if root or (role in ("owner", "admin") and cfg[key]):
                    controls[action] = True
        op = argv[0] if argv else ""
        args = argv[1:]
        if op in ("开启", "关闭", "配置", "列表", "移除"):
            if op not in controls:
                return "仅允许有权限的管理人员在本群操作。"
            if op in ("开启", "关闭"):
                if args:
                    return "请勿附加群号，只操作当前群。"
                if r["enabled"] == (op == "开启"):
                    return "本群推送已处于" + op + "状态。"
                r["enabled"] = op == "开启"
                self.save(r)
                return (
                    "本群推送已"
                    + op
                    + (
                        "。已保留订阅。"
                        if op == "关闭"
                        else "。"
                        + (
                            "发送 /codex 订阅 开启个人 @ 提醒。"
                            if r["since"]
                            else "当前全局或项目设置已暂停投递。"
                        )
                    )
                )
            if op == "配置":
                return (
                    "本群开关："
                    + ("已开启" if r["enabled"] else "已关闭")
                    + f"\n订阅人数：{len(r['members'])}\n日报：{self.c['basic']['clock']} 北京时间\n"
                    + "\n".join(
                        k
                        + " "
                        + n
                        + " · "
                        + (
                            "暂停"
                            if k not in r["since"]
                            else "推送 + 可订阅 @"
                            if k in cfg["allowed"]
                            and cfg["mention"]
                            and self.c["basic"]["at"]
                            else "普通消息"
                        )
                        for k, n in NAMES.items()
                    )
                )
            if op == "列表":
                users = list(r["members"].items())
                page = (
                    int(args[0])
                    if args and re.fullmatch(r"[1-9]\d{0,4}", args[0])
                    else 1
                )
                return (
                    f"本群订阅 {len(users)} 人 · 第 {page} 页\n"
                    + "\n".join(
                        u + "  " + " ".join(v)
                        for u, v in users[(page - 1) * 25 : page * 25]
                    )
                    + (
                        "\n/codex 列表 " + str(page + 1)
                        if len(users) > page * 25
                        else ""
                    )
                )
            targets = ats or args
            if len(targets) != 1 or not qq(targets[0]):
                return "请指定一位成员的 QQ 号或 @ 对方。"
            if targets[0] not in r["members"]:
                return "该成员未订阅。"
            self.choose(r, targets[0], [])
            return "已移除该成员在本群的 @ 订阅。"
        if op == "订阅状态":
            return self.info(r, uid)
        if op in ("订阅", "退订", "重置订阅"):
            if not g and not args:
                return self.info(r, uid)
            mine = set(r["members"].get(uid, {}))
            if op == "退订":
                new = mine - (parse_codes(args) if args else CODES)
            else:
                if g and not r["enabled"]:
                    return "本群尚未开启 Codex 推送服务，请联系群管理员开启后再订阅。"
                if g and not (root or cfg["subscribe"]):
                    return "本群已暂停自主订阅。"
                if not args and mine and op == "订阅":
                    return self.info(r, uid)
                allowed = (set(cfg["allowed"]) & set(cfg["events"])) if g else CODES
                if op == "重置订阅" and (not g or args):
                    return "重置订阅仅用于群聊，无需参数。"
                add = (
                    set(cfg["starter"]) & allowed
                    if not args
                    else allowed
                    if args == ["全部"]
                    else parse_codes(args)
                )
                if add - allowed:
                    return "当前群不允许该项目，未修改。"
                if not add:
                    return "暂无可用的默认项目，请查看 /codex 订阅状态。"
                new = add if op == "重置订阅" else mine | add
            if new == mine:
                return "订阅未变化。\n" + self.info(r, uid)
            self.choose(r, uid, new)
            return "已更新订阅。\n" + self.info(r, uid)
        if op in ("最新", "预测", "状态", "历史"):
            if not self.c["basic"]["query"] or (g and not root and not cfg["ask"]):
                return "当前未开放主动查询。"
            return None
        return (
            "Codex 通知助手 · "
            + ("群聊 @ 提醒" if g else "好友私聊")
            + "\n/codex 订阅 · "
            + (
                "默认 "
                + (
                    " ".join(
                        k
                        for k in cfg["starter"]
                        if k in cfg["allowed"] and k in cfg["events"]
                    )
                    or "无"
                )
                if g
                else "查看菜单"
            )
            + "\n"
            + "/codex 订阅 02 05 · 按编号添加\n/codex 退订 04 · 按编号退订\n/codex 退订 全部 · 清空\n/codex 订阅状态 · 查看选择"
            + ("\n/codex 重置订阅 · 恢复默认" if g else "")
            + "\n/codex 预测｜历史｜状态｜最新"
            + ("\n群管理 · /codex " + "｜".join(controls) if controls else "")
            + "\n插件源码：https://github.com/AnnaKutou/astrbot_plugin_codex_notifier"
        )
