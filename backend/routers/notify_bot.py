"""通知中心机器人：群机器人管理 / 休假通知（模板+日期节点+前一天自动发送）/ 自定义消息 / 发送记录"""
import hashlib
import hmac
import base64
import json
import time as _time
import logging
import re
from datetime import date, datetime, timedelta
from typing import Optional

import httpx
from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel
from sqlalchemy.orm import Session
from sqlalchemy import or_

from database.database import get_db
from models.notify_bot import (
    NotifyBot, NotifyTemplate, NotifyNode, NotifySendLog, NotifyWeekSuppress,
    NotifyFeishuApp, NotifyFeishuContact, NotifyDmLog,
)
from dependencies import get_current_user, get_current_admin_user
from models.user import User
from services import feishu_dm_service as dm_service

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
    send_day: Optional[str] = None    # 实际发送日期（空则默认开始日期前一天；仅周日休息默认周五）
    send_time: Optional[str] = None   # 发送时间点 HH:MM（默认 18:00）


class CustomSendIn(BaseModel):
    bot_ids: list[int]
    title: Optional[str] = None
    content: str
    content_type: Optional[str] = "text"  # text 纯文本 / html 富文本（按平台降级发送）
    at_all: Optional[dict] = None  # 各机器人是否@所有人 {str(bot_id): True}（QQ官方平台不支持，自动忽略）


# ---------- 机器人飞书通知中心：应用私聊 ----------

class DmContactIn(BaseModel):
    name: str
    oa_user_id: Optional[int] = None
    receive_id_type: str = "open_id"  # open_id/user_id/union_id/email/mobile
    receive_id: str = ""
    open_id: Optional[str] = None
    email: Optional[str] = None
    mobile: Optional[str] = None
    remark: Optional[str] = None
    enabled: bool = True


class DmResolveIn(BaseModel):
    mobile: Optional[str] = None
    email: Optional[str] = None


class DmSendIn(BaseModel):
    contact_ids: list[int] = []       # 联系人簿 ID
    oa_user_ids: list[int] = []        # 或直接按 OA 用户发送（需绑定联系人/有邮箱）
    text: str
    title: Optional[str] = None
    scene: str = "manual"              # 业务场景码（其他板块经 HTTP 接入时可传）
    app_config_id: Optional[int] = None  # 指定页面配置的飞书应用 ID；空=租户默认/.env


