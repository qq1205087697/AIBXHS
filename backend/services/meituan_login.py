"""美团账号自动登录：调用 Node 脚本驱动 Chrome，手机号 + OA 验证码转发器短信自动完成登录。"""
import json
import os
import shutil
import subprocess
from pathlib import Path
from urllib.parse import quote

from config import get_settings


def auto_login(phone: str, forwarder_token: str, platform: str = "美团", timeout: int = 150) -> dict:
    """运行自动登录脚本；成功时已写入 meituan-cli 的 session.json。"""
    phone = (phone or "").strip()
    token = (forwarder_token or "").strip()
    if not phone:
        raise RuntimeError("未配置美团账号手机号")
    if not token:
        raise RuntimeError("未找到可用的验证码转发器（模板 token 为空）")
    settings = get_settings()
    root = Path(__file__).resolve().parents[1]
    script = root / "scripts" / "meituan_auto_login.mjs"
    if not script.exists():
        raise RuntimeError("自动登录脚本不存在（backend/scripts/meituan_auto_login.mjs）")
    node = shutil.which("node") or "node"
    port = getattr(settings, "PORT", 8002) or 8002
    sms_url = (
        f"http://127.0.0.1:{port}/api/oa/sms/open/latest"
        f"?token={quote(token)}&platform={quote(platform or '美团')}&limit=5"
    )
    home = (getattr(settings, "MEITUAN_CLI_HOME", "") or "").strip() or str(root / "data" / "meituan-cli")
    env = os.environ.copy()
    env["MEITUAN_CLI_HOME"] = home
    browser = (getattr(settings, "MEITUAN_CLI_BROWSER", "") or "").strip()
    if browser:
        env["MEITUAN_CLI_BROWSER"] = browser
    try:
        proc = subprocess.run(
            [node, str(script), phone, sms_url, home, str(int(timeout))],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=int(timeout) + 60, env=env,
        )
    except subprocess.TimeoutExpired:
        raise RuntimeError(f"自动登录超时（{timeout + 60}s）")
    merged = (proc.stdout or "") + "\n" + (proc.stderr or "")
    res = None
    for line in merged.splitlines():
        if line.startswith("__RESULT__"):
            try:
                res = json.loads(line[len("__RESULT__"):])
            except Exception:
                res = None
    if not res:
        lines = [x.strip() for x in merged.splitlines() if x.strip()]
        raise RuntimeError("自动登录脚本未返回结果：" + (lines[0][:200] if lines else f"exit={proc.returncode}"))
    if not res.get("success"):
        raise RuntimeError(str(res.get("message") or "自动登录失败")[:400])
    return res


def session_exists() -> bool:
    settings = get_settings()
    root = Path(__file__).resolve().parents[1]
    home = (getattr(settings, "MEITUAN_CLI_HOME", "") or "").strip() or str(root / "data" / "meituan-cli")
    return (Path(home) / "session.json").exists()
