"""ComfyUI 跨业务优先级（生图 > 超分/视频）+ 队列排位提示的回归测试。

纯函数/线程状态层，不触网、不写库。

背景：生图、超分、H3 视频共用 ComfyUI 串行队列。ComfyUI 是 FIFO 且无优先级接口，
只能在**入队前**让路；本文件锁定「登记/注销 + 上限让路」这两条不变式。
运行：cd backend && python -m pytest tests/test_comfy_priority.py -q
"""
from __future__ import annotations

import os
import sys
import threading
import time

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from services import comfy_priority as P


class _S:
    def __init__(self, enabled="true", wait=1):
        self.COMFY_IMAGE_PRIORITY = enabled
        self.COMFY_IMAGE_PRIORITY_WAIT_SECONDS = wait


@pytest.fixture(autouse=True)
def _clean_state(monkeypatch):
    """每个用例从干净状态开始，避免用例间互相污染"""
    monkeypatch.setattr(P, "get_settings", lambda: _S("true", 0))
    P._active_image_tasks.clear()
    yield
    P._active_image_tasks.clear()


def test_begin_end_are_idempotent():
    P.begin_image_task(1)
    P.begin_image_task(1)
    assert P.active_image_tasks() == 1
    P.end_image_task(1)
    P.end_image_task(1)  # 未登记也不报错
    assert P.active_image_tasks() == 0


def test_wait_returns_immediately_when_no_image_active():
    t0 = time.time()
    assert P.wait_before_enqueue("超分", 9, timeout=5) == 0.0
    assert time.time() - t0 < 0.5


def test_wait_gives_way_while_image_active(monkeypatch):
    """生图在跑时必须让路；等生图注销后立刻继续"""
    monkeypatch.setattr(P, "get_settings", lambda: _S("true", 10))
    P.begin_image_task(1)
    threading.Timer(0.3, P.end_image_task, args=(1,)).start()
    waited = P.wait_before_enqueue("H3视频", 2, timeout=5)
    assert waited >= 0.2, "应当让路而不是立刻入队"
    assert P.active_image_tasks() == 0


def test_wait_is_capped_so_video_never_starves(monkeypatch):
    """生图长期占位时也必须按时放弃让路，不能让视频无限期等待"""
    monkeypatch.setattr(P, "get_settings", lambda: _S("true", 10))
    P.begin_image_task(1)
    t0 = time.time()
    waited = P.wait_before_enqueue("超分", 3, timeout=0.3)
    assert 0.2 <= waited < 2.0
    assert time.time() - t0 < 2.0


def test_disabled_switch_falls_back_to_fifo(monkeypatch):
    monkeypatch.setattr(P, "get_settings", lambda: _S("false", 10))
    P.begin_image_task(1)
    assert P.wait_before_enqueue("超分", 4, timeout=5) == 0.0


def test_zero_timeout_never_blocks():
    P.begin_image_task(1)
    assert P.wait_before_enqueue("超分", 5, timeout=0) == 0.0


# ---------- 队列排位提示 ----------

class _Task:
    def __init__(self, status, provider="local", task_id=7, user_id=3, pids=None):
        self.status = status
        self.provider = provider
        self.id = task_id
        self.user_id = user_id
        self.comfy_prompt_ids = pids


def test_queue_info_none_for_finished_task():
    from services import ai_image_service as S

    assert S._queue_info(_Task("已完成")) is None
    assert S._queue_info(None) is None


def test_queue_info_relay_has_no_comfy_position():
    from services import ai_image_service as S

    info = S._queue_info(_Task("生成中", provider="relay"))
    assert info and info["stage"] == "relay"


def test_queue_info_reports_comfy_position(monkeypatch):
    """进行中任务要能说出「前面还有几个任务」，这是「排队中」无提示的直接修复"""
    from services import ai_image_service as S

    monkeypatch.setattr(
        S, "_comfy_queue_state",
        lambda: {"ok": True, "running": 1, "pending": 3, "positions": {"p2": 2, "p3": 3}},
    )
    info = S._queue_info(_Task("排队中", pids='["p3"]'))
    assert info["position"] == 3
    assert info["ahead"] == 2
    assert "2" in info["hint"] and "ComfyUI" in info["hint"]


