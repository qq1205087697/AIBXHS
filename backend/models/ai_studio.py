"""图片工作台（AI Studio）业务表。

与 ai_image_tasks（AI 生图 / ComfyUI 链路）完全隔离，互不读写：
工作台是独立的纯前端 SPA，这里只承接它的「持久化」职责——
把原先存在浏览器 IndexedDB 里的任务、图片、策划会话搬到 MySQL + TOS。

payload 列存前端对象的原始 JSON（TaskRecord / AmazonPlannerSession），
目的是让前端读回来的结构与写进去时逐字节一致，业务代码零改动；
少量抽出成独立列的字段（workflow/status/product_code 等）只用于筛选和排序。
"""
from sqlalchemy import Column, DateTime, Integer, String, Text, UniqueConstraint, Index

from models.base import BaseModel


class AIStudioProject(BaseModel):
    """策划会话（对应前端 AmazonPlannerSession）。

    一次「AI 策划」产生一条：商品事实、视觉系统、图片计划、A+ 计划都在 payload 里。
    """
    __tablename__ = "ai_studio_projects"

    id = Column(Integer, primary_key=True, index=True, comment="主键")
    tenant_id = Column(Integer, nullable=False, default=0, index=True, comment="租户ID")
    user_id = Column(Integer, nullable=False, index=True, comment="所属用户ID")
    client_id = Column(String(64), nullable=False, comment="前端会话ID（AmazonPlannerSession.id）")
    title = Column(String(255), nullable=True, comment="标题（商品名/品类，便于列表展示）")
    product_code = Column(String(64), nullable=True, index=True, comment="关联产品编码（可空）")
    payload = Column(Text, nullable=True, comment="会话原文 JSON（MEDIUMTEXT）")

    __table_args__ = (
        UniqueConstraint("tenant_id", "client_id", name="uk_ai_studio_project_client"),
        Index("idx_ai_studio_project_owner", "tenant_id", "user_id", "updated_at"),
    )


class AIStudioTask(BaseModel):
    """工作台生成任务（对应前端 TaskRecord）。"""
    __tablename__ = "ai_studio_tasks"

    id = Column(Integer, primary_key=True, index=True, comment="主键")
    tenant_id = Column(Integer, nullable=False, default=0, index=True, comment="租户ID")
    user_id = Column(Integer, nullable=False, index=True, comment="所属用户ID")
    project_id = Column(Integer, nullable=True, index=True, comment="所属策划会话主键（可空）")
    client_id = Column(String(64), nullable=False, comment="前端任务ID（TaskRecord.id）")
    workflow = Column(String(32), nullable=True, index=True,
                      comment="任务类型：amazon-listing/amazon-aplus/seedream-edit/gallery/agent")
    status = Column(String(16), nullable=True, index=True, comment="状态：running/done/error")
    prompt = Column(Text, nullable=True, comment="提示词（冗余列，便于搜索）")
    product_code = Column(String(64), nullable=True, index=True, comment="关联产品编码（可空）")
    input_ids = Column(Text, nullable=True, comment="输入图 client_key 列表（JSON）")
    output_ids = Column(Text, nullable=True, comment="输出图 client_key 列表（JSON）")
    payload = Column(Text, nullable=True, comment="TaskRecord 原文 JSON（MEDIUMTEXT）")
    finished_at = Column(DateTime(timezone=True), nullable=True, comment="任务完成时间（前端毫秒时间戳转换）")

    __table_args__ = (
        UniqueConstraint("tenant_id", "client_id", name="uk_ai_studio_task_client"),
        Index("idx_ai_studio_task_owner", "tenant_id", "user_id", "created_at"),
    )


class AIStudioAsset(BaseModel):
    """图片资产（对应前端 StoredImage）。

    client_key 是前端对 dataUrl 求的 sha256，只作去重键；
    TOS 对象名走服务端内容寻址（sha256-<digest>），两者不要混用。
    """
    __tablename__ = "ai_studio_assets"

    id = Column(Integer, primary_key=True, index=True, comment="主键")
    tenant_id = Column(Integer, nullable=False, default=0, index=True, comment="租户ID")
    user_id = Column(Integer, nullable=False, index=True, comment="上传用户ID")
    client_key = Column(String(64), nullable=False, comment="前端图片ID（dataUrl 的 sha256）")
    url = Column(String(512), nullable=False, comment="TOS 公网访问地址")
    thumb_url = Column(String(640), nullable=True, comment="缩略图地址（x-tos-process 参数）")
    object_key = Column(String(512), nullable=True, comment="TOS 对象 key（清理时用）")
    width = Column(Integer, nullable=True, comment="像素宽")
    height = Column(Integer, nullable=True, comment="像素高")
    source = Column(String(16), nullable=True, default="upload",
                    comment="来源：upload/generated/mask")
    bytes = Column(Integer, nullable=True, comment="文件大小（字节）")
    mime = Column(String(64), nullable=True, comment="MIME 类型")

    __table_args__ = (
        # 注意：唯一键必须带 user_id。图片 ID 是内容哈希，两个人上传同一张图时
        # client_key 必然相同；若只按 (tenant, client_key) 唯一，后上传者会读到
        # 前一个人的行，自己的详情页就变成 404 裂图。TOS 侧仍按内容去重，不重复占存储。
        UniqueConstraint("tenant_id", "user_id", "client_key", name="uk_ai_studio_asset_user_client"),
        Index("idx_ai_studio_asset_owner", "tenant_id", "user_id", "created_at"),
    )


