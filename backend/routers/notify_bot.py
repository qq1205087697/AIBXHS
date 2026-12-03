"""通知中心机器人：群机器人管理 / 休假通知（模板+日期节点+前一天自动发送）/ 自定义消息 / 发送记录"""
import hashlib
import hmac
import base64
import json
import time as _time
import logging
import re
from datetime import date, timedelta
from typing import Optional

import httpx
from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel
from sqlalchemy.orm import Session
from sqlalchemy import or_

from database.database import get_db
from models.notify_bot import NotifyBot, NotifyTemplate, NotifyNode, NotifySendLog
from dependencies import get_current_user, get_current_admin_user
from models.user import User

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/notify-bots", tags=["notify-bots"])


# ---------- Schemas ----------

class BotIn(BaseModel):
    name: str
    platform: str = "feishu"
    webhook_url: str = ""          # QQ官方机器人时存群 openid
    secret: Optional[str] = None   # QQ官方机器人时为 AppSecret
    app_id: Optional[str] = None   # QQ官方机器人 AppID
    extra: Optional[dict] = None
    remark: Optional[str] = None
    enabled: bool = True


class TemplateIn(BaseModel):
    name: str
    content: str
    overrides: Optional[dict] = None  # 各群独立内容 {bot_id: {"enabled":bool,"content":str}}


class NodeIn(BaseModel):
    name: str
    start_date: str
    end_date: str
    template_id: Optional[int] = None
    overrides: Optional[dict] = None
    enabled: bool = True


class CustomSendIn(BaseModel):
    bot_ids: list[int]
    title: Optional[str] = None
    content: str
    content_type: Optional[str] = "text"  # text 纯文本 / html 富文本（按平台降级发送）
    at_all: Optional[dict] = None  # 各机器人是否@所有人 {str(bot_id): True}（QQ官方平台不支持，自动忽略）


# ---------- 渲染与发送 ----------

def render_content(template_content: str, node: NotifyNode, dates_str: str = "") -> str:
    days = ""
    s, e = _as_date(node.start_date), _as_date(node.end_date)
    if s and e:
        days = str((e - s).days + 1)
    out = template_content or ""
    for k, v in {
        "{node}": node.name, "{name}": node.name,
        "{start}": node.start_date, "{end}": node.end_date,
        "{days}": days,
    }.items():
        out = out.replace(k, v)
    return out


_WEEK_CN = ["周一", "周二", "周三", "周四", "周五", "周六", "周日"]


def _fmt_range(start_s: str, end_s: str) -> str:
    """时段转中文文本：11月28日（周六）到 11月29日（周日）；单日只显示一天"""
    try:
        s = _as_date(start_s)
        e = _as_date(end_s)
        if not s or not e:
            return f"{start_s} ~ {end_s}"
        if s == e:
            return f"{s.month}月{s.day}日（{_WEEK_CN[s.weekday()]}）"
        return f"{s.month}月{s.day}日（{_WEEK_CN[s.weekday()]}）到 {e.month}月{e.day}日（{_WEEK_CN[e.weekday()]}）"
    except Exception:
        return f"{start_s} ~ {end_s}"


def _as_date(v):
    """兼容 str / date / datetime，统一转 date"""
    if v is None:
        return None
    if isinstance(v, date):
        return v
    s = str(v)[:10]
    try:
        return date.fromisoformat(s)
    except Exception:
        return None


def _rolling_window_text(db: Session, tenant_id: int, name: str, from_start: str = "", limit: int = 2, ref_date: str = "", nth: int = 0) -> str:
    """滚动时间窗口：指定节点名的全部时段按开始日期排序，剔除已结束的时段。
    nth>0：取参照日期视角下最近第 nth 个时段（如 #1=第一个、#2=第二个），发送时自动替补；
    from_start 非空：从该开始日期的时段起取 1 段；
    否则：取最近 2 段。
    ref_date 为参照日期（发送节点自己的开始日期）：预览/发送时窗口相对该节点计算，
    使不同节点的预览内容各自后移（时段1发完后自动替补时段2、时段3…）。"""
    today_ = _as_date(ref_date) or date.today()
    rows = db.query(NotifyNode).filter(
        NotifyNode.tenant_id == tenant_id, NotifyNode.name == name
    ).order_by(NotifyNode.start_date).all()
    rows = [r for r in rows if _as_date(r.end_date) and _as_date(r.start_date)]
    rows.sort(key=lambda r: _as_date(r.start_date))
    upcoming = [r for r in rows if _as_date(r.end_date) >= today_]
    if nth > 0:
        picked = upcoming[nth - 1:nth] or (rows[-1:] if rows else [])
        return _fmt_range(picked[0].start_date, picked[0].end_date) if picked else ""
    if from_start:
        fs = _as_date(from_start)
        upcoming = [r for r in upcoming if _as_date(r.start_date) >= fs] if fs else upcoming
        if not upcoming:
            # 指定的起点已过期：从全部时段里找该起点（仍过期则回退到最后时段起）
            all_rows = [r for r in rows if _as_date(r.start_date) >= fs] if fs else []
            upcoming = all_rows or rows[-1:]
    if not upcoming:
        upcoming = rows[-1:]
    return "，".join(_fmt_range(r.start_date, r.end_date) for r in upcoming[:limit])


