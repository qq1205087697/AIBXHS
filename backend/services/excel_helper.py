import io
from typing import List, Dict, Any, Optional
from datetime import datetime
import pandas as pd
from sqlalchemy.orm import Session
from sqlalchemy import text
from openpyxl.utils import get_column_letter
from openpyxl.styles import Font

# 标准平台列表（与前端下拉一致）
STANDARD_PLATFORMS = {
    "amazon", "ozon", "ebay", "walmart", "shopify", "shopee", "lazada", "tiktok", "temu", "other",
    "temu_half", "temu_full", "shein_half", "shein_full", "aliexpress_half", "aliexpress_full"
}


def get_custom_platforms(db: Session, tenant_id: int) -> set:
    """从店铺表与平台商品表提取本租户的自定义平台（非标准平台值），小写集合"""
    custom = set()
    try:
        for sql in (
            "SELECT DISTINCT platform FROM stores WHERE tenant_id = :tid AND platform IS NOT NULL AND platform != ''",
            "SELECT DISTINCT platform FROM platform_products WHERE tenant_id = :tid AND platform IS NOT NULL AND platform != ''",
        ):
            for row in db.execute(text(sql), {"tid": tenant_id}).fetchall():
                p = str(row[0]).strip().lower()
                if p and p not in STANDARD_PLATFORMS:
                    custom.add(p)
    except Exception:
        pass
    return custom


def set_auto_column_width(worksheet):
    """设置工作表列宽自适应"""
    for column_cells in worksheet.columns:
        length = 0
        column = column_cells[0].column_letter
        for cell in column_cells:
            try:
                if len(str(cell.value)) > length:
                    length = len(str(cell.value))
            except:
                pass
        adjusted_width = min(max(length + 2, 10), 50)  # 最小10，最大50
        worksheet.column_dimensions[column].width = adjusted_width


def _can_use_rich_text() -> bool:
    """判断当前 openpyxl 是否支持安全写入 CellRichText。

    openpyxl 3.1.2 在未安装 lxml 时使用 etree 写入器，无法序列化 CellRichText，
    保存工作簿时会报 'TextBlock' object has no attribute 'name'。
    """
    try:
        from openpyxl.cell._writer import LXML
        return bool(LXML)
    except Exception:
        return False


def set_required_header_style(worksheet):
    """设置表头样式 - 所有表头非粗体，必填项*号为红色"""
    # 设置所有表头为非粗体
    for col in worksheet.columns:
        header_cell = col[0]
        header_cell.font = Font(bold=False)

    # 当前环境无法写入富文本时，保留普通文本表头（*号仍保留，仅不显示红色）
    if not _can_use_rich_text():
        return
    
    # 尝试使用富文本仅将*号设为红色
    try:
        from openpyxl.cell.rich_text import TextBlock, CellRichText
        from openpyxl.cell.text import InlineFont
        from openpyxl.styles.colors import Color
        
        # 创建红色InlineFont
        red_inline_font = InlineFont()
        red_inline_font.color = Color(rgb="FFFF0000")
        red_inline_font.bold = False
        
        # 创建黑色InlineFont
        black_inline_font = InlineFont()
        black_inline_font.bold = False
        
        for col in worksheet.columns:
            header_cell = col[0]
            if header_cell.value and isinstance(header_cell.value, str):
                value = header_cell.value
                if value.startswith("*"):
                    # 构建富文本：*号红色，其余黑色，都非粗体
                    header_cell.value = CellRichText(
                        TextBlock(red_inline_font, "*"),
                        TextBlock(black_inline_font, value[1:])
                    )
    except Exception as e:
        # 如果富文本不可用，就保持原样（带*号的非粗体黑色文本）
        pass


def create_inbound_excel_template() -> io.BytesIO:
    """创建入库单Excel模板"""
    data = {
        "产品编码": ["", "1001", "1002"],
        "入库数量": [0, 50, 100],
        "货架号": ["", "SHELF-A1", "SHELF-B2"],
        "备注": ["", "样例备注1", "样例备注2"]
    }
    df = pd.DataFrame(data)
    
    # 标记哪些是必填列
    required_cols = ["产品编码", "入库数量"]
    
    output = io.BytesIO()
    with pd.ExcelWriter(output, engine='openpyxl') as writer:
        df.to_excel(writer, index=False, sheet_name='入库模板')
        worksheet = writer.sheets['入库模板']
        
        # 先给必填列表头添加*号
        for cell in worksheet[1]:
            if cell.value in required_cols:
                cell.value = f"*{cell.value}"
        
        set_auto_column_width(worksheet)
        set_required_header_style(worksheet)
    
    output.seek(0)
    return output


def parse_inbound_excel(file_bytes: bytes, db: Session, tenant_id: int) -> List[Dict[str, Any]]:
    """解析入库单Excel"""
    df = pd.read_excel(io.BytesIO(file_bytes))
    df.columns = df.columns.str.strip()
    
    # 映射列名（支持新旧三种格式）
    col_mapping = {
        "产品编码": "product_code",
        "产品编码（必填）": "product_code",
        "*产品编码": "product_code",
        "入库数量": "quantity",
        "入库数量（必填）": "quantity",
        "*入库数量": "quantity",
        "货架号": "shelf_number",
        "货架号（选填）": "shelf_number",
        "备注": "notes",
        "备注（选填）": "notes"
    }
    df = df.rename(columns={k: v for k, v in col_mapping.items() if k in df.columns})
    
    # 验证必需列
    required_cols = ["product_code", "quantity"]
    for col in required_cols:
        if col not in df.columns:
            raise ValueError(f"缺少必需列: {col}")
    
    # 一次性查询所有产品到内存，避免逐行查询导致连接超时
    all_products = db.execute(text("""
        SELECT id, product_code, name, purchase_price 
        FROM products 
        WHERE tenant_id = :tid AND deleted_at IS NULL
        ORDER BY product_code
    """), {"tid": tenant_id}).fetchall()
    
    # 构建产品编码 -> (id, name, purchase_price) 映射
    product_code_map = {}
    for p in all_products:
        code = str(p[1]).strip().lower()
        product_code_map[code] = (p[0], p[2], p[3])
    
    items = []
    for idx, row in df.iterrows():
        product_code = str(row["product_code"]).strip() if pd.notna(row["product_code"]) else ""
        quantity = int(row["quantity"]) if pd.notna(row["quantity"]) else 0
        
        if not product_code or product_code == "nan":
            raise ValueError(f"第 {idx + 2} 行: 产品编码不能为空")
        
        if quantity <= 0:
            raise ValueError(f"第 {idx + 2} 行: 入库数量必须大于0")
        
        # 在内存中匹配产品，不再逐行查询数据库
        matched = product_code_map.get(product_code.lower())
        
        if not matched:
            raise ValueError(f"第 {idx + 2} 行: 产品编码 '{product_code}' 不存在")
        
        items.append({
            "product_id": matched[0],
            "quantity": quantity,
            "unit_price": float(matched[2]) if matched[2] else 0,
            "shelf_number": str(row.get("shelf_number", "")).strip() if pd.notna(row.get("shelf_number")) else "",
            "notes": str(row.get("notes", "")).strip() if pd.notna(row.get("notes")) else ""
        })
    return items


