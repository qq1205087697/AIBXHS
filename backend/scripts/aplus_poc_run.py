"""A+ 第三阶段最小 PoC：三锁 vs 现有基准 的 A/B 对照（6 张冒烟）。

变量控制：同一产品、同一参考图、同一 seed 集合、同一工作流（append），
只有 571（module brief）与 572（后置契约）的文本结构不同。

  A 组（基准）= 现有 _build_prompt 通用 brief + 商品硬约束（无三锁）
  B 组（三锁）= 模块专属 brief + Product/Campaign Style/Output Contract

默认 --dry-run：只生成并落盘两组提示词到 _poc_output/prompts.json，不提交 ComfyUI。
加 --submit 才真正跑图；加 --priority 则逆序 front:true 把 6 张插到 ComfyUI 队首
（测试用，会抢在视频/超分任务前面，仅用于受控实验）。

用法：
  py -3.13 -u backend/scripts/aplus_poc_run.py --dry-run
  py -3.13 -u backend/scripts/aplus_poc_run.py --submit --priority
"""
import io
import json
import os
import sys
import time

BACKEND = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, BACKEND)
sys.stdout.reconfigure(encoding="utf-8")

import requests  # noqa: E402
from PIL import Image  # noqa: E402

from config import get_settings  # noqa: E402
from services import aplus_module_planner as P  # noqa: E402
from services.ai_image_service import (  # noqa: E402
    _build_prompt, _build_workflow, resolve_ratio_label,
    _resolve_aplus_workflow, _product_hard_constraints,
)

ROOT = os.path.dirname(BACKEND)
OUT = os.path.join(ROOT, "_poc_output")
PRODUCT_ID = 33574
SEEDS = [11111, 22222, 33333]
ASPECT = "21:9"
MP = 1.0

# 维京腰包事实卡：只写参考图可观察 / 产品名可确认的信息，未知项留空
FACT_CARD = {
    "product_identity": {
        "name": "欧洲中世纪维京战士腰包套装",
        "category": "服饰配件",
        "usage": "中世纪风格服饰搭配与主题装扮",
        "target_audience": "成人",
        "theme": "中世纪维京",
    },
    "components": [
        {"id": "pouch", "name": "翻盖腰包", "quantity": 1,
         "color": ["棕色"], "material": "皮革", "printed_details": [],
         "is_sold_item": True, "must_preserve": True},
        {"id": "belt", "name": "长皮带", "quantity": 1,
         "color": ["棕色"], "material": "皮革", "printed_details": [],
         "is_sold_item": True, "must_preserve": True},
        {"id": "pouch_small", "name": "编织小袋", "quantity": 1,
         "color": ["棕色"], "material": "皮革", "printed_details": [],
         "is_sold_item": True, "must_preserve": True},
        {"id": "ring", "name": "金属圆环", "quantity": 1,
         "color": ["金色"], "material": "金属", "printed_details": [],
         "is_sold_item": True, "must_preserve": True},
        {"id": "bracer", "name": "交叉绑带护腕", "quantity": 2,
         "color": ["棕色"], "material": "皮革", "printed_details": [],
         "is_sold_item": True, "must_preserve": True},
    ],
    "excluded_objects": ["真人面部", "任何文字", "绿裙本体"],
    "visual_identity": {
        "theme": "中世纪维京",
        "color_direction": "棕色做旧皮革为主、金色金属点缀",
        "photography_style": "商业产品摄影，真实皮革质感",
    },
}
ART = {"lighting": "暖调侧光", "scene": "石堡或木质室内背景",
       "category_label": "服饰配件", "style": "商业产品摄影", "composition": "商品居中"}


def _fetch(url: str) -> bytes:
    s = requests.Session()
    s.trust_env = False
    r = s.get(url, timeout=60)
    r.raise_for_status()
    return r.content


def _order_by_clarity(items):
    scored = []
    for name, data in items:
        try:
            im = Image.open(io.BytesIO(data))
            scored.append((im.width * im.height, name, data))
        except Exception:
            scored.append((0, name, data))
    scored.sort(key=lambda x: -x[0])
    return [(n, d) for _, n, d in scored]


