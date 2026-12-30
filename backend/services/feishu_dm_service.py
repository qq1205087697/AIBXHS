"""机器人飞书通知中心 · 飞书私聊服务（专用自建应用）

职责：
- 专用应用 tenant_access_token 获取与进程内缓存（凭证见 .env: FEISHU_NOTIFY_APP_ID/SECRET，
  未配置时回退 FEISHU_APP_ID/SECRET）；
- 手机号 / 邮箱通过通讯录接口解析 open_id；
- 以机器人身份给飞书联系人私发文本消息（im/v1/messages）；
- 所有发送（含失败、业务板块自动触发）写 notify_dm_logs 留痕；
- 对其他业务板块提供可直接调用的同步函数（FastAPI 同步路由、定时任务、脚本均可）。

其他板块接入示例：

    from database.database import SessionLocal
    from services.feishu_dm_service import send_dm_to_oausers

    db = SessionLocal()
    try:
        send_dm_to_oausers(
            db, tenant_id=1, user_ids=[12, 18],
            text="【请假待审批】张三 的请假单等待处理",
            scene="leave_approve",   # 业务场景码，会显示在通知中心发送记录
        )
    finally:
        db.close()

注意：飞书应用需在开放平台开通「以应用身份发送消息 im:message」权限，
并把收件人加入应用「可用范围」；收件人未在可用范围时接口返回
230002/230020 等错误，本服务会把错误写入发送记录。
"""
from __future__ import annotations

import json
import logging
import threading
import time
from typing import Any, Dict, Iterable, List, Optional

import httpx

from config import get_settings
from models.notify_bot import NotifyDmLog, NotifyFeishuApp, NotifyFeishuContact
from models.user import User

logger = logging.getLogger(__name__)

FEISHU_API_BASE = "https://open.feishu.cn/open-apis"

# tenant_access_token 按 app_id 缓存：{app_id: {"token": str, "expires": float}}
_token_cache: Dict[str, Dict[str, Any]] = {}
_token_lock = threading.Lock()

# receive_id_type 合法值（飞书 IM 发送接口）
RECEIVE_ID_TYPES = ("open_id", "union_id", "user_id", "email", "chat_id")


class FeishuDmError(RuntimeError):
    """飞书接口业务错误（HTTP 可达但 code != 0，或凭证/参数缺失）"""

    def __init__(self, message: str, code: Optional[int] = None):
        super().__init__(message)
        self.code = code


# ---------- 凭证与 token ----------

def get_credentials() -> tuple[str, str, str]:
    """返回 (app_id, app_secret, 来源)。

    优先通知中心专用应用 FEISHU_NOTIFY_APP_ID/SECRET；
    缺省回退全局 FEISHU_APP_ID/SECRET（兼容单应用环境）。
    """
    s = get_settings()
    app_id = (s.FEISHU_NOTIFY_APP_ID or "").strip()
    app_secret = (s.FEISHU_NOTIFY_APP_SECRET or "").strip()
    if app_id and app_secret:
        return app_id, app_secret, "notify"
    return (s.FEISHU_APP_ID or "").strip(), (s.FEISHU_APP_SECRET or "").strip(), "default"


def mask_app_id(app_id: str) -> str:
    """cli_aba27a5a2e7a1d14 → cli_aba****1d14（接口/页面展示用，不暴露完整应用标识）"""
    if not app_id:
        return ""
    if len(app_id) <= 10:
        return app_id[:3] + "****"
    return f"{app_id[:7]}****{app_id[-4:]}"


def mask_secret(secret: str) -> str:
    """App Secret 只回显后 4 位：****ab12"""
    secret = secret or ""
    if not secret:
        return ""
    if len(secret) <= 4:
        return "****"
    return "****" + secret[-4:]


