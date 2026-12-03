# -*- coding: utf-8 -*-
"""素材合成融合重设计 v2 的单测：场景设计解析/回退、融合失败回退草稿。

不触网：视觉/出图调用全部 monkeypatch；落盘目录指向 tmp，不碰真实产物。
"""
import base64
import io
import json
import os

import pytest
from PIL import Image

from services import asset_compose_service as ACS
from services import relay_image_service as RIS


@pytest.fixture()
def tmp_out(tmp_path, monkeypatch):
    """把 OUT_DIR/STATUS_FILE 指向临时目录，避免污染真实产物。"""
    monkeypatch.setattr(ACS, "OUT_DIR", str(tmp_path))
    monkeypatch.setattr(ACS, "STATUS_FILE", str(tmp_path / "_tasks.json"))
    return tmp_path


def _tiny_png() -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (32, 32), (200, 180, 160)).save(buf, format="PNG")
    return buf.getvalue()


class TestDesignScene:
    @pytest.fixture()
    def product_img(self, tmp_path):
        p = tmp_path / "product.png"
        p.write_bytes(_tiny_png())
        return str(p)

    def test_parses_designed_scene(self, product_img, monkeypatch):
        payload = json.dumps({
            "scene_prompt_en": "A sunny lemon-yellow picnic table with white linen, "
                               "fresh greenery props behind, soft daylight.",
            "scene_notes_cn": "柠檬黄野餐桌与产品色彩呼应",
        })
        monkeypatch.setattr(RIS, "_post_chat", lambda *a, **k: payload)

        out = ACS._design_scene(product_img, "D-柠檬纸盘")
        assert "lemon-yellow picnic" in out["scene_prompt_en"]
        assert out["scene_notes_cn"].startswith("柠檬")

    def test_invalid_json_raises(self, product_img, monkeypatch):
        monkeypatch.setattr(RIS, "_post_chat", lambda *a, **k: "抱歉我无法输出 JSON")
        with pytest.raises(RuntimeError, match="非 JSON"):
            ACS._design_scene(product_img, "")

    def test_too_short_brief_raises(self, product_img, monkeypatch):
        monkeypatch.setattr(RIS, "_post_chat", lambda *a, **k: '{"scene_prompt_en": "short"}')
        with pytest.raises(RuntimeError, match="过短"):
            ACS._design_scene(product_img, "")

    def test_fallback_brief_is_neutral(self):
        """兜底 brief 必须是中性场景，不再绑定任何具体主题。"""
        assert "fairy" not in ACS._SCENE_BRIEF.lower()
        assert "party" not in ACS._SCENE_BRIEF.lower()


class TestHarmonize:
    def test_returns_edited_bytes(self, tmp_path, monkeypatch):
        draft = tmp_path / "d.png"
        draft.write_bytes(_tiny_png())
        ref = tmp_path / "p.png"
        ref.write_bytes(_tiny_png())

        png_b64 = base64.b64encode(_tiny_png()).decode()
        monkeypatch.setattr(RIS, "_call",
                            lambda content, timeout=None: f"![img](data:image/png;base64,{png_b64})")
        # 校验调用形态：草稿 + 商品参考两张图都发出
        seen = {}

        def fake_call(content, timeout=None):
            seen["images"] = [c for c in content if c.get("type") == "image_url"]
            return f"![img](data:image/png;base64,{png_b64})"

        monkeypatch.setattr(RIS, "_call", fake_call)
        out = ACS._harmonize(str(draft), str(ref))
        assert out[:8] == b"\x89PNG\r\n\x1a\n"
        assert len(seen["images"]) == 2

    def test_without_ref_sends_single_image(self, tmp_path, monkeypatch):
        draft = tmp_path / "d.png"
        draft.write_bytes(_tiny_png())
        seen = {}

        def fake_call(content, timeout=None):
            seen["images"] = [c for c in content if c.get("type") == "image_url"]
            png_b64 = base64.b64encode(_tiny_png()).decode()
            return f"![img](data:image/png;base64,{png_b64})"

        monkeypatch.setattr(RIS, "_call", fake_call)
        ACS._harmonize(str(draft), None)
        assert len(seen["images"]) == 1