def test_queue_info_reports_user_queue_ahead(monkeypatch):
    from services import ai_image_service as S

    monkeypatch.setattr(
        S, "_comfy_queue_state", lambda: {"ok": True, "running": 0, "pending": 0, "positions": {}},
    )
    with S._lock:
        S._pending_by_user[3] = [(7, {}), (8, {})]
        S._user_current[3] = 5
    try:
        info = S._queue_info(_Task("排队中", pids=[]))
        # 正在跑的那一单 + 队列里排在本单前面的单数
        assert info["user_ahead"] == 1
        assert "同账号" in info["hint"]
    finally:
        with S._lock:
            S._pending_by_user.pop(3, None)
            S._user_current.pop(3, None)


# ---------- 生图插队（prioritize_image_task）----------

def test_prioritize_invalid_mode():
    from services import ai_image_service as S

    with pytest.raises(S.AIImageError, match="无效的插队方式"):
        S.prioritize_image_task(1, 999, "jump")


class _FakeResp:
    def __init__(self, payload):
        self._p = payload

    def json(self):
        return self._p


def _make_db_task(monkeypatch, status="排队中", pids=None, items=None):
    """构造 prioritize/_sync/_mark 共用的最小 DB 假环境（内存 task 对象 + SessionLocal 假工厂）"""
    from types import SimpleNamespace

    task = SimpleNamespace(
        id=55, tenant_id=1, status=status,
        comfy_prompt_ids=__import__("json").dumps(pids or []),
        result_images=__import__("json").dumps(items or []),
        deleted_at=None,
    )
    import services.ai_image_service as S

    class _Q:
        def filter(self, *a, **k):
            return self

        def first(self):
            return task

    class _Db:
        def query(self, *a, **k):
            return _Q()

        def commit(self):
            pass

        def close(self):
            pass

    monkeypatch.setattr(
        "database.database.SessionLocal", lambda: _Db(), raising=False
    )
    # service 内部是函数内 import SessionLocal，同样打桩
    monkeypatch.setattr(S, "_ensure_models_loaded", lambda: None)
    return task


def test_prioritize_rejects_finished_task(monkeypatch):
    from services import ai_image_service as S

    _make_db_task(monkeypatch, status="已完成")
    with pytest.raises(S.AIImageError, match="任务已结束"):
        S.prioritize_image_task(1, 55, "wait")


def test_prioritize_rejects_when_no_pending(monkeypatch):
    """子项全部在 running（处理中）→ 无需插队"""
    from services import ai_image_service as S

    items = [{"status": "生成中", "prompt_id": "p1"}]
    _make_db_task(monkeypatch, status="生成中", pids=["p1"], items=items)

    calls = []

    def fake_api(method, path, timeout=60, **kw):
        calls.append((method, path))
        if path == "/queue":
            return _FakeResp({"queue_running": [["x", "p1"]], "queue_pending": []})
        raise AssertionError(f"不应触发其他请求: {path}")

    monkeypatch.setattr(S, "_api", fake_api)
    with pytest.raises(S.AIImageError, match="已在处理中"):
        S.prioritize_image_task(1, 55, "wait")