class DmCreds:
    """一次请求/发送使用的飞书应用凭证（tenant_access_token 按 app_id 缓存）"""

    __slots__ = ("app_id", "app_secret", "source", "app_pk", "name")

    def __init__(self, app_id: str, app_secret: str, *, source: str = "env",
                 app_pk: Optional[int] = None, name: Optional[str] = None):
        self.app_id = (app_id or "").strip()
        self.app_secret = (app_secret or "").strip()
        # source: db=页面配置应用 / env_notify=.env 专用 / env_default=.env 全局回退
        self.source = source
        self.app_pk = app_pk      # notify_feishu_apps.id（DB 应用时）
        self.name = name

    def __bool__(self) -> bool:
        return bool(self.app_id and self.app_secret)


def get_env_creds() -> DmCreds:
    """从 .env 读取凭证（通知专用应用优先，回退全局应用）"""
    app_id, app_secret, source = get_credentials()
    return DmCreds(app_id, app_secret,
                   source="env_notify" if source == "notify" else "env_default")


def get_tenant_creds(db, tenant_id: int, app_pk: Optional[int] = None) -> DmCreds:
    """解析租户当前使用的飞书应用凭证。

    优先级：显式指定的页面应用（app_pk）→ 租户默认启用应用 → 最早创建的启用应用
    → .env 凭证（FEISHU_NOTIFY_* 再回退 FEISHU_*）。
    """
    if app_pk:
        row = db.query(NotifyFeishuApp).filter(
            NotifyFeishuApp.id == int(app_pk),
            NotifyFeishuApp.tenant_id == tenant_id,
        ).first()
        if not row:
            raise FeishuDmError("指定的飞书应用不存在或不属于当前租户")
        return DmCreds(row.app_id, row.app_secret, source="db", app_pk=row.id, name=row.name)

    row = db.query(NotifyFeishuApp).filter(
        NotifyFeishuApp.tenant_id == tenant_id,
        NotifyFeishuApp.enabled == True,  # noqa: E712
        NotifyFeishuApp.is_default == True,  # noqa: E712
    ).order_by(NotifyFeishuApp.id.asc()).first()
    if not row:
        row = db.query(NotifyFeishuApp).filter(
            NotifyFeishuApp.tenant_id == tenant_id,
            NotifyFeishuApp.enabled == True,  # noqa: E712
        ).order_by(NotifyFeishuApp.id.asc()).first()
    if row:
        return DmCreds(row.app_id, row.app_secret, source="db", app_pk=row.id, name=row.name)
    return get_env_creds()


def _as_creds(creds: Optional[Any]) -> DmCreds:
    if creds is None:
        return get_env_creds()
    if isinstance(creds, DmCreds):
        return creds
    # 兼容 (app_id, app_secret) 元组
    if isinstance(creds, (tuple, list)) and len(creds) >= 2:
        return DmCreds(str(creds[0]), str(creds[1]))
    raise FeishuDmError("无效的飞书应用凭证")


def get_tenant_access_token(creds: Optional[Any] = None, force_refresh: bool = False) -> str:
    """获取 tenant_access_token（按 app_id 缓存，提前 5 分钟过期）。失败抛 FeishuDmError。"""
    c = _as_creds(creds)
    if not c:
        raise FeishuDmError("未配置飞书应用凭证：请在「机器人飞书通知中心 · 应用配置」中填写，"
                            "或在后端 .env 配置 FEISHU_NOTIFY_APP_ID/SECRET")
    app_id, app_secret = c.app_id, c.app_secret

    now = time.time()
    cached = _token_cache.get(app_id)
    if not force_refresh and cached and cached.get("token") and now < float(cached.get("expires", 0)) - 300:
        return str(cached["token"])

    with _token_lock:
        cached = _token_cache.get(app_id)
        if not force_refresh and cached and cached.get("token") and now < float(cached.get("expires", 0)) - 300:
            return str(cached["token"])
        try:
            resp = httpx.post(
                f"{FEISHU_API_BASE}/auth/v3/tenant_access_token/internal",
                json={"app_id": app_id, "app_secret": app_secret},
                timeout=15,
            )
            data = resp.json()
        except Exception as e:  # noqa: BLE001 网络/JSON 异常统一成业务错误
            raise FeishuDmError(f"获取 tenant_access_token 网络异常: {e}") from e
        if data.get("code") != 0 or not data.get("tenant_access_token"):
            raise FeishuDmError(
                f"获取 tenant_access_token 失败: code={data.get('code')} msg={data.get('msg')}",
                code=data.get("code"),
            )
        token = str(data["tenant_access_token"])
        _token_cache[app_id] = {"token": token, "expires": now + int(data.get("expire", 7200))}
        return token


