# 项目变更日志 (CHANGE LOG)

记录所有针对此项目的开发操作、代码修改、文档更新等。

---

## 2026-12-15

### [前端+后端] 海外仓同步改为每天 21:00 定时任务；库存机器人左上角同步信息随同步自动更新
- **背景**：海外仓每日同步原默认 8:00；库存机器人左上角「海外仓: N 个 · MM-DD HH:mm」仅在手动同步/切回页签时刷新，每天 21:00 定时任务在后台跑完时已打开的页面看不到新同步时间和 SKU 数
- **操作**：
  1. `backend/config.py`：`OVERSEAS_SYNC_HOUR` 默认 8 → **21**（晚上 9 点，仍可在「系统设置 → 定时任务设置」修改，任务 id `overseas_inventory_sync`）；`scheduler_config_service.py` 注册表默认/兜底同步改为 21；`scheduler.py`、`overseas_inventory_service.py` 相关 8:00 注释更新为 21:00（启动补跑边界随配置动态取 21:00）
  2. `frontend/src/pages/InventoryBot.tsx`：新增海外仓同步状态监听 effect（页签激活时每 5s 查一次 `sync-overseas-status`，隐藏时暂停）——发现运行中则接入现有进度轮询（按钮显示进度，完成后刷新列表与左上角同步信息）；发现外部（定时任务/其他页面）已完成（`finished_at` 变化）则静默刷新 `overseas-summary` 与列表海外仓列
  3. `pollOverseasStatus` 记录已见 `finished_at` 避免与监听重复刷新，并支持静默刷新（定时任务触发时不出现表格 loading 遮罩、不清空勾选）；刷新回调改用 ref 读取最新筛选/分页闭包
- **涉及文件**：`backend/config.py`、`backend/services/scheduler_config_service.py`、`backend/services/scheduler.py`、`backend/services/overseas_inventory_service.py`、`frontend/src/pages/InventoryBot.tsx`
- **验证**：`py_compile` 通过；`get_registry()['overseas_inventory_sync'].trigger == {'type':'cron','hour':21,'minute':0}`、`OVERSEAS_SYNC_HOUR == 21`（库内 `scheduler_tasks` 无该任务覆盖配置，默认即时生效）；`pytest tests/test_product_lib_coverage.py` 13 passed；`tsc --noEmit` 改动文件无新增报错；`npm run build` 通过（12.38s）；Playwright mock 实测：初始角标 `10 / 12-14 21:00` → 模拟定时任务运行中（30%→80%，同步按钮显示进度）→ 完成后角标自动更新为 `25 / 12-15 21:00` 且无 Spin 遮罩 → 外部快速完成（仅 finished_at 变化）角标自动更新为 `30 / 12-15 21:10`，期间均触发 `overseas-summary` 刷新；无运行时报错

### [前端] 媒体任务中心页签常驻缓存（keep-alive）：切回保留状态、静默刷新最新数据、隐藏暂停轮询
- **背景**：媒体任务中心（`/video-upload`）原先经 `<Outlet/>` 渲染，每次切走即卸载，切回重挂后阶段页签回到「待提交」第 1 页、筛选/勾选/滚动全部重置且整表重新 loading 拉取，既浪费请求也影响使用
- **操作**：
  1. `KeepAliveHost.tsx`：`KEEP_ALIVE_PATHS` 加入 `/video-upload` → `<VideoUploadCenter active={active} />`；`App.tsx` 的 `/video-upload` 路由改为 `element={null}`（`/video-binding-review` 仍直挂组件，不受影响）
  2. `VideoUploadCenter.tsx`：新增可选 `active` prop。首次进入（首次挂载）仍走原初始化逻辑显示默认「待提交」第 1 页；`active` 由 false→true（从其他页签返回）时保留阶段页签/分页/筛选/关键词/勾选等全部状态，仅调用现有 `load(true)` 静默拉取最新列表与计数（不置 `loading` 表格遮罩、失败不弹错，旧数据保持展示直到新数据无缝替换）
  3. 表格滚动位置：`.media-task-table` 的 `.ant-table-body` 滚动时记录 `scrollTop`（scroll 不冒泡，用 `onScrollCapture` 捕获；`display:none` 隐藏期间可能丢失），返回时在 rAF 中恢复
  4. 资源优化：忙碌状态（排队中/生成中/高清中/上传中）的 10s 轮询在页签隐藏时暂停（`active=false` 不建定时器），返回时由激活刷新立即拉取最新状态后自动恢复轮询
- **涉及文件**：`frontend/src/components/KeepAliveHost.tsx`、`frontend/src/App.tsx`、`frontend/src/pages/VideoUploadCenter.tsx`
- **验证**：`tsc --noEmit` 改动文件无新增报错；`npm run build` 通过（11.95s）；Playwright 实测（路由拦截 mock 鉴权与 `/api/media-requests`，挂起刷新请求模拟慢网络）：首次打开默认「待提交」第 1 页/空关键词/共 45 条 → 关键词 `MR` + 翻第 2 页 + 表格滚动 899px + 勾选首行 → 切「首页」页签 → 后端更新数据（共 99 条 + 行内容更新并带「生成中」触发轮询）并挂起返回请求 → 切回「媒体任务中心」：在途期间无 Spin 遮罩、旧数据与页签/页码/关键词/滚动/勾选全部保留；放行后无缝更新为最新数据且状态不变；隐藏 10.8s 内 0 次列表轮询请求（轮询已暂停），返回后立即发出 `GET /api/media-requests?stage=待提交&page=2&page_size=20&keyword=MR` 刷新请求；无运行时报错

### [前端] 库存机器人页签常驻缓存（keep-alive）：切回保留页面状态，返回时静默刷新最新数据
- **背景**：库存机器人经 `<Outlet/>` 渲染，切换页签即卸载重挂，筛选/搜索/分页/排序/滚动位置全部重置为默认页
- **操作**：
  1. `KeepAliveHost.tsx`：`KEEP_ALIVE_PATHS` 加入 `/inventory`；渲染函数签名扩展为 `(active: boolean) => ReactNode`，向缓存页透传是否激活（既有两页无需改动）；`App.tsx` 的 `/inventory` 路由改为 `element={null}`（由 KeepAliveHost 常驻渲染），移除 `InventoryBot` 直接导入
  2. `InventoryBot.tsx`：新增可选 `active` prop。首次进入（首次挂载）仍走原初始化 effect 显示默认第 1 页；`active` 由 false→true（从其他页签返回）时保留全部 UI 状态，仅按当前搜索/筛选/排序/分页静默刷新：概览、列表（当前页）、本地仓汇总、海外仓汇总、筛选选项（店铺/国家联动）、已展开父行的子行明细（`fetchChildrenForParent` 抽取复用，静默失败保留旧明细）
  3. 滚动位置：根容器 `.inv-page-scroll` 滚动时记录 `scrollTop`（隐藏期间可能丢失），返回时在 rAF 中恢复；同时保持 `display:none` 隐藏不卸载（筛选、分页、展开行、列设置等 React 状态天然保留）
  4. 返回刷新「无感」：`fetchOverview` / `fetchInventoryList` 新增 `silent` 参数（返回页签传 `true`）——不置 `overviewLoading`（KPI 区 Spin 遮罩）/`tableLoading`（表格遮罩 + 刷新按钮转圈）、不清空勾选（仅剔除已不在当前列表的 id）、失败/覆盖度降级不弹错且保留旧数据；新数据返回后无缝替换，全程无遮挡无闪烁
  5. 副作用兼容：海外仓/飞书同步/补货计算轮询在页面隐藏期间继续运行（任务本就在服务端跑，进度更实时），无新增定时器泄漏
- **涉及文件**：`frontend/src/components/KeepAliveHost.tsx`、`frontend/src/App.tsx`、`frontend/src/pages/InventoryBot.tsx`
- **验证**：`tsc --noEmit` 改动文件无新增报错（仅存量 `UploadProps` 未使用）；`npm run build` 通过（12.26s）；Playwright 实测（路由拦截 mock 鉴权与库存接口，避免影响真实数据）：首次打开默认第 1 页/空搜索 → 搜索 `US` + 翻第 2 页 + 滚动 276px + 勾选首行 → 切「首页」页签 → 后端概览数量改为 99 并挂起刷新请求（模拟慢网络） → 切回「库存机器人」：在途期间无 Spin 遮罩/表格遮罩/按钮 loading、旧数据与勾选/滚动/搜索/页码全部保留；放行响应后概览无缝更新为 99、勾选仍在、滚动不变，返回即触发 `overview`、`search?page=2&keyword=US`、`filter-options` 等刷新请求；无运行时报错

### [前端+后端] 产品库收录统计纳入共享库存子行：父行整体口径、子行独立判定且可筛选
- **口径变更**（原口径：`summary_flag='共享库存'` 子行在覆盖度 SQL 阶段直接排除、永不判定）：
  1. 覆盖度服务扫描范围改为主行 ∪ 共享库存子行 ∪ 汇总行：父行（`summary_flag='是'`，拼接 SKU 任一段命中即已收录）展示产品**整体**收录情况，不变；子行按自身单店 SKU/ASIN **独立**判定（可能出现父行整体已收录、个别子行未收录的部分映射场景）
  2. 「仅未收录」视图放开共享子行可见性（复用等级池的 `include_shared_children` 参数；`missing_ids` 已限定集合，不会混入已收录子行）→ 未收录子行可被筛选出来；全部视图仍保持「子行仅孤儿可见」的主列表口径
  3. 概览「产品库未收录」计数与列表同口径（改用放开子行可见性的独立子查询求交，原 `joined` 会漏计非孤儿未收录子行）
  4. `GET /restock/summary-children` 逐子行返回 `product_lib_status/issue/action` 三态（复用覆盖度 60s 结果缓存，失败降级不阻塞展开），并新增 `sales_window/min_sales` Query 参数，前端展开父行时透传当前口径
  5. 前端子行列包装对「产品库状态」列复用主列渲染（Tag + 问题类型/建议 Tooltip），子行展开明细中真实展示收录状态（原非白名单列一律显示 `-`）
  6. 连带影响：领星「同步产品/信息」的未收录候选集自然纳入子行（子行单店 SKU 比父行拼接值更利于精确建档），无需改动
- **涉及文件**：`backend/services/product_lib_coverage_service.py`、`backend/services/inventory_service.py`、`backend/routers/restock.py`、`frontend/src/api.ts`、`frontend/src/pages/InventoryBot.tsx`、`backend/tests/test_product_lib_coverage.py`
- **验证**：`pytest tests/test_product_lib_coverage.py` 13 passed（含新增 `test_shared_children_judged_individually`、`test_missing_view_includes_shared_children`，并按新口径更新 `test_exclude_summary`）；`pytest -k "coverage or inventory or restock or lingxing or replenish"` 32 passed；`tsc --noEmit` 本次改动文件无新增报错（仅存量错误）


## 2026-12-10

### [前端+后端] 出库附件列表拆分：发票/箱唛独立两列，发票支持多张
- 出库列表原「附件」列拆为「发票」「箱唛」「备货」三列：发票/箱唛均支持多附件（单张直显链接，多张显示 ×N 悬浮列表）；备货列显示位置+实拍照片悬浮
- 发票存储结构变更：invoice_url/invoice_name（单张，上传覆盖）→ invoice_urls/invoice_names（JSON 数组，上传追加，名称与 URL 一一对应）；init_db 自动迁移旧数据并删除旧列
- 附件写入/删除统一为按 URL 追加/单删（发票与箱唛行为一致）；删除按 URL 精确删除并保持名称数组对齐，状态随剩余数量联动
- 人工上传发票改为多选；详情/编辑弹窗发票逐张显示原名并可单张删除



