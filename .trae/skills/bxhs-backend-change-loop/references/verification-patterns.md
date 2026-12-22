# 临时验证脚本模板（直调 FastAPI 路由函数）

在 `C:\Users\Administrator\AppData\Local\Temp\` 下用 Write 创建 `bxhs_verify_<topic>.py`，
跑完读取输出 txt，然后用 DeleteFile 把 `.py` 和 `.txt` 一起删除。

注意：脚本本身不写数据库口令——`SessionLocal` 走 `e:\bxhs\backend\database\database.py`
读取 `backend/.env`。不要把 `.env` 内容或口令复制进脚本、输出或对话。

## 模板

```python
# -*- coding: utf-8 -*-
import sys
sys.path.insert(0, r"e:\bxhs\backend")

# 必须先 import main，再 import routers，否则 ORM 模型注册顺序报 KeyError: 'ProductSelection'
import main  # noqa: F401

from database.database import SessionLocal
from routers.oa_ext import tea_orders_overview  # 换成要验证的路由函数


class FakeAdmin:
    """绕过 get_current_user 依赖注入的最小管理员对象，字段按被调函数实际访问补齐。"""
    def __init__(self, tenant_id=1, username="k", role="admin", uid=5):
        self.tenant_id = tenant_id
        self.username = username
        self.role = role
        self.id = uid


def run_one(day="2026-12-18", tenant_id=1, username="k", uid=5):
    db = SessionLocal()
    try:
        # FastAPI 的 Depends 参数在直接函数调用时以关键字实参传入即可
        res = tea_orders_overview(
            date=day,
            include_system=0,
            db=db,
            current_user=FakeAdmin(tenant_id, username, "admin", uid),
        )
        data = res["data"]
        lines = []
        lines.append(f"date={data['date']} summary={data['summary']}")
        for p in data["ordered"]:
            lines.append(
                f"[ordered] {p['nickname']} group={p.get('group')} "
                f"role={p.get('role_name')} excluded={p.get('excluded')}"
            )
        for u in data["unordered"]:
            lines.append(
                f"[absent ] {u['nickname']} group={u.get('group')} role={u.get('role_name')}"
            )
        return "\n".join(lines)
    finally:
        db.close()


out = []
try:
    out.append(run_one())
    # 多租户/多日期基准可继续 append
    # out.append(run_one(day="2026-12-15", tenant_id=6, username="demo", uid=1))
except Exception:
    import traceback
    out.append(traceback.format_exc())

# 不要依赖 stdout（import main 后可能 I/O operation on closed file），一律落盘
with open(r"C:\Users\Administrator\AppData\Local\Temp\bxhs_verify_out.txt", "w", encoding="utf-8") as f:
    f.write("\n\n".join(out))
```

运行：

```powershell
python "C:\Users\Administrator\AppData\Local\Temp\bxhs_verify_topic.py"
```

然后 Read `C:\Users\Administrator\AppData\Local\Temp\bxhs_verify_out.txt`。

## 断言建议（下午茶类统计改动）

1. **总量口径不变**：`summary.total_people / ordered_count / absent_count / cup_count / total_amount`
   与已知基准一致（见 SKILL.md 末尾），除非本次需求明确改变口径。
2. **新字段全覆盖**：ordered 与 unordered 每个人都有新增键，且没有 `None` 导致前端崩溃。
3. **分类零错配**：例如 `group == "warehouse"` 的人 `role_name` 必须是「仓库」（或 code=warehouseman）。
4. **排序**：把姓名序列打印出来人工核对拼音 A→Z；生僻字（如「覃」）后端 GBK 序可能靠后，
   以前端 `localeCompare("zh-Hans-CN")` 结果为准，前端渲染处也要有同样排序。
5. **排除账号**：`k/test` 默认不进 summary 与 unordered，但当日有有效订单时会出现在
   `ordered` 中并带 `excluded=true`，同时进入 `excluded_ordered` 曝光。

## 重启后的存活探测

```powershell
python e:\bxhs\.trae\skills\bxhs-backend-change-loop\scripts\probe_backend.py
# 可选参数：--port 8002 --path /api/oa/tea-orders/overview --timeout 40
```

返回 `ALIVE STATUS=403 (auth required, route exists)` 即正常（未带 token 被鉴权拦截，
证明路由与进程已起来）；连续 `NOT_UP` 时查看后台任务 output.log 尾部的真实 traceback。