def _load_refs():
    from sqlalchemy import create_engine, text
    eng = create_engine(get_settings().DATABASE_URL)
    with eng.connect() as c:
        r = c.execute(text(
            "SELECT product_code,name,main_image,images FROM products WHERE id=:i"),
            {"i": PRODUCT_ID}).mappings().first()
    if not r:
        raise SystemExit(f"产品 {PRODUCT_ID} 不存在")
    urls = json.loads(r["images"] or "[]")
    if r["main_image"] and r["main_image"] not in urls:
        urls.insert(0, r["main_image"])
    picked = _order_by_clarity([(os.path.basename(u), _fetch(u)) for u in urls[:3]])
    print(f"产品：{r['name']}（{r['product_code']}）")
    print("参考图按清晰度：" + "、".join(n for n, _ in picked))
    return r, picked


def _plan():
    """产出 A/B × 3 模块的 571 / 572 文本，严格只差文本结构。"""
    il = P.build_identity_lock(FACT_CARD, FACT_CARD["product_identity"]["name"])
    sl = P.build_style_lock(FACT_CARD, ART)
    modules = P.build_module_plan()
    hard = _product_hard_constraints(FACT_CARD["product_identity"]["name"], FACT_CARD)
    product_info = "品名：" + FACT_CARD["product_identity"]["name"]

    jobs = []
    for (kind, seed) in zip([m["kind"] for m in modules], SEEDS):
        mod = next(m for m in modules if m["kind"] == kind)
        # A：现有通用 brief（走 aplus_advanced 模板，no_text）+ 商品硬约束
        a_571 = _build_prompt(
            "aplus_advanced", product_info, "", "US 美国；英语；亚马逊",
            no_text=True, fact_card=FACT_CARD,
        )
        a_572 = hard
        # B：模块专属 brief + 三锁契约（PIL 原样 + CSL 统一 + Output Contract）
        b_571 = P.build_module_brief_text(mod, il)
        b_572 = P.build_contract_text(il, sl)
        jobs.append({
            "kind": kind, "seed": seed,
            "A": {"571": a_571, "572": a_572},
            "B": {"571": b_571, "572": b_572},
        })
    return jobs


def _comfy():
    s = get_settings()
    return s.H3_BASE_URL.rstrip("/"), (s.H3_AUTH_USER, s.H3_AUTH_PASSWORD)


def _upload(session, base, auth, name, data):
    r = session.post(base + "/upload/image", auth=auth,
                     files={"image": (name, data)}, data={"type": "input"}, timeout=60)
    r.raise_for_status()
    return r.json()["name"]


def _wait(session, base, auth, pid, timeout_min=30):
    deadline = time.time() + timeout_min * 60
    last_log = 0
    while time.time() < deadline:
        time.sleep(4)
        if time.time() - last_log >= 30:
            print(f"    等待 {pid[:8]} ...", flush=True)
            last_log = time.time()
        try:
            h = session.get(base + "/history/" + pid, auth=auth, timeout=20).json()
        except Exception:
            continue
        item = h.get(pid)
        if not item:
            continue
        status = (item.get("status") or {}).get("status_str") or ""
        if status == "error":
            return None, str((item.get("status") or {}).get("messages"))[:300]
        done = (item.get("status") or {}).get("completed", False)
        if done:
            for out in (item.get("outputs") or {}).values():
                for f in out.get("images", []):
                    return f, None
            return None, "完成但无输出图"
    return None, "超时"


def _cleanup_orphans(session, base, auth):
    """清掉上一轮遗留的 POC-* 排队任务（其轮询进程已中断，留着只会白占队列）。

    只删 filename_prefix 以 POC- 开头的 pending 条目，不碰任何视频/超分/其他生图任务。
    """
    q = session.get(base + "/queue", auth=auth, timeout=20).json()
    pend = q.get("queue_pending") or []
    orphans = []
    for entry in pend:
        if not (isinstance(entry, (list, tuple)) and len(entry) > 2):
            continue
        wf = entry[2]
        prefixes = [
            v.get("inputs", {}).get("filename_prefix", "")
            for v in wf.values() if isinstance(v, dict) and v.get("class_type") == "SaveImage"
        ]
        if any(str(p).startswith("POC-") for p in prefixes):
            orphans.append(entry[1])
    if orphans:
        session.post(base + "/queue", auth=auth,
                     json={"delete": orphans}, timeout=20)
    print(f"清理遗留 POC 排队任务：{len(orphans)} 个")
    return len(orphans)


