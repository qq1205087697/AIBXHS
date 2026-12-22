"""把飞书「紫鸟终端码/经常登录的紫鸟账号」多维表数据同步到 OA 花名册档案。

数据来源：.env 中 FEISHU_APP_ID 对应应用（当前为 cli_a94b4c3d6e78dcc5）读取
ZINIAO_BITABLE_APP_TOKEN / ZINIAO_BITABLE_TABLE_ID 多维表。
映射规则：
- 多维表「填写人」姓名 -> 花名册 oa_employee_profiles.nickname
- 「终端码」-> ziniao_terminal_code（同一人多条记录去重合并）
- 「经常登录的紫鸟账号」-> ziniao_accounts；值为「全选」/「全部」时写入该字段的全部选项（不含“全选”本身）
- 「填写人」人员字段自带的飞书 Open ID -> feishu_open_id

用法：
  python scripts/sync_ziniao_staff.py           # 仅预览
  python scripts/sync_ziniao_staff.py --apply   # 写入数据库
"""
import argparse
import json
import os
import sys
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from dotenv import load_dotenv  # noqa: E402

load_dotenv(ROOT / ".env")

from sqlalchemy import text  # noqa: E402

# 加载全部模型，避免 SQLAlchemy relationship 解析失败
import importlib  # noqa: E402
import pkgutil  # noqa: E402
import models  # noqa: E402
for _m in pkgutil.iter_modules(models.__path__):
    importlib.import_module(f"models.{_m.name}")

from database.database import SessionLocal  # noqa: E402
from models.oa import OaEmployeeProfile  # noqa: E402
from models.user import User  # noqa: E402

API = "https://open.feishu.cn/open-apis"
ALL_MARKERS = {"全选", "全部"}
JOIN_SEP = "、"


def _post(url, body):
    req = urllib.request.Request(
        url, data=json.dumps(body).encode(), headers={"Content-Type": "application/json"}, method="POST"
    )
    with urllib.request.urlopen(req, timeout=30) as resp:
        return json.loads(resp.read().decode())


def _get(url, token):
    req = urllib.request.Request(url, headers={"Authorization": f"Bearer {token}"})
    with urllib.request.urlopen(req, timeout=60) as resp:
        return json.loads(resp.read().decode())


def ensure_columns(db):
    cols = {r[0] for r in db.execute(text("SHOW COLUMNS FROM oa_employee_profiles")).fetchall()}
    if "ziniao_terminal_code" not in cols:
        db.execute(text(
            "ALTER TABLE oa_employee_profiles ADD COLUMN ziniao_terminal_code VARCHAR(255) NULL COMMENT '紫鸟终端码'"
        ))
    if "ziniao_accounts" not in cols:
        db.execute(text(
            "ALTER TABLE oa_employee_profiles ADD COLUMN ziniao_accounts TEXT NULL COMMENT '经常登录的紫鸟账号'"
        ))
    if "feishu_open_id" not in cols:
        db.execute(text(
            "ALTER TABLE oa_employee_profiles ADD COLUMN feishu_open_id VARCHAR(64) NULL COMMENT '飞书Open ID（紫鸟花名册多维表填写人同步）'"
        ))
    db.commit()


def fetch_bitable():
    app_id = os.getenv("FEISHU_APP_ID")
    secret = os.getenv("FEISHU_APP_SECRET")
    app_token = os.getenv("ZINIAO_BITABLE_APP_TOKEN")
    table_id = os.getenv("ZINIAO_BITABLE_TABLE_ID")
    if not all([app_id, secret, app_token, table_id]):
        raise RuntimeError("缺少飞书应用或多维表配置(.env)")
    print(f"使用飞书应用: {app_id}", flush=True)
    tok_resp = _post(f"{API}/auth/v3/tenant_access_token/internal", {"app_id": app_id, "app_secret": secret})
    if tok_resp.get("code") != 0:
        raise RuntimeError(f"获取飞书 token 失败: {tok_resp.get('msg')}")
    token = tok_resp["tenant_access_token"]

    fields_resp = _get(f"{API}/bitable/v1/apps/{app_token}/tables/{table_id}/fields?page_size=100", token)
    if fields_resp.get("code") != 0:
        raise RuntimeError(f"读取字段失败: {fields_resp.get('msg')}")
    options = []
    for f in (fields_resp.get("data") or {}).get("items", []) or []:
        if f.get("field_name") == "经常登录的紫鸟账号":
            for opt in ((f.get("property") or {}).get("options") or []):
                name = str(opt.get("name") or "").strip()
                if name and name not in ALL_MARKERS:
                    options.append(name)

    items = []
    page_token = None
    while True:
        url = f"{API}/bitable/v1/apps/{app_token}/tables/{table_id}/records?page_size=500&user_id_type=open_id"
        if page_token:
            url += f"&page_token={page_token}"
        resp = _get(url, token)
        if resp.get("code") != 0:
            raise RuntimeError(f"读取多维表记录失败: {resp.get('msg')}")
        payload = resp.get("data") or {}
        items.extend(payload.get("items") or [])
        if not payload.get("has_more"):
            break
        page_token = payload.get("page_token")
    return items, options