def test_prioritize_wait_jumps_pending_to_front(monkeypatch):
    """wait 模式：pending 子项逆序 front 重放，DB 映射同步更新"""
    import json as _json
    from services import ai_image_service as S

    items = [
        {"status": "已完成", "prompt_id": "p0"},
        {"status": "排队中", "prompt_id": "p1"},
        {"status": "排队中", "prompt_id": "p2"},
    ]
    _make_db_task(monkeypatch, status="排队中", pids=["p0", "p1", "p2"], items=items)

    saved = {}

    def fake_api(method, path, timeout=60, **kw):
        if method == "GET" and path == "/queue":
            # 真实结构：queue_pending 条目自带完整 workflow（第 3 元素）；
            # 纯排队的 p1/p2 从未执行过 → /history 里查不到它们
            return _FakeResp({"queue_running": [["x", "other-run"]],
                              "queue_pending": [["w", "other", {"wf": True}],
                                                ["y", "p2", {"nodes": "q-wf-p2"}],
                                                ["z", "p1", {"nodes": "q-wf-p1"}]]})
        if method == "POST" and path == "/queue":
            return _FakeResp({})
        if method == "GET" and path.startswith("/history/"):
            return _FakeResp({})
        if method == "POST" and path == "/prompt":
            wf = kw["json"]["prompt"]
            front = kw["json"].get("front")
            assert front is True, "必须 front:true 插队"
            return _FakeResp({"prompt_id": f"new-{wf['nodes']}"})
        raise AssertionError(f"未预期的请求: {method} {path}")

    monkeypatch.setattr(S, "_api", fake_api)

    real_remap = S._apply_image_pid_remap

    def fake_remap(task_id, mapping):
        saved["mapping"] = dict(mapping)

    monkeypatch.setattr(S, "_apply_image_pid_remap", fake_remap)
    out = S.prioritize_image_task(1, 55, "wait")
    assert out["action"] == "jumped"
    # 逆序重放：先 p2 后 p1；新 pid 携带 queue 条目的 nodes 名 → 证明 workflow 来自 /queue
    assert list(saved["mapping"].items()) == [
        ("p1", "new-q-wf-p1"), ("p2", "new-q-wf-p2")]
    assert real_remap is not None


def test_prioritize_falls_back_to_history(monkeypatch):
    """queue 条目缺有效 workflow（老版本/异常）时回退 /history 取已执行过的子项"""
    from services import ai_image_service as S

    items = [{"status": "排队中", "prompt_id": "p1"}]
    _make_db_task(monkeypatch, status="排队中", pids=["p1"], items=items)

    def fake_api(method, path, timeout=60, **kw):
        if method == "GET" and path == "/queue":
            # other 在前 → p1 不在队首，才会走重排路径
            return _FakeResp({"queue_running": [],
                              "queue_pending": [["w", "other", {"wf": True}],
                                                ["y", "p1", None]]})
        if method == "POST" and path == "/queue":
            return _FakeResp({})
        if method == "GET" and path.startswith("/history/"):
            return _FakeResp({"p1": {"prompt": [1, "id", {"nodes": "hist-wf"}]}})
        if method == "POST" and path == "/prompt":
            assert kw["json"]["prompt"] == {"nodes": "hist-wf"}
            assert kw["json"].get("front") is True
            return _FakeResp({"prompt_id": "new-1"})
        raise AssertionError(f"未预期的请求: {method} {path}")

    monkeypatch.setattr(S, "_api", fake_api)
    monkeypatch.setattr(S, "_apply_image_pid_remap", lambda tid, m: None)
    out = S.prioritize_image_task(1, 55, "wait")
    assert out["action"] == "jumped"


def test_prioritize_raises_when_workflow_lost(monkeypatch):
    """queue 与 history 均无 workflow（ComfyUI 重启丢队列）→ 报错且不触碰队列"""
    from services import ai_image_service as S

    items = [{"status": "排队中", "prompt_id": "p1"}]
    _make_db_task(monkeypatch, status="排队中", pids=["p1"], items=items)

    calls = []

    def fake_api(method, path, timeout=60, **kw):
        calls.append((method, path))
        if method == "GET" and path == "/queue":
            # other 在前 → p1 不在队首，才会走重排路径
            return _FakeResp({"queue_running": [],
                              "queue_pending": [["w", "other", {"wf": True}],
                                                ["y", "p1", None]]})
        if method == "GET" and path.startswith("/history/"):
            return _FakeResp({})
        raise AssertionError(f"不应触发其他请求: {method} {path}")

    monkeypatch.setattr(S, "_api", fake_api)
    with pytest.raises(S.AIImageError, match="无法从 ComfyUI 读取"):
        S.prioritize_image_task(1, 55, "wait")
    # 先取后删：workflow 拿不到时不得 delete / 重提交
    assert ("POST", "/queue") not in calls
    assert ("POST", "/prompt") not in calls


def test_sync_pending_from_db_follows_remap(monkeypatch):
    """插队换 pid 后轮询映射跟随 DB（旧 pid 消失，新 pid 接管下标）"""
    import json as _json
    from services import ai_image_service as S

    items = [
        {"status": "已完成", "prompt_id": "p0"},
        {"status": "排队中", "prompt_id": "NEW-1"},
        {"status": "排队中", "prompt_id": "NEW-2"},
    ]
    _make_db_task(monkeypatch, pids=["p0", "NEW-1", "NEW-2"], items=items)

    pending = {"p1": 1, "p2": 2}
    S._sync_pending_from_db(55, pending)
    assert pending == {"NEW-1": 1, "NEW-2": 2}, "应跟随 DB 最新映射"


