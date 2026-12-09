"""端到端验证真实素材合成 API：铸 JWT → 提交 → 轮询 → 检查产物。"""
import json
import os
import sys
import time

import requests

BACKEND = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, BACKEND)
sys.stdout.reconfigure(encoding="utf-8")

from sqlalchemy import create_engine, text  # noqa: E402
from config import get_settings  # noqa: E402
from services.auth_service import create_access_token  # noqa: E402

BASE = "http://127.0.0.1:8002"
ROOT = os.path.dirname(BACKEND)


def main():
    eng = create_engine(get_settings().DATABASE_URL)
    with eng.connect() as c:
        u = c.execute(text("SELECT id,username,tenant_id FROM users WHERE id=5")).mappings().first()
    token = create_access_token(data={"sub": u["username"], "uid": u["id"], "tid": u["tenant_id"]})
    hdr = {"Authorization": f"Bearer {token}"}
    sess = requests.Session()
    sess.trust_env = False

    # 用仙女纸袋单商品裁切图（bag_04）作为"用户上传的主商品图"
    img = os.path.join(ROOT, "_poc4_output", "bag_04_alpha.png")
    if not os.path.exists(img):
        raise SystemExit(f"缺少测试图 {img}")
    print("提交中...", flush=True)
    with open(img, "rb") as f:
        r = sess.post(BASE + "/api/ai-image/asset-compose/tasks", headers=hdr,
                      files={"files": ("product.png", f)},
                      data={"product_name": "原创定制仙女纸袋"}, timeout=60)
    print("submit status=", r.status_code, r.text[:200], flush=True)
    if r.status_code != 200:
        return
    tid = r.json()["task_id"]
    print("task_id=", tid, flush=True)

    deadline = time.time() + 8 * 60
    while time.time() < deadline:
        time.sleep(5)
        s = sess.get(BASE + f"/api/ai-image/asset-compose/tasks/{tid}", headers=hdr, timeout=20)
        d = s.json()
        print(f"  {d.get('status')} {d.get('step','')} {d.get('progress','')}%", flush=True)
        if d.get("status") in ("已完成", "失败"):
            print("FINAL=", json.dumps(d, ensure_ascii=False)[:500], flush=True)
            if d.get("status") == "已完成":
                ir = sess.get(BASE + d["result_image"], timeout=30)
                print("image status=", ir.status_code, "bytes=", len(ir.content), flush=True)
            return
    print("超时", flush=True)


if __name__ == "__main__":
    main()