def _authorized_request(method: str, path: str, creds: Optional[Any] = None, *,
                        params: Optional[dict] = None,
                        json_body: Optional[dict] = None, retry_token: bool = True) -> dict:
    """带 token 的飞书 OpenAPI 请求；token 失效（99991663 等）时强制刷新一次重试。

    返回飞书响应 JSON（dict）。HTTP/网络异常或非 JSON 响应抛 FeishuDmError。
    """
    token = get_tenant_access_token(creds)
    url = path if path.startswith("http") else f"{FEISHU_API_BASE}{path}"
    try:
        resp = httpx.request(
            method, url, params=params, json=json_body,
            headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json; charset=utf-8"},
            timeout=20,
        )
        data = resp.json()
    except Exception as e:  # noqa: BLE001
        raise FeishuDmError(f"请求飞书接口异常 {method} {path}: {e}") from e

    code = data.get("code")
    # token 过期/无效：强制刷新后重试一次
    if retry_token and code in (99991661, 99991663, 99991664):
        get_tenant_access_token(creds, force_refresh=True)
        return _authorized_request(method, path, creds, params=params, json_body=json_body, retry_token=False)
    return data


def get_bot_info(creds: Optional[Any] = None) -> Dict[str, Any]:
    """获取应用机器人信息（用于连通性检测：机器人是否启用、应用名称、机器人 open_id）。"""
    data = _authorized_request("GET", "/bot/v3/info", creds)
    if data.get("code") != 0:
        raise FeishuDmError(f"获取机器人信息失败: code={data.get('code')} msg={data.get('msg')}", code=data.get("code"))
    return data.get("bot") or {}


# ---------- 联系人解析 ----------

def resolve_open_id(mobiles: Optional[List[str]] = None, emails: Optional[List[str]] = None,
                    creds: Optional[Any] = None) -> List[Dict[str, Any]]:
    """通过手机号/邮箱批量查询飞书用户 ID（POST /contact/v3/users/batch_get_id）。

    返回飞书 user_list 原始条目（已归一化 open_id 字段），例如：
    [{"mobile": "138...", "open_id": "ou_xxx", "user_id": "ou_xxx", "status": {...}}]
    需要应用开通「通过手机号或邮箱获取用户 ID」权限。
    """
    mobiles = [m.strip() for m in (mobiles or []) if m and m.strip()]
    emails = [e.strip() for e in (emails or []) if e and e.strip()]
    if not mobiles and not emails:
        return []
    data = _authorized_request(
        "POST", "/contact/v3/users/batch_get_id", creds,
        params={"user_id_type": "open_id"},
        json_body={"mobiles": mobiles, "emails": emails},
    )
    if data.get("code") != 0:
        raise FeishuDmError(f"手机号/邮箱解析 open_id 失败: code={data.get('code')} msg={data.get('msg')}",
                            code=data.get("code"))
    items = ((data.get("data") or {}).get("user_list")) or []
    for item in items:
        # user_id_type=open_id 时 user_id 即 open_id；部分版本额外返回 open_id 字段
        if not item.get("open_id") and item.get("user_id"):
            item["open_id"] = item["user_id"]
    return items


# ---------- 消息发送（底层） ----------

