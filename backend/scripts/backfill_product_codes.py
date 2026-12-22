"""历史开发机器人新品缺失产品编号批量回填。

规则：
- 中文名精确匹配产品管理中有效产品：
  * 唯一匹配 -> 回填该编码；
  * 多个同名但只有一个成品(finished) -> 回填成品编码；
  * 多个同名成品（真歧义）-> 不自动选择，输出清单人工处理；
  * 无同名产品 -> 自动创建成品产品档案（BXHS-CP-#####）并回填。
- 不采用 LIKE 模糊匹配，避免错配。

用法：
  python scripts/backfill_product_codes.py                 # 只统计，不写库
  python scripts/backfill_product_codes.py --apply         # 实际写入数据库
"""
import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from dotenv import load_dotenv  # noqa: E402

load_dotenv(ROOT / ".env")

from sqlalchemy import text  # noqa: E402

from database.database import SessionLocal  # noqa: E402
from services.product_code_sync import ProductCodeIndex  # noqa: E402


def bulk_insert_products(db, rows):
    cols = [
        "tenant_id", "product_code", "name", "name_en", "product_type", "product_attribute",
        "category", "purchase_price", "status", "is_robot_monitored", "no_accessory", "local_quantity",
    ]
    for i in range(0, len(rows), 100):
        chunk = rows[i:i + 100]
        params = {}
        values_sql = []
        for ri, row in enumerate(chunk):
            ph = []
            for ci, col in enumerate(cols):
                key = f"p{ri}_{ci}"
                params[key] = row.get(col)
                ph.append(f":{key}")
            values_sql.append("(" + ",".join(ph) + ")")
        sql = f"INSERT INTO products ({', '.join(cols)}) VALUES {', '.join(values_sql)}"
        db.execute(text(sql), params)


def bulk_update_codes(db, updates, tenant_id):
    """updates: list[(id, record_id, product_code)]，分批多行 upsert 只更新 product_code"""
    for i in range(0, len(updates), 50):
        chunk = updates[i:i + 50]
        params = {"tid": tenant_id}
        for ri, (row_id, record_id, code) in enumerate(chunk):
            params[f"i{ri}"] = row_id
            params[f"r{ri}"] = record_id
            params[f"c{ri}"] = code
        # tenant_id / record_id 为 NOT NULL 无默认值，INSERT 语法需带上；冲突时只更新 product_code
        sql = (
            "INSERT INTO ad_product_info (id, record_id, tenant_id, product_code) VALUES "
            + ", ".join(f"(:i{ri}, :r{ri}, :tid, :c{ri})" for ri in range(len(chunk)))
            + " ON DUPLICATE KEY UPDATE product_code = VALUES(product_code)"
        )
        db.execute(text(sql), params)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--apply", action="store_true", help="实际写入数据库")
    parser.add_argument("--tenant-id", type=int, default=1)
    args = parser.parse_args()

    db = SessionLocal()
    try:
        idx = ProductCodeIndex(db, args.tenant_id)
        rows = db.execute(text("""
            SELECT id, record_id, TRIM(product_name_zh) AS zh, title_en, category, purchase_cost
            FROM ad_product_info
            WHERE tenant_id = :tid AND deleted_at IS NULL
              AND (product_code IS NULL OR TRIM(product_code) = '')
              AND product_name_zh IS NOT NULL AND TRIM(product_name_zh) <> ''
            ORDER BY id
        """), {"tid": args.tenant_id}).fetchall()
        print(f"待回填记录: {len(rows)}", flush=True)

        updates = []
        missing_rows = {}   # name -> [(id, record_id)]
        missing_info = {}   # name -> first row meta
        ambiguous = {}      # name -> {"codes": [...], "records": [...]}
        stats = {"matched": 0, "matched_finished": 0, "missing": 0, "ambiguous": 0}

        for row_id, record_id, zh, title_en, category, purchase_cost in rows:
            name = str(zh).strip()
            code, status, conflicts = idx.match(name)
            if code:
                stats[status] += 1
                updates.append((row_id, record_id, code))
            elif status == "missing":
                stats["missing"] += 1
                missing_rows.setdefault(name, []).append((row_id, record_id))
                if name not in missing_info:
                    missing_info[name] = {
                        "name_en": (title_en or "").strip()[:255] or None,
                        "category": (category or "").strip()[:100] or None,
                        "price": purchase_cost,
                    }
            else:
                stats["ambiguous"] += 1
                amb = ambiguous.setdefault(name, {"codes": conflicts, "records": []})
                amb["records"].append(record_id)

        # 为无匹配中文名批量创建成品产品档案（同名只建一个，多个新品共用）
        product_rows = []
        name_to_code = {}
        for name in missing_rows:
            code = idx.next_code()
            name_to_code[name] = code
            info = missing_info[name]
            product_rows.append({
                "tenant_id": args.tenant_id,
                "product_code": code,
                "name": name,
                "name_en": info["name_en"],
                "product_type": "finished",
                "product_attribute": "general",
                "category": info["category"],
                "purchase_price": info["price"],
                "status": "active",
                "is_robot_monitored": 1,
                "no_accessory": 0,
                "local_quantity": 0,
            })
        for name, recs in missing_rows.items():
            code = name_to_code[name]
            for row_id, record_id in recs:
                updates.append((row_id, record_id, code))

        print(
            f"匹配结果: 唯一匹配 {stats['matched']}，同名取成品 {stats['matched_finished']}，"
            f"无匹配自动建产品 {len(product_rows)} 个（覆盖 {stats['missing']} 条记录），"
            f"歧义未处理 {stats['ambiguous']} 条（{len(ambiguous)} 个名称）",
            flush=True,
        )
        if ambiguous:
            print("歧义清单（未回填，需人工处理）:", flush=True)
            for name, info in list(ambiguous.items())[:20]:
                print(f"  - {name} | 候选编码 {info['codes']} | 记录 {info['records']}", flush=True)

        if not args.apply:
            print("dry-run：未写入数据库（加 --apply 生效）", flush=True)
            return

        if product_rows:
            bulk_insert_products(db, product_rows)
            print(f"已新建产品档案 {len(product_rows)} 个", flush=True)
        if updates:
            bulk_update_codes(db, updates, args.tenant_id)
            print(f"已回填产品编号记录 {len(updates)} 条", flush=True)
        db.commit()
        print("事务已提交", flush=True)
    except Exception as e:
        db.rollback()
        print(f"回填失败已回滚: {e}", flush=True)
        raise
    finally:
        db.close()


if __name__ == "__main__":
    main()
