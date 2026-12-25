# -*- coding: utf-8 -*-
"""迁移：领星 Listing 快照表 + 拉取批次表（幂等 DDL）

新增表：
  1. lingxing_listing_snapshots         领星 /erp/sc/data/mws/listing 在售商品快照（99 字段+raw_json）
  2. lingxing_listing_import_batches    全量拉取批次/进度/计数

应用启动时 Base.metadata.create_all 也会自动建表；本脚本供部署前预建或独立执行：
    python backend/migrations/add_lingxing_listing_snapshot.py
"""
import importlib
import os
import pkgutil
import sys

# 引导 backend/ 到 sys.path（本文件位于 backend/migrations/ 下）
_BACKEND_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _BACKEND_DIR not in sys.path:
    sys.path.insert(0, _BACKEND_DIR)

# 预加载全部模型，避免 SQLAlchemy relationship 字符串引用在独立进程中解析失败
import models as _models_pkg  # noqa: E402

for _m in pkgutil.iter_modules(_models_pkg.__path__):
    importlib.import_module(f"models.{_m.name}")

from database.database import engine  # noqa: E402
from models.lingxing_listing_snapshot import (  # noqa: E402
    LingxingListingSnapshot,
    LingxingListingImportBatch,
)


def migrate():
    LingxingListingSnapshot.__table__.create(bind=engine, checkfirst=True)
    print("[OK] lingxing_listing_snapshots 就绪（checkfirst，幂等）")
    LingxingListingImportBatch.__table__.create(bind=engine, checkfirst=True)
    print("[OK] lingxing_listing_import_batches 就绪（checkfirst，幂等）")


if __name__ == "__main__":
    migrate()