def send_message(receive_id: str, text: str, receive_id_type: str = "open_id",
                 creds: Optional[Any] = None) -> Dict[str, Any]:
    """发送文本私聊消息，成功返回飞书 data（含 message_id），失败抛 FeishuDmError。"""
    receive_id = (receive_id or "").strip()
    if not receive_id:
        raise FeishuDmError("收件人 receive_id 为空")
    if receive_id_type not in RECEIVE_ID_TYPES:
        raise FeishuDmError(f"不支持的 receive_id_type: {receive_id_type}")
    if not text or not text.strip():
        raise FeishuDmError("消息内容为空")

    data = _authorized_request(
        "POST", "/im/v1/messages", creds,
        params={"receive_id_type": receive_id_type},
        json_body={
            "receive_id": receive_id,
            "msg_type": "text",
            "content": json.dumps({"text": text}, ensure_ascii=False),
        },
    )
    if data.get("code") != 0:
        raise FeishuDmError(f"飞书私聊发送失败: code={data.get('code')} msg={data.get('msg')}", code=data.get("code"))
    return data.get("data") or {}


# ---------- 发送 + 落库（业务板块统一入口） ----------

def _compose_text(text: str, title: Optional[str]) -> str:
    title = (title or "").strip()
    return f"{title}\n{text}" if title else text


def _write_log(db, *, tenant_id: int, scene: str, trigger: str,
               text: str, title: Optional[str], status: str,
               receive_id: Optional[str] = None, receive_id_type: str = "open_id",
               recipient_name: Optional[str] = None, contact_id: Optional[int] = None,
               oa_user_id: Optional[int] = None, sender_id: Optional[int] = None,
               sender_name: Optional[str] = None, feishu_message_id: Optional[str] = None,
               error: Optional[str] = None, commit: bool = True) -> NotifyDmLog:
    row = NotifyDmLog(
        tenant_id=tenant_id, scene=(scene or "manual")[:50], trigger=(trigger or "manual")[:20],
        sender_id=sender_id, sender_name=sender_name,
        contact_id=contact_id, oa_user_id=oa_user_id,
        recipient_name=(recipient_name or None),
        receive_id_type=receive_id_type or "open_id",
        receive_id=(receive_id or None),
        msg_type="text", title=(title or None), content=text,
        feishu_message_id=feishu_message_id, status=status,
        error=(error[:2000] if error else None),
    )
    db.add(row)
    if commit:
        db.commit()
        db.refresh(row)
    return row


