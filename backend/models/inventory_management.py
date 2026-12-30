from sqlalchemy import Column, Integer, String, Enum, DateTime, Date, DECIMAL, Text, JSON, ForeignKey
from models.base import BaseModel
import enum


class PurchaseOrderStatus(str, enum.Enum):
    DRAFT = "draft"
    PENDING = "pending"
    APPROVED = "approved"
    PURCHASED = "purchased"  # 已采购
    PARTIAL_RECEIVED = "partial_received"
    PENDING_RESHIPMENT = "pending_reshipment"  # 待补发
    COMPLETED = "completed"
    CANCELLED = "cancelled"


class InboundOrderStatus(str, enum.Enum):
    DRAFT = "draft"
    CONFIRMED = "confirmed"
    CANCELLED = "cancelled"


class InboundType(str, enum.Enum):
    PURCHASE = "purchase"
    RETURN = "return"
    TRANSFER = "transfer"
    ADJUSTMENT = "adjustment"
    OTHER = "other"


class OutboundOrderStatus(str, enum.Enum):
    DRAFT = "draft"
    CONFIRMED = "confirmed"
    CANCELLED = "cancelled"


class OutboundType(str, enum.Enum):
    SALE = "sale"
    RETURN_SUPPLIER = "return_supplier"
    TRANSFER = "transfer"
    SCRAP = "scrap"
    ADJUSTMENT = "adjustment"
    SHIPMENT = "shipment"
    SHIPMENT_FBA = "shipment_fba"
    OTHER = "other"


class BatchStatus(str, enum.Enum):
    ACTIVE = "active"
    DEPLETED = "depleted"
    EXPIRED = "expired"
    FROZEN = "frozen"


class PurchaseOrder(BaseModel):
    __tablename__ = "purchase_orders"

    id = Column(Integer, primary_key=True, index=True, comment="采购订单ID")
    tenant_id = Column(Integer, ForeignKey("tenants.id"), nullable=False, index=True, comment="租户ID")
    order_number = Column(String(50), nullable=False, comment="采购单号")
    supplier = Column(String(200), nullable=True, comment="供应商")
    contact_person = Column(String(100), nullable=True, comment="联系人")
    contact_phone = Column(String(50), nullable=True, comment="联系电话")
    warehouse = Column(String(100), nullable=True, comment="收货仓库")
    store_group_id = Column(Integer, ForeignKey("store_groups.id"), nullable=True, index=True, comment="店铺分组ID")
    platform = Column(String(50), nullable=True, comment="所属平台(向后兼容)")
    expected_date = Column(Date, nullable=True, comment="预计到货日期")
    total_amount = Column(DECIMAL(12, 2), default=0, comment="总金额")
    status = Column(Enum(PurchaseOrderStatus, values_callable=lambda e: [m.value for m in e]), default=PurchaseOrderStatus.DRAFT, comment="状态")
    notes = Column(Text, nullable=True, comment="备注")
    created_by = Column(Integer, ForeignKey("users.id"), nullable=True, comment="创建人")
    approved_by = Column(Integer, ForeignKey("users.id"), nullable=True, comment="审批人")
    approved_at = Column(DateTime, nullable=True, comment="审批时间")


class PurchaseOrderItem(BaseModel):
    __tablename__ = "purchase_order_items"

    id = Column(Integer, primary_key=True, index=True, comment="采购明细ID")
    purchase_order_id = Column(Integer, ForeignKey("purchase_orders.id"), nullable=False, index=True, comment="采购订单ID")
    product_id = Column(Integer, ForeignKey("products.id"), nullable=False, index=True, comment="商品ID")
    quantity = Column(Integer, nullable=False, default=0, server_default="0", comment="采购数量")
    received_quantity = Column(Integer, nullable=False, default=0, server_default="0", comment="已收货数量")
    unit_price = Column(DECIMAL(12, 2), default=0, comment="采购单价")
    total_price = Column(DECIMAL(12, 2), default=0, comment="小计金额")
    notes = Column(Text, nullable=True, comment="备注")
    # 供应商名称（明细级，purchase 路由使用；同时回写 products.supplier 并自动建档 suppliers）
    supplier = Column(String(100), nullable=True, comment="供应商名称")
    parent_product_id = Column(Integer, ForeignKey("products.id"), nullable=True, index=True, comment="关联成品ID（配件行）")
    store_group_id = Column(Integer, ForeignKey("store_groups.id"), nullable=True, index=True, comment="店铺分组ID（明细级）")