def create_purchase_excel_template() -> io.BytesIO:
    """创建采购单Excel模板（供应商为明细字段）"""
    data = {
        "产品编码/SKU": ["", "1001", "SKU-001"],
        "采购数量": [0, 50, 100],
        "品名": ["", "产品A", "产品B"],
        "供应商": ["", "示例供应商A", "示例供应商B"],  # 明细级字段，每行可不同
        "备注": ["", "样例备注1", "样例备注2"]
    }
    df = pd.DataFrame(data)

    # 标记哪些是必填列
    required_cols = ["产品编码/SKU", "采购数量"]
    
    output = io.BytesIO()
    with pd.ExcelWriter(output, engine='openpyxl') as writer:
        df.to_excel(writer, index=False, sheet_name='采购模板')
        worksheet = writer.sheets['采购模板']
        
        # 先给必填列表头添加*号
        for cell in worksheet[1]:
            if cell.value in required_cols:
                cell.value = f"*{cell.value}"
        
        set_auto_column_width(worksheet)
        set_required_header_style(worksheet)
    
    output.seek(0)
    return output


def parse_purchase_excel(file_bytes: bytes, db: Session, tenant_id: int) -> List[Dict[str, Any]]:
    """解析采购单Excel，支持产品编码或SKU自动识别"""
    df = pd.read_excel(io.BytesIO(file_bytes))
    df.columns = df.columns.str.strip()

    # 映射列名（支持多种格式）
    col_mapping = {
        "产品编码": "product_code",
        "产品编码（必填）": "product_code",
        "*产品编码": "product_code",
        "产品编码/SKU": "sku",
        "产品编码/SKU（必填）": "sku",
        "*产品编码/SKU": "sku",
        "SKU": "sku",
        "SKU（选填）": "sku",
        "品名": "name",
        "品名（选填）": "name",
        "供应商": "supplier",
        "联系人": "contact_person",
        "联系电话": "contact_phone",
        "期望到货日期": "expected_date",
        "采购链接": "purchase_link",
        "采购链接（选填）": "purchase_link",
        "产品图": "product_image",
        "产品图（选填）": "product_image",
        "收货仓库": "warehouse",
        "收货仓库（选填）": "warehouse",
        "采购数量": "quantity",
        "采购数量（必填）": "quantity",
        "*采购数量": "quantity",
        "备注": "notes",
        "备注（选填）": "notes"
    }
    df = df.rename(columns={k: v for k, v in col_mapping.items() if k in df.columns})

    # 验证必需列（兼容旧模板的 product_code 和新模板的 sku）
    has_sku = "sku" in df.columns
    has_product_code = "product_code" in df.columns
    if not has_sku and not has_product_code:
        raise ValueError(f"缺少必需列: 产品编码 或 产品编码/SKU")
    if "quantity" not in df.columns:
        raise ValueError(f"缺少必需列: 采购数量")

    # 构建映射表：先查所有产品(按product_code)，再查平台商品SKU
    all_products = db.execute(text("""
        SELECT p.id, p.product_code, p.name, p.purchase_price
        FROM products p
        WHERE p.tenant_id = :tid AND p.deleted_at IS NULL
        ORDER BY p.product_code
    """), {"tid": tenant_id}).fetchall()

    product_code_map = {}  # product_code -> (id, name, purchase_price)
    for p in all_products:
        product_code_map[str(p[1]).strip().lower()] = (p[0], p[2], p[3])

    # 平台商品SKU -> 产品ID 映射
    platform_skus = db.execute(text("""
        SELECT pp.sku, pp.product_id
        FROM platform_products pp
        JOIN products p ON p.id = pp.product_id
        WHERE p.tenant_id = :tid AND pp.deleted_at IS NULL AND p.deleted_at IS NULL
    """), {"tid": tenant_id}).fetchall()
    platform_sku_map = {str(s[0]).strip().lower(): s[1] for s in platform_skus if s[0]}

    items = []
    order_info = {}  # 订单级字段：只保留备注（取第一个非空行的值）
    for idx, row in df.iterrows():
        # 取值：优先 sku 列，其次 product_code 列
        raw_val = ""
        if has_sku:
            raw_val = str(row["sku"]).strip() if pd.notna(row["sku"]) else ""
        elif has_product_code:
            raw_val = str(row["product_code"]).strip() if pd.notna(row["product_code"]) else ""

        quantity = int(row["quantity"]) if pd.notna(row["quantity"]) else 0

        # 收集订单级字段（只取第一个非空行的备注）
        if not order_info:
            notes_val = row.get("notes")
            if notes_val is not None and str(notes_val).strip() not in ("", "nan"):
                order_info["notes"] = str(notes_val).strip()

        if not raw_val or raw_val == "nan":
            raise ValueError(f"第 {idx + 2} 行: 产品编码/SKU不能为空")

        if quantity <= 0:
            raise ValueError(f"第 {idx + 2} 行: 采购数量必须大于0")

        # 先尝试按产品编码匹配
        product_id = None
        product_name = ""
        unit_price = 0.0

        val_lower = raw_val.lower()
        if val_lower in product_code_map:
            pid, pname, pprice = product_code_map[val_lower]
            product_id = pid
            product_name = pname or ""
            unit_price = float(pprice) if pprice else 0.0
        elif val_lower in platform_sku_map:
            # 按平台SKU匹配到产品ID，再查产品详情
            pid = platform_sku_map[val_lower]
            product_id = pid
            # 从已查出的产品中找名称和价格
            for p in all_products:
                if p[0] == pid:
                    product_name = p[2] or ""
                    unit_price = float(p[3]) if p[3] else 0.0
                    break

        if not product_id:
            raise ValueError(f"第 {idx + 2} 行: 产品编码/SKU '{raw_val}' 不存在")

        # 供应商作为明细级字段处理
        supplier = str(row.get("supplier", "")).strip() if pd.notna(row.get("supplier")) else ""
        
        items.append({
            "product_id": product_id,
            "quantity": quantity,
            "unit_price": unit_price,
            "supplier": supplier,  # 明细级供应商字段
            "notes": str(row.get("notes", "")).strip() if pd.notna(row.get("notes")) else ""
        })
    return {"items": items, "order_info": order_info}