### [前端+后端] 出库附件支持删除；弹窗尺寸统一
- **操作**：
  1. 查看/编辑弹窗的「发票附件 / 箱唛附件」增加删除能力：发票链接旁红色删除按钮（确认弹窗），删除即清空发票字段与状态；箱唛每张链接旁可单张删除（也可后续扩展清空全部），删除后状态回「未上传」
  2. 后端新增 `POST /api/outbound-orders/{id}/delete-attachment`（body: task_type + url(箱唛指定一张)；`outbound:edit` 鉴权；仅非已取消单可操作；TOS 对象同步删除——对象按单命名仅本单引用，删除安全）
  3. 修复隐患：附件对象名补 `{rand4}` 随机后缀（原秒级时间戳在 RPA 同秒回传多张箱唛时对象 key 撞车互相覆盖）
  4. 查看/编辑/新增弹窗统一 900 宽（点「编辑」原地切换不再跳变）；编辑态也显示附件分区可上传（原仅查看态）
- **涉及文件**：`backend/routers/outbound.py`、`frontend/src/api.ts`、`frontend/src/pages/OutboundManagement.tsx`
- **验证**：`npm run build` 通过；接口实测——删指定箱唛（DB 剩 2 张 + TOS 对象确认已删）、删发票（字段/状态清空）、删不存在 404、清空箱唛状态回 NULL；测试单已清理；后端已重启

## 2026-12-10

### [后端] demo 账号演示数据种子脚本（供应商/产品/采购/入库/出库）
- **操作**：新增 `backend/scripts/seed_demo_data.py`，向主库 demo 租户（tenant 6「demo的个人公司」，用户 demo/37）灌入进销存演示数据，**幂等可重复执行**（按单号/编码/名称去重）：
  - 供应商 ×4：金讯五金/蓝海电子/晨昊包装/优品塑胶（含联系人/电话/地址/备注）；软删占位供应商「11」
  - 产品 ×3：D6-CP-00009 编织数据线、D6-CP-00010 车载磁吸无线充、D6-AC-00004 硅胶垫片（延续 D6 编码风格）
  - 采购单 ×3：draft / approved / completed（明细带供应商名称，金额自动汇总）
  - 入库单 ×2（confirmed）：一张挂 PO 完成全收、一张直入；自动生成 4 个库存批次（沿用 `B01{产品ID}-{日期}-{时间}` 批次号规范）并重算 `products.local_quantity/local_warehouse`
  - 出库单 ×3：OB…001 草稿**缺物流三要素**（演示必填拦截）、OB…002 草稿物流齐全+备货位置（演示可直接出库）、OB…003 已审批 shipment_fba（真实扣批次 140：350→320，含 batch_details 扣减明细，local_quantity 同步 420）
- **用途**：配合新的出库物流/重量/备货/RPA附件功能做客户演示
- **涉及文件**：`backend/scripts/seed_demo_data.py`（新增）
- **验证**：执行成功（4供应商/3产品/3采购/2入库/4批次/3出库）；重复执行全部跳过；批次余量与产品本地库存一致

## 2026-12-09

### [前端+后端] 菜单顺序调整 + 附件 TOS 存储命名规范统一
- **操作**：
  1. 「发货管理」菜单移至「入库管理」与「出库管理」之间（供应链管理分组）
  2. 统一附件 TOS 存储目录与命名规范（原先备货照片/供应商资料为 UUID 裸名，无业务含义）：
     - 发票：`uploads/outbound/invoice/{出库单号}_invoice_{时间戳}{rand4}.{ext}`（覆盖式）
     - 箱唛：`uploads/outbound/box_label/{出库单号}_boxlabel_{时间戳}{rand4}.{ext}`（追加式）
     - 备货照片：`uploads/outbound/goods/{出库单号}_goods_{时间戳}{rand4}.{ext}`（原 `outbound-goods/` UUID 命名废弃，前端改传 custom_name）
     - 供应商资料：`uploads/supplier-docs/{供应商ID}_{类型码}_{时间戳}{rand4}.{ext}`，类型码=price_list/tracking/tax/receipt
  3. `{rand4}` = uuid4 前 4 位：修复同一秒内多次上传对象 key 撞车问题（原 `{单号}_{秒级时间戳}` 在 RPA 批量回传箱唛时会互相覆盖）
  4. 扩展名保留原始文件后缀；原始文件名统一存库（invoice_name / supplier_documents.file_name），下载展示用原名；RPA 回传与人工上传共用同一套规则（抽公共函数 `_build_outbound_attachment_name` / `_write_outbound_attachment`）
- **涉及文件**：`backend/routers/outbound.py`、`backend/routers/supplier_documents.py`、`frontend/src/pages/OutboundManagement.tsx`、`frontend/src/components/Layout/MainLayout.tsx`
- **验证**：`npm run build` 通过；后端重启后实测落桶 URL——`1_price_list_20261209180836_38ca.xlsx`、`OUTNAME_1_invoice_17968108931aad.pdf`、`OUTNAME_1_boxlabel_17968108965a5e.png`、`outbound/goods/OUTNAME_2_goods_1796811000ab12.jpg` 均符合规范；测试数据与 TOS 对象已清理

### [前端+后端] 出库详情弹窗：发票/箱唛分区手动上传 + 底部编辑按钮；下线「触发RPA」入口
- **操作**：按反馈调整——
  1. 行「操作」下拉移除「触发RPA」菜单项（后端 `POST /{id}/trigger-rpa` 接口保留备用）
  2. 查看出库订单弹窗：底部右侧新增「编辑」按钮（仅草稿/未出库 + `outbound:edit` 权限显示，footer 自定义），点击原地切换为编辑模式
  3. 详情弹窗「发票 / 箱唛（RPA自动上传）」合并区块拆为「发票附件」「箱唛附件」两个独立分区，各带「上传发票 / 上传箱唛」按钮（`outbound:edit` 且非已取消可传；发票覆盖、箱唛可多选追加），上传成功后弹窗内容与列表即时同步；移除原「触发RPA」按钮
- **后端**：新增 `POST /api/outbound-orders/{id}/upload-attachment`（multipart task_type=invoice|box_label + file，`outbound:edit` 鉴权，复用 TOS `outbound/invoice|box_label/` 与发票覆盖/箱唛追加落库逻辑——抽公共函数 `_write_outbound_attachment`，RPA 回传接口同步复用）
- **涉及文件**：`backend/routers/outbound.py`、`frontend/src/api.ts`、`frontend/src/pages/OutboundManagement.tsx`
- **验证**：`npm run build` 通过；接口实测草稿单人工上传发票（状态置已完成）+ 箱唛×2 追加 + 非法 task_type 400；测试数据已清理；后端已重启

### [前端] 出库弹窗交互微调：去掉蓝色提示条，物流/渠道/重量改表单必填
- **操作**：按反馈调整两处 UI——
  1. 新增/编辑出库单弹窗：删除「物流公司、发货渠道、重量（公斤）为点出库必填项…」蓝色 Alert；三个字段改为 `Form.Item required`（红色星号 + 提交校验「请输入物流公司/发货渠道/重量（公斤）」），查看态不加校验
  2. 备货照片/位置弹窗：删除顶部蓝色 Alert；「备货位置（仓库哪个位置）」标签改为「备货位置」
- **说明**：旧草稿单缺必填字段时，编辑保存会被表单拦截强制补全；存量订单点出库仍受列表按钮禁用 + 后端 400 双重校验保护
- **涉及文件**：`frontend/src/pages/OutboundManagement.tsx`
- **验证**：`npm run build` 通过；已移除文案全局检索为空

### [前端+后端] 供应商资料上传页 + 出库管理物流/重量/备货字段 + RPA发票/箱唛自动上传
- **操作**：
  1. 供应商管理新增「供应商资料」页：供应商可归档上传价格表 / 轨迹表 / 税金单 / 签收证明四类附件（TOS 存储，软删除）
  2. 发货/出库管理：出库单新增物流公司、发货渠道、重量（公斤）三个审批必填字段 + 备货位置与备货照片；新增发票附件、箱唛附件（RPA 自动上传）
  3. 点出库（审批）成功后自动写飞书多维表触发 RPA：一条「发票」任务（RPA 按票做发票）+ 一条「箱唛」任务（RPA 从亚马逊下载箱唛），RPA 处理完后回调上传附件
- **供应商资料页**（新页面 `/supplier-documents`，菜单「供应链管理 → 供应商资料」，权限复用 `supplier:view/create/delete`）：
  - 筛选：供应商下拉 / 附件类型 / 文件名·供应商·备注搜索；表格列：供应商、类型（彩色 Tag）、文件名（点击预览/下载）、备注、上传人、上传时间、操作
  - 上传弹窗：供应商（必填）+ 类型（必填）+ 文件（多选，图片/PDF/Excel/Word/ZIP ≤20MB）+ 备注；逐文件上传并汇总成败
  - 后端：新表 `supplier_documents`（tenant/supplier_id/doc_type/file_url/file_name/notes/uploaded_by，软删除）；接口 `GET/POST/DELETE /api/supplier-documents/`；文件存 TOS `supplier-docs/`；非法类型/超限/空文件均有明确 400
- **出库管理（`OutboundManagement.tsx` + `routers/outbound.py`）**：
  - 表单弹窗新增：物流公司、发货渠道、重量公斤（InputNumber, addonAfter kg）、备货位置、备货照片（picture-card 上传，view 态 Image.PreviewGroup）
  - 必填才能点出库：列表「审批」按钮改「出库」，缺任一必填字段时禁用并 Tooltip 提示；批量审批自动跳过缺字段单并弹窗确认；后端 confirm 强校验（400：出库前必须填写：物流公司、发货渠道、重量（公斤））
  - 表格新增列：物流公司 / 发货渠道 / 重量(kg) / 附件（发票链接或 RPA 状态 Tag、箱唛×N Popover 链接、备货照×N 悬浮预览）；详情弹窗展示全部新字段 + 发票/箱唛附件 + 「触发RPA」按钮
  - 行菜单新增「备货照片/位置」（草稿与已审批均可补传，追加模式）与「触发RPA」（已审批单手动重触发）
  - 新接口：`PUT /{id}/goods`（追加备货照片+位置）、`POST /{id}/trigger-rpa`（手动写飞书重触发）、`POST /{id}/rpa-upload`（RPA 免登录回调，`X-Callback-Token` 鉴权，发票覆盖 / 箱唛追加，文件存 TOS `outbound/invoice|box_label/`）
- **RPA 调度（`services/feishu_outbound_rpa_service.py` 新增）**：
  - confirm 成功后 BackgroundTasks 写飞书多维表两条记录（任务类型=发票/箱唛；字段：出库单号/单据ID/物流公司/发货渠道/重量kg/仓库/店铺分组/商品明细/备注/触发时间）
  - env 配置：`FEISHU_OUTBOUND_RPA_BASE_TOKEN` / `FEISHU_OUTBOUND_RPA_TABLE_ID`（表未创建，留空自动停用，confirm 提示未触发）；`RPA_UPLOAD_CALLBACK_TOKEN`（RPA 回传令牌，已在 .env）
  - 写入失败自动把附件状态置「触发失败」，可「操作 → 触发RPA」重试；状态机：未触发 / 待RPA / 已完成 / 触发失败
- **数据库**：`outbound_orders` 幂等补 12 列（logistics_company/shipping_channel/weight_kg/goods_location/goods_images/invoice_url/invoice_name/invoice_status/invoice_uploaded_at/box_label_urls/box_label_status/rpa_triggered_at），`init_db` 实跑确认 12/12 就绪 + `supplier_documents` 建表成功
- **涉及文件**：
  - 后端：`backend/routers/outbound.py`、`backend/routers/supplier_documents.py`（新增）、`backend/services/feishu_outbound_rpa_service.py`（新增）、`backend/models/supplier_document.py`（新增）、`backend/models/inventory_management.py`、`backend/database/database.py`、`backend/config.py`、`backend/main.py`、`backend/.env`
  - 前端：`frontend/src/pages/OutboundManagement.tsx`、`frontend/src/pages/SupplierDocuments.tsx`（新增）、`frontend/src/api.ts`、`frontend/src/App.tsx`、`frontend/src/components/Layout/MainLayout.tsx`
