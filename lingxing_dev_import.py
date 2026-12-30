# -*- coding: utf-8 -*-
"""领星在售 Listing 导入开发机器人（ad_product_info）—— 命令行入口

前置：先运行 lingxing_listing_import.py run 完成快照全量拉取。

用法（在仓库根目录 e:\\bxhs）：
  python lingxing_dev_import.py                # 只读预演（默认，不写任何业务表）
  python lingxing_dev_import.py --execute      # 真正写入开发机器人/按需补建产品
  python lingxing_dev_import.py --execute --no-create-products
                                               # 只关联精确同名产品，未命中不新建产品
  python lingxing_dev_import.py --tenant-id 1

去重规则：相同中文品名在开发机器人已存在（任意来源）则跳过；
产品管理复用既有同名匹配（精确 -> LIKE -> 新建），不会生成同名产品。
重复执行幂等：第二次 --execute 新增数应为 0。
"""
import argparse
import os
import sys

_BACKEND_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "backend")
if _BACKEND_DIR not in sys.path:
    sys.path.insert(0, _BACKEND_DIR)

# 加载 backend/.env（与 lingxing_api 保持一致的显式加载，独立进程也能拿到 DB 配置）
try:
    from dotenv import load_dotenv
    load_dotenv(os.path.join(_BACKEND_DIR, ".env"))
except Exception:
    pass


def _ensure_all_models_loaded() -> None:
    """独立脚本安全网：动态导入 models 下全部模块。

    models/__init__.py 未导出全部模型（如 ProductSelection），而 Tenant 的
    relationship 使用字符串引用；只导入 AdProductInfo 时，首次 ORM mapper
    配置会抛 InvalidRequestError。与 services.ai_image_service 同一处理方式。
    """
    import pkgutil
    import models  # noqa: F401

    for module in pkgutil.iter_modules(models.__path__):
        __import__(f"models.{module.name}")


def main() -> int:
    parser = argparse.ArgumentParser(description="领星在售 Listing 导入开发机器人")
    parser.add_argument("--tenant-id", type=int,
                        default=int(os.getenv("LINGXING_TENANT_ID", "1") or "1"))
    parser.add_argument("--execute", action="store_true",
                        help="真正执行写入；缺省为只读预演")
    parser.add_argument("--no-create-products", action="store_true",
                        help="未匹配到产品管理同名商品时不自动新建产品（product_code 留空）")
    parser.add_argument("--no-like-count", action="store_true",
                        help="预演时跳过 LIKE 兜底命中计数（更快）")
    args = parser.parse_args()

    _ensure_all_models_loaded()

    from database.database import SessionLocal
    from services.lingxing_dev_import import build_preview, run_import

    db = SessionLocal()
    try:
        if not args.execute:
            print("=" * 72)
            print("领星 -> 开发机器人 导入预演（DRY-RUN，不写库）")
            print("=" * 72)
            p = build_preview(db, args.tenant_id,
                              count_like_fallback=not args.no_like_count)
            print(f"租户 {p['tenant_id']}")
            print(f"  快照在售 offer 总数           : {p['on_sale_offers']}")
            print(f"  其中无中文名（跳过）          : {p['empty_name_offers']}")
            print(f"  折叠后中文品名数              : {p['distinct_names']}")
            print(f"  开发机器人已存在同名 -> 跳过  : {p['skipped_existing_names']} 个品名"
                  f"（覆盖 {p['skipped_existing_offers']} 条 offer）")
            print(f"  待新增开发机器人记录          : {p['new_names']} 个品名"
                  f"（覆盖 {p['new_offers']} 条 offer）")
            print(f"    - 精确同名可关联产品管理    : {p['product_exact_match']}")
            print(f"    - 经 LIKE 兜底可关联        : {p['product_like_fallback_match']}")
            print(f"    - 仍无匹配将新建产品        : {p['product_would_create']}")
            if p.get("would_create_names_sample"):
                print(f"    - 将新建产品名样本(最多30)  : {p['would_create_names_sample']}")
            print(f"  新品名样本(最多30)            : {p['new_names_sample']}")
            print("=" * 72)
            print("确认无误后执行：python lingxing_dev_import.py --execute")
            return 0

        print("=" * 72)
        print(f"领星 -> 开发机器人 正式导入  租户={args.tenant_id}  "
              f"自动新建产品={not args.no_create_products}")
        print("=" * 72)
        r = run_import(
            db,
            args.tenant_id,
            create_products=not args.no_create_products,
        )
        print("-" * 72)
        print("结果：", r)
        return 0 if r["failed"] == 0 else 2
    finally:
        db.close()


if __name__ == "__main__":
    raise SystemExit(main())
