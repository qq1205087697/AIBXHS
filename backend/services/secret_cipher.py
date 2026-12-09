"""密钥列加解密（Fernet，密钥由 SECRET_KEY 派生）。

背景：`ai_studio_server_config.api_key` 原先以明文入库，一旦库被导出/脱库，
上游 Key 直接泄露。这里在不改变调用方语义的前提下做透明加密：

- 写入统一加密，密文带 `enc:v1:` 前缀，便于识别与轮换算法
- 读取兼容历史明文（无前缀原样返回），所以迁移可以分批/幂等
- 解密失败（SECRET_KEY 被换掉、密文损坏）返回空串而不是抛异常，
  由上层当作"未配置"处理——不能因为一条脏数据把整个设置页/代理打挂

密钥派生：sha256(SECRET_KEY) → urlsafe_b64 作为 Fernet key。
**换 SECRET_KEY 会导致旧密文全部失效**：换之前必须先把数据解密回明文（或保留旧 KEY）。
"""
import base64
import hashlib
import logging
from functools import lru_cache
from typing import Optional

from cryptography.fernet import Fernet, InvalidToken

from config import get_settings

logger = logging.getLogger(__name__)

PREFIX = "enc:v1:"
#: 明文 Key 上限 400 字符时密文约 1.4 倍 + 头部，列宽留 1024
MAX_PLAIN_LEN = 400


@lru_cache(maxsize=1)
def _fernet() -> Fernet:
    seed = (get_settings().SECRET_KEY or "aibxhs-local-fallback").encode("utf-8")
    return Fernet(base64.urlsafe_b64encode(hashlib.sha256(seed).digest()))


def is_encrypted(value: Optional[str]) -> bool:
    return bool(value) and str(value).startswith(PREFIX)


def encrypt_secret(plain: Optional[str]) -> str:
    """空值返回空串（表示"未设置"），非空则返回带前缀的密文。"""
    text = (plain or "").strip()
    if not text:
        return ""
    if is_encrypted(text):
        return text
    if len(text) > MAX_PLAIN_LEN:
        raise ValueError(f"密钥过长（>{MAX_PLAIN_LEN} 字符）")
    token = _fernet().encrypt(text.encode("utf-8")).decode("ascii")
    return f"{PREFIX}{token}"


def decrypt_secret(value: Optional[str]) -> str:
    """密文→明文；历史明文原样返回；解密失败返回空串并告警。"""
    text = (value or "").strip()
    if not text:
        return ""
    if not is_encrypted(text):
        return text
    try:
        return _fernet().decrypt(text[len(PREFIX):].encode("ascii")).decode("utf-8")
    except (InvalidToken, ValueError, UnicodeDecodeError) as e:
        logger.warning("[密钥] 解密失败（SECRET_KEY 是否变更？）: %s", e)
        return ""