- **验证**：
  - `npm run build` 通过；后端重启后 health 200；`init_db` 幂等补列 12/12、supplier_documents 建表成功
  - 接口实测：创建带新字段出库单 → 缺必填 confirm 返回 400 明确提示 → 补全后进入库存扣减环节 → `PUT /goods` 追加照片成功 → 列表返回全部新字段
  - RPA 回传实测：错令牌 401；正确令牌传发票 → TOS 落桶 + `invoice_status=已完成`；箱唛×2 追加 → `box_label_urls` 数组 + `已完成`；测试数据已清理
  - 供应商资料实测：上传价格表/签收证明成功、非法类型 400、按类型/供应商过滤列表、软删除后 total 减少
## 2026-12-01

### [前端] 方案生成卡文案精简 + 主「立即生成」按钮统一出图入口
- 卡片描述段落移除；「智能设计」按钮改名**「方案生成」**（生成中=「方案生成中…」），卡片标题改为「A+ 方案生成」
- 卡片内**移除独立「生成图片」按钮**——主「立即生成」按钮统一出图入口：存在 AI 方案且文本框有内容时点击「立即生成」走方案生图（gpt_direct 直连；普通A+ 内容组逐张），按钮文案显示"AI 方案 · 单幅横幅/内容组张数"；无方案时走原有版式链路
- 卡片操作行仅保留：查看方案详情 / 换一换 / 放弃（提示文案按类型动态）
- 全部 UI 文案统一"智能设计"→"方案生成"（含任务标题前缀【AI方案生成】、成功/失败/警告提示）
- 验证：TS 清零；npm run build 通过

### [前端] 智能设计区位置同步 AI 生视频 + 按类型显示
- 智能设计卡（方案文本框+右下角「智能设计/查看方案」+操作行）从「立即生成」下方的实验入口**移至 A+ 图设置卡片之后**（与生视频"参考图→方案文本框→参数"的布局同构），作为主输入区
- **按类型显示**：仅 `aplus_advanced`（高级A+ 单幅横幅）与 `aplus_normal`（普通A+ 内容组，卡片 extra 显示张数）显示；**品牌A+ / 手机A+ / 未选类型不展示**（走原有链路）
- 卡片标题带类型徽标（1464×600 横幅 / 内容组张数）；底部说明按类型动态；操作行提示文案按类型区分
- 验证：TS 清零；npm run build 通过；`AIImageStudio.tsx` 单文件改动

### [后端+前端] A+ 第六阶段：图片类型纠偏——高级A+ 单幅横幅 / 普通A+ 独立模块 / 提示词精简
- **审计结论（FACT，代码+运行记录证明）**：①三种类型尺寸已统一走 `APLUS_SPECS`（advanced 1464×600 / normal 970×600 / banner 970×300 专用工作流裁切）——尺寸无混用；②品牌A+ 独立链路未受影响；③direct 工作流真实节点核实：无 PE（565/569 不存在），649=TESpeedQwenImage21 是速度优化节点非 PE；④高级A+ 被画成多卡片拼贴的根因=第五阶段把"三层堆叠+卡片层"写成硬性要求且校验器强制"卡片"字样（任务 #144/#145/e54ec582 实拍全是卡片组合）；⑤提示词过长根因=compile_prompt 逐分区堆叠 14 字段+身份锁/基线/风格锁整段重复（实测 3161 字符）；⑥普通A+ 无模块设计能力=版式模板驱动（ai_image_layouts 固定 zones），gpt_direct 只接 advanced
- **实施（最小必要修改）**：
  - 系统提示词 v4：卡片/分栏/多图拼贴降级为**候选手法**（由商品特点决定并说明理由），禁默认五格/三栏/固定45%文字区；无文字模式禁无目的空白 + **商品自带印刷文字保留条款**；高级A+=1 个 banner 设计对象（七段式提示词 300~600 字目标），普通A+=N 个 module 设计对象（每张 970×600 八段式 250~500 字目标）
  - `aplus_page_planner.py`：新增 `parse_design_v4`（策略可追溯字段保留+对象解析+兼容字段合成）与 `compile_banner_prompt`（七段式）/`compile_module_prompt`（八段式）——**Prompt Compiler 按类型分流，同源编译**
  - `design_aplus`：v4 分支（【画面设计】标记）→ 对象数量校验（banner=1 / module=sheet_count）→ 逐对象后端硬过滤复核降级 → 类型化编译；v3/v2 旧格式兼容分支保留
  - 校验器：按 image_type 分流（banner 七段式标记/中文占比/印刷文字条款；module 八段式；旧格式沿用旧规则）——不再强制卡片字样
  - `ai_image_service.py`：普通A+ 内容组逐张提示词（gen 循环与重试循环按 seq 取 `sheet_prompts[seq % n]`）；提交侧携带 sheet_prompts（文本框编辑覆盖第一张）
  - 路由+前端：design API 增加 `sheet_count`；智能设计支持 advanced/normal 类型分流（品牌A+/手机A+ 保持原链路）；提交按设计类型带张数
- **验证**：190 passed（新增 v4 用例 6：banner 单对象/module 内容组解析与编译/类型化校验/对象数）；TS 清零；build 通过
- **涉及文件**：`services/aplus_gpt_design.py`（提示词 v4+类型分流+校验分流）、`services/aplus_page_planner.py`（v4 解析器+两套编译器）、`services/ai_image_service.py`（内容组逐张提示词）、`routers/ai_image.py`（sheet_count）、`frontend/src/api.ts`+`frontend/src/pages/AIImageStudio.tsx`（类型分流提交）、`tests/test_aplus_v4.py`（新增）
- **待办（PENDING）**：5 张参考图（image.webp 等）未出现在可访问目录——真实图片验证（测试 A/B/C）待用户提供参考图后执行

### [后端] A+ 第五阶段：Page Planner / Module Planner / Prompt Compiler（策略池保持不变）
- **架构分层**（任务书第五阶段）：策略池（商业方向，不变）→ Page Planner（页面内容故事）→ Module Planner（模块视觉任务）→ **Prompt Compiler（纯程序编译 Qwen 执行提示词）**；不引入额外付费模型调用（仍为单次 GPT 流式调用，输出文本方案书 v3，程序负责解析/校验/编译）
- **新增 `services/aplus_page_planner.py`**：
  - `parse_plan_v3`：v3 文本方案书解析——【商品卡】（含[使用方式]行→结构/插接关系）+【策略评分】（score_reason/evidence_refs/missing_evidence/filter_reason/辅助策略/10策略得分表，可追溯性 §十一）+【模块规划】（Module Planner 必备字段：module_strategy/marketing_purpose/product_components/required_evidence/scene/visual_subject/composition/camera/lighting/color/subject_position/text_policy/safe_area/forbidden_content）+【coverage_plan】
  - `backend_strategy_check`：**硬过滤后端复核**（§三.2）——whats_included 需真实组件清单、size_compatibility 需真实尺寸数据、comparison_selection 需已验证比较资料、brand_story 需品牌资料、value_proposition 需核心卖点；主策略不合法依次降级（辅助策略→得分表次优），降级记录进 filter_reason
  - `compile_prompt`：**Prompt Compiler**——从模块字段+风格锁+商品事实程序化编译中文分区分镜式执行提示词（画布/身份锁含组件清单与使用方式/视觉风格基线三层/统一风格=风格锁六项/逐分区【内容】=camera+composition+visual_subject+scene+lighting+位置+证据/文字区/负面约束含各模块 forbidden 并集）——布局 JSON 与执行提示词同源，结构性一致由构造保证
  - `validate_page_plan`：模块字段完整性/坐标复用布局校验/营销目的重复检查/组件覆盖检查（§八 coverage_plan 程序复核）/套装总览检查/文字模式联动（text_policy 必填）
- **design_aplus 接入**：v3 分支（【策略评分】标记）→ 硬过滤复核降级 → 编译 → 校验；含【执行提示词】的旧格式走 v2 兼容解析（旧流程不删除）
- **单张高级 A+ 规则**（§五.A）：模块数 2~4、主策略 1 个 + 辅助 ≤1 个、模块营销目的不得重复
- **真实案例验证（蛋糕装饰套装，#145 参考图实跑）**：主策略 whats_included 97 分（评分依据引用[组件][使用方式]）→ 辅助 lifestyle_use_cases → 3 模块（①完成态主题蛋糕主视觉=插签插入蛋糕的使用状态 ②16件全套组成总览 ③插签结构细节辅策略）→ 风格锁六项 → 编译提示词 3161 字全标记齐全；comparison_selection=0 分、brand_story=0 分（无资料硬过滤生效）
- **验证**：新增 22 用例（v3 解析 4 + 后端硬过滤 5 + 编译器 2 + 覆盖校验 3 + 既有回归）；全量 187 passed
- **涉及文件**：`backend/services/aplus_page_planner.py`（新增）、`backend/services/aplus_gpt_design.py`（输出格式 v3+循环分支）、`backend/tests/test_aplus_page_planner.py`（新增）
- **待办**：仙女纸袋/宠物配饰两个案例需真实商品图（用户提供后跑）；新旧规划对照与实际图片比较（§十三）待下轮生成任务

### [后端] A+ 设计规则五项升级（实拍任务 e54ec582 五问修复）
- **触发**：任务实拍（粉熊蛋糕装饰，卡片风格已成型）暴露五问题：①右侧大面积无目的空白；②泰迪熊/木马无独立展示、彩虹只在主视觉、全套组成无完整呈现、模块无营销层次；③**商品结构改变**（球形插签长杆→圆形底座、花朵长杆→短杆底座、5白+5粉分组不可靠对应）——商品真实性问题；④卡片体系松散（边框粗细不一/尺寸无层级/无阅读顺序）；⑤营销信息缺失（文字模式无标题卖点、无文字模式无套装组成视觉表达）
- **多图核实**：设计 GPT（全部参考图压缩传入）与生图 ComfyUI（497 images.image_1..N 全编码）两条链路均已利用多图——问题在提示词规则未强制逐图结构锁定与使用状态，非链路缺陷
- **规则升级（DESIGN_SYSTEM_PROMPT）**：
  1. 多图纪律：多张参考图必须全部纳入分析（主图+细节互补），跨图交叉核对组件结构与数量分组
  2. **套装完整性与商品结构保真（最高优先级）**：所有组件在分区规划中至少完整出现一次；套装必设「全套组成总览」分区；模块营销层次（主视觉使用状态→组件证明→使用场景→文案区）；**主视觉必须展示真实使用状态（插签插在蛋糕上/贴纸贴上墙/组装完成态）**；结构保真——杆状商品锁定长杆结构（球形插签=细长杆+顶部球体，**不得画成带底座的立式摆件**）
  3. 卡片体系统一：同边框/圆角/投影；1 主卡+N 辅卡尺寸层级；对齐网格；阅读顺序明确（主→辅→文案）
  4. 无文字模式禁止无目的空白：剩余区域用商品视觉组织，排版负空间 ≤15% 且必须位于标题位
  5. 排版层强化：允许文字时大标题+副标题+件数/尺寸信息条
- **final_prompt 骨架**：身份锁增加"结构与使用方式逐组件锁定"；负面约束增加"改变商品结构（长杆改底座/杆长变短）"禁令；分区粒度增加"主视觉必须使用状态"+"套装必设总览分区"
- **校验器**：画布覆盖率阈值 0.50→**0.75**（无目的空洞留白判败）；新增结构/使用方式锁定检查、套装缺总览检查（解析器新增 [组件] 行→组件清单提取）；新增 3 用例
- **验证**：173 passed
- **涉及文件**：`backend/services/aplus_gpt_design.py`、`backend/tests/test_aplus_gpt_design.py`

## 2026-11-30