class InboundOrder(BaseModel):
    __tablename__ = "inbound_orders"

    id = Column(Integer, primary_key=True, index=True, comment="入库订单ID")
    tenant_id = Column(Integer, ForeignKey("tenants.id"), nullable=False, index=True, comment="租户ID")
    order_number = Column(String(50), nullable=False, comment="入库单号")
    purchase_order_id = Column(Integer, ForeignKey("purchase_orders.id"), nullable=True, index=True, comment="关联采购单ID")
    inbound_type = Column(Enum(InboundType, values_callable=lambda e: [m.value for m in e]), default=InboundType.PURCHASE, comment="入库类型")
    warehouse = Column(String(100), nullable=True, comment="收货仓库")
    handler = Column(String(100), nullable=True, comment="经办人")
    inbound_date = Column(DateTime, nullable=True, comment="入库日期")
    total_quantity = Column(Integer, nullable=False, default=0, comment="入库总数量")
    total_amount = Column(DECIMAL(12, 2), default=0, comment="入库总金额")
    status = Column(Enum(InboundOrderStatus, values_callable=lambda e: [m.value for m in e]), default=InboundOrderStatus.DRAFT, comment="状态")
    notes = Column(Text, nullable=True, comment="备注")
    created_by = Column(Integer, ForeignKey("users.id"), nullable=True, comment="创建人")
    confirmed_by = Column(Integer, ForeignKey("users.id"), nullable=True, comment="确认人")
    confirmed_at = Column(DateTime, nullable=True, comment="确认时间")


class InboundOrderItem(BaseModel):
    __tablename__ = "inbound_order_items"

    id = Column(Integer, primary_key=True, index=True, comment="入库明细ID")
    inbound_order_id = Column(Integer, ForeignKey("inbound_orders.id"), nullable=False, index=True, comment="入库订单ID")
    product_id = Column(Integer, ForeignKey("products.id"), nullable=False, index=True, comment="商品ID")
    quantity = Column(Integer, nullable=False, default=0, comment="入库数量")
    unit_price = Column(DECIMAL(12, 2), default=0, comment="采购单价")
    total_price = Column(DECIMAL(12, 2), default=0, comment="小计金额")
    batch_number = Column(String(50), nullable=True, comment="批次号")
    production_date = Column(Date, nullable=True, comment="生产日期")
    expiry_date = Column(Date, nullable=True, comment="过期日期")
    warehouse = Column(String(100), nullable=True, comment="存放仓库")
    # 货架号与采购关联（inbound 路由使用；存量库缺列由启动补丁补齐）
    shelf_number = Column(String(50), nullable=True, comment="货架号")
    purchase_order_item_id = Column(Integer, nullable=True, index=True, comment="关联采购明细ID")
    notes = Column(Text, nullable=True, comment="备注")
    attachments = Column(JSON, nullable=True, comment="入库明细附件（拍照等，JSON数组 [{url,name}]）")


class BatchType(str, enum.Enum):
    PURCHASE = "purchase"       # 采购入库
    ASSEMBLY = "assembly"       # 组装入库


