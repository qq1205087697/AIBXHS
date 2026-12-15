# -*- coding: utf-8 -*-
"""等级池物化表 grade_pool_rows（幂等 DDL）

说明：应用启动时 Base.metadata.create_all 本就会建表；此脚本供不便重启
或需在部署前预建表的场景使用。

口径：本表是派生数据，由 services.grade_service._ensure_pool_cache 全量重建，
      禁止人工写入或当作源数据。
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pkgutil  # noqa: E402
import importlib  # noqa: E402
import models as _models_pkg  # noqa: E402

for _m in pkgutil.iter_modules(_models_pkg.__path__):
    importlib.import_module(f"models.{_m.name}")

from database.database import Base, engine  # noqa: E402
from models.grade_pool_row import GradePoolRow  # noqa: E402


def main():
    GradePoolRow.__table__.create(bind=engine, checkfirst=True)
    print("grade_pool_rows 就绪（checkfirst，幂等）")


if __name__ == "__main__":
    main()
