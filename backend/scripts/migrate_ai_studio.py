"""迁移脚本：图片工作台持久化三表（ai_studio_projects / ai_studio_tasks / ai_studio_assets）

背景：图片工作台（amazon-image-studio 子应用）原本把任务、图片、策划会话全部存在
浏览器 IndexedDB，换电脑即丢、多人不可见。本次把这三类数据迁到 MySQL，
图片字节存 TOS，库里只留 URL。

设计要点：
- 与 ai_image_tasks（AI 生图 / ComfyUI）完全隔离，表名统一 ai_studio_ 前缀
- payload 列存前端对象原文 JSON，用 MEDIUMTEXT（16MB）；TEXT 只有 65535 字节，
  前端 TaskRecord.rawResponsePayload 可能超限，会静默截断
- 唯一键都带 tenant_id，client_* 是前端 id（任务 uuid / 图片 dataUrl sha256）

幂等：表已存在则跳过建表，只补缺失索引；纯 DDL，不 UPDATE 任何数据。

用法：
    cd backend && python scripts/migrate_ai_studio.py
"""
import sys
import os

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.stdout.reconfigure(encoding="utf-8")

from database.database import engine  # noqa: E402
from sqlalchemy import text  # noqa: E402

DDL_PROJECTS = """
CREATE TABLE IF NOT EXISTS ai_studio_projects (
  id INT AUTO_INCREMENT PRIMARY KEY,
  tenant_id INT NOT NULL DEFAULT 0 COMMENT '租户ID',
  user_id INT NOT NULL COMMENT '所属用户ID',
  client_id VARCHAR(64) NOT NULL COMMENT '前端会话ID（AmazonPlannerSession.id）',
  title VARCHAR(255) NULL COMMENT '标题（商品名/品类）',
  product_code VARCHAR(64) NULL COMMENT '关联产品编码（可空）',
  payload MEDIUMTEXT NULL COMMENT '会话原文 JSON',
  created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP COMMENT '创建时间',
  updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP COMMENT '更新时间',
  deleted_at DATETIME NULL COMMENT '删除时间',
  UNIQUE KEY uk_ai_studio_project_client (tenant_id, client_id),
  KEY idx_ai_studio_project_owner (tenant_id, user_id, updated_at),
  KEY ix_ai_studio_projects_user_id (user_id),
  KEY ix_ai_studio_projects_product_code (product_code)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='图片工作台-策划会话'
"""

DDL_TASKS = """
CREATE TABLE IF NOT EXISTS ai_studio_tasks (
  id INT AUTO_INCREMENT PRIMARY KEY,
  tenant_id INT NOT NULL DEFAULT 0 COMMENT '租户ID',
  user_id INT NOT NULL COMMENT '所属用户ID',
  project_id INT NULL COMMENT '所属策划会话主键',
  client_id VARCHAR(64) NOT NULL COMMENT '前端任务ID（TaskRecord.id）',
  workflow VARCHAR(32) NULL COMMENT 'amazon-listing/amazon-aplus/seedream-edit/gallery/agent',
  status VARCHAR(16) NULL COMMENT 'running/done/error',
  prompt TEXT NULL COMMENT '提示词（冗余列）',
  product_code VARCHAR(64) NULL COMMENT '关联产品编码（可空）',
  input_ids TEXT NULL COMMENT '输入图 client_key 列表 JSON',
  output_ids TEXT NULL COMMENT '输出图 client_key 列表 JSON',
  payload MEDIUMTEXT NULL COMMENT 'TaskRecord 原文 JSON',
  finished_at DATETIME NULL COMMENT '完成时间',
  created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP COMMENT '创建时间',
  updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP COMMENT '更新时间',
  deleted_at DATETIME NULL COMMENT '删除时间',
  UNIQUE KEY uk_ai_studio_task_client (tenant_id, client_id),
  KEY idx_ai_studio_task_owner (tenant_id, user_id, created_at),
  KEY ix_ai_studio_tasks_project_id (project_id),
  KEY ix_ai_studio_tasks_workflow (workflow),
  KEY ix_ai_studio_tasks_status (status),
  KEY ix_ai_studio_tasks_product_code (product_code)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='图片工作台-生成任务'
"""

