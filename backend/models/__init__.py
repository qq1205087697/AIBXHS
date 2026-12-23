from models.user import User
from models.tenant import Tenant
from models.store import Store
from models.product import Product
from models.product_binding import ProductBinding
from models.review import Review
from models.department import Department, UserDepartment
from models.permission import Role, Permission, RolePermission
from models.inventory import InventoryRecord, InventoryAlert, InventoryAction
from models.inventory_management import InventoryBatch, OperationLog
from models.conversation import ConversationHistory

from models.product_sales import ProductSales
from models.product_selection_favorite import ProductSelectionFavorite
from models.product_grade import ProductSalesGrade
from models.grade_pool_row import GradePoolRow
from models.product_aging_inventory import ProductAgingInventory
from models.product_buybox import ProductBuybox
from models.product_shipment_notice import ProductShipmentNotice
from models.threshold_setting import ThresholdSetting
from models.restock import InventorySnapshot, InboundShipmentDetail, ReplenishmentDecision
from models.local_inventory import LocalInventory
from models.ad_product_info import AdProductInfo
from models.group_message import GroupMessage, GroupsFs, GroupUserPermission
from models.currency_rate import CurrencyRate
from models.platform_sync_log import PlatformSyncLog
from models.listing_generation import ListingGeneration
from models.lingxing_listing_snapshot import (
    LingxingListingSnapshot,
    LingxingListingImportBatch,
)

# 图片工作台（独立于 ai_image_tasks 的持久化表）
from models.ai_studio import (
    AIStudioProject,
    AIStudioTask,
    AIStudioAsset,
    AIStudioTaskAsset,
)

__all__ = [
    "User",
    "Tenant",
    "Store",
    "Product",
    "ProductBinding",
    "Review",
    "Department",
    "UserDepartment",
    "Role",
    "Permission",
    "RolePermission",
    "InventoryRecord",
    "InventoryAlert",
    "InventoryAction",
    "InventoryBatch",
    "OperationLog",
    "ConversationHistory",
    "ProductSales",
    "ProductSelectionFavorite",
    "ProductSalesGrade",
    "ProductAgingInventory",
    "ProductBuybox",
    "ProductShipmentNotice",
    "ThresholdSetting",
    "InventorySnapshot",
    "InboundShipmentDetail",
    "ReplenishmentDecision",
    "LocalInventory",
    "AdProductInfo",
    "GroupMessage",
    "GroupsFs",
    "GroupUserPermission",
    "CurrencyRate",
    "PlatformSyncLog",
    "ListingGeneration",
    "LingxingListingSnapshot",
    "LingxingListingImportBatch",
    "AIStudioProject",
    "AIStudioTask",
    "AIStudioAsset",
    "AIStudioTaskAsset",
]
