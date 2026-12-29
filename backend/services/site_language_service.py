# -*- coding: utf-8 -*-
"""店铺站点 → Listing 目标语言映射，以及店铺名/分组名到具体店铺的解析。

新品（开发机器人）保存并建立 platform_products 绑定后，翻译任务依据本模块
把英文 Listing 按每个店铺所属站点翻译成对应语言，回写到对应语言的平台信息行。

注意：stores.site 存的是中文国家/站点名（与 routers/product_page_info.py 的
site_market_map 口径一致），不是 US/DE 代码。
"""
from typing import Dict, List, Optional

from sqlalchemy import text
from sqlalchemy.orm import Session


# code：BCP-47 风格语言码（落 platform_products.extra_data.lang，做缓存/去重键）
# label：传给 AI 翻译提示词的语言名称
# english=True：英语站点，直接复用英文源文案，不调用翻译模型
SITE_LANGUAGE_MAP: Dict[str, Dict[str, object]] = {
    "美国": {"code": "en-US", "label": "美式英语", "english": True},
    "英国": {"code": "en-GB", "label": "英式英语", "english": True},
    "加拿大": {"code": "en-CA", "label": "英语（加拿大）", "english": True},
    "澳大利亚": {"code": "en-AU", "label": "英语（澳大利亚）", "english": True},
    "爱尔兰": {"code": "en-IE", "label": "英语（爱尔兰）", "english": True},
    "新加坡": {"code": "en-SG", "label": "英语（新加坡）", "english": True},
    "墨西哥": {"code": "es-MX", "label": "西班牙语（墨西哥）"},
    "西班牙": {"code": "es-ES", "label": "西班牙语（西班牙）"},
    "德国": {"code": "de-DE", "label": "德语（德国）"},
    "奥地利": {"code": "de-AT", "label": "德语（奥地利）"},
    "法国": {"code": "fr-FR", "label": "法语（法国）"},
    "意大利": {"code": "it-IT", "label": "意大利语"},
    "荷兰": {"code": "nl-NL", "label": "荷兰语"},
    "比利时": {"code": "fr-BE", "label": "法语（比利时）"},
    "波兰": {"code": "pl-PL", "label": "波兰语"},
    "瑞典": {"code": "sv-SE", "label": "瑞典语"},
    "巴西": {"code": "pt-BR", "label": "葡萄牙语（巴西）"},
    "日本": {"code": "ja-JP", "label": "日语"},
    "阿联酋": {"code": "ar-AE", "label": "阿拉伯语（阿联酋）"},
    "土耳其": {"code": "tr-TR", "label": "土耳其语"},
}


def language_for_site(site: Optional[str]) -> Optional[Dict[str, object]]:
    """中文站点名 → 语言配置；未配置（空站点/未知站点）返回 None。"""
    if not site:
        return None
    return SITE_LANGUAGE_MAP.get(str(site).strip())


def resolve_named_stores(db: Session, tenant_id: int, names: List[str]) -> Dict[str, List[dict]]:
    """把店铺名/店铺分组名解析为具体店铺。

    返回 {入参名称: [{"id","platform","name","site","lang_code","lang_label","english"}]}，
    同一入参可能命中多个店铺（分组 → 组内全部店铺）；按店铺 id 去重。
    与 product_development._sync_product_stores 的名称解析口径保持一致
    （stores.name 精确命中 + store_groups.name 精确命中），额外取出 site 字段。
    """
    result: Dict[str, List[dict]] = {n: [] for n in names}
    clean_names = [n.strip() for n in names if n and str(n).strip()]
    if not clean_names:
        return result

    placeholders = ",".join([f":n{i}" for i in range(len(clean_names))])
    params: dict = {"tid": tenant_id}
    for i, n in enumerate(clean_names):
        params[f"n{i}"] = n

    def _build(sid, platform, sname, site_raw):
        pf = (platform or "").strip()
        site = (site_raw or "").strip()
        if not site:
            # 沃尔玛等站点字段为空的店铺：按店铺名中的国家/默认美国站点兜底
            for cn in SITE_LANGUAGE_MAP:
                if cn in (sname or ""):
                    site = cn
                    break
            if not site and pf == "walmart":
                site = "美国"
        lang = language_for_site(site)
        if lang is None and not site:
            # 海外仓/TSA/沃尔玛等未配置站点的平台店铺默认按美式英语处理
            lang = SITE_LANGUAGE_MAP["美国"]
            site = "美国"
        return {
            "id": int(sid),
            "platform": pf,
            "name": sname or "",
            "site": site,
            "lang_code": str(lang["code"]) if lang else "",
            "lang_label": str(lang["label"]) if lang else "",
            "english": bool(lang.get("english")) if lang else False,
            "supported": lang is not None,
        }

    seen: Dict[str, set] = {n: set() for n in clean_names}
    for sid, platform, sname, site in db.execute(text(f"""
        SELECT s.id, s.platform, s.name, s.site FROM stores s
        WHERE s.tenant_id = :tid AND s.deleted_at IS NULL AND s.name IN ({placeholders})
    """), params).fetchall():
        item = _build(sid, platform, sname, site)
        bucket = result.setdefault(sname, [])
        if item["id"] not in seen.setdefault(sname, set()):
            seen[sname].add(item["id"])
            bucket.append(item)

    for sid, platform, gname, site in db.execute(text(f"""
        SELECT s.id, s.platform, sg.name, s.site FROM stores s
        JOIN store_groups sg ON sg.id = s.group_id AND sg.deleted_at IS NULL
        WHERE s.tenant_id = :tid AND s.deleted_at IS NULL AND sg.name IN ({placeholders})
    """), params).fetchall():
        item = _build(sid, platform, gname, site)
        bucket = result.setdefault(gname, [])
        if item["id"] not in seen.setdefault(gname, set()):
            seen[gname].add(item["id"])
            bucket.append(item)

    return result