def create_outbound_excel_template() -> io.BytesIO:
    """创建出库单Excel模板（含出库单头字段与出库明细字段）"""
    data = {
        # 明细字段
        "产品编码/SKU": ["SKU-001", "SKU-002"],
        "品名": ["产品A", "产品B"],
        "出库数量": [5, 10],
        "单价": [10.50, 20.00],
        "备注": ["样例备注1", "样例备注2"],
        # 订单级字段（同一单据每行保持一致，取首个非空值）
        "出库类型": ["销售出库", "销售出库"],
        "仓库": ["主仓库", "主仓库"],
        "物流公司": ["顺丰速运", "顺丰速运"],
        "发货渠道": ["美森快船", "美森快船"],
        "重量（公斤）": [12.5, 12.5],
        "箱数": [5, 5],
        "店铺分组": ["", ""],
        "备货位置": ["A区3排2架", "A区3排2架"],
    }
    df = pd.DataFrame(data)
    
    # 标记哪些是必填列（与出库单表单必填项一致）
    required_cols = [
        "产品编码/SKU", "出库数量",
        "出库类型", "仓库", "物流公司", "发货渠道", "重量（公斤）",
    ]
    
    output = io.BytesIO()
    with pd.ExcelWriter(output, engine='openpyxl') as writer:
        df.to_excel(writer, index=False, sheet_name='出库模板')
        worksheet = writer.sheets['出库模板']
        
        # 先给必填列表头添加*号（set_required_header_style 再将*号渲染为红色）
        for cell in worksheet[1]:
            if cell.value in required_cols:
                cell.value = f"*{cell.value}"
        
        set_auto_column_width(worksheet)
        set_required_header_style(worksheet)
    
    output.seek(0)
    return output


def create_product_excel_template() -> io.BytesIO:
    """创建产品导入Excel模板（含产品和平台商品两个页签）"""
    # 产品数据页签
    product_data = {
        "产品编码": ["P001", "P002", "P003"],
        "产品名称": ["示例成品A", "示例配件B", "示例成品C"],
        "英文名称": ["Product A", "Accessory B", "Product C"],
        "产品类型": ["成品", "配件", "成品"],
        "产品属性": ["通货", "定制品", "通货"],
        "分类": ["电子产品", "配件类", "通用类"],
        "类目": ["", "", ""],
        "父体编码": ["", "", ""],
        "父标题": ["", "", ""],
        "品牌": ["品牌A", "品牌B", "品牌A"],
        "采购价": [50.00, 25.50, 35.00],
        "建议售价": [99.00, 49.00, 68.00],
        "主图URL": ["https://", "https://", "https://"],
        "重量(g)": [500, 200, 300],
        "长(cm)": [20.0, 15.0, 18.0],
        "宽(cm)": [10.0, 8.0, 9.0],
        "高(cm)": [5.0, 3.0, 4.0],
        "绑定成品1": ["", "P001", ""],
        "数量1": ["", 2, ""],
        "绑定成品2": ["", "P003", ""],
        "数量2": ["", 1, ""],
        "绑定成品3": ["", "", ""],
        "数量3": ["", "", ""],
        "状态": ["启用", "启用", "启用"],
    }
    df_products = pd.DataFrame(product_data)
    
    # 平台商品页签
    platform_data = {
        "产品编码": ["P001", "P001", "P001", "P002", "P002", "P003"],
        "品名": ["示例成品A", "示例成品A", "示例成品A", "示例配件B", "示例配件B", "示例成品C"],
        "平台": ["Amazon", "Shopify", "Amazon", "Amazon", "Shopify", "Amazon"],
        "店铺": ["德国店铺", "独立站", "美国店铺, 日本店铺", "北美店铺分组", "欧洲店铺分组", "美国店铺"],
        "平台商品ID": ["", "", "", "", "", ""],
        "ASIN": ["B001234567", "", "", "B009876543", "", ""],
        "SKU": ["SKU-P001-AMZ", "SKU-P001-SPF", "SKU-P001-AMZ-JP", "SKU-P002-AMZ", "SKU-P002-SPF", "SKU-P003-AMZ"],
        "标题": ["示例标题A - Amazon", "示例标题A - Shopify", "多店铺示例标题", "示例标题B - Amazon", "示例标题B - Shopify", "示例标题C - Amazon"],
        "英文标题": ["Example Title A - Amazon", "Example Title A - Shopify", "Multi-store Example", "Example Title B - Amazon", "Example Title B - Shopify", "Example Title C - Amazon"],
        "图片URL": ["https://", "https://", "https://", "https://", "https://", "https://"],
        "币种": ["USD", "USD", "USD", "EUR", "USD", "USD"],
        "售价": [19.99, 29.99, 19.99, 25.99, 39.99, 22.99],
        "成本价": [12.00, 15.00, 12.00, 18.00, 22.00, 16.00],
        "状态": ["启用", "启用", "启用", "启用", "启用", "启用"],
    }
    df_platform = pd.DataFrame(platform_data)
    
    # 标记必填列
    product_required_cols = ["产品编码", "产品名称"]
    platform_required_cols = ["产品编码", "平台", "店铺"]
    
    output = io.BytesIO()
    with pd.ExcelWriter(output, engine='openpyxl') as writer:
        df_products.to_excel(writer, index=False, sheet_name='产品')
        df_platform.to_excel(writer, index=False, sheet_name='平台商品')
        
        # 处理产品页签
        product_ws = writer.sheets['产品']
        for cell in product_ws[1]:
            if cell.value in product_required_cols:
                cell.value = f"*{cell.value}"
        
        # 处理平台商品页签
        platform_ws = writer.sheets['平台商品']
        for cell in platform_ws[1]:
            if cell.value in platform_required_cols:
                cell.value = f"*{cell.value}"
        
        # 设置两个页签的列宽和样式
        set_auto_column_width(product_ws)
        set_auto_column_width(platform_ws)
        set_required_header_style(product_ws)
        set_required_header_style(platform_ws)
    
    output.seek(0)
    return output