def _apply_time_window(db: Session, tenant_id: int, content: str, ref_date: str = "") -> str:
    """把内容中的【日期时段:节点名】/【日期时段:节点名@2027-02-10】/【日期时段:节点名#1】标记
    替换为自然中文日期文本（发送时计算，相对 ref_date 参照日期滚动），
    并清除任何残留标记，保证最终文本不含特殊符号"""
    if not content:
        return content
    def _rep(m):
        return _rolling_window_text(db, tenant_id, m.group(1).strip(), (m.group(2) or "").strip(),
                                    ref_date=ref_date, nth=int(m.group(3) or 0))
    out = re.sub(r"【日期时段[:：]([^】@#]+?)(?:@([\d-]{8,10})|#(\d+))?】", _rep, content)
    # 兜底：清除未识别的残留标记（如节点不存在），避免发送内容出现【日期时段:xx@xx】字样
    out = re.sub(r"【日期时段[:：][^】]*】", "", out)
    return out


def _node_dates_str(db: Session, node: NotifyNode) -> str:
    """同名节点的全部时段（按开始日期排序），如：2027-02-10 ~ 2027-02-17、2027-02-23 ~ 2027-02-28"""
    return _dates_str_by_name(db, node.tenant_id, node.name)


def _dates_str_by_name(db: Session, tenant_id: int, name: str) -> str:
    """指定节点名称的全部时段（按开始日期排序）"""
    rows = db.query(NotifyNode).filter(
        NotifyNode.tenant_id == tenant_id, NotifyNode.name == name
    ).order_by(NotifyNode.start_date).all()
    return "、".join(f"{r.start_date} ~ {r.end_date}" for r in rows)


def node_content_for_bot(db: Session, node: NotifyNode, bot_id: int):
    """某群的内容：优先模板里该群的独立设置，其次节点独立设置，否则按模板渲染；
    该群被停用（enabled=false）时返回 None（不发送）；【日期时段:节点名】标记发送时替换为滚动窗口文本"""
    tpl = db.query(NotifyTemplate).filter(
        NotifyTemplate.id == node.template_id, NotifyTemplate.tenant_id == node.tenant_id
    ).first() if node.template_id else None
    # 1) 模板级各群独立内容
    if tpl:
        tov = (tpl.overrides or {}).get(str(bot_id))
        if isinstance(tov, dict):
            if not tov.get("enabled", True):
                return None
            tov = tov.get("content") or ""
        if tov:
            dates_str = _node_dates_str(db, node)
            return _apply_time_window(db, node.tenant_id, render_content(str(tov), node, dates_str), ref_date=node.start_date)
    # 2) 节点级独立内容（兼容旧数据）
    ov = (node.overrides or {}).get(str(bot_id))
    if isinstance(ov, dict):
        if not ov.get("enabled", True):
            return None
        ov = ov.get("content") or ""
    if ov:
        return _apply_time_window(db, node.tenant_id, str(ov), ref_date=node.start_date)
    # 3) 模板默认内容 / 兜底
    dates_str = _node_dates_str(db, node)
    if tpl:
        return _apply_time_window(db, node.tenant_id, render_content(tpl.content, node, dates_str), ref_date=node.start_date)
    days = ""
    s, e = _as_date(node.start_date), _as_date(node.end_date)
    if s and e:
        days = str((e - s).days + 1)
    return f"【放假通知】{node.name}：{ _fmt_range(node.start_date, node.end_date) }（共 {days or '?'} 天），请提前安排好相关工作。"


def _feishu_sign(secret: str, timestamp: int) -> str:
    string_to_sign = f"{timestamp}\n{secret}"
    hmac_code = hmac.new(string_to_sign.encode("utf-8"), digestmod=hashlib.sha256).digest()
    return base64.b64encode(hmac_code).decode("utf-8")


# ---------- QQ 官方机器人（AppID + AppSecret） ----------

_qq_token_cache: dict = {"app_id": "", "token": "", "expires": 0}


def _get_qq_access_token(app_id: str, app_secret: str) -> str:
    """用 AppID/AppSecret 换取 access_token，进程内缓存；失败返回 'err:...' """
    import time as _t
    now = int(_t.time())
    if _qq_token_cache.get("app_id") == app_id and _qq_token_cache.get("token") and now < _qq_token_cache.get("expires", 0) - 120:
        return _qq_token_cache["token"]
    try:
        r = httpx.post(
            "https://bots.qq.com/app/getAppAccessToken",
            json={"appId": app_id, "clientSecret": app_secret, "grantType": "client_credentials"},
            timeout=15,
            trust_env=False,  # 绕过系统代理（nekoray 等），直连 QQ 服务器
        )
        j = r.json()
        token = j.get("access_token")
        if not token:
            return f"err:获取 access_token 失败: HTTP {r.status_code} {str(j)[:200]}"
        _qq_token_cache.update({"app_id": app_id, "token": token, "expires": now + int(j.get("expires_in", "7200"))})
        return token
    except Exception as e:
        return f"err:获取 access_token 异常: {e}"


def _qq_official_send(bot: NotifyBot, body_text: str) -> str:
    """QQ 官方机器人发群消息（webhook_url 字段存群 openid）。
    优先带缓存的 msg_id 走被动回复，失败自动降级为主动消息"""
    if not bot.app_id or not bot.secret:
        return "请先填写 AppID 和 AppSecret"
    group_openid = (bot.webhook_url or "").strip()
    if not group_openid:
        return "请填写群 openid（在群里 @机器人一次后自动收集，或从回调日志复制）"
    token = _get_qq_access_token(bot.app_id, bot.secret)
    if token.startswith("err:"):
        return token[4:]
    headers = {"Authorization": f"QQBot {token}", "Content-Type": "application/json"}

    def _post(payload):
        return httpx.post(
            f"https://api.sgroup.qq.com/v2/groups/{group_openid}/messages",
            json=payload, headers=headers, timeout=15, trust_env=False,
        )

    # 1) 尝试被动回复（携带缓存的 msg_id，不消耗主动额度）
    mid = (bot.extra or {}).get("last_msg_id")
    if mid:
        try:
            r = _post({"content": body_text, "msg_type": 0, "msg_id": mid, "msg_seq": int(_time.time()) % 100000})
            if r.status_code == 200:
                return ""
        except Exception:
            pass
    # 2) 主动消息（消耗日额度）
    try:
        r = _post({"content": body_text, "msg_type": 0, "msg_seq": int(_time.time()) % 100000})
        if r.status_code == 200:
            return ""
        return f"QQ 官方机器人发送失败: HTTP {r.status_code} {r.text[:200]}"
    except Exception as e:
        return f"QQ 官方机器人发送异常: {e}"


