# 项目变更日志 (CHANGE LOG)

记录所有针对此项目的开发操作、代码修改、文档更新等。

---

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