def parse_product_excel(file_bytes: bytes, db: Session, tenant_id: int) -> Dict[str, List[Dict[str, Any]]]:
    """解析产品导入Excel（支持多页签）"""
    excel_file = pd.ExcelFile(io.BytesIO(file_bytes))
    
    products = []
    platform_products = []
    
    # 尝试解析产品页签（支持多种可能的名字）
    product_sheet_names = ["产品", "产品导入模板", "Products", "产品表"]
    product_sheet_name = None
    for name in product_sheet_names:
        if name in excel_file.sheet_names:
            product_sheet_name = name
            break
    # 如果没找到，检查第一个 sheet 是否包含产品相关的列
    if not product_sheet_name and len(excel_file.sheet_names) > 0:
        first_sheet = excel_file.sheet_names[0]
        df_first = pd.read_excel(excel_file, sheet_name=first_sheet, nrows=1)
        cols = df_first.columns.str.strip().tolist()
        has_product_cols = any(c in cols for c in ["产品编码", "产品名称", "name", "product_code"])
        if has_product_cols:
            product_sheet_name = first_sheet
    
    if product_sheet_name:
        df = pd.read_excel(excel_file, sheet_name=product_sheet_name)
        df.columns = df.columns.str.strip()
        
        # 映射列名（支持新旧三种格式）
        col_mapping = {
            "产品编码": "product_code",
            "产品编码（必填）": "product_code",
            "*产品编码": "product_code",
            "产品名称": "name",
            "产品名称（必填）": "name",
            "*产品名称": "name",
            "name": "name",
            "product_code": "product_code",
            "英文名称": "name_en",
            "英文名称（选填）": "name_en",
            "产品类型": "product_type",
            "产品类型（选填）": "product_type",
            "产品属性": "product_attribute",
            "产品属性（选填）": "product_attribute",
            "分类": "category",
            "分类（选填）": "category",
            "类目": "product_category",
            "类目（选填）": "product_category",
            "*类目": "product_category",
            "父体编码": "parent_code",
            "父体编码（选填）": "parent_code",
            "*父体编码": "parent_code",
            "父标题": "parent_title",
            "父标题（选填）": "parent_title",
            "*父标题": "parent_title",
            "品牌": "brand",
            "品牌（选填）": "brand",
            "采购价": "purchase_price",
            "采购价（选填）": "purchase_price",
            "建议售价": "sale_price",
            "建议售价（选填）": "sale_price",
            "主图URL": "main_image",
            "主图URL（选填）": "main_image",
            "重量(g)": "weight",
            "重量(g)（选填）": "weight",
            "重量(kg)": "weight",
            "重量(kg)（选填）": "weight",
            "长(cm)": "length",
            "长(cm)（选填）": "length",
            "宽(cm)": "width",
            "宽(cm)（选填）": "width",
            "高(cm)": "height",
            "高(cm)（选填）": "height",
            "状态": "status",
            "状态（选填）": "status",
            # 绑定成品多列（支持1~N组，每组: 绑定成品N + 数量N）
            "绑定配件": "bind_accessories",
            "绑定配件（选填）": "bind_accessories",
        }
        df = df.rename(columns={k: v for k, v in col_mapping.items() if k in df.columns})
        
        if "product_code" not in df.columns or "name" not in df.columns:
            raise ValueError(f"页签 '{product_sheet_name}' 缺少必需列: 产品编码、产品名称")
        
        status_map = {"启用": "active", "停用": "inactive", "归档": "archived"}
        type_map = {"成品": "finished", "配件": "accessory"}
        attr_map = {"通货": "general", "定制品": "custom"}
        
        for idx, row in df.iterrows():
            product_code = str(row["product_code"]).strip() if pd.notna(row["product_code"]) else ""
            name = str(row["name"]).strip() if pd.notna(row["name"]) else ""
            
            if not product_code or product_code == "nan":
                raise ValueError(f"产品页签第 {idx + 2} 行: 产品编码不能为空")
            if not name or name == "nan":
                raise ValueError(f"产品页签第 {idx + 2} 行: 产品名称不能为空")
            
            if product_code in [item.get("product_code") for item in products]:
                raise ValueError(f"产品页签第 {idx + 2} 行: 产品编码 '{product_code}' 重复")
            
            row_data = {"product_code": product_code, "name": name}
            
            for field in ["name_en", "category", "product_category", "parent_code", "parent_title", "brand", "main_image"]:
                val = row.get(field)
                row_data[field] = str(val).strip() if pd.notna(val) and str(val).strip() != "nan" else None
            
            # 解析绑定成品: 多列格式（绑定成品1/数量1, 绑定成品2/数量2, ...）
            # 同时兼容旧的单列"绑定配件"格式（编码×数量, 编码×数量）
            bind_list = []

            # 优先尝试新多列格式
            has_new_format = False
            for i in range(1, 50):  # 支持到49组，足够用
                col_code = f"绑定成品{i}"
                col_qty = f"数量{i}"
                if col_code in df.columns or col_qty in df.columns:
                    has_new_format = True
                    code_val = row.get(col_code)
                    qty_val = row.get(col_qty)
                    code_str = str(code_val).strip() if pd.notna(code_val) else ""
                    qty_str = str(qty_val).strip() if pd.notna(qty_val) else ""
                    if code_str and code_str not in ("", "nan"):
                        try:
                            qty = int(float(qty_str)) if qty_str and qty_str != "nan" else 1
                        except (ValueError, TypeError):
                            qty = 1
                        if qty > 0:
                            bind_list.append({"finished_code": code_str, "quantity": qty})
                elif has_new_format:
                    break  # 遇到第一组缺失就停止（连续的）

            # 回退到旧单列格式: "P002×2, P003×1"
            if not bind_list:
                bind_raw = row.get("bind_accessories")
                if pd.notna(bind_raw) and str(bind_raw).strip() not in ("", "nan"):
                    bind_str = str(bind_raw).strip()
                    import re
                    parts = re.split(r'[,，]', bind_str)
                    for part in parts:
                        part = part.strip()
                        if not part:
                            continue
                        m = re.match(r'^([^×*xX]+)\s*[×*xX]\s*(\d+)$', part)
                        if m:
                            acc_code = m.group(1).strip()
                            acc_qty = int(m.group(2))
                            if acc_code and acc_qty > 0:
                                bind_list.append({"finished_code": acc_code, "quantity": acc_qty})

            row_data["bind_accessories"] = bind_list if bind_list else None
            
            product_type_str = row.get("product_type")
            if pd.notna(product_type_str) and str(product_type_str).strip() != "nan":
                types = [t.strip() for t in str(product_type_str).split(",")]
                row_data["product_type"] = [type_map.get(t, t) for t in types]
            else:
                row_data["product_type"] = None
            
            attr_val = row.get("product_attribute")
            if pd.notna(attr_val) and str(attr_val).strip() != "nan":
                row_data["product_attribute"] = attr_map.get(str(attr_val).strip(), str(attr_val).strip())
            else:
                row_data["product_attribute"] = None
            
            for field in ["purchase_price", "sale_price", "weight", "length", "width", "height"]:
                val = row.get(field)
                try:
                    row_data[field] = float(val) if pd.notna(val) and str(val).strip() not in ("", "nan") else None
                except (ValueError, TypeError):
                    row_data[field] = None
            
            status_val = row.get("status")
            if pd.notna(status_val) and str(status_val).strip() != "nan":
                row_data["status"] = status_map.get(str(status_val).strip(), "active")
            else:
                row_data["status"] = "active"
            
            products.append(row_data)
    
    # 解析平台商品页签
    platform_sheet_names = ["平台商品", "Platform Products", "平台"]
    platform_sheet_name = None
    for name in platform_sheet_names:
        if name in excel_file.sheet_names:
            platform_sheet_name = name
            break
    
    # 预加载所有产品，用于平台商品页签查找产品名称
    all_products = db.execute(text("""
        SELECT id, product_code, name, purchase_price
        FROM products
        WHERE tenant_id = :tid AND deleted_at IS NULL
        ORDER BY product_code
    """), {"tid": tenant_id}).fetchall()

    if platform_sheet_name:
        df = pd.read_excel(excel_file, sheet_name=platform_sheet_name)
        df.columns = df.columns.str.strip()
        
        # 映射列名
        col_mapping = {
            "产品编码": "product_code",
            "产品编码（必填）": "product_code",
            "*产品编码": "product_code",
            "品名": "product_name",
            "品名（选填）": "product_name",
            "平台": "platform",
            "平台（必填）": "platform",
            "*平台": "platform",
            "店铺": "store_with_site",
            "店铺（必填）": "store_with_site",
            "*店铺": "store_with_site",
            "店铺名称": "store_name",
            "店铺名称（必填）": "store_name",
            "*店铺名称": "store_name",
            "站点": "store_site",
            "站点（选填）": "store_site",
            "*站点": "store_site",
            "平台商品ID": "platform_product_id",
            "ASIN": "asin",
            "SKU": "sku",
            "标题": "title",
            "英文标题": "title_en",
            "图片URL": "image_url",
            "币种": "currency",
            "售价": "price",
            "成本价": "cost_price",
            "状态": "status",
        }
        df = df.rename(columns={k: v for k, v in col_mapping.items() if k in df.columns})
        
        # 检查必需列
        required_cols = ["product_code", "platform"]
        if "store_with_site" not in df.columns and "store_name" not in df.columns:
            raise ValueError(f"平台商品页签缺少必需列: 店铺")
        for col in required_cols:
            if col not in df.columns:
                raise ValueError(f"平台商品页签缺少必需列: {col}")
        
        status_map = {"启用": "active", "停用": "inactive", "归档": "archived"}
        valid_platforms = STANDARD_PLATFORMS | get_custom_platforms(db, tenant_id)
        platform_aliases = {
            "amazon": "amazon",
            "ebay": "ebay",
            "walmart": "walmart",
            "shopify": "shopify",
            "shopee": "shopee",
            "lazada": "lazada",
            "tiktok": "tiktok",
            "tiktok shop": "tiktok",
            "temu": "temu",
            "other": "other",
            # 新平台类型中文别名
            "temu半托": "temu_half",
            "temu全托": "temu_full",
            "shein半托": "shein_half",
            "shein全托": "shein_full",
            "速卖通半托": "aliexpress_half",
            "速卖通全托": "aliexpress_full",
        }
        
        for idx, row in df.iterrows():
            product_code = str(row["product_code"]).strip() if pd.notna(row["product_code"]) else ""
            platform = str(row["platform"]).strip().lower() if pd.notna(row["platform"]) else ""
            
            if not product_code or product_code == "nan":
                raise ValueError(f"平台商品页签第 {idx + 2} 行: 产品编码不能为空")
            if not platform or platform == "nan":
                raise ValueError(f"平台商品页签第 {idx + 2} 行: 平台不能为空")
            
            # 验证平台
            normalized_platform = platform_aliases.get(platform, platform)
            if normalized_platform not in valid_platforms:
                raise ValueError(f"平台商品页签第 {idx + 2} 行: 平台 '{platform}' 无效，有效平台: {', '.join(valid_platforms)}")
            platform = normalized_platform
            
            store_names = []
            store_sites = []
            store_name = ""
            store_site = None
            store_with_site_raw = ""

            # 读取店铺列（只支持店铺名，不再按 - 拆分站点）
            if "store_with_site" in df.columns:
                store_with_site = str(row["store_with_site"]).strip() if pd.notna(row.get("store_with_site")) else ""
                store_with_site_raw = store_with_site
                if not store_with_site or store_with_site == "nan":
                    raise ValueError(f"平台商品页签第 {idx + 2} 行: 店铺不能为空")

                # 分割多个店铺（支持中英文逗号、分号、竖线）
                import re
                store_items = re.split(r'[,，;；|]', store_with_site)
                for item in store_items:
                    item = item.strip()
                    if not item:
                        continue
                    # 整体作为店铺名，不拆分
                    store_names.append(item)
                    store_sites.append(None)
            # 兼容旧格式
            elif "store_name" in df.columns:
                store_name = str(row["store_name"]).strip() if pd.notna(row["store_name"]) else ""
                store_site = str(row["store_site"]).strip() if pd.notna(row.get("store_site")) and str(row.get("store_site")) != "nan" else None
                store_with_site_raw = store_name
                if store_site:
                    store_with_site_raw = f"{store_name}-{store_site}"

                if not store_name or store_name == "nan":
                    raise ValueError(f"平台商品页签第 {idx + 2} 行: 店铺名称不能为空")

                store_names = [s.strip() for s in store_name.split("|") if s.strip()]
                store_sites = [s.strip() for s in (store_site or "").split("|") if s.strip()] if store_site else []
                if not store_sites:
                    store_sites = [None] * len(store_names)
                if len(store_names) != len(store_sites):
                    raise ValueError(f"平台商品页签第 {idx + 2} 行: 店铺名称和站点的数量不一致 ({len(store_names)} vs {len(store_sites)})")
            else:
                raise ValueError(f"平台商品页签第 {idx + 2} 行: 缺少店铺信息")
            
            row_data = {
                "product_code": product_code,
                "platform": platform,
                "store_name": store_name,
                "store_site": store_site,
                "store_names": store_names,
                "store_sites": store_sites,
                "store_with_site_raw": store_with_site_raw,
            }

            # 查找关联的产品名称（品名）：优先用Excel中填写的，没有则自动查找
            product_name = None
            # 先检查Excel中是否有品名列
            if "product_name" in df.columns:
                val = row.get("product_name")
                if pd.notna(val) and str(val).strip() not in ("", "nan"):
                    product_name = str(val).strip()
            # Excel没填时自动查找
            if not product_name:
                for p in products:
                    if p.get("product_code") == product_code:
                        product_name = p.get("name")
                        break
                # 从已加载的 all_products 中查找，不再逐行查询数据库
                if not product_name:
                    for p in all_products:
                        if str(p[1]).strip() == product_code:
                            product_name = p[2]
                            break
            row_data["product_name"] = product_name or ""
            
            for field in ["platform_product_id", "asin", "spu", "sku", "title", "title_en", "image_url", "currency"]:
                val = row.get(field)
                row_data[field] = str(val).strip() if pd.notna(val) and str(val).strip() != "nan" else None
            
            for field in ["price", "cost_price"]:
                val = row.get(field)
                try:
                    row_data[field] = float(val) if pd.notna(val) and str(val).strip() not in ("", "nan") else None
                except (ValueError, TypeError):
                    row_data[field] = None
            
            status_val = row.get("status")
            if pd.notna(status_val) and str(status_val).strip() != "nan":
                row_data["status"] = status_map.get(str(status_val).strip(), "active")
            else:
                row_data["status"] = "active"
            
            platform_products.append(row_data)
    
    # 如果没有解析到任何数据，给出更详细的提示
    if not products and not platform_products:
        sheet_names_str = ", ".join(f"'{s}'" for s in excel_file.sheet_names)
        raise ValueError(f"无法解析数据，Excel文件包含 {len(excel_file.sheet_names)} 个页签: {sheet_names_str}\n请确保页签名称为 '产品' 或 '平台商品'，或下载正确的模板！")
    
    return {
        "products": products,
        "platform_products": platform_products
    }


