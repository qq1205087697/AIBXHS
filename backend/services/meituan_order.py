"""美团外卖报价/下单/支付链接封装（meituan-cli，只创建未支付订单，支付由人工在美团收银台完成）。"""
import json
import subprocess

from services.meituan_menu import _cli_command


def _run(args, timeout: int = 180, expect_json: bool = True):
    base, env = _cli_command()
    try:
        proc = subprocess.run(
            base + list(args),
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=timeout, env=env,
        )
    except subprocess.TimeoutExpired:
        raise RuntimeError(f"meituan-cli {args[0]} 超时（{timeout}s）")
    out = (proc.stdout or "").strip()
    if proc.returncode != 0 or not out:
        lines = [ln.strip() for ln in (proc.stderr or out or "").splitlines() if ln.strip()]
        msg = lines[0] if lines else f"exit={proc.returncode}"
        raise RuntimeError(f"meituan-cli {args[0]} 失败：{msg[:300]}")
    if not expect_json:
        return out
    try:
        return json.loads(out)
    except Exception as e:
        raise RuntimeError(f"解析 meituan-cli {args[0]} 输出 JSON 失败：{e}")


def quote(shop_id: str, items: list) -> dict:
    """只读报价：返回 PricedCart（含 exact.quote 时才有真实结算价）。"""
    return _run(["quote", str(shop_id), *items, "--json"])


def place_order(shop_id: str, items: list, confirm_total: float, note: str = "") -> dict:
    """创建真实未支付订单（--confirm 必须等于当前报价总价）。返回 {orderId, quote}。"""
    args = ["order", str(shop_id), *items, f"--confirm={confirm_total}", "--cutlery=0"]
    if note:
        args.append(f"--note={note}")
    args.append("--json")
    return _run(args)


def pay_link(order_id: str) -> str:
    """取美团收银台支付链接（需人工在手机打开/美团 App 支付）。"""
    data = _run(["pay", str(order_id), "--json"])
    return str((data or {}).get("url") or "")


def cancel_order(order_id: str) -> str:
    return _run(["cancel", str(order_id), "--confirm"], expect_json=False)


def list_orders() -> list:
    data = _run(["orders", "--json"])
    return data if isinstance(data, list) else []