class DmAppIn(BaseModel):
    name: str
    app_id: str
    app_secret: Optional[str] = None   # 编辑时留空/不传表示不修改原 Secret
    enabled: bool = True
    is_default: bool = False
    remark: Optional[str] = None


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
    """时段转中文文本：
    - 双休：11月28日（周六）到 11月29日（周日）
    - 单休（仅周日休息）：12月5日（周六）上班，12月6日（周日）休息
    - 其他单日只显示一天"""
    try:
        s = _as_date(start_s)
        e = _as_date(end_s)
        if not s or not e:
            return f"{start_s} ~ {end_s}"
        if s == e:
            if s.weekday() == 6:  # 单休：周日休息，前一天周六上班
                sat = s - timedelta(days=1)
                return f"{sat.month}月{sat.day}日（{_WEEK_CN[sat.weekday()]}）上班，{s.month}月{s.day}日（{_WEEK_CN[s.weekday()]}）休息"
            return f"{s.month}月{s.day}日（{_WEEK_CN[s.weekday()]}）"
        return f"{s.month}月{s.day}日（{_WEEK_CN[s.weekday()]}）到 {e.month}月{e.day}日（{_WEEK_CN[e.weekday()]}）休息"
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
        # nth 超出未来时段数量时返回空（不再回退到最后时段，避免"下周"重复显示"本周"内容）
        picked = upcoming[nth - 1:nth]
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
    并清除任何残留标记，保证最终文本不含特殊符号。
    标记解析为空（如 #2 超出未来时段数量）时，若整行只剩标签文字且不含任何日期数字，
    则整行隐藏（如「【下周周末安排】休息」），避免出现没有日期的孤立文案。"""
    if not content:
        return content
    _EMPTY = "\x00"  # 空时段占位符
    def _rep(m):
        txt = _rolling_window_text(db, tenant_id, m.group(1).strip(), (m.group(2) or "").strip(),
                                   ref_date=ref_date, nth=int(m.group(3) or 0))
        return txt or _EMPTY
    out = re.sub(r"【日期时段[:：]([^】@#]+?)(?:@([\d-]{8,10})|#(\d+))?】", _rep, content)
    # 兜底：清除未识别的残留标记（如节点不存在），避免发送内容出现【日期时段:xx@xx】字样
    out = re.sub(r"【日期时段[:：][^】]*】", "", out)
    # 空时段行处理：整行不含日期数字 → 删除整行；否则仅去掉占位符及行首残留标点
    cleaned = []
    for line in out.split("\n"):
        if _EMPTY in line:
            rest = line.replace(_EMPTY, "")
            if not re.search(r"\d", rest):
                continue  # 整行隐藏
            line = re.sub(r"^[,，、;；\s]+", "", rest)
        cleaned.append(line)
    out = "\n".join(cleaned)
    out = re.sub(r"\n{3,}", "\n\n", out)  # 收敛删除行后产生的连续空行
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


# ---------- 大小周自动时段计算 ----------

def _week_monday(d: date) -> date:
    return d - timedelta(days=d.weekday())


def _node_week_type(n: NotifyNode) -> Optional[str]:
    """按时段判断大小周类型：覆盖周六到周日 → double（双休），仅周日（或单日周六）→ single（单休）"""
    s, e = _as_date(n.start_date), _as_date(n.end_date)
    if not s or not e:
        return None
    if s.weekday() == 5 and e >= s + timedelta(days=1):
        return "double"
    if s.weekday() in (5, 6):
        return "single"
    return None


def auto_generate_weekend_nodes(db: Session, tenant_id: int, name: str, weeks: int = 8) -> list:
    """按大小周规则自动计算未来 N 周的周末时段节点。
    锚点：该节点名最近一个周末时段（周六日双休 → double，仅周日 → single），
    从当前周起单休/双休交替生成；已有人工/已发送时段的周跳过；未发送的旧自动时段先清理再重建；
    管理员手动删除过的自动周次（抑制表）不再补回。
    加分布式锁防止多进程/多请求并发执行造成重复数据。"""
    from services.scheduler import acquire_distributed_lock, release_distributed_lock
    lock_key = f"notify_weekend_gen_{tenant_id}_{name}"
    if not acquire_distributed_lock(db, lock_key, timeout_minutes=2):
        return []
    try:
        return _auto_generate_weekend_nodes_locked(db, tenant_id, name, weeks)
    finally:
        release_distributed_lock(db, lock_key)


def _auto_generate_weekend_nodes_locked(db: Session, tenant_id: int, name: str, weeks: int = 8) -> list:
    today = date.today()
    this_monday = _week_monday(today)
    rows = db.query(NotifyNode).filter(
        NotifyNode.tenant_id == tenant_id, NotifyNode.name == name
    ).all()
    if not rows:
        return []
    rows.sort(key=lambda r: r.start_date)
    # 清理历史并发产生的重复自动时段（同名同开始日期的 auto 节点只保留 id 最小的一条）
    seen_start: dict = {}
    for r in rows:
        if r.source == "auto":
            kept = seen_start.get(r.start_date)
            if kept is not None:
                db.delete(r)
                continue
            seen_start[r.start_date] = r
    db.commit()
    rows = db.query(NotifyNode).filter(
        NotifyNode.tenant_id == tenant_id, NotifyNode.name == name
    ).order_by(NotifyNode.start_date).all()
    # 锚点：最近一个能判断类型的周末时段
    anchor, anchor_type = None, None
    for r in reversed(rows):
        t = _node_week_type(r)
        if t:
            anchor, anchor_type = _week_monday(_as_date(r.start_date)), t
            break
    if not anchor:
        return []  # 无周末时段锚点（如春节节点），不做大小周生成
    tpl_id = rows[-1].template_id
    # 管理员删除过的自动周次：不再自动补回
    suppressed = {
        s.week_start for s in db.query(NotifyWeekSuppress).filter(
            NotifyWeekSuppress.tenant_id == tenant_id, NotifyWeekSuppress.name == name
        ).all()
    }
    # 清理未来未发送的自动时段（重新生成）
    for r in rows:
        if (r.source == "auto" and _as_date(r.end_date) and _as_date(r.end_date) >= today
                and (r.last_sent_cycle or "") != r.start_date):
            db.delete(r)
    # 先执行删除再插入，避免同一周期“先 INSERT 后 DELETE”触发唯一约束冲突导致生成失败
    db.flush()
    occupied = []
    for r in rows:
        if (r.source == "auto" and _as_date(r.end_date) and _as_date(r.end_date) >= today
                and (r.last_sent_cycle or "") != r.start_date):
            continue  # 刚被清理的
        s, e = _as_date(r.start_date), _as_date(r.end_date)
        if s and e:
            occupied.append((s, e))
    created = []
    for i in range(weeks):
        monday = this_monday + timedelta(days=7 * i)
        sat = monday + timedelta(days=5)
        sun = monday + timedelta(days=6)
        if sun < today:
            continue  # 本周周末已过去
        if monday.isoformat() in suppressed:
            continue  # 管理员删过该周，不补回
        offset = (monday - anchor).days // 7
        if anchor_type == "double":
            wt = "double" if offset % 2 == 0 else "single"
        else:
            wt = "single" if offset % 2 == 0 else "double"
        s, e = (sat, sun) if wt == "double" else (sun, sun)
        if any(not (e < os_ or s > oe) for os_, oe in occupied):
            continue  # 该周已有时段，跳过（保留人工编辑）
        n = NotifyNode(
            tenant_id=tenant_id, name=name, start_date=s.isoformat(), end_date=e.isoformat(),
            template_id=tpl_id, overrides={}, enabled=True,
            source="auto", week_type=wt, send_time="18:00",
        )
        db.add(n)
        created.append(n)
    try:
        db.commit()
    except Exception as e:
        # 唯一约束兜底：并发场景下另一进程已插入同时段时回滚，保证不产生重复数据
        db.rollback()
        logger.warning(f"大小周时段生成提交冲突（唯一约束保护）: {e}")
    return created


def _auto_recalc(db: Session, tenant_id: int):
    """及时计算：对存在大小周规律（≥2 个周末时段锚点，或最新时段为自动生成）的节点组，
    自动刷新未来八周周末时段，无需手动触发"""
    try:
        rows = db.query(NotifyNode).filter(NotifyNode.tenant_id == tenant_id).all()
        groups: dict = {}
        for r in rows:
            groups.setdefault(r.name, []).append(r)
        for name, lst in groups.items():
            lst.sort(key=lambda r: r.start_date)
            weekend_cnt = sum(1 for r in lst if _node_week_type(r))
            # 排除春节等节假日组（无周末时段锚点 / 仅 1 个周末时段且非自动来源）
            if weekend_cnt >= 2 or (lst and lst[-1].source == "auto" and _node_week_type(lst[-1])):
                auto_generate_weekend_nodes(db, tenant_id, name)
    except Exception as e:
        logger.warning(f"大小周时段自动计算失败: {e}")
        db.rollback()


def _notify_admins(db: Session, tenant_id: int, title: str, content: str, link: str = "sub:notif-holiday"):
    """站内通知推送给管理员（写 notifications 表，工作台可见并可跳转预发送内容）"""
    from sqlalchemy import text as _text
    try:
        admins = db.execute(_text(
            "SELECT id FROM users WHERE tenant_id = :tid "
            "AND role IN ('admin', 'administrator') AND deleted_at IS NULL AND status = 'active'"
        ), {"tid": tenant_id}).fetchall()
        now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        for (uid,) in admins:
            db.execute(_text(
                "INSERT INTO notifications (tenant_id, user_id, type, title, content, link, created_at, updated_at) "
                "VALUES (:tid, :uid, 'warning', :title, :content, :link, :now, :now)"
            ), {"tid": tenant_id, "uid": uid, "title": title, "content": content, "link": link, "now": now})
        db.commit()
    except Exception as e:
        logger.warning(f"管理员站内通知推送失败: {e}")
        db.rollback()


# ---------- 日期节点 ----------

@router.get("/nodes")
def list_nodes(db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    _auto_recalc(db, current_user.tenant_id)  # 及时计算：刷新已开启大小周的节点组未来八周时段
    rows = db.query(NotifyNode).filter(NotifyNode.tenant_id == current_user.tenant_id).order_by(NotifyNode.start_date).all()
    return {"success": True, "data": [
        {"id": r.id, "name": r.name, "start_date": r.start_date, "end_date": r.end_date,
         "template_id": r.template_id, "overrides": r.overrides or {}, "enabled": r.enabled,
         "last_sent_cycle": r.last_sent_cycle, "source": r.source, "week_type": r.week_type,
         "send_day": r.send_day, "send_time": r.send_time or "18:00",
         "need_confirm": bool(r.need_confirm), "confirmed": bool(r.confirmed)} for r in rows
    ]}


@router.post("/nodes")
def create_node(payload: NodeIn, db: Session = Depends(get_db), current_user: User = Depends(get_current_admin_user)):
    try:
        date.fromisoformat(payload.start_date)
        date.fromisoformat(payload.end_date)
        if payload.send_day:
            date.fromisoformat(payload.send_day)
    except Exception:
        raise HTTPException(400, "日期格式应为 YYYY-MM-DD")
    n = NotifyNode(
        tenant_id=current_user.tenant_id, name=payload.name.strip(),
        start_date=payload.start_date, end_date=payload.end_date,
        template_id=payload.template_id, overrides=payload.overrides or {}, enabled=payload.enabled,
        source="manual", send_day=payload.send_day, send_time=payload.send_time or "18:00",
        need_confirm=False, confirmed=False,  # 新增节点按常规周五 18:00 发送；仅修改日期才走确认流程
    )
    db.add(n)
    try:
        db.commit()
    except Exception:
        db.rollback()
        raise HTTPException(400, "该节点名称下已存在相同开始日期的时段，请勿重复添加")
    db.refresh(n)
    return {"success": True, "data": {"id": n.id}}


@router.put("/nodes/{node_id}")
def update_node(node_id: int, payload: NodeIn, db: Session = Depends(get_db), current_user: User = Depends(get_current_admin_user)):
    n = db.query(NotifyNode).filter(NotifyNode.id == node_id, NotifyNode.tenant_id == current_user.tenant_id).first()
    if not n:
        raise HTTPException(404, "节点不存在")
    dates_changed = (n.start_date != payload.start_date or n.end_date != payload.end_date)
    n.name, n.start_date, n.end_date = payload.name.strip(), payload.start_date, payload.end_date
    n.template_id, n.overrides, n.enabled = payload.template_id, payload.overrides or {}, payload.enabled
    n.send_day, n.send_time = payload.send_day, payload.send_time or "18:00"
    # 修改了放假时段 → 走确认流程：管理员确认后于发送日 18:00 自动发送
    if dates_changed:
        n.need_confirm, n.confirmed = True, False
        if n.source == "auto":
            n.source = "manual"  # 人工调整过的自动时段转为手动，避免被自动重算清理/重建
        # 日期变化后允许重新自动发送
        if n.last_sent_cycle and n.last_sent_cycle != n.start_date:
            n.last_sent_cycle = None
        db.commit()
        _notify_admins(db, current_user.tenant_id, "放假时段已修改待确认",
                       f"时段已修改为 {n.start_date} ~ {n.end_date}，请到「通知中心-放假通知」预发送内容中确认。")
    else:
        db.commit()
    return {"success": True}


@router.delete("/nodes/{node_id}")
def delete_node(node_id: int, db: Session = Depends(get_db), current_user: User = Depends(get_current_admin_user)):
    n = db.query(NotifyNode).filter(NotifyNode.id == node_id, NotifyNode.tenant_id == current_user.tenant_id).first()
    if not n:
        raise HTTPException(404, "节点不存在")
    # 删除自动生成的时段时记录被抑制的周次，避免自动重算把刚删的时段又补回来
    if n.source == "auto":
        sd = _as_date(n.start_date)
        if sd:
            ws = _week_monday(sd).isoformat()
            exists = db.query(NotifyWeekSuppress).filter(
                NotifyWeekSuppress.tenant_id == current_user.tenant_id,
                NotifyWeekSuppress.name == n.name, NotifyWeekSuppress.week_start == ws,
            ).first()
            if not exists:
                db.add(NotifyWeekSuppress(tenant_id=current_user.tenant_id, name=n.name, week_start=ws))
    db.delete(n)
    db.commit()
    return {"success": True}


@router.post("/nodes/{node_id}/confirm")
def confirm_node(node_id: int, db: Session = Depends(get_db), current_user: User = Depends(get_current_admin_user)):
    """管理员确认修改后的时段：确认后于发送日 18:00 自动发送"""
    n = db.query(NotifyNode).filter(NotifyNode.id == node_id, NotifyNode.tenant_id == current_user.tenant_id).first()
    if not n:
        raise HTTPException(404, "节点不存在")
    n.need_confirm, n.confirmed = True, True
    db.commit()
    return {"success": True, "message": "已确认，将在发送日 18:00 自动发送"}


def _effective_send_day(n: NotifyNode) -> str:
    """实际发送日：
    - 手动指定 send_day 时优先使用；
    - 否则默认为开始日期前一天；
    - 「仅周日休息」的单休周末（开始=结束且为周日）提前到周五（周日前两天）发送。"""
    if n.send_day:
        return n.send_day
    sd = _as_date(n.start_date)
    if not sd:
        return n.start_date
    ed = _as_date(n.end_date)
    if sd == ed and sd.weekday() == 6:  # 仅周日休息的周末 → 周五 18:00 通知
        return (sd - timedelta(days=2)).isoformat()
    return (sd - timedelta(days=1)).isoformat()


def _build_preview_rows(db: Session, tenant_id: int, limit: int = 4) -> list:
    """未来四周预发送内容：未发送且未过期的前 N 个节点，含发送日/周几/发送时间/确认状态"""
    today = date.today().isoformat()
    rows = db.query(NotifyNode).filter(
        NotifyNode.tenant_id == tenant_id, NotifyNode.enabled == True,  # noqa: E712
        NotifyNode.end_date >= today,
        or_(NotifyNode.last_sent_cycle == None, NotifyNode.last_sent_cycle != NotifyNode.start_date),  # noqa: E711
    ).order_by(NotifyNode.start_date).limit(limit).all()
    bots = db.query(NotifyBot).filter(NotifyBot.tenant_id == tenant_id, NotifyBot.enabled == True).all()  # noqa: E712
    out = []
    for n in rows:
        send_day = _effective_send_day(n)
        sdd = _as_date(send_day)
        weekday = _WEEK_CN[sdd.weekday()] if sdd else ""
        send_time = n.send_time or "18:00"
        per_bot = []
        for b in bots:
            c = node_content_for_bot(db, n, b.id)
            if c is None:
                continue  # 未勾选启用的群不显示
            per_bot.append({"bot_id": b.id, "bot_name": b.name, "content": c})
        out.append({
            "node_id": n.id, "name": n.name, "start_date": n.start_date, "end_date": n.end_date,
            "send_day": send_day, "weekday": weekday, "send_time": send_time,
            "send_label": f"{send_day}（{weekday}）{send_time}",
            "mode": "confirm" if n.need_confirm else "regular",
            "need_confirm": bool(n.need_confirm), "confirmed": bool(n.confirmed),
            "sent": n.last_sent_cycle == n.start_date,
            "per_bot": per_bot,
        })
    return out


@router.get("/preview")
def preview_upcoming(db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    """未来四周预发送：显示发送日（周几/几点），改动过的时段需管理员确认后才发送"""
    _auto_recalc(db, current_user.tenant_id)  # 及时计算：刷新已开启大小周的节点组
    return {"success": True, "data": _build_preview_rows(db, current_user.tenant_id, limit=4)}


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


# ==================== 机器人飞书通知中心：应用私聊 ====================
# 与上面的「群机器人 webhook」不同，这里使用飞书自建应用（FEISHU_NOTIFY_APP_ID/SECRET）
# 以机器人身份私发消息给飞书联系人；其他业务板块既可调用本组 HTTP 接口，
# 也可直接在 Python 中调用 services.feishu_dm_service.send_dm_to_oausers / send_to_contacts。

def _dm_contact_dict(r: NotifyFeishuContact, oa_name: Optional[str] = None) -> dict:
    return {
        "id": r.id, "name": r.name, "oa_user_id": r.oa_user_id, "oa_name": oa_name,
        "receive_id_type": r.receive_id_type, "receive_id": r.receive_id,
        "open_id": r.open_id, "email": r.email, "mobile": r.mobile,
        "remark": r.remark, "enabled": bool(r.enabled),
        "updated_at": r.updated_at.strftime("%Y-%m-%d %H:%M:%S") if r.updated_at else None,
    }


def _dm_log_dict(r: NotifyDmLog) -> dict:
    return {
        "id": r.id, "scene": r.scene, "trigger": r.trigger,
        "sender_id": r.sender_id, "sender_name": r.sender_name,
        "contact_id": r.contact_id, "oa_user_id": r.oa_user_id,
        "recipient_name": r.recipient_name,
        "receive_id_type": r.receive_id_type, "receive_id": r.receive_id,
        "title": r.title, "content": r.content,
        "feishu_message_id": r.feishu_message_id,
        "status": r.status, "error": r.error,
        "created_at": r.created_at.strftime("%Y-%m-%d %H:%M:%S") if r.created_at else None,
    }


def _dm_app_dict(r: NotifyFeishuApp) -> dict:
    return {
        "id": r.id, "name": r.name, "app_id": r.app_id,
        "app_id_masked": dm_service.mask_app_id(r.app_id),
        "has_secret": bool(r.app_secret),
        "secret_masked": dm_service.mask_secret(r.app_secret or ""),
        "enabled": bool(r.enabled), "is_default": bool(r.is_default),
        "remark": r.remark,
        "updated_at": r.updated_at.strftime("%Y-%m-%d %H:%M:%S") if r.updated_at else None,
    }


def _ensure_single_default(db: Session, tenant_id: int, default_id: int) -> None:
    """保证租户内至多一个默认私发应用：把其他应用的默认标记清掉"""
    db.query(NotifyFeishuApp).filter(
        NotifyFeishuApp.tenant_id == tenant_id,
        NotifyFeishuApp.id != default_id,
        NotifyFeishuApp.is_default == True,  # noqa: E712
    ).update({NotifyFeishuApp.is_default: False}, synchronize_session=False)


@router.get("/feishu-dm/config")
def dm_config(db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    """当前生效的私聊应用配置状态（不返回 Secret）：页面默认应用优先，其次 .env"""
    creds = dm_service.get_tenant_creds(db, current_user.tenant_id)
    return {"success": True, "data": {
        "configured": bool(creds),
        "app_id": creds.app_id,
        "app_id_masked": dm_service.mask_app_id(creds.app_id),
        # db=页面配置应用 / env_notify=.env 通知专用 / env_default=.env 全局飞书应用
        "source": creds.source,
        "credential_source": creds.source,  # 兼容旧字段名
        "app_config_id": creds.app_pk,
        "app_name": creds.name,
    }}


@router.get("/feishu-dm/apps")
def dm_list_apps(db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    """页面配置的飞书应用列表（Secret 不回显，仅给后 4 位掩码）"""
    rows = db.query(NotifyFeishuApp).filter(
        NotifyFeishuApp.tenant_id == current_user.tenant_id
    ).order_by(NotifyFeishuApp.is_default.desc(), NotifyFeishuApp.id.asc()).all()
    return {"success": True, "data": [_dm_app_dict(r) for r in rows]}


@router.post("/feishu-dm/apps/import-env")
def dm_import_env_app(db: Session = Depends(get_db),
                      current_user: User = Depends(get_current_admin_user)):
    """把服务器 .env 中配置的飞书应用一键保存到页面应用列表（同 app_id 幂等）"""
    env = dm_service.get_env_creds()
    if not env:
        raise HTTPException(400, "服务器 .env 未配置飞书应用（FEISHU_NOTIFY_APP_ID/SECRET 或 FEISHU_APP_ID/SECRET）")
    tenant_id = current_user.tenant_id
    existed = db.query(NotifyFeishuApp).filter(
        NotifyFeishuApp.tenant_id == tenant_id,
        NotifyFeishuApp.app_id == env.app_id,
    ).first()
    if existed:
        has_default = db.query(NotifyFeishuApp).filter(
            NotifyFeishuApp.tenant_id == tenant_id,
            NotifyFeishuApp.is_default == True,  # noqa: E712
        ).first()
        if not has_default:
            existed.is_default = True
            db.commit()
        return {"success": True, "message": f"该应用已在配置列表中（ID {existed.id}）",
                "data": {"id": existed.id, "existed": True}}
    has_any = db.query(NotifyFeishuApp).filter(NotifyFeishuApp.tenant_id == tenant_id).first()
    row = NotifyFeishuApp(
        tenant_id=tenant_id, name="通知机器人（导入自服务器配置）",
        app_id=env.app_id, app_secret=env.app_secret, enabled=True,
        is_default=not has_any, remark="由服务器 .env 配置导入",
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return {"success": True, "message": "已导入服务器应用配置，可在列表中编辑名称或设为默认",
            "data": {"id": row.id, "existed": False}}


@router.post("/feishu-dm/apps")
def dm_create_app(payload: DmAppIn, db: Session = Depends(get_db),
                  current_user: User = Depends(get_current_admin_user)):
    name = payload.name.strip()
    app_id = payload.app_id.strip()
    app_secret = (payload.app_secret or "").strip()
    if not name:
        raise HTTPException(400, "应用名称不能为空")
    if not app_id:
        raise HTTPException(400, "App ID 不能为空（cli_ 开头）")
    if not app_secret:
        raise HTTPException(400, "新建应用必须填写 App Secret")
    tenant_id = current_user.tenant_id
    want_default = bool(payload.is_default) or not db.query(NotifyFeishuApp).filter(
        NotifyFeishuApp.tenant_id == tenant_id).first()
    row = NotifyFeishuApp(
        tenant_id=tenant_id, name=name, app_id=app_id, app_secret=app_secret,
        enabled=payload.enabled, is_default=want_default,
        remark=(payload.remark or "").strip() or None,
    )
    db.add(row)
    db.flush()
    if want_default:
        _ensure_single_default(db, tenant_id, row.id)
    db.commit()
    db.refresh(row)
    return {"success": True, "data": {"id": row.id}}


@router.put("/feishu-dm/apps/{app_pk}")
def dm_update_app(app_pk: int, payload: DmAppIn, db: Session = Depends(get_db),
                  current_user: User = Depends(get_current_admin_user)):
    row = db.query(NotifyFeishuApp).filter(
        NotifyFeishuApp.id == app_pk, NotifyFeishuApp.tenant_id == current_user.tenant_id
    ).first()
    if not row:
        raise HTTPException(404, "飞书应用不存在")
    name = payload.name.strip()
    app_id = payload.app_id.strip()
    if not name:
        raise HTTPException(400, "应用名称不能为空")
    if not app_id:
        raise HTTPException(400, "App ID 不能为空")
    row.name, row.app_id = name, app_id
    secret = (payload.app_secret or "").strip()
    if secret:  # 留空表示不修改原 Secret
        row.app_secret = secret
    row.enabled = payload.enabled
    row.remark = (payload.remark or "").strip() or None
    if payload.is_default:
        row.is_default = True
        _ensure_single_default(db, current_user.tenant_id, row.id)
    else:
        row.is_default = False
    db.commit()
    return {"success": True}


@router.delete("/feishu-dm/apps/{app_pk}")
def dm_delete_app(app_pk: int, db: Session = Depends(get_db),
                  current_user: User = Depends(get_current_admin_user)):
    row = db.query(NotifyFeishuApp).filter(
        NotifyFeishuApp.id == app_pk, NotifyFeishuApp.tenant_id == current_user.tenant_id
    ).first()
    if not row:
        raise HTTPException(404, "飞书应用不存在")
    was_default = bool(row.is_default)
    db.delete(row)
    db.flush()
    # 删除的是默认应用时，把最早的剩余启用应用提升为默认，避免无默认可用
    if was_default:
        nxt = db.query(NotifyFeishuApp).filter(
            NotifyFeishuApp.tenant_id == current_user.tenant_id,
            NotifyFeishuApp.enabled == True,  # noqa: E712
        ).order_by(NotifyFeishuApp.id.asc()).first()
        if nxt:
            nxt.is_default = True
    db.commit()
    return {"success": True}


@router.post("/feishu-dm/apps/{app_pk}/test")
def dm_test_app(app_pk: int, db: Session = Depends(get_db),
                current_user: User = Depends(get_current_user)):
    """对指定页面应用做连通性检测（换 token + 读机器人信息，不发送消息）"""
    row = db.query(NotifyFeishuApp).filter(
        NotifyFeishuApp.id == app_pk, NotifyFeishuApp.tenant_id == current_user.tenant_id
    ).first()
    if not row:
        raise HTTPException(404, "飞书应用不存在")
    try:
        creds = dm_service.get_tenant_creds(db, current_user.tenant_id, app_pk)
        dm_service.get_tenant_access_token(creds)
        bot = dm_service.get_bot_info(creds)
    except dm_service.FeishuDmError as e:
        raise HTTPException(400, str(e))
    name = bot.get("app_name") or "未命名机器人"
    return {"success": True, "message": f"「{row.name}」连接正常，机器人：{name}",
            "data": {"app_name": bot.get("app_name"), "open_id": bot.get("open_id"), "active": bot.get("active")}}


@router.post("/feishu-dm/test")
def dm_test(app_config_id: Optional[int] = None, db: Session = Depends(get_db),
            current_user: User = Depends(get_current_user)):
    """连通性检测：换取 tenant_access_token 并读取机器人信息（不发送消息）"""
    try:
        creds = dm_service.get_tenant_creds(db, current_user.tenant_id, app_config_id)
        dm_service.get_tenant_access_token(creds)
        bot = dm_service.get_bot_info(creds)
    except dm_service.FeishuDmError as e:
        raise HTTPException(400, str(e))
    name = bot.get("app_name") or "未命名机器人"
    return {"success": True, "message": f"连接正常，机器人：{name}",
            "data": {"app_name": bot.get("app_name"), "open_id": bot.get("open_id"),
                     "active": bot.get("active"), "source": creds.source, "app_config_id": creds.app_pk}}


@router.get("/feishu-dm/oa-users")
def dm_oa_users(db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    """本租户 OA 用户简表（联系人绑定 / 按 OA 用户发送时选择）"""
    rows = db.query(User).filter(
        User.tenant_id == current_user.tenant_id, User.status == "active"
    ).order_by(User.id.asc()).limit(1000).all()
    return {"success": True, "data": [
        {"id": u.id, "username": u.username, "nickname": u.nickname, "email": u.email} for u in rows
    ]}


@router.get("/feishu-dm/contacts")
def dm_list_contacts(db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    rows = db.query(NotifyFeishuContact).filter(
        NotifyFeishuContact.tenant_id == current_user.tenant_id
    ).order_by(NotifyFeishuContact.enabled.desc(), NotifyFeishuContact.id.desc()).all()
    oa_ids = {r.oa_user_id for r in rows if r.oa_user_id}
    oa_map: dict = {}
    if oa_ids:
        for u in db.query(User).filter(User.id.in_(oa_ids)).all():
            oa_map[u.id] = u.nickname or u.username
    return {"success": True, "data": [_dm_contact_dict(r, oa_map.get(r.oa_user_id)) for r in rows]}


@router.post("/feishu-dm/contacts")
def dm_create_contact(payload: DmContactIn, db: Session = Depends(get_db),
                      current_user: User = Depends(get_current_admin_user)):
    name = payload.name.strip()
    if not name:
        raise HTTPException(400, "联系人名称不能为空")
    receive_id_type = payload.receive_id_type if payload.receive_id_type in dm_service.RECEIVE_ID_TYPES else "open_id"
    receive_id = (payload.receive_id or "").strip()
    open_id = (payload.open_id or "").strip()
    # 选了 open_id 类型但只填了 receive_id 时同步冗余字段，方便后续按 OA 用户解析
    if receive_id_type == "open_id" and not open_id:
        open_id = receive_id
    if not receive_id and open_id:
        receive_id, receive_id_type = open_id, "open_id"
    if not receive_id:
        raise HTTPException(400, "请填写接收目标（open_id / 邮箱 / 手机号），或先用手机号邮箱解析")
    row = NotifyFeishuContact(
        tenant_id=current_user.tenant_id, name=name, oa_user_id=payload.oa_user_id,
        receive_id_type=receive_id_type, receive_id=receive_id, open_id=open_id or None,
        email=(payload.email or "").strip() or None, mobile=(payload.mobile or "").strip() or None,
        remark=(payload.remark or "").strip() or None, enabled=payload.enabled,
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return {"success": True, "data": {"id": row.id}}


@router.put("/feishu-dm/contacts/{contact_id}")
def dm_update_contact(contact_id: int, payload: DmContactIn, db: Session = Depends(get_db),
                      current_user: User = Depends(get_current_admin_user)):
    row = db.query(NotifyFeishuContact).filter(
        NotifyFeishuContact.id == contact_id, NotifyFeishuContact.tenant_id == current_user.tenant_id
    ).first()
    if not row:
        raise HTTPException(404, "联系人不存在")
    receive_id_type = payload.receive_id_type if payload.receive_id_type in dm_service.RECEIVE_ID_TYPES else "open_id"
    receive_id = (payload.receive_id or "").strip()
    open_id = (payload.open_id or "").strip()
    if receive_id_type == "open_id" and not open_id:
        open_id = receive_id
    if not receive_id and open_id:
        receive_id, receive_id_type = open_id, "open_id"
    if not receive_id:
        raise HTTPException(400, "接收目标不能为空")
    row.name = payload.name.strip()
    row.oa_user_id = payload.oa_user_id
    row.receive_id_type, row.receive_id = receive_id_type, receive_id
    row.open_id = open_id or None
    row.email = (payload.email or "").strip() or None
    row.mobile = (payload.mobile or "").strip() or None
    row.remark = (payload.remark or "").strip() or None
    row.enabled = payload.enabled
    db.commit()
    return {"success": True}


@router.delete("/feishu-dm/contacts/{contact_id}")
def dm_delete_contact(contact_id: int, db: Session = Depends(get_db),
                      current_user: User = Depends(get_current_admin_user)):
    row = db.query(NotifyFeishuContact).filter(
        NotifyFeishuContact.id == contact_id, NotifyFeishuContact.tenant_id == current_user.tenant_id
    ).first()
    if not row:
        raise HTTPException(404, "联系人不存在")
    db.delete(row)
    db.commit()
    return {"success": True}


@router.post("/feishu-dm/resolve")
def dm_resolve_id(payload: DmResolveIn, db: Session = Depends(get_db),
                  current_user: User = Depends(get_current_user)):
    """用手机号/邮箱查询飞书 open_id（不写库，前端确认后随联系人保存）"""
    mobile = (payload.mobile or "").strip()
    email = (payload.email or "").strip()
    if not mobile and not email:
        raise HTTPException(400, "请填写手机号或邮箱")
    try:
        creds = dm_service.get_tenant_creds(db, current_user.tenant_id)
        items = dm_service.resolve_open_id(mobiles=[mobile] if mobile else None,
                                           emails=[email] if email else None, creds=creds)
    except dm_service.FeishuDmError as e:
        raise HTTPException(400, str(e))
    matched = []
    for it in items:
        oid = it.get("open_id") or it.get("user_id")
        if oid:
            matched.append({
                "open_id": oid, "mobile": it.get("mobile"), "email": it.get("email"),
                "status": it.get("status"),
            })
    return {"success": True, "data": matched,
            "message": "查询到 %d 个匹配账号" % len(matched) if matched else "未查询到匹配账号（可能未开通权限或对方不在应用可见范围）"}


@router.post("/feishu-dm/send")
def dm_send(payload: DmSendIn, db: Session = Depends(get_db),
            current_user: User = Depends(get_current_user)):
    """手动/跨板块 HTTP 私发入口：支持联系人簿 ID 与 OA 用户 ID 混发，逐人写发送记录"""
    text = (payload.text or "").strip()
    if not text:
        raise HTTPException(400, "消息内容不能为空")
    if not payload.contact_ids and not payload.oa_user_ids:
        raise HTTPException(400, "请选择至少一个收件人")
    sender_name = current_user.nickname or current_user.username
    try:
        creds = dm_service.get_tenant_creds(db, current_user.tenant_id, payload.app_config_id)
    except dm_service.FeishuDmError as e:
        raise HTTPException(400, str(e))
    results: list = []
    ok = failed = 0
    if payload.contact_ids:
        r1 = dm_service.send_to_contacts(
            db, current_user.tenant_id, payload.contact_ids, text,
            title=(payload.title or None), scene=(payload.scene or "manual"), trigger="manual",
            sender_id=current_user.id, sender_name=sender_name, creds=creds)
        ok += r1["ok"]; failed += r1["failed"]; results.extend(r1["results"])
    if payload.oa_user_ids:
        r2 = dm_service.send_dm_to_oausers(
            db, current_user.tenant_id, payload.oa_user_ids, text,
            title=(payload.title or None), scene=(payload.scene or "manual"), trigger="manual",
            sender_name=sender_name, creds=creds)
        ok += r2["ok"]; failed += r2["failed"]; results.extend(r2["results"])
    if ok == 0:
        first_err = next((x.get("error") for x in results if x.get("error")), "全部收件人发送失败")
        raise HTTPException(400, first_err)
    msg = f"已提交 {ok + failed} 人：成功 {ok} 人"
    if failed:
        msg += f"，失败 {failed} 人（详见发送记录）"
    return {"success": True, "message": msg, "data": {"ok": ok, "failed": failed, "results": results}}


@router.get("/feishu-dm/logs")
def dm_logs(scene: Optional[str] = None, limit: int = 100, db: Session = Depends(get_db),
            current_user: User = Depends(get_current_user)):
    q = db.query(NotifyDmLog).filter(NotifyDmLog.tenant_id == current_user.tenant_id)
    if scene:
        q = q.filter(NotifyDmLog.scene == scene)
    rows = q.order_by(NotifyDmLog.id.desc()).limit(max(1, min(limit, 300))).all()
    return {"success": True, "data": [_dm_log_dict(r) for r in rows]}


# ---------- 定时任务：周五 18:00 常规发送 / 确认后发送日 18:00 发送 / 每 28 天推送管理员 ----------

def _claim_node(db: Session, node_id: int, start_date: str) -> bool:
    """原子抢占发送权（last_sent_cycle 仍为旧值时才置为目标值），
    即使多个后端进程同时挂了调度器，也只有一个进程真正发送，避免重复推送"""
    from sqlalchemy import update
    claimed = db.execute(
        update(NotifyNode)
        .where(NotifyNode.id == node_id,
               or_(NotifyNode.last_sent_cycle == None,  # noqa: E711
                   NotifyNode.last_sent_cycle != start_date))
        .values(last_sent_cycle=start_date)
    ).rowcount
    db.commit()
    return bool(claimed)


def _try_send_nodes(db: Session, nodes: list, trigger: str):
    """逐个抢占并发送节点（发送失败回滚抢占标记，下个触发点还能重试）"""
    for n in nodes:
        if not _claim_node(db, n.id, n.start_date):
            continue
        try:
            ok = send_node_to_all_bots(db, n, trigger=trigger)
            logger.info(f"休假通知自动发送：{n.name} {n.start_date}~{n.end_date} → 成功 {ok} 个机器人")
        except Exception as e:
            n.last_sent_cycle = None
            db.commit()
            logger.error(f"休假通知自动发送失败（节点 {n.id} {n.name}）: {e}")


def notify_holiday_friday_send_job():
    """每周五 18:00：常规安排（未被修改、无需确认）的节点，向未来 7 天内开始的时段直接发送到群"""
    from database.database import SessionLocal
    db = SessionLocal()
    try:
        today = date.today().isoformat()
        horizon = (date.today() + timedelta(days=7)).isoformat()
        nodes = db.query(NotifyNode).filter(
            NotifyNode.enabled == True,  # noqa: E712
            NotifyNode.start_date >= today,
            NotifyNode.start_date <= horizon,
            or_(NotifyNode.need_confirm == None, NotifyNode.need_confirm == False),  # noqa: E711,E712
        ).order_by(NotifyNode.start_date).all()
        _try_send_nodes(db, nodes, trigger="auto")
    except Exception as e:
        logger.error(f"休假通知周五常规发送任务失败: {e}")
        db.rollback()
    finally:
        db.close()


def notify_holiday_confirmed_send_job():
    """每天 18:00：修改后已确认的节点，到达发送日（默认开始日期前一天；仅周日休息默认周五）18:00 自动发送。
    若发送日当天因服务未启动等原因错过，在假期结束前会补发一次。"""
    from database.database import SessionLocal
    db = SessionLocal()
    try:
        today = date.today().isoformat()
        rows = db.query(NotifyNode).filter(
            NotifyNode.enabled == True,  # noqa: E712
            NotifyNode.need_confirm == True,  # noqa: E712
            NotifyNode.confirmed == True,  # noqa: E712
        ).all()
        nodes = [
            n for n in rows
            if (n.last_sent_cycle or "") != n.start_date
            and _effective_send_day(n) <= today <= n.end_date
        ]
        _try_send_nodes(db, nodes, trigger="auto")
    except Exception as e:
        logger.error(f"休假通知确认后发送任务失败: {e}")
        db.rollback()
    finally:
        db.close()


def notify_holiday_push_admin_job():
    """每 28 天：把接下来四周要发送的内容推送给管理员（工作台展示，点击查看跳转预发送内容）"""
    from database.database import SessionLocal
    from sqlalchemy import text as _text
    db = SessionLocal()
    try:
        tenant_ids = [t[0] for t in db.query(NotifyNode.tenant_id).distinct().all()]
        for tid in tenant_ids:
            try:
                _auto_recalc(db, tid)
                rows = _build_preview_rows(db, tid, limit=4)
                if not rows:
                    continue
                lines = [f"{r['start_date']} ~ {r['end_date']} → {r['send_label']} 发送"
                         + ("（待确认）" if r["need_confirm"] and not r["confirmed"] else "")
                         for r in rows]
                content = "接下来四周休假通知发送安排：\n" + "\n".join(lines) + "\n\n点击查看进入预发送内容。"
                _notify_admins(db, tid, "休假通知未来四周发送安排", content)
            except Exception as e:
                logger.error(f"28 天推送管理员失败（租户 {tid}）: {e}")
                db.rollback()
    except Exception as e:
        logger.error(f"休假通知推送管理员任务失败: {e}")
    finally:
        db.close()