def parse_outbound_excel(file_bytes: bytes, db: Session, tenant_id: int) -> Dict[str, Any]:
    """解析出库单Excel（返回明细 items 与订单级字段 order_info）"""
    df = pd.read_excel(io.BytesIO(file_bytes))
    df.columns = df.columns.str.strip()

    # 映射列名（兼容新旧模板字段名）
    col_mapping = {
        "产品编码/SKU": "sku",
        "产品编码/SKU（必填）": "sku",
        "*产品编码/SKU": "sku",
        "SKU": "sku",
        "SKU（选填）": "sku",
        "产品编码": "sku",
        "产品编码（必填）": "sku",
        "*产品编码": "sku",
        "品名": "product_name",
        "品名（选填）": "product_name",
        "出货箱数": "quantity",
        "出货箱数（必填）": "quantity",
        "*出货箱数": "quantity",
        "出库数量": "quantity",
        "出库数量（必填）": "quantity",
        "*出库数量": "quantity",
        "数量": "quantity",
        "数量（必填）": "quantity",
        "*数量": "quantity",
        "单价": "unit_price",
        "单价（选填）": "unit_price",
        "备注": "notes",
        "备注（选填）": "notes",
        "明细备注": "notes",
        "明细备注（选填）": "notes",
        "订单备注": "order_notes",
        "订单备注（选填）": "order_notes",
        "出库类型": "outbound_type",
        "出库类型（选填）": "outbound_type",
        "出库类型（必填）": "outbound_type",
        "*出库类型": "outbound_type",
        "仓库": "warehouse",
        "仓库（选填）": "warehouse",
        "仓库（必填）": "warehouse",
        "*仓库": "warehouse",
        "物流公司": "logistics_company",
        "物流公司（必填）": "logistics_company",
        "*物流公司": "logistics_company",
        "发货渠道": "shipping_channel",
        "发货渠道（必填）": "shipping_channel",
        "*发货渠道": "shipping_channel",
        "重量（公斤）": "weight_kg",
        "重量(公斤)": "weight_kg",
        "重量（公斤）（必填）": "weight_kg",
        "重量(公斤)（必填）": "weight_kg",
        "*重量（公斤）": "weight_kg",
        "*重量(公斤)": "weight_kg",
        "重量（kg）": "weight_kg",
        "重量(kg)": "weight_kg",
        "重量": "weight_kg",
        "箱数": "box_count",
        "箱数（选填）": "box_count",
        "店铺分组": "store_group",
        "店铺分组（选填）": "store_group",
        "备货位置": "goods_location",
        "备货位置（选填）": "goods_location",
    }
    df = df.rename(columns={k: v for k, v in col_mapping.items() if k in df.columns})

    # 验证必需列
    if "sku" not in df.columns and "product_code" not in df.columns:
        raise ValueError("缺少必需列: 产品编码/SKU")
    if "quantity" not in df.columns:
        raise ValueError("缺少必需列: 出库数量（或 出货箱数）")

    # 一次性查询所有产品和平台产品到内存，避免逐行查询导致连接超时
    all_products = db.execute(text("""
        SELECT p.id, p.product_code, p.name, p.purchase_price
        FROM products p
        WHERE p.tenant_id = :tid AND p.deleted_at IS NULL
        ORDER BY p.product_code
    """), {"tid": tenant_id}).fetchall()

    all_platform_products = db.execute(text("""
        SELECT pp.sku, pp.product_id
        FROM platform_products pp
        WHERE pp.tenant_id = :tid AND pp.deleted_at IS NULL
    """), {"tid": tenant_id}).fetchall()

    all_store_groups = db.execute(text("""
        SELECT id, name FROM store_groups
        WHERE tenant_id = :tid AND deleted_at IS NULL
    """), {"tid": tenant_id}).fetchall()
    store_group_name_map = {str(g[1]).strip(): int(g[0]) for g in all_store_groups if g[1]}
    store_group_ids = {int(g[0]) for g in all_store_groups}
    outbound_type_aliases = {
        "销售出库": "sale", "sale": "sale",
        "退货供应商": "return_supplier", "return_supplier": "return_supplier",
        "调拨出库": "transfer", "transfer": "transfer",
        "报废": "scrap", "scrap": "scrap",
        "盘点调整": "adjustment", "adjustment": "adjustment",
        "发FBA仓": "shipment_fba", "发fba仓": "shipment_fba", "shipment_fba": "shipment_fba",
        "其他": "other", "other": "other",
    }

    def _cell_text(row, key: str) -> str:
        if key not in df.columns:
            return ""
        raw = row.get(key)
        if pd.isna(raw):
            return ""
        s = str(raw).strip()
        return "" if s.lower() == "nan" else s

    # 构建产品匹配字典
    product_code_map = {str(p[1]).strip().lower(): (p[0], p[2], p[3]) for p in all_products}
    product_id_map = {p[0]: (p[2], p[3]) for p in all_products}
    platform_sku_map = {str(pp[0]).strip().lower(): pp[1] for pp in all_platform_products if pp[0]}
    items = []
    order_info: Dict[str, Any] = {}
    for idx, row in df.iterrows():
        row_no = idx + 2
        sku = _cell_text(row, "sku")
        if not sku:
            raise ValueError(f"第 {row_no} 行: 产品编码/SKU不能为空")

        raw_qty = row.get("quantity")
        try:
            quantity = int(float(raw_qty)) if pd.notna(raw_qty) and str(raw_qty).strip() != "" else 0
        except (ValueError, TypeError):
            raise ValueError(f"第 {row_no} 行: 出库数量格式不正确")
        if quantity <= 0:
            raise ValueError(f"第 {row_no} 行: 出库数量必须大于0")

        product_id = None
        product_name = ""
        purchase_price = None
        sku_lower = sku.lower()
        if sku_lower in product_code_map:
            product_id, product_name, purchase_price = product_code_map[sku_lower]
        elif sku_lower in platform_sku_map:
            product_id = platform_sku_map[sku_lower]
            pid_info = product_id_map.get(product_id)
            if pid_info:
                product_name, purchase_price = pid_info
        if product_id is None:
            raise ValueError(f"第 {row_no} 行: SKU/产品编码 '{sku}' 不存在")

        # 明细单价：模板填写则用模板值，否则取产品采购价
        row_unit_price = None
        if "unit_price" in df.columns:
            raw_price = row.get("unit_price")
            if pd.notna(raw_price) and str(raw_price).strip() not in ("", "nan"):
                try:
                    row_unit_price = float(str(raw_price).replace("¥", "").replace("￥", "").strip())
                except (ValueError, TypeError):
                    raise ValueError(f"第 {row_no} 行: 单价格式不正确")
        unit_price = row_unit_price if row_unit_price is not None else (float(purchase_price) if purchase_price else 0)

        # 订单级字段：跨行取首个非空值（同一单据每行可重复填写）
        if "outbound_type" not in order_info:
            raw_type = _cell_text(row, "outbound_type")
            if raw_type:
                mapped_type = outbound_type_aliases.get(raw_type) or outbound_type_aliases.get(raw_type.lower())
                if not mapped_type:
                    raise ValueError(
                        f"第 {row_no} 行: 出库类型 '{raw_type}' 无效"
                        "（可选：销售出库/退货供应商/调拨出库/报废/盘点调整/发FBA仓/其他）"
                    )
                order_info["outbound_type"] = mapped_type
        for field in ("warehouse", "logistics_company", "shipping_channel", "goods_location"):
            if field not in order_info:
                val = _cell_text(row, field)
                if val:
                    order_info[field] = val
        if "notes" not in order_info:
            val = _cell_text(row, "order_notes") or _cell_text(row, "notes")
            if val:
                order_info["notes"] = val
        if "weight_kg" not in order_info and "weight_kg" in df.columns:
            raw_weight = row.get("weight_kg")
            if pd.notna(raw_weight) and str(raw_weight).strip() not in ("", "nan"):
                try:
                    weight_val = float(
                        str(raw_weight).replace("kg", "").replace("KG", "").replace("公斤", "").strip()
                    )
                except (ValueError, TypeError):
                    raise ValueError(f"第 {row_no} 行: 重量（公斤）格式不正确")
                if weight_val < 0:
                    raise ValueError(f"第 {row_no} 行: 重量（公斤）不能为负数")
                order_info["weight_kg"] = weight_val
        if "box_count" not in order_info and "box_count" in df.columns:
            raw_box = row.get("box_count")
            if pd.notna(raw_box) and str(raw_box).strip() not in ("", "nan"):
                try:
                    box_val = int(float(str(raw_box).strip()))
                except (ValueError, TypeError):
                    raise ValueError(f"第 {row_no} 行: 箱数格式不正确")
                if box_val < 0:
                    raise ValueError(f"第 {row_no} 行: 箱数不能为负数")
                order_info["box_count"] = box_val
        if "store_group_id" not in order_info:
            raw_group = _cell_text(row, "store_group")
            if raw_group:
                group_id = None
                if raw_group.isdigit() and int(raw_group) in store_group_ids:
                    group_id = int(raw_group)
                if group_id is None:
                    group_id = store_group_name_map.get(raw_group)
                if group_id is None:
                    raise ValueError(f"第 {row_no} 行: 店铺分组 '{raw_group}' 不存在")
                order_info["store_group_id"] = group_id
                order_info["store_group_name"] = raw_group

        items.append({
            "product_id": product_id,
            "quantity": quantity,
            "unit_price": unit_price,
            "notes": _cell_text(row, "notes"),
        })
    return {"items": items, "order_info": order_info}


