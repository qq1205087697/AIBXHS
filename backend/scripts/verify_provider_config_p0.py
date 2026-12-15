"""P0 集成验收：企业统一 AI 配置中心（权限 / 隔离 / Key 不出前端 / proxy model 修复）。

前置：后端已在 8002 运行；表已迁移。
用法：
    cd backend && python scripts/verify_provider_config_p0.py

安全：使用伪造的测试 Key（sk-p0-*），只落测试租户数据，脚本结束时清理自己创建的行；
      不会删除任何既有生产配置（legacy 表按 id 快照只删新增行）。
"""
import json
import os
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer
from types import SimpleNamespace

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.stdout.reconfigure(encoding="utf-8")

import httpx  # noqa: E402
import jwt  # noqa: E402

# 独立脚本必须动态导入全部 models：models/__init__.py 导不全，
# 缺 ProductSelection 会让 mapper 初始化直接失败（Tenant 的 relationship 解析不到）
import importlib  # noqa: E402
import pkgutil  # noqa: E402
import models as _models  # noqa: E402

for _m in pkgutil.iter_modules(_models.__path__):
    importlib.import_module(f"models.{_m.name}")
from sqlalchemy import text  # noqa: E402

from config import get_settings  # noqa: E402
from database.database import engine  # noqa: E402
from services import ai_provider_config_service as SVC  # noqa: E402

BASE = "http://127.0.0.1:8002/api/ai-image/provider-config"
TENANT = 1
TEST_KEY = "sk-p0-generation-4321"
TEST_KEY2 = "sk-p0-planning-8765"
results = []


def check(name, ok, detail=""):
    results.append((name, ok, detail))
    print(f"  {'PASS' if ok else 'FAIL'}  {name}" + (f"  → {detail}" if detail and not ok else ""))


# ---------- 上游回声（验证 proxy 强制覆盖 model） ----------
seen = []


class Echo(BaseHTTPRequestHandler):
    def do_POST(self):
        n = int(self.headers.get("content-length") or 0)
        raw = self.rfile.read(n)
        seen.append({"path": self.path, "auth": self.headers.get("authorization"),
                     "body": raw.decode("utf-8", "replace")})
        out = b'{"ok":true,"data":[]}'
        self.send_response(200)
        self.send_header("content-type", "application/json")
        self.send_header("content-length", str(len(out)))
        self.end_headers()
        self.wfile.write(out)

    def log_message(self, *a):
        pass


def token(uid, name):
    s = get_settings()
    return jwt.encode(
        {"sub": name, "uid": uid, "tid": TENANT, "exp": int(time.time()) + 3600},
        s.SECRET_KEY, algorithm=s.ALGORITHM,
    )