def test_mark_interrupted_items_after_streak(monkeypatch):
    """pid 连续多轮不在队列 → 标记失败可重试；running/排队中的不受影响"""
    import json as _json
    from services import ai_image_service as S

    items = [
        {"status": "排队中", "prompt_id": "alive"},
        {"status": "排队中", "prompt_id": "dead"},
    ]
    _make_db_task(monkeypatch, pids=["alive", "dead"], items=items)

    def fake_state():
        return {"ok": True, "running": 1, "pending": 0,
                "running_ids": ["alive"], "positions": {}}

    monkeypatch.setattr(S, "_comfy_queue_state", fake_state)
    S._pid_miss_streak.clear()
    try:
        # 前 2 轮不判定
        assert S._mark_interrupted_items(55, {"alive": 0, "dead": 1}) == 0
        assert S._mark_interrupted_items(55, {"alive": 0, "dead": 1}) == 0
        # 第 3 轮判定 dead 失败
        assert S._mark_interrupted_items(55, {"alive": 0, "dead": 1}) == 1
        assert S._pid_miss_streak.get(55, {}).get("dead") is None
    finally:
        S._pid_miss_streak.clear()


# ---------- started_at 实际生成时刻（单张任务排队被计入耗时的修复）----------

def test_mark_generation_started_when_pid_running(monkeypatch):
    """任一待跑子项进入 ComfyUI running → 写 started_at；未命中不写"""
    import json as _json
    from types import SimpleNamespace
    from services import ai_image_service as S

    updates = {}
    monkeypatch.setattr(S, "_update_task", lambda tid, **kw: updates.update({"tid": tid, **kw}))
    monkeypatch.setattr(S, "_comfy_queue_state", lambda: {
        "ok": True, "running": 1, "pending": 0,
        "running_ids": ["p1"], "positions": {}})
    # 命中 running → 写入
    assert S._mark_generation_started(88, {"p1": 0}) is True
    assert updates.get("tid") == 88 and "started_at" in updates
    # 未命中 → 不写
    monkeypatch.setattr(S, "_comfy_queue_state", lambda: {
        "ok": True, "running": 0, "pending": 0,
        "running_ids": [], "positions": {"p1": 1}})
    assert S._mark_generation_started(89, {"p1": 0}) is False
    assert updates.get("tid") == 88  # 未被覆盖
    # 空映射直接 False
    assert S._mark_generation_started(90, {}) is False


# ---------- 部分失败任务的重试（门禁子项级 + 委托现有轮询线程）----------

class _RetryDbTask:
    """retry_image_items 的最小 DB 假任务（记录 update 字段）"""

    def __init__(self, status, pids, items, images=None):
        import json as _j
        self.id = 66
        self.tenant_id = 1
        self.status = status
        self.result_images = _j.dumps(items)
        self.comfy_prompt_ids = _j.dumps(pids)
        self.images = _j.dumps(images or ["https://tos/a.jpg"])
        self.product_info = "商品"
        self.prompt = ""
        self.brand_settings = None
        self.main_aspect_ratio = None
        self.aspect_ratio = "1:1"
        self.provider = "local"
        self.deleted_at = None