### [后端] A+ 设计固化"三层堆叠"高级感视觉基线（对标头部卖家后期合成风格）
- **触发**：用户给出对标参考图（吹风机 Premium A+："Your Style, Your Hue" 标题 + 真实卧室场景背景 + 圆角白框商品卡片错落叠放），判定最新生成（任务 #145，16 件套蛋糕装饰）仍是"商品平铺陈列照"，无高级感——参考图的高级感来自三层堆叠的后期合成结构
- **任务 #145 实拍诊断**：所有组件平铺在同一石材台面+纯色渐变背景墙，无真实场景、无卡片层次、无排版层——文字模式为无文字时连排版负空间也未强化
- **重构（视觉风格基线固化进设计系统）**：DESIGN_SYSTEM_PROMPT 新增【视觉风格基线】硬性要求——
  1. **背景层**：真实使用场景摄影实景（甜品台/料理台/梳妆台，有陈设/景深/窗光），禁纯色无缝背景墙与摄影棚灰底
  2. **卡片层**：商品（或使用瞬间）装入**圆角白框照片卡片**——柔和投影、±3~6 度微旋、大小不一、错落叠放、边缘压过背景陈设；卡片内商品受身份锁约束
  3. **排版层**：允许文字模式 → 大标题+副标题排版（文案仅来自真实卖点，风格对标 "Your Style, Your Hue"）；无文字模式 → 干净负空间但保留标题位构图
  4. **色彩呼应**：商品主色出现在环境装饰（气球/花艺/桌布/织物）
- **final_prompt 骨架**：新增【视觉风格基线】小节（背景层/卡片层/排版层/色彩呼应逐项写实）；分区【内容】粒度要求改为卡片摆放/叠放/投影/卡内商品呈现；负面约束新增"商品平铺陈列照"禁令
- **校验器**：final_prompt 必须含【视觉风格基线】+ 卡片/排版层描述，缺失判败（新增 2 用例：缺基线/平铺写法判败）
- **验证**：171 passed
- **涉及文件**：`backend/services/aplus_gpt_design.py`、`backend/tests/test_aplus_gpt_design.py`

### [后端] A+ 设计输出改用文本方案书 + 宽松解析（复刻生视频 parse_voiceover_plan_text 机制）
- **触发**（日志实锤）：第 1 次尝试流式生成 10398 字但 **JSON 解析失败**（大 JSON 含多行中文长字符串，转义/截断易碎）；第 2 次纠错回喂的是 `{}`（解析失败后的空对象）导致纠错无效，仍输出不合规 final_prompt
- **对标发现**：生视频方案生成早已弃用 JSON——输出**纯文本方案书**（[标签] 字段+方案段+分镜段）+ 宽松文本解析，天然免疫转义/截断问题
- **重构**：
  - DESIGN_SYSTEM_PROMPT 输出格式改为五段文本方案书：【商品卡】（[品名][品类][颜色][材质][组件][核心卖点][使用场景][待确认]）→【方案】（方案名/主策略/策略得分/营销目标/消费者需求/摘要/内容叙事）→【模块规划】（· module_01｜标题｜目标｜内容｜文字要求｜对应分区）→【空间布局】（布局类型 + [分区N]：标题｜role=…｜x=… y=… w=… h=… + 【内容】≥60字）→【执行提示词】（其后内容整体原文直传）
  - 新增 `parse_design_text()` 宽松解析器（对标 `parse_voiceover_plan_text`）：逐段/逐行正则提取，缺段以错误清单返回并回喂纠错（纠错带上一轮真实文本片段，不再是空对象）
  - 流式调用不再传 response_format（纯文本模式，与生视频一致）；提示语言行改为 Chinese
- **验证**：169 passed（新增解析器 4 用例：全文本/缺段/畸形分区行/空输入）
- **涉及文件**：`backend/services/aplus_gpt_design.py`、`backend/tests/test_aplus_gpt_design.py`

### [后端+前端] A+ 设计输出重构：中文分区分镜式（复刻 AI 生视频的分镜粒度机制）
- **触发**：任务 #144（B-森语粉熊蛋糕装饰，prompt_id d2581c76）实拍——图片不达标（右侧组件陈列悬浮拼贴无落地、"HAPPY"字样、整体似产品陈列照而非 A+ 商业设计）+ 输出文案为 3001 字英文散文式 prompt（A-H 段落），不像生视频的中文结构分明
- **机制研究（生视频为什么好）**：视频方案是中文结构化分镜——每个【镜头】带【视角标注】（俯拍/特写/手持）+ ≥60 字具体画面描述（动作/道具/光影明确），模型按粒度精确执行；A+ 旧版把空间关系压缩成英文长文，Qwen 执行松散
- **重构（分区 = 分镜）**：DESIGN_SYSTEM_PROMPT 要求 final_prompt 为**全中文结构化执行提示词**，骨架 = 【画布规格】【商品身份锁】【统一风格】+ 逐分区【分区N】角色/位置/占比 + **【内容】（必须以【视角/构图标注】开头，≥60 字，具体到商品摆放姿态/台面背景/道具位置关系/光影景深/相邻衔接）** + 【文字区说明】+【负面约束】；组件陈列分区必须写明"逐件立于台面带真实接触阴影，绝不悬浮"
- **语言规则**：方案书所有字段（方案名/目标/摘要/叙事/模块/区域描述/事实卡）全部中文（关键术语可带英文括号）——方案书与生视频同款中文结构分明
- **校验器同步**：中文占比 ≥30%（英文散文直接判败）、必须含【分区】+【内容】粒度段、【商品身份锁】、【负面约束】、画布数值；单测夹具/断言同步（28 用例）
- **前端**：弹窗与方案书标签改为【执行提示词（中文结构化分区分镜式）】
- **验证**：165 passed；TS 清零；npm run build 通过
- **涉及文件**：`backend/services/aplus_gpt_design.py`（系统提示词重构+校验器）、`backend/tests/test_aplus_gpt_design.py`、`frontend/src/pages/AIImageStudio.tsx`

### [后端] A+ 智能设计"卡死"诊断与修复：根因为非流式调用超时，切换为生视频同款流式机制
- **现象**：智能设计长时间停留"设计中"后落 failed，错误 `Request timed out.`——完整设计 JSON 输出量大（10 策略评分+模块+布局 regions+完整英文 Prompt，2~5 分钟），旧调用 180s 单次硬超时三次全被掐断（累计 7.5 分钟像卡死）
- **根因对比**（为什么生视频不超时）：生视频方案生成走**流式** `_call_vision_stream_sync`（stream=True，read timeout 只约束相邻 token 块间隔，每秒都有 token 永不触发；默认 600s；断流返回已收部分不整次作废）；A+ 旧实现走**非流式** `_create_chat_completion`（整包响应，超时=总等待时间）
- **修复**：
  - 设计调用切换为与生视频同机制的**流式调用**：复用 `_call_vision_stream_sync`（向后兼容增加可选 `response_format` 参数，流式同样支持 JSON mode），间隔超时对齐生视频 600s——长 JSON 生成不再被整体超时掐断，断流还能拿部分结果
  - 三层兜底保留：设计总时限 480s（跨尝试）、后台线程看门狗 600s（防 AI 调用槽 ai_call_slot 容量 3 被其他业务占满时无限阻塞）、状态轮询自愈（designing 行超 8 分钟无进展自动落 failed——进程重启/线程意外死亡也能自愈）
  - `models/aplus_design.py` 的 `final_prompt` 改 nullable（designing 预创建行为空）+ init_db 幂等 MODIFY 修正存量表约束 + 预创建行防御写空串（修 "Column 'final_prompt' cannot be null" 1048 报错）
- **验证**：164 passed（含流式 mock 断言：模型必须是 gpt-5.6-terra、必须走流式且用设计专用间隔超时）
- **追加修复（任务 #143「final_prompt 为空」）**：前端 createTask 的 `concept_id` 只加进了 TS 类型**从未 append 进 FormData** → 后端 concept_id=None、gpt_design=None → 生成线程报"final_prompt 为空"。修复：① api.ts 补 `formData.append("concept_id", ...)`；② 提交期快速失败（gpt_direct 缺 concept_id 直接报"请先完成智能设计"，不再落库后在线程里报模糊错误）；③ 设计行 concept_id 全程固定（预生成 ID 传入 design_aplus，designing→active 轮询期间 ID 不变）；④ 设计进行中禁用「确认并生成图片」（防过期方案提交）
- **涉及文件**：`backend/services/ai_creation_service.py`（_create_chat_completion 可选 timeout、_call_vision_stream_sync 可选 response_format，均向后兼容）、`backend/services/aplus_gpt_design.py`（流式调用+三层兜底+concept_id 稳定）、`backend/services/ai_image_service.py`（提交期校验）、`backend/models/aplus_design.py`、`backend/database/database.py`、`frontend/src/api.ts`、`frontend/src/pages/AIImageStudio.tsx`、`backend/tests/test_aplus_gpt_design.py`

### [后端+前端] A+ 智能设计交互全面对齐 AI 生视频：方案回填可编辑文本框 + 手写直连
- **用户裁定**：不强制"先智能设计才能生图"——与生视频完全同构：方案自动回填提示词文本框（可编辑后提交）、也可直接手写提示词生图；方案保持中文结构化展示
- **前端**：
  - 提示词文本框改为**可编辑**（monospace TextArea）：智能设计完成后自动回填 `final_prompt`（对标生视频"选定方案回填提示词"），用户编辑后的内容即提交内容；编辑内容 localStorage 持久化（切页恢复），提交成功后清理
  - 常驻「生成图片」按钮：文本框有内容即可提交——`concept_id` 有 → 关联设计方案（参考图一致性守卫仅在此分支生效）；无 → 纯文本直连（手写提示词，与生视频"手写直接生成"一致）
  - 「查看方案详情」弹窗：中文结构化方案书（策略/得分/营销目标/叙事/模块/布局 regions/待确认信息/英文 Prompt+SHA）+ 新增「复制方案书」（`buildDesignText` 渲染的中文结构化全文一键复制）
  - 换一换按钮移入常驻按钮行；设计进行中禁用生成
- **后端**：
  - `submit_image_task`/createTask 增 `final_prompt_text`（文本框当前提示词）：非空时优先于方案原文直传；concept_id 无但有 final_prompt_text → 允许纯文本直连（gpt_design 无方案上下文）；两者皆无 → 提交期快速失败
  - prompt_hash 校验语义：用户编辑后 hash 以实际提交文本为准（设计方案 hash 仅在未编辑时严格比对）
- **验证**：164 passed；TS 清零；npm run build 通过
- **涉及文件**：`frontend/src/api.ts`、`frontend/src/pages/AIImageStudio.tsx`、`backend/services/ai_image_service.py`、`backend/routers/ai_image.py`

