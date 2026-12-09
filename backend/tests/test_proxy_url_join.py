"""代理转发 URL 拼接：不能出现 `/v1/v1/...` 重复前缀。

背景：前端（图片工作台）的代理基址固定带 `/v1`（火山 `/api/v3`），请求路径通常
也带同一前缀，而上游 base_url 往往本身就以 `/v1` 结尾。直接相加会得到
`POST /v1/v1/responses` → 上游 404 "Invalid URL"。
"""
from routers.ai_studio import _join_upstream_url


def test_strip_duplicate_v1():
    assert _join_upstream_url("https://api.openlux.ai/v1", "v1/responses") == \
        "https://api.openlux.ai/v1/responses"


def test_path_without_v1_prefix():
    assert _join_upstream_url("https://api.openlux.ai/v1", "responses") == \
        "https://api.openlux.ai/v1/responses"


def test_path_without_v1_prefix_images():
    assert _join_upstream_url("https://api.openlux.ai/v1", "v1/images/generations") == \
        "https://api.openlux.ai/v1/images/generations"


def test_base_without_version_keeps_path():
    assert _join_upstream_url("https://api.example.com", "v1/chat/completions") == \
        "https://api.example.com/v1/chat/completions"


def test_volcengine_api_v3():
    assert _join_upstream_url("https://ark.cn-beijing.volces.com/api/v3", "api/v3/images/generations") == \
        "https://ark.cn-beijing.volces.com/api/v3/images/generations"


def test_trailing_slash_on_base():
    assert _join_upstream_url("https://api.openlux.ai/v1/", "v1/responses") == \
        "https://api.openlux.ai/v1/responses"


def test_no_path_returns_base():
    assert _join_upstream_url("https://api.openlux.ai/v1", "") == "https://api.openlux.ai/v1"


def test_other_provider_path_untouched():
    assert _join_upstream_url("https://openrouter.ai/api/v1", "chat/completions") == \
        "https://openrouter.ai/api/v1/chat/completions"
