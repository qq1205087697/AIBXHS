"""验收：图片工作台「设置」服务端持久化（租户级、版本化）。

覆盖：
1. 首次保存 / 读取 / Key 掩码 / 忽略偏好键
2. 版本冲突 409（含"If-Match"）
3. 只改模型时 Key 沿用
4. 生效配置清空 Key → 400 阻断
5. 切换生效配置 + 新 Key → 旧配置 reveal 失败、新配置 reveal 成功
6. 明文查看限流 429
7. 普通用户 403（GET/PUT/reveal）
8. /entry 只下发代理视图（无真实上游、无 Key、无 Manifest）
9. 代理目标优先读 settings（含 legacy 回退）
10. 测试数据全量清理（按 id 水位线删除，不碰既有数据）

用法：
    cd backend && python scripts/verify_ai_studio_settings.py
"""
import os
import sys
import time

sys.path.insert(0, os.getcwd())
sys.stdout.reconfigure(encoding="utf-8")

import httpx  # noqa: E402
import jwt  # noqa: E402
from sqlalchemy import text  # noqa: E402

import importlib  # noqa: E402
import pkgutil  # noqa: E402
import models as _models  # noqa: E402

for _m in pkgutil.iter_modules(_models.__path__):
    importlib.import_module(f"models.{_m.name}")

from config import get_settings  # noqa: E402
from database.database import engine  # noqa: E402

S = get_settings()
BASE = "http://127.0.0.1:8002/api/ai-studio"
TENANT = 1
PASS, FAIL = [], []


def check(name: str, cond: bool, detail: str = "") -> None:
    (PASS if cond else FAIL).append(name)
    print(f"  {'PASS' if cond else 'FAIL'}  {name}" + (f"  → {detail}" if detail and not cond else ""))


def token(uid: int, name: str) -> str:
    return jwt.encode({"sub": name, "uid": uid, "tid": TENANT, "exp": int(time.time()) + 3600},
                      S.SECRET_KEY, algorithm=S.ALGORITHM)


ADMIN = token(5, "k")
NORMAL = token(14, "覃艳玲")
HA = {"Authorization": f"Bearer {ADMIN}", "Content-Type": "application/json"}
HN = {"Authorization": f"Bearer {NORMAL}", "Content-Type": "application/json"}


def profile(pid: str, name: str, model: str, key: str = "", **extra):
    base = {
        "id": pid,
        "name": name,
        "provider": "openai",
        "baseUrl": "https://api.openlux.ai/v1",
        "model": model,
        "apiMode": "images",
        "timeout": 600,
        "codexCli": False,
        "apiProxy": False,
        "responseFormatB64Json": True,
        "streamImages": False,
        "apiKey": key,
    }
    base.update(extra)
    return base