@router.post("/qq/callback")
@router.post("/qq/callback/{bot_id}")
async def qq_callback(request: Request, db: Session = Depends(get_db), bot_id: int = 0):
    """QQ 官方机器人事件回调（需在开放平台配置为 Webhook 推送地址，无需登录鉴权）。
    - 带路径 /qq/callback/{bot_id} 时固定用该机器人的 AppSecret 签名（多机器人共用一个隧道地址）
    - 不带路径时用最近更新的 QQ 官方机器人签名
    - op=13 回调地址验证：用 AppSecret 派生 Ed25519 密钥，签名 event_ts+plain_token 返回
    - op=0 事件推送：收集群 openid / msg_id 写入所有 QQ 官方机器人配置"""
    raw = await request.body()
    try:
        payload = json.loads(raw)
    except Exception:
        return {"code": 400, "message": "bad json"}
    op = payload.get("op")
    d = payload.get("d") or {}
    # Webhook 回调地址验证（官方协议：AppSecret 循环翻倍取前 32 字节作为 Ed25519 种子）
    if op == 13:
        plain_token = d.get("plain_token") or ""
        event_ts = str(d.get("event_ts") or "")
        if bot_id:
            bots = db.query(NotifyBot).filter(NotifyBot.id == bot_id, NotifyBot.platform == "qq_official").all()
        else:
            bots = db.query(NotifyBot).filter(NotifyBot.platform == "qq_official").order_by(NotifyBot.updated_at.desc()).all()
        for bot in bots:
            secret = bot.secret or ""
            if not secret:
                continue
            try:
                from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
                seed = secret
                while len(seed) < 32:
                    seed = seed * 2
                seed = seed[:32].encode("utf-8")
                sk = Ed25519PrivateKey.from_private_bytes(seed)
                signature = sk.sign(f"{event_ts}{plain_token}".encode("utf-8")).hex()
                return {"plain_token": plain_token, "signature": signature}
            except Exception:
                continue
        return {"code": 400, "message": "未配置 QQ 官方机器人 AppSecret，无法完成验证"}
    if op == 0:
        t = payload.get("t", "")
        logging.getLogger(__name__).info(f"QQ 回调收到事件: op={op} t={t} d_keys={list(d.keys())}")
        if t in ("GROUP_AT_MESSAGE_CREATE", "GROUP_MESSAGE_CREATE", "GROUP_ADD_ROBOT"):
            group_openid = d.get("group_openid") or ""
            msg_id = d.get("id") or d.get("message_id") or ""
            content = d.get("content") or d.get("message") or ""
            if isinstance(content, list):
                content = " ".join(str(seg.get("data", {}).get("text", "")) if isinstance(seg, dict) else str(seg) for seg in content)
            if group_openid:
                for bot in db.query(NotifyBot).filter(NotifyBot.platform == "qq_official").all():
                    extra = dict(bot.extra or {})
                    extra.update({"group_openid": group_openid, "last_msg_id": msg_id,
                                  "last_msg_at": _time.strftime("%Y-%m-%d %H:%M:%S")})
                    extra.setdefault("groups", {})
                    extra["groups"][group_openid] = {"last_msg_id": msg_id, "last_content": str(content)[:50]}
                    bot.extra = extra
                    # openid 尚未填写时自动回填到群 openid 字段（webhook_url 复用）
                    if (bot.webhook_url or "").strip() in ("", "pending"):
                        bot.webhook_url = group_openid
                db.commit()
                logging.getLogger(__name__).info(f"QQ 已收集群 openid: {group_openid} msg_id: {msg_id}")
        return {}
    logging.getLogger(__name__).info(f"QQ 回调收到未知消息: op={op} t={payload.get('t')}")
    return {}


# ---------- 富文本消息（自定义消息：HTML 编辑，按平台降级发送） ----------

from html.parser import HTMLParser