def send_dm(db, tenant_id: int, *, text: str,
            receive_id: Optional[str] = None, receive_id_type: str = "open_id",
            title: Optional[str] = None, scene: str = "manual", trigger: str = "manual",
            recipient_name: Optional[str] = None, contact_id: Optional[int] = None,
            oa_user_id: Optional[int] = None, sender_id: Optional[int] = None,
            sender_name: Optional[str] = None, commit: bool = True,
            creds: Optional[Any] = None) -> NotifyDmLog:
    """向单个目标发送私聊文本并写发送记录。

    与底层 send_message 不同，本函数捕获全部异常并落到 notify_dm_logs（status=failed），
    不向调用方抛异常（参数级错误如内容为空也落 failed 记录后返回），便于业务板块「发通知但不阻断主流程」。
    """
    full_text = _compose_text(text or "", title)
    rid_type = receive_id_type if receive_id_type in RECEIVE_ID_TYPES else "open_id"
    rid = (receive_id or "").strip()

    if not (text or "").strip():
        return _write_log(db, tenant_id=tenant_id, scene=scene, trigger=trigger, text=full_text,
                          title=title, status="failed", receive_id=rid, receive_id_type=rid_type,
                          recipient_name=recipient_name, contact_id=contact_id, oa_user_id=oa_user_id,
                          sender_id=sender_id, sender_name=sender_name,
                          error="消息内容为空", commit=commit)
    if not rid:
        return _write_log(db, tenant_id=tenant_id, scene=scene, trigger=trigger, text=full_text,
                          title=title, status="failed", receive_id=None, receive_id_type=rid_type,
                          recipient_name=recipient_name, contact_id=contact_id, oa_user_id=oa_user_id,
                          sender_id=sender_id, sender_name=sender_name,
                          error="无可用接收目标（联系人未配置 receive_id / open_id）", commit=commit)

    try:
        # 未显式传凭证时（含其他业务板块直接调用），自动使用该租户在页面配置的默认应用，
        # 页面无配置时 get_tenant_creds 内部回退 .env
        call_creds = get_tenant_creds(db, tenant_id) if creds is None else creds
        data = send_message(rid, full_text, receive_id_type=rid_type, creds=call_creds)
        # send_message 已解包飞书响应的 data 对象，message_id 直接位于其中
        message_id = data.get("message_id") if isinstance(data, dict) else None
        return _write_log(db, tenant_id=tenant_id, scene=scene, trigger=trigger, text=full_text,
                          title=title, status="success", receive_id=rid, receive_id_type=rid_type,
                          recipient_name=recipient_name, contact_id=contact_id, oa_user_id=oa_user_id,
                          sender_id=sender_id, sender_name=sender_name,
                          feishu_message_id=message_id, commit=commit)
    except Exception as e:  # noqa: BLE001 发送失败落库，不阻断业务调用方
        logger.warning("飞书私聊发送失败 tenant=%s to=%s(%s): %s", tenant_id, rid, rid_type, e)
        try:
            db.rollback()
        except Exception:  # noqa: BLE001
            pass
        return _write_log(db, tenant_id=tenant_id, scene=scene, trigger=trigger, text=full_text,
                          title=title, status="failed", receive_id=rid, receive_id_type=rid_type,
                          recipient_name=recipient_name, contact_id=contact_id, oa_user_id=oa_user_id,
                          sender_id=sender_id, sender_name=sender_name, error=str(e), commit=commit)


def _contact_target(contact: NotifyFeishuContact) -> tuple[str, str]:
    """联系人实际发送目标：优先 receive_id/receive_id_type，缺省回退 open_id。"""
    rid = (contact.receive_id or "").strip()
    rid_type = (contact.receive_id_type or "open_id").strip()
    if rid and rid_type in RECEIVE_ID_TYPES:
        return rid, rid_type
    if contact.open_id:
        return contact.open_id, "open_id"
    return rid, rid_type


def send_to_contacts(db, tenant_id: int, contact_ids: Iterable[int], text: str, *,
                     title: Optional[str] = None, scene: str = "manual", trigger: str = "manual",
                     sender_id: Optional[int] = None, sender_name: Optional[str] = None,
                     creds: Optional[Any] = None) -> Dict[str, Any]:
    """按联系人簿 ID 批量私发（页面手动发送入口）。返回 {ok, failed, results}。"""
    if creds is None:
        creds = get_tenant_creds(db, tenant_id)
    ids = [int(i) for i in (contact_ids or []) if i]
    contacts: List[NotifyFeishuContact] = []
    if ids:
        contacts = db.query(NotifyFeishuContact).filter(
            NotifyFeishuContact.tenant_id == tenant_id,
            NotifyFeishuContact.id.in_(ids),
        ).all()
    found_ids = {c.id for c in contacts}
    results: List[Dict[str, Any]] = []
    ok = 0
    for cid in ids:
        if cid not in found_ids:
            # 跨租户/不存在的 ID：留一条失败记录（不泄露其他租户联系人是否存在）
            row = _write_log(
                db, tenant_id=tenant_id, scene=scene, trigger=trigger,
                text=_compose_text(text, title), title=title, status="failed",
                contact_id=cid, sender_id=sender_id, sender_name=sender_name,
                error="联系人不存在或不属于当前租户")
            results.append({"contact_id": cid, "recipient_name": None, "status": "failed",
                            "error": "联系人不存在", "log_id": row.id})
            continue
        c = next(x for x in contacts if x.id == cid)
        rid, rid_type = _contact_target(c)
        row = send_dm(db, tenant_id, text=text, title=title, scene=scene, trigger=trigger,
                      receive_id=rid, receive_id_type=rid_type, recipient_name=c.name,
                      contact_id=c.id, oa_user_id=c.oa_user_id,
                      sender_id=sender_id, sender_name=sender_name, creds=creds)
        if row.status == "success":
            ok += 1
        results.append({"contact_id": c.id, "recipient_name": c.name, "status": row.status,
                        "error": row.error, "message_id": row.feishu_message_id, "log_id": row.id})
    return {"ok": ok, "failed": len(ids) - ok, "results": results}


