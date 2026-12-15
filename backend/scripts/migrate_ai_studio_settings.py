"""迁移脚本：图片工作台「设置」服务端持久化 —— 纯新增表，可回滚。

新增：
  ai_studio_settings            租户级整份 settings 文档，按 (tenant_id, version) append-only
  ai_studio_profile_secrets     按 (profile_id, key_version) 保存的 API Key 密文
  ai_studio_settings_events     保存 / 查看明文 / 测试连接的审计流水

幂等：CREATE TABLE IF NOT EXISTS + 列/唯一键校验；不 ALTER 任何既有表，不动任何既有数据。
回滚：DROP TABLE ai_studio_settings_events;
      DROP TABLE ai_studio_profile_secrets;
      DROP TABLE ai_studio_settings;
      （三张都是新增表，删除不影响现有生图链路与 P0 配置表）

用法：
    cd backend && python scripts/migrate_ai_studio_settings.py
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.stdout.reconfigure(encoding="utf-8")

from database.database import engine  # noqa: E402
from sqlalchemy import text  # noqa: E402

DDL_SETTINGS = """
CREATE TABLE IF NOT EXISTS ai_studio_settings (
  id INT AUTO_INCREMENT PRIMARY KEY,
  tenant_id INT NOT NULL DEFAULT 0 COMMENT '租户ID',
  version INT NOT NULL DEFAULT 1 COMMENT '版本号，从1递增',
  settings_json MEDIUMTEXT NOT NULL COMMENT '配置文档JSON（与前端settings同构，apiKey置空）',
  secrets_map_json TEXT NULL COMMENT 'profileId → key_version 映射（不下发）',
  capabilities_json TEXT NULL COMMENT '普通用户可用业务能力',
  updated_by INT NULL COMMENT '最后保存人',
  created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  deleted_at DATETIME NULL,
  UNIQUE KEY uk_ai_studio_settings_version (tenant_id, version)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='图片工作台-租户设置（版本化）'
"""

DDL_SECRETS = """
CREATE TABLE IF NOT EXISTS ai_studio_profile_secrets (
  id INT AUTO_INCREMENT PRIMARY KEY,
  tenant_id INT NOT NULL DEFAULT 0 COMMENT '租户ID',
  profile_id VARCHAR(64) NOT NULL COMMENT '前端ApiProfile.id',
  key_version INT NOT NULL DEFAULT 1 COMMENT '该profile的Key版本',
  ciphertext VARCHAR(1024) NOT NULL COMMENT 'API Key密文（enc:v1:）',
  key_hint VARCHAR(16) NULL COMMENT '尾号提示',
  retain_until DATETIME NULL COMMENT '保留截止时间',
  created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  deleted_at DATETIME NULL,
  UNIQUE KEY uk_ai_studio_profile_secret (tenant_id, profile_id, key_version),
  KEY idx_ai_studio_secret_profile (tenant_id, profile_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='图片工作台-配置Key密文（按版本）'
"""

DDL_EVENTS = """
CREATE TABLE IF NOT EXISTS ai_studio_settings_events (
  id INT AUTO_INCREMENT PRIMARY KEY,
  tenant_id INT NOT NULL DEFAULT 0 COMMENT '租户ID',
  action VARCHAR(32) NOT NULL COMMENT 'save/reveal/test/delete',
  version INT NULL COMMENT '相关版本号',
  profile_id VARCHAR(64) NULL COMMENT '相关profile',
  actor_id INT NULL COMMENT '操作人',
  detail VARCHAR(255) NULL COMMENT '补充说明（不含密钥）',
  created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  deleted_at DATETIME NULL,
  KEY idx_ai_studio_settings_event (tenant_id, action, created_at)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='图片工作台-设置审计流水'
"""

TABLES = [
    ("ai_studio_settings", DDL_SETTINGS),
    ("ai_studio_profile_secrets", DDL_SECRETS),
    ("ai_studio_settings_events", DDL_EVENTS),
]

REQUIRED_COLUMNS = {
    "ai_studio_settings": ("tenant_id", "version", "settings_json", "secrets_map_json",
                           "capabilities_json", "updated_by"),
    "ai_studio_profile_secrets": ("tenant_id", "profile_id", "key_version",
                                  "ciphertext", "key_hint", "retain_until"),
    "ai_studio_settings_events": ("tenant_id", "action", "version", "profile_id",
                                  "actor_id", "detail"),
}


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
            col_map = {c[0]: c[1] for c in cols}
            missing = [c for c in REQUIRED_COLUMNS[table] if c not in col_map]
            print(f"[校验] {table}: 列数={len(cols)} 唯一键={uniques or '无'}"
                  f" 缺失列={missing or '无'}")
            if table == "ai_studio_settings":
                # settings_json 必须是 MEDIUMTEXT：租户级文档会随 profile/Manifest 增长
                print(f"        settings_json 类型={col_map.get('settings_json')}")

        print("[校验] 版本唯一性（同一租户不应出现重复版本）")
        dup = conn.execute(text(
            "SELECT tenant_id, version, COUNT(*) c FROM ai_studio_settings "
            "WHERE deleted_at IS NULL GROUP BY tenant_id, version HAVING c > 1"
        )).fetchall()
        print(f"        重复版本: {'无' if not dup else dup}")

        for name, _ in TABLES:
            n = conn.execute(text(f"SELECT COUNT(*) FROM {name}")).scalar()
            print(f"[现状] {name} 行数={n}")


if __name__ == "__main__":
    main()