DDL_ASSETS = """
CREATE TABLE IF NOT EXISTS ai_studio_assets (
  id INT AUTO_INCREMENT PRIMARY KEY,
  tenant_id INT NOT NULL DEFAULT 0 COMMENT '租户ID',
  user_id INT NOT NULL COMMENT '上传用户ID',
  client_key VARCHAR(64) NOT NULL COMMENT '前端图片ID（dataUrl 的 sha256）',
  url VARCHAR(512) NOT NULL COMMENT 'TOS 公网地址',
  thumb_url VARCHAR(640) NULL COMMENT '缩略图地址（x-tos-process）',
  object_key VARCHAR(512) NULL COMMENT 'TOS 对象 key（清理用）',
  width INT NULL COMMENT '像素宽',
  height INT NULL COMMENT '像素高',
  source VARCHAR(16) NULL DEFAULT 'upload' COMMENT 'upload/generated/mask',
  bytes INT NULL COMMENT '文件大小',
  mime VARCHAR(64) NULL COMMENT 'MIME',
  created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP COMMENT '创建时间',
  updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP COMMENT '更新时间',
  deleted_at DATETIME NULL COMMENT '删除时间',
  UNIQUE KEY uk_ai_studio_asset_user_client (tenant_id, user_id, client_key),
  KEY idx_ai_studio_asset_owner (tenant_id, user_id, created_at)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='图片工作台-图片资产'
"""

DDL_SERVER_CONFIG = """
CREATE TABLE IF NOT EXISTS ai_studio_server_config (
  id INT AUTO_INCREMENT PRIMARY KEY,
  tenant_id INT NOT NULL DEFAULT 0 COMMENT '租户ID',
  slot VARCHAR(32) NOT NULL DEFAULT 'image' COMMENT '用途槽位：image/planner/editor',
  provider VARCHAR(32) NOT NULL COMMENT 'openai/volcengine/deepseek/relay',
  base_url VARCHAR(255) NOT NULL DEFAULT '' COMMENT '上游根地址（不含 /v1）',
  api_key VARCHAR(512) NULL COMMENT '上游 API Key（仅服务端使用）',
  model VARCHAR(128) NOT NULL DEFAULT '' COMMENT '该用途默认模型（可空）',
  updated_by INT NULL COMMENT '最后修改人',
  created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP COMMENT '创建时间',
  updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP COMMENT '更新时间',
  deleted_at DATETIME NULL COMMENT '删除时间',
  UNIQUE KEY uk_ai_studio_server_slot (tenant_id, slot)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='图片工作台-服务端密钥配置'
"""

TABLES = [
    ("ai_studio_projects", DDL_PROJECTS),
    ("ai_studio_tasks", DDL_TASKS),
    ("ai_studio_assets", DDL_ASSETS),
    ("ai_studio_server_config", DDL_SERVER_CONFIG),
]