def send_dm_to_oausers(db, tenant_id: int, user_ids: Iterable[int], text: str, *,
                       title: Optional[str] = None, scene: str = "auto", trigger: str = "auto",
                       sender_name: Optional[str] = None,
                       creds: Optional[Any] = None) -> Dict[str, Any]:
    """供其他业务板块调用：按 OA 用户 ID 私发飞书通知。

    解析顺序：联系人簿中绑定该 OA 用户的记录（优先启用态）→ 用户邮箱（receive_id_type=email）。
    无法解析目标时写 failed 记录，不抛异常、不阻断调用方业务。
    凭证默认取该租户页面配置的默认应用（无则回退 .env），可用 creds 显式指定。
    """
    if creds is None:
        creds = get_tenant_creds(db, tenant_id)
    ids = [int(i) for i in (user_ids or []) if i]
    users: List[User] = []
    if ids:
        users = db.query(User).filter(User.tenant_id == tenant_id, User.id.in_(ids)).all()
    user_map = {u.id: u for u in users}

    contacts_by_user: Dict[int, NotifyFeishuContact] = {}
    if ids:
        rows = db.query(NotifyFeishuContact).filter(
            NotifyFeishuContact.tenant_id == tenant_id,
            NotifyFeishuContact.oa_user_id.in_(ids),
        ).order_by(NotifyFeishuContact.enabled.desc(), NotifyFeishuContact.id.asc()).all()
        for c in rows:
            # 已按启用优先排序：每个用户只取第一条（启用的优先）
            if c.oa_user_id and c.oa_user_id not in contacts_by_user:
                contacts_by_user[c.oa_user_id] = c

    results: List[Dict[str, Any]] = []
    ok = 0
    for uid in ids:
        u = user_map.get(uid)
        display = (getattr(u, "nickname", None) or getattr(u, "username", None) or f"用户{uid}") if u else f"用户{uid}"
        contact = contacts_by_user.get(uid)
        if contact:
            rid, rid_type = _contact_target(contact)
            row = send_dm(db, tenant_id, text=text, title=title, scene=scene, trigger=trigger,
                          receive_id=rid, receive_id_type=rid_type,
                          recipient_name=contact.name or display, contact_id=contact.id, oa_user_id=uid,
                          sender_name=sender_name, creds=creds)
        elif u and getattr(u, "email", None):
            row = send_dm(db, tenant_id, text=text, title=title, scene=scene, trigger=trigger,
                          receive_id=u.email, receive_id_type="email",
                          recipient_name=display, oa_user_id=uid, sender_name=sender_name, creds=creds)
        else:
            row = _write_log(db, tenant_id=tenant_id, scene=scene, trigger=trigger,
                             text=_compose_text(text, title), title=title, status="failed",
                             recipient_name=display, oa_user_id=uid, sender_name=sender_name,
                             error="未绑定飞书联系人，且该 OA 用户未填写邮箱，无法私发")
        if row.status == "success":
            ok += 1
        results.append({"oa_user_id": uid, "recipient_name": row.recipient_name,
                        "status": row.status, "error": row.error,
                        "message_id": row.feishu_message_id, "log_id": row.id})
    return {"ok": ok, "failed": len(ids) - ok, "results": results}