### [后端+前端] A+ 智能生图系统 V2.0：GPT-5.6-terra 单方案设计 → gpt_direct 直连生图（PE 零调用）
- **决策**（任务书 V2.0 终版 + 用户补充）：推翻"板块化提示词 + PE"方案（aplus_structured 保留兼容），新增 GPT 驱动的 A+ 智能设计系统——GPT-5.6-terra 完成商品事实卡、策略评分（8 核心+2 条件）、唯一主策略、内容叙事、模块规划、结构化空间布局 regions、完整英文 final_prompt；Qwen-Image 2.1 直连执行，**PE 零调用**。**设计生成后台任务化（对标 AI 生视频）：服务端 daemon 线程执行并落库，切页/刷新后凭 localStorage 的 design_request_id 恢复轮询与结果**
- **新增 `services/aplus_gpt_design.py`**：
  - 策略池 8+2（value_proposition/lifestyle_use_cases/feature_detail_proof/size_compatibility/howto_diy/problem_solution/comparison_selection/whats_included + emotional_gifting/brand_story，含硬性过滤条件）
  - 单方案设计器（对标生视频 VOICEOVER_PLAN 模板骨架：策略池+随机规则+全局参数+工作流程+输出格式），显式指定 OPENAI_VISION_MODEL（gpt-5.6-terra，禁止误用 luna）
  - 校验引擎：Schema 校验（策略 key/得分/叙事/模块/事实卡齐全，禁多方案字段）+ 布局校验（8 种布局类型、坐标 0-100、越界、严重重叠>35%、商品区被文字遮挡>20%、文字区空间<4% 画布、覆盖率<50% 空白、画布尺寸一致性）+ final_prompt 校验（≥300 字符、含画布尺寸、含 Product Identity Lock、含 Negative Constraints、含空间布局描述、禁中文）
  - 纠错重试：校验错误回喂 GPT 最多 3 次尝试（记录 attempts），禁止回退 PE/旧 Prompt/多方案伪装
  - final_prompt SHA-256、design_request_id、结构化 DESIGN 日志
  - 方案存储 `aplus_designs` 表（新模型注册 + create_all）：concept_id/完整设计 JSON/strategy/final_prompt/prompt_hash/画布/GPT 模型/version_number/previous_concept_id/status（换一换版本化，旧版 superseded）
- **新增 API**：`POST /ai-image/aplus/design`（**后台任务化**：立即返回 design_request_id，GPT 设计在服务端 daemon 线程执行并落库 designing→active/failed）、`GET /ai-image/aplus/design/status/{design_request_id}`（状态轮询，切页恢复）、`GET /ai-image/aplus/design/{concept_id}`（读取）
- **新增 `gpt_direct` 生图分支**（ai_image_service）：
  - 提交：concept_id 校验方案存在 → 强制 variant=gpt_direct → 落库 concept_id
  - 生成：`_gpt_direct_workflow_path()` 复用 `qwen_image_workflow_aplus_direct.json`（571→497 直连、无 565/572/573/569）；final_prompt 原文直传 571（零拼接：跳过 art_direction/版式/比例尾巴）；`_gpt_direct_evidence` 提交期证据（workflow SHA、pe_nodes 清单、pe_used=false、final_prompt/submitted 双 SHA-256 一致性，不一致禁止提交）
  - 重试同口径：从 aplus_designs 取 final_prompt 原文、强制 direct 工作流、同样证据校验；修复"重试时 variant 提示词被 _build_prompt 重建覆盖"的 bug（板块化与 gpt_direct 均受保护）
- **前端**（交互与 AI 生视频同构）：方案文本框（TextArea monospace，方案生成后自动回填结构化方案书：商品卡/策略/叙事/模块/布局/final_prompt）+ 右下角悬浮「智能设计/查看方案」按钮 + 方案详情弹窗（策略/得分/布局 regions 明细/模块/待确认信息/英文 Prompt 与 SHA/模型耗时，底部「确认并生成图片」「换一换」「放弃」）；后台任务化（切页/刷新凭 localStorage 恢复）；参考图变化与方案不匹配时拦截提交；api.ts 新增 designAplus/getAplusDesignStatus/AplusDesignResult
- **兼容**：aplus_structured 旧任务保持原口径；主副图/品牌横幅/Relay/视频/ComfyUI 全局/任务管理零改动；PE 节点与其工作流保留（其他业务仍用）
- **验证**：新增设计器单测 27 用例（校验引擎/策略池/JSON 提取/单方案流程 mock，含"必须使用 gpt-5.6-terra"断言）；全量 164 passed；`npm run build` 通过
- **涉及文件**：`services/aplus_gpt_design.py`（新增）、`models/aplus_design.py`（新增）、`database/database.py`（注册+2 ALTER）、`services/ai_image_service.py`（gpt_direct 分支+证据+重试修复）、`routers/ai_image.py`（设计 API+concept_id 透传）、`models/ai_image_task.py`（concept_id 列）、`frontend/src/api.ts`、`frontend/src/pages/AIImageStudio.tsx`、`tests/test_aplus_gpt_design.py`（新增）、`docs/plans/2026-11-30_APlus板块化生图链路_coding文档.md`
- **未完成/未测试**（如实标注）：真实商品生图验证（阶段 10-11：需重启后端后对 ≥3 个真实类目跑设计+生图）；strategy_scores 全池评分展示、换一换排除策略的历史版本 UI、策略指定入口未做前端控件（后端已支持）

### [后端+前端] 全面推翻真实素材合成链路 → A+ 板块化生图（走主链路，立即生成零改动）
- **决策**：推翻抠图+空场景+程序合成+Nano Banana 融合的旧实验链路（pymatting CG 不收敛卡死 40min+ 任务 #140/#141、融合"立硬币"贴纸感、背景固定 brief），入口保留并重构为纯 ComfyUI A+ 板块化生图
- **新链路三步**：
  1. 商品理解：复用现有「AI 分析」（analyzeProduct 11 字段商品卡：品名/英文品名/品类/颜色/核心卖点/使用方式/使用场景），可选不分析
  2. 板块化提示词：新增 `services/aplus_structured_prompt.py`——高级A+ 概念重述（1464×600 全宽沉浸式/≤7 富媒体模块/移动端 600×450/内容红线，写入 571 让 PE 真正理解）+ 五板块结构（主视觉/卖点/场景/细节/留白，对标生视频"分镜"）+ PE 行为指令两态（有商品卡=权威锚定不得重新识别；无商品卡=先看图识别再优化）+ 国家/语言/平台/文字模式/附加要求；**排版不传入**（无 layout_ids、无 572 契约）
  3. 提交走主链路：`createTask + prompt_variant=aplus_structured`（provider=local、aplus_advanced、1 张）——插队/重试/取消/耗时 Σgen_seconds/两级提示词详情面板全部自动复刻立即生成
- **实现**：
  - `ai_image_tasks` 新列 `prompt_variant`（init_db 幂等 ALTER）；`submit_image_task` 透传落库
  - `_prepare_and_run` 生成循环与重试循环接入 variant 分支（构造器重建提示词、强制跳过版式、强制走 A+ append 工作流含 PE 且 572 空）——重试与首次同口径
  - asset-compose 生成类端点（submit/prioritize/cancel/recover/recover-all）退役返回 410 提示；保留 list/get/image/media（#133-#141 历史可回看）
  - 启动恢复对遗留非终态实验任务改为 `mark_legacy_failed`（标记"链路已升级"失败并提示新入口，不再接续）
  - 前端：按钮改名「AI 分析生图（实验）」并改走 createTask；移除 assetComposeSubmit/Prioritize/Cancel 等旧 API 与处理函数；旧 asset_compose 记录隐藏插队/取消按钮（保留详情查看）
- **立即生成链路零改动**：variant 仅对新提交任务生效，无 variant 的任务与主副图流程完全不变
- **验证**：新增构造器单测 11 用例（两态 PE 指令/文字两态/五板块/高级A+ 定义/品牌区域/排版零出现）；全量 137 passed；`npm run build` 通过
- **涉及文件**：`backend/services/aplus_structured_prompt.py`（新增）、`backend/services/ai_image_service.py`、`backend/models/ai_image_task.py`、`backend/database/database.py`、`backend/routers/ai_image.py`、`backend/services/asset_compose_service.py`（mark_legacy_failed）、`frontend/src/api.ts`、`frontend/src/pages/AIImageStudio.tsx`、`backend/tests/test_aplus_structured_prompt.py`（新增）、`docs/plans/2026-11-30_APlus板块化生图链路_coding文档.md`（新增）

### [后端+前端] 素材合成通道进行中体验：处理中/生成中状态机、取消、ComfyUI 实际耗时口径、中间产物预览
- **触发**：任务 #137「G-化妆品派对手提袋」运行中反馈：未提交 ComfyUI 显示"生成中"且插队可点必报错；任务卡"生成中 · 0/0 已完成…"无意义；完成态耗时含全流程排队；生成中无取消无预览
- **状态机**：排队中 → **处理中**（抠图/场景设计，未提交 ComfyUI）→ **生成中**（scene_pid 提交后由 `_gen_background` 切换）→ 终态；JSON 与 DB 同步；`STATUS_COLORS` 加"处理中"自动进筛选；插队按钮对 asset_compose 仅"生成中"显示
- **取消**：新增 `POST /ai-image/asset-compose/tasks/{id}/cancel`（`ACS.cancel`：置 cancel_requested + 立即落终态 + 场景在 ComfyUI 排队则 `/queue delete`）；`_run`/`_resume_run`/`_finalize`/`_wait_scene` 共 6 处检查点（`TaskCancelled` 控制流）；`resume()` 终态兼容；前端取消按钮放开 asset_compose（`assetComposeCancel` API + 确认弹窗）
- **耗时口径**：`_wait_scene` 按 history execution_start→success 算 ComfyUI 实际执行时长（复用 `_comfy_gen_seconds`）；result item `gen_seconds = 场景执行 + 融合调用`（不含排队/抠图/设计）→ `_serialize` Σgen_seconds 优先逻辑自动生效，任务卡耗时不再含排队
- **阶段/进度/预览**：`_serialize` 经 `ACS.get_stage_by_db_id` 注入 `stage/progress/preview_image`；任务卡显示"{status} · {阶段} · {progress}%"；结果区进行中展示中间产物预览（场景图独立存 `{task_id}_scene.png` → 融合草稿，完成态清空）
- **验证**：新增 7 用例（取消终态/终态拒绝/检查点/_finalize 尊重取消/gen_seconds/get_stage/resume 跳过已取消）；全量 126 passed；`npm run build` 通过
- **涉及文件**：`backend/services/asset_compose_service.py`、`backend/services/ai_image_service.py`（_serialize 注入）、`backend/routers/ai_image.py`（cancel 端点）、`frontend/src/api.ts`、`frontend/src/pages/AIImageStudio.tsx`、`backend/tests/test_asset_compose_redesign.py`、`docs/plans/2026-11-30_APlus图像编辑路线_coding文档.md`（第 10 节）

### [后端+前端] 素材合成通道融合重设计 v2：推翻固定背景 brief + Nano Banana 2 生成式融合
- **触发**：任务 #136（asset `5defbef338bb`，prompt_id `83be1cc6-...`）实拍确认：柠檬纸盘仍配硬编码"仙园派对"背景（粉牡丹），与产品完全不匹配；程序贴图"立硬币"感依旧 → 用户判定背景固定提示词推翻、融合机制重新设计
- **推翻**：`_SCENE_BRIEF` 仙园派对硬编码 → 中性兜底 brief（仅设计失败时使用）
- **场景产品感知**（`_design_scene`）：视觉模型（OPENAI_VISION_MODEL 通道）读主商品图+品名 → 输出产品专属空场景 brief JSON（匹配使用场景/风格/色彩族）；失败回退不阻断；设计结果落任务 JSON（scene_design），实际提交 brief 落 scene_final_prompt/scene_brief
- **生成式融合**（`_harmonize`）：程序草稿（构图钉位）→ Nano Banana 2 编辑融合——Image2 附商品原图作印刷对照；指令钉死商品像素（印刷/件数/位置/尺寸不变），仅修透视落地/接触阴影/光影统一，消除贴纸感；草稿另存 `{task_id}_draft.png` 可回看
- **永不倒退**：融合失败或 `IMAGE_ASSET_HARMONIZE=false`（config.py 新增开关，默认 True）→ 自动回退草稿，report 记 `harmonized`/`harmonize_error`，note 按状态区分；插队重建工作流改用任务自己的 scene_brief
- **风险标注**：融合经编辑模型重绘，商品像素非 100% 原样（消除贴纸感的代价），印刷细节需人工复核
- **验证**：新增 `tests/test_asset_compose_redesign.py` 8 用例（全 mock 不触网）；全量回归 119 passed；npm run build 通过
- **涉及文件**：`backend/services/asset_compose_service.py`、`backend/config.py`、`frontend/src/pages/AIImageStudio.tsx`、`backend/tests/test_asset_compose_redesign.py`（新增）、`docs/plans/2026-11-30_APlus图像编辑路线_coding文档.md`（第 9 节）

