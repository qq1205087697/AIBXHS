"""修复六面图加载失败：把 TOS 中实际为 HEIC/PNG 但后缀为 .jpg 的历史六面图
改写为飞书附件代理 URL（后端代理会按需把 HEIC 转成 JPEG）。

背景：
- 旧迁移脚本把飞书「欧洲六面图」附件统一按 .jpg 上传到 TOS；
- iPhone 原件多为 HEIC（文件头 ftyp heic），CDN 以 image/jpeg 返回，Chrome/Edge 无法解码；
- 飞书附件本身仍完整，因此按文件字节大小匹配回飞书附件，将本地 URL 替换为
  `/api/product-development/attachment-image/{table_id}/{file_token}`，加载时由后端转码。

用法：
  python scripts/fix_six_face_heic_proxy.py            # 只扫描并打印，不落库
  python scripts/fix_six_face_heic_proxy.py --apply    # 实际更新数据库
  python scripts/fix_six_face_heic_proxy.py --apply --record rec2833mkXjQGF
"""
import argparse
import concurrent.futures
import json
import os
import sys
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from dotenv import load_dotenv  # noqa: E402

load_dotenv(ROOT / ".env")

import pymysql  # noqa: E402

API = "https://open.feishu.cn/open-apis"


def _http_json(method: str, url: str, body=None, token: str = ""):
    data = json.dumps(body).encode() if body is not None else None
    headers = {"Content-Type": "application/json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    with urllib.request.urlopen(req, timeout=60) as resp:
        return json.loads(resp.read().decode())


def get_token() -> str:
    # 开发机器人专用应用，留空回退全局 FEISHU_APP_ID/SECRET
    app_id = (os.getenv("FEISHU_DEV_APP_ID") or "").strip() or (os.getenv("FEISHU_APP_ID") or "").strip()
    app_secret = (os.getenv("FEISHU_DEV_APP_SECRET") or "").strip() or (os.getenv("FEISHU_APP_SECRET") or "").strip()
    data = _http_json("POST", f"{API}/auth/v3/tenant_access_token/internal", {
        "app_id": app_id,
        "app_secret": app_secret,
    })
    if data.get("code") != 0:
        raise RuntimeError(f"获取飞书 token 失败: {data.get('msg')}")
    return data["tenant_access_token"]


def fetch_six_face_attachments(token: str, record_ids: list) -> dict:
    """批量读取飞书记录的「欧洲六面图」附件列表（file_token + size）"""
    base_token = os.getenv("FEISHU_DESIGN_BASE_TOKEN", "")
    table_id = os.getenv("FEISHU_DESIGN_TABLE_ID", "")
    out = {}
    for i in range(0, len(record_ids), 100):
        chunk = record_ids[i:i + 100]
        data = _http_json(
            "POST",
            f"{API}/bitable/v1/apps/{base_token}/tables/{table_id}/records/batch_get",
            {"record_ids": chunk},
            token,
        )
        if data.get("code") != 0:
            raise RuntimeError(f"批量读取飞书记录失败: {data.get('msg')}")
        for rec in (data.get("data") or {}).get("records", []) or []:
            fv = rec.get("fields") or {}
            atts = fv.get("欧洲六面图")
            if isinstance(atts, list):
                out[rec["record_id"]] = [
                    {"file_token": a.get("file_token"), "size": a.get("size")}
                    for a in atts if isinstance(a, dict) and a.get("file_token")
                ]
    return out


def probe_url(item):
    """返回 (record_id, url, magic_kind, total_size)"""
    rid, url = item
    sp = urllib.parse.urlsplit(url)
    encoded = urllib.parse.urlunsplit((sp.scheme, sp.netloc, urllib.parse.quote(sp.path), sp.query, sp.fragment))
    req = urllib.request.Request(
        encoded, headers={"User-Agent": "Mozilla/5.0", "Range": "bytes=0-31"}
    )
    try:
        with urllib.request.urlopen(req, timeout=25) as resp:
            head = resp.read(32)
            cr = resp.headers.get("Content-Range") or ""
            total = None
            if "/" in cr:
                try:
                    total = int(cr.rsplit("/", 1)[1])
                except ValueError:
                    total = None
            if not total:
                cl = resp.headers.get("Content-Length")
                total = int(cl) if cl and cl.isdigit() else None
            if head[:3] == b"\xff\xd8\xff":
                kind = "jpeg"
            elif head.startswith(b"\x89PNG\r\n\x1a\n"):
                kind = "png"
            elif len(head) >= 12 and head[4:8] == b"ftyp":
                kind = "heic"
            else:
                kind = "other"
            return rid, url, kind, total
    except Exception as e:
        return rid, url, f"err:{e}", None


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--apply", action="store_true", help="实际更新数据库")
    parser.add_argument("--record", help="只处理指定 record_id")
    args = parser.parse_args()

    conn = pymysql.connect(
        host=os.getenv("DB_HOST"),
        port=int(os.getenv("DB_PORT", "3306")),
        user=os.getenv("DB_USER"),
        password=os.getenv("DB_PASSWORD"),
        database=os.getenv("DB_NAME"),
        charset="utf8mb4",
    )
    cur = conn.cursor()
    if args.record:
        cur.execute(
            "SELECT record_id, product_name_zh, six_face_image FROM ad_product_info WHERE record_id=%s",
            (args.record,),
        )
    else:
        cur.execute(
            "SELECT record_id, product_name_zh, six_face_image FROM ad_product_info "
            "WHERE six_face_image IS NOT NULL AND six_face_image <> ''"
        )
    rows = cur.fetchall()
    items = []
    for rid, _name, blob in rows:
        for u in str(blob).split(","):
            u = u.strip()
            if u.startswith("http"):
                items.append((rid, u))
    print(f"待检测六面图 URL: {len(items)}（记录 {len(rows)} 条）", flush=True)

    bad_by_record = {}
    with concurrent.futures.ThreadPoolExecutor(max_workers=32) as ex:
        for rid, url, kind, size in ex.map(probe_url, items):
            if kind in ("heic", "png"):
                bad_by_record.setdefault(rid, []).append({"url": url, "kind": kind, "size": size})
    print(f"命中异常格式记录: {len(bad_by_record)}，异常文件: {sum(len(v) for v in bad_by_record.values())}", flush=True)
    if not bad_by_record:
        return

    token = get_token()
    feishu_atts = fetch_six_face_attachments(token, list(bad_by_record.keys()))
    table_id = os.getenv("FEISHU_DESIGN_TABLE_ID", "")

    updates = {}
    unmatched = 0
    for rid, _name, blob in rows:
        bad_list = bad_by_record.get(rid)
        if not bad_list:
            continue
        urls = [u.strip() for u in str(blob).split(",") if u.strip()]
        atts = feishu_atts.get(rid) or []
        used_tokens = set()
        changed = False
        for bad in bad_list:
            target_att = next(
                (a for a in atts if a["size"] == bad["size"] and a["file_token"] not in used_tokens),
                None,
            )
            if not target_att:
                unmatched += 1
                continue
            used_tokens.add(target_att["file_token"])
            proxy_url = f"/api/product-development/attachment-image/{table_id}/{target_att['file_token']}"
            try:
                idx = urls.index(bad["url"])
            except ValueError:
                continue
            urls[idx] = proxy_url
            changed = True
        if changed:
            updates[rid] = ",".join(urls)

    print(f"可修复记录: {len(updates)}，未匹配到飞书附件的异常文件: {unmatched}", flush=True)
    for rid, val in list(updates.items())[:3]:
        print(f"  样例 {rid}: {val[:160]}...", flush=True)

    if args.apply and updates:
        for rid, val in updates.items():
            cur.execute("UPDATE ad_product_info SET six_face_image=%s WHERE record_id=%s", (val, rid))
        conn.commit()
        print(f"已更新 {len(updates)} 条记录的 six_face_image 为飞书代理 URL", flush=True)
    else:
        print("dry-run：未写入数据库（加 --apply 生效）", flush=True)
    cur.close()
    conn.close()


if __name__ == "__main__":
    main()
