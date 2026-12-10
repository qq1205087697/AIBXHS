# -*- coding: utf-8 -*-
"""P3 zones 校验 + P4 主图顺序 + P2 规则版 Art Direction 单元测试。"""
import io
import os
import sys

BACKEND = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, BACKEND)
sys.stdout.reconfigure(encoding="utf-8")

from services.ai_image_service import (  # noqa: E402
    _sanitize_zones,
    _order_images_by_clarity,
    resolve_art_direction,
    _render_art_direction,
)


def _jpeg(w: int, h: int) -> bytes:
    from PIL import Image
    buf = io.BytesIO()
    Image.new("RGB", (w, h), (200, 100, 100)).save(buf, format="JPEG")
    return buf.getvalue()


# ---------- P3 zones 校验 ----------

def test_zones_valid_passthrough():
    zones = [{"x": 0, "y": 0, "w": 0.4, "h": 1, "t": "txt"},
             {"x": 0.4, "y": 0, "w": 0.6, "h": 1, "t": "img"}]
    out = _sanitize_zones(zones)
    assert len(out) == 2
    assert out[1]["t"] == "img"


def test_zones_clip_and_drop_invalid():
    zones = [
        {"x": -0.1, "y": 0, "w": 0.3, "h": 1, "t": "img"},   # 越界 → 裁剪保留
        {"x": 0.5, "y": 0.5, "w": 0, "h": 0.5, "t": "img"},  # 宽 0 → 丢弃
        {"x": "abc", "y": 0, "w": 0.2, "h": 0.2, "t": "img"},  # 坐标非法 → 丢弃
        "not-a-dict",                                        # 非对象 → 丢弃
        {"x": 2, "y": 2, "w": 0.3, "h": 0.3, "t": "img"},    # 完全越界 → 丢弃
        {"x": 0.5, "y": 0, "w": 0.5, "h": 1, "t": "weird"},  # 类型非法 → 归一为 img
    ]
    out = _sanitize_zones(zones)
    assert len(out) == 2
    assert out[0]["x"] == 0.0 and out[0]["w"] == 0.2          # 左越界裁剪
    assert out[1]["t"] == "img"
    # 所有保留项均在 0–1 内且宽高 > 0
    for z in out:
        assert 0 <= z["x"] <= 1 and 0 <= z["y"] <= 1
        assert z["w"] > 0 and z["h"] > 0


def test_zones_empty_and_nonlist():
    assert _sanitize_zones(None) == []
    assert _sanitize_zones("x") == []


# ---------- P4 主图顺序 ----------

def test_p4_user_order_respected_when_first_clear():
    imgs = [("main.jpg", _jpeg(1080, 1080)), ("detail.jpg", _jpeg(2000, 2000))]
    out = _order_images_by_clarity(imgs)
    assert out[0][0] == "main.jpg"        # 首图已清晰 → 尊重用户顺序，不重排


def test_p4_fallback_reorder_when_first_tiny():
    imgs = [("thumb.jpg", _jpeg(175, 175)), ("big.jpg", _jpeg(1080, 1080))]
    out = _order_images_by_clarity(imgs)
    assert out[0][0] == "big.jpg"         # 首图过小 → 清晰度兜底重排


def test_p4_single_image_untouched():
    imgs = [("only.jpg", _jpeg(175, 175))]
    assert _order_images_by_clarity(imgs)[0][0] == "only.jpg"


# ---------- P2 Art Direction ----------

def test_p2_pet_product_resolved():
    d = resolve_art_direction("英欧冬季宠物保暖-蓝星-猫西高地-M", "", None, 0)
    assert d and d["category_id"] == "pet"
    assert d["scene"]
    text = _render_art_direction(d)
    assert "场景方向" in text and "以参考图为准" in text


def test_p2_party_product_resolved():
    d = resolve_art_direction("G-2027金色跨年流苏横幅", "派对悬挂装饰", None, 0)
    assert d and d["category_id"] == "party"


def test_p2_exclude_keyword_blocks_category():
    # 「宠物」排除词应阻止派对横幅误入派对类（宠物派对横幅 → pet 优先）
    d = resolve_art_direction("宠物生日派对帽", "", None, 0)
    assert d and d["category_id"] == "pet"


def test_p2_unknown_returns_none():
    assert resolve_art_direction("神秘商品X-9号", "", None, 0) is None


def test_p2_seq_rotation():
    scenes = set()
    for s in range(3):
        d = resolve_art_direction("生日派对气球套装", "", None, s)
        if d:
            scenes.add(d["scene"])
    assert len(scenes) >= 2               # 多张轮换出不同场景候选


def test_p2_render_unknown_no_injection():
    assert _render_art_direction(None) == ""


if __name__ == "__main__":
    fails = 0
    for name, fn in sorted(list(globals().items())):
        if name.startswith("test_") and callable(fn):
            try:
                fn()
                print(f"[OK] {name}")
            except AssertionError as e:
                fails += 1
                print(f"[FAIL] {name}: {e}")
            except Exception as e:  # noqa: BLE001
                fails += 1
                print(f"[ERROR] {name}: {type(e).__name__}: {e}")
    print(f"\n结论：{'PASS' if fails == 0 else f'FAIL({fails})'}")
    sys.exit(0 if fails == 0 else 1)
