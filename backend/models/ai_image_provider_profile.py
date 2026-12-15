"""企业统一 AI 配置（图片工作台）：按 tenant + slot 版本化的完整 Profile 快照。

设计要点（P0）：
- **slot 维度必须有**：generation / planning / editing 三套配置互不覆盖。
  唯一键是 (tenant_id, slot, version)，每个 slot 只允许一行 active。
- **完整快照**：profile_json 存除 Key 之外的全部 ApiProfile 字段（provider / baseUrl /
  model / apiMode / timeout / codexCli / apiProxy / responseFormatB64Json / streamImages /
  streamPartialImages …）。缺字段由服务层报错，不允许静默丢弃。
- **Key 不进 profile_json**：单独 ciphertext 列 + 尾号，按版本各存各的
  （Key 轮换后旧任务仍用旧版本的 Key，保留到期后由清理任务删除）。
- **唯一 active 用 active_key 列实现**：MySQL 5.7 无部分索引，
  生效时 active_key = slot，停用时置 NULL，靠 UNIQUE(tenant_id, active_key) 保证唯一。
"""
from sqlalchemy import Column, DateTime, Index, Integer, String, Text, UniqueConstraint

from models.base import BaseModel


class AIImageProviderProfile(BaseModel):
    __tablename__ = "ai_image_provider_profiles"

    id = Column(Integer, primary_key=True, index=True, comment="主键")
    tenant_id = Column(Integer, nullable=False, default=0, index=True, comment="租户ID")
    slot = Column(String(32), nullable=False, comment="用途：generation/planning/editing")
    version = Column(Integer, nullable=False, default=1, comment="该用途的版本号，从 1 递增")

    #: 完整非密钥配置 JSON（字段清单见 services/ai_provider_config_service.PROFILE_FIELDS）
    profile_json = Column(Text, nullable=False, comment="完整 Profile（不含 apiKey）")
    #: customProviders Manifest 原文 JSON（普通用户不持有）
    custom_providers_json = Column(Text, nullable=True, comment="自定义服务商 Manifest 数组")
    #: 允许开放给普通用户的业务能力（画幅/尺寸/质量/张数/格式/压缩率）
    capabilities_json = Column(Text, nullable=True, comment="capabilities 白名单 JSON")

    #: 加密后的 API Key（enc:v1: 密文），绝不进 profile_json
    api_key_ciphertext = Column(String(1024), nullable=True, comment="API Key 密文（enc:v1:）")
    key_hint = Column(String(16), nullable=True, comment="Key 尾号提示 ****abcd")
    key_retain_until = Column(DateTime, nullable=True, comment="该版本 Key 的保留截止时间")

    is_active = Column(Integer, nullable=False, default=0, comment="是否当前生效：1/0")
    #: 生效标记：active_key = slot（生效）/ NULL（不生效），配合唯一键保证每 slot 只有一个生效
    active_key = Column(String(32), nullable=True, comment="生效槽位标记，非生效为 NULL")

    published_by = Column(Integer, nullable=True, comment="发布人用户ID")
    published_at = Column(DateTime, nullable=True, comment="发布时间")

    __table_args__ = (
        UniqueConstraint("tenant_id", "slot", "version", name="uk_ai_provider_profile_version"),
        UniqueConstraint("tenant_id", "active_key", name="uk_ai_provider_profile_active"),
        Index("idx_ai_provider_profile_slot", "tenant_id", "slot", "is_active"),
    )


class AIImageProviderProfileEvent(BaseModel):
    """配置发布/停用审计流水（只记录动作与版本，不记录任何 Key 内容）。"""

    __tablename__ = "ai_image_provider_profile_events"

    id = Column(Integer, primary_key=True, index=True, comment="主键")
    tenant_id = Column(Integer, nullable=False, default=0, index=True, comment="租户ID")
    slot = Column(String(32), nullable=False, comment="用途")
    version = Column(Integer, nullable=False, comment="版本号")
    action = Column(String(32), nullable=False, comment="publish/activate/deactivate/delete")
    actor_id = Column(Integer, nullable=True, comment="操作人用户ID")
    detail = Column(String(255), nullable=True, comment="补充说明（不含密钥）")

    __table_args__ = (
        Index("idx_ai_provider_profile_event", "tenant_id", "slot", "created_at"),
    )
