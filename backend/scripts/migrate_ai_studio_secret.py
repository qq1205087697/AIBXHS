"""迁移脚本：把 ai_studio_server_config.api_key 从明文改为加密存储（enc:v1:）。

背景：该列原先是明文 API Key，库被导出即泄露。现在写入走 Fernet（密钥由 SECRET_KEY 派生），
本脚本负责：
  1. 把列宽从 512 扩到 1024（密文比明文长约 1.4 倍 + 头部）
  2. 把存量明文行加密（幂等：已有 enc:v1: 前缀的行跳过）

注意：
- 依赖 `services.secret_cipher`，密钥由当前 .env 的 SECRET_KEY 派生。
  **换 SECRET_KEY 前必须先把本表解密回明文**，否则旧密文永久失效。
- 幂等：可重复执行；只 SELECT + UPDATE 本表 api_key 列，不触碰其他表。

用法：
    cd backend && python scripts/migrate_ai_studio_secret.py
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.stdout.reconfigure(encoding="utf-8")

from database.database import engine  # noqa: E402
from services.secret_cipher import PREFIX, decrypt_secret, encrypt_secret  # noqa: E402
from sqlalchemy import text  # noqa: E402


def main() -> None:
    with engine.connect() as conn:
        db_name = conn.execute(text("SELECT DATABASE()")).scalar()
        print(f"[迁移] 目标库: {db_name}")

        col = conn.execute(text(
            "SELECT CHARACTER_MAXIMUM_LENGTH FROM information_schema.columns "
            "WHERE table_schema = DATABASE() AND table_name = 'ai_studio_server_config' "
            "AND column_name = 'api_key'"
        )).scalar()
        if col is None:
            print("[跳过] 表或列不存在，先跑 migrate_ai_studio.py")
            return
        print(f"[现状] api_key 列宽 = {col}")

        if int(col) < 1024:
            conn.execute(text(
                "ALTER TABLE ai_studio_server_config "
                "MODIFY COLUMN api_key VARCHAR(1024) NULL COMMENT '上游 API Key（enc:v1: 密文，仅服务端使用）'"
            ))
            conn.commit()
            print("[扩列] api_key → VARCHAR(1024)")

        rows = conn.execute(text(
            "SELECT id, api_key FROM ai_studio_server_config "
            "WHERE api_key IS NOT NULL AND api_key <> ''"
        )).fetchall()

        plain_rows = [(rid, key) for rid, key in rows if not str(key).startswith(PREFIX)]
        print(f"[现状] 共 {len(rows)} 行有值，其中明文 {len(plain_rows)} 行")

        done = 0
        failed = 0
        for rid, key in plain_rows:
            try:
                # 先自检一次：能加能解才算安全，避免写进去解不开
                cipher = encrypt_secret(key)
                if decrypt_secret(cipher) != key.strip():
                    raise ValueError("加解密自检不一致")
                conn.execute(
                    text("UPDATE ai_studio_server_config SET api_key = :k WHERE id = :id"),
                    {"k": cipher, "id": rid},
                )
                conn.commit()
                done += 1
                print(f"  [加密] id={rid} 明文{len(str(key))}字符 → 密文{len(cipher)}字符")
            except Exception as e:  # noqa: BLE001 单行失败不阻断，最后汇总
                conn.rollback()
                failed += 1
                print(f"  [失败] id={rid}: {e}")

        # 校验：不应再有明文行；密文都能解开
        left = conn.execute(text(
            "SELECT COUNT(*) FROM ai_studio_server_config "
            "WHERE api_key IS NOT NULL AND api_key <> '' AND api_key NOT LIKE 'enc:v1:%'"
        )).scalar()
        print(f"[校验] 剩余明文行 = {left}；本次加密 {done} 行，失败 {failed} 行")
        if left:
            print("[警告] 仍有明文行，需人工处理（见上方失败原因）")


if __name__ == "__main__":
    main()