class _HTMLBlocks(HTMLParser):
    """把 HTML 解析为块序列：text 文本块 / img 图片块（data:base64 或外链）"""
    BLOCK_TAGS = {"p", "div", "h1", "h2", "h3", "h4", "h5", "li", "blockquote", "tr", "section", "pre"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.blocks: list[dict] = []
        self._buf: list[str] = []

    def handle_starttag(self, tag, attrs):
        d = dict(attrs)
        if tag == "img":
            src = (d.get("src") or "").strip()
            if src:
                if src.startswith("data:"):
                    self.blocks.append({"type": "img", "b64": src.split(",", 1)[-1]})
                else:
                    self.blocks.append({"type": "img", "src": src})
            self._flush()
        elif tag == "br":
            self._flush()
        elif tag in self.BLOCK_TAGS:
            self._flush()

    def handle_endtag(self, tag):
        if tag in self.BLOCK_TAGS:
            self._flush()

    def handle_data(self, data):
        self._buf.append(data)

    def _flush(self):
        t = "".join(self._buf).strip()
        self._buf = []
        if t:
            self.blocks.append({"type": "text", "text": t})


def _html_to_blocks(html: str) -> list[dict]:
    try:
        p = _HTMLBlocks()
        p.feed(html or "")
        p.close()
        p._flush()  # 兜底：块级标签之外的尾部文本（如最后的裸文本行）
        return p.blocks
    except Exception:
        text = re.sub(r"<[^>]+>", "\n", html or "")
        return [{"type": "text", "text": s} for s in [x.strip() for x in text.splitlines()] if s]


def _html_to_plain(html: str) -> str:
    return "\n".join(b["text"] for b in _html_to_blocks(html) if b["type"] == "text")


def _download_image_b64(url: str):
    """下载外链图片转 base64+md5（企微用），失败返回 (None, 错误)"""
    try:
        r = httpx.get(url, timeout=30, trust_env=False, follow_redirects=True)
        if r.status_code != 200:
            return None, f"图片下载失败 HTTP {r.status_code}: {url[:120]}"
        data = r.content
        return (base64.b64encode(data).decode(), hashlib.md5(data).hexdigest()), ""
    except Exception as e:
        return None, f"图片下载异常: {e}"


def _send_rich_feishu(bot: NotifyBot, blocks: list[dict], title: str, at_all: bool) -> str:
    """飞书：post 富文本消息（文本段落 + @所有人；图片无法经自定义机器人上传，跳过）"""
    segs = []
    skipped = 0
    for i, b in enumerate(blocks):
        if b["type"] == "img":
            skipped += 1
            continue
        line = []
        if at_all and not segs:
            line.append({"tag": "at", "user_id": "all"})
        line.append({"tag": "text", "text": b["text"]})
        segs.append(line)
    if not segs:
        segs = [[{"tag": "text", "text": title or "(消息)"}]]
    payload = {"msg_type": "post", "content": {"post": {"zh_cn": {"title": title or "通知", "content": segs}}}}
    if bot.secret:
        ts = int(_time.time())
        payload["timestamp"] = str(ts)
        payload["sign"] = _feishu_sign(bot.secret, ts)
    r = httpx.post(bot.webhook_url, json=payload, timeout=15, trust_env=False)
    try:
        j = r.json()
        msg = j.get("msg") or j.get("message") or ""
        if r.status_code != 200 or (j.get("code") not in (None, 0, "0") and j.get("StatusCode") != 0):
            return f"飞书发送失败: HTTP {r.status_code} {str(j)[:200]}"
    except Exception:
        if r.status_code != 200:
            return f"飞书发送失败: HTTP {r.status_code} {r.text[:200]}"
    warn = f"（{skipped} 张图片已跳过：飞书自定义机器人不支持发图）" if skipped else ""
    return "" if not warn else warn


def _send_rich_wecom(bot: NotifyBot, blocks: list[dict], title: str, at_all: bool) -> str:
    """企微：文本消息（可 @所有人）+ 图片逐条（外链下载转 base64）"""
    errs = []
    text = (f"{title}\n" if title else "") + "\n".join(b["text"] for b in blocks if b["type"] == "text")
    t_payload: dict = {"msgtype": "text", "text": {"content": text or "(消息)"}}
    if at_all:
        t_payload["text"]["mentioned_list"] = ["@all"]
    r = httpx.post(bot.webhook_url, json=t_payload, timeout=15, trust_env=False)
    if r.status_code != 200 or r.json().get("errcode") != 0:
        errs.append(f"文本发送失败: {str(r.json())[:150]}")
    imgs = [b for b in blocks if b["type"] == "img"]
    for b in imgs:
        if "b64" in b:
            b64, md5h = b["b64"], hashlib.md5(base64.b64decode(b["b64"])).hexdigest()
        else:
            pair, err = _download_image_b64(b["src"])
            if err:
                errs.append(err)
                continue
            b64, md5h = pair
        r = httpx.post(bot.webhook_url, json={"msgtype": "image", "image": {"base64": b64, "md5": md5h}}, timeout=30, trust_env=False)
        if r.status_code != 200 or r.json().get("errcode") != 0:
            errs.append(f"图片发送失败: {str(r.json())[:150]}")
    return "；".join(errs)


def _send_rich_qq_onebot(bot: NotifyBot, blocks: list[dict], title: str) -> str:
    """QQ（OneBot/NapCat）：文本 + CQ 码图片合并一条发送"""
    from urllib.parse import urlparse, parse_qs
    url = bot.webhook_url
    p = urlparse(url)
    gid = parse_qs(p.query).get("group_id", [None])[0]
    endpoint = url.split("?")[0]
    if not endpoint.endswith("/send_group_msg"):
        endpoint = endpoint.rstrip("/") + "/send_group_msg"
    if not gid:
        return "QQ 机器人地址需携带群号，如 http://127.0.0.1:5700/send_group_msg?group_id=123456"
    body = (f"{title}\n" if title else "") + "\n".join(b["text"] for b in blocks if b["type"] == "text")
    for b in blocks:
        if b["type"] == "img" and "src" in b:
            body += f"\n[CQ:image,file={b['src']}]"
    headers = {}
    if bot.secret:
        headers["Authorization"] = f"Bearer {bot.secret}"
    r = httpx.post(endpoint, json={"group_id": int(gid), "message": [{"type": "text", "data": {"text": body}}]}, headers=headers, timeout=30, trust_env=False)
    try:
        j = r.json()
    except Exception:
        return f"QQ 机器人响应非 JSON: {r.text[:150]}"
    if r.status_code != 200 or j.get("retcode") not in (0, "0"):
        return f"QQ 机器人发送失败: HTTP {r.status_code} {str(j)[:150]}"
    return ""


def _send_rich_qq_official(bot: NotifyBot, blocks: list[dict], title: str) -> str:
    """QQ 官方：先发文本（纯文本降级），再逐张上传富媒体后以 msg_type=7 拆条发送图片"""
    token = _get_qq_access_token(bot.app_id or "", bot.secret or "")
    if token.startswith("err:"):
        return token[4:]
    openid = (bot.webhook_url or "").strip()
    if not openid:
        return "请先填写群 openid"
    headers = {"Authorization": f"QQBot {token}", "Content-Type": "application/json"}

    def _post(payload):
        mid = (bot.extra or {}).get("last_msg_id")
        if mid:
            payload = {**payload, "msg_id": mid, "msg_seq": int(_time.time()) % 100000}
        return httpx.post(f"https://api.sgroup.qq.com/v2/groups/{openid}/messages", json=payload, headers=headers, timeout=20, trust_env=False)

    errs = []
    body = (f"{title}\n" if title else "") + "\n".join(b["text"] for b in blocks if b["type"] == "text")
    if body.strip():
        r = _post({"content": body, "msg_type": 0})
        if r.status_code != 200:
            errs.append(f"文本发送失败: HTTP {r.status_code} {r.text[:150]}")
    imgs = [b for b in blocks if b["type"] == "img"]
    for b in imgs:
        src = b.get("src")
        if not src:
            errs.append("图片为 base64 内嵌数据，QQ 官方机器人要求公网可访问的图片链接，已跳过")
            continue
        try:
            up = httpx.post(f"https://api.sgroup.qq.com/v2/groups/{openid}/files",
                            json={"file_type": 1, "url": src, "srv_send_msg": False},
                            headers=headers, timeout=30, trust_env=False)
            j = up.json()
            fi = j.get("file_info") or (j.get("data") or {}).get("file_info")
            if not fi:
                errs.append(f"图片上传失败: {str(j)[:150]}")
                continue
            r = _post({"content": "", "msg_type": 7, "media": {"file_info": fi}})
            if r.status_code != 200:
                errs.append(f"图片发送失败: HTTP {r.status_code} {r.text[:150]}")
        except Exception as e:
            errs.append(f"图片发送异常: {e}")
    return "；".join(errs)


def send_rich_to_bot(bot: NotifyBot, html: str, title: str = "", at_all: bool = False) -> str:
    """自定义消息富文本发送：按平台转换（飞书 post 富文本 / 企微图文拆条 / QQ CQ 码 / QQ官方纯文本+图片拆条）"""
    blocks = _html_to_blocks(html)
    try:
        if bot.platform == "qq_official":
            return _send_rich_qq_official(bot, blocks, title)
        if bot.platform == "qq" or "send_group_msg" in (bot.webhook_url or ""):
            return _send_rich_qq_onebot(bot, blocks, title)
        if "qyapi.weixin.qq.com" in (bot.webhook_url or ""):
            return _send_rich_wecom(bot, blocks, title, at_all)
        if bot.platform == "feishu" or "open.feishu.cn" in (bot.webhook_url or ""):
            return _send_rich_feishu(bot, blocks, title, at_all)
        # 其他通用 webhook：纯文本降级
        return send_to_bot(bot, _html_to_plain(html), title=title)
    except Exception as e:
        return str(e)


def send_to_bot(bot: NotifyBot, text: str, title: str = "") -> str:
    url = bot.webhook_url
    at_all_marker = "@所有人"
    has_at_all = at_all_marker in text or at_all_marker in title
    body_text = (f"{title}\n" if title else "") + text
    is_qq = bot.platform == "qq" or "send_group_msg" in url
    try:
        if bot.platform == "qq_official":
            return _qq_official_send(bot, body_text)
        if is_qq:
            from urllib.parse import urlparse, parse_qs
            p = urlparse(url)
            gid = parse_qs(p.query).get("group_id", [None])[0]
            endpoint = url.split("?")[0]
            if not endpoint.endswith("/send_group_msg"):
                endpoint = endpoint.rstrip("/") + "/send_group_msg"
            if not gid:
                return "QQ 机器人地址需携带群号，如 http://127.0.0.1:5700/send_group_msg?group_id=123456"
            headers = {}
            if bot.secret:
                headers["Authorization"] = f"Bearer {bot.secret}"
            payload = {"group_id": int(gid), "message": [{"type": "text", "data": {"text": body_text}}]}
            r = httpx.post(endpoint, json=payload, headers=headers, timeout=15)
            try:
                j = r.json()
            except Exception:
                return f"QQ 机器人响应非 JSON（确认 OneBot/NapCat HTTP 服务已开启）: {r.text[:150]}"
            if r.status_code != 200 or j.get("retcode") not in (0, "0"):
                return f"QQ 机器人发送失败: HTTP {r.status_code} {str(j)[:150]}"
            return ""
        if "qyapi.weixin.qq.com" in url:
            # 企业微信群机器人：@全体成员用 mentioned_list ["@all"]，正文里的“@所有人”去掉避免重复
            payload = {"msgtype": "text", "text": {"content": body_text.replace(at_all_marker, "").strip()}}
            if has_at_all:
                payload["text"]["mentioned_list"] = ["@all"]
        elif bot.platform == "feishu" or "open.feishu.cn" in url:
            # 飞书群机器人：文本内 <at user_id="all"></at> 即 @全体成员
            feishu_text = body_text.replace(at_all_marker, '<at user_id="all"></at>') if has_at_all else body_text
            payload = {"msg_type": "text", "content": {"text": feishu_text}}
            if bot.secret:
                ts = int(_time.time())
                payload["timestamp"] = str(ts)
                payload["sign"] = _feishu_sign(bot.secret, ts)
        else:
            # 其他通用 webhook：统一 JSON 文本格式
            payload = {"msg_type": "text", "content": {"text": body_text}, "content_text": text}
        r = httpx.post(url, json=payload, timeout=15)
        body = ""
        try:
            body = r.json().get("msg", "") or str(r.json())[:200]
        except Exception:
            body = r.text[:200]
        if r.status_code != 200:
            return f"HTTP {r.status_code}: {body}"
        if body and ("成功" not in body and "ok" not in body.lower() and body not in ("success",)):
            # 飞书失败返回 {"msg":"failed"} 等
            if bot.platform == "feishu" and body not in ("success",):
                return body
        return ""
    except Exception as e:
        return str(e)


def send_node_to_all_bots(db: Session, node: NotifyNode, trigger: str = "auto") -> int:
    """向所有启用的机器人发送节点通知，写日志，返回成功条数"""
    bots = db.query(NotifyBot).filter(NotifyBot.tenant_id == node.tenant_id, NotifyBot.enabled == True).all()  # noqa: E712
    ok = 0
    for bot in bots:
        text = node_content_for_bot(db, node, bot.id)
        if text is None:
            continue  # 该群对此节点未勾选启用，跳过
        err = send_to_bot(bot, text, title=f"【放假提醒】{node.name}")
        db.add(NotifySendLog(
            tenant_id=node.tenant_id, bot_id=bot.id, bot_name=bot.name, node_id=node.id,
            title=f"{node.name} 放假提醒", content=text,
            status="success" if not err else "failed", error=err or None, trigger=trigger,
        ))
        if not err:
            ok += 1
    db.commit()
    return ok


# ---------- 机器人管理 ----------

@router.get("/bots")
def list_bots(db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    rows = db.query(NotifyBot).filter(NotifyBot.tenant_id == current_user.tenant_id).order_by(NotifyBot.id).all()
    return {"success": True, "data": [
        {"id": r.id, "name": r.name, "platform": r.platform, "webhook_url": r.webhook_url,
         "secret": r.secret, "app_id": r.app_id, "extra": r.extra or {},
         "remark": r.remark, "enabled": r.enabled} for r in rows
    ]}


@router.post("/bots")
def create_bot(payload: BotIn, db: Session = Depends(get_db), current_user: User = Depends(get_current_admin_user)):
    if not payload.name.strip():
        raise HTTPException(400, "名称不能为空")
    if payload.platform == "qq_official":
        # QQ 官方机器人：群 openid 可为空（测试时自动收集）；AppID/AppSecret 必填
        if not (payload.app_id or "").strip() or not (payload.secret or "").strip():
            raise HTTPException(400, "QQ 官方机器人必须填写 AppID 和 AppSecret")
        bot = NotifyBot(
            tenant_id=current_user.tenant_id, name=payload.name.strip(), platform=payload.platform,
            webhook_url=payload.webhook_url.strip(), secret=payload.secret, app_id=payload.app_id,
            extra=payload.extra, remark=payload.remark, enabled=payload.enabled,
        )
        db.add(bot); db.commit(); db.refresh(bot)
        return {"success": True, "data": {"id": bot.id}}
    if not payload.webhook_url.strip():
        raise HTTPException(400, "名称与 webhook 地址不能为空")
    bot = NotifyBot(
        tenant_id=current_user.tenant_id, name=payload.name.strip(), platform=payload.platform,
        webhook_url=payload.webhook_url.strip(), secret=payload.secret, app_id=payload.app_id,
        extra=payload.extra, remark=payload.remark, enabled=payload.enabled,
    )
    db.add(bot)
    db.commit()
    db.refresh(bot)
    return {"success": True, "data": {"id": bot.id}}


@router.put("/bots/{bot_id}")
def update_bot(bot_id: int, payload: BotIn, db: Session = Depends(get_db), current_user: User = Depends(get_current_admin_user)):
    bot = db.query(NotifyBot).filter(NotifyBot.id == bot_id, NotifyBot.tenant_id == current_user.tenant_id).first()
    if not bot:
        raise HTTPException(404, "机器人不存在")
    bot.name, bot.platform = payload.name.strip(), payload.platform
    bot.webhook_url = payload.webhook_url.strip()
    bot.secret, bot.remark, bot.enabled = payload.secret, payload.remark, payload.enabled
    bot.app_id, bot.extra = payload.app_id, payload.extra
    db.commit()
    return {"success": True}


@router.delete("/bots/{bot_id}")
def delete_bot(bot_id: int, db: Session = Depends(get_db), current_user: User = Depends(get_current_admin_user)):
    bot = db.query(NotifyBot).filter(NotifyBot.id == bot_id, NotifyBot.tenant_id == current_user.tenant_id).first()
    if not bot:
        raise HTTPException(404, "机器人不存在")
    db.delete(bot)
    db.commit()
    return {"success": True}


@router.post("/bots/{bot_id}/test")
def test_bot(bot_id: int, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    bot = db.query(NotifyBot).filter(NotifyBot.id == bot_id, NotifyBot.tenant_id == current_user.tenant_id).first()
    if not bot:
        raise HTTPException(404, "机器人不存在")
    if bot.platform == "qq_official" and not (bot.webhook_url or "").strip():
        # 未填群 openid：先验证 AppID/AppSecret，然后轮询等待群里 @机器人 自动收集群 openid
        token = _get_qq_access_token(bot.app_id or "", bot.secret or "")
        if token.startswith("err:"):
            db.add(NotifySendLog(tenant_id=current_user.tenant_id, bot_id=bot.id, bot_name=bot.name,
                                 title="测试消息", content="验证 AppID/AppSecret", status="failed",
                                 error=token[4:], trigger="test"))
            db.commit()
            raise HTTPException(400, token[4:])
        _time.sleep(3)
        for _ in range(20):  # 最多等待约 60 秒
            db.expire(bot)
            db.refresh(bot)
            openid = (bot.webhook_url or "").strip()
            if openid and openid != "pending":
                db.add(NotifySendLog(tenant_id=current_user.tenant_id, bot_id=bot.id, bot_name=bot.name,
                                     title="测试消息", content=f"自动收集到群 openid: {openid}", status="success",
                                     trigger="test"))
                db.commit()
                return {"success": True, "message": f"已自动收集群 openid（{openid}）并记录，可再次点击测试发送消息", "group_openid": openid}
            _time.sleep(3)
        groups = (bot.extra or {}).get("groups") or {}
        db.add(NotifySendLog(tenant_id=current_user.tenant_id, bot_id=bot.id, bot_name=bot.name,
                             title="测试消息", content="AppID/AppSecret 验证通过；等待群 openid 收集超时",
                             status="failed" if not groups else "success",
                             error=None if groups else "60秒内未收到群消息事件", trigger="test"))
        db.commit()
        if groups:
            return {"success": True, "message": f"已收集到 {len(groups)} 个群的 openid，请在编辑中选择或再次测试", "groups": list(groups.keys())}
        raise HTTPException(400, "AppID/AppSecret 验证通过；请在目标群 @机器人 发送任意消息（60 秒内），系统将自动收集群 openid 后重试")
    err = send_to_bot(bot, "这是一条 OA 通知中心的测试消息，收到即表示机器人配置成功。", title="OA 通知中心")
    db.add(NotifySendLog(tenant_id=current_user.tenant_id, bot_id=bot.id, bot_name=bot.name,
                         title="测试消息", content="测试消息", status="success" if not err else "failed",
                         error=err or None, trigger="test"))
    db.commit()
    if err:
        raise HTTPException(400, f"发送失败: {err}")
    return {"success": True, "message": "测试消息已发送"}


# ---------- 模板管理 ----------

@router.get("/templates")
def list_templates(db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    rows = db.query(NotifyTemplate).filter(NotifyTemplate.tenant_id == current_user.tenant_id).order_by(NotifyTemplate.id).all()
    return {"success": True, "data": [{"id": r.id, "name": r.name, "content": r.content, "overrides": r.overrides or {}} for r in rows]}


@router.post("/templates")
def create_template(payload: TemplateIn, db: Session = Depends(get_db), current_user: User = Depends(get_current_admin_user)):
    t = NotifyTemplate(tenant_id=current_user.tenant_id, name=payload.name.strip(), content=payload.content,
                       overrides=payload.overrides or {})
    db.add(t)
    db.commit()
    db.refresh(t)
    return {"success": True, "data": {"id": t.id}}


@router.put("/templates/{tpl_id}")
def update_template(tpl_id: int, payload: TemplateIn, db: Session = Depends(get_db), current_user: User = Depends(get_current_admin_user)):
    t = db.query(NotifyTemplate).filter(NotifyTemplate.id == tpl_id, NotifyTemplate.tenant_id == current_user.tenant_id).first()
    if not t:
        raise HTTPException(404, "模板不存在")
    t.name, t.content = payload.name.strip(), payload.content
    t.overrides = payload.overrides or {}
    db.commit()
    return {"success": True}


@router.delete("/templates/{tpl_id}")
def delete_template(tpl_id: int, db: Session = Depends(get_db), current_user: User = Depends(get_current_admin_user)):
    t = db.query(NotifyTemplate).filter(NotifyTemplate.id == tpl_id, NotifyTemplate.tenant_id == current_user.tenant_id).first()
    if not t:
        raise HTTPException(404, "模板不存在")
    db.delete(t)
    db.commit()
    return {"success": True}


# ---------- 日期节点 ----------

@router.get("/nodes")
def list_nodes(db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    rows = db.query(NotifyNode).filter(NotifyNode.tenant_id == current_user.tenant_id).order_by(NotifyNode.start_date).all()
    return {"success": True, "data": [
        {"id": r.id, "name": r.name, "start_date": r.start_date, "end_date": r.end_date,
         "template_id": r.template_id, "overrides": r.overrides or {}, "enabled": r.enabled,
         "last_sent_cycle": r.last_sent_cycle} for r in rows
    ]}


@router.post("/nodes")
def create_node(payload: NodeIn, db: Session = Depends(get_db), current_user: User = Depends(get_current_admin_user)):
    try:
        date.fromisoformat(payload.start_date)
        date.fromisoformat(payload.end_date)
    except Exception:
        raise HTTPException(400, "日期格式应为 YYYY-MM-DD")
    n = NotifyNode(
        tenant_id=current_user.tenant_id, name=payload.name.strip(),
        start_date=payload.start_date, end_date=payload.end_date,
        template_id=payload.template_id, overrides=payload.overrides or {}, enabled=payload.enabled,
    )
    db.add(n)
    db.commit()
    db.refresh(n)
    return {"success": True, "data": {"id": n.id}}


@router.put("/nodes/{node_id}")
def update_node(node_id: int, payload: NodeIn, db: Session = Depends(get_db), current_user: User = Depends(get_current_admin_user)):
    n = db.query(NotifyNode).filter(NotifyNode.id == node_id, NotifyNode.tenant_id == current_user.tenant_id).first()
    if not n:
        raise HTTPException(404, "节点不存在")
    n.name, n.start_date, n.end_date = payload.name.strip(), payload.start_date, payload.end_date
    n.template_id, n.overrides, n.enabled = payload.template_id, payload.overrides or {}, payload.enabled
    # 日期变化后允许重新自动发送
    if n.last_sent_cycle and n.last_sent_cycle != n.start_date:
        n.last_sent_cycle = None
    db.commit()
    return {"success": True}


@router.delete("/nodes/{node_id}")
def delete_node(node_id: int, db: Session = Depends(get_db), current_user: User = Depends(get_current_admin_user)):
    n = db.query(NotifyNode).filter(NotifyNode.id == node_id, NotifyNode.tenant_id == current_user.tenant_id).first()
    if not n:
        raise HTTPException(404, "节点不存在")
    db.delete(n)
    db.commit()
    return {"success": True}


@router.get("/preview")
def preview_upcoming(db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    """未来三次预发送：取未发送且未过期的前 3 个节点（已发送的不再显示），渲染各群实际将发送的内容"""
    today = date.today().isoformat()
    rows = db.query(NotifyNode).filter(
        NotifyNode.tenant_id == current_user.tenant_id, NotifyNode.enabled == True,  # noqa: E712
        NotifyNode.end_date >= today,
        or_(NotifyNode.last_sent_cycle == None, NotifyNode.last_sent_cycle != NotifyNode.start_date),  # noqa: E711
    ).order_by(NotifyNode.start_date).limit(3).all()
    bots = db.query(NotifyBot).filter(NotifyBot.tenant_id == current_user.tenant_id, NotifyBot.enabled == True).all()  # noqa: E712
    out = []
    for n in rows:
        sd = _as_date(n.start_date)
        send_day = (sd - timedelta(days=1)).isoformat() if sd else n.start_date
        per_bot = []
        for b in bots:
            c = node_content_for_bot(db, n, b.id)
            if c is None:
                continue  # 未勾选启用的群不显示
            per_bot.append({"bot_id": b.id, "bot_name": b.name, "content": c})
        out.append({
            "node_id": n.id, "name": n.name, "start_date": n.start_date, "end_date": n.end_date,
            "send_day": send_day, "sent": n.last_sent_cycle == n.start_date,
            "per_bot": per_bot,
        })
    return {"success": True, "data": out}


@router.post("/nodes/{node_id}/send")
def send_node_now(node_id: int, db: Session = Depends(get_db), current_user: User = Depends(get_current_admin_user)):
    n = db.query(NotifyNode).filter(NotifyNode.id == node_id, NotifyNode.tenant_id == current_user.tenant_id).first()
    if not n:
        raise HTTPException(404, "节点不存在")
    ok = send_node_to_all_bots(db, n, trigger="manual")
    n.last_sent_cycle = n.start_date
    db.commit()
    return {"success": True, "message": f"已发送 {ok} 个群机器人"}


# ---------- 自定义消息 ----------

@router.post("/custom-send")
def custom_send(payload: CustomSendIn, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    if not payload.content.strip():
        raise HTTPException(400, "消息内容不能为空")
    ok, errs = 0, []
    for bid in payload.bot_ids:
        bot = db.query(NotifyBot).filter(NotifyBot.id == bid, NotifyBot.tenant_id == current_user.tenant_id).first()
        if not bot:
            continue
        bot_at_all = bool(payload.at_all and payload.at_all.get(str(bid)))
        if payload.content_type == "html":
            err = send_rich_to_bot(bot, payload.content, title=payload.title or "", at_all=bot_at_all)
        else:
            # 纯文本：飞书/企微/QQ(OneBot) 通过「@所有人」标记由 send_to_bot 转换；QQ官方平台不支持，忽略
            content_for_bot = payload.content
            if bot_at_all and bot.platform != "qq_official":
                content_for_bot = f"@所有人\n{payload.content}"
            err = send_to_bot(bot, content_for_bot, title=payload.title or "")
        db.add(NotifySendLog(tenant_id=current_user.tenant_id, bot_id=bot.id, bot_name=bot.name,
                             title=payload.title or "自定义消息", content=payload.content,
                             status="success" if not err else "failed", error=err or None, trigger="manual"))
        if err:
            errs.append(f"{bot.name}: {err}")
        else:
            ok += 1
    db.commit()
    if errs and not ok:
        raise HTTPException(400, "；".join(errs))
    msg = f"已发送 {ok} 个群机器人"
    if errs:
        msg += f"；{len(errs)} 个失败"
    return {"success": True, "message": msg}


# ---------- 发送记录 ----------

@router.get("/logs")
def list_logs(db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    rows = db.query(NotifySendLog).filter(NotifySendLog.tenant_id == current_user.tenant_id).order_by(
        NotifySendLog.id.desc()).limit(100).all()
    return {"success": True, "data": [
        {"id": r.id, "bot_name": r.bot_name, "node_id": r.node_id, "title": r.title, "content": r.content,
         "status": r.status, "error": r.error, "trigger": r.trigger,
         "sent_at": r.sent_at.strftime("%Y-%m-%d %H:%M:%S") if r.sent_at else None} for r in rows
    ]}


# ---------- 定时任务：日期前一天自动发送 ----------

def notify_holiday_auto_send_job():
    """每天 09:00 检查：节点开始日期前一天 → 自动发送到所有启用的群机器人"""
    from database.database import SessionLocal
    db = SessionLocal()
    try:
        today = date.today()
        tomorrow = (today + timedelta(days=1)).isoformat()
        nodes = db.query(NotifyNode).filter(
            NotifyNode.enabled == True,  # noqa: E712
            NotifyNode.start_date == tomorrow,
        ).all()
        for n in nodes:
            if n.last_sent_cycle == n.start_date:
                continue
            ok = send_node_to_all_bots(db, n, trigger="auto")
            n.last_sent_cycle = n.start_date
            db.commit()
            logger.info(f"休假通知自动发送：{n.name} → 成功 {ok} 个机器人")
    except Exception as e:
        logger.error(f"休假通知自动发送任务失败: {e}")
        db.rollback()
    finally:
        db.close()
