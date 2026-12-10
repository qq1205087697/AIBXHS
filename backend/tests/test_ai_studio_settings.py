"""单测：设置文档的校验与 Key 动作识别（纯函数，不连数据库）。

对应 services/ai_studio_settings_service.normalize_settings_payload。
"""
import pytest

from services import ai_studio_settings_service as SS


def prof(pid="p1", **over):
    base = {
        "id": pid,
        "name": "生图 · 默认",
        "provider": "openai",
        "baseUrl": "https://api.openlux.ai/v1",
        "model": "gpt-image-2.5-sunburst-c",
        "apiMode": "images",
        "timeout": 600,
        "codexCli": False,
        "apiProxy": False,
        "apiKey": "",
    }
    base.update(over)
    return base


def payload(**over):
    base = {
        "profiles": [prof()],
        "activeProfileId": "p1",
        "amazonPlannerProfileId": "",
        "seedreamEditorProfileId": "",
        "apiSetupMode": "standard",
        "customProviders": [],
    }
    base.update(over)
    return base


def test_minimal_settings_pass():
    settings, actions, warnings, ignored = SS.normalize_settings_payload(payload())
    assert [p["id"] for p in settings["profiles"]] == ["p1"]
    assert settings["profiles"][0]["apiKey"] == ""
    assert actions["p1"]["mode"] == "inherit"
    assert ignored == []


def test_api_key_is_lifted_out_of_document():
    settings, actions, _, _ = SS.normalize_settings_payload(
        payload(profiles=[prof(apiKey="sk-abc-123456789")])
    )
    assert settings["profiles"][0]["apiKey"] == ""
    assert actions["p1"] == {"mode": "set", "key": "sk-abc-123456789"}


def test_clear_sentinel_detected():
    _, actions, _, _ = SS.normalize_settings_payload(payload(profiles=[prof(apiKey="__CLEAR__")]))
    assert actions["p1"]["mode"] == "clear"


def test_empty_profiles_rejected():
    with pytest.raises(SS.SettingsError):
        SS.normalize_settings_payload(payload(profiles=[]))


def test_duplicate_profile_id_rejected():
    with pytest.raises(SS.SettingsError) as e:
        SS.normalize_settings_payload(payload(profiles=[prof("dup"), prof("dup")]))
    assert "重复" in str(e.value)


def test_missing_active_reference_rejected():
    with pytest.raises(SS.SettingsError):
        SS.normalize_settings_payload(payload(activeProfileId="not-exist"))


def test_planner_reference_must_exist():
    with pytest.raises(SS.SettingsError):
        SS.normalize_settings_payload(payload(amazonPlannerProfileId="ghost"))


def test_empty_active_defaults_to_first_profile():
    settings, _, warnings, _ = SS.normalize_settings_payload(payload(activeProfileId=""))
    assert settings["activeProfileId"] == "p1"
    assert any("activeProfileId" in w for w in warnings)


def test_invalid_api_mode_rejected():
    with pytest.raises(SS.SettingsError) as e:
        SS.normalize_settings_payload(payload(profiles=[prof(apiMode="banana")]))
    assert "apiMode" in str(e.value)


def test_timeout_range_enforced():
    for bad in (1, 2000, "abc"):
        with pytest.raises(SS.SettingsError):
            SS.normalize_settings_payload(payload(profiles=[prof(timeout=bad)]))


def test_private_base_url_rejected_by_default():
    with pytest.raises(SS.SettingsError):
        SS.normalize_settings_payload(payload(profiles=[prof(baseUrl="http://127.0.0.1:8099")]))


def test_unknown_provider_rejected():
    with pytest.raises(SS.SettingsError) as e:
        SS.normalize_settings_payload(payload(profiles=[prof(provider="who-knows")]))
    assert "provider" in str(e.value)


def test_custom_provider_allowed_when_manifest_present():
    manifest = [{
        "id": "openlux",
        "name": "OpenLux",
        "submit": {"path": "/v1/chat/completions", "method": "POST"},
    }]
    settings, _, warnings, _ = SS.normalize_settings_payload(
        payload(profiles=[prof(provider="openlux")], customProviders=manifest)
    )
    assert settings["profiles"][0]["provider"] == "openlux"
    assert settings["customProviders"][0]["id"] == "openlux"
    assert warnings == []


def test_unknown_profile_fields_are_preserved():
    """以后新增字段（如 models[]）不需要改后端就能原样存回来。"""
    settings, _, _, _ = SS.normalize_settings_payload(
        payload(profiles=[prof(models=["gpt-image-3", "gpt-image-4"], vendorFlag=True)])
    )
    kept = settings["profiles"][0]
    assert kept["models"] == ["gpt-image-3", "gpt-image-4"]
    assert kept["vendorFlag"] is True


def test_preference_keys_are_ignored_and_reported():
    _, _, _, ignored = SS.normalize_settings_payload(
        payload(enterSubmit=True, agentMaxToolRounds=9, persistInputOnRestart=True)
    )
    assert set(ignored) == {"enterSubmit", "agentMaxToolRounds", "persistInputOnRestart"}


def test_top_level_api_key_is_not_stored():
    settings, _, warnings, _ = SS.normalize_settings_payload(payload(apiKey="sk-should-not-store"))
    dumped = str(settings)
    assert "sk-should-not-store" not in dumped
    assert any("apiKey" in w for w in warnings)


def test_legacy_single_config_fields_kept_verbatim():
    settings, _, _, _ = SS.normalize_settings_payload(
        payload(baseUrl="https://legacy.example.com/v1", model="legacy-model", apiMode="images")
    )
    assert settings["baseUrl"] == "https://legacy.example.com/v1"
    assert settings["model"] == "legacy-model"


def test_invalid_setup_mode_rejected():
    with pytest.raises(SS.SettingsError):
        SS.normalize_settings_payload(payload(apiSetupMode="dual"))