def _make_retry_env(monkeypatch, task):
    """DB 假环境 + retry 链路全 mock；返回 update 记录器"""
    import services.ai_image_service as S

    updates = {}

    class _Q:
        def filter(self, *a, **k):
            return self

        def first(self):
            return task

        def update(self, fields):
            updates.update(fields)
            for k, v in fields.items():
                setattr(task, k, v)
            return 1

    class _Db:
        def query(self, *a, **k):
            return _Q()

        def commit(self):
            pass

        def close(self):
            pass

    monkeypatch.setattr(
        "database.database.SessionLocal", lambda: _Db(), raising=False
    )
    monkeypatch.setattr(S, "_ensure_models_loaded", lambda: None)

    class _Resp:
        content = b"img"

        def raise_for_status(self):
            pass

    class _Sess:
        trust_env = False

        def get(self, *a, **kw):
            return _Resp()

    class _ReqMod:
        Session = _Sess

    monkeypatch.setattr(S, "requests", _ReqMod, raising=False)
    monkeypatch.setattr(S, "_order_images_by_clarity", lambda d: d)
    monkeypatch.setattr(S, "_upload_image", lambda i, b: f"up{i}.png")
    monkeypatch.setattr(S, "_build_prompt", lambda *a, **k: "prompt text")
    monkeypatch.setattr(S, "_build_workflow", lambda **k: {"1": {}})
    monkeypatch.setattr(S, "_wait_comfy_queue_slot", lambda tid: None)
    monkeypatch.setattr(S, "_resolve_aplus_workflow", lambda: None)

    counter = {"n": 0}

    def fake_api(method, path, timeout=60, **kw):
        if method == "POST" and path == "/prompt":
            counter["n"] += 1
            return _FakeResp({"prompt_id": f"new-p{counter['n']}"})
        raise AssertionError(f"未预期的请求: {method} {path}")

    monkeypatch.setattr(S, "_api", fake_api)

    threads = []
    monkeypatch.setattr(
        S, "_start_task_thread",
        lambda *a, **k: threads.append((a, k)),
    )
    return updates, threads


@pytest.fixture(autouse=False)
def _clean_retry_state():
    from services import ai_image_service as S
    yield
    with S._lock:
        S._running.discard(66)
    S._RETRY_LOCKS.pop(66, None)
    S._cancel_flags.discard(66)


def test_retry_delegates_to_running_thread(monkeypatch, _clean_retry_state):
    """任务「生成中」（一张失败一张排队中）时重试失败那张：不再整单拒绝，
    委托现有轮询线程收集（不抢槽、不起新线程）"""
    import json as _j
    from services import ai_image_service as S

    items = [
        {"status": "失败", "error": "生成超时（超过 30 分钟）",
         "type": "white_background", "seq": 0},
        {"status": "排队中", "prompt_id": "p-run",
         "type": "white_background", "seq": 1},
    ]
    task = _RetryDbTask(status="生成中", pids=["old-0", "p-run"], items=items)
    updates, threads = _make_retry_env(monkeypatch, task)

    monkeypatch.setattr(S, "_task_running", lambda tid: True)

    out = S.retry_image_items(1, 66, indices=[0], mode="")
    assert out["retried"] == 1
    assert threads == [], "委托路径不得起新线程"
    assert 66 not in S._running, "委托路径不得抢执行槽"
    new_items = _j.loads(updates["result_images"])
    assert new_items[0]["status"] == "排队中"
    assert new_items[0]["prompt_id"] == "new-p1"
    assert new_items[1]["status"] == "排队中", "排队中的子项不应被动"
    assert _j.loads(updates["comfy_prompt_ids"]) == ["new-p1", "p-run"]


def test_retry_db_reread_preserves_concurrent_write(monkeypatch, _clean_retry_state):
    """委托路径落库必须重读最新 result_images：旧线程提交期间的并发写不被覆盖"""
    import json as _j
    from services import ai_image_service as S

    items = [
        {"status": "失败", "error": "生成超时",
         "type": "white_background", "seq": 0},
        {"status": "排队中", "prompt_id": "p-run",
         "type": "white_background", "seq": 1},
    ]
    task = _RetryDbTask(status="生成中", pids=["old-0", "p-run"], items=items)
    updates, threads = _make_retry_env(monkeypatch, task)

    monkeypatch.setattr(S, "_task_running", lambda tid: True)

    # 模拟旧轮询线程在 retry 提交 ComfyUI 期间并发推进另一子项 → 已完成
    real_api = S._api

    def racing_api(method, path, timeout=60, **kw):
        if method == "POST" and path == "/prompt":
            its = _j.loads(task.result_images)
            its[1] = dict(its[1], status="已完成", url="https://tos/done.png")
            task.result_images = _j.dumps(its)
        return real_api(method, path, timeout=timeout, **kw)

    monkeypatch.setattr(S, "_api", racing_api)

    S.retry_image_items(1, 66, indices=[0], mode="")
    new_items = _j.loads(updates["result_images"])
    assert new_items[0]["status"] == "排队中", "重试子项回到排队中"
    assert new_items[1]["status"] == "已完成", "旧线程的并发完成写必须保留"
    assert new_items[1].get("url") == "https://tos/done.png"