class InventoryBatch(BaseModel):
    __tablename__ = "inventory_batches"

    id = Column(Integer, primary_key=True, index=True, comment="批次ID")
    tenant_id = Column(Integer, ForeignKey("tenants.id"), nullable=False, index=True, comment="租户ID")
    store_group_id = Column(Integer, ForeignKey("store_groups.id"), nullable=True, index=True, comment="店铺分组ID")
    product_id = Column(Integer, ForeignKey("products.id"), nullable=False, index=True, comment="商品ID")
    inbound_order_id = Column(Integer, ForeignKey("inbound_orders.id"), nullable=True, comment="关联入库单ID")
    inbound_item_id = Column(Integer, ForeignKey("inbound_order_items.id"), nullable=True, comment="关联入库明细ID")
    stock_transfer_order_id = Column(Integer, ForeignKey("stock_transfer_orders.id"), nullable=True, comment="关联挪货单ID")
    stock_transfer_item_id = Column(Integer, ForeignKey("stock_transfer_order_items.id"), nullable=True, comment="关联挪货明细ID")
    batch_number = Column(String(50), nullable=False, comment="批次号")
    initial_quantity = Column(Integer, nullable=False, comment="初始数量")
    current_quantity = Column(Integer, nullable=False, default=0, comment="当前剩余数量")
    locked_quantity = Column(Integer, nullable=False, default=0, comment="锁定数量")
    unit_price = Column(DECIMAL(12, 2), default=0, comment="采购单价")
    warehouse = Column(String(100), nullable=True, comment="存放仓库")
    shelf_number = Column(String(100), nullable=True, comment="货架号")
    inbound_date = Column(DateTime, nullable=True, comment="入库日期")
    production_date = Column(Date, nullable=True, comment="生产日期")
    expiry_date = Column(Date, nullable=True, comment="过期日期")
    status = Column(Enum(BatchStatus, values_callable=lambda e: [m.value for m in e]), default=BatchStatus.ACTIVE, comment="批次状态")
    batch_type = Column(Enum(BatchType, values_callable=lambda e: [m.value for m in e]), default=BatchType.PURCHASE, comment="批次类型")
    source_batch_id = Column(Integer, ForeignKey("inventory_batches.id"), nullable=True, comment="来源批次ID(组装入库时记录配件批次)")
    assembly_quantity = Column(Integer, nullable=True, comment="组装数量(每个成品消耗的配件数量)")
    notes = Column(Text, nullable=True, comment="备注")


class OutboundOrder(BaseModel):
    __tablename__ = "outbound_orders"

    id = Column(Integer, primary_key=True, index=True, comment="出库订单ID")
    tenant_id = Column(Integer, ForeignKey("tenants.id"), nullable=False, index=True, comment="租户ID")
    order_number = Column(String(50), nullable=False, comment="出库单号")
    outbound_type = Column(Enum(OutboundType, values_callable=lambda e: [m.value for m in e]), default=OutboundType.OTHER, comment="出库类型")
    warehouse = Column(String(100), nullable=True, comment="发货仓库")
    handler = Column(String(100), nullable=True, comment="经办人")
    outbound_date = Column(DateTime, nullable=True, comment="出库日期")
    total_quantity = Column(Integer, nullable=False, default=0, comment="出库总数量")
    total_amount = Column(DECIMAL(12, 2), default=0, comment="出库总金额")
    status = Column(Enum(OutboundOrderStatus, values_callable=lambda e: [m.value for m in e]), default=OutboundOrderStatus.DRAFT, comment="状态")
    store_group_id = Column(Integer, ForeignKey("store_groups.id"), nullable=True, index=True, comment="店铺分组ID")
    notes = Column(Text, nullable=True, comment="备注")
    created_by = Column(Integer, ForeignKey("users.id"), nullable=True, comment="创建人")
    confirmed_by = Column(Integer, ForeignKey("users.id"), nullable=True, comment="确认人")
    confirmed_at = Column(DateTime, nullable=True, comment="确认时间")

    # ===== 发货/出库管理扩展字段（2026-12-09）=====
    # 审批（点出库）前必填：物流公司 / 发货渠道 / 重量公斤数（后端 confirm 接口强校验）
    logistics_company = Column(String(100), nullable=True, comment="物流公司")
    shipping_channel = Column(String(100), nullable=True, comment="发货渠道")
    weight_kg = Column(DECIMAL(12, 3), nullable=True, comment="重量（公斤）")
    box_count = Column(Integer, nullable=True, comment="箱数")
    # 备货信息：货已备好 + 在仓库哪个位置（照片 + 位置说明）
    goods_location = Column(String(200), nullable=True, comment="备货位置（仓库哪个位置）")
    goods_images = Column(Text, nullable=True, comment="备货照片URL列表（JSON数组，货已备好实拍）")
    # RPA 附件：点出库后写飞书多维表触发RPA，发票自动开具、箱唛从亚马逊下载后回调上传
    invoice_urls = Column(Text, nullable=True, comment="发票附件URL列表（JSON数组，可多张；RPA/人工上传追加）")
    invoice_names = Column(Text, nullable=True, comment="发票文件名列表（JSON数组，与 invoice_urls 一一对应）")
    invoice_status = Column(String(20), nullable=True, comment="发票RPA状态：待RPA/已完成/触发失败")
    invoice_uploaded_at = Column(DateTime, nullable=True, comment="发票上传时间")
    box_label_urls = Column(Text, nullable=True, comment="箱唛附件URL列表（JSON数组，RPA从亚马逊下载后上传）")
    box_label_status = Column(String(20), nullable=True, comment="箱唛RPA状态：待RPA/已完成/触发失败")
    rpa_triggered_at = Column(DateTime, nullable=True, comment="RPA任务写入飞书时间")


