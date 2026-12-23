---
name: bxhs-backend-change-loop
description: bxhs 工作区（FastAPI 8002 + React/Vite 3000 + 远程 MySQL）改动后的验证与重启闭环。当修改 backend Python 接口（如 routers/oa_ext.py 下午茶）、需要用生产库真实数据验证返回、重启 8002 后端、或检查 TSX 诊断与 Vite 编译时使用。不适用于其他项目或纯前端样式微调。
---

# bxhs 后端改动验证 + 重启 + 前端检查闭环

本工作区为 Windows + PowerShell 5 环境：后端 `e:\bxhs\backend`（FastAPI，`python main.py`，端口 **8002**，无热更新），前端 `e:\bxhs\frontend`（React + TS + Vite，端口 **3000**，TSX 自动热更新），数据库为远程 MySQL 5.7（连接配置在 `backend/.env`，禁止把口令复制进任何文件或回复）。

## 触发场景

- 修改了 `e:\bxhs\backend` 下的 Python（尤其 `routers/oa_ext.py`、`routers/departments.py` 等），需要真实数据验证接口行为。
- 用户要求重启/启动后端，或 8002 接口行为疑似旧代码。
- 修改了 `e:\bxhs\frontend\src` 下的 TSX/TS，需要确认类型诊断与 Vite 转换通过。

## 标准闭环（按顺序执行）

### 1. 后端先做语法编译

```powershell
python -m py_compile e:\bxhs\backend\routers\oa_ext.py
```

看到 `COMPILE_OK`（配合 `if ($LASTEXITCODE -eq 0)`）再继续。pyc 被沙箱回收到回收站属正常现象。

### 2. 用生产库直调函数验证（不要只靠重启后点页面）

PowerShell 5 不要内联 `python -c` 跑含中文/引号的脚本。用 Write 工具在 `C:\Users\Administrator\AppData\Local\Temp\` 建临时 `.py`，验证完用 DeleteFile 删除 `.py` 和输出 `.txt`（脚本经 `.env` 间接持有库连接，等同敏感文件）。

关键固定写法（完整模板见 [references/verification-patterns.md](references/verification-patterns.md)）：

- `sys.path.insert(0, r"e:\bxhs\backend")` 后**先 `import main`，再 import routers**，否则 ORM 模型注册顺序报错 `KeyError: 'ProductSelection'`。
- 路由函数可绕过 FastAPI 依赖注入直接调用：自建 `FakeAdmin`（需有 `tenant_id/username/role/id`），db 用 `from database.database import SessionLocal`。
- `import main` 后直接 print 可能报 `ValueError: I/O operation on closed file`：把结果 `open(..., "w", encoding="utf-8")` 写入 Temp 下 txt，再用 Read 工具读取。
- 验证要覆盖：返回结构新字段存在、计数与改动前基准一致、分组/排序边界（空值、生僻字、被排除账号）。

### 3. 重启 8002 后端（Python 改动不热更新）

1. 找 PID：

   ```powershell
   netstat -ano | findstr ":8002" | findstr "LISTENING"
   ```

2. 用 `Get-CimInstance Win32_Process -Filter "ProcessId=<pid>" | Select ProcessId,ParentProcessId,CommandLine` 确认是 `"..."\python.exe main.py`，避免误杀。
3. 若该进程是本会话 Shell `run_in_background` 启动的，优先用 StopCommand 传对应 command_id；否则 `Stop-Process -Id <pid> -Force`，然后确认 `PORT_FREE`（findstr 无匹配时退出码 1 是正常的）。
4. **启动方式必须用 Shell 工具的 `run_in_background: true`**，命令 `python main.py`、cwd `e:\bxhs\backend`。不要用 `Start-Process -WindowStyle Hidden -RedirectStandardOutput ...` 分离进程——沙箱会在 Shell 调用结束时回收该进程（表现为日志为空、PID 消失、端口无人监听）。
5. 等待启动（约 10–30 秒，启动日志里的 Duplicate column / on_event deprecation 是既有良性噪音），用本 skill 脚本探测，无 token 返回 401/403 即代表路由存活：

   ```powershell
   python e:\bxhs\.trae\skills\bxhs-backend-change-loop\scripts\probe_backend.py
   ```

### 4. 前端检查（TSX/TS 改动后）

- 所有 Edit 完成后再调用一次 GetDiagnostics（不要与 Edit 并行）。区分**历史遗留 Hint**（`document.execCommand`、`destroyOnClose`、`addonAfter`、`dropdownRender` 弃用）与本次新增 Error；注意用户/其他会话可能在并发编辑同一大文件，行号会漂移，编辑前重新 Read/Grep 定位。
- Vite 按需编译检查（返回 200 且 Content.Length 为 MB 级即转换通过）：

  ```powershell
  Invoke-WebRequest -UseBasicParsing -Uri "http://localhost:3000/src/pages/OASystem.tsx" -TimeoutSec 30
  ```

  PowerShell 5 对响应里中文的匹配可能因编码失败，断言时优先匹配新增的 ASCII 标识符（如 `absentGroups`、`groupOptions`）。
- Vite HMR 会自动生效，无需重启 3000；若 3000 未监听，在 `e:\bxhs\frontend` 用 `npm.cmd run dev` 后台启动（PS5 下用 `.cmd`，不要用 `npm.ps1`）。

### 5. 收尾

- 删除 Temp 验证脚本与输出文件（DeleteFile），不要把一次性验证脚本放进工作区。
- 最终中文回复中，文件/代码引用用 `file:///e:/bxhs/...#Lxx-Lyy` 可点击绝对链接，并说明后端新 PID 与验证数据结论。

## PowerShell 5 红线

- 不支持 `&&` / `||`：用 `;` 分隔，条件执行用 `if ($LASTEXITCODE -eq 0) {...}`。
- 不用 Linux 语法（`mkdir -p`、`rm -rf`、`grep -r`、`cat`、heredoc 等）；搜索用 Grep 工具，读文件用 Read，建目录用 `New-Item -ItemType Directory -Force`。
- 不调用 `cmd /c`；不内联 `python -c` 跑多行中文脚本。
- 避免任何会挂起等待输入的命令；后台长服务一律 `run_in_background`。

## 本项目已知数据坑

- `oa_tea_orders` 与 `users` 表 collation 不一致，直接 JOIN 可能报 MySQL 1267；现有做法是订单和 users 分两条 SQL 查询、Python 按 username 合并。确需 JOIN 时在关联条件加 `COLLATE utf8mb4_unicode_ci`。
- 角色以 `users.role_id -> roles.id`（同租户、`roles.deleted_at IS NULL`）为准；`users.role` 是不可靠的历史 code 冗余（例如 k 的 role 为 operator 但 role_id=2 是管理员）。
- 中文姓名拼音排序：后端可用 `name.encode("gbk", errors="replace")` 做近似 key（生僻字在 GBK 二级字库可能不准），前端再用 `localeCompare(name, "zh-Hans-CN", { sensitivity: "base", numeric: true })` 兜底；排序要带 username 次键保证稳定。
- 下午茶统计口径基准（改动后应复核一致）：租户1 `2026-12-18` 排除 k/test → 应点 54、已点 10、未点 44、12 批次、49 杯、¥750.20；租户6 `2026-12-15` → 11/3/8、¥132。