def test_retry_takes_over_when_no_thread(monkeypatch, _clean_retry_state):
    """任务终态（无线程）重试：抢槽 + 起线程，index_map 覆盖全部非终态子项"""
    import json as _j
    from services import ai_image_service as S

    items = [
        {"status": "失败", "error": "生成超时",
         "type": "white_background", "seq": 0},
        {"status": "已完成", "url": "https://tos/out.png", "prompt_id": "p-done",
         "type": "white_background", "seq": 1},
    ]
    task = _RetryDbTask(status="失败", pids=["old-0", "p-done"], items=items)
    updates, threads = _make_retry_env(monkeypatch, task)

    monkeypatch.setattr(S, "_task_running", lambda tid: False)

    out = S.retry_image_items(1, 66, indices=[0], mode="")
    assert out["retried"] == 1
    assert len(threads) == 1, "无线程时必须起接管线程"
    a, k = threads[0]
    assert a[0] == 66
    assert k["index_map"] == {"new-p1": 0}, "已完成子项不进轮询映射"
    new_items = _j.loads(updates["result_images"])
    assert new_items[0]["status"] == "排队中"


def test_retry_second_click_rejected_while_in_flight(monkeypatch, _clean_retry_state):
    """提交段互斥：第一次重试进行中时第二次点击直接拒绝，不双提交"""
    from services import ai_image_service as S

    items = [
        {"status": "失败", "error": "生成超时",
         "type": "white_background", "seq": 0},
    ]
    task = _RetryDbTask(status="生成中", pids=["old-0"], items=items)
    _make_retry_env(monkeypatch, task)
    monkeypatch.setattr(S, "_task_running", lambda tid: True)

    lk = S._retry_lock(66)
    assert lk.acquire(blocking=False)
    try:
        with pytest.raises(S.AIImageError, match="上一次重试仍在处理中"):
            S.retry_image_items(1, 66, indices=[0], mode="")
    finally:
        lk.release()


def test_retry_relays_task_still_route_relay(monkeypatch, _clean_retry_state):
    """relay 任务重试仍回中转站（委托/兜底改造不影响既有分路）"""
    import json as _j
    from services import ai_image_service as S

    items = [{"status": "失败", "error": "超时", "type": "white_background", "seq": 0}]
    task = _RetryDbTask(status="失败", pids=["r0"], items=items)
    task.provider = "relay"
    updates, threads = _make_retry_env(monkeypatch, task)

    relay_calls = []
    monkeypatch.setattr(S, "_task_running", lambda tid: False)
    monkeypatch.setattr(
        S, "_retry_relay_items",
        lambda *a, **k: relay_calls.append(a) or {"retried": 1, "failed": []},
    )

    out = S.retry_image_items(1, 66, indices=[0], mode="")
    assert out["retried"] == 1
    assert len(relay_calls) == 1, "relay 必须走 _retry_relay_items"
    assert threads == [], "relay 路径不起本地轮询线程"


def test_retry_aplus_item_no_nameerror(monkeypatch, _clean_retry_state):
    """P2 Art Direction 曾在 retry 路径引用未定义的 product_name（NameError→500）。

    修复后：A+ 子项重试必须正常提交；product_name 缺失（DB 无名）时按
    unknown 保守处理，不得抛异常。"""
    import json as _j
    from services import ai_image_service as S

    items = [{"status": "失败", "error": "超时", "type": "aplus_advanced", "seq": 0}]
    task = _RetryDbTask(status="失败", pids=["old-0"], items=items)
    task.product_name = None
    updates, threads = _make_retry_env(monkeypatch, task)

    monkeypatch.setattr(S, "_task_running", lambda tid: False)

    out = S.retry_image_items(1, 66, indices=[0], mode="aplus")
    assert out["retried"] == 1, "A+ 子项重试不得因 product_name 缺失失败"
    new_items = _j.loads(updates["result_images"])
    assert new_items[0]["status"] == "排队中"