class TestCancelAndGenSeconds:
    """取消控制流与耗时口径（2026-11-30 状态机改造）。"""

    def _seed_task(self, tid: str, **extra) -> None:
        fields = dict(status="处理中", step="抠图", progress=20, created_at=1.0)
        fields.update(extra)
        ACS._set(tid, **fields)

    def test_cancel_sets_flag_and_terminal(self, tmp_out):
        self._seed_task("c1")
        out = ACS.cancel("c1")
        assert out["action"] == "已取消"
        data = ACS._load()
        assert data["c1"]["status"] == "已取消"
        assert data["c1"]["cancel_requested"] is True

    def test_cancel_rejects_terminal(self, tmp_out):
        self._seed_task("c2", status="已完成")
        with pytest.raises(RuntimeError, match="已结束"):
            ACS.cancel("c2")

    def test_check_cancel_raises_after_flag(self, tmp_out):
        self._seed_task("c3")
        ACS._check_cancel("c3")  # 未取消不抛
        ACS.cancel("c3")
        with pytest.raises(ACS.TaskCancelled):
            ACS._check_cancel("c3")

    def test_finalize_honours_cancel(self, tmp_out, monkeypatch):
        """取消标志存在时 _finalize 直接中断：不产出结果、不复活状态。"""
        bg = tmp_out / "bg.png"
        Image.new("RGB", (1600, 720), (230, 220, 210)).save(bg)
        a0 = tmp_out / "a0.png"
        Image.new("RGBA", (200, 200), (255, 120, 40, 255)).save(a0)
        self._seed_task("c4", cancel_requested=True)
        with pytest.raises(ACS.TaskCancelled):
            ACS._finalize("c4", [str(a0)], str(bg), product_ref=None)
        t = ACS._load()["c4"]
        # 终态由 _run/_resume_run 的 except TaskCancelled 分支落；此处验证 _finalize 自身
        # 未把任务写成"已完成"（不复活取消）
        assert t["status"] != "已完成"
        assert not t.get("result_image")

    def test_finalize_records_gen_seconds(self, tmp_out, monkeypatch):
        """scene_gen_seconds + 融合时长 → report.gen_seconds（不含排队/抠图/设计）。"""
        bg = tmp_out / "bg.png"
        Image.new("RGB", (1600, 720), (230, 220, 210)).save(bg)
        a0 = tmp_out / "a0.png"
        Image.new("RGBA", (200, 200), (255, 120, 40, 255)).save(a0)
        self._seed_task("g1", scene_gen_seconds=12.34)

        def fake_harmonize(draft_path, ref=None):
            Image.new("RGB", (1464, 600), (90, 60, 30)).save(draft_path)
            return _tiny_png()

        monkeypatch.setattr(ACS, "_harmonize", fake_harmonize)
        ACS._finalize("g1", [str(a0)], str(bg), product_ref=None)
        t = ACS._load()["g1"]
        assert t["report"]["harmonized"] is True
        gs = t["report"]["gen_seconds"]
        assert gs is not None and gs >= 12.34

    def test_get_stage_by_db_id(self, tmp_out):
        self._seed_task("s1", db_task_id=999, preview_image="/api/ai-image/asset-compose/media/s1_scene.png")
        meta = ACS.get_stage_by_db_id(999)
        assert meta is not None
        assert meta["stage"] == "抠图"
        assert meta["preview_image"].endswith("s1_scene.png")
        assert ACS.get_stage_by_db_id(12345) is None

    def test_resume_skips_cancelled(self, tmp_out):
        self._seed_task("r1", cancel_requested=True)
        ACS._set("r1", status="已取消", step="已取消")
        assert ACS.resume("r1") is None


class TestFinalizeFallback:
    def test_harmonize_failure_falls_back_to_draft(self, tmp_out, monkeypatch):
        """融合失败：结果图保持草稿内容，report 记录 harmonized=False 与错误。"""
        # 场景背景与两件小素材
        bg = tmp_out / "bg.png"
        Image.new("RGB", (1600, 720), (230, 220, 210)).save(bg)
        a0 = tmp_out / "a0.png"
        Image.new("RGBA", (200, 200), (255, 120, 40, 255)).save(a0)
        a1 = tmp_out / "a1.png"
        Image.new("RGBA", (180, 180), (60, 140, 220, 255)).save(a1)

        monkeypatch.setattr(ACS, "_harmonize", lambda *a, **k: (_ for _ in ()).throw(
            RuntimeError("中转站请求超时")))
        ACS._finalize("t1", [str(a0), str(a1)], str(bg), product_ref=None)

        tasks = json.loads(open(ACS.STATUS_FILE, encoding="utf-8").read())
        t = tasks["t1"]
        assert t["status"] == "已完成"
        assert t["report"]["harmonized"] is False
        assert "超时" in t["report"]["harmonize_error"]
        # 草稿留存可回看
        assert os.path.exists(tmp_out / "t1_draft.png")

    def test_harmonize_success_overwrites_result(self, tmp_out, monkeypatch):
        bg = tmp_out / "bg.png"
        Image.new("RGB", (1600, 720), (230, 220, 210)).save(bg)
        a0 = tmp_out / "a0.png"
        Image.new("RGBA", (200, 200), (255, 120, 40, 255)).save(a0)

        def fake_harmonize(draft_path, ref=None):
            Image.new("RGB", (1464, 600), (90, 60, 30)).save(draft_path)
            return _tiny_png()

        monkeypatch.setattr(ACS, "_harmonize", fake_harmonize)
        ACS._finalize("t2", [str(a0)], str(bg), product_ref=None)

        tasks = json.loads(open(ACS.STATUS_FILE, encoding="utf-8").read())
        t = tasks["t2"]
        assert t["report"]["harmonized"] is True
        with Image.open(tmp_out / "t2_result.png") as im:
            assert im.size[0] >= im.size[1]  # 融合输出宽幅
