# -*- coding: utf-8 -*-
"""
demo 租户（tenant 6）供应商资料种子数据：价格表/轨迹表/税金单/签收证明
- 用 openpyxl 生成真实可打开的 xlsx，上传 TOS（命名规范见 routers/supplier_documents.py）
- 幂等：按 (supplier_id, doc_type, file_name) 判断，已存在则跳过
运行：python scripts/seed_demo_documents.py
"""
import io
import sys
import os
import uuid
from datetime import datetime, timedelta

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.chdir(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from openpyxl import Workbook
from sqlalchemy import create_engine, text
from config import get_settings
from services import tos_service

TENANT_ID = 6
UPLOADED_BY = 37          # demo 用户
UPLOADED_BY_NAME = "demo"
NOW = datetime.now()

DOC_LABEL = {"price_list": "价格表", "tracking": "轨迹表", "tax": "税金单", "receipt": "签收证明"}


def make_price_list_xlsx(supplier_name: str) -> bytes:
    """价格表：产品/规格/单价/起订量/有效期"""
    wb = Workbook()
    ws = wb.active
    ws.title = "价格表"
    ws.append(["产品名称", "规格/型号", "单位", "单价(元)", "起订量", "有效期至"])
    rows = [
        ["手机保护壳", "iPhone15 透明", "个", 8.50, 500, "2027-06-30"],
        ["钢化玻璃膜", "0.33mm 全屏", "片", 2.20, 1000, "2027-06-30"],
        ["编织数据线", "Type-C 100W 1m", "条", 6.80, 300, "2027-03-31"],
        ["车载磁吸无线充", "MagSafe 15W", "个", 25.00, 100, "2027-03-31"],
        ["硅胶垫片", "直径20mm×1mm", "片", 0.30, 5000, "2027-12-31"],
    ]
    for r in rows:
        ws.append(r)
    ws.append([])
    ws.append(["供应商：", supplier_name, "报价日期：", NOW.strftime("%Y-%m-%d")])
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def make_tracking_xlsx() -> bytes:
    """轨迹表：发货记录/物流轨迹"""
    wb = Workbook()
    ws = wb.active
    ws.title = "轨迹表"
    ws.append(["发货日期", "物流单号", "物流公司", "目的地", "状态", "签收时间"])
    base = NOW - timedelta(days=12)
    rows = []
    for i, (dest, logi, st, d) in enumerate([
        ("美国洛杉矶", "美森快船", "已签收", 10),
        ("德国汉堡", "空派DHL", "已签收", 8),
        ("英国伦敦", "海运慢船", "运输中", None),
        ("日本东京", "空运SAL", "已发货", None),
    ]):
        ship = base + timedelta(days=i)
        rows.append([ship.strftime("%Y-%m-%d"), f"SF{(202600000 + i * 3719) % 999999999}", logi, dest, st,
                     (ship + timedelta(days=d)).strftime("%Y-%m-%d") if d else ""])
    for r in rows:
        ws.append(r)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def make_tax_xlsx(supplier_name: str) -> bytes:
    """税金单：税费汇总"""
    wb = Workbook()
    ws = wb.active
    ws.title = "税金单"
    ws.append(["月份", "开票金额(元)", "税率", "税额(元)", "发票类型"])
    for m, amt in [("2026-09", 58600), ("2026-10", 72450), ("2026-11", 66820)]:
        ws.append([m, amt, "13%", round(amt * 0.13, 2), "增值税专用发票"])
    ws.append([])
    ws.append(["供应商：", supplier_name, "制表日期：", NOW.strftime("%Y-%m-%d")])
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def make_receipt_xlsx(order_no: str) -> bytes:
    """签收证明：收货确认"""
    wb = Workbook()
    ws = wb.active
    ws.title = "签收证明"
    ws.append(["签收单号", "对应订单", "收货数量", "验收结果", "签收人", "签收日期"])
    ws.append([f"QS{NOW.strftime('%Y%m%d')}-01", order_no, "500 件", "合格（无破损）", "王仓管",
               (NOW - timedelta(days=3)).strftime("%Y-%m-%d")])
    ws.append([])
    ws.append(["说明：货物已按订单数量验收入库，外包装完好，特此证明。"])
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def main():
    eng = create_engine(get_settings().DATABASE_URL)
    with eng.begin() as conn:
        suppliers = conn.execute(text(
            "SELECT id, name FROM suppliers WHERE tenant_id=:t AND deleted_at IS NULL ORDER BY id"
        ), {"t": TENANT_ID}).fetchall()
        print(f"tenant {TENANT_ID} 供应商: {suppliers}")

        # (supplier_id, doc_type, 生成器, 展示文件名)
        plan = []
        for sid, sname in suppliers:
            short = sname[:6]
            plan += [
                (sid, "price_list", make_price_list_xlsx(sname), f"{short}_价格表_2026Q4.xlsx"),
                (sid, "tax", make_tax_xlsx(sname), f"{short}_税金单_2026年9-11月.xlsx"),
                (sid, "tracking", make_tracking_xlsx(), f"{short}_物流轨迹表_近30天.xlsx"),
                (sid, "receipt", make_receipt_xlsx("PO2026121000003"), f"{short}_签收证明_QS{NOW.strftime('%Y%m%d')}-01.xlsx"),
            ]

        inserted, skipped = 0, 0
        for sid, dtype, content, display_name in plan:
            exists = conn.execute(text(
                "SELECT id FROM supplier_documents WHERE tenant_id=:t AND supplier_id=:s "
                "AND doc_type=:d AND file_name=:n AND deleted_at IS NULL"
            ), {"t": TENANT_ID, "s": sid, "d": dtype, "n": display_name}).scalar()
            if exists:
                skipped += 1
                print(f"  跳过(已存在): 供应商{sid} {DOC_LABEL[dtype]} {display_name}")
                continue

            # TOS 命名规范：{供应商ID}_{类型码}_{时间戳}{rand4}.{ext}
            ts = NOW.strftime("%Y%m%d%H%M%S")
            custom_name = f"{sid}_{dtype}_{ts}{uuid.uuid4().hex[:4]}"
            url = tos_service.upload_file(content, display_name,
                                          subdir="supplier-docs", custom_name=custom_name)
            conn.execute(text("""
                INSERT INTO supplier_documents (tenant_id, supplier_id, doc_type, file_url, file_name,
                    notes, uploaded_by, uploaded_by_name, created_at, updated_at)
                VALUES (:t, :s, :d, :u, :n, :note, :ub, :ubn, :now, :now)
            """), {"t": TENANT_ID, "s": sid, "d": dtype, "u": url, "n": display_name,
                   "note": "演示数据", "ub": UPLOADED_BY, "ubn": UPLOADED_BY_NAME, "now": NOW})
            inserted += 1
            print(f"  新增: 供应商{sid} {DOC_LABEL[dtype]} -> {url.split('cdn.bxhsrpa.com/')[-1]}")

        print(f"完成：新增 {inserted} 条，跳过 {skipped} 条")


if __name__ == "__main__":
    main()