class OutboundOrderItem(BaseModel):
    __tablename__ = "outbound_order_items"

    id = Column(Integer, primary_key=True, index=True, comment="出库明细ID")
    outbound_order_id = Column(Integer, ForeignKey("outbound_orders.id"), nullable=False, index=True, comment="出库订单ID")
    product_id = Column(Integer, ForeignKey("products.id"), nullable=False, index=True, comment="商品ID")
    batch_id = Column(Integer, ForeignKey("inventory_batches.id"), nullable=True, comment="扣减批次ID")
    batch_number = Column(String(50), nullable=True, comment="批次号")
    batch_details = Column(JSON, nullable=True, comment="跨批次扣减明细")
    quantity = Column(Integer, nullable=False, default=0, comment="出库数量")
    unit_price = Column(DECIMAL(12, 2), default=0, comment="出库单价")
    total_price = Column(DECIMAL(12, 2), default=0, comment="小计金额")
    notes = Column(Text, nullable=True, comment="备注")


class StockTransferOrderStatus(str, enum.Enum):
    DRAFT = "draft"
    CONFIRMED = "confirmed"
    CANCELLED = "cancelled"


class StockTransferOrder(BaseModel):
    __tablename__ = "stock_transfer_orders"

    id = Column(Integer, primary_key=True, index=True, comment="挪货申请ID")
    tenant_id = Column(Integer, ForeignKey("tenants.id"), nullable=False, index=True, comment="租户ID")
    order_number = Column(String(50), nullable=False, comment="挪货单号")
    source_store_group_id = Column(Integer, ForeignKey("store_groups.id"), nullable=False, index=True, comment="源店铺分组ID")
    target_store_group_id = Column(Integer, ForeignKey("store_groups.id"), nullable=False, index=True, comment="目标店铺分组ID")
    source_warehouse = Column(String(100), nullable=True, comment="源仓库（可选）")
    target_warehouse = Column(String(100), nullable=True, comment="目标仓库（可选）")
    total_quantity = Column(Integer, nullable=False, default=0, comment="总数量")
    total_amount = Column(DECIMAL(12, 2), default=0, comment="总金额")
    status = Column(Enum(StockTransferOrderStatus, values_callable=lambda e: [m.value for m in e]), default=StockTransferOrderStatus.DRAFT, comment="状态")
    notes = Column(Text, nullable=True, comment="备注")
    created_by = Column(Integer, ForeignKey("users.id"), nullable=True, comment="创建人")
    confirmed_by = Column(Integer, ForeignKey("users.id"), nullable=True, comment="审批人")
    confirmed_at = Column(DateTime, nullable=True, comment="审批时间")


class StockTransferOrderItem(BaseModel):
    __tablename__ = "stock_transfer_order_items"

    id = Column(Integer, primary_key=True, index=True, comment="明细ID")
    stock_transfer_order_id = Column(Integer, ForeignKey("stock_transfer_orders.id"), nullable=False, index=True, comment="挪货申请ID")
    product_id = Column(Integer, ForeignKey("products.id"), nullable=False, index=True, comment="商品ID")
    batch_id = Column(Integer, ForeignKey("inventory_batches.id"), nullable=True, comment="库存批次ID")
    batch_number = Column(String(50), nullable=True, comment="批次号")
    shelf_number = Column(String(100), nullable=True, comment="当前货架号")
    target_shelf_number = Column(String(100), nullable=True, comment="目标货架号")
    quantity = Column(Integer, nullable=False, default=0, comment="数量")
    unit_price = Column(DECIMAL(12, 2), default=0, comment="单价")
    total_price = Column(DECIMAL(12, 2), default=0, comment="小计金额")
    notes = Column(Text, nullable=True, comment="备注")