### [后端+前端] A+ 生图方案升级：图像编辑主路线 + 素材合成可观测性补齐与素材门禁
- **背景**：任务 #135「D-蓝黄柠檬纸盘」（provider=asset_compose）产品未完美融入；详情面板不显示 ComfyUI 任务ID/提示词。实拍核实：asset0/1 抠图干净（"白方块"为盘面白色设计），真正问题是 asset2 来自 72×72 小图放大必糊 + 正视图圆形贴透视桌面（"立硬币"感）+ 接触阴影弱——后者属程序侧合成优化，随 B 路线降级搁置
- **方案决策**（详见 `docs/plans/2026-11-30_APlus图像编辑路线_coding文档.md`）：A+ 主路线切换「图像编辑」（商品原图作编辑基底，模型保持商品重绘环境，免抠图免合成）；中转站 Nano Banana 2 已是该范式，做指令增强；本地 Edit-2509 探测未通过（节点在、权重缺），保持关闭并留部署说明
- **可观测性**：
  - `asset_compose_service._gen_background` 落 scene_final_prompt（brief+契约）、`_wait_scene` 捕获 PE 运行时输出（569）存 scene_enhanced_prompt
  - `_db_update` 把 scene_pid 写入 comfy_prompt_ids、result_images[0] 补 prompt_id/final_prompt/enhanced_prompt（失败任务也记 pid 便于排查）
  - 新增 `scripts/backfill_asset_compose_meta.py` 幂等回填：#133/#134/#135 已回填（enhanced 从 ComfyUI history 取回），前端详情面板任务ID/提示词即时生效（渲染逻辑原有，零前端结构改动）
- **素材门禁**：`_gate_asset`（低清 <120px 剔除 / 内切椭圆外浅色残留 >4% 剔除 / matting 失效剔除），明细记 report.rejected，全部剔除则任务失败；`_white_exterior_mask`→`_exterior_mask` 边缘色自适应泛洪（修奶油底规格图掩码不启用的根因）；前端上传文案同步
- **relay A+ 指令增强**：三档 A+ EDIT 指令接入共用基线 APLUS_EDIT_BASELINE（INVENTORY 完整 / 中心裁切安全区 / 画面零文字）
- **探测**：新增 `scripts/probe_comfy_edit.py`（只读），结论 `_probe_edit_output/probe_result.json`：TextEncodeQwenImageEditPlus 节点存在，qwen_image_edit 权重缺失（H3 为 int8_convrot 定制生态）；`IMAGE_APLUS_PROMPT_MODE` 保持 append
- **验证**：pytest test_ai_image_pipeline + test_comfy_priority 111 passed；npm run build 通过；#135 序列化端到端核验（provider_label/prompt_id/final/enhanced 全透出）
- **涉及文件**：
  - `backend/services/asset_compose_service.py`（落库 meta + 门禁 + 掩码泛化）
  - `backend/services/relay_image_service.py`（APLUS_EDIT_BASELINE + 三档指令）
  - `backend/scripts/backfill_asset_compose_meta.py`、`backend/scripts/probe_comfy_edit.py`（新增）
  - `frontend/src/pages/AIImageStudio.tsx`（上传文案）
  - `docs/plans/2026-11-30_APlus图像编辑路线_coding文档.md`（新增）

## 2026-12-09

### [构建/部署] 图片工作台产物入库；修复线上 `/image-workbench` 空白
- **现象（FACT）**：`https://erp.bxhsrpa.com/image-workbench` 打开一片空白。实测 `/image-workbench/index.html`、`sw.js`、`manifest.webmanifest`、`assets/*.js` 全部返回 200 但 `content-type: text/html`、体积 470 字节（ERP 自身入口），即被 SPA fallback 兜走；对照 `/assets/index-0aWvryYQ.js` 返回 200，说明静态服务正常，只是缺工作台子目录
- **根因（FACT）**：`backend/static/` 被 `.gitignore` 整体排除，工作台产物从未入库；而子应用源码（`amazon-image-studio`，独立开源项目）也不在本仓库 → 服务器既无产物也无法构建，`git pull` 后目录为空
- **修改**：
  - `.gitignore`：`backend/static/` 改为 `backend/static/*`（目录被整体排除后其内部否定规则不生效，必须改成排除子项），并加 `!backend/static/image-workbench/`、`!backend/static/image-workbench/**`（全局 `*.png` 规则会命中图标与风格预设图，需一并放行）
  - 新增 `.gitattributes`：`backend/static/image-workbench/** -text`，产物按二进制处理，禁止换行转换，保证与构建结果逐字节一致、重新构建不产生 EOL 噪声 diff
  - 产物入库 11 文件 / 2.6 MB，版本 `index-CAoMUI85.js` + `index-Cnn5kBr_.css`
- **服务器部署注意**：重建 ERP 前端产物时**不要** `rm -rf backend/static`，改用保留子目录的方式，例如 `rsync -a --delete --exclude 'image-workbench/' frontend/dist/ backend/static/`，否则工作台产物会被一起清掉（本次空白的直接诱因）
- **验证**：`git check-ignore` 确认工作台 11 文件全部解除忽略、ERP 产物（`static/index.html`、`static/assets/*`）仍被忽略；`git diff --cached --name-only` 仅 11 个文件、无夹带

### [运维/nginx] erp.bxhsrpa.com 增加工作台反代，修复产物入库后仍空白
- **现象（FACT）**：产物入库并 `git pull` 后，`/image-workbench/index.html` 仍返回 470 字节（ERP 首页）。服务器上 `backend/static/image-workbench/` **已存在**，但站点 nginx `root` 是 `/www/AIBXHS/frontend/dist`，该目录下没有 `image-workbench`，`location /` 的 `try_files $uri $uri/ /index.html` 把请求兜成 ERP 首页
- **根因**：nginx 只反代了 `/api/`，工作台静态路径与它依赖的两个同源代理（`/image-proxy/`、`/api-proxy/`）都没有反代到后端
- **修改（服务器 `/www/server/panel/vhost/nginx/html_erp.bxhsrpa.com.conf`）**：在 `location /api/` 之前新增三个 `location ^~` 前缀匹配，全部 `proxy_pass http://127.0.0.1:8002`（`^~` 必需，否则会被 `location /` 的 try_files 兜走）；`/image-proxy/` 额外 `proxy_read_timeout 120s` + `proxy_buffering off`（大图流式回传）
- **验证**：`/image-workbench/index.html` → 200 / **3586** 字节（引用 `index-CAoMUI85.js`）；`assets/index-CAoMUI85.js` → 200 `application/javascript` 1052064B；`style-presets/bright-retail.png` → 200 `image/png`；`/image-proxy/` → 400 JSON「缺少 X-Image-Url 请求头」、`/api-proxy/test` → 403「该路径不允许经代理访问」（均为后端响应，证明反代生效）；ERP 首页仍 200、`/api/health` 200（无回归）；Playwright 打开工作台页面标题「亚马逊图片工作台」、渲染骨架、无 pageerror
- **注意**：此配置在服务器上，不在仓库；若在宝塔里删除重建站点，需重新加这三个 location 块

### [前端+后端] 高清处理：批量审批 + 申请备注（SKU）；修复驳回弹窗字数与按钮重叠
- **操作**：高清处理表格加勾选批量通过/驳回；变高清提示弹窗加「备注（选填）」；表格新增备注列；修正驳回弹窗 `showCount` 与底部按钮重叠
- **交互（高清处理页 `UpscaleCenter`）**：
  - 有 `upscale:approve` 时表格首列出现勾选框，仅「待审批」行可勾选；卡片右上角固定显示「批量 ⌄」下拉按钮（样式对齐产品管理页：默认按钮 + DownOutlined，不做置灰），菜单为「批量通过 / 批量驳回」，未勾选时点击提示「请先勾选待审批的申请」（原批量工具条已删除）
  - 批量按当前页勾选提交，审批后清空勾选并刷新；轮询或翻页时自动剔除已失效（已被他人审批）的勾选项
  - 新增「备注」列（品名/规格/视频之后、审批之前），超长省略 + 悬停显示全文
  - 驳回弹窗统一支持单条/批量：单条显示品名、批量显示条数，批量时原因统一应用；字数提示 `N / 200` 改为输入框下方独立一行，不再与「取消 / 确认驳回」重叠
- **交互（AI视频页）**：`更多 → 变高清` 第一个提示弹窗新增「备注（选填）」多行输入（最多 200 字，占位示例 SKU + 月销），内容随申请一起提交
- **后端**：
  - `video_upscale_tasks` 新增 `remark VARCHAR(500)`（`init_db` 幂等补列 `AFTER title`）
  - `submit_upscale_task(remark=...)` 落库并在 `_serialize` 返回；列表 `keyword` 同时模糊匹配 `title` 与 `remark`（可按 SKU 搜）
  - 新增 `batch_review_upscale_tasks(..., action=approve|reject)`：批量置审批状态，通过的同时置「排队中」并 `_ensure_worker`，返回 `processed/skipped/message`（已处理/已删除的自动跳过，单次上限 100 条）
  - 接口：`POST /ai-creation/upscale-tasks/batch-approve`、`/batch-reject`（`upscale:approve` 权限）；`POST /upscale-tasks` 支持 `remark` 字段
- **涉及文件**：`frontend/src/pages/UpscaleCenter.tsx`、`frontend/src/pages/AICreationCenter.tsx`、`frontend/src/api.ts`、`backend/models/video_upscale_task.py`、`backend/database/database.py`、`backend/services/upscale_service.py`、`backend/routers/ai_creation.py`
- **验证**：`init_db` 实跑补出 `remark` 列；服务层自测（带备注提交 → 按备注关键词搜到 → 批量通过 3 条 → 重复批量通过全部 skipped → 已通过再驳回 skipped → 空 selection 拦截）通过；接口实测 `batch-approve`/`batch-reject` 返回 processed/skipped 正确；Playwright 截图确认勾选列、批量下拉、备注列、驳回弹窗字数无重叠、变高清备注输入框正常；同时把表格 `scroll.x` 由 1410 修正为 1450（补上勾选列 40px），避免操作列被挤压

### [前端+后端] 变高清改为「提交申请 → 审批通过才执行」；高清处理页改表格 + 增审批
- **操作**：AI视频页点「变高清」不再直接提交任务；先弹月销量门槛提示，确认后再选分辨率并提交申请；高清处理页由卡片流改为表格展示，并加入审批（通过/驳回/撤销）能力
- **交互（AI视频页）**：
  - 「更多 → 变高清」先弹提示窗：正文「产品月销量50以上可进行高清处理，未满足请勿发起申请」，按钮「取消」/「已满足」
  - 点「已满足」才打开原来的分辨率选择弹窗；弹窗标题改「视频高清放大申请」、主按钮改「提交申请」，底部提示提交后为待审批、需审批通过才开始处理
- **交互（高清处理页 `UpscaleCenter`）**：
  - 卡片网格改为 antd `Table`（品名/提交人、规格、源/超分视频缩略、审批、处理状态、绑定、操作固定列），行内视频悬停即预览、点击进对比弹窗
  - 页签：全部 / 待审批 / 已通过 / 已驳回（带数量，antd `Tabs` 下划线样式，对齐「媒体任务中心」）；是否绑定改为右上角「绑定状态」筛选下拉（未绑定/已绑定，可清空回到全部）
  - 操作列：待审批且有 `upscale:approve` → 通过 / 驳回（驳回可填原因）；无审批权 → 撤销申请；已完成 → 绑定至产品；排队中 → 插队 / 取消；失败 → 重试；删除权限者保留删除
