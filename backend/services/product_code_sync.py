"""开发机器人新品产品编号自动匹配/生成。

规则（与产品管理保持一致）：
- 中文名精确匹配产品管理中的有效产品（products.name）：
  * 唯一匹配 -> 使用该产品编码；
  * 多个同名但只有 1 个 product_type='finished' 的成品 -> 使用成品编码；
  * 多个同名成品（真歧义）-> 不自动选择，返回歧义信息由人工处理；
  * 无同名产品 -> 自动新建成品产品档案（product_type='finished'，编码 BXHS-CP-#####）。
- 不采用 LIKE 模糊匹配，避免中文名包含关系造成错配。
"""
import logging
import re
from typing import Dict, List, Optional, Tuple

from sqlalchemy import text

logger = logging.getLogger(__name__)

PRODUCT_CODE_PREFIX = "BXHS-CP-"
_STANDARD_PRODUCT_CODE_RE = re.compile(rf"{re.escape(PRODUCT_CODE_PREFIX)}(\d+)")


def parse_standard_product_code(code: object) -> Optional[int]:
    """仅解析完整匹配 BXHS-CP-<数字> 的标准编码。

    BXHS-CP-05984-1 这类历史后缀/副本编码不能把多个数字段拼接成更大的序号。
    """
    if code is None:
        return None
    matched = _STANDARD_PRODUCT_CODE_RE.fullmatch(str(code).strip())
    return int(matched.group(1)) if matched else None


class ProductCodeIndex:
    """一次性加载租户产品名称索引，供同步/批量回填复用（避免逐条查库）。"""

    def __init__(self, db, tenant_id: int):
        self.db = db
        self.tenant_id = tenant_id
        self.by_name: Dict[str, List[Tuple[str, str]]] = {}
        self.known_codes: set = set()
        max_num = 0

        rows = db.execute(text("""
            SELECT TRIM(name), product_code, product_type
            FROM products
            WHERE tenant_id = :tid AND deleted_at IS NULL
              AND name IS NOT NULL AND TRIM(name) <> ''
              AND product_code IS NOT NULL AND TRIM(product_code) <> ''
        """), {"tid": tenant_id}).fetchall()
        for name, code, ptype in rows:
            code = str(code).strip()
            self.by_name.setdefault(str(name).strip(), []).append((code, str(ptype or "").strip()))

        # 取号需包含已删除行：products.product_code 唯一键包含历史已删除行
        code_rows = db.execute(text(
            "SELECT product_code FROM products WHERE tenant_id = :tid AND product_code LIKE :pat"
        ), {"tid": tenant_id, "pat": f"{PRODUCT_CODE_PREFIX}%"}).fetchall()
        for (code,) in code_rows:
            code = str(code).strip()
            self.known_codes.add(code)
            code_num = parse_standard_product_code(code)
            if code_num is not None:
                max_num = max(max_num, code_num)
        self._next_num = max_num + 1

    def next_code(self) -> str:
        while True:
            code = f"{PRODUCT_CODE_PREFIX}{self._next_num:05d}"
            self._next_num += 1
            if code not in self.known_codes:
                self.known_codes.add(code)
                return code

    def match(self, name: str) -> Tuple[Optional[str], str, List[str]]:
        """返回 (product_code, status, conflict_codes)。

        status: matched | matched_finished | ambiguous | missing
        """
        name = (name or "").strip()
        if not name:
            return None, "missing", []
        products = self.by_name.get(name) or []
        if not products:
            return None, "missing", []
        if len(products) == 1:
            return products[0][0], "matched", []
        finished = [code for code, ptype in products if ptype == "finished"]
        if len(finished) == 1:
            return finished[0], "matched_finished", []
        return None, "ambiguous", [code for code, _ in products]

    def create_finished_product(
        self,
        name: str,
        name_en: Optional[str] = None,
        category: Optional[str] = None,
        price=None,
        code: Optional[str] = None,
    ) -> str:
        name = (name or "").strip()[:255]
        code = code or self.next_code()
        self.db.execute(text("""
            INSERT INTO products (tenant_id, product_code, name, name_en, product_type, product_attribute,
                                  category, purchase_price, status, is_robot_monitored, no_accessory, local_quantity)
            VALUES (:tid, :code, :name, :name_en, 'finished', 'general',
                    :category, :price, 'active', 1, 0, 0)
        """), {
            "tid": self.tenant_id,
            "code": code,
            "name": name,
            # products.name_en 为 varchar(255)，飞书英文标题可能更长，需截断避免 Data too long
            "name_en": (name_en or "").strip()[:255] or None,
            "category": (category or "").strip()[:100] or None,
            "price": price,
        })
        self.by_name.setdefault(name, []).append((code, "finished"))
        logger.info(f"新品「{name}」未匹配到产品库，自动创建成品商品 {code}")
        return code

    def ensure(
        self,
        name: str,
        name_en: Optional[str] = None,
        category: Optional[str] = None,
        price=None,
    ) -> Tuple[Optional[str], str, List[str]]:
        """匹配或自动创建产品编码；歧义时不自动选择。"""
        code, status, conflicts = self.match(name)
        if code:
            return code, status, conflicts
        if status == "missing":
            code = self.create_finished_product(name, name_en, category, price)
            return code, "created", []
        return None, status, conflicts