def main() -> None:
    for _ in range(90):
        try:
            if httpx.get(f"{BASE}/config", headers=HA, timeout=3).status_code == 200:
                break
        except Exception:
            pass
        time.sleep(1)

    with engine.connect() as c:
        watermarks = {
            "settings": c.execute(text("SELECT COALESCE(MAX(id),0) FROM ai_studio_settings")).scalar(),
            "secrets": c.execute(text("SELECT COALESCE(MAX(id),0) FROM ai_studio_profile_secrets")).scalar(),
            "events": c.execute(text("SELECT COALESCE(MAX(id),0) FROM ai_studio_settings_events")).scalar(),
        }
    print(f"\n[水位线] {watermarks}")

    try:
        print("\n[1] 首次读取（应为空）")
        r = httpx.get(f"{BASE}/settings", headers=HA, timeout=15)
        body = r.json()
        check("GET /settings 200", r.status_code == 200, r.text[:120])
        check("初始 version=0", body.get("version") == 0, str(body.get("version")))
        check("初始 has_server_settings=false", body.get("has_server_settings") is False)

        print("\n[2] 首次保存（v0 → v1）")
        payload = {
            "base_version": 0,
            "settings": {
                "profiles": [
                    profile("p-img-a", "生图 · OpenLux", "gpt-image-2.5-sunburst-c", "sk-test-aaaa"),
                    profile("p-img-b", "生图 · 备用", "gpt-image-2", ""),
                ],
                "activeProfileId": "p-img-a",
                "amazonPlannerProfileId": "",
                "seedreamEditorProfileId": "",
                "apiSetupMode": "standard",
                "customProviders": [],
                "enterSubmit": True,          # 偏好键，应被忽略
                "agentMaxToolRounds": 9,      # 偏好键，应被忽略
            },
            "capabilities": {"aspect_ratios": ["1:1", "3:4"], "max_images": 4},
        }
        r = httpx.put(f"{BASE}/settings", headers=HA, json=payload, timeout=20)
        saved = r.json()
        check("PUT /settings 200", r.status_code == 200, r.text[:200])
        check("version=1", saved.get("version") == 1, str(saved.get("version")))
        stored_profiles = (saved.get("settings") or {}).get("profiles") or []
        check("返回的 profile 不含明文 Key",
              all(p.get("apiKey") == "" for p in stored_profiles),
              str([p.get("apiKey") for p in stored_profiles]))
        check("key_hints 只有已填 Key 的那套",
              saved.get("key_hints") == {"p-img-a": "****aaaa"}, str(saved.get("key_hints")))
        check("偏好键被忽略并回告", "enterSubmit" in (saved.get("ignored_keys") or []),
              str(saved.get("ignored_keys")))

        print("\n[3] 读回（Key 只剩尾号）")
        r = httpx.get(f"{BASE}/settings", headers=HA, timeout=15)
        got = r.json()
        check("读回 version=1", got.get("version") == 1)
        check("读回 settings 不含 apiKey 明文",
              "sk-test-aaaa" not in r.text, "响应体里出现了明文 Key")
        check("capabilities 落库", (got.get("capabilities") or {}).get("max_images") == 4)

        print("\n[4] 版本冲突（仍以 v0 保存）")
        r = httpx.put(f"{BASE}/settings", headers=HA, json=payload, timeout=20)
        detail = r.json().get("detail") or {}
        check("冲突返回 409", r.status_code == 409, str(r.status_code))
        check("409 带当前版本", detail.get("current_version") == 1, str(detail))

        print("\n[5] 只改模型、Key 留空 → 沿用")
        payload_v1 = {
            "base_version": 1,
            "settings": {
                **payload["settings"],
                "profiles": [
                    profile("p-img-a", "生图 · OpenLux", "gpt-image-3", ""),
                    profile("p-img-b", "生图 · 备用", "gpt-image-2", ""),
                ],
            },
        }
        r = httpx.put(f"{BASE}/settings", headers=HA, json=payload_v1, timeout=20)
        saved2 = r.json()
        check("第二次保存 200 / v2", r.status_code == 200 and saved2.get("version") == 2,
              f"{r.status_code} {saved2.get('version')}")
        check("Key 尾号沿用", (saved2.get("key_hints") or {}).get("p-img-a") == "****aaaa",
              str(saved2.get("key_hints")))
        check("模型已更新",
              ((saved2.get("settings") or {}).get("profiles") or [{}])[0].get("model") == "gpt-image-3")

        print("\n[6] 生效配置清空 Key → 400 阻断")
        clear_payload = {
            "base_version": 2,
            "settings": {
                **payload["settings"],
                "profiles": [
                    profile("p-img-a", "生图 · OpenLux", "gpt-image-3", "__CLEAR__"),
                    profile("p-img-b", "生图 · 备用", "gpt-image-2", ""),
                ],
            },
        }
        r = httpx.put(f"{BASE}/settings", headers=HA, json=clear_payload, timeout=20)
        check("清空生效配置 Key 被拒 400", r.status_code == 400, f"{r.status_code} {r.text[:120]}")
        check("错误信息点明原因", "Key" in (r.json().get("detail") or ""), r.text[:120])

        print("\n[7] 切换生效配置 + 给新配置填 Key")
        switch_payload = {
            "base_version": 2,
            "settings": {
                **payload["settings"],
                "activeProfileId": "p-img-b",
                "profiles": [
                    profile("p-img-a", "生图 · OpenLux", "gpt-image-3", "__CLEAR__"),
                    profile("p-img-b", "生图 · 备用", "gpt-image-2", "sk-test-bbbb"),
                ],
            },
        }
        r = httpx.put(f"{BASE}/settings", headers=HA, json=switch_payload, timeout=20)
        saved3 = r.json()
        check("切换保存 200 / v3", r.status_code == 200 and saved3.get("version") == 3,
              f"{r.status_code} {saved3.get('version')}")
        check("key_hints 只剩新配置", saved3.get("key_hints") == {"p-img-b": "****bbbb"},
              str(saved3.get("key_hints")))
        check("capabilities 继承未被清空",
              (saved3.get("capabilities") or {}).get("max_images") == 4, str(saved3.get("capabilities")))

        print("\n[8] 查看明文")
        r = httpx.post(f"{BASE}/settings/profiles/p-img-a/reveal-key", headers=HA, timeout=15)
        check("已清空的配置 reveal 400", r.status_code == 400, f"{r.status_code} {r.text[:100]}")
        r = httpx.post(f"{BASE}/settings/profiles/p-img-b/reveal-key", headers=HA, timeout=15)
        check("有 Key 的配置 reveal 200", r.status_code == 200, r.text[:100])
        check("明文正确", (r.json() or {}).get("api_key") == "sk-test-bbbb")

        print("\n[9] 明文查看限流（1 分钟 3 次）")
        codes = []
        for _ in range(3):
            codes.append(httpx.post(f"{BASE}/settings/profiles/p-img-b/reveal-key",
                                    headers=HA, timeout=15).status_code)
        check("第 2、3 次仍 200，第 4 次 429", codes == [200, 200, 429], str(codes))

        print("\n[10] 普通用户越权")
        check("GET /settings 403", httpx.get(f"{BASE}/settings", headers=HN, timeout=15).status_code == 403)
        check("PUT /settings 403", httpx.put(f"{BASE}/settings", headers=HN,
                                             json={"base_version": 3, "settings": payload["settings"]},
                                             timeout=15).status_code == 403)
        check("reveal 403", httpx.post(f"{BASE}/settings/profiles/p-img-b/reveal-key",
                                       headers=HN, timeout=15).status_code == 403)

        print("\n[11] 普通用户 /entry 只给代理视图")
        r = httpx.get(f"{BASE}/entry", headers=HN, timeout=15)
        entry = r.json()
        entry_text = r.text
        check("entry 200", r.status_code == 200, r.text[:120])
        check("entry 不含真实上游", "openlux" not in entry_text, "泄露了真实 baseUrl")
        check("entry 不含 Key 明文", "sk-test" not in entry_text, "泄露了 Key")
        check("entry 不含 Manifest", "customProviders" not in entry_text, "泄露了 Manifest")
        check("entry 的 baseUrl 是代理地址",
              all("/api/ai-studio/proxy/" in p.get("baseUrl", "") for p in entry.get("profiles") or []),
              str([p.get("baseUrl") for p in entry.get("profiles") or []]))
        check("entry 带版本号", entry.get("version") == 3, str(entry.get("version")))

        print("\n[12] 代理目标优先读 settings")
        from services.ai_studio_settings_service import resolve_proxy_target as settings_target
        # 服务层需要 db session
        from database.database import SessionLocal
        db = SessionLocal()
        try:
            hit = settings_target(db, TENANT, "image")
            check("按槽位 image 解析到生效配置 p-img-b", (hit or {}).get("profile_id") == "p-img-b",
                  str({k: v for k, v in (hit or {}).items() if k != "api_key"}))
            check("解析出的 Key 是新版本", (hit or {}).get("api_key") == "sk-test-bbbb")
            check("解析出的 baseUrl 是真实上游",
                  (hit or {}).get("base_url") == "https://api.openlux.ai/v1", str(hit and hit.get("base_url")))
        finally:
            db.close()

        print("\n[13] /config 带版本号")
        conf = httpx.get(f"{BASE}/config", headers=HA, timeout=15).json()
        check("/config 返回 settings_version=3", conf.get("settings_version") == 3,
              str(conf.get("settings_version")))

    finally:
        print("\n[清理] 删除本次测试写入的行（按水位线）")
        with engine.connect() as c:
            c.execute(text("DELETE FROM ai_studio_settings_events WHERE id > :i"),
                      {"i": watermarks["events"]})
            c.execute(text("DELETE FROM ai_studio_profile_secrets WHERE id > :i"),
                      {"i": watermarks["secrets"]})
            c.execute(text("DELETE FROM ai_studio_settings WHERE id > :i"),
                      {"i": watermarks["settings"]})
            c.commit()
            left = c.execute(text("SELECT COUNT(*) FROM ai_studio_settings WHERE tenant_id=:t"),
                             {"t": TENANT}).scalar()
            print(f"  剩余 settings 行数: {left}")

        # legacy 回退仍在（真实托管 2 行不应被影响）
        from services.ai_studio_service import resolve_proxy_target as legacy_target
        from database.database import SessionLocal
        db = SessionLocal()
        try:
            legacy = legacy_target(db, TENANT, "image")
            check("清理后代理回退到 legacy 托管表",
                  bool(legacy and legacy.get("base_url") == "https://api.openlux.ai"),
                  str({k: v for k, v in (legacy or {}).items() if k != "api_key"}))
        finally:
            db.close()

    print(f"\n结果: {len(PASS)} 通过 / {len(FAIL)} 失败")
    if FAIL:
        print("失败项:", FAIL)
        sys.exit(1)


if __name__ == "__main__":
    main()