class ShipmentOrderStatus(str, enum.Enum):
    DRAFT = "draft"                    # 草稿
    CONFIRMED = "confirmed"            # 已确认
    CANCELLED = "cancelled"            # 已取消


class ShipmentOrder(BaseModel):
    __tablename__ = "shipment_orders"

    id = Column(Integer, primary_key=True, index=True, comment="发货单ID")
    tenant_id = Column(Integer, ForeignKey("tenants.id"), nullable=False, index=True, comment="租户ID")
    order_number = Column(String(50), nullable=False, comment="发货单号")
    store_group_id = Column(Integer, ForeignKey("store_groups.id"), nullable=True, index=True, comment="店铺分组ID")
    store_group_name = Column(String(100), nullable=True, comment="店铺分组名称")
    total_quantity = Column(Integer, nullable=False, default=0, comment="总数量")
    status = Column(Enum(ShipmentOrderStatus, values_callable=lambda e: [m.value for m in e]), default=ShipmentOrderStatus.DRAFT, comment="状态")
    notes = Column(Text, nullable=True, comment="备注")
    created_by = Column(Integer, ForeignKey("users.id"), nullable=True, comment="创建人")
    # 确认信息（shipments 路由使用的单段确认流程字段；与 warehouse_* 三段式流程列并存）
    confirmed_by = Column(Integer, ForeignKey("users.id"), nullable=True, comment="确认人")
    confirmer_name = Column(String(100), nullable=True, comment="确认人姓名")
    confirmed_at = Column(DateTime, nullable=True, comment="确认时间")
    # 转出库单回写关联
    outbound_order_id = Column(Integer, ForeignKey("outbound_orders.id"), nullable=True, comment="关联出库单ID")
    creator_name = Column(String(100), nullable=True, comment="创建人姓名")
    warehouse_confirmed_by = Column(Integer, ForeignKey("users.id"), nullable=True, comment="仓库确认人")
    warehouse_confirmer_name = Column(String(100), nullable=True, comment="仓库确认人姓名")
    warehouse_confirmed_at = Column(DateTime, nullable=True, comment="仓库确认时间")
    operations_filled_by = Column(Integer, ForeignKey("users.id"), nullable=True, comment="运营填写人")
    operations_filler_name = Column(String(100), nullable=True, comment="运营填写人姓名")
    operations_filled_at = Column(DateTime, nullable=True, comment="运营填写时间")
    completed_by = Column(Integer, ForeignKey("users.id"), nullable=True, comment="完成人")
    completed_name = Column(String(100), nullable=True, comment="完成人姓名")
    completed_at = Column(DateTime, nullable=True, comment="完成时间")


class ShipmentOrderItem(BaseModel):
    __tablename__ = "shipment_order_items"

    id = Column(Integer, primary_key=True, index=True, comment="明细ID")
    tenant_id = Column(Integer, ForeignKey("tenants.id"), nullable=False, index=True, comment="租户ID")
    shipment_order_id = Column(Integer, ForeignKey("shipment_orders.id"), nullable=False, index=True, comment="发货单ID")
    product_id = Column(Integer, ForeignKey("products.id"), nullable=False, index=True, comment="产品ID")
    product_code = Column(String(100), nullable=True, comment="产品编码")
    product_name = Column(String(200), nullable=True, comment="产品名称")
    stock_quantity = Column(Integer, nullable=False, default=0, comment="库存数")
    # SKU（发货明细展示用；存量库缺列由启动补丁补齐）
    sku = Column(String(100), nullable=True, comment="SKU")
    profit_margin = Column(DECIMAL(10, 2), nullable=True, comment="毛利率(%)")
    red_list = Column(String(50), nullable=True, comment="红单")
    sea_freight = Column(String(50), nullable=True, comment="海运")
    notes = Column(Text, nullable=True, comment="备注")


