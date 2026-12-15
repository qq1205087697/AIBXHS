# -*- coding: utf-8 -*-
"""Listing 时间导入归一化回归（2026-12-14）

背景：子进程导入链路 `services/inventory_import_service._do_import` 曾漏调归一化，
把带时区后缀的原始串 `'2026-08-14 00:13:14 -07:00'` 直接拼进 UPDATE，
写 DATETIME 列 `listing_created_at` → MySQL 1292 `Incorrect datetime value` → 整单导入失败。

本测试锁三件事：
1. 归一化后的值能直接进 MySQL DATETIME/DATE（无时区后缀）；
2. 两条导入链路共用同一函数（import_service 与 import_data 都引用 normalize_listing_time_columns）；
3. 原始多值串进 *_raw、空值落 None（UPDATE 跳过 / INSERT 写 NULL）。
"""
import io
import inspect
import os
import sys
from datetime import date, datetime

import pandas as pd
import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from services.inventory_service import (  # noqa: E402
    LISTING_RAW_COLUMNS,
    normalize_listing_time_columns,
    parse_listing_date,
    parse_listing_datetime,
)


class TestParseListingTime:
    def test_timezone_suffix_is_dropped(self):
        """线上报错原值必须解析成无时区 datetime。"""
        v = parse_listing_datetime("2026-08-14 00:13:14 -07:00")
        assert v == datetime(2026, 8, 14, 0, 13, 14)
        assert str(v) == "2026-08-14 00:13:14"  # 可直接进 MySQL DATETIME，无时区后缀

    def test_multi_value_takes_earliest(self):
        raw = "2026-01-29 02:31:35 -08:00、2026-03-06 22:25:17 -08:00、2026-03-06 22:02:32 -06:00"
        assert parse_listing_datetime(raw) == datetime(2026, 1, 29, 2, 31, 35)
        assert parse_listing_date(raw) == date(2026, 1, 29)

    def test_first_order_formats(self):
        assert parse_listing_date("2019-11-24") == date(2019, 11, 24)
        assert parse_listing_date("2026-03-14、2026-04-30") == date(2026, 3, 14)
        assert parse_listing_date("2026/04/30") == date(2026, 4, 30)

    def test_empty_is_none(self):
        for raw in (None, "", "nan", "NaN", "NaT"):
            assert parse_listing_datetime(raw) is None
            assert parse_listing_date(raw) is None


class TestNormalizeDataFrame:
    def _df(self):
        return pd.DataFrame({
            "asin": ["A1", "A2", "A3"],
            "Listing创建时间": [
                "2026-08-14 00:13:14 -07:00",
                "2026-01-29 02:31:35 -08:00、2026-03-06 22:25:17 -08:00",
                "",
            ],
            "首单时间": ["2019-11-24", "2026-03-14、2026-04-30", ""],
        })

    def test_normalize_produces_db_safe_values(self):
        df = self._df().rename(
            columns={"Listing创建时间": "listing_created_at", "首单时间": "listing_first_order_at"}
        )
        out = normalize_listing_time_columns(df)

        assert out["listing_created_at"].iloc[0] == datetime(2026, 8, 14, 0, 13, 14)
        assert out["listing_created_at"].iloc[1] == datetime(2026, 1, 29, 2, 31, 35)
        assert out["listing_first_order_at"].iloc[0] == date(2019, 11, 24)
        assert out["listing_first_order_at"].iloc[1] == date(2026, 3, 14)

        # 空值 → None（UPDATE 跳过、INSERT NULL），不得是 ''（DATE/DATETIME 会同样报 1292）
        assert out["listing_created_at"].iloc[2] is None
        assert out["listing_first_order_at"].iloc[2] is None

        # 原始串保留，父行多值可回溯
        assert out["listing_created_raw"].iloc[1].startswith("2026-01-29 02:31:35")
        assert out["listing_first_raw"].iloc[1] == "2026-03-14、2026-04-30"
        assert out["listing_created_raw"].iloc[2] is None
        assert out["listing_first_raw"].iloc[2] is None

        # 模拟落库拼串：不得再出现时区后缀
        for v in out["listing_created_at"]:
            if v is not None:
                assert "-07:00" not in str(v) and "-08:00" not in str(v)

    def test_string_dtype_with_pd_na(self):
        """回归（2026-12-14 第二次）：Excel 读出的列可能是 pandas StringDtype（na_value=nan），
        迭代会混进 float → 'float' object has no attribute 'lower'。必须照常归一化。"""
        df = pd.DataFrame({
            "listing_created_at": pd.array(
                ["2026-08-14 00:13:14 -07:00", pd.NA], dtype="string"
            ),
            "listing_first_order_at": pd.array(["2019-11-24", pd.NA], dtype="string"),
        })
        assert str(df["listing_created_at"].dtype) == "string"

        out = normalize_listing_time_columns(df)
        assert out["listing_created_at"].iloc[0] == datetime(2026, 8, 14, 0, 13, 14)
        assert out["listing_created_at"].iloc[1] is None
        assert out["listing_first_order_at"].iloc[0] == date(2019, 11, 24)
        assert out["listing_first_order_at"].iloc[1] is None
        assert out["listing_created_raw"].iloc[1] is None
        assert out["listing_created_raw"].iloc[0].endswith("-07:00")

    def test_raw_columns_registered(self):
        assert LISTING_RAW_COLUMNS == ("listing_created_raw", "listing_first_raw")


def test_both_import_paths_call_normalizer():
    """结构性防回归：两条导入链路都必须引用同一归一化函数。"""
    from services import inventory_service, inventory_import_service

    assert "normalize_listing_time_columns(df)" in inspect.getsource(
        inventory_service.import_inventory_data
    )
    assert "normalize_listing_time_columns(df)" in inspect.getsource(
        inventory_import_service._do_import
    )
    # 子进程链路必须把 raw 列补进落库列，否则父行原文丢失
    assert "LISTING_RAW_COLUMNS" in inspect.getsource(inventory_import_service._do_import)