def main() -> None:
    with engine.connect() as conn:
        db_name = conn.execute(text("SELECT DATABASE()")).scalar()
        print(f"[迁移] 目标库: {db_name}")
        if db_name != "bxhs_ai_assistance":
            print(f"[迁移] 注意：当前库不是 bxhs_ai_assistance（{db_name}）")

        for table, ddl in TABLES:
            exists = conn.execute(text(
                "SELECT COUNT(*) FROM information_schema.tables "
                "WHERE table_schema = DATABASE() AND table_name = :t"
            ), {"t": table}).scalar()
            if exists:
                print(f"[跳过] {table} 已存在")
            else:
                conn.execute(text(ddl))
                print(f"[建表] {table} 完成")
            conn.commit()

        # 唯一键修正（2026-12-03）：assets 原来按 (tenant_id, client_key) 唯一，
        # 但 client_key 是图片内容哈希——两个人上传同一张图会抢同一行，
        # 后上传者读不到自己的记录（详情页 404）。改为带 user_id 的唯一键。
        idx_rows = conn.execute(text("SHOW INDEX FROM ai_studio_assets")).fetchall()
        idx_names = {r[2] for r in idx_rows}
        if "uk_ai_studio_asset_client" in idx_names:
            conn.execute(text(
                "ALTER TABLE ai_studio_assets "
                "DROP INDEX uk_ai_studio_asset_client, "
                "ADD UNIQUE KEY uk_ai_studio_asset_user_client (tenant_id, user_id, client_key)"
            ))
            conn.commit()
            print("[改键] ai_studio_assets 唯一键改为 (tenant_id, user_id, client_key)")
        elif "uk_ai_studio_asset_user_client" not in idx_names:
            conn.execute(text(
                "ALTER TABLE ai_studio_assets "
                "ADD UNIQUE KEY uk_ai_studio_asset_user_client (tenant_id, user_id, client_key)"
            ))
            conn.commit()
            print("[补键] ai_studio_assets 补建 (tenant_id, user_id, client_key)")

        # 托管配置改「按用途」存（2026-12-04）：原来唯一键是 (tenant_id, provider)，
        # 一个提供方只能存一套 base_url/key → 图片生成与 AI 策划若用不同上游/不同 Key
        # 会互相覆盖。改为 (tenant_id, slot)，slot = image/planner/editor。
        cfg_cols = {c[0] for c in conn.execute(text("SHOW COLUMNS FROM ai_studio_server_config")).fetchall()}
        if "slot" not in cfg_cols:
            conn.execute(text(
                "ALTER TABLE ai_studio_server_config "
                "ADD COLUMN slot VARCHAR(32) NOT NULL DEFAULT 'image' "
                "COMMENT '用途槽位：image/planner/editor' AFTER tenant_id"
            ))
            conn.commit()
            print("[加列] ai_studio_server_config.slot")
        if "model" not in cfg_cols:
            conn.execute(text(
                "ALTER TABLE ai_studio_server_config "
                "ADD COLUMN model VARCHAR(128) NOT NULL DEFAULT '' "
                "COMMENT '该用途默认模型（可空）' AFTER api_key"
            ))
            conn.commit()
            print("[加列] ai_studio_server_config.model")

        cfg_idx = {r[2] for r in conn.execute(text("SHOW INDEX FROM ai_studio_server_config")).fetchall()}
        if "uk_ai_studio_server_slot" not in cfg_idx:
            if "uk_ai_studio_server_provider" in cfg_idx:
                conn.execute(text(
                    "ALTER TABLE ai_studio_server_config "
                    "DROP INDEX uk_ai_studio_server_provider, "
                    "ADD UNIQUE KEY uk_ai_studio_server_slot (tenant_id, slot)"
                ))
                print("[改键] ai_studio_server_config → (tenant_id, slot)")
            else:
                conn.execute(text(
                    "ALTER TABLE ai_studio_server_config "
                    "ADD UNIQUE KEY uk_ai_studio_server_slot (tenant_id, slot)"
                ))
                print("[补键] ai_studio_server_config → (tenant_id, slot)")
            conn.commit()

        # 校验：列数 + 唯一键 + payload 列类型必须是 mediumtext
        for table, _ in TABLES:
            cols = conn.execute(text(f"SHOW COLUMNS FROM {table}")).fetchall()
            names = {c[0]: c[1] for c in cols}
            idx = conn.execute(text(f"SHOW INDEX FROM {table}")).fetchall()
            uniques = sorted({r[2] for r in idx if r[1] == 0})
            print(f"[校验] {table}: 列数={len(names)} 唯一键={uniques}")
            if "payload" in names:
                print(f"        payload 类型={names['payload']}")
            if "client_key" in names or "client_id" in names:
                pass

        rows = conn.execute(text(
            "SELECT table_name, table_rows FROM information_schema.tables "
            "WHERE table_schema = DATABASE() AND table_name LIKE 'ai_studio_%'"
        )).fetchall()
        for name, n in rows:
            print(f"[现状] {name} 行数≈{n}")


if __name__ == "__main__":
    main()