class OperationLog(BaseModel):
    __tablename__ = "operation_logs"

    id = Column(Integer, primary_key=True, index=True, comment="日志ID")
    tenant_id = Column(Integer, ForeignKey("tenants.id"), nullable=False, index=True, comment="租户ID")
    user_id = Column(Integer, ForeignKey("users.id"), nullable=True, comment="操作用户ID")
    username = Column(String(100), nullable=True, comment="操作用户名")
    module = Column(String(50), nullable=False, comment="操作模块")
    action = Column(String(50), nullable=False, comment="操作类型")
    target_type = Column(String(50), nullable=True, comment="目标类型")
    target_id = Column(Integer, nullable=True, comment="目标ID")
    target_name = Column(String(255), nullable=True, comment="目标名称")
    before_data = Column(JSON, nullable=True, comment="操作前数据")
    after_data = Column(JSON, nullable=True, comment="操作后数据")
    summary = Column(String(500), nullable=True, comment="操作摘要")
    ip_address = Column(String(50), nullable=True, comment="IP地址")


class WarehouseStatus(str, enum.Enum):
    ACTIVE = "active"
    INACTIVE = "inactive"


class Warehouse(BaseModel):
    __tablename__ = "warehouses"

    id = Column(Integer, primary_key=True, index=True, comment="仓库ID")
    tenant_id = Column(Integer, ForeignKey("tenants.id"), nullable=False, index=True, comment="租户ID")
    name = Column(String(100), nullable=False, comment="仓库名称")
    code = Column(String(50), nullable=False, comment="仓库编码")
    address = Column(String(300), nullable=True, comment="仓库地址")
    contact_person = Column(String(100), nullable=True, comment="联系人")
    contact_phone = Column(String(50), nullable=True, comment="联系电话")
    status = Column(Enum(WarehouseStatus, values_callable=lambda e: [m.value for m in e]), default=WarehouseStatus.ACTIVE, comment="状态")
    notes = Column(Text, nullable=True, comment="备注")


class ReplenishmentStatus(str, enum.Enum):
    PENDING = "pending"          # 待审批
    APPROVED = "approved"        # 已审批
    PURCHASED = "purchased"      # 已采购
    COMPLETED = "completed"      # 已完成
    CANCELLED = "cancelled"      # 已取消


class ReplenishmentOrder(BaseModel):
    """补货申请单"""
    __tablename__ = "replenishment_orders"

    id = Column(Integer, primary_key=True, index=True, comment="补货申请ID")
    tenant_id = Column(Integer, ForeignKey("tenants.id"), nullable=False, index=True, comment="租户ID")
    order_number = Column(String(50), nullable=False, comment="补货单号")
    store_group_id = Column(Integer, ForeignKey("store_groups.id"), nullable=True, index=True, comment="店铺分组ID")
    platform = Column(String(50), nullable=True, comment="所属平台(向后兼容)")
    status = Column(Enum(ReplenishmentStatus, values_callable=lambda e: [m.value for m in e]), default=ReplenishmentStatus.PENDING, comment="状态")
    notes = Column(Text, nullable=True, comment="备注")
    created_by = Column(Integer, ForeignKey("users.id"), nullable=True, comment="创建人(运营)")
    approved_by = Column(Integer, ForeignKey("users.id"), nullable=True, comment="审批人")
    approved_at = Column(DateTime, nullable=True, comment="审批时间")
    converted_by = Column(Integer, ForeignKey("users.id"), nullable=True, comment="转采购单人")
    converted_at = Column(DateTime, nullable=True, comment="转采购单时间")
    purchase_order_id = Column(Integer, ForeignKey("purchase_orders.id"), nullable=True, comment="生成的采购单ID")


class ReplenishmentItem(BaseModel):
    """补货申请明细"""
    __tablename__ = "replenishment_items"

    id = Column(Integer, primary_key=True, index=True, comment="明细ID")
    tenant_id = Column(Integer, ForeignKey("tenants.id"), nullable=False, index=True, comment="租户ID")
    replenishment_order_id = Column(Integer, ForeignKey("replenishment_orders.id"), nullable=False, index=True, comment="补货申请ID")
    product_id = Column(Integer, ForeignKey("products.id"), nullable=False, index=True, comment="产品ID")
    quantity = Column(Integer, nullable=False, default=0, comment="补货数量")
    notes = Column(String(500), nullable=True, comment="备注")