def create_inventory_count_template(db: Session, tenant_id: int) -> io.BytesIO:
    """创建仓库盘存Excel模板（清点对象为配件，示例数据为假数据，上传时以产品编码匹配系统库存）"""
    data = {
        "产品编码": ["BXHS-PJ-00001", "BXHS-PJ-00002", "BXHS-PJ-00003"],
        "产品名称": ["示例配件-硅胶垫片", "示例配件-挂钩", "示例配件-扎带"],
        "仓库": ["主仓库", "主仓库", ""],
        "盘点数量": [100, 50, 0],
        "备注": ["", "示例数据，请替换为实际盘点数据", ""],
    }

    df = pd.DataFrame(data)

    required_cols = ["产品编码", "盘点数量"]

    output = io.BytesIO()
    with pd.ExcelWriter(output, engine='openpyxl') as writer:
        df.to_excel(writer, index=False, sheet_name='仓库盘存')
        worksheet = writer.sheets['仓库盘存']

        for cell in worksheet[1]:
            if cell.value in required_cols:
                cell.value = f"*{cell.value}"

        set_auto_column_width(worksheet)
        set_required_header_style(worksheet)

    output.seek(0)
    return output


def parse_inventory_count_excel(file_bytes: bytes, db: Session, tenant_id: int) -> tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    """解析仓库盘存Excel，对比系统库存并返回差异。

    产品编码为空或无法匹配、但填写了产品名称的行，会作为「待分配呆滞库存」返回，
    由运营在盘存弹窗中手工分配给同名/相似名称的配件产品。
    """
    df = pd.read_excel(io.BytesIO(file_bytes))
    df.columns = df.columns.str.strip()
    
    col_mapping = {
        "产品编码": "product_code",
        "产品编码（必填）": "product_code",
        "*产品编码": "product_code",
        "产品名称": "product_name",
        "仓库": "warehouse",
        "系统库存": "system_quantity",
        "盘点数量": "count_quantity",
        "盘点数量（必填）": "count_quantity",
        "*盘点数量": "count_quantity",
        "备注": "notes",
    }
    df = df.rename(columns={k: v for k, v in col_mapping.items() if k in df.columns})
    
    required_cols = ["product_code", "count_quantity"]
    for col in required_cols:
        if col not in df.columns:
            raise ValueError(f"缺少必需列: {col}")
    
    all_products = db.execute(text("""
        SELECT product_code, name, id, local_quantity, local_warehouse
        FROM products 
        WHERE tenant_id = :tid AND deleted_at IS NULL
        ORDER BY product_code
    """), {"tid": tenant_id}).fetchall()
    
    product_code_map = {p[0]: (p[1], p[2], p[3] or 0, p[4] or "") for p in all_products}
    
    items = []
    unallocated_items = []
    for idx, row in df.iterrows():
        product_code = str(row["product_code"]).strip() if pd.notna(row["product_code"]) else ""
        if product_code == "nan":
            product_code = ""
        product_name = str(row.get("product_name", "")).strip() if pd.notna(row.get("product_name")) else ""
        if product_name == "nan":
            product_name = ""
        count_quantity = int(row["count_quantity"]) if pd.notna(row["count_quantity"]) else 0
        warehouse = str(row.get("warehouse", "")).strip() if pd.notna(row.get("warehouse")) else ""
        if warehouse == "nan":
            warehouse = ""
        notes = str(row.get("notes", "")).strip() if pd.notna(row.get("notes")) else ""
        
        # 跳过完全空白的行（无编码、无名称且数量为 0）
        if not product_code and not product_name and count_quantity == 0:
            continue

        # 跳过模板自带的示例行（避免直接上传未修改的模板产生垃圾数据）
        if product_name.startswith("示例配件"):
            continue

        if count_quantity < 0:
            raise ValueError(f"第 {idx + 2} 行: 盘点数量不能为负数")
        
        # 产品编码为空或不存在：若填写了产品名称，则进入待分配呆滞库存
        if not product_code or product_code not in product_code_map:
            if not product_name:
                if not product_code:
                    raise ValueError(f"第 {idx + 2} 行: 产品编码不能为空")
                raise ValueError(f"第 {idx + 2} 行: 产品编码 '{product_code}' 不存在，且未填写产品名称")
            if count_quantity > 0:
                code_note = (
                    f"盘存编码 {product_code} 未匹配" if product_code else "盘存未填写产品编码"
                )
                unallocated_items.append({
                    "product_name": product_name,
                    "quantity": count_quantity,
                    "warehouse": warehouse,
                    "notes": f"{code_note}；{notes}" if notes else code_note,
                })
            continue
        
        product_name, product_id, sys_qty, sys_warehouse = product_code_map[product_code]
        actual_warehouse = warehouse if warehouse else sys_warehouse
        
        difference = count_quantity - sys_qty
        
        items.append({
            "product_code": product_code,
            "product_name": product_name,
            "product_id": product_id,
            "warehouse": actual_warehouse,
            "system_quantity": sys_qty,
            "count_quantity": count_quantity,
            "difference": difference,
            "has_difference": difference != 0,
            "notes": notes,
        })
    
    return items, unallocated_items