def main():
    srv = HTTPServer(("127.0.0.1", 8099), Echo)
    threading.Thread(target=srv.serve_forever, daemon=True).start()

    admin = {"Authorization": f"Bearer {token(5, 'k')}", "Content-Type": "application/json"}
    normal = {"Authorization": f"Bearer {token(14, 'n14')}", "Content-Type": "application/json"}

    for _ in range(90):
        try:
            if httpx.get(f"{BASE}/entry", headers=admin, timeout=3).status_code == 200:
                break
        except Exception:
            pass
        time.sleep(1)

    # 记录 legacy 表当前最大 id，结束时只删自己新增的行（保护线上已托管配置）
    with engine.connect() as c:
        legacy_max = c.execute(text("SELECT COALESCE(MAX(id),0) FROM ai_studio_server_config")).scalar()
        c.execute(text("DELETE FROM ai_image_provider_profiles WHERE tenant_id IN (:t, 999002)"), {"t": TENANT})
        c.execute(text("DELETE FROM ai_image_provider_profile_events WHERE tenant_id IN (:t, 999002)"), {"t": TENANT})
        c.commit()

    profile_gen = {
        "provider": "openai", "baseUrl": "https://api.openlux.ai/v1",
        "model": "gpt-image-2.5-sunburst-c", "apiMode": "images", "timeout": 600,
        "codexCli": False, "apiProxy": False, "responseFormatB64Json": True,
        "streamImages": False, "streamPartialImages": 1,
    }
    profile_plan = dict(profile_gen, model="gpt-5.6-luna", apiMode="responses")

    print("\n[1] 管理员发布 generation v1")
    r = httpx.post(f"{BASE}/profiles/publish", headers=admin, timeout=20, json={
        "slot": "generation", "profile": profile_gen, "api_key": TEST_KEY,
        "capabilities": {"aspect_ratios": ["1:1", "3:4"], "max_images": 4,
                         "output_formats": ["png", "jpeg"], "allow_compression": True},
    })
    ok = r.status_code == 200 and r.json().get("version") == 1 and r.json().get("is_active") is True
    check("发布 generation v1", ok, f"{r.status_code} {r.text[:200]}")
    body1 = r.text
    check("响应不含明文 Key", TEST_KEY not in body1)

    print("\n[2] 管理员发布 planning v1（slot 独立）")
    r = httpx.post(f"{BASE}/profiles/publish", headers=admin, timeout=20, json={
        "slot": "planning", "profile": profile_plan, "api_key": TEST_KEY2,
    })
    ok = r.status_code == 200 and r.json().get("version") == 1
    check("planning 独立从 v1 开始", ok, f"{r.status_code} {r.text[:200]}")
    check("planning 响应不含明文 Key", TEST_KEY2 not in r.text)

    print("\n[3] generation 再发布 v2，旧版本自动失效")
    r = httpx.post(f"{BASE}/profiles/publish", headers=admin, timeout=20, json={
        "slot": "generation", "profile": dict(profile_gen, model="gpt-image-3"), "api_key": "",
    })
    ok = r.status_code == 200 and r.json().get("version") == 2
    check("generation v2 发布（api_key 留空沿用）", ok, f"{r.status_code} {r.text[:200]}")

    items = httpx.get(f"{BASE}/profiles?slot=generation", headers=admin, timeout=20).json()["items"]
    check("版本列表含 2 个版本", len(items) == 2, str([i["version"] for i in items]))
    check("只有一个版本生效", sum(1 for i in items if i["is_active"]) == 1)
    check("最新版本生效", next(i for i in items if i["is_active"])["version"] == 2)

    print("\n[4] 普通用户越权全部 403")
    for method, path, payload in [
        ("GET", f"{BASE}/profiles", None),
        ("POST", f"{BASE}/profiles/publish", {"slot": "generation", "profile": profile_gen, "api_key": "x"}),
        ("POST", f"{BASE}/profiles/deactivate?slot=generation", None),
        ("DELETE", f"{BASE}/profiles/1", None),
        ("POST", f"{BASE}/profiles/1/test", None),
    ]:
        rr = httpx.request(method, path, headers=normal, timeout=20,
                           json=payload if payload is not None else None)
        check(f"普通用户 {method} {path.split('/api/ai-image/provider-config')[-1]} → 403",
              rr.status_code == 403, f"{rr.status_code}")

    print("\n[5] 普通用户可读项不含连接信息")
    r = httpx.get(f"{BASE}/entry", headers=normal, timeout=20)
    body = r.text
    check("entry 200", r.status_code == 200)
    for leak in ("baseUrl", "apiKey", "apiMode", "custom_providers", "openlux", TEST_KEY):
        check(f"entry 不含 {leak}", leak not in body)
    r = httpx.get(f"{BASE}/capabilities", headers=normal, timeout=20)
    cap = r.json()
    check("capabilities 200 且含 generation 白名单",
          r.status_code == 200 and cap["slots"]["generation"]["capabilities"].get("max_images") == 4)
    check("capabilities 不含连接信息",
          all(k not in r.text for k in ("baseUrl", "apiKey", "apiMode", "openlux")))
    check("capabilities 未配置槽位标记 configured=false",
          cap["slots"]["editing"]["configured"] is False)

    print("\n[6] Key 只以密文入库")
    with engine.connect() as c:
        row = c.execute(text(
            "SELECT api_key_ciphertext, key_hint, profile_json FROM ai_image_provider_profiles "
            "WHERE tenant_id=:t AND slot='planning' ORDER BY version DESC LIMIT 1"), {"t": TENANT}).fetchone()
    cipher, hint, pjson = row
    check("密文以 enc:v1: 开头", str(cipher).startswith("enc:v1:"))
    check("明文不在库中出现", TEST_KEY2 not in str(cipher))
    check("profile_json 不含 apiKey", "apiKey" not in pjson and "api_key" not in pjson)
    check("key_hint 为尾号", hint == "****8765", str(hint))

    print("\n[7] 跨租户隔离（服务层）")
    fake_other = SimpleNamespace(tenant_id=999002, id=5)
    with engine.connect() as c:
        pass
    from database.database import SessionLocal
    db = SessionLocal()
    try:
        SVC.publish_profile(db, fake_other, "generation", profile_gen, None, None, "sk-p0-other-0000")
    finally:
        db.close()
    items_t1 = httpx.get(f"{BASE}/profiles", headers=admin, timeout=20).json()["items"]
    check("租户1 看不到租户 999002 的配置",
          all(i.get("version") != 1 or i["slot"] != "generation" or i["is_active"] is False
              for i in items_t1 if i["slot"] == "generation") or len(items_t1) <= 3,
          f"共 {len(items_t1)} 条")
    with engine.connect() as c:
        n = c.execute(text("SELECT COUNT(*) FROM ai_image_provider_profiles WHERE tenant_id=999002")).scalar()
    check("租户 999002 自己的配置独立存在", n == 1, str(n))

    print("\n[8] 企业模式默认 off")
    r = httpx.get(f"{BASE}/entry", headers=admin, timeout=20).json()
    check("enterprise_mode=off 且 enabled=false",
          r["enterprise_mode"] == "off" and r["enabled"] is False, json.dumps(r, ensure_ascii=False))

    print("\n[9] proxy 强制覆盖 model（修复任意模型注入）")
    # 关键：这里可能有管理员真实托管的配置，绝不能覆盖或删除。
    # 先把原行完整快照下来，测完按原值还原；没有行才插一条测试行（结束时删除）。
    with engine.connect() as c:
        orig = c.execute(text(
            "SELECT id, provider, base_url, api_key, model FROM ai_studio_server_config "
            "WHERE tenant_id=:t AND slot='image' AND deleted_at IS NULL"), {"t": TENANT}).fetchone()
        if orig:
            proxy_row_id = orig[0]
            c.execute(text(
                "UPDATE ai_studio_server_config SET base_url='http://127.0.0.1:8099', "
                "api_key=:k, model='server-fixed-model' WHERE id=:i"),
                {"k": TEST_KEY, "i": proxy_row_id})
        else:
            proxy_row_id = None
            c.execute(text(
                "INSERT INTO ai_studio_server_config (tenant_id, slot, provider, base_url, api_key, model, updated_by) "
                "VALUES (:t,'image','relay','http://127.0.0.1:8099',:k,'server-fixed-model',5)"),
                {"t": TENANT, "k": TEST_KEY})
        c.commit()
    r = httpx.post("http://127.0.0.1:8002/api/ai-studio/proxy/image/v1/images/generations",
                   headers={"Authorization": "Bearer server-managed",
                            "X-ERP-Token": token(14, "n14"), "Content-Type": "application/json"},
                   json={"prompt": "x", "model": "evil-user-model"}, timeout=20)
    got = seen[-1] if seen else {"body": ""}
    sent_model = ""
    try:
        sent_model = json.loads(got["body"]).get("model", "")
    except ValueError:
        pass
    check("代理返回 200", r.status_code == 200, str(r.status_code))
    check("上游收到的是服务端配置模型", sent_model == "server-fixed-model", sent_model)
    check("前端传的 evil-user-model 被丢弃", "evil-user-model" not in got["body"])

    # ---------- 清理 ----------
    with engine.connect() as c:
        c.execute(text("DELETE FROM ai_image_provider_profiles WHERE tenant_id IN (:t, 999002)"), {"t": TENANT})
        c.execute(text("DELETE FROM ai_image_provider_profile_events WHERE tenant_id IN (:t, 999002)"), {"t": TENANT})
        # legacy 托管表：有原行就还原原值，没有就删掉本次测试插入的行
        if proxy_row_id:
            c.execute(text(
                "UPDATE ai_studio_server_config SET provider=:p, base_url=:b, api_key=:k, model=:m WHERE id=:i"),
                {"p": orig[1], "b": orig[2], "k": orig[3], "m": orig[4], "i": proxy_row_id})
        else:
            c.execute(text("DELETE FROM ai_studio_server_config WHERE id > :m"), {"m": legacy_max})
        c.commit()
        left = c.execute(text("SELECT COUNT(*) FROM ai_image_provider_profiles")).scalar()
        legacy = c.execute(text("SELECT COUNT(*) FROM ai_studio_server_config")).scalar()
    print(f"\n[清理] 配置表剩余 {left} 行；legacy 托管表剩余 {legacy} 行（既有数据未动）")
    srv.shutdown()

    passed = sum(1 for _, ok, _ in results if ok)
    total = len(results)
    print(f"\n===== 结果：{passed}/{total} 通过 =====")
    failed = [n for n, ok, _ in results if not ok]
    if failed:
        print("失败项：")
        for n in failed:
            print("  -", n)
    return 0 if passed == total else 1


if __name__ == "__main__":
    sys.exit(main())
