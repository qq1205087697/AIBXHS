# -*- coding: utf-8 -*-
"""紫鸟「终端码/账号花名册」多维表 → OA 花名册飞书 Open ID 回填服务。

数据来源（backend/.env）：
  FEISHU_APP_ID / FEISHU_APP_SECRET   有权读取该多维表的飞书自建应用
  ZINIAO_BITABLE_APP_TOKEN            多维表 app_token
  ZINIAO_BITABLE_TABLE_ID             数据表 table_id

多维表「填写人」是人员字段（type=11 User），通过 records 接口
（user_id_type=open_id）返回的每个人员对象自带：
  {"id": "ou_...", "name": "张三", "en_name": "...", "email": "..."}

注意：open_id 按飞书应用隔离——这里拿到的是 FEISHU_APP_ID 对应应用视角的
open_id；若机器人私发使用另一个自建应用（通知中心可配置多应用），跨应用
发送需改用 union_id（接口支持 user_id_type=union_id，返回 on_ 开头 ID，
发送时 receive_id_type=union_id），或在通知中心配置同一个飞书应用。
"""
from __future__ import annotations

import threading
import time
from typing import Any, Dict, List, Optional

import httpx

from config import get_settings
from models.oa import OaEmployeeProfile

FEISHU_API_BASE = "https://open.feishu.cn/open-apis"

# FEISHU_APP_ID 应用的 tenant_access_token 缓存（按 app_id）
_token_lock = threading.Lock()
_token_cache: Dict[str, Any] = {"app_id": "", "token": "", "expire_at": 0.0}


class ZiniaoRosterError(Exception):
    """紫鸟花名册多维表读取/同步失败"""


def _credentials() -> tuple[str, str, str, str]:
    s = get_settings()
    app_id = (s.FEISHU_APP_ID or "").strip()
    app_secret = (s.FEISHU_APP_SECRET or "").strip()
    app_token = (s.ZINIAO_BITABLE_APP_TOKEN or "").strip()
    table_id = (s.ZINIAO_BITABLE_TABLE_ID or "").strip()
    missing = [n for n, v in (
        ("FEISHU_APP_ID", app_id), ("FEISHU_APP_SECRET", app_secret),
        ("ZINIAO_BITABLE_APP_TOKEN", app_token), ("ZINIAO_BITABLE_TABLE_ID", table_id),
    ) if not v]
    if missing:
        raise ZiniaoRosterError("紫鸟花名册多维表配置不完整，缺少：" + "、".join(missing)
                                + "（请在 backend/.env 配置后重启后端）")
    return app_id, app_secret, app_token, table_id


def get_bitable_tenant_token(force_refresh: bool = False) -> str:
    """获取 FEISHU_APP_ID 应用的 tenant_access_token（缓存，提前 5 分钟过期）。"""
    app_id, app_secret, _, _ = _credentials()
    now = time.time()
    with _token_lock:
        if (not force_refresh and _token_cache["token"]
                and _token_cache["app_id"] == app_id
                and _token_cache["expire_at"] - 300 > now):
            return _token_cache["token"]
    try:
        resp = httpx.post(
            f"{FEISHU_API_BASE}/auth/v3/tenant_access_token/internal",
            json={"app_id": app_id, "app_secret": app_secret}, timeout=20)
        data = resp.json()
    except Exception as e:  # noqa: BLE001
        raise ZiniaoRosterError(f"获取飞书 tenant_access_token 异常: {e}") from e
    if data.get("code") != 0:
        raise ZiniaoRosterError(
            f"获取飞书 tenant_access_token 失败: code={data.get('code')} msg={data.get('msg')}")
    token = data["tenant_access_token"]
    with _token_lock:
        _token_cache.update(app_id=app_id, token=token,
                            expire_at=now + int(data.get("expire") or 7200))
    return token


