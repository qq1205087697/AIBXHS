# -*- coding: utf-8 -*-
"""demo 账号（主库 tenant 6「demo的个人公司」）演示数据种子脚本

覆盖：供应商、产品、采购单、入库单（含库存批次）、出库单（含物流/重量新字段演示）。
幂等：按单号/编码/名称去重，重复执行自动跳过。
用法：python scripts/seed_demo_data.py
"""
import sys
import os
from datetime import datetime, timedelta

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from sqlalchemy import create_engine, text
from config import get_settings

TENANT_ID = 6          # demo的个人公司
USER_ID = 37           # demo 账号用户
NOW = datetime.now()
DAY = lambda d: NOW - timedelta(days=d)

engine = create_engine(get_settings().DATABASE_URL)


def seed():
    conn = engine.connect()
    trans = conn.begin()
    added = {"suppliers": 0, "products": 0, "po": 0, "in": 0, "out": 0, "batches": 0}
    try:
        tid, uid = TENANT_ID, USER_ID

        # ---------- 1. 供应商 ----------
        suppliers = [
            ("东莞市金讯五金制品有限公司", "李伟", "13712345678", "东莞市长安镇振安中路36号", "手机支架/五金结构件供应商"),
            ("深圳市蓝海电子科技有限公司", "陈婷", "15899998888", "深圳市宝安区西乡大道2008号", "充电器/数据线代工厂"),
            ("义乌市晨昊包装制品厂", "王强", "18666665555", "义乌市北苑街道春晗路118号", "彩盒/opp袋等包装材料"),
            ("广州市优品塑胶有限公司", "刘芳", "13922223333", "广州市番禺区大石街105国道旁", "硅胶/塑胶配件供应商"),
        ]
        sup_ids = {}
        for name, cp, phone, addr, note in suppliers:
            exists = conn.execute(text(
                "SELECT id FROM suppliers WHERE tenant_id=:t AND name=:n AND deleted_at IS NULL"
            ), {"t": tid, "n": name}).scalar()
            if exists:
                sup_ids[name] = exists
                continue
            r = conn.execute(text("""
                INSERT INTO suppliers (tenant_id, name, contact_person, contact_phone, address, notes, created_at, updated_at)
                VALUES (:t, :n, :cp, :ph, :addr, :notes, :now, :now)
            """), {"t": tid, "n": name, "cp": cp, "ph": phone, "addr": addr, "notes": note, "now": NOW})
            sup_ids[name] = r.lastrowid
            added["suppliers"] += 1
        # 软删旧的占位供应商「11」
        conn.execute(text(
            "UPDATE suppliers SET deleted_at=NOW() WHERE tenant_id=:t AND name='11' AND deleted_at IS NULL"
        ), {"t": tid})

        # ---------- 2. 产品 ----------
        products = [
            ("D6-CP-00009", "USB-C转Lightning编织数据线 1米", "finished", 8.50, "蓝海电子"),
            ("D6-CP-00010", "车载磁吸无线充电器 15W", "finished", 26.00, "金讯五金"),
            ("D6-AC-00004", "手机支架硅胶垫片（10片装）", "accessory", 0.80, "优品塑胶"),
        ]
        prod_ids = {}
        for code, name, ptype, price, supplier_name in products:
            exists = conn.execute(text(
                "SELECT id FROM products WHERE tenant_id=:t AND product_code=:c AND deleted_at IS NULL"
            ), {"t": tid, "c": code}).scalar()
            if exists:
                prod_ids[code] = exists
                continue
            r = conn.execute(text("""
                INSERT INTO products (tenant_id, product_code, name, status, product_type, purchase_price,
                                      sale_price, supplier, created_by, created_at, updated_at)
                VALUES (:t, :c, :n, 'active', :pt, :pp, :sp, :sup, :uid, :now, :now)
            """), {"t": tid, "c": code, "n": name, "pt": ptype, "pp": price,
                   "sp": round(price * 3.5, 2), "sup": supplier_name, "uid": uid, "now": NOW})
            prod_ids[code] = r.lastrowid
            added["products"] += 1

        # 已有产品引用
        pid = lambda code: conn.execute(text(
            "SELECT id FROM products WHERE tenant_id=:t AND product_code=:c AND deleted_at IS NULL"
        ), {"t": tid, "c": code}).scalar()
        P_PHONE = pid("D6-CP-00001")   # 手机壳 15.80（有批次）
        P_CHARGER = pid("D6-CP-00002") # 充电器 22.50（批次已耗尽）
        P_FILM = pid("D6-AC-00001")    # 钢化膜套装 3.50
        P_LINE = prod_ids["D6-CP-00009"]
        P_MAG = prod_ids["D6-CP-00010"]
        P_PAD = prod_ids["D6-AC-00004"]

        def make_batch_number(pid_, offset_sec=0):
            return f"B01{pid_}-{NOW.strftime('%Y%m%d')}-{(NOW + timedelta(seconds=offset_sec)).strftime('%H%M%S')}"

        # ---------- 3. 采购单 ----------
        pos = [
            ("PO20261210100001", "draft", "东莞仓", DAY(1), None, None, [
                (P_PHONE, 200, 0, 15.80, "金讯五金"), (P_FILM, 500, 0, 3.50, "晨昊包装"),
            ], "月度补货计划"),
            ("PO20261210100002", "approved", "深圳仓", DAY(3), uid, DAY(3), [
                (P_CHARGER, 150, 0, 22.50, "蓝海电子"), (P_LINE, 300, 0, 8.50, "蓝海电子"),
            ], "新品首批采购"),
            ("PO20261210100003", "completed", "深圳仓", DAY(5), uid, DAY(4), [
                (P_LINE, 500, 500, 8.50, "蓝海电子"), (P_MAG, 200, 200, 26.00, "金讯五金"),
            ], "已全部到货入库"),
        ]
        po_ids = {}
        for num, status, wh, created, approver, approved_at, items, note in pos:
            exists = conn.execute(text(
                "SELECT id FROM purchase_orders WHERE tenant_id=:t AND order_number=:n AND deleted_at IS NULL"
            ), {"t": tid, "n": num}).scalar()
            if exists:
                po_ids[num] = exists
                continue
            total = sum(q * p for _, q, _, p, _ in items)
            r = conn.execute(text("""
                INSERT INTO purchase_orders (tenant_id, order_number, warehouse, total_amount, status, notes,
                    created_by, approved_by, approved_at, created_at, updated_at)
                VALUES (:t, :n, :wh, :amt, :st, :notes, :uid, :apv, :apv_at, :created, :now)
            """), {"t": tid, "n": num, "wh": wh, "amt": total, "st": status, "notes": note,
                   "uid": uid, "apv": approver, "apv_at": approved_at, "created": created, "now": NOW})
            po_id = r.lastrowid
            po_ids[num] = po_id
            added["po"] += 1
            for product_id, qty, received, price, sup_name in items:
                conn.execute(text("""
                    INSERT INTO purchase_order_items (purchase_order_id, product_id, quantity, received_quantity,
                        unit_price, total_price, notes, supplier, created_at, updated_at)
                    VALUES (:po, :p, :q, :rq, :up, :tp, '', :sup, :now, :now)
                """), {"po": po_id, "p": product_id, "q": qty, "rq": received, "up": price,
                       "tp": qty * price, "sup": sup_name, "now": created})

        # ---------- 4. 入库单（confirmed + 生成库存批次）----------
        inbounds = [
            ("IN20261210100001", "深圳仓", po_ids.get("PO20261210100003"), DAY(2), [
                # (product_id, qty, price, po_item_id占位None, 批次offset)
                (P_LINE, 500, 8.50, 1), (P_MAG, 200, 26.00, 2),
            ], "采购到货入库"),
            ("IN20261210100002", "东莞仓", None, DAY(1), [
                (P_PHONE, 100, 15.80, 3), (P_PAD, 300, 0.80, 4),
            ], "补货直入"),
        ]
        in_ids = {}
        for num, wh, po_ref, inbound_date, items, note in inbounds:
            exists = conn.execute(text(
                "SELECT id FROM inbound_orders WHERE tenant_id=:t AND order_number=:n AND deleted_at IS NULL"
            ), {"t": tid, "n": num}).scalar()
            if exists:
                in_ids[num] = exists
                continue
            total_q = sum(q for _, q, _, _ in items)
            total_a = sum(q * p for _, q, p, _ in items)
            r = conn.execute(text("""
                INSERT INTO inbound_orders (tenant_id, order_number, purchase_order_id, inbound_type, warehouse,
                    handler, inbound_date, total_quantity, total_amount, status, notes, created_by,
                    confirmed_by, confirmed_at, created_at, updated_at)
                VALUES (:t, :n, :po, 'purchase', :wh, 'demo', :dt, :tq, :ta, 'confirmed', :notes,
                    :uid, :uid, :dt, :dt, :now)
            """), {"t": tid, "n": num, "po": po_ref, "wh": wh, "dt": inbound_date,
                   "tq": total_q, "ta": total_a, "notes": note, "uid": uid, "now": NOW})
            in_id = r.lastrowid
            in_ids[num] = in_id
            added["in"] += 1
            for product_id, qty, price, off in items:
                bn = make_batch_number(product_id, off)
                ir = conn.execute(text("""
                    INSERT INTO inbound_order_items (inbound_order_id, product_id, quantity, unit_price,
                        total_price, batch_number, warehouse, notes, created_at, updated_at)
                    VALUES (:ino, :p, :q, :up, :tp, :bn, :wh, '', :dt, :now)
                """), {"ino": in_id, "p": product_id, "q": qty, "up": price, "tp": qty * price,
                       "bn": bn, "wh": wh, "dt": inbound_date, "now": NOW})
                item_id = ir.lastrowid
                br = conn.execute(text("""
                    INSERT INTO inventory_batches (tenant_id, product_id, inbound_order_id, inbound_item_id,
                        batch_number, initial_quantity, current_quantity, locked_quantity, unit_price,
                        warehouse, inbound_date, status, created_at, updated_at)
                    VALUES (:t, :p, :ino, :iit, :bn, :q, :q, 0, :up, :wh, :dt, 'active', :dt, :now)
                """), {"t": tid, "p": product_id, "ino": in_id, "iit": item_id, "bn": bn,
                       "q": qty, "up": price, "wh": wh, "dt": inbound_date, "now": NOW})
                added["batches"] += 1

        # ---------- 5. 出库单 ----------
        batch140 = conn.execute(text(
            "SELECT id, batch_number, current_quantity, inbound_date FROM inventory_batches "
            "WHERE id=140 AND deleted_at IS NULL"
        )).fetchone()
        outs = [
            # 演示「必填拦截」：缺物流三要素的草稿
            ("OB20261210100001", "sale", "深圳仓", DAY(1), None, None, None, None, None,
             "draft", None, None, "待补物流信息（演示必填拦截）", [
                 (P_PHONE, 20, 15.80),
             ]),
            # 演示「可直接出库」：物流齐全 + 备货位置
            ("OB20261210100002", "sale", "深圳仓", DAY(0), "顺丰速运", "美森快船", 12.50,
             "A区3排2架", None, "draft", None, None, "整箱待发", [
                 (P_PHONE, 50, 15.80), (P_FILM, 100, 3.50),
             ]),
            # 已审批：真实扣批次140，含批次扣减明细
            ("OB20261210100003", "shipment_fba", "深圳仓", DAY(2), "德邦物流", "空派DHL", 18.60,
             "B区1排3架", None, "confirmed", uid, DAY(2), "发FBA补货", [
                 (P_PHONE, 30, 15.80),
             ]),
        ]
        for num, otype, wh, odate, logistics, channel, weight, goods_loc, goods_img, status, \
                conf_by, conf_at, note, items in outs:
            exists = conn.execute(text(
                "SELECT id FROM outbound_orders WHERE tenant_id=:t AND order_number=:n AND deleted_at IS NULL"
            ), {"t": tid, "n": num}).scalar()
            if exists:
                continue
            total_q = sum(q for _, q, _ in items)
            total_a = sum(q * p for _, q, p in items)
            r = conn.execute(text("""
                INSERT INTO outbound_orders (tenant_id, order_number, outbound_type, warehouse, handler,
                    outbound_date, total_quantity, total_amount, status, notes, created_by,
                    confirmed_by, confirmed_at, created_at, updated_at,
                    logistics_company, shipping_channel, weight_kg, goods_location, goods_images)
                VALUES (:t, :n, :ot, :wh, 'demo', :dt, :tq, :ta, :st, :notes, :uid,
                    :cby, :cat, :dt, :now, :lg, :sc, :wk, :gl, :gi)
            """), {"t": tid, "n": num, "ot": otype, "wh": wh, "dt": odate, "tq": total_q, "ta": total_a,
                   "st": status, "notes": note, "uid": uid,
                   "cby": conf_by, "cat": conf_at if status == "confirmed" else None,
                   "lg": logistics, "sc": channel, "wk": weight, "gl": goods_loc, "gi": goods_img,
                   "now": NOW})
            o_id = r.lastrowid
            added["out"] += 1
            for product_id, qty, price in items:
                if status == "confirmed" and batch140 and product_id == P_PHONE:
                    conn.execute(text("""
                        INSERT INTO outbound_order_items (outbound_order_id, product_id, batch_id, batch_number,
                            batch_details, quantity, unit_price, total_price, notes, created_at, updated_at)
                        VALUES (:oo, :p, :bid, :bn, :bd, :q, :up, :tp, '', :dt, :now)
                    """), {"oo": o_id, "p": product_id, "bid": batch140[0], "bn": batch140[1],
                           "bd": json_details(batch140, qty, price), "q": qty, "up": price,
                           "tp": qty * price, "dt": odate, "now": NOW})
                else:
                    conn.execute(text("""
                        INSERT INTO outbound_order_items (outbound_order_id, product_id, quantity,
                            unit_price, total_price, notes, created_at, updated_at)
                        VALUES (:oo, :p, :q, :up, :tp, '', :dt, :now)
                    """), {"oo": o_id, "p": product_id, "q": qty, "up": price,
                           "tp": qty * price, "dt": odate, "now": NOW})

        # 已审批出库真实扣减批次140：350 → 320，并回写 batch_details 已在明细里
        if batch140 and added["out"] > 0:
            ob3 = conn.execute(text(
                "SELECT id FROM outbound_orders WHERE tenant_id=:t AND order_number='OB20261210100003'"
            ), {"t": tid}).scalar()
            already = conn.execute(text(
                "SELECT batch_id FROM outbound_order_items WHERE outbound_order_id=:o AND batch_id IS NOT NULL AND deleted_at IS NULL"
            ), {"o": ob3}).scalar()
            if already == (batch140[0] if batch140 else None):
                conn.execute(text("""
                    UPDATE inventory_batches SET current_quantity = current_quantity - 30, updated_at = NOW()
                    WHERE id = :b AND current_quantity >= 30
                """), {"b": batch140[0]})

        # ---------- 6. 重算产品本地库存 ----------
        for code in ("D6-CP-00001", "D6-CP-00009", "D6-CP-00010", "D6-AC-00001", "D6-AC-00004", "D6-CP-00002"):
            p_id = pid(code)
            if not p_id:
                continue
            row = conn.execute(text("""
                SELECT COALESCE(SUM(current_quantity), 0), MAX(warehouse), MAX(inbound_date)
                FROM inventory_batches WHERE tenant_id=:t AND product_id=:p
                  AND deleted_at IS NULL AND current_quantity > 0 AND status='active'
            """), {"t": tid, "p": p_id}).fetchone()
            conn.execute(text("""
                UPDATE products SET local_quantity=:q, local_warehouse=:w, local_inbound_date=:d,
                    local_stock_age=:age, updated_at=NOW() WHERE id=:p
            """), {"q": row[0], "w": row[1], "d": row[2],
                   "age": (NOW - row[2]).days if row[2] else None, "p": p_id})

        trans.commit()
        print("种子数据完成:", added)
        print("供应商:", {k: v for k, v in sup_ids.items()})
        print("产品:", prod_ids)
        print("采购单:", po_ids, "入库单:", in_ids)
    except Exception:
        trans.rollback()
        raise
    finally:
        conn.close()


def json_details(batch, qty, unit_price):
    import json
    return json.dumps([{
        "batch_id": batch[0], "batch_number": batch[1], "quantity": qty,
        "unit_price": float(unit_price) if unit_price is not None else 0,
        "warehouse": "", "inbound_date": batch[3].strftime("%Y-%m-%d") if batch[3] else "",
    }], ensure_ascii=False)


if __name__ == "__main__":
    seed()