- **后端**：
  - `video_upscale_tasks` 新增 `approval_status`(pending/approved/rejected)、`reject_reason`、`reviewer_id`、`reviewer_name`、`reviewed_at`；`status` 增加「待审批」「已驳回」取值
  - `init_db` 幂等补列：先以 NULL 加列 → 历史记录回填 `approved`（升级前的任务视为已通过）→ 再把默认值改为 `pending`
  - `submit_upscale_task(require_approval=True)`：只落「待审批」记录、不入队；同一源视频已有待审批申请时拦截重复提交
  - 新增 `approve_upscale_task`（置排队中并 `_ensure_worker` 真正入队）、`reject_upscale_task`、`withdraw_upscale_task`、`count_pending_approvals`
  - 接口：`POST /ai-creation/upscale-tasks`（改为提交申请，返回提示文案）、`POST /upscale-tasks/{id}/approve`、`/reject`、`/withdraw`、`GET /upscale-tasks/pending-count`；列表新增 `approval_status` 参数与 `approval_counts`
  - 媒体任务中心「待高清 → 提交高清」沿用原有单据审批链，`require_approval=False` 直接入队，不二次审批（避免单据卡在「高清中」）
  - 新权限 `upscale:approve`（高清处理审批）：写入默认权限清单/补权限清单/规范映射，并有 `migrations/add_upscale_approve_permission.py` 为存量租户补权限并授予 admin；持审批权者自动补 `upscale:view`
- **涉及文件**：
  - `frontend/src/pages/UpscaleCenter.tsx`（重写为表格 + 审批）、`frontend/src/pages/AICreationCenter.tsx`（月销量提示弹窗、提交申请文案）、`frontend/src/api.ts`（类型与 4 个新接口）
  - `backend/models/video_upscale_task.py`、`backend/database/database.py`、`backend/services/upscale_service.py`、`backend/routers/ai_creation.py`、`backend/routers/media_requests.py`、`backend/routers/permissions.py`、`backend/services/auth_service.py`、`backend/migrations/add_upscale_approve_permission.py`（新增）
- **验证**：`npx tsc --noEmit` 改动文件无新增报错；`npm run build` 通过；服务层自测（提交→列表→通过→重复审批拦截→驳回→撤销→重复申请拦截→删除）全部符合预期；`init_db` 实跑补列并把 752 条历史任务回填为已通过；权限迁移在 6 个租户执行成功

### [前端] 退出登录：清理全部用户级缓存（页签/筛选项/上传图片等）
- **操作**：修复「退出登录后换账号，仍看到上一个账号打开过的页签」的缓存残留问题
- **原因**：`AuthContext.logout()` 原先只清了 `token`、`auth_user_cache`、`auth_permissions_cache` 与商品管理筛选；`MainLayout` 的页签持久化键 `app-page-tabs` 存在 sessionStorage，登出后不随登录态失效，换账号登录会被 `loadStoredTabs()` 原样恢复
- **改动**：
  - 新增 `frontend/src/utils/userCache.ts`：`clearUserScopedCache()` 统一清理用户级缓存
    - localStorage：`auth_user_cache`、`auth_permissions_cache`、`auth_401_log`、`custom_platforms`、`feishuSyncStatus`、`overseasSyncStatus`、`calcStatus`，以及前缀键 `briefing_seen_*`（首页简报已读）
    - sessionStorage：`app-page-tabs`（页签）、`product_management_session_filters_v1`、`ai_creation_plan_cache`、`briefing_weather_longgang`
    - IndexedDB：删除 `ai_creation_img_cache`（媒体创作中心上传图片缓存，含 File 对象）
    - 主题等纯偏好设置不在清理范围内；所有清理吞异常，隐私模式不影响登出
  - `AuthContext.tsx`：`logout()` 改为调用该函数（显式退出）
  - `api.ts`：401 复核确认失效的分支同样调用该函数（过期自动登出也清缓存）
- **涉及文件**：`frontend/src/utils/userCache.ts`（新增）、`frontend/src/contexts/AuthContext.tsx`、`frontend/src/api.ts`
- **验证**：`npx tsc --noEmit` 无新增报错（MainLayout 的 3 条 unused 报错为既有问题）；`npm run build` 通过

## 2026-12-08

### [前端+后端] 选品机器人：申请选品弹窗防误关 + 申请店铺分组表格化（分组/数量两列）
- **操作**：按需求调整申请选品弹窗交互与申请店铺分组填写方式，并把「逐组数量」真正落库、贯通审批生成补货单
- **交互**：
  - 申请选品弹窗加 `maskClosable={false}`，点击遮罩空白处不再关闭（取消/关闭按钮仍可用），弹窗宽度 520 → 560
  - 「申请店铺分组（可多选）」多选下拉改为**表格**：两列「店铺分组 / 数量」，逐行选择分组并填数量
  - 取消原独立「数量」输入框（采购价格、起订量各占半行）；数量只在表格里填
  - 表格至少一行：`Form.List` 校验器拦截 0 行并提示「请至少填写一行申请店铺分组」；末行下方「添加一行」按钮；仅剩一行时删除按钮禁用
  - 同一分组不会重复出现：已选分组在其它行的下拉选项中被过滤
- **数据与口径**：
  - 新增列 `product_selections.store_group_quantities`（TEXT，JSON `[{store_group_id,quantity}]`），`init_db` 的 `_ensure_columns` 幂等补列；取消申请 / 批量取消时一并置 NULL
  - 提交时 `purchase_quantity` = 各行数量之和（未显式传时后端兜底求和），逐组明细单独存储
  - 审批 / 批量审批 / 开发机器人联动审批：`_resolve_group_quantities(members,sg_ids,fallback,sq_raw)` 优先按逐组明细生成补货单（有拼团成员时仍按成员分组汇总；旧数据无明细时保持「每组=申请总数」旧口径）
  - 详情页「申请店铺分组」标签显示「分组 × 数量」
  - 审批弹窗预填改为按拼团成员分组 / 逐组数量带出；并把下拉值（分组 id）在提交前转为分组名称，修掉原先 id 与名称错配导致 `related_store`、`store_quantities` 写入分组名的隐患
- **涉及文件**：
  - `frontend/src/pages/ProductSelection.tsx`（弹窗 maskClosable、分组表格、`buildStoreGroupPayload`、`applyStoreRows` 回填、单条与批量向导提交、详情标签、审批预填）
  - `frontend/src/api.ts`（`submitForApproval` 增 `store_group_quantities`）
  - `backend/routers/product_selection.py`（新增 `_parse_group_quantities`/`_normalize_group_quantities`、提交入参校验与落库、数量兜底求和、`_row_to_dict` 增字段、列表/详情 SELECT、单条与批量审批、取消申请清空）
  - `backend/routers/product_development.py`（联动审批读取并传入逐组明细；修复批量审批里 `row` 解包数量不匹配的潜在 ValueError）
  - `backend/models/product_selection.py`、`backend/database/database.py`（新增列与幂等补列）
- **验证**：
  - 接口自测：7613 号提交 `store_group_quantities=[{77,100},{76,50}]` → 详情返回逐组明细、`purchase_quantity=150`、`store_group_ids=[77,76]`；随后「取消申请」把状态/申请人/分组/数量/备注全部还原为 NULL
  - `npm run build` 通过；后端已重启（`python main.py`，`reload=False`，改动需手动重启才生效）

### [前端] 选品机器人：起订量默认 1 + 标题右侧问号提示
- **操作**：申请选品弹窗（单条 / 批量向导共用表单）起订量默认值与提示语调整
- **改动**：
  - `defaultApplyValues` 中 `moq` 由 `item?.moq ?? undefined` 改为 `item?.moq ?? 1`：新申请打开弹窗即预填 1，已有记录仍回填原值；批量向导每页未填过时同样默认 1
  - 「起订量」标题改为 `Space` 组合，右侧加 `QuestionCircleOutlined`，`Tooltip` 悬停提示「起订量最低为 1」（灰色 `rgba(0,0,0,0.45)`、`cursor: help`）
  - 输入框 `min={1}` 保留，`required` 校验不变（清空仍会提示「请输入起订量」）
- **涉及文件**：`frontend/src/pages/ProductSelection.tsx`
- **验证**：`npm run build` 通过

## 2026-11-13

### [后端+前端] 库存机器人新增「有销量但产品库无此产品」视图
- **操作**：按 `docs/plans/2026-11-13_库存机器人_有销量但产品库无此产品_coding文档.md` 实现查看能力，并补齐分类、阈值、导出等配套内容
- **判定口径（正式库实测后确定）**：
  - 产品库 = `products` + `platform_products`；实测 `products.asin` 仅 4 行非空、`products.sku` 全空、`product_code` 为系统编码，三者与快照命中率均为 **0%** → 唯一有效通道是 `platform_products.sku`（92.5%）∪ `.asin`（合计 93.1%）
  - 有销量默认 `sales_30d > 0`（`daily_sales>0` 会混入 668 行日均<1 的噪声）；窗口 7/14/30/60/90 与最小阈值可调
  - 只统计主行（排除 `summary_flag='共享库存'`）；汇总行默认纳入并可用「仅普通主行」排除
  - 拼接 SKU（`CA-A-887、USA-A-1188`）按 `、,;` 拆分，任一段命中即算已收录
  - 问题分类：品名唯一命中→`疑似缺平台SKU映射`；一名多品→`品名歧义待确认`；不命中→`疑似未建档`（品名只做提示，不参与存在性判定）
- **性能**：避开 `NOT EXISTS + UPPER(TRIM())` 相关子查询（实测超时），改为「产品库键集合 TTL 缓存 + 内存比对 + 未收录 id 回注」，并把销量阈值/有标识条件与列裁剪下推 SQL：首次计算 8.7s → **2.2s**，60s 结果缓存后 0s
- **实测（2026-11-11 快照）**：主行 18,705；未收录 **659**（缺映射 344 / 未建档 229 / 品名歧义 86）；`exclude_summary` 后 367；窗口 7/14/30/90 → 477/598/659/719
- **涉及文件**：
  - `backend/services/product_lib_coverage_service.py`（新增：键集合缓存、归一化、拼接拆分、未收录判定与分类、缓存失效）
  - `backend/services/inventory_service.py`（`build_visible_snapshots` 增 `missing_ids`；`search_inventory` 增 4 参数并降级；`items` 增 `product_lib_status/issue/action/sales_30d`；`get_inventory_overview` 增 `missing_product_count/missing_by_type`；导出白名单 +4 键）
  - `backend/routers/restock.py`（`/search`、`/overview`、`/export` 透传；并补上 `/export` 一直漏传的 `holiday_filter`）
  - `backend/tests/test_product_lib_coverage.py`（新增 11 用例，内存 SQLite）
  - `frontend/src/pages/InventoryBot.tsx`（第 5 张统计卡「产品库未收录」、筛选栏视图/窗口/阈值/仅普通主行、表格「产品库状态」列 + `COLUMN_META`、导出字段选项）
  - `frontend/src/api.ts`（`exportInventory` 增 4 参数 + `holiday_filter`）
- **验证**：新增测试 11 passed；`test_fba_inbound_fill_notifier`(16) + `test_ai_image_pipeline`(90) 回归 117 passed；`npm run build` 通过；`/restock/search`、`/overview`、`/export` 端到端 200 且导出 659 行 7 列

## 2026-11-04

### [后端+前端] 风险整改：导入性能、导出字段、仓库清理、部署健壮性
- **操作**：按体检结论处理确认项（按要求暂不处理「海外仓展示口径」与「补跑库存导入」）
- **导入性能（业务等价）**：`fba_inbound` 校验由「`for sid in all_sids` 逐行 2 条 SQL」改为一条 JOIN UPDATE
  - 覆盖范围（本批次在途快照 all_sids）与判定条件（`old != sum`）保持完全一致
  - 实测 200 条样本：逐行版与集合式结果 **0 差异**；2833 个有明细的快照配合 ≈5666 次往返降为 1 次