def normalize_accounts(raw, all_options):
    if not raw:
        return []
    vals = raw if isinstance(raw, list) else [raw]
    names = []
    for v in vals:
        if isinstance(v, dict):
            v = v.get("name") or v.get("text") or ""
        name = str(v).strip()
        if not name:
            continue
        if name in ALL_MARKERS:
            return list(all_options)
        names.append(name)
    # 去重保序
    return list(dict.fromkeys(names))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()

    items, all_options = fetch_bitable()
    print(f"多维表记录数: {len(items)}，账号全部选项({len(all_options)}): {all_options}", flush=True)

    merged = {}  # name -> {"terminals": [...], "accounts": [...]}
    for rec in items:
        fv = rec.get("fields") or {}
        persons = fv.get("填写人") or []
        if isinstance(persons, dict):
            persons = [persons]
        person_list = []
        for p in persons if isinstance(persons, list) else []:
            if isinstance(p, dict):
                nm = str(p.get("name") or "").strip()
                pid = str(p.get("id") or "").strip()
            else:
                nm, pid = str(p).strip(), ""
            if nm:
                person_list.append((nm, pid))
        if not person_list:
            continue
        terminal = str(fv.get("终端码") or "").strip()
        accounts = normalize_accounts(fv.get("经常登录的紫鸟账号"), all_options)
        for nm, pid in person_list:
            bucket = merged.setdefault(nm, {"terminals": [], "accounts": [], "feishu_id": ""})
            if pid and not bucket["feishu_id"]:
                bucket["feishu_id"] = pid
            if terminal and terminal not in bucket["terminals"]:
                bucket["terminals"].append(terminal)
            for a in accounts:
                if a not in bucket["accounts"]:
                    bucket["accounts"].append(a)

    db = SessionLocal()
    try:
        ensure_columns(db)
        profiles = db.query(OaEmployeeProfile).filter(OaEmployeeProfile.deleted_at.is_(None)).all()
        prof_by_name = {}
        for p in profiles:
            prof_by_name.setdefault(str(p.nickname or "").strip(), []).append(p)
        users = db.query(User).filter(User.deleted_at.is_(None)).all()
        user_by_nick = {}
        for u in users:
            if u.nickname:
                user_by_nick.setdefault(str(u.nickname).strip(), u)

        matched, created, unmatched = 0, 0, []
        for nm, info in merged.items():
            terminal_text = JOIN_SEP.join(info["terminals"]) or None
            account_text = JOIN_SEP.join(info["accounts"]) or None
            feishu_id = info.get("feishu_id") or None
            targets = prof_by_name.get(nm, [])
            if not targets:
                # 花名册暂无档案则新建
                u = user_by_nick.get(nm)
                new_p = OaEmployeeProfile(
                    tenant_id=getattr(u, "tenant_id", 1) if u else 1,
                    username=getattr(u, "username", "") if u else "",
                    nickname=nm,
                    ziniao_terminal_code=terminal_text,
                    ziniao_accounts=account_text,
                    feishu_open_id=feishu_id,
                )
                db.add(new_p)
                created += 1
                print(f"  新建档案: {nm}", flush=True)
                continue
            for p in targets:
                p.ziniao_terminal_code = terminal_text
                p.ziniao_accounts = account_text
                if feishu_id:
                    p.feishu_open_id = feishu_id
                matched += 1
            if len(targets) > 1:
                print(f"  注意: {nm} 花名册存在 {len(targets)} 条同名档案，均已更新", flush=True)

        preview = list(merged.items())[:3]
        for nm, info in preview:
            print(f"  样例 {nm}: 飞书ID={info.get('feishu_id')} | 终端码={info['terminals']} | 账号={info['accounts']}", flush=True)

        if args.apply:
            db.commit()
            print(f"已写入：更新档案 {matched} 条，新建 {created} 条，未匹配填写人 {len(unmatched)}", flush=True)
        else:
            db.rollback()
            print(f"dry-run：将更新档案 {matched} 条，新建 {created} 条（加 --apply 生效）", flush=True)
    except Exception as e:
        db.rollback()
        print(f"同步失败已回滚: {e}", flush=True)
        raise
    finally:
        db.close()


if __name__ == "__main__":
    main()
