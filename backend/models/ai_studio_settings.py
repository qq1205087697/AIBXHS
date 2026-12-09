"""图片工作台「设置」的服务端持久化（租户级、版本化）。

与 P0 的 `ai_image_provider_profiles`（按 slot 的快照）不同：这里存的是
**整份 settings 文档**——即前端 `localStorage['amazon-image-studio']` 里
`state.settings` 的配置子集原文，字段与格式与前端完全一致，不做字段映射。

设计要点：
- **append-only**：`UNIQUE(tenant_id, version)`，永不 UPDATE 旧行。
  任务记录自己的 settings_version，就能追溯"这张图当时用的哪套配置/哪个 Key"。
- **Key 不进 settings_json**：`ai_studio_profile_secrets` 按
  `(tenant_id, profile_id, key_version)` 存 `enc:v1:` 密文；
  settings 行上的 `secrets_map_json` 记录 `{profileId: key_version}`，只服务端内部用。
- **审计与密钥分离**：events 表只记动作（save/reveal/test/delete），不记录任何密钥。
"""
from sqlalchemy import Column, DateTime, Index, Integer, String, Text, UniqueConstraint

from models.base import BaseModel


class AIStudioSettings(BaseModel):
    """一个租户一份配置，按版本只增不改。"""

    __tablename__ = "ai_studio_settings"

    id = Column(Integer, primary_key=True, index=True, comment="主键")
    tenant_id = Column(Integer, nullable=False, default=0, index=True, comment="租户ID")
    version = Column(Integer, nullable=False, default=1, comment="版本号，从 1 递增")

    #: 与前端 settings 同构的配置子集（profiles / activeProfileId / customProviders …），
    #: 其中每个 profile 的 apiKey 恒为空字符串
    settings_json = Column(Text, nullable=False, comment="配置文档 JSON（MEDIUMTEXT，apiKey 置空）")
    #: {profileId: key_version}，服务端内部用，不下发前端
    secrets_map_json = Column(Text, nullable=True, comment="profile → Key 版本映射")
    #: 允许普通用户使用的业务能力（画幅/尺寸/质量/张数/格式/压缩率）
    capabilities_json = Column(Text, nullable=True, comment="capabilities 白名单 JSON")

    updated_by = Column(Integer, nullable=True, comment="最后保存人用户ID")

    __table_args__ = (
        UniqueConstraint("tenant_id", "version", name="uk_ai_studio_settings_version"),
    )


class AIStudioProfileSecret(BaseModel):
    """按 profile + key_version 保存的 API Key 密文。

    Key 轮换 = 新增一条 key_version，旧记录保留到 `retain_until`：
    已创建的任务用旧版本 Key 跑完，过期后由清理任务回收。
    """

    __tablename__ = "ai_studio_profile_secrets"

    id = Column(Integer, primary_key=True, index=True, comment="主键")
    tenant_id = Column(Integer, nullable=False, default=0, index=True, comment="租户ID")
    profile_id = Column(String(64), nullable=False, comment="前端 ApiProfile.id")
    key_version = Column(Integer, nullable=False, default=1, comment="该 profile 的 Key 版本")

    ciphertext = Column(String(1024), nullable=False, comment="API Key 密文（enc:v1:）")
    key_hint = Column(String(16), nullable=True, comment="尾号提示 ****abcd")
    retain_until = Column(DateTime, nullable=True, comment="保留截止时间（过期且无引用可删）")

    __table_args__ = (
        UniqueConstraint(
            "tenant_id", "profile_id", "key_version",
            name="uk_ai_studio_profile_secret",
        ),
    )


class AIStudioSettingsEvent(BaseModel):
    """配置保存 / 查看明文 / 测试连接的审计流水（不含任何密钥内容）。"""

    __tablename__ = "ai_studio_settings_events"

    id = Column(Integer, primary_key=True, index=True, comment="主键")
    tenant_id = Column(Integer, nullable=False, default=0, index=True, comment="租户ID")
    action = Column(String(32), nullable=False, comment="save/reveal/test/delete")
    version = Column(Integer, nullable=True, comment="相关版本号")
    profile_id = Column(String(64), nullable=True, comment="相关 profile（可空）")
    actor_id = Column(Integer, nullable=True, comment="操作人用户ID")
    detail = Column(String(255), nullable=True, comment="补充说明（不含密钥）")

    __table_args__ = (
        Index("idx_ai_studio_settings_event", "tenant_id", "action", "created_at"),
    )
