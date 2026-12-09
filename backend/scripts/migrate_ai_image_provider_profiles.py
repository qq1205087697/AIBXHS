"""迁移脚本：企业统一 AI 配置中心（P0）—— 纯新增表，可回滚。

新增：
  ai_image_provider_profiles        按 tenant_id + slot + version 版本化的完整 Profile 快照
  ai_image_provider_profile_events  发布/切换/停用/删除的审计流水

幂等：CREATE TABLE IF NOT EXISTS + 列/索引校验；不 ALTER 任何既有表，不动任何既有数据。
回滚：DROP TABLE ai_image_provider_profile_events; DROP TABLE ai_image_provider_profiles;
      （两张表都是新增，删除不影响现有生图链路）

用法：
    cd backend && python scripts/migrate_ai_image_provider_profiles.py
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.stdout.reconfigure(encoding="utf-8")

from database.database import engine  # noqa: E402
from sqlalchemy import text  # noqa: E402

DDL_PROFILES = """
CREATE TABLE IF NOT EXISTS ai_image_provider_profiles (
  id INT AUTO_INCREMENT PRIMARY KEY,
  tenant_id INT NOT NULL DEFAULT 0 COMMENT '租户ID',
  slot VARCHAR(32) NOT NULL COMMENT '用途：generation/planning/editing',
  version INT NOT NULL DEFAULT 1 COMMENT '该用途的版本号',
  profile_json MEDIUMTEXT NOT NULL COMMENT '完整ApiProfile（不含apiKey）',
  custom_providers_json MEDIUMTEXT NULL COMMENT 'customProviders Manifest',
  capabilities_json TEXT NULL COMMENT '开放给普通用户的业务能力',
  api_key_ciphertext VARCHAR(1024) NULL COMMENT 'API Key密文（enc:v1:）',
  key_hint VARCHAR(16) NULL COMMENT 'Key尾号提示',
  key_retain_until DATETIME NULL COMMENT '该版本Key保留截止',
  is_active TINYINT NOT NULL DEFAULT 0 COMMENT '是否生效',
  active_key VARCHAR(32) NULL COMMENT '生效标记=slot，非生效为NULL',
  published_by INT NULL COMMENT '发布人',
  published_at DATETIME NULL COMMENT '发布时间',
  created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  deleted_at DATETIME NULL,
  UNIQUE KEY uk_ai_provider_profile_version (tenant_id, slot, version),
  UNIQUE KEY uk_ai_provider_profile_active (tenant_id, active_key),
  KEY idx_ai_provider_profile_slot (tenant_id, slot, is_active)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='企业统一AI配置-版本快照'
"""

DDL_EVENTS = """
CREATE TABLE IF NOT EXISTS ai_image_provider_profile_events (
  id INT AUTO_INCREMENT PRIMARY KEY,
  tenant_id INT NOT NULL DEFAULT 0 COMMENT '租户ID',
  slot VARCHAR(32) NOT NULL COMMENT '用途',
  version INT NOT NULL COMMENT '版本号',
  action VARCHAR(32) NOT NULL COMMENT 'publish/activate/deactivate/delete',
  actor_id INT NULL COMMENT '操作人',
  detail VARCHAR(255) NULL COMMENT '补充说明（不含密钥）',
  created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  deleted_at DATETIME NULL,
  KEY idx_ai_provider_profile_event (tenant_id, slot, created_at)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='企业统一AI配置-操作流水'
"""

TABLES = [
    ("ai_image_provider_profiles", DDL_PROFILES),
    ("ai_image_provider_profile_events", DDL_EVENTS),
]


def main() -> None:
    with engine.connect() as conn:
        db_name = conn.execute(text("SELECT DATABASE()")).scalar()
        print(f"[迁移] 目标库: {db_name}")

        for table, ddl in TABLES:
            exists = conn.execute(text(
                "SELECT COUNT(*) FROM information_schema.tables "
                "WHERE table_schema = DATABASE() AND table_name = :t"
            ), {"t": table}).scalar()
            if exists:
                print(f"[跳过] {table} 已存在")
            else:
                conn.execute(text(ddl))
                conn.commit()
                print(f"[建表] {table} 完成")

        for table, _ in TABLES:
            cols = conn.execute(text(f"SHOW COLUMNS FROM {table}")).fetchall()
            idx = conn.execute(text(f"SHOW INDEX FROM {table}")).fetchall()
            uniques = sorted({r[2] for r in idx if r[1] == 0})
            print(f"[校验] {table}: 列数={len(cols)} 唯一键={uniques}")
            if table == "ai_image_provider_profiles":
                col_map = {c[0]: c[1] for c in cols}
                for need in ("tenant_id", "slot", "version", "profile_json",
                             "api_key_ciphertext", "active_key", "is_active"):
                    if need not in col_map:
                        print(f"  [缺失] 列 {need}")

        # 关键约束自检：同一 tenant 同一 slot 只能有一个 active
        dup = conn.execute(text(
            "SELECT tenant_id, COUNT(*) c FROM ai_image_provider_profiles "
            "WHERE active_key IS NOT NULL AND deleted_at IS NULL "
            "GROUP BY tenant_id, active_key HAVING c > 1"
        )).fetchall()
        print(f"[校验] 重复生效配置: {'无' if not dup else dup}")

        rows = conn.execute(text(
            "SELECT table_name, table_rows FROM information_schema.tables "
            "WHERE table_schema = DATABASE() AND table_name LIKE 'ai_image_provider%'"
        )).fetchall()
        for name, n in rows:
            print(f"[现状] {name} 行数≈{n}")


if __name__ == "__main__":
    main()
