"""企业统一 AI 配置（P0）纯函数测试：字段校验、Manifest 校验、capabilities 白名单、企业模式灰度。

不触网、不写库，可直接跑：
    cd backend && python -m pytest tests/test_ai_provider_config.py -q
"""
import os
import sys
from types import SimpleNamespace

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from services import ai_provider_config_service as S  # noqa: E402


def _profile(**over):
    base = {
        "provider": "openai",
        "baseUrl": "https://api.openlux.ai/v1",
        "model": "gpt-image-2.5-sunburst-c",
        "apiMode": "images",
        "timeout": 600,
        "codexCli": False,
        "apiProxy": False,
    }
    base.update(over)
    return base


# ---------------------------------------------------------------- Profile 校验

def test_profile_ok_and_defaults_filled():
    clean, warnings = S.validate_profile(_profile())
    assert clean["provider"] == "openai"
    assert clean["baseUrl"] == "https://api.openlux.ai/v1"
    assert clean["responseFormatB64Json"] is False
    assert clean["streamPartialImages"] == 1
    assert any("responseFormatB64Json" in w for w in warnings)
    assert "/images/generations" in clean["_backend_semantics"]["apiMode"]


def test_profile_missing_required_is_blocked():
    p = _profile()
    p.pop("apiMode")
    with pytest.raises(S.ProviderConfigError) as e:
        S.validate_profile(p)
    assert "BLOCKED" in str(e.value) and "apiMode" in str(e.value)


def test_profile_rejects_inline_api_key():
    with pytest.raises(S.ProviderConfigError):
        S.validate_profile(_profile(apiKey="sk-should-not-be-here"))


def test_profile_invalid_api_mode():
    with pytest.raises(S.ProviderConfigError):
        S.validate_profile(_profile(apiMode="stream"))


@pytest.mark.parametrize("timeout", [0, 4, 1801, "abc", None])
def test_profile_timeout_bounds(timeout):
    with pytest.raises(S.ProviderConfigError):
        S.validate_profile(_profile(timeout=timeout))


def test_profile_flags_must_be_bool():
    with pytest.raises(S.ProviderConfigError):
        S.validate_profile(_profile(codexCli="false"))


def test_profile_rejects_private_upstream(monkeypatch):
    monkeypatch.setattr(S, "get_settings", lambda: SimpleNamespace(IMAGE_STUDIO_ALLOW_PRIVATE_UPSTREAM=False))
    with pytest.raises(S.ProviderConfigError):
        S.validate_profile(_profile(baseUrl="http://127.0.0.1:8099"))


def test_profile_allows_private_when_explicitly_enabled(monkeypatch):
    monkeypatch.setattr(S, "get_settings", lambda: SimpleNamespace(IMAGE_STUDIO_ALLOW_PRIVATE_UPSTREAM=True))
    clean, _ = S.validate_profile(_profile(baseUrl="http://127.0.0.1:8099"))
    assert clean["baseUrl"].startswith("http://127.0.0.1")


def test_api_proxy_true_is_warned_not_kept_silently():
    clean, warnings = S.validate_profile(_profile(apiProxy=True))
    assert clean["apiProxy"] is True          # 原样保存
    assert any("apiProxy" in w for w in warnings)
    assert "恒为 false" in clean["_backend_semantics"]["apiProxy"]


def test_custom_provider_id_must_exist_in_manifest():
    with pytest.raises(S.ProviderConfigError):
        S.validate_profile(_profile(provider="my-custom"), custom_providers=[])
    clean, _ = S.validate_profile(
        _profile(provider="my-custom"),
        custom_providers=[{"id": "my-custom", "name": "x", "submit": {"path": "v1/images"}}],
    )
    assert clean["provider"] == "my-custom"


# ---------------------------------------------------------------- Manifest 校验

def test_custom_providers_structure():
    assert S.validate_custom_providers(None) == []
    with pytest.raises(S.ProviderConfigError):
        S.validate_custom_providers({"id": "x"})
    with pytest.raises(S.ProviderConfigError):
        S.validate_custom_providers([{"name": "no-id", "submit": {"path": "p"}}])
    with pytest.raises(S.ProviderConfigError):
        S.validate_custom_providers([{"id": "a", "submit": {}}])
    with pytest.raises(S.ProviderConfigError):
        S.validate_custom_providers([{"id": "a", "submit": {"path": "p"}}, {"id": "a", "submit": {"path": "p"}}])


# ---------------------------------------------------------------- capabilities

def test_capabilities_whitelist():
    clean = S.validate_capabilities({"aspect_ratios": ["1:1"], "max_images": 4, "allow_compression": True})
    assert clean == {"aspect_ratios": ["1:1"], "max_images": 4, "allow_compression": True}
    with pytest.raises(S.ProviderConfigError):
        S.validate_capabilities({"base_url": "https://evil"})   # 不允许夹带连接信息
    with pytest.raises(S.ProviderConfigError):
        S.validate_capabilities({"max_images": 99})
    with pytest.raises(S.ProviderConfigError):
        S.validate_capabilities({"max_images": "4"})


# ---------------------------------------------------------------- 企业模式灰度

def _settings(**over):
    base = dict(
        IMAGE_STUDIO_ENTERPRISE_MODE="off",
        IMAGE_STUDIO_ENTERPRISE_TENANTS="",
        IMAGE_STUDIO_ENTERPRISE_USERS="",
        IMAGE_STUDIO_KEY_RETAIN_DAYS=30,
        IMAGE_STUDIO_ALLOW_PRIVATE_UPSTREAM=False,
    )
    base.update(over)
    return SimpleNamespace(**base)


def test_enterprise_mode_off_by_default(monkeypatch):
    monkeypatch.setattr(S, "get_settings", lambda: _settings())
    assert S.enterprise_mode() == "off"
    assert S.is_enterprise_enabled(1, 5) is False


def test_enterprise_mode_tenant_allowlist(monkeypatch):
    monkeypatch.setattr(S, "get_settings", lambda: _settings(
        IMAGE_STUDIO_ENTERPRISE_MODE="tenant", IMAGE_STUDIO_ENTERPRISE_TENANTS="1, 7"))
    assert S.is_enterprise_enabled(1) is True
    assert S.is_enterprise_enabled(7) is True
    assert S.is_enterprise_enabled(2) is False


def test_enterprise_mode_user_allowlist_overrides_tenant(monkeypatch):
    monkeypatch.setattr(S, "get_settings", lambda: _settings(
        IMAGE_STUDIO_ENTERPRISE_MODE="tenant", IMAGE_STUDIO_ENTERPRISE_TENANTS="1",
        IMAGE_STUDIO_ENTERPRISE_USERS="14"))
    assert S.is_enterprise_enabled(2, 14) is True
    assert S.is_enterprise_enabled(2, 15) is False


def test_enterprise_mode_all(monkeypatch):
    monkeypatch.setattr(S, "get_settings", lambda: _settings(IMAGE_STUDIO_ENTERPRISE_MODE="all"))
    assert S.is_enterprise_enabled(999) is True


# ---------------------------------------------------------------- Key 掩码

@pytest.mark.parametrize("key,expected", [
    ("sk-1234567890abcd", "****abcd"),
    ("short", "****"),
    ("", ""),
])
def test_mask_key(key, expected):
    assert S._mask_key(key) == expected
