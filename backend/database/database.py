from sqlalchemy import create_engine, text, event
from sqlalchemy.ext.declarative import declarative_base
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import QueuePool
from config import get_settings

settings = get_settings()

# 创建数据库引擎，确保使用utf8mb4
engine = create_engine(
    settings.DATABASE_URL,
    poolclass=QueuePool,
    pool_pre_ping=True,
    pool_size=10,
    max_overflow=20,
    pool_timeout=30,
    # 必须小于 MySQL wait_timeout（实测 300s）：否则池中连接已被服务端关闭，
    # 每次 checkout 都要 pre_ping 重连，网络抖动时会直接抛 2013/10060
    pool_recycle=280,  # ≈4.5 分钟
    echo=False
)

# 添加事件监听器，确保每次连接都设置正确的字符集
@event.listens_for(engine, "connect")
def connect(dbapi_connection, connection_record):
    cursor = dbapi_connection.cursor()
    cursor.execute("SET NAMES 'utf8mb4' COLLATE 'utf8mb4_unicode_ci'")
    # DDL 等待 metadata lock 的超时由 lock_wait_timeout 控制，MySQL 默认
    # 31536000s（约 1 年）。startup 里 init_db() 的 ALTER/CREATE 一旦撞上
    # 未提交事务就会永久挂起，整个服务起不来且 health 无响应。
    # 限制到 15s：超时由 init_db 的异常分支记录后继续启动，不阻断服务。
    cursor.execute("SET SESSION lock_wait_timeout = 15")
    cursor.close()

# 创建会话工厂
SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)

# 创建基类
Base = declarative_base()


def get_db():
    """获取数据库会话"""
    db = SessionLocal()
    try:
        # 确保每个会话的字符集设置正确
        db.execute(text("SET NAMES 'utf8mb4' COLLATE 'utf8mb4_unicode_ci'"))
        yield db
    finally:
        db.close()


def _column_exists(conn, table: str, column: str) -> bool:
    """列是否存在（走 information_schema，不靠 ALTER 抛异常判断）"""
    row = conn.execute(
        text(
            "SELECT COUNT(*) FROM information_schema.COLUMNS "
            "WHERE TABLE_SCHEMA = DATABASE() "
            "AND TABLE_NAME = :t AND COLUMN_NAME = :c"
        ),
        {"t": table, "c": column},
    ).scalar()
    return bool(row)


def _ensure_column_type(conn, table: str, column: str, expected_type: str, ddl: str) -> None:
    """列类型不符才 ALTER，启动路径不再重复发 DDL 去抢 metadata lock。

    已符合目标时立即 commit 结束只读事务，避免连接带着未提交事务进入
    Sleep 状态长期持有 MDL 读锁（历史启动僵死的成因之一）。
    """
    try:
        cur = conn.execute(
            text(
                "SELECT COLUMN_TYPE FROM information_schema.COLUMNS "
                "WHERE TABLE_SCHEMA = DATABASE() "
                "AND TABLE_NAME = :t AND COLUMN_NAME = :c"
            ),
            {"t": table, "c": column},
        ).scalar()
        if cur and cur.strip().lower() == expected_type.lower():
            conn.commit()
            return
        if cur:
            conn.execute(text(ddl))
            conn.commit()
            print(f"列类型已调整：{table}.{column} {cur} -> {expected_type}")
    except Exception as e:  # noqa: BLE001
        print(f"列类型检查/调整失败（{table}.{column}）: {e}")


def _ensure_columns(conn, specs) -> None:
    """幂等补列。specs = [(table, column, ddl_sql), ...]

    先判定再 ALTER，把「已存在跳过 / 新增成功 / 真失败」分成三种日志。
    原实现靠 try/except 兜「列已存在」，导致任何异常（例如列补丁里
    text 被函数内 import 遮蔽引发的 UnboundLocalError）都被打印成
    「添加字段失败（可能已存在）」，真实错误被掩盖。
    """
    for table, column, ddl in specs:
        if _column_exists(conn, table, column):
            print(f"字段已存在，跳过：{table}.{column}")
            continue
        try:
            conn.execute(text(ddl))
            print(f"字段已添加：{table}.{column}")
        except Exception as e:  # noqa: BLE001
            print(f"添加 {table}.{column} 字段失败: {e}")