def _bitable_get(path: str, *, params: Optional[dict] = None, retry_token: bool = True) -> dict:
    token = get_bitable_tenant_token()
    url = path if path.startswith("http") else f"{FEISHU_API_BASE}{path}"
    try:
        resp = httpx.get(url, params=params or {},
                         headers={"Authorization": f"Bearer {token}"}, timeout=60)
        data = resp.json()
    except Exception as e:  # noqa: BLE001
        raise ZiniaoRosterError(f"请求飞书多维表接口异常 GET {path}: {e}") from e
    code = data.get("code")
    if retry_token and code in (99991661, 99991663, 99991664):
        get_bitable_tenant_token(force_refresh=True)
        return _bitable_get(path, params=params, retry_token=False)
    if code != 0:
        raise ZiniaoRosterError(f"飞书多维表接口返回错误: code={code} msg={data.get('msg')}")
    return data


def fetch_fillers(*, user_id_type: str = "open_id") -> List[Dict[str, str]]:
    """读取紫鸟花名册多维表全部记录，汇总「填写人」去重列表。

    返回 [{"name": "张三", "feishu_open_id": "ou_..."}]（同一姓名取首次出现的 ID）。
    user_id_type 可传 open_id / union_id / user_id。
    """
    _, _, app_token, table_id = _credentials()
    items: List[dict] = []
    page_token: Optional[str] = None
    while True:
        params: Dict[str, Any] = {"page_size": 500, "user_id_type": user_id_type}
        if page_token:
            params["page_token"] = page_token
        data = _bitable_get(
            f"/bitable/v1/apps/{app_token}/tables/{table_id}/records", params=params)
        payload = data.get("data") or {}
        items.extend(payload.get("items") or [])
        if not payload.get("has_more"):
            break
        page_token = payload.get("page_token")
        if not page_token:
            break

    persons: Dict[str, str] = {}
    for rec in items:
        raw = (rec.get("fields") or {}).get("填写人") or []
        if isinstance(raw, dict):  # 兼容单选人员字段返回单个对象
            raw = [raw]
        if not isinstance(raw, list):
            continue
        for p in raw:
            if not isinstance(p, dict):
                continue
            name = str(p.get("name") or "").strip()
            pid = str(p.get("id") or "").strip()
            if name and pid and name not in persons:
                persons[name] = pid
    return [{"name": n, "feishu_open_id": oid} for n, oid in persons.items()]


def sync_feishu_open_ids(db, *, user_id_type: str = "open_id",
                         dry_run: bool = False) -> Dict[str, Any]:
    """把多维表「填写人」飞书 ID 按姓名回填到 oa_employee_profiles.feishu_open_id。

    匹配规则与 scripts/sync_ziniao_staff.py 一致：nickname 精确匹配（trim），
    同名的多条档案全部更新；不会自动新建档案（未匹配人员通过 unmatched 返回，
    由管理员先在花名册建档）。

    返回结构化报告：total_persons / matched_persons / updated_rows /
    unchanged_rows / unmatched / details（含每条档案变更前后值）。
    """
    persons = fetch_fillers(user_id_type=user_id_type)

    profiles = db.query(OaEmployeeProfile).filter(
        OaEmployeeProfile.deleted_at.is_(None)).all()
    by_name: Dict[str, List[OaEmployeeProfile]] = {}
    for p in profiles:
        nm = str(p.nickname or "").strip()
        if nm:
            by_name.setdefault(nm, []).append(p)

    updated_rows = 0
    unchanged_rows = 0
    matched_names: List[str] = []
    details: List[Dict[str, Any]] = []
    unmatched: List[Dict[str, str]] = []

    for person in persons:
        nm = person["name"]
        fid = person["feishu_open_id"]
        targets = by_name.get(nm) or []
        if not targets:
            unmatched.append(person)
            continue
        matched_names.append(nm)
        for p in targets:
            old = str(p.feishu_open_id or "").strip()
            changed = old != fid
            if changed:
                updated_rows += 1
                if not dry_run:
                    p.feishu_open_id = fid
            else:
                unchanged_rows += 1
            details.append({
                "name": nm,
                "profile_id": p.id,
                "tenant_id": p.tenant_id,
                "username": p.username,
                "old_value": old or None,
                "new_value": fid,
                "changed": changed,
                "dry_run": dry_run,
            })

    if not dry_run:
        db.commit()

    return {
        "dry_run": dry_run,
        "user_id_type": user_id_type,
        "total_persons": len(persons),
        "matched_persons": len(matched_names),
        "updated_rows": updated_rows,
        "unchanged_rows": unchanged_rows,
        "unmatched": unmatched,
        "details": details,
    }