class AIStudioTaskAsset(BaseModel):
    """任务 ↔ 图片资产的多对多关联。

    为什么单独建表（而不是给 assets 加一列 task_id）：
    client_key 是图片内容的 sha256，同一张图天然会被多个任务复用——
    参考图用于整批、同一张图多次重生成、A 上传的图被 B 的任务引用。
    单值外键只能表达"这张图属于唯一一个任务"，第二个任务引用时数据就错了。

    role 表达图片在该任务里的**用途**，同一张图在同一任务里可以同时是
    input 和 reference（例如"用产品图当风格模板"），靠 (task, key, role)
    唯一键区分。

    归属判定：tenant_id / user_id 冗余自任务（= 任务所有者），
    不是资产上传者。这样"B 通过自己的任务引用 A 的图"时，B 只在自己的
    任务上下文里能看到它，不会因此拿到 A 的图库。
    """
    __tablename__ = "ai_studio_task_assets"

    id = Column(Integer, primary_key=True, index=True, comment="主键")
    tenant_id = Column(Integer, nullable=False, default=0, index=True, comment="租户ID（冗余自任务）")
    user_id = Column(Integer, nullable=False, index=True, comment="任务所有者ID（冗余自任务）")
    task_id = Column(Integer, nullable=False, index=True, comment="任务主键 ai_studio_tasks.id")
    task_client_id = Column(String(64), nullable=False, comment="前端任务ID（TaskRecord.id）")
    client_key = Column(String(64), nullable=False, comment="图片资产ID ai_studio_assets.client_key")
    role = Column(String(16), nullable=False,
                  comment="角色：output/input/reference/edit_source/mask")
    sort_order = Column(Integer, nullable=False, default=0, comment="同角色内顺序")

    __table_args__ = (
        # 同一任务、同一张图、同一用途只记一次 → 重复 putTask 天然幂等
        UniqueConstraint("task_id", "client_key", "role", name="uk_ai_studio_task_asset"),
        Index("idx_ai_studio_ta_task", "task_id", "role", "sort_order"),
        Index("idx_ai_studio_ta_asset", "tenant_id", "client_key", "role"),
        Index("idx_ai_studio_ta_owner", "tenant_id", "user_id", "created_at"),
        Index("idx_ai_studio_ta_client_task", "tenant_id", "task_client_id", "role"),
    )


class AIStudioServerConfig(BaseModel):
    """工作台的服务端密钥配置（管理员托管）。

    背景：工作台的 API Key 原先存在每个用户浏览器的 localStorage 里，
    管理员填一次不会传到别人的浏览器。这里把它收到服务端：
    管理员在设置里存一次，普通用户出图/策划的请求统一走
    `/api/ai-studio/proxy/{provider}/...`，由服务端注入 Authorization，
    前端只拿到一个占位符，看不到真实 Key。

    base_url 是上游根地址（不含 /v1），代理拼接路径时用 `base_url + '/' + path`。

    配置维度是 **用途槽位（slot）** 而不是提供方：图片生成与 AI 策划本来就
    可能是两套不同的上游 / Key / 模型，按提供方存会导致两者互相覆盖。
    """
    __tablename__ = "ai_studio_server_config"

    id = Column(Integer, primary_key=True, index=True, comment="主键")
    tenant_id = Column(Integer, nullable=False, default=0, index=True, comment="租户ID")
    slot = Column(String(32), nullable=False, default="image", comment="用途槽位：image/planner/editor")
    provider = Column(String(32), nullable=False, comment="提供方：openai/volcengine/deepseek/relay")
    base_url = Column(String(255), nullable=False, default="", comment="上游根地址（不含 /v1）")
    api_key = Column(String(512), nullable=True, comment="上游 API Key（仅服务端使用，不下发）")
    model = Column(String(128), nullable=False, default="", comment="该用途的默认模型（可空=用前端传的）")
    updated_by = Column(Integer, nullable=True, comment="最后修改人用户ID")

    __table_args__ = (
        UniqueConstraint("tenant_id", "slot", name="uk_ai_studio_server_slot"),
    )