def init_db():
    """初始化数据库"""
    try:
        # 导入所有模型（确保所有模型都被注册）
        from models import base
        from models import tenant
        from models import user
        from models import store
        from models import product
        from models import inventory
        from models import review
        from models import conversation
        from models import department
        from models import product_selection
        from models import product_selection_favorite
        from models import data_warning
        from models import product_aging_inventory
        
        from models import ad_campaign
        from models import ad_report
        from models import ad_daily
        from models import group_message
        from models import memo
        from models import task
        from models import forbidden_word

        # 导入所有模型类
        from models.tenant import Tenant
        from models.user import User
        from models.store import Store
        from models.product import Product
        from models.product_binding import ProductBinding
        from models.inventory import InventoryRecord, InventoryAlert, InventoryAction
        from models.review import Review, ReviewAnalysis, ReviewHandling
        from models.conversation import ConversationHistory
        from models.department import Department, UserDepartment
        from models.product_selection import ProductSelection
        from models.product_selection_favorite import ProductSelectionFavorite
        from models.data_warning import DataWarning
        from models.product_sales import ProductSales
        from models.product_aging_inventory import ProductAgingInventory
        from models.threshold_setting import ThresholdSetting
        from models.restock import InventorySnapshot, InboundShipmentDetail, ReplenishmentDecision
        from models.local_inventory import LocalInventory
        from models.overseas_inventory import OverseasInventory
        from models.inventory_management import PurchaseOrder, PurchaseOrderItem, InboundOrder, InboundOrderItem, OutboundOrder, OutboundOrderItem, InventoryBatch, OperationLog, StockTransferOrder, StockTransferOrderItem, Warehouse, ReplenishmentOrder, ReplenishmentItem, ShipmentOrder, ShipmentOrderItem
        from models.inventory_unallocated import InventoryUnallocatedItem
        from models.ad_campaign import AdCampaign, AdGroup, AdKeyword, AdTarget, AdProductAd, AdNegativeKeyword
        from models.ad_report import AdReportSnapshot, AdOptimizationRule, AdOptimizationLog
        from models.group_message import GroupMessage, GroupsFs, GroupUserPermission
        from models.memo import Memo
        from models.task import Task, TaskAssignee, TaskReply
        from models.color_translation import ColorTranslation
        from models.ai_studio import AIStudioProject, AIStudioTask, AIStudioAsset, AIStudioTaskAsset, AIStudioServerConfig
        from models.product_bound_image import ProductBoundImage
        from models.ad_daily import (
            AdCampaignDaily, AdKeywordDaily, AdSearchTermDaily,
            AdProductDaily, AdOptimizationSuggestion, AdExecutionLog
        )
        from models.ai_video_task import AIVideoTask
        from models.ai_image_task import AIImageTask
        from models.ai_image_layout import AIImageLayout
        from models.aplus_design import AplusDesign
        from models.video_binding_request import VideoBindingRequest
        from models.finance import FinanceRecord, FinanceCategory, FinanceTemplate, FinancePayeeTag, FinanceRecordAttachment
        from models.admin_robot_item import AdminRobotItem
        from models.notify_bot import NotifyBot, NotifyTemplate, NotifyNode, NotifySendLog, NotifyFeishuApp, NotifyFeishuContact, NotifyDmLog
        from models.performance import PerfScore, PerfMonthReport, PerfReportType, PerfAttendance
        from models.oa import OaAnnouncement, OaLeaveRequest, OaSupplyRecord, OaPhoneBinding, OaSmsCode, OaRecruitPosition, OaInterview, OaRecruitCandidate
        from models.low_star import LowStarListing, LowStarSnapshot
        from models.platform_sync_log import PlatformSyncLog
        from models.lingxing_listing_snapshot import (
            LingxingListingSnapshot, LingxingListingImportBatch,
        )
        from models.supplier_document import SupplierDocument

        # 创建所有表
        Base.metadata.create_all(bind=engine)

        # 演示租户低分产品统计演示数据（已有数据则跳过；真实租户不播种）
        try:
            from services.low_star_service import seed_demo_low_star
            _seed_db = SessionLocal()
            try:
                seed_demo_low_star(_seed_db)
            finally:
                _seed_db.close()
        except Exception as _seed_err:  # noqa: BLE001
            print(f"低分产品统计演示数据播种跳过: {_seed_err}")

        # 检查并添加缺失的字段（幂等：已存在则跳过，不再伪造「失败」日志）
        with engine.connect() as conn:
            # OA面试记录表新增候选人关联字段（2026-10-24 面试按人员生成）
            _ensure_columns(conn, [
                # 财务流水表：一级/二级分类关联列（迁移到 finance_categories 分类表）
                ("finance_records", "category_id",
                 "ALTER TABLE finance_records ADD COLUMN category_id INT NULL COMMENT '一级分类ID，关联 finance_categories.id'"),
                ("finance_records", "sub_category_id",
                 "ALTER TABLE finance_records ADD COLUMN sub_category_id INT NULL COMMENT '二级分类ID，关联 finance_categories.id'"),
                ("finance_records", "status",
                 "ALTER TABLE finance_records ADD COLUMN status VARCHAR(10) NULL COMMENT '状态：支出-待支付/已支付/部分支付/待审批；收入-待收款/已收款/部分收款'"),
                ("oa_interviews", "candidate_id",
                 "ALTER TABLE oa_interviews ADD COLUMN candidate_id INT NULL COMMENT '关联候选人ID（oa_recruit_candidates.id）'"),
                # 差评表：ASIN 当前总评分与评论数（RPA 抓取差评时一并写入）
                ("reviews", "asin_rating",
                 "ALTER TABLE reviews ADD COLUMN asin_rating FLOAT NULL COMMENT 'ASIN当前总评分（RPA抓取写入）'"),
                ("reviews", "asin_review_num",
                 "ALTER TABLE reviews ADD COLUMN asin_review_num INT NULL COMMENT 'ASIN评论数（RPA抓取写入）'"),
                ("reviews", "vine",
                 "ALTER TABLE reviews ADD COLUMN vine VARCHAR(20) NULL COMMENT 'Vine评论标识（1=是，空/0=否）'"),
            ])
            # OA入职表新增入职资料字段（2026-10-26）
            onboarding_columns = [
                ("id_card_url", "TEXT NULL COMMENT '身份证附件URL'"),
                ("medical_report_url", "TEXT NULL COMMENT '体检报告附件URL'"),
                ("diploma_url", "TEXT NULL COMMENT '毕业证附件URL'"),
                ("resignation_cert_url", "TEXT NULL COMMENT '上家公司离职证明附件URL'"),
                ("bank_card_no", "VARCHAR(50) NULL COMMENT '银行卡卡号'"),
                ("bank_name", "VARCHAR(100) NULL COMMENT '开户行'"),
                ("social_security", "VARCHAR(100) NULL COMMENT '社保'"),
                ("housing_fund", "VARCHAR(100) NULL COMMENT '公积金'"),
                ("contract_url", "TEXT NULL COMMENT '签署合同附件URL'"),
                ("contract_status", "VARCHAR(20) NULL DEFAULT '未签署' COMMENT '合同签署状态'"),
                ("hire_date", "DATE NULL COMMENT '入职时间'"),
                ("address", "VARCHAR(255) NULL COMMENT '住址'"),
                ("phone", "VARCHAR(30) NULL COMMENT '电话'"),
            ]
            for col_name, col_def in onboarding_columns:
                try:
                    conn.execute(text(f"ALTER TABLE oa_onboardings ADD COLUMN {col_name} {col_def}"))
                except Exception as e:
                    print(f"添加 oa_onboardings.{col_name} 字段失败（可能已存在）: {e}")
            # 平台商品「是否已上传平台」列新增前记录状态：仅首次新增时把存量数据全部设为「是」
            _pp_uploaded_col_existed = _column_exists(conn, "platform_products", "is_uploaded_to_platform")
            _ensure_columns(conn, [
                # 产品管理：类目字段（与分类 category 独立的业务类目）
                ("products", "product_category",
                 "ALTER TABLE products ADD COLUMN product_category VARCHAR(255) NULL "
                 "COMMENT '产品类目（与分类 category 不同）'"),
                # 产品管理：父体编码（合并做变体时校验同父体）
                ("products", "parent_code",
                 "ALTER TABLE products ADD COLUMN parent_code VARCHAR(100) NULL "
                 "COMMENT '父体编码'"),
                # 产品管理：父标题
                ("products", "parent_title",
                 "ALTER TABLE products ADD COLUMN parent_title VARCHAR(500) NULL "
                 "COMMENT '父标题'"),
                # 产品管理：基本信息颜色字段（开发机器人新品颜色同步写入）
                ("products", "color",
                 "ALTER TABLE products ADD COLUMN color VARCHAR(100) NULL "
                 "COMMENT '颜色（变体颜色）' AFTER parent_title"),
                # 平台商品：是否已上传平台（新增默认否，存量数据首次建列时统一回填为是）
                ("platform_products", "is_uploaded_to_platform",
                 "ALTER TABLE platform_products ADD COLUMN is_uploaded_to_platform TINYINT(1) NOT NULL DEFAULT 0 "
                 "COMMENT '是否已上传平台（1=是 0=否）'"),
                # 平台商品：是否已合并变体（合并做变体 RPA 完成后回写为是）
                ("platform_products", "is_merged_variant",
                 "ALTER TABLE platform_products ADD COLUMN is_merged_variant TINYINT(1) NOT NULL DEFAULT 0 "
                 "COMMENT '是否已合并变体（1=是 0=否，合并做变体RPA完成后置1）'"),
                # 平台商品：亮点（领星 title_differentiation）
                ("platform_products", "highlight",
                 "ALTER TABLE platform_products ADD COLUMN highlight TEXT NULL "
                 "COMMENT '亮点（领星 title_differentiation）'"),
                # 底表管理：产品级备注（2026-12-10 底表页可编辑备注栏）
                ("products", "base_table_remark",
                 "ALTER TABLE products ADD COLUMN base_table_remark VARCHAR(500) NULL COMMENT '底表备注（底表管理页维护）'"),
                # 入库管理：明细级附件（拍照/附件，JSON数组 [{url,name}]）
                ("inbound_order_items", "attachments",
                 "ALTER TABLE inbound_order_items ADD COLUMN attachments JSON NULL COMMENT '入库明细附件（拍照等，JSON数组）'"),
                # OA请假表附件列（事假通知部门主管截图、主管代请凭证）
                ("oa_leave_requests", "attachments",
                 "ALTER TABLE oa_leave_requests ADD COLUMN attachments JSON NULL COMMENT '附件（事假通知部门主管截图等）'"),
                ("product_sales", "deleted_at",
                 "ALTER TABLE product_sales ADD COLUMN deleted_at DATETIME NULL"),
                # 页面优化机器人：待评分状态（0=正常 1=已提交待评分队列）
                ("product_page_info", "pending_rating",
                 "ALTER TABLE product_page_info ADD COLUMN pending_rating INT NULL DEFAULT 0 "
                 "COMMENT '待评分状态 0=正常 1=待评分'"),
                # 差评分析表新增部门板块分类字段
                ("review_analyses", "department",
                 "ALTER TABLE review_analyses ADD COLUMN department VARCHAR(20) NULL "
                 "COMMENT '问题板块:operations/purchasing/warehouse/design'"),
                # 差评分析表新增多板块字段（逗号分隔，一条差评可属多个板块）
                ("review_analyses", "departments",
                 "ALTER TABLE review_analyses ADD COLUMN departments VARCHAR(100) NULL "
                 "COMMENT '问题板块多选，逗号分隔:operations/purchasing/warehouse/design'"),
                # A+ 版式素材：列表用缩略图（原图 1~2MB，240 张直接进列表会把首屏拖死）
                ("ai_image_layouts", "thumb_url",
                 "ALTER TABLE ai_image_layouts ADD COLUMN thumb_url VARCHAR(1000) NULL "
                 "COMMENT '列表缩略图地址（TOS，<=480px，仅展示）'"),
                # 绑定申请：一次提交多张图片（媒体任务中心 A+ 多版式生成）
                ("video_binding_requests", "media_urls",
                 "ALTER TABLE video_binding_requests ADD COLUMN media_urls TEXT NULL "
                 "COMMENT '附加媒体地址（JSON 数组，图片多版式批量绑定）'"),
                # 库存快照海外仓字段（飞书多维表同步写入主行）
                ("inventory_snapshots", "overseas_inventory",
                 "ALTER TABLE inventory_snapshots ADD COLUMN overseas_inventory FLOAT NULL DEFAULT 0 "
                 "COMMENT '海外仓可售库存'"),
                ("inventory_snapshots", "overseas_max_age",
                 "ALTER TABLE inventory_snapshots ADD COLUMN overseas_max_age FLOAT NULL "
                 "COMMENT '海外仓最大库龄（天）'"),
                # 生图任务提示词变体（A+ 板块化构造器，真实素材合成入口专用）
                ("ai_image_tasks", "prompt_variant",
                 "ALTER TABLE ai_image_tasks ADD COLUMN prompt_variant VARCHAR(30) NULL "
                 "COMMENT '提示词变体：aplus_structured=板块化构造器'"),
                # gpt_direct 变体引用的 A+ 设计方案
                ("ai_image_tasks", "concept_id",
                 "ALTER TABLE ai_image_tasks ADD COLUMN concept_id VARCHAR(32) NULL "
                 "COMMENT '引用的 A+ 设计方案 concept_id'"),
                # A+ 设计方案后台任务化（切页恢复）
                ("aplus_designs", "design_request_id",
                 "ALTER TABLE aplus_designs ADD COLUMN design_request_id VARCHAR(32) NULL "
                 "COMMENT '设计请求ID（后台任务轮询与切页恢复用）'"),
                ("aplus_designs", "error_message",
                 "ALTER TABLE aplus_designs ADD COLUMN error_message VARCHAR(500) NULL "
                 "COMMENT '设计失败原因'"),
                ("aplus_designs", "meta_json",
                 "ALTER TABLE aplus_designs ADD COLUMN meta_json TEXT NULL "
                 "COMMENT '设计元信息 JSON'"),
                # 发货单表补齐 shipments 路由使用的确认流程/转出库关联列（存量库缺列导致 1054）
                ("shipment_orders", "confirmed_by",
                 "ALTER TABLE shipment_orders ADD COLUMN confirmed_by INT NULL COMMENT '确认人'"),
                ("shipment_orders", "confirmer_name",
                 "ALTER TABLE shipment_orders ADD COLUMN confirmer_name VARCHAR(100) NULL COMMENT '确认人姓名'"),
                ("shipment_orders", "confirmed_at",
                 "ALTER TABLE shipment_orders ADD COLUMN confirmed_at DATETIME NULL COMMENT '确认时间'"),
                ("shipment_orders", "outbound_order_id",
                 "ALTER TABLE shipment_orders ADD COLUMN outbound_order_id INT NULL COMMENT '关联出库单ID'"),
                # 采购明细表补齐 purchase 路由使用的列（存量库缺列导致 1054）
                ("purchase_order_items", "supplier",
                 "ALTER TABLE purchase_order_items ADD COLUMN supplier VARCHAR(100) NULL COMMENT '供应商名称'"),
                # 供应商：关联供应商自助登录账号（新增供应商时自动创建，账号=联系电话）
                ("suppliers", "user_id",
                 "ALTER TABLE suppliers ADD COLUMN user_id INT NULL COMMENT '关联登录账号 users.id（供应商自助账号）'"),
                ("purchase_order_items", "parent_product_id",
                 "ALTER TABLE purchase_order_items ADD COLUMN parent_product_id INT NULL COMMENT '关联成品ID（配件行）'"),
                ("purchase_order_items", "store_group_id",
                 "ALTER TABLE purchase_order_items ADD COLUMN store_group_id INT NULL COMMENT '店铺分组ID（明细级）'"),
                ("stores", "ozon_client_id",
                 "ALTER TABLE stores ADD COLUMN ozon_client_id VARCHAR(64) NULL COMMENT 'Ozon Seller API Client-Id'"),
                ("stores", "ozon_api_key",
                 "ALTER TABLE stores ADD COLUMN ozon_api_key VARCHAR(255) NULL COMMENT 'Ozon Seller API Api-Key（不回传前端）'"),
                ("stores", "ziniao_start_name",
                 "ALTER TABLE stores ADD COLUMN ziniao_start_name VARCHAR(100) NULL COMMENT '紫鸟启动名（飞书上传表店铺列优先使用）'"),
                ("product_selections", "store_group_ids",
                 "ALTER TABLE product_selections ADD COLUMN store_group_ids TEXT NULL COMMENT '申请店铺分组ID列表(JSON数组)'"),
                # 申请店铺分组改为表格（店铺分组/数量两列），逐行记录各分组申请数量
                ("product_selections", "store_group_quantities",
                 "ALTER TABLE product_selections ADD COLUMN store_group_quantities TEXT NULL "
                 "COMMENT '申请店铺分组与数量明细(JSON数组[{store_group_id,quantity}])'"),
                ("inbound_order_items", "shelf_number",
                 "ALTER TABLE inbound_order_items ADD COLUMN shelf_number VARCHAR(50) NULL COMMENT '货架号'"),
                ("inbound_order_items", "purchase_order_item_id",
                 "ALTER TABLE inbound_order_items ADD COLUMN purchase_order_item_id INT NULL COMMENT '关联采购明细ID'"),
                ("shipment_order_items", "sku",
                 "ALTER TABLE shipment_order_items ADD COLUMN sku VARCHAR(100) NULL COMMENT 'SKU'"),
                # 图片工作台分页改造（2026-12-10）：筛选列 + 策划摘要列。
                # 迁移脚本 scripts/migrate_ai_studio_paging.py 负责回填与索引，
                # 这里只做启动兜底，避免忘记跑脚本时 ORM 因缺列直接 1054。
                ("ai_studio_tasks", "is_favorite",
                 "ALTER TABLE ai_studio_tasks ADD COLUMN is_favorite TINYINT(1) NOT NULL DEFAULT 0 "
                 "COMMENT '是否收藏（payload.isFavorite 物化）'"),
                ("ai_studio_tasks", "aspect",
                 "ALTER TABLE ai_studio_tasks ADD COLUMN aspect VARCHAR(16) NULL "
                 "COMMENT '画幅：square/landscape/portrait（params.size 派生）'"),
                ("ai_studio_tasks", "product_title",
                 "ALTER TABLE ai_studio_tasks ADD COLUMN product_title VARCHAR(255) NULL "
                 "COMMENT '商品标题（category.productTitle 物化列）'"),
                ("ai_studio_tasks", "product_name",
                 "ALTER TABLE ai_studio_tasks ADD COLUMN product_name VARCHAR(255) NULL "
                 "COMMENT '产品名称（category.productName 物化列，旧数据回退 product_title）'"),
                ("ai_studio_projects", "summary_json",
                 "ALTER TABLE ai_studio_projects ADD COLUMN summary_json TEXT NULL "
                 "COMMENT '列表摘要 JSON（不含 prompt/base64）'"),
                # 新版图片生产审批系统（媒体任务中心图片业务线，2026-12-11）：
                # Image Studio 任务与 ERP 图片提报单的关联列（独立使用工作台时为空）。
                ("ai_studio_tasks", "media_request_id",
                 "ALTER TABLE ai_studio_tasks ADD COLUMN media_request_id INT NULL "
                 "COMMENT '关联媒体提报单ID media_requests.id（独立使用工作台时为空）'"),
                # 出库单扩展字段（2026-12-09）：物流/重量（审批必填）+ 备货照片/位置 + RPA发票/箱唛附件
                ("outbound_orders", "logistics_company",
                 "ALTER TABLE outbound_orders ADD COLUMN logistics_company VARCHAR(100) NULL COMMENT '物流公司'"),
                ("outbound_orders", "shipping_channel",
                 "ALTER TABLE outbound_orders ADD COLUMN shipping_channel VARCHAR(100) NULL COMMENT '发货渠道'"),
                ("outbound_orders", "weight_kg",
                 "ALTER TABLE outbound_orders ADD COLUMN weight_kg DECIMAL(12,3) NULL COMMENT '重量（公斤）'"),
                ("outbound_orders", "box_count",
                 "ALTER TABLE outbound_orders ADD COLUMN box_count INT NULL COMMENT '箱数'"),
                ("outbound_orders", "goods_location",
                 "ALTER TABLE outbound_orders ADD COLUMN goods_location VARCHAR(200) NULL COMMENT '备货位置（仓库哪个位置）'"),
                ("outbound_orders", "goods_images",
                 "ALTER TABLE outbound_orders ADD COLUMN goods_images TEXT NULL COMMENT '备货照片URL列表（JSON数组）'"),
                ("outbound_orders", "invoice_urls",
                 "ALTER TABLE outbound_orders ADD COLUMN invoice_urls TEXT NULL COMMENT '发票附件URL列表（JSON数组，可多张）'"),
                ("outbound_orders", "invoice_names",
                 "ALTER TABLE outbound_orders ADD COLUMN invoice_names TEXT NULL COMMENT '发票文件名列表（JSON数组）'"),
                ("outbound_orders", "invoice_status",
                 "ALTER TABLE outbound_orders ADD COLUMN invoice_status VARCHAR(20) NULL COMMENT '发票RPA状态：待RPA/已完成/触发失败'"),
                ("outbound_orders", "invoice_uploaded_at",
                 "ALTER TABLE outbound_orders ADD COLUMN invoice_uploaded_at DATETIME NULL COMMENT '发票上传时间'"),
                ("outbound_orders", "box_label_urls",
                 "ALTER TABLE outbound_orders ADD COLUMN box_label_urls TEXT NULL COMMENT '箱唛附件URL列表（JSON数组）'"),
                ("outbound_orders", "box_label_status",
                 "ALTER TABLE outbound_orders ADD COLUMN box_label_status VARCHAR(20) NULL COMMENT '箱唛RPA状态：待RPA/已完成/触发失败'"),
                ("outbound_orders", "rpa_triggered_at",
                 "ALTER TABLE outbound_orders ADD COLUMN rpa_triggered_at DATETIME NULL COMMENT 'RPA任务写入飞书时间'"),
                # 开发机器人仓库上传：新增尺寸图、平铺图（六面图必传6张）
                ("ad_product_info", "size_image",
                 "ALTER TABLE ad_product_info ADD COLUMN size_image TEXT NULL COMMENT '尺寸图（仓库上传，URL文本）'"),
                ("ad_product_info", "flat_image",
                 "ALTER TABLE ad_product_info ADD COLUMN flat_image TEXT NULL COMMENT '平铺图（仓库上传，URL文本）'"),
                # 开发机器人售价（选品价格回传，含价格符号如 $14.99）
                ("ad_product_info", "selling_price",
                 "ALTER TABLE ad_product_info ADD COLUMN selling_price VARCHAR(50) NULL COMMENT '售价（含价格符号，如 $14.99）'"),
                # 飞书双向同步：飞书真实 record_id 关联列（不改业务 record_id）
                ("ad_product_info", "feishu_record_id",
                 "ALTER TABLE ad_product_info ADD COLUMN feishu_record_id VARCHAR(255) NULL COMMENT '飞书多维表记录ID（双向同步关联键）'"),
                # 开发机器人添加新品：变体颜色（同卡重复颜色自动加序号 红色1/红色2）
                ("ad_product_info", "color",
                 "ALTER TABLE ad_product_info ADD COLUMN color VARCHAR(100) NULL "
                 "COMMENT '颜色（变体颜色；同卡重复自动加序号如红色1）' AFTER urgency"),
                # 花名册：紫鸟终端码、经常登录的紫鸟账号（来自紫鸟多维表）
                ("oa_employee_profiles", "ziniao_terminal_code",
                 "ALTER TABLE oa_employee_profiles ADD COLUMN ziniao_terminal_code VARCHAR(255) NULL COMMENT '紫鸟终端码'"),
                ("oa_employee_profiles", "ziniao_accounts",
                 "ALTER TABLE oa_employee_profiles ADD COLUMN ziniao_accounts TEXT NULL COMMENT '经常登录的紫鸟账号'"),
                # 花名册：飞书 Open ID（来自紫鸟终端/账号花名册多维表「填写人」）
                ("oa_employee_profiles", "feishu_open_id",
                 "ALTER TABLE oa_employee_profiles ADD COLUMN feishu_open_id VARCHAR(64) NULL COMMENT '飞书Open ID（紫鸟花名册多维表填写人同步）'"),
                # 开发新品自动媒体提报资格：仅开发机器人/选品审批自动新建的成品置1，老品默认0
                ("products", "auto_media_enabled",
                 "ALTER TABLE products ADD COLUMN auto_media_enabled TINYINT(1) NOT NULL DEFAULT 0 "
                 "COMMENT '是否参与开发新品自动媒体提报（1=是，仅新品自动创建时置1）'"),
            ])
            conn.commit()
            # 首次新增「是否已上传平台」列：存量平台数据全部设为「是」
            if not _pp_uploaded_col_existed:
                try:
                    conn.execute(text("UPDATE platform_products SET is_uploaded_to_platform = 1"))
                    conn.commit()
                    print("平台商品「是否已上传平台」存量数据已全部设为是")
                except Exception as e:  # noqa: BLE001
                    conn.rollback()
                    print(f"平台商品「是否已上传平台」存量回填失败（不影响启动）: {e}")

        # 发票附件单URL → JSON数组迁移（2026-12-10）：invoice_url/invoice_name 数据并入 invoice_urls/invoice_names 后删除旧列
        with engine.connect() as conn:
            old_cols = [r[0] for r in conn.execute(text(
                "SELECT COLUMN_NAME FROM information_schema.COLUMNS "
                "WHERE TABLE_SCHEMA=DATABASE() AND TABLE_NAME='outbound_orders' "
                "AND COLUMN_NAME IN ('invoice_url','invoice_name')"
            )).fetchall()]
            if old_cols:
                try:
                    # 有旧数据且新列为空的行：迁移为单元素数组
                    conn.execute(text("""
                        UPDATE outbound_orders
                        SET invoice_urls = JSON_ARRAY(invoice_url), invoice_names = JSON_ARRAY(invoice_name)
                        WHERE invoice_url IS NOT NULL AND invoice_url != '' AND invoice_urls IS NULL
                    """))
                    for col in old_cols:
                        conn.execute(text(f"ALTER TABLE outbound_orders DROP COLUMN {col}"))
                    conn.commit()
                    print("出库单发票字段已迁移为多附件数组并删除旧列")
                except Exception as mig_err:
                    conn.rollback()
                    print(f"发票字段迁移警告（不影响启动）: {mig_err}")

        print("数据库表结构创建成功")

        # 通知机器人表新增 QQ 官方机器人字段
        with engine.connect() as conn:
            try:
                conn.execute(text("ALTER TABLE notify_bots ADD COLUMN app_id VARCHAR(64) NULL COMMENT 'QQ官方机器人AppID'"))
            except Exception:
                pass  # 列已存在则忽略
            try:
                conn.execute(text("ALTER TABLE notify_bots ADD COLUMN extra JSON NULL COMMENT '扩展信息(QQ官方机器人msg缓存等)'"))
            except Exception:
                pass
            conn.commit()

        # 通知模板新增各群独立内容字段
        with engine.connect() as conn:
            try:
                conn.execute(text("ALTER TABLE notify_templates ADD COLUMN overrides JSON NULL COMMENT '各群独立内容 {bot_id:{enabled,content}}'"))
                conn.commit()
            except Exception:
                pass

        # 休假通知日期节点：大小周自动生成 + 发送日/确认流程字段（2026-12）
        with engine.connect() as conn:
            for ddl in [
                "ALTER TABLE notify_nodes ADD COLUMN source VARCHAR(10) NULL COMMENT '来源：manual 手动 / auto 大小周自动生成'",
                "ALTER TABLE notify_nodes ADD COLUMN week_type VARCHAR(10) NULL COMMENT '大小周类型：single 单休（周日）/ double 双休（周六日）'",
                "ALTER TABLE notify_nodes ADD COLUMN send_time VARCHAR(5) NULL DEFAULT '18:00' COMMENT '发送时间点 HH:MM'",
                "ALTER TABLE notify_nodes ADD COLUMN send_day VARCHAR(10) NULL COMMENT '实际发送日期（空则默认开始日期前一天）'",
                "ALTER TABLE notify_nodes ADD COLUMN need_confirm TINYINT NULL DEFAULT 0 COMMENT '时段被修改后需管理员确认才发送'",
                "ALTER TABLE notify_nodes ADD COLUMN confirmed TINYINT NULL DEFAULT 0 COMMENT '管理员已确认'",
            ]:
                try:
                    conn.execute(text(ddl))
                except Exception:
                    pass  # 列已存在则忽略
            # 结构性防重复：先清理历史重复（同租户同名同开始日期保留 id 最小），再加唯一索引
            try:
                conn.execute(text(
                    "DELETE n1 FROM notify_nodes n1 JOIN notify_nodes n2 "
                    "ON n1.tenant_id = n2.tenant_id AND n1.name = n2.name AND n1.start_date = n2.start_date "
                    "AND n1.id > n2.id"
                ))
                conn.execute(text(
                    "ALTER TABLE notify_nodes ADD UNIQUE KEY uk_notify_node (tenant_id, name, start_date)"
                ))
            except Exception:
                pass  # 索引已存在则忽略
            conn.commit()

        # 汇报表新增飞书汇报风格字段
        with engine.connect() as conn:
            for ddl in [
                "ALTER TABLE perf_month_reports ADD COLUMN rtype VARCHAR(10) NULL DEFAULT '月报' COMMENT '类型：日报/周报/月报'",
                "ALTER TABLE perf_month_reports ADD COLUMN title VARCHAR(200) NULL COMMENT '汇报标题'",
                "ALTER TABLE perf_month_reports ADD COLUMN sections JSON NULL COMMENT '结构化章节'",
                "ALTER TABLE perf_month_reports ADD COLUMN status VARCHAR(10) NULL DEFAULT '已提交' COMMENT '状态：草稿/已提交'",
                "ALTER TABLE perf_report_types ADD COLUMN sections JSON NULL COMMENT '填写章节模板'",
                "ALTER TABLE perf_report_types ADD COLUMN allow_attachment TINYINT NULL DEFAULT 0 COMMENT '是否启用附件栏'",
                "ALTER TABLE perf_report_types ADD COLUMN rich_text TINYINT NULL DEFAULT 0 COMMENT '章节使用富文本编辑'",
                "ALTER TABLE perf_report_types ADD COLUMN due_day INT NULL COMMENT '每月提交截止日'",
                "ALTER TABLE perf_month_reports ADD COLUMN attachments JSON NULL COMMENT '附件列表'",
                "ALTER TABLE perf_month_reports ADD COLUMN comments JSON NULL COMMENT '评论列表'",
            ]:
                try:
                    conn.execute(text(ddl))
                except Exception:
                    pass
            conn.commit()

        # 权限种子自查：原「AI生图」权限（ai_image:use）已于 2026-12-09 退役，
        # 页面由「图片工作台」替代（image_workbench:use / image_workbench:delete）。
        # 这里不再检查 ai_image:use——它已被 soft delete，缺失是预期状态。
        # 只读检查工作台权限，不自动授权，避免动到既有权限矩阵。
        try:
            with engine.connect() as conn:
                _has_wb_perm = conn.execute(text(
                    "SELECT COUNT(*) FROM permissions WHERE code = 'image_workbench:use' AND deleted_at IS NULL"
                )).scalar()
            if not _has_wb_perm:
                print("⚠ 未找到权限 image_workbench:use，图片工作台会返回 403；"
                      "请在目标库执行 backend/migrations/add_image_workbench_permission.py")
        except Exception as _perm_err:
            print(f"权限种子自查跳过（权限表可能尚未创建）: {_perm_err}")
        
        # 手动创建 scheduler_locks 和 product_selections 表
        # 注意：text 已在模块顶部导入；函数内再 import 会使 text 变成本地变量，
        # 导致上方列补丁在执行时抛 UnboundLocalError 而静默失效
        with engine.connect() as conn:
            # 视频生成任务表新增视频类型字段（口播带货/产品展示，如果不存在）
            try:
                conn.execute(text("ALTER TABLE ai_video_tasks ADD COLUMN video_type VARCHAR(20) NULL COMMENT '视频类型：口播带货/产品展示' AFTER status"))
                conn.commit()
            except Exception:
                pass  # 列已存在则忽略
            # 视频生成任务表新增口播语言字段（如果不存在）
            try:
                conn.execute(text("ALTER TABLE ai_video_tasks ADD COLUMN voiceover_language VARCHAR(30) NULL COMMENT '口播语言' AFTER market"))
                conn.commit()
            except Exception:
                pass  # 列已存在则忽略
            # 视频生成任务表新增租户字段（历史按租户隔离），并回填存量数据
            try:
                conn.execute(text("ALTER TABLE ai_video_tasks ADD COLUMN tenant_id INT NOT NULL DEFAULT 0 COMMENT '租户ID' AFTER id"))
                conn.commit()
            except Exception:
                pass  # 列已存在则忽略
            # 视频生成任务表新增生成者字段，并按提交用户回填
            try:
                conn.execute(text("ALTER TABLE ai_video_tasks ADD COLUMN creator_name VARCHAR(100) NULL COMMENT '生成者姓名' AFTER user_id"))
                conn.commit()
            except Exception:
                pass  # 列已存在则忽略
            try:
                conn.execute(text(
                    "UPDATE ai_video_tasks t JOIN users u ON t.user_id = u.id "
                    "SET t.creator_name = u.username WHERE t.creator_name IS NULL OR t.creator_name = ''"
                ))
                conn.commit()
            except Exception:
                pass  # 回填失败不影响启动
            try:
                conn.execute(text(
                    "UPDATE ai_video_tasks t JOIN users u ON t.user_id = u.id "
                    "SET t.tenant_id = u.tenant_id WHERE t.tenant_id = 0"
                ))
                conn.commit()
            except Exception:
                pass  # 回填失败不影响启动
            # 视频生成任务表新增二次优化后的 H3 结构化提示词字段
            try:
                conn.execute(text("ALTER TABLE ai_video_tasks ADD COLUMN h3_prompt TEXT NULL COMMENT '优化后的 H3 结构化提示词' AFTER prompt"))
                conn.commit()
            except Exception:
                pass  # 列已存在则忽略
            # 视频生成任务表新增开始生成时间（首次进入「生成中」时记录，耗时=完成时间-开始时间，不含排队）
            try:
                conn.execute(text("ALTER TABLE ai_video_tasks ADD COLUMN started_at DATETIME NULL COMMENT '开始生成时间' AFTER h3_prompt_id"))
                conn.commit()
            except Exception:
                pass  # 列已存在则忽略
            # 视频生成任务表新增产品编码/品名（从产品管理选图提交时记录，用于历史搜索与展示）
            try:
                conn.execute(text("ALTER TABLE ai_video_tasks ADD COLUMN product_code VARCHAR(50) NULL COMMENT '产品编码' AFTER title"))
                conn.execute(text("ALTER TABLE ai_video_tasks ADD COLUMN product_name VARCHAR(200) NULL COMMENT '产品品名' AFTER product_code"))
                conn.commit()
            except Exception:
                pass  # 列已存在则忽略
            # 产品表新增多视频字段（JSON 数组，最多 6 个）
            try:
                conn.execute(text("ALTER TABLE products ADD COLUMN videos TEXT NULL COMMENT '产品视频列表（JSON 数组，最多6个）' AFTER video_url"))
                conn.commit()
            except Exception:
                pass  # 列已存在则忽略
            # 产品表新增 A+ 图片字段（JSON 数组，产品详情页展示/编辑）
            try:
                conn.execute(text("ALTER TABLE products ADD COLUMN aplus_images TEXT NULL COMMENT 'A+ 图片列表（JSON 数组）' AFTER videos"))
                conn.commit()
            except Exception:
                pass  # 列已存在则忽略
            # 视频超分任务表（Topaz 星光 2.6）
            conn.execute(text("""
                CREATE TABLE IF NOT EXISTS video_upscale_tasks (
                    id INT AUTO_INCREMENT PRIMARY KEY,
                    tenant_id INT NOT NULL,
                    user_id INT NULL,
                    creator_name VARCHAR(100) NULL,
                    title VARCHAR(200) NULL,
                    remark VARCHAR(500) NULL,
                    source_video_url VARCHAR(1000) NOT NULL,
                    source_width INT NULL,
                    source_height INT NULL,
                    scale FLOAT NULL,
                    status VARCHAR(20) DEFAULT '待审批',
                    error_message TEXT NULL,
                    video_url VARCHAR(1000) NULL,
                    comfy_prompt_id VARCHAR(64) NULL,
                    started_at DATETIME NULL,
                    finished_at DATETIME NULL,
                    approval_status VARCHAR(20) DEFAULT 'pending',
                    reject_reason VARCHAR(500) NULL,
                    reviewer_id INT NULL,
                    reviewer_name VARCHAR(100) NULL,
                    reviewed_at DATETIME NULL,
                    created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
                    updated_at DATETIME DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
                    deleted_at DATETIME NULL,
                    INDEX idx_upscale_tenant (tenant_id),
                    INDEX idx_upscale_status (status),
                    INDEX idx_upscale_approval (approval_status)
                ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
            """))
            conn.commit()
            # 已存在的 video_upscale_tasks 表补审批字段（变高清改为「提交申请 → 审批通过才执行」）
            # 注意：approval_status 先以 NULL 默认值新增，历史记录回填为 approved 后再改默认值 pending，
            # 否则 ALTER 会把历史任务全部填成 pending（显示成一堆待审批）。
            _upscale_extra_columns = [
                ("approval_status", "ALTER TABLE video_upscale_tasks ADD COLUMN approval_status VARCHAR(20) NULL COMMENT '审批状态：pending/approved/rejected' AFTER finished_at"),
                ("reject_reason", "ALTER TABLE video_upscale_tasks ADD COLUMN reject_reason VARCHAR(500) NULL COMMENT '驳回原因' AFTER approval_status"),
                ("reviewer_id", "ALTER TABLE video_upscale_tasks ADD COLUMN reviewer_id INT NULL COMMENT '审批人ID' AFTER reject_reason"),
                ("reviewer_name", "ALTER TABLE video_upscale_tasks ADD COLUMN reviewer_name VARCHAR(100) NULL COMMENT '审批人姓名' AFTER reviewer_id"),
                ("reviewed_at", "ALTER TABLE video_upscale_tasks ADD COLUMN reviewed_at DATETIME NULL COMMENT '审批时间' AFTER reviewer_name"),
                ("remark", "ALTER TABLE video_upscale_tasks ADD COLUMN remark VARCHAR(500) NULL COMMENT '申请备注（如满足月销量门槛的 SKU 等）' AFTER title"),
            ]
            for _col, _sql in _upscale_extra_columns:
                try:
                    conn.execute(text(_sql))
                    conn.commit()
                except Exception:
                    pass  # 列已存在则忽略
            # 历史超分任务（审批功能上线前提交的）统一视为「已通过」，避免列表里全部显示待审批
            try:
                conn.execute(text(
                    "UPDATE video_upscale_tasks SET approval_status = 'approved' "
                    "WHERE approval_status IS NULL"
                ))
                conn.commit()
            except Exception:
                pass  # 回填失败不影响启动
            # 回填完成后把新记录默认值改为 pending（ORM 层也会显式写入，这里是双保险）
            try:
                conn.execute(text(
                    "ALTER TABLE video_upscale_tasks ALTER COLUMN approval_status SET DEFAULT 'pending'"
                ))
                conn.commit()
            except Exception:
                pass  # 老版本 MySQL / 权限不足时忽略
            # 媒体创作中心：需求单据表（运营提报 → 主管审核 → 美工生成 → 内容审核 → 运营确认 → 待上传 → 已上传）
            conn.execute(text("""
                CREATE TABLE IF NOT EXISTS media_requests (
                    id INT AUTO_INCREMENT PRIMARY KEY,
                    tenant_id INT NOT NULL COMMENT '租户ID',
                    no INT NOT NULL COMMENT '主单号（审核通过拆单时子单沿用）',
                    seq VARCHAR(20) NOT NULL COMMENT '单据关联号：1 / 1-1 / 1-2',
                    parent_id INT NULL COMMENT '子单的父单ID',
                    product_id INT NULL COMMENT '产品ID（未绑定产品为空）',
                    product_code VARCHAR(100) NULL COMMENT '产品编码',
                    product_name VARCHAR(300) NULL COMMENT '产品名称',
                    product_image VARCHAR(1000) NULL COMMENT '产品主图',
                    platform VARCHAR(20) NULL COMMENT '主平台：amazon/ozon',
                    platform_items TEXT NULL COMMENT '目标平台 SKU 条目（JSON 数组）',
                    demand_types TEXT NULL COMMENT '需求类型（JSON 数组）',
                    demand_type VARCHAR(40) NULL COMMENT '拆单后的单个需求类型',
                    description TEXT NULL COMMENT '需求描述',
                    prompt TEXT NULL COMMENT '视频提示词',
                    plan TEXT NULL COMMENT 'AI生成的视频方案（JSON）',
                    ref_images TEXT NULL COMMENT '参考图地址（JSON 数组，1~9 张）',
                    ratio VARCHAR(10) DEFAULT '9:16' COMMENT '视频比例',
                    resolution VARCHAR(10) DEFAULT '0.5' COMMENT '分辨率档位',
                    duration INT DEFAULT 15 COMMENT '视频时长（5/10/15）',
                    video_type VARCHAR(20) DEFAULT '口播带货' COMMENT '视频类型：口播带货/产品展示',
                    stage VARCHAR(20) NOT NULL DEFAULT '待提交' COMMENT '流转阶段',
                    gen_status VARCHAR(20) NULL COMMENT '生成状态：生成中/失败',
                    gen_task_id INT NULL COMMENT 'AI视频任务ID',
                    gen_kind VARCHAR(10) NULL COMMENT '生成任务类型：video=AI视频/image=AI生图',
                    gen_options TEXT NULL COMMENT '生图参数（JSON：A+版式/张数/无文字模式）',
                    gen_user_id INT NULL COMMENT '触发生成的用户ID（生图排队时用于并发判断）',
                    gen_time DATETIME NULL COMMENT '生成时间',
                    media_url VARCHAR(1000) NULL COMMENT '生成成片地址',
                    media_urls TEXT NULL COMMENT '生成成片地址列表（JSON，图片多版式/多张）',
                    hd_status VARCHAR(20) NULL COMMENT '高清状态：高清中/失败',
                    hd_task_id INT NULL COMMENT '超分任务ID',
                    hd_url VARCHAR(1000) NULL COMMENT '高清成片地址',
                    hd_time DATETIME NULL COMMENT '高清完成时间',
                    bind_status VARCHAR(20) NULL COMMENT '绑定状态：审核中/已通过/已拒绝',
                    binding_request_id INT NULL COMMENT '绑定申请ID',
                    upload_status VARCHAR(20) NULL COMMENT '上传状态',
                    upload_time DATETIME NULL COMMENT '上传时间',
                    upload_result TEXT NULL COMMENT '上传结果（JSON）',
                    submitter_id INT NULL COMMENT '提报人ID',
                    submitter_name VARCHAR(100) NULL COMMENT '提报人',
                    submit_time DATETIME NULL COMMENT '提交审核时间',
                    reviewer_id INT NULL COMMENT '审核人ID',
                    reviewer_name VARCHAR(100) NULL COMMENT '审核人',
                    reviewer_at DATETIME NULL COMMENT '最近审核时间',
                    created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
                    updated_at DATETIME DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
                    deleted_at DATETIME NULL,
                    INDEX idx_media_tenant_stage (tenant_id, stage),
                    INDEX idx_media_tenant_no (tenant_id, no),
                    INDEX idx_media_task (gen_task_id)
                ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='媒体创作中心需求单据'
            """))
            conn.execute(text("""
                CREATE TABLE IF NOT EXISTS media_request_logs (
                    id INT AUTO_INCREMENT PRIMARY KEY,
                    tenant_id INT NOT NULL,
                    request_id INT NOT NULL,
                    actor_id INT NULL,
                    actor_name VARCHAR(100) NULL,
                    action VARCHAR(50) NULL,
                    note VARCHAR(1000) NULL,
                    created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
                    INDEX idx_media_log_request (request_id),
                    INDEX idx_media_log_tenant (tenant_id)
                ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='媒体创作中心操作日志'
            """))
            # 开发机器人新品：全自动媒体提报判定占位表（阶段4/5）
            # 同一产品 + 媒体类型 + 站点只允许一次自动提报；processing/created 幂等跳过，failed 允许下次扫描重试
            conn.execute(text("""
                CREATE TABLE IF NOT EXISTS auto_media_submissions (
                    id INT AUTO_INCREMENT PRIMARY KEY,
                    tenant_id INT NOT NULL COMMENT '租户ID',
                    product_id INT NOT NULL COMMENT '产品ID products.id',
                    media_kind VARCHAR(32) NOT NULL COMMENT 'listing / aplus_standard / video_showcase',
                    site_key VARCHAR(64) NOT NULL DEFAULT '' COMMENT '站点语言键（视频产品展示为空=产品级）',
                    status VARCHAR(20) NOT NULL DEFAULT 'processing' COMMENT 'processing/created/failed',
                    media_request_id INT NULL COMMENT '创建的媒体任务ID media_requests.id',
                    reason VARCHAR(500) NULL COMMENT '失败或跳过原因',
                    created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
                    updated_at DATETIME DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
                    UNIQUE KEY uk_auto_media_claim (tenant_id, product_id, media_kind, site_key),
                    INDEX idx_auto_media_request (tenant_id, media_request_id)
                ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='开发机器人新品自动媒体提报占位'
            """))
            conn.commit()
            # 媒体检测中心：检测批次表
            conn.execute(text("""
                CREATE TABLE IF NOT EXISTS media_check_runs (
                    id INT AUTO_INCREMENT PRIMARY KEY,
                    tenant_id INT NOT NULL COMMENT '租户ID',
                    trigger_type VARCHAR(20) DEFAULT 'schedule' COMMENT '触发方式：schedule/manual_all/manual_selected/manual_file',
                    status VARCHAR(20) DEFAULT 'running' COMMENT '状态：running/finished/failed',
                    total_targets INT DEFAULT 0 COMMENT '目标总数',
                    scanned INT DEFAULT 0 COMMENT '已检测数',
                    created_tasks INT DEFAULT 0 COMMENT '本次建单数',
                    summary TEXT NULL COMMENT '汇总统计（JSON）',
                    started_at DATETIME NULL COMMENT '开始时间',
                    finished_at DATETIME NULL COMMENT '结束时间',
                    created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
                    INDEX idx_mcr_tenant (tenant_id, id)
                ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='媒体缺失检测批次'
            """))
            # 媒体检测中心：检测结果表（每行 = 一个 ASIN+站点）
            conn.execute(text("""
                CREATE TABLE IF NOT EXISTS media_check_results (
                    id INT AUTO_INCREMENT PRIMARY KEY,
                    run_id INT NOT NULL COMMENT '检测批次ID',
                    tenant_id INT NOT NULL COMMENT '租户ID',
                    product_id INT NULL COMMENT '产品ID（未匹配为空）',
                    product_code VARCHAR(100) NULL COMMENT '产品编码快照',
                    check_site VARCHAR(20) NOT NULL COMMENT '实际检测站点（欧洲小站映射德国）',
                    site VARCHAR(20) NULL COMMENT '原始站点（展示用）',
                    asin VARCHAR(20) NOT NULL COMMENT 'ASIN',
                    status VARCHAR(20) NOT NULL COMMENT '检测状态：ok/blocked/error/not_found',
                    has_video TINYINT DEFAULT 0 COMMENT '是否有视频',
                    image_count INT DEFAULT 0 COMMENT '去重后图片数（0=无主图）',
                    has_aplus TINYINT DEFAULT 0 COMMENT '是否有A+',
                    aplus_modules INT DEFAULT 0 COMMENT 'A+模块数',
                    detail VARCHAR(500) NULL COMMENT '备注',
                    checked_at DATETIME NULL COMMENT '检测时间',
                    created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
                    INDEX idx_mcr_run (run_id, status),
                    INDEX idx_mcr_tenant_asin (tenant_id, asin, check_site)
                ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='媒体缺失检测结果'
            """))
            conn.commit()
            # 新版图片生产审批系统（V1.1 P0）：提报单图片资产归集 + 最终图片选择历史。
            # ai_studio_task_assets 管 Image Studio 内部任务↔资产关系；
            # 这两张表管 ERP 业务侧：提报单↔资产（归集）、提报单↔最终角色（确认）。
            conn.execute(text("""
                CREATE TABLE IF NOT EXISTS media_request_assets (
                    id INT AUTO_INCREMENT PRIMARY KEY,
                    tenant_id INT NOT NULL COMMENT '租户ID',
                    request_id INT NOT NULL COMMENT '媒体提报单ID media_requests.id',
                    asset_id INT NOT NULL COMMENT '图片资产ID ai_studio_assets.id',
                    asset_client_key VARCHAR(64) NULL COMMENT '资产前端ID ai_studio_assets.client_key',
                    source_task_id INT NULL COMMENT '来源AI Studio任务ID ai_studio_tasks.id（本地上传为空）',
                    source_type VARCHAR(20) NOT NULL DEFAULT 'generated' COMMENT '来源：generated/edited/uploaded',
                    source_slot VARCHAR(64) NULL COMMENT '原始槽位：MAIN/PT01…/A+模块标识',
                    parent_asset_id INT NULL COMMENT '编辑来源资产ID media_request_assets.id',
                    version_no INT NOT NULL DEFAULT 1 COMMENT '版本号（同槽位编辑/替换递增）',
                    created_by INT NULL COMMENT '创建用户ID',
                    created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
                    UNIQUE KEY uk_media_req_asset (tenant_id, request_id, asset_id, source_type),
                    INDEX idx_mra_request (request_id, source_slot),
                    INDEX idx_mra_tenant (tenant_id, created_at),
                    INDEX idx_mra_asset (asset_id),
                    INDEX idx_mra_parent (parent_asset_id)
                ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='媒体提报单图片资产归集'
            """))
            conn.execute(text("""
                CREATE TABLE IF NOT EXISTS media_request_final_images (
                    id INT AUTO_INCREMENT PRIMARY KEY,
                    tenant_id INT NOT NULL COMMENT '租户ID',
                    request_id INT NOT NULL COMMENT '媒体提报单ID media_requests.id',
                    role_code VARCHAR(64) NOT NULL COMMENT '最终角色：MAIN/SIZE/BRAND_BANNER等',
                    asset_id INT NOT NULL COMMENT '被选中的资产ID ai_studio_assets.id',
                    source_slot VARCHAR(64) NULL COMMENT '原始生成槽位或A+模块标识',
                    is_current TINYINT(1) NOT NULL DEFAULT 1 COMMENT '是否当前有效选择（替换后旧记录置0保留）',
                    selected_by INT NULL COMMENT '选择人用户ID',
                    selected_at DATETIME DEFAULT CURRENT_TIMESTAMP COMMENT '选择时间',
                    created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
                    INDEX idx_mrfi_request_role (request_id, role_code, is_current),
                    INDEX idx_mrfi_tenant (tenant_id),
                    INDEX idx_mrfi_asset (asset_id)
                ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='媒体提报单最终图片选择历史'
            """))
            # ai_studio_tasks ↔ 提报单 的查询索引（幂等：重复执行报重复键则忽略）
            try:
                conn.execute(text(
                    "ALTER TABLE ai_studio_tasks "
                    "ADD INDEX idx_ai_studio_task_mreq (tenant_id, media_request_id)"
                ))
                conn.commit()
            except Exception:
                pass  # 索引已存在则忽略
            conn.commit()
            # 已存在的 media_requests 表补 plan / 高清 / 绑定门禁字段
            _media_extra_columns = [
                ("plan", "ALTER TABLE media_requests ADD COLUMN plan TEXT NULL COMMENT 'AI生成的视频方案（JSON）' AFTER prompt"),
                ("gen_kind", "ALTER TABLE media_requests ADD COLUMN gen_kind VARCHAR(10) NULL COMMENT '生成任务类型：video=AI视频/image=AI生图' AFTER gen_task_id"),
                ("gen_options", "ALTER TABLE media_requests ADD COLUMN gen_options TEXT NULL COMMENT '生图参数（JSON：A+版式/张数/无文字模式）' AFTER gen_kind"),
                ("gen_user_id", "ALTER TABLE media_requests ADD COLUMN gen_user_id INT NULL COMMENT '触发生成的用户ID（生图排队时用于并发判断）' AFTER gen_kind"),
                ("media_urls", "ALTER TABLE media_requests ADD COLUMN media_urls TEXT NULL COMMENT '生成成片地址列表（JSON，图片多版式/多张）' AFTER media_url"),
                ("hd_status", "ALTER TABLE media_requests ADD COLUMN hd_status VARCHAR(20) NULL COMMENT '高清状态：高清中/失败' AFTER media_url"),
                ("hd_task_id", "ALTER TABLE media_requests ADD COLUMN hd_task_id INT NULL COMMENT '超分任务ID' AFTER hd_status"),
                ("hd_url", "ALTER TABLE media_requests ADD COLUMN hd_url VARCHAR(1000) NULL COMMENT '高清成片地址' AFTER hd_task_id"),
                ("hd_time", "ALTER TABLE media_requests ADD COLUMN hd_time DATETIME NULL COMMENT '高清完成时间' AFTER hd_url"),
                ("bind_status", "ALTER TABLE media_requests ADD COLUMN bind_status VARCHAR(20) NULL COMMENT '绑定状态：审核中/已通过/已拒绝' AFTER hd_time"),
                ("media_type", "ALTER TABLE media_requests ADD COLUMN media_type VARCHAR(10) NULL COMMENT '成片类型：video=视频/image=图片（已有素材提报时标记）' AFTER binding_request_id"),
                ("media_style", "ALTER TABLE media_requests ADD COLUMN media_style VARCHAR(20) NULL COMMENT '图片类型：主图/附图/A+（已有素材图片提报时标记）' AFTER media_type"),
                # 新版图片生产审批系统（V1.1 P0）：Listing / 普通 A+ 图片业务线字段。
                # image_business_type 非空的走 Image Studio 新链路；为空的维持旧流程不变。
                # confirm 分支据此跳过 _auto_bind_and_advance（不自动写入 products.images）。
                ("image_business_type", "ALTER TABLE media_requests ADD COLUMN image_business_type VARCHAR(20) NULL COMMENT '图片业务线：listing/aplus_standard（空=旧流程）' AFTER media_style"),
                ("image_workflow_version", "ALTER TABLE media_requests ADD COLUMN image_workflow_version VARCHAR(20) NULL COMMENT '新版图片流程版本标识（如 v1）' AFTER image_business_type"),
                ("image_final_confirmed_at", "ALTER TABLE media_requests ADD COLUMN image_final_confirmed_at DATETIME NULL COMMENT '最终图片确认时间' AFTER image_workflow_version"),
                ("image_final_confirmed_by", "ALTER TABLE media_requests ADD COLUMN image_final_confirmed_by INT NULL COMMENT '最终确认人用户ID' AFTER image_final_confirmed_at"),
                ("binding_request_id", "ALTER TABLE media_requests ADD COLUMN binding_request_id INT NULL COMMENT '绑定申请ID' AFTER bind_status"),
            ]
            for _col, _sql in _media_extra_columns:
                try:
                    conn.execute(text(_sql))
                    conn.commit()
                except Exception:
                    pass  # 列已存在则忽略
            # 媒体检测申请：未绑定产品的 ASIN 也可建单（product_id 允许为空，产品编码/品名置空）
            try:
                _nullable = conn.execute(text(
                    "SELECT IS_NULLABLE FROM information_schema.COLUMNS "
                    "WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'media_requests' "
                    "AND COLUMN_NAME = 'product_id'"
                )).scalar()
                if _nullable and str(_nullable).upper() == "NO":
                    conn.execute(text(
                        "ALTER TABLE media_requests MODIFY COLUMN product_id INT NULL "
                        "COMMENT '产品ID（未绑定产品为空）'"
                    ))
                    print("列已调整为可空：media_requests.product_id")
                conn.commit()
            except Exception as e:  # noqa: BLE001
                try:
                    conn.rollback()
                except Exception:
                    pass
                print(f"调整 media_requests.product_id 可空失败: {e}")
            # 媒体任务中心取消「已生成」页签：历史已生成单据直接流转到「待确认」（一次审批）
            try:
                conn.execute(text(
                    "UPDATE media_requests SET stage = '待确认', updated_at = NOW() "
                    "WHERE stage = '已生成' AND deleted_at IS NULL"
                ))
                conn.commit()
            except Exception as e:  # noqa: BLE001
                try:
                    conn.rollback()
                except Exception:
                    pass
                print(f"迁移媒体任务已生成阶段失败: {e}")
            # 人名展示统一改为「姓名」：历史数据里的登录账号回填为昵称（无昵称的保持不变）
            _name_backfills = [
                ("UPDATE ai_video_tasks t JOIN users u ON t.user_id = u.id AND u.tenant_id = t.tenant_id "
                 "SET t.creator_name = u.nickname "
                 "WHERE t.creator_name COLLATE utf8mb4_unicode_ci = u.username AND COALESCE(u.nickname, '') <> ''"),
                ("UPDATE ai_image_tasks t JOIN users u ON t.user_id = u.id AND u.tenant_id = t.tenant_id "
                 "SET t.creator_name = u.nickname "
                 "WHERE t.creator_name COLLATE utf8mb4_unicode_ci = u.username AND COALESCE(u.nickname, '') <> ''"),
                ("UPDATE video_upscale_tasks t JOIN users u ON t.user_id = u.id AND u.tenant_id = t.tenant_id "
                 "SET t.creator_name = u.nickname "
                 "WHERE t.creator_name COLLATE utf8mb4_unicode_ci = u.username AND COALESCE(u.nickname, '') <> ''"),
                ("UPDATE media_requests t JOIN users u ON t.submitter_id = u.id AND u.tenant_id = t.tenant_id "
                 "SET t.submitter_name = u.nickname "
                 "WHERE t.submitter_name COLLATE utf8mb4_unicode_ci = u.username AND COALESCE(u.nickname, '') <> ''"),
                ("UPDATE media_requests t JOIN users u ON t.reviewer_id = u.id AND u.tenant_id = t.tenant_id "
                 "SET t.reviewer_name = u.nickname "
                 "WHERE t.reviewer_name COLLATE utf8mb4_unicode_ci = u.username AND COALESCE(u.nickname, '') <> ''"),
                ("UPDATE media_request_logs t JOIN users u ON t.actor_id = u.id AND u.tenant_id = t.tenant_id "
                 "SET t.actor_name = u.nickname "
                 "WHERE t.actor_name COLLATE utf8mb4_unicode_ci = u.username AND COALESCE(u.nickname, '') <> ''"),
                ("UPDATE video_binding_requests t JOIN users u ON t.requester_id = u.id AND u.tenant_id = t.tenant_id "
                 "SET t.requester_name = u.nickname "
                 "WHERE t.requester_name COLLATE utf8mb4_unicode_ci = u.username AND COALESCE(u.nickname, '') <> ''"),
                ("UPDATE video_binding_requests t JOIN users u ON t.reviewer_id = u.id AND u.tenant_id = t.tenant_id "
                 "SET t.reviewer_name = u.nickname "
                 "WHERE t.reviewer_name COLLATE utf8mb4_unicode_ci = u.username AND COALESCE(u.nickname, '') <> ''"),
            ]
            for _sql in _name_backfills:
                try:
                    conn.execute(text(_sql))
                    conn.commit()
                except Exception:
                    pass  # 表/列不存在时忽略
            # 创建 scheduler_locks 表
            create_lock_table_sql = """
                CREATE TABLE IF NOT EXISTS scheduler_locks (
                    lock_key VARCHAR(100) PRIMARY KEY,
                    is_active BOOLEAN DEFAULT FALSE,
                    acquired_at DATETIME DEFAULT NULL,
                    expires_at DATETIME DEFAULT NULL,
                    created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
                    updated_at DATETIME DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
                    INDEX idx_active (is_active),
                    INDEX idx_expires (expires_at)
                ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci COMMENT='调度器分布式锁表';
            """
            conn.execute(text(create_lock_table_sql))

            # 创建 startop_gateway_credentials 表（星拓网页版网关凭证，反查流量词）
            create_startop_cred_table_sql = """
                CREATE TABLE IF NOT EXISTS startop_gateway_credentials (
                    id INT AUTO_INCREMENT PRIMARY KEY COMMENT '主键',
                    auth_token TEXT NOT NULL COMMENT 'Bearer JWT（不含Bearer前缀，约30天有效期）',
                    user_code VARCHAR(64) NOT NULL DEFAULT '' COMMENT '账号userCode，参与yignite-sign签名',
                    expires_at DATETIME NULL COMMENT 'token过期时间（可空，调用方可自查JWT exp）',
                    tenant_id INT NOT NULL DEFAULT 1 COMMENT '租户ID（凭证按租户隔离）',
                    created_at DATETIME DEFAULT CURRENT_TIMESTAMP COMMENT '创建时间',
                    updated_at DATETIME DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP COMMENT '更新时间',
                    INDEX idx_startop_cred_tenant (tenant_id)
                ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci COMMENT='星拓网页版网关凭证表';
            """
            conn.execute(text(create_startop_cred_table_sql))
            # 为已存在的表补 tenant_id 列与索引
            try:
                conn.execute(text(
                    "ALTER TABLE startop_gateway_credentials "
                    "ADD COLUMN tenant_id INT NOT NULL DEFAULT 1 COMMENT '租户ID（凭证按租户隔离）'"
                ))
                conn.execute(text(
                    "ALTER TABLE startop_gateway_credentials "
                    "ADD INDEX idx_startop_cred_tenant (tenant_id)"
                ))
                conn.commit()
            except Exception:
                pass  # 列已存在则忽略

            # 创建 product_selections 表（作为备份，以防 ORM 创建失败）
            create_product_selection_table_sql = """
                CREATE TABLE IF NOT EXISTS product_selections (
                    id INT AUTO_INCREMENT PRIMARY KEY COMMENT '选品ID',
                    tenant_id INT NOT NULL COMMENT '租户ID',
                    product_title VARCHAR(500) NOT NULL COMMENT '产品标题',
                    url VARCHAR(1000) NULL COMMENT 'URL',
                    asin VARCHAR(50) NULL COMMENT 'ASIN',
                    image_url VARCHAR(1000) NULL COMMENT '图片链接',
                    rating FLOAT NULL COMMENT '评分',
                    review_count INT NULL COMMENT '评论数',
                    keywords VARCHAR(500) NULL COMMENT '关键词',
                    price DECIMAL(12, 2) NULL COMMENT '价格',
                    commission DECIMAL(12, 2) NULL COMMENT '佣金',
                    first_leg_cost DECIMAL(12, 2) NULL COMMENT '头程',
                    last_mile_cost DECIMAL(12, 2) NULL COMMENT '尾程',
                    weight_kg FLOAT NULL COMMENT '重量(kg)',
                    cost_at_15_profit DECIMAL(12, 2) NULL COMMENT '15%毛利时成本',
                    product_type VARCHAR(100) NULL COMMENT '类型',
                    site VARCHAR(50) NULL COMMENT '站点',
                    monthly_sales INT NULL COMMENT '近一个月销量',
                    traffic_trend TEXT NULL COMMENT '流量趋势(单关键词{月:流量}或多关键词{词:{月:流量}})',
            seasonality TEXT NULL COMMENT '季节性判断',
            infringement_analysis TEXT NULL COMMENT '侵权分析',
            infringement_conclusion VARCHAR(500) NULL COMMENT '侵权分析结论',
            traffic_score_result TEXT NULL COMMENT '流量评分结果(多关键词时含最优关键词标注)',
            traffic_score FLOAT NULL COMMENT '流量评分',
            sales_score FLOAT NULL COMMENT '销量评分',
            rating_score FLOAT NULL COMMENT '星级评分',
            penalty_factor FLOAT NULL COMMENT '惩罚因子',
            composite_score FLOAT NULL COMMENT '综合评分',
                    ai_raw_response TEXT NULL COMMENT 'AI原始返回',
                    created_at DATETIME DEFAULT CURRENT_TIMESTAMP NOT NULL COMMENT '创建时间',
                    updated_at DATETIME DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP NOT NULL COMMENT '更新时间',
                    deleted_at DATETIME NULL COMMENT '删除时间',
                    INDEX idx_tenant_id (tenant_id),
                    INDEX idx_asin (asin),
                    FOREIGN KEY (tenant_id) REFERENCES tenants(id) ON DELETE CASCADE
                ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci COMMENT='选品表';
            """
            conn.execute(text(create_product_selection_table_sql))
            conn.commit()
            # 为已存在的表添加 site 列（如果不存在）
            try:
                conn.execute(text("ALTER TABLE product_selections ADD COLUMN site VARCHAR(50) NULL COMMENT '站点' AFTER product_type"))
                conn.commit()
            except Exception:
                pass  # 列已存在则忽略
            # 为已存在的表添加汇率列（如果不存在）
            try:
                conn.execute(text("ALTER TABLE product_selections ADD COLUMN scrape_rate DECIMAL(12, 6) NULL COMMENT '抓取时汇率(1外币兑人民币)' AFTER cost_at_15_profit"))
                conn.commit()
            except Exception:
                pass
            try:
                conn.execute(text("ALTER TABLE product_selections ADD COLUMN realtime_rate DECIMAL(12, 6) NULL COMMENT '实时汇率(1外币兑人民币)' AFTER scrape_rate"))
                conn.commit()
            except Exception:
                pass
            # 为已存在的表添加类目列（如果不存在）
            try:
                conn.execute(text("ALTER TABLE product_selections ADD COLUMN category VARCHAR(1000) NULL COMMENT '类目(JSON列表)' AFTER realtime_rate"))
                conn.commit()
            except Exception:
                pass
            # 多选店铺分组（合并为一条申请时记录全部分组，JSON数组）
            try:
                conn.execute(text("ALTER TABLE product_selections ADD COLUMN store_group_ids TEXT NULL COMMENT '申请店铺分组ID列表(JSON数组)' AFTER store_group_id"))
                conn.commit()
            except Exception:
                pass
            # 头程改为3位小数（仅类型不符时才改，避免每次启动都申请 MDL 写锁）
            _ensure_column_type(
                conn, "product_selections", "first_leg_cost", "decimal(12,3)",
                "ALTER TABLE product_selections MODIFY COLUMN first_leg_cost DECIMAL(12, 3) NULL COMMENT '头程'",
            )

            # products 表新增无配件标记字段（如果不存在）
            try:
                conn.execute(text("ALTER TABLE products ADD COLUMN no_accessory TINYINT(1) NOT NULL DEFAULT 0 COMMENT '无配件标记(是:数据补齐不再提示未绑配件)'"))
                conn.commit()
            except Exception:
                pass

            # 页面优化机器人表品名字段（与库存快照表品名长度一致，仅类型不符时才改）
            _ensure_column_type(
                conn, "product_page_info", "product_name", "varchar(500)",
                "ALTER TABLE product_page_info MODIFY COLUMN product_name VARCHAR(500) NULL COMMENT '品名'",
            )

        print("scheduler_locks 和 product_selections 表创建成功")

        # 注意：ALTER 必须放在 SessionLocal 块外——块内未提交事务会持有表元数据锁，
        # 导致另一连接的 ALTER 等锁卡死启动流程
        try:
            with engine.connect() as conn:
                conn.execute(text("ALTER TABLE currency_rates MODIFY COLUMN updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP COMMENT '更新时间'"))
                conn.commit()
        except Exception:
            pass  # 已是 ON UPDATE 或执行失败不影响启动

        # 财务流水表 category 文本列放宽（分类改名后名称可能超 20 字符）
        try:
            with engine.connect() as conn:
                _ensure_column_type(conn, "finance_records", "category", "varchar(50)",
                                    "ALTER TABLE finance_records MODIFY COLUMN category VARCHAR(50) NOT NULL COMMENT '一级分类名称（冗余文本，兼容旧数据）'")
        except Exception as e:
            print(f"finance_records.category 列宽调整失败: {e}")

    except Exception as e:
        print(f"数据库初始化失败: {e}")
        raise