def _run(jobs, refs, priority=False):
    base, auth = _comfy()
    session = requests.Session()
    wf_path = _resolve_aplus_workflow()
    if not wf_path:
        raise SystemExit("append 工作流未解析到；检查 IMAGE_APLUS_PROMPT_MODE")
    names = [_upload(session, base, auth, n, d) for n, d in refs]
    print(f"参考图已上传：{names}")
    _cleanup_orphans(session, base, auth)

    # 构造子项；默认跳过已出图的（避免重跑覆盖成功结果），--force 强制全部重跑
    force = "--force" in sys.argv
    tasks = []
    for job in jobs:
        for group in ("A", "B"):
            exist = os.path.join(OUT, f"{group}_{job['kind']}_seed{job['seed']}.png")
            if not force and os.path.exists(exist):
                print(f"跳过已有：{exist}")
                continue
            wf = _build_workflow(
                prompt=job[group]["571"], aspect_ratio=ASPECT, seed=job["seed"],
                image_names=names, filename_prefix=f"POC-{group}-{job['kind']}",
                megapixels=MP, workflow_path=wf_path,
                layout_contract=job[group]["572"], encode_images=True,
            )
            tasks.append({"group": group, "kind": job["kind"],
                          "seed": job["seed"], "wf": wf})

    # 插队：逆序 front:true 提交，使最终队列顺序为 A-hero, B-hero, A-lifestyle, ...
    # 不插队则正序普通提交（保留原有行为）
    submit_order = list(reversed(tasks)) if priority else tasks
    for t in submit_order:
        payload = {"prompt": t["wf"]}
        if priority:
            payload["front"] = True
        resp = session.post(base + "/prompt", auth=auth,
                            json=payload, timeout=30).json()
        t["pid"] = resp["prompt_id"]
        print(f"提交 {t['group']}/{t['kind']} seed={t['seed']} "
              f"pid={resp['prompt_id']}{' [front]' if priority else ''}")

    # 统一轮询（按提交后队列顺序）
    results = []
    for t in tasks:
        f, err = _wait(session, base, auth, t["pid"])
        if err:
            print(f"  {t['group']}/{t['kind']} 失败：{err}")
            results.append({"group": t["group"], "kind": t["kind"], "error": err})
            continue
        r = session.get(base + "/view", auth=auth, params=f, timeout=120)
        out = os.path.join(OUT, f"{t['group']}_{t['kind']}_seed{t['seed']}.png")
        open(out, "wb").write(r.content)
        print(f"  → {out}")
        results.append({"group": t["group"], "kind": t["kind"], "path": out,
                        "seed": t["seed"]})
    return results


def main():
    os.makedirs(OUT, exist_ok=True)
    jobs = _plan()
    # --kinds hero,detail：只跑指定模块（用于补跑被中断的子项）
    if "--kinds" in sys.argv:
        ix = sys.argv.index("--kinds")
        wanted = [k.strip() for k in sys.argv[ix + 1].split(",")] if ix + 1 < len(sys.argv) else []
        jobs = [j for j in jobs if j["kind"] in wanted]
        print(f"过滤模块：{wanted} → {len(jobs)} 个")
    # 落盘提示词（A/B 对照证据）
    with open(os.path.join(OUT, "prompts.json"), "w", encoding="utf-8") as f:
        json.dump(jobs, f, ensure_ascii=False, indent=2)
    print(f"提示词已落盘：{os.path.join(OUT, 'prompts.json')}（{len(jobs)} 模块 × A/B）")
    for j in jobs:
        print(f"  {j['kind']}: A571={len(j['A']['571'])}字 A572={len(j['A']['572'])}字 | "
              f"B571={len(j['B']['571'])}字 B572={len(j['B']['572'])}字")
    if "--submit" not in sys.argv:
        print("\n[dry-run] 未提交 ComfyUI。加 --submit 才跑图；加 --priority 插队到队首。")
        return
    r, refs = _load_refs()
    results = _run(jobs, refs, priority=("--priority" in sys.argv))
    with open(os.path.join(OUT, "results.json"), "w", encoding="utf-8") as f:
        json.dump(results, f, ensure_ascii=False, indent=2)


if __name__ == "__main__":
    main()
