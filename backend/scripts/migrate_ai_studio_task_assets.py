"""迁移脚本：任务-图片多对多关联表 ai_studio_task_assets

背景（2026-12-04 决策）：
原设计里任务与图片的关系只存在 ai_studio_tasks.output_ids / input_ids 两个 JSON 列里，
图片资产表 ai_studio_assets 完全没有任务归属。这带来三个问题：
1. 从图片反查"它在哪些任务里被用过"要全表扫 JSON，无法走索引；
2. 一张图被多个任务复用（参考图、重生成）时，JSON 列无法表达多对多；
3. 资产被删除/迁移时无法判断是否仍被历史任务引用。

本迁移新增关联表，与 JSON 列并存（JSON 列保留，作为兼容映射，暂不淘汰）：

    ai_studio_task_assets(task_id, client_key, role, sort_order)

role 取值：output / input / reference / edit_source / mask
唯一键 UNIQUE(task_id, client_key, role) —— 同内容图片可被多任务复用，
但同一任务同一角色下同一张图只记一次（幂等写入的基础）。

设计要点：
- task_id 指向 ai_studio_tasks.id（内部主键），不是前端 client_id；
  同时冗余 task_client_id，让前端/回填脚本不必须 join 任务表。
- 冗余 tenant_id / user_id（= 任务所有者），资产可见性按任务归属判定：
  用户 B 引用用户 A 的图，只能在 B 自己的任务上下文里看到，不获得 A 的图库。
- 不删除、不修改 ai_studio_assets 任何已有列（user_id 仍是"上传者"）。

幂等：建表用 IF NOT EXISTS；索引缺失才补；备份表存在则跳过。纯 DDL，不 UPDATE 业务数据。

用法：
    cd backend && python scripts/migrate_ai_studio_task_assets.py
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.stdout.reconfigure(encoding="utf-8")

from database.database import engine  # noqa: E402
from sqlalchemy import text  # noqa: E402

BACKUP_SUFFIX = "_bak_taskassets_20261204"

DDL_TASK_ASSETS = """
CREATE TABLE IF NOT EXISTS ai_studio_task_assets (
  id INT AUTO_INCREMENT PRIMARY KEY,
  tenant_id INT NOT NULL DEFAULT 0 COMMENT '租户ID（冗余自任务）',
  user_id INT NOT NULL COMMENT '任务所有者ID（冗余自任务，用于按人过滤）',
  task_id INT NOT NULL COMMENT '任务主键 ai_studio_tasks.id',
  task_client_id VARCHAR(64) NOT NULL COMMENT '前端任务ID（TaskRecord.id，冗余便于直查）',
  client_key VARCHAR(64) NOT NULL COMMENT '图片资产ID ai_studio_assets.client_key',
  role VARCHAR(16) NOT NULL COMMENT '角色：output/input/reference/edit_source/mask',
  sort_order INT NOT NULL DEFAULT 0 COMMENT '同角色内顺序（对应 outputImages 下标等）',
  created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP COMMENT '创建时间',
  updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP COMMENT '更新时间',
  deleted_at DATETIME NULL COMMENT '删除时间',
  UNIQUE KEY uk_ai_studio_task_asset (task_id, client_key, role),
  KEY idx_ai_studio_ta_task (task_id, role, sort_order),
  KEY idx_ai_studio_ta_asset (tenant_id, client_key, role),
  KEY idx_ai_studio_ta_owner (tenant_id, user_id, created_at),
  KEY idx_ai_studio_ta_client_task (tenant_id, task_client_id, role)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='图片工作台-任务与图片资产关联（多对多）'
"""


def _table_exists(conn, table: str) -> bool:
    return bool(conn.execute(text(
        "SELECT COUNT(*) FROM information_schema.tables "
        "WHERE table_schema = DATABASE() AND table_name = :t"
    ), {"t": table}).scalar())


def _backup(conn, table: str) -> str:
    """建一份快照表。MySQL 5.7 的 CREATE TABLE ... AS SELECT 不支持 IF NOT EXISTS，
    所以先查存在性。只做一次性快照，不随源表更新。"""
    bak = f"{table}{BACKUP_SUFFIX}"
    if _table_exists(conn, bak):
        rows = conn.execute(text(f"SELECT COUNT(*) FROM `{bak}`")).scalar()
        print(f"[备份-跳过] {bak} 已存在（{rows} 行快照保持不变）")
        return bak
    if not _table_exists(conn, table):
        print(f"[备份-跳过] {table} 不存在，无需备份")
        return ""
    conn.execute(text(f"CREATE TABLE `{bak}` AS SELECT * FROM `{table}`"))
    conn.commit()
    rows = conn.execute(text(f"SELECT COUNT(*) FROM `{bak}`")).scalar()
    print(f"[备份-完成] {bak}（{rows} 行）")
    return bak


def main() -> None:
    with engine.connect() as conn:
        db_name = conn.execute(text("SELECT DATABASE()")).scalar()
        print(f"[迁移] 目标库: {db_name}")

        # 1) 先备份，再动结构。备份的是"回填前"的状态，回填脚本还会各自再校验。
        _backup(conn, "ai_studio_assets")
        _backup(conn, "ai_studio_tasks")

        # 2) 建关联表
        if _table_exists(conn, "ai_studio_task_assets"):
            print("[跳过] ai_studio_task_assets 已存在")
        else:
            conn.execute(text(DDL_TASK_ASSETS))
            conn.commit()
            print("[建表] ai_studio_task_assets 完成")

        # 3) 校验唯一键与索引齐不齐（防止有人手改过表）
        rows = conn.execute(text("SHOW INDEX FROM ai_studio_task_assets")).fetchall()
        names = {r[2] for r in rows}
        want = {
            "uk_ai_studio_task_asset": (
                "ALTER TABLE ai_studio_task_assets "
                "ADD UNIQUE KEY uk_ai_studio_task_asset (task_id, client_key, role)"
            ),
            "idx_ai_studio_ta_task": (
                "ALTER TABLE ai_studio_task_assets "
                "ADD KEY idx_ai_studio_ta_task (task_id, role, sort_order)"
            ),
            "idx_ai_studio_ta_asset": (
                "ALTER TABLE ai_studio_task_assets "
                "ADD KEY idx_ai_studio_ta_asset (tenant_id, client_key, role)"
            ),
            "idx_ai_studio_ta_owner": (
                "ALTER TABLE ai_studio_task_assets "
                "ADD KEY idx_ai_studio_ta_owner (tenant_id, user_id, created_at)"
            ),
            "idx_ai_studio_ta_client_task": (
                "ALTER TABLE ai_studio_task_assets "
                "ADD KEY idx_ai_studio_ta_client_task (tenant_id, task_client_id, role)"
            ),
        }
        for name, ddl in want.items():
            if name in names:
                continue
            conn.execute(text(ddl))
            conn.commit()
            print(f"[补索引] {name}")

        # 4) 最终校验输出
        cols = conn.execute(text("SHOW COLUMNS FROM ai_studio_task_assets")).fetchall()
        print("[校验] 列:", ", ".join(c[0] for c in cols))
        rows = conn.execute(text("SHOW INDEX FROM ai_studio_task_assets")).fetchall()
        print("[校验] 索引:", ", ".join(sorted({r[2] for r in rows})))
        cnt = conn.execute(text("SELECT COUNT(*) FROM ai_studio_task_assets")).scalar()
        print(f"[校验] 当前关联行数: {cnt}")


if __name__ == "__main__":
    main()