- **导出**：新增「海外仓库存」列（`inventory_service.all_fields` + 前端导出字段选项），已用 openpyxl 验证表头与数值
- **仓库清理**：移除合并带入的调试残留 `_pi_*.txt`、`fc_err.txt`、`fc_out.txt`、`_analysis_ref.json`、`frontend/build_exit.txt`、`frontend/build_log.txt`
- **部署健壮性**：
  - 新增 `OVERSEAS_SYNC_TENANT_ID`（默认 1），定时同步 / 启动补跑 / 快照补写统一读取
  - `init_db()` 启动时只读校验 `ai_image:use` 权限，缺失则告警提示执行 `migrations/add_ai_image_permission.py`（不自动授权，避免动权限矩阵）
  - **前端产物已重新构建并部署到 `backend/static`**（旧入口备份 `index.html.bak_20261104_150322`），线上已可看到海外仓列
- **澄清**：此前列为 P0 的「4 行在途不一致」经查为**上游数据问题**（Excel「FBA在途」列有值、`FBA在途详情` 文本为空），非代码缺陷，**未改动数据**
- **涉及文件**：`backend/services/inventory_import_service.py`、`backend/services/inventory_service.py`、`backend/services/scheduler.py`、`backend/database/database.py`、`backend/config.py`、`backend/.env.example`、`frontend/src/pages/InventoryBot.tsx`

### [前端] 修复「在途详情」在途为 0 仍可点击（该修复在 inventory-optimize 分支丢失）
- **操作**：恢复「在途=0 时按钮置灰不可点 + 悬停提示『无在途货件』」
- **根因**：该修复由 `541f01e`（feat/ai-image-gen 检查点提交，2026-10-27）引入，但只存在于 `feat/ai-image-gen` / `backup/img-20261027` 分支，`inventory-optimize` 的 HEAD 未包含该改动
- **实现**：`record.fba_inbound <= 0` 时 `disabled`；Tooltip 外层加 `span` 承接 hover（antd 5 不再自动包裹 disabled 子元素，disabled 控件不派发鼠标事件），按钮 `pointer-events: none` 确保提示始终可见
- **涉及文件**：`frontend/src/pages/InventoryBot.tsx`（操作列「在途详情」按钮）

## 2026-11-03

### [后端+前端] 海外仓每日 8:00 定时同步 + 任务持久化 + 全量代码审查
- **操作**：新增每日定时同步，并把「切页不中断、状态实时可见」对齐 FBA 同步机制；随后对海外仓全部改动做完整审查并修复发现的问题
- **定时任务**（`backend/services/scheduler.py`）：
  - `overseas_inventory_sync_job`：cron 每天 8:00（`OVERSEAS_SYNC_HOUR` 可配），`misfire_grace_time=3600` + `coalesce=True`
  - 分布式锁 `overseas_inventory_sync`，锁内等待任务结束（≤20 分钟）→ 多进程/多 worker 不重复跑
  - `_schedule_overseas_catch_up()`：启动补跑，服务在 8:00 后启动且当天未同步 → 60 秒后自动补一次
  - `overseas_backfill_job`：每小时自查新快照（新行海外仓为 0）并按明细表回写主行，解决「库存导入晚于 8:00 导致白天显示全 0」
- **任务持久性**：
  - 任务在服务端 daemon 线程执行，与 HTTP 请求/页面生命周期解耦 → 切页、关标签、刷新均不中断
  - 前端 `localStorage`（`overseasSyncStatus`，30 分钟有效）恢复进行中任务并继续轮询，与 FBA 一致
  - 新增「单轮询链」与「卸载即停」两个守卫，修掉手动+恢复并发轮询、离开页面后仍空转请求的问题
- **审查修复**：
  - `matched` 原用 UPDATE rowcount（只统计值变化行）→ 改为 `COUNT(DISTINCT s.id)` 精确统计
  - 新增陈旧源数据保护：源表日期早于库中最新 → 跳过写入（`skipped=stale_source`），避免用旧数据覆盖新数据
  - `start_sync_async` 增加 `threading.Lock`，并发 10 请求实测仅 1 个任务启动；返回值新增 `reason`，前端不再靠字符串匹配
  - 飞书「日期」统一按 UTC+8 解析与过滤，不再依赖服务器时区
  - 明细写入由逐行 executemany（499 行 19s）改为多行 VALUES（2 次往返）
  - 主行清零范围收敛到非子行，写放大减半
- **涉及文件**：`backend/config.py`、`backend/.env.example`、`backend/services/scheduler.py`、`backend/services/overseas_inventory_service.py`、`frontend/src/pages/InventoryBot.tsx`

### [后端+前端] 库存机器人新增「海外仓同步」（飞书多维表 → 数据库 → 主行显示）
- **操作**：接入海外仓多维表（`GeaRbmErAa5KaHsFoKwc3wQXn4e` / `tblWnRHyxPehIsmE`），按 SKU + 品名同步最新库存并在库存列表主行展示
- **同步规则（覆盖式，不追加历史）**：
  - 源表为「按日快照」结构：同一 `(SKU, SKU名称)` 每天一条，21251 条历史记录实际仅 499 个 SKU，故以 `(SKU, SKU名称)` 为唯一键，取「日期」最大的一条
  - 拉取方式：按「日期」精确过滤逐天取（最近 2 天，每天 1 次请求、约 499 条，约 3s），异常/单日超 500 条时自动回退全表顺序扫描（43 页，约 2 分钟）
  - 落库方式：先按租户清空 `overseas_inventories` 再写入去重结果（源表消失的 SKU 随之清除，不会残留脏数据）
  - 展示口径：按 `(sku, product_name)` 回写 `inventory_snapshots` 最新快照的**主行**（`summary_flag != '共享库存'`），子行不落值，避免展开子行重复计数；品名缺失（名称列直接填 SKU）时降级为 SKU 单键匹配
- **执行详情**：
  - 新增 `overseas_inventories` 表（唯一键 `tenant_id + sku + product_name`，字段：站点/可售/最大库龄/源日期/飞书 record_id）
  - `inventory_snapshots` 新增 `overseas_inventory` / `overseas_max_age` 两列（`init_db()` 幂等 ALTER）
  - 实测：源表 20261103 快照 499 个 SKU、可售合计 22475，命中主行 190 条（含汇总行 56 条 + 普通主行 134 条），子行 0 条
  - 前端库存机器人新增「海外仓」列（青蓝色数值 + Tooltip 显示最大库龄）与「同步海外仓」按钮（复用 FBA 同步的进度轮询交互）
- **涉及文件**：
  - `backend/config.py`（新增 `FEISHU_OVERSEAS_BASE_TOKEN` / `FEISHU_OVERSEAS_TABLE_ID`）
  - `backend/.env.example`、`backend/.env`（配置海外仓表 ID，复用 `FEISHU_SYNC_APP_ID/SECRET`）
  - `backend/models/overseas_inventory.py`（新建）
  - `backend/models/restock.py`（InventorySnapshot 新增 2 列）
  - `backend/database/database.py`（注册模型 + 幂等 ALTER）
  - `backend/services/overseas_inventory_service.py`（新建：拉取/去重/覆盖写入/主行回写/状态机）
  - `backend/routers/restock.py`（`POST /restock/sync-overseas`、`GET /restock/sync-overseas-status`、`GET /restock/overseas-summary`）
  - `backend/services/inventory_service.py`（`search_inventory` 返回海外仓字段）
  - `frontend/src/api.ts`、`frontend/src/pages/InventoryBot.tsx`（列 + 按钮 + 轮询）

## 2026-08-07

### [文档] 重写 CODE_WIKI.md 为结构化完整版（以真实代码为准）
- **操作**：基于三个 Explore 代理对 backend/frontend/database 的真实代码交叉核对，全面重写 CODE_WIKI.md
- **执行详情**：
  - 修正过时技术栈：README 写 Node.js/Express/MongoDB 实为 FastAPI/MySQL；统一端口为前端 3000 / 后端 8002（旧文档 5173/8000 有误）
  - 补全后端 33 router、22 service、19 model 文件/52 表、7 条广告规则、RBAC 鉴权链、7 个定时任务
  - 补全前端 Provider/路由/api.ts（31 模块）、22 页面、6 套主题、useStreamingChat 死代码说明
  - 补全数据库多租户隔离策略、软删除、无 Alembic 迁移方式、`schema.sql` 已过时说明
  - 新增「已知问题与技术债」13 项（含 `AI_SEMAPHORE` 未定义、`.env` 明文凭据、`store_groups` 无 DDL、`AdRetention` 调用缺失方法等）
  - 新增顶层脚本（inventory.py 原型 / _reset_ids.py 高危 / _verify_gross_margin.py）与 Excel 数据资产说明
- **涉及文件**：`CODE_WIKI.md`（重写）

## 2026-05-26

### [文档] 创建项目 Code Wiki 与操作日志
- **操作**：创建项目整体 Code Wiki 文档与操作日志规范
- **执行详情**：完成项目架构分析，重写 CODE_WIKI.md，创建 CHANGE_LOG.md
- **涉及文件**：
  - `CODE_WIKI.md`（重写）
  - `CHANGE_LOG.md`（新建）
  - `.trae/specs/generate-code-wiki/spec.md`（新建）
  - `.trae/specs/generate-code-wiki/tasks.md`（新建）
  - `.trae/specs/generate-code-wiki/checklist.md`（新建）

### [前端] 库存机器人页面日均销量显示优化
- **操作**：日均销量统一保留两位小数
- **执行详情**：
  - 库存表格「日均销量」列改为 `val.toFixed(2)` 显示两位小数
  - 断货风险 TOP10 面板中「日均销量」改为 `item.daily_sales.toFixed(2)` 显示两位小数
  - 在途详情弹窗「预计可售时间」改为根据「预计到港时间+7天」计算显示（仅前端计算，不改后端数据）
  - 预计到港时间为 `-` 时，预计可售时间也显示 `-`
- **涉及文件**：
  - `frontend/src/pages/InventoryBot.tsx`（日均销量列 render、断货TOP10 render、在途列 render）

### [后端] 日均销量精度统一处理
- **操作**：在后端 search_inventory() 统一 round(daily_sales, 2)，导出路径自动继承
- **执行详情**：
  - 后端 `backend/services/inventory_service.py` 中 `search_inventory()` 返回前对 `daily_sales` 执行 `round(val, 2)`
  - 导出函数 `export_inventory_to_excel()` 通过 `search_inventory()` 获取数据，自动获得四舍五入值
  - 前端 `.toFixed(2)` 保留不动，确保 JavaScript 中尾零正确显示（"2.50" 不显示为 "2.5"）
  - 最终效果：API返回、前端表格、TOP10面板、Excel导出，所有展示路径日均销量均为两位小数
- **涉及文件**：
  - `backend/services/inventory_service.py`（search_inventory 中 daily_sales 增加 round）

### [后端] 库存导入改为 UPSERT 方案（替代 DELETE ALL）
- **操作**：将库存导入从 DELETE ALL + INSERT ALL 改为逐行 UPSERT
- **执行详情**：
  - 删除 `_do_import()` 和 `import_inventory_data()` 中的 3 条全表 DELETE 语句
  - 新增步骤2：建立**全量**现有数据索引（不限日期）`{(asin, account, country) → id}` 和 `{(summary_flag, asin) → id}`
  - 新增步骤3 UPSERT 逻辑：按行类型匹配
    - `"0"` 和 `"共享库存"` 行 → 按 `(asin, account, country)` 匹配
    - `"是"` 汇总行 → 按 `(summary_flag, asin)` 匹配
    - 匹配到则 UPDATE（snapshot_id 不变），未匹配则 INSERT
  - 新增孤儿清理：全量索引对比当日导入数据 → 旧日期数据自动被清除
  - 空库/无数据时：索引为空 → 所有行走 INSERT，行为与原一致
- **涉及文件**：
  - `backend/services/inventory_import_service.py`（_do_import 全部重写）
  - `backend/services/inventory_service.py`（import_inventory_data 全部重写）