# -*- coding: utf-8 -*-
"""迁移：product_page_info 表新增 total_score 字段（总分落库）

总分由 9 个评分字段 + 竞品价格得分计算得出。落库目的：前端列表支持按总分
排序（4 万+ 行数据动态计算排序过慢）。触发重算路径：
①路由 加/删竞品价格（影响竞品价格得分）
②全量评分流水线 traffic_score 阶段回填评分字段后

执行：python backend/migrations/add_total_score.py
幂等：字段已存在时跳过（存量回填仅在新建字段时执行）。
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sqlalchemy import text

from database.database import SessionLocal, engine


def _backfill():
    """存量数据回填：按当前评分字段计算总分写入 total_score"""
    from routers.product_page_info import calc_competitor_price_score, calc_total_score

    db = SessionLocal()
    try:
        rows = db.execute(text(
            "SELECT id, title_rating, description_rating, keywords_rating, image_rating, "
            "star_rating, ad_rating, aplus_rating, video_rating, product_description_rating, "
            "price, competitor_price FROM product_page_info"
        )).mappings().fetchall()
        params = []
        for r in rows:
            _, cs = calc_competitor_price_score(r["price"], r["competitor_price"])
            ts = calc_total_score(
                r["title_rating"], r["description_rating"], r["keywords_rating"], r["image_rating"],
                r["star_rating"], r["ad_rating"], r["aplus_rating"], r["video_rating"],
                r["product_description_rating"], cs,
            )
            params.append({"ts": ts, "rid": r["id"]})
        for i in range(0, len(params), 1000):
            db.execute(text("UPDATE product_page_info SET total_score = :ts WHERE id = :rid"),
                       params[i:i + 1000])
        db.commit()
        print(f"存量回填完成：{len(params)} 条")
    finally:
        db.close()


def main():
    db = SessionLocal()
    try:
        exists = db.execute(text(
            "SELECT COUNT(*) FROM information_schema.COLUMNS "
            "WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'product_page_info' "
            "AND COLUMN_NAME = 'total_score'"
        )).scalar()
        if exists:
            print("字段 total_score 已存在，跳过")
            return
        with engine.begin() as conn:
            conn.execute(text(
                "ALTER TABLE product_page_info ADD COLUMN total_score "
                "INT NOT NULL DEFAULT 0 COMMENT '总分（9个评分字段+竞品价格得分，变更时重算落库）'"
            ))
            conn.execute(text(
                "ALTER TABLE product_page_info ADD INDEX idx_ppi_total_score (total_score)"
            ))
        print("已添加 total_score 字段（INT NOT NULL DEFAULT 0 + 索引）")
        _backfill()
    finally:
        db.close()


if __name__ == "__main__":
    main()
