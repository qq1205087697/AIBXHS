"""开发机器人新品增加「是否有变体」字段（ad_product_info.has_variant）

2026-12-22：添加新品页面新增「是否有变体」下拉（有变体/无变体），默认无变体。
幂等：列已存在时跳过建列；同时把早期默认值「无」/NULL 归一为「无变体」并修正列默认值。
"""
import pymysql
from config import get_settings


def migrate():
    settings = get_settings()
    conn = pymysql.connect(
        host=settings.DB_HOST,
        port=settings.DB_PORT,
        user=settings.DB_USER,
        password=settings.DB_PASSWORD,
        database=settings.DB_NAME,
    )

    try:
        with conn.cursor() as cursor:
            cursor.execute("SHOW COLUMNS FROM ad_product_info LIKE 'has_variant'")
            col_info = cursor.fetchone()
            if not col_info:
                cursor.execute(
                    "ALTER TABLE ad_product_info "
                    "ADD COLUMN has_variant VARCHAR(20) NULL DEFAULT '无变体' "
                    "COMMENT '是否有变体：有变体/无变体' AFTER urgency"
                )
                print("[OK] 添加 ad_product_info.has_variant 字段成功")
            else:
                print("[OK] ad_product_info.has_variant 字段已存在，执行数据归一与默认值修正")

            # 历史/早期默认值统一为前端字典值「无变体」
            cursor.execute(
                "UPDATE ad_product_info SET has_variant='无变体' "
                "WHERE has_variant IS NULL OR has_variant NOT IN ('有变体','无变体')"
            )
            normalized = cursor.rowcount
            cursor.execute(
                "ALTER TABLE ad_product_info ALTER COLUMN has_variant SET DEFAULT '无变体'"
            )
            conn.commit()
            print(f"[OK] 已归一 {normalized} 行历史值，列默认值=无变体")
    except Exception as e:
        print(f"[ERROR] 迁移过程出错：{e}")
        conn.rollback()
    finally:
        conn.close()


if __name__ == "__main__":
    migrate()
