# -*- coding: utf-8 -*-
"""清理 platform_products 重复行（按领星唯一口径：店铺 + SKU 唯一）

用法（在 backend 目录执行）：
    python scripts/cleanup_platform_product_duplicates.py            # 预览清理计划（不写库）
    python scripts/cleanup_platform_product_duplicates.py --execute  # 备份 + 合并 + 软删除
"""
import argparse
import json
import os
import sys

BACKEND_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if BACKEND_DIR not in sys.path:
    sys.path.insert(0, BACKEND_DIR)

from database.database import SessionLocal  # noqa: E402
from services.platform_product_dedupe import cleanup_duplicate_platform_products  # noqa: E402


def main():
    parser = argparse.ArgumentParser(description="清理平台商品重复行（店铺+SKU 唯一）")
    parser.add_argument("--tenant-id", type=int, default=1)
    parser.add_argument("--platform", default="amazon")
    parser.add_argument("--execute", action="store_true", help="实际执行清理（默认只预览）")
    parser.add_argument(
        "--backup-dir",
        default=os.path.join(BACKEND_DIR, "backups"),
        help="执行清理前的备份目录",
    )
    args = parser.parse_args()

    db = SessionLocal()
    try:
        result = cleanup_duplicate_platform_products(
            db,
            tenant_id=args.tenant_id,
            platform=args.platform,
            execute=args.execute,
            backup_dir=args.backup_dir,
        )
        print(json.dumps(result, ensure_ascii=False, indent=2, default=str))
    except Exception as e:
        db.rollback()
        print(f"清理失败: {type(e).__name__}: {e}", file=sys.stderr)
        sys.exit(1)
    finally:
        db.close()


if __name__ == "__main__":
    main()
