# 项目变更日志 (CHANGE LOG)

记录所有针对此项目的开发操作、代码修改、文档更新等。

---

## 2026-12-25

### [后端+数据] 平台商品一行多店铺修复：拆分 582 条历史行并同步领星在线商品信息
- **根因**：「同步产品/信息」按钮（`sync_uncovered_platform_info`）按 `(产品, SKU)` 聚合库存快照的店铺，把同一 SKU 在多个店铺（或父行多店铺）的店铺 ID 写入同一 `platform_products.store_id` 数组，并在已有行上做店铺并集合并，造成一个平台商品挂多个店铺（如 `EU-F-872 / B0HGR7TQTS` 挂 F-DE/F-FR/F-IT/F-ES/F-NL/F-BE）
- **操作**：
  1. `backend/services/lingxing_service.py` `sync_uncovered_platform_info`：聚合键改为 `(product_id, sku, 店铺)`，每个店铺独立生成/更新一条平台商品行（`store_id` 单元素数组），已有行匹配键同步改为 `(product_id, sku, store_id)`，不再合并店铺数组；
  2. 数据拆分：查出 `platform_products` 中 582 条 `store_id` 含多个店铺的行（均为 Amazon），按店铺拆分为 2840 条单店铺行（保留原行 + 新增 2258 条，复制全部字段），拆分后多店铺行 0、无重复冲突；示例 `EU-F-872 / B0HGR7TQTS` 拆成 `[48]`~`[71]` 六条；
  3. 调用 `sync_lingxing_platform_info` 对拆分后的 2827 行（13 行无 SKU 跳过）同步领星在线商品信息：更新 2246 行（标题 2186、亮点 1870、五点 1806、描述 1804、关键词 1747、价格 2000 等），2 行无数据、12 行已删除 Listing，0 匹配失败；
- **涉及文件**：`backend/services/lingxing_service.py`（另同步更新注释）
- **验证**：`py_compile` 通过；`pytest tests/test_lingxing_info_sync.py tests/test_lingxing_asin_sync.py` 42 passed；示例 `EU-F-872` 六条店铺行分别同步为对应国家语言标题/亮点/五点（DE/FR/IT/ES/NL/BE）

## 2026-12-25

### [后端] 产品库收录对标成品：配件不算已收录、不参与同名歧义统计
- **背景**：产品库覆盖度把 `products` 中配件（`product_type='accessory'`）也计入平台映射与同名统计，导致如「爆款黑色面具」（1 成品 + 1 配件）被判为「品名歧义待确认」；实际收录只应对标成品
- **操作**：`backend/services/product_lib_coverage_service.py`：
  1. `_load_keys` 的 SKU/ASIN 映射加载增加 `p.product_type = 'finished'`，只有成品映射才算已收录；
  2. `_load_name_counts` 同名产品数只统计 `product_type = 'finished'`，配件不再造成同名歧义；
  3. 更新口径注释
- **测试**：`backend/tests/test_product_lib_coverage.py` 新增「配件映射不算收录」「一成品一配件不算歧义」用例，`pytest` 14 passed；真实库最新快照未收录总数 475 不变，分类由「疑似缺平台SKU映射 319 / 品名歧义 155 / 未建档 1」变为「**疑似缺平台SKU映射 473 / 品名歧义 1 / 未建档 1**」

### [后端] 海外仓最终口径：显示按 SKU+品名统一（不限国家），只同步当天数据、顶部统计当天总数
- **用户最终口径**：此前按站点国家拆分父子行/欧洲特殊处理过于复杂，统一简化——
  显示按「飞书 SKU + SKU名称」匹配快照 SKU/品名，不区分国家/站点/父子行（同一产品所有行都显示该可售数，巴西等同产品行也显示 868）；计数只看当天飞书表（旧日期 12-18/12-19 无当天数据的清零）
- **操作**：
  1. `backend/services/overseas_inventory_service.py`：
     - `dedupe_latest`：只保留全局最新源数据日期（当天）的记录，旧日期无当天数据的产品直接丢弃；当天同一（品名+站点）多 SKU/多记录合并（可售求和、库龄取最大、SKU 合并）；
     - `apply_overseas_to_snapshot`：清空快照所有行后，仅用当天海外仓记录按 SKU+品名（源表品名=SKU 时按 SKU 弱匹配）回写所有匹配快照行（父行/共享子行/普通行、所有国家统一显示同值），不再按国家过滤或父行合计；
     - `get_overseas_summary`：只统计当天（最新 record_date）数据，`total_sku`=当天去重产品数、`total_qty`=当天可售之和；
     - 清理已废弃的站点国家匹配/欧洲特殊逻辑辅助函数
  2. 前端文案保持「已同步产品」
- **数据校正**：重整当前 `overseas_inventories`：删除 12-18（191 条/13359）与 12-19（2 条/48）旧日期记录，只保留 12-25 的 489 条、可售合计 23714；重新回写最新快照（命中 1387 行）：示例 `B0H49H541T` 父行、美国子行、墨西哥子行、独立巴西行全部显示 868（库龄 161）；顶部显示 `已同步产品：487 个 / 可售合计：23714`（最后同步时间保留 15:33）
- **验证**：重写 `backend/tests/test_overseas_apply.py` 并更新 `test_overseas_dedupe.py`（统一显示含巴西 868、仅当天数据旧产品清零、弱匹配/合并 SKU、当天汇总 23714 口径），`pytest tests/test_overseas_dedupe.py tests/test_overseas_apply.py` 17 passed；`py_compile` 通过

### [后端+前端] 海外仓汇总按同一产品只算一次（可售之和），同步去重改为产品+站点级
- **背景**：顶部「已同步 SKU：917 / 可售合计：56278」仍偏高——`overseas_inventories` 按 `(SKU, 品名)` 去重，同一产品的新旧 SKU（如 `USA-D-661` 与 `USA-C-885` 都是「干花野花蛋糕装饰」868）各存一行，旧日期记录被重复计入可售合计
- **操作**：
  1. `backend/services/overseas_inventory_service.py`：
     - `dedupe_latest` 改为以「同一产品（品名）+ 站点」为唯一键：只取最新日期，当日多条记录（不同 SKU/分仓）合并——可售求和、最大库龄取非空最大、SKU 合并为「A、B」；同产品旧日期的旧 SKU 记录不再重复计入；同产品不同站点（美国/欧洲）分开保留供按站点回写；
     - `get_overseas_summary`：已同步数量改按 `COUNT(DISTINCT product_name)` 统计（同一产品跨站点只算一次），可售合计为各产品/站点最新可售之和；
     - `apply_overseas_to_snapshot`：兼容合并后的多 SKU 字段（按顿号拆分后匹配快照明细行），欧洲同步与父行去重口径不变；
     - 同步进度/完成文案由「SKU」改为「产品」
  2. `frontend/src/pages/InventoryBot.tsx`：左上角徽标文案「已同步 SKU」改为「已同步产品」
- **涉及文件**：`backend/services/overseas_inventory_service.py`、`frontend/src/pages/InventoryBot.tsx`、`backend/tests/test_overseas_dedupe.py`、`backend/tests/test_overseas_apply.py`
- **数据校正**：用新口径重整当前 `overseas_inventories`（917 行 → 682 条产品/站点记录，可售合计 56278 → 37121）并重新回写最新快照（命中 725 行，保留原同步时间 2026-12-25 15:33）；顶部显示 `已同步产品：680 个 / 可售合计：37121`；示例 `B0H49H541T` 美国子行 868/父行 868/墨西哥与巴西 0 不变
- **验证**：`pytest tests/test_overseas_dedupe.py tests/test_overseas_apply.py` 18 passed（新增同品名多 SKU 合并、旧日期旧 SKU 丢弃、跨站点保留、汇总去重计数用例）；`py_compile` 通过；`tsc --noEmit` 改动文件无新增报错

### [后端+前端] 海外仓按站点国家回写子行，父行按去重源产品合计（独立国家不串算）
- **背景**：原回写按 `(SKU, 品名)` 直接写库存快照「主行」，不看飞书「站点」也不写共享子行——示例 `USA-C-885 / 干花野花蛋糕装饰 / 868 / 美国`：父行（美国、墨西哥）=868、美国子行=0、墨西哥子行=0，同 SKU 的独立巴西普通行也被误写成 868；全库还有大量美国站海外仓值串写到墨西哥/巴西/加拿大等行
- **操作**：
  1. `backend/services/overseas_inventory_service.py` 重写 `apply_overseas_to_snapshot`：
     - 快照行全量清零（含子行/父行）后，明细行（共享子行 + 普通行）按 SKU+品名（源表品名缺失时按 SKU 弱匹配）+ 飞书「站点」对应国家匹配写入（站点=美国只写国家为美国的行，不串写到墨西哥/巴西）；
     - 站点=欧洲：按同一产品（品名）合并多行源数据（可售之和、库龄取最大），同步到所有匹配的欧洲国家明细行（共享子行 + 普通行；源 SKU 变更也能按品名匹配，如 EU-A-586 → EU-F-874）；
     - 父汇总行（`summary_flag='是'`）= 自己名下共享子行命中的**去重源产品**可售之和（同一产品只算一次，不同产品可售相加；最大库龄取非空最大），独立国家（如巴西普通行）不在其子行列表，不参与合计；
     - 批量 CASE WHEN 回写，保持单语句往返性能；同步状态文案「主行写入」改为「快照回写」
  2. `backend/services/inventory_service.py`：`get_summary_children` 子行输出新增 `overseas_inventory` / `overseas_max_age`；列表注释更新
  3. `frontend/src/pages/InventoryBot.tsx`：海外仓列移除「共享库存子行恒显示 -」的限制；子行列包装复用主列渲染（数值 + 最大库龄 Tooltip）
  4. `backend/services/scheduler.py`：定时同步完成日志文案同步调整
- **涉及文件**：`backend/services/overseas_inventory_service.py`、`backend/services/inventory_service.py`、`backend/services/scheduler.py`、`frontend/src/pages/InventoryBot.tsx`
- **数据校正**：用新口径回写当前最新快照（2026-12-24，命中 725 行）；示例 ASIN `B0H49H541T`：父行 `Roaring-US、Roaring-MX` = 868、美国子行 = 868（库龄 160）、墨西哥子行 = 0、独立巴西行 `Roaring-BR` = 0；欧洲 `EU-A-404` 法国/意大利/西班牙/英国子行均 = 16、父行 = 16（同一产品只算一次）；`EU-F-874`（源 SKU EU-A-586 品名匹配）德国/法国/意大利/西班牙/荷兰/比利时子行与父行均 = 38
- **验证**：新增 `backend/tests/test_overseas_apply.py`（美国示例/巴西隔离、父行仅合计自己子行、欧洲全国家同步且父行不翻倍、Europe SKU 变更按品名匹配与同品名可售之和、弱匹配与旧值清零）；`pytest tests/test_overseas_apply.py tests/test_overseas_dedupe.py` 15 passed；`py_compile` 通过；`get_summary_children` 实测返回 `Roaring-US overseas=868 / Roaring-MX overseas=0`；`tsc --noEmit` 无新增报错（仅存量 `UploadProps`）；`npm run build` 通过（13.58s）

### [后端] 上品成功回传接口：按「紫鸟登录账号 + 站点 + SKU」定位平台商品行，标记已上传并立即同步 ASIN
- **需求**：请求方在上品成功后只回传 `ziniao_account`（紫鸟登录账号）、`site`（站点）、`sku`；由 API 确定是哪一个产品，将其平台商品行「是否已上传平台」置为「是」，并立即只同步一次 ASIN
- **接口**：`POST /api/products/list-to-platform-callback`（`backend/routers/products.py` `list_to_platform_callback_by_sku`），请求体 JSON `{"ziniao_account": "...", "site": "...", "sku": "..."}`
- **鉴权（二选一）**：
  - 请求头 `X-Callback-Token` = `.env` 的 `RPA_UPLOAD_CALLBACK_TOKEN`（RPA 免登录回传，operator 记为「上品回传」）；服务端未配置令牌返回 503，令牌不匹配返回 401
  - 请求头 `Authorization: Bearer <登录 token>`（复用 `get_current_user` + `PermissionChecker("platform:edit","product:edit")`，operator 为登录用户）
  - 均未携带返回 401
- **定位规则**：
  1. `TRIM(ziniao_account)` + 归一化站点 在 `stores` 中匹配唯一店铺：限 `platform='amazon'`、`status='active'`、`deleted_at IS NULL`；站点兼容中文国家名（如「英国」）、代码别名（US/UK/GB/DE…）与「站/站点」后缀（`_normalize_site_name`）
  2. 用店铺 id（`platform_products.store_id` 为 JSON 数组，解析判断包含）+ `TRIM(sku)` 匹配唯一未删除 Amazon 平台商品行（`LEFT JOIN products` 带出产品编码/名称）
  3. 错误码：参数为空 400；店铺未找到 / 平台商品行未找到 404；店铺不唯一 / 平台商品行不唯一 409；其余异常 500
- **处理流程**：公共收尾 `_mark_uploaded_and_sync_asin`（与「上品至平台」接口 `POST /{product_id}/platform-products/list-to-platform` 共用）——先 `UPDATE is_uploaded_to_platform=1` 并 `commit`，再调用 `sync_lingxing_asin(platform_product_ids=[行 id], operator_id/operator_name)` 只补全空 ASIN；同步异常不回滚已上传标记，错误写入 `asin_sync.error`（由每小时定时任务重试）；已有 ASIN 的行不调领星（幂等，`rows_total=0`、`lingxing_calls=0`）
- **返回**：`{success: true, message: "上品成功：产品 ...（平台商品 id=...，店铺 ...，SKU ...）已标记为已上传平台|原本已是已上传平台；ASIN 同步：补全 N 条...", data: {matched, product_id, product_code, product_name, platform_product_id, platform: "amazon", store_id, store_name, ziniao_account, site（归一化后）, sku, is_uploaded_to_platform: true, newly_marked_uploaded, asin, asin_sync: {batch_id, rows_total, rows_changed, rows_updated, rows_no_data, rows_unmatched_store, skipped_no_sku, lingxing_calls, rows, errors}}}`
- **测试/验证**：`backend/tests/test_lingxing_asin_sync.py` 追加 5 用例（正常标记+同步 ASIN 与日志 operator=上品回传；站点别名 `UK`/`英国站` 命中且已有 ASIN 不调领星；404/400/409 与软删店铺不参与匹配；店铺+SKU 多条行 409；无鉴权/错令牌/未配置令牌 401/503 及 JWT 通道成功且 operator=登录用户），共 13 passed；`test_lingxing_info_sync.py + test_overseas_dedupe.py` 39 passed；`py_compile` 通过；重启本地后端后 HTTP 实测：无鉴权 401、错令牌 401、空参数 400、不存在 SKU 404，`{"ziniao_account":"B账号账户管理","site":"UK","sku":"UK-B-1204"}` 返回 200（命中产品 4093、平台行 63166、店铺 LaVenty-EU-UK、ASIN `B0H8WND8MQ`，`newly_marked_uploaded=false`、`asin_sync.rows_total=0`）
- **说明**：需部署新代码到服务器并重启后端后，请求方即可调用该回传接口；服务器 `.env` 需含 `RPA_UPLOAD_CALLBACK_TOKEN`

### [数据修正] 合并重复店铺 LaVenty-UK-UK → LaVenty-EU-UK，并补全平台商品 63166 的 ASIN
- **背景**：「二厂丛林带球宝宝蛋糕」（产品 4093）的 Amazon 平台行 id=63166（店铺 `[11] LaVenty-UK-UK`、SKU `UK-B-1204`、ASIN 空）是 500 条「已上传平台=是且 ASIN 为空」中唯一店铺未匹配领星的行；领星授权店铺只有 `LaVenty-EU-UK`（sid=1348），没有 `LaVenty-UK-UK`
- **核查**：本地 `stores` 同时存在 id=11 `LaVenty-UK-UK` 与 id=93 `LaVenty-EU-UK`（同为 B英 / B账号账户管理 / 英国 / 分组 59 / 部门 5；id=93 已被 955 条平台行使用，id=11 仅被 63166 一行引用）；全库字面引用仅 `stores.name/inventory_name` 与 `threshold_settings.store`（id=47，与 `LaVenty-EU-UK` 的 id=128 阈值完全一致）
- **数据修正**（备份 `backend/backups/store11_to_93_fix_20261225.json`）：
  1. `platform_products.id=63166` 的 store_id `[11]` → `[93]`
  2. `threshold_settings` 删除重复行 id=47（保留 LaVenty-EU-UK 的 id=128）
  3. `stores.id=11` 软删除（`deleted_at=NOW()`），店铺管理列表不再出现 `LaVenty-UK-UK`
- **ASIN 补全**：以 `sync_lingxing_asin(platform_product_ids=[63166])` 立即同步（batch `31643039eb1741c4`，operator=店铺修正同步ASIN，1 次领星调用）：`UK-B-1204` 补全 ASIN **B0H8WND8MQ**，已写 `platform_sync_logs` 可撤回；「已上传平台=是 且 ASIN 为空」由 500 → 499
- **验证**：`/api/stores/` 返回 141 个店铺，含 id=93 `LaVenty-EU-UK`、不含 id=11；`/api/products/4093/platform-products` 中 63166 显示店铺 `LaVenty-EU-UK`、ASIN `B0H8WND8MQ`，该产品 Amazon 行已无空 ASIN；`build_sid_store_map()[93]=1348`

### [后端+前端] 新品上品成功后只同步 ASIN + 每小时定时任务（统一配置）
- **需求确认**：上品成功回执接口收到请求后确定本次平台商品行 → 将「是否已上传平台」置为「是」→ 立即只同步一次 ASIN；另每小时轮询「是否已上传平台=是 且 ASIN 为空」的行（默认只处理最近 N 天创建的行，可在定时任务设置配置）
- **仅同步 ASIN 服务**（`backend/services/lingxing_service.py` 新增 `sync_lingxing_asin`）：
  - 筛选条件：`platform='amazon'`、未删除、`is_uploaded_to_platform=1`、`asin` 为 NULL/空白；支持 `platform_product_ids` / `product_ids` 圈定范围与 `recent_days`（>0 仅最近 N 天创建的行）
  - 只写入 `asin` 字段，UPDATE 同时限定 `asin` 为空（不覆盖已有 ASIN、不改其他字段）；`dry_run` 只查询不写库
  - 领星数据源：按店铺+SKU 先查 ERP Listing（`/erp/sc/data/mws/listing`，10 个/批）取 asin，Listing 未取到 asin 的 SKU 再用 `product/search`（20 个/批）兜底；多店铺数组行按候选店铺逐轮查询
  - 正式写入按批次记录 `platform_sync_logs`（`action=update_platform`，before/after 仅 asin，operator 默认「同步ASIN」/ 定时「定时同步ASIN」），可在同步记录按批次撤回
- **上品成功接口**（`backend/routers/products.py` `POST /{product_id}/platform-products/list-to-platform`）：由占位接口改为上品成功回执——校验勾选行属于当前产品后，批量置 `is_uploaded_to_platform=1` 并提交，再立即调用 `sync_lingxing_asin`（限本次勾选行）；返回 `{success, message, data:{count, platform_product_ids, marked_uploaded, newly_marked_uploaded, asin_sync:{batch_id, rows_total, rows_changed, rows_updated, rows_no_data, rows_unmatched_store, skipped_no_sku, lingxing_calls, rows, errors}}}`；ASIN 同步异常不影响已上传标记，返回 `asin_sync.error` 并交由每小时任务重试
- **定时任务**：`scheduler_config_service` 注册 `lingxing_asin_sync`（分组「产品」，每 1 小时，内容参数 `recent_days` 默认 30、范围 0~365，0=不限）；`scheduler.py` 新增 `lingxing_asin_sync_job`（分布式锁 `lingxing_asin_sync`，读取参数后调用服务，operator=定时同步ASIN）并注册 `_JOB_FUNCS`；`save_job_config` 数值参数改为按 param_defs 的 min/max 通用收敛
- **前端**（`frontend/src/pages/ProductManagement.tsx`、`frontend/src/api.ts`）：上品至平台确认弹窗说明新行为；成功后展示后端汇总信息（含前 5 条 `SKU → ASIN` 明细）并刷新平台商品列表；接口超时提高到 180s
- **测试/验证**：新增 `backend/tests/test_lingxing_asin_sync.py` 8 用例（筛选/只写 ASIN/来源优先级与兜底/多店铺轮次/recent_days=0 不限/dry_run/范围限定/上品接口成功与失败返回/校验错误/任务注册）；`pytest tests/test_lingxing_asin_sync.py tests/test_lingxing_info_sync.py tests/test_overseas_dedupe.py` 47 passed；`py_compile`、`npm run build` 通过；本地后端重启后 `/api/scheduler/jobs` 返回 27 个任务，含 #18 `lingxing_asin_sync`（每 1 小时、`recent_days=30`），空参数探测上品接口返回 400；当前库中已上传平台且 ASIN 为空共 500 行（近 30 天新建 5 行），默认参数下每小时只轮询近 30 天约 5 行
- **说明**：仅服务器实例 `ENABLE_SCHEDULER=true` 时定时任务才会运行；本地不执行

### [后端+前端] 海外仓定时同步未运行排查：定位为服务器环境配置缺失，并补齐缺失配置诊断
- **现象**：库存总览左上角「海外仓: 917 个 · 12-24 09:05」长时间未更新，服务器每日 21:00 的海外仓定时同步没有写入
- **证据链**（共享库 + 代码路径）：
  1. `overseas_inventories` 最近写入 `updated_at=2026-12-24 09:05:42`，对应本地 12-24 09:02:44 手动点击 `POST /api/restock/sync-overseas`（`backend/logs/backend.log.1`）；服务器 12-24 21:00、12-25 02:01 均未写库
  2. `scheduler_locks`：`overseas_inventory_sync` 于 12-25 02:01:11 加锁（expires 02:31:11），`updated_at` 同为 02:01:11 且 `is_active=0` → 同秒释放；`overseas_inventory_sync_job` 只要 `start_sync_async` 真正启动，等待循环至少 `sleep(2)`（即使后台失败也 ≥2 秒后才释放），同秒释放只可能是 `is_configured()` 为 False / `start_sync_async` 因未配置直接返回
  3. 后端强制单进程（`backend/main.py` `workers=1`），排除多实例竞争；12-24 21:09 快照行上的海外仓值是库存导入 UPSERT 保留的旧值，并非服务器回写
- **结论**：定时任务调度逻辑正常，原因为服务器运行环境缺少海外仓同步所需环境变量（`FEISHU_SYNC_APP_ID` / `FEISHU_SYNC_APP_SECRET` / `FEISHU_OVERSEAS_BASE_TOKEN` / `FEISHU_OVERSEAS_TABLE_ID` 任一为空）；需在服务器 `backend/.env` 补齐并重启后端（重启后启动补跑 60 秒内自动补同步一次）
- **改进**：
  - `backend/services/overseas_inventory_service.py`：新增 `missing_config_keys()`，`is_configured()` 基于其判断；`start_sync_async` 未配置提示列出实际缺失键名；`get_overseas_summary` 返回 `configured` / `missing_config`
  - `backend/routers/restock.py`：`GET /sync-overseas-status` 增加 `configured` / `missing_config`
  - `backend/services/scheduler.py`：`overseas_inventory_sync_job` 缺配置时告警列出缺失变量名；修复未拿到分布式锁时 `finally` 仍释放锁的问题（`acquired` 标记）
  - `frontend/src/pages/InventoryBot.tsx`：`configured === false` 时海外仓角标变琥珀色并显示「· 未配置同步」，悬停提示列出缺失变量
- **验证**：`py_compile` 通过；`pytest tests/test_overseas_dedupe.py tests/test_lingxing_info_sync.py` 39 passed（新增缺失配置诊断用例）；`npm run build` 通过；本地重启后 `/api/restock/overseas-summary` 返回 `configured=true, missing_config=[]`

### [后端+前端] 全量同步领星信息接入「定时任务设置」（仅服务器调度，本地不执行）
- **背景**：全量同步此前只有独立脚本与产品管理页进度条，没有定时任务入口；按要求纳入「系统设置 → 定时任务设置」，沿用现有约定「仅服务器实例 `.env` `ENABLE_SCHEDULER=true` 才启动调度器，本地默认 false 不会执行」
- **任务注册**（`backend/services/scheduler_config_service.py`）：新增 `lingxing_full_sync`（分组「产品」，默认 cron 每周日 01:00，避开 03:30 的低分产品统计 Listing 采集）；`details` 补充说明（单次约 40~70 分钟、进度在产品管理页查看、按店铺批次可撤回）
- **调度执行**（`backend/services/scheduler.py`）：新增 `lingxing_full_sync_job` 并注册到 `_JOB_FUNCS`（启动/保存配置时经 `apply_job_schedule` / `apply_all_job_configs` 自动生效，`max_instances=1`、`coalesce=True`）；分布式锁 `lingxing_full_sync`（360 分钟）+ 运行前心跳检测（状态/日志 5 分钟内写入视为手动脚本运行中则跳过）避免并发；每次定时执行 `reset=True` 做完整全量刷新，operator=定时全量同步
- **脚本重构**（`backend/scripts/run_full_lingxing_sync.py`）：`main()` 主体抽为 `run_full_sync(tenant_id, platform, execute, reset, only_store, retry_errors, operator_id, operator_name, emit_result) -> dict`，CLI 参数与行为保持不变；新增 `is_running_recently()`、`latest_log_path()`；`log()` 按天切换日志文件（适配后端常驻进程跨天）
- **前端**（`frontend/src/pages/ScheduledTasks.tsx`）：定时任务页默认每页 10 → 20 条（共 26 条，第一页即可看到新增的「全量同步领星信息（亚马逊平台商品）」以及此前位于第 2 页的「海外仓库存每日同步」「海外仓库存快照补写」；也可用搜索框搜索）
- **海外仓排查**：代码与数据均在——`InventoryBot.tsx` 的「海外仓」列/角标/同步按钮未改动，`overseas_inventories` 492 行、最新快照（12-24）476 行有海外仓值，本地 `.env` 飞书海外仓配置 `is_configured()=True`；定时任务设置页两个海外仓任务未被移除，只是排在第 17/18 条（原每页 10 条时在第 2 页）。另发现 `overseas_inventories.updated_at` 最近一次写入为 12-24 09:05（本地手动同步），服务器 12-25 02:01 的定时补跑锁秒级释放且未写库，需在服务器核对 `.env` 的 `FEISHU_OVERSEAS_BASE_TOKEN` / `FEISHU_OVERSEAS_TABLE_ID` 与服务器日志
- **验证**：`py_compile` 通过；`pytest tests/test_lingxing_info_sync.py` 29 passed；`run_full_sync` 空租户冒烟与 `is_running_recently` 判断通过；`npm run build` 通过；本地后端重启后 `/api/scheduler/jobs` 返回 26 个任务含 `lingxing_full_sync`（#17，cron 周日 01:00）与两个海外仓任务（#18/#19），`/api/products/sync-lingxing-info/full-progress` 仍为 104/104 已完成

---

## 2026-12-24

### [后端] 亮点回填：ERP Listing 的 title_differentiation 作为亮点兜底（修复部分行亮点为空）
- **核查背景**：确认 `/erp/sc/data/mws/listing` 实际字段（实测单条记录 72 个字段）：返回标题 `item_name`、亮点 `title_differentiation`、`asin`、价格 `price/list_price/listing_price`、币种 `currency_code`、状态 `status/is_delete`、`local_sku`、`small_image_url` 等；**不返回描述、五点描述、关键词**（这些只在 `product/search` 的 `attributes.product_description / bullet_point / generic_keyword` 中）
- **发现的缺口**：部分站点/商品的 `product/search` 不返回 `attributes.title_differentiation`，且已删除 Listing 的行不走搜索；而之前 `build_lingxing_incoming_fields` 的亮点只取 `parsed.highlight`，未用 Listing 的 `title_differentiation` 兜底，导致这些行亮点为空（抽查：`store:17` 18 行、`store:93` 72 行、`store:10` 132 行，多为已删除 Listing 行；`store:28/36` 该字段本身为空）
- **修复**（`backend/services/lingxing_service.py`）：`build_lingxing_incoming_fields` 在 `parsed["highlight"]` 为空时回退取 `listing["title_differentiation"]`；新同步（含流水线脚本）自动生效；新增单测 `test_build_incoming_highlight_listing_fallback`（29 passed）
- **回填**（新增 `backend/scripts/backfill_highlight_from_listing.py`）：只取 Listing 的 `title_differentiation`，按店铺整店分页/小店铺批量查询，仅补全本地 `highlight` 为空的行，每批写 `platform_sync_logs`（operator=亮点回填，按店铺 batch_id 可撤回）；`store:17` 验证回填 18 行、0 错误、4 次调用；**全量回填完成于 10:44:36**：查 101 个领星店铺（195 次 Listing 调用、0 错误，耗时约 5 分钟），命中并可回填 1,176 行（44 个店铺分组，另含 store:17 的 18 行，共 1,194 行）；回填后本地 `highlight` 非空行 24,090 → 25,284；回填日志按店铺 44 个批次可撤回

### [后端] 全量同步完成（流水线版）：104 组全部成功、0 错误，总耗时约 70 分钟
- **执行结果**（租户 1 Amazon 未删除 60,979 行；空 SKU 6 行跳过，有效 60,973 行）：
  - 104/104 个主店铺分组 `done`，**错误分组 0**，状态文件 `backend/backups/full_lingxing_sync_state.json`
  - 更新 **60,085 行**（补全字段 173,648、覆盖字段 81,824）；未变更 347 行；领星无数据 540 行；未匹配店铺 1 行（`store:11`）
  - 已删除 Listing 行 23,820 行；接口调用合计 2,623 次；同步日志 60,385 条，分属 103 个批次（`store:11` 无字段变更无日志），可在「同步记录」按店铺批次撤回
  - 当前库内状态分布：on_sale 22,774、off_sale 13,850、deleted 23,820、active 535（多为领星无数据保留本地旧值）
- **耗时**：18:07:22 首次启动（旧顺序版跑了 12 组 + 2 个小分组），18:37:05 流水线版续跑剩余 90 组 / 50,909 行，**19:17:46 完成**（流水线阶段 40 分 49 秒，全量总计约 70 分钟；原串行方案估算 4~6 小时）
- **验证**：`full-progress` 接口返回 `all_finished=true`、104/104 组、60,973/60,973 行（100%）、`error_groups=[]`；小店铺测试 `store:103`、`store:182` 与全量过程 0 错误；`pytest tests/test_lingxing_info_sync.py` 28 passed

### [后端] 全量同步大幅提速：流水线并行 + 已删除 Listing 跳过在线商品查询
- **目标**：全量剩余约 5 万行，目标压到 1 小时以内
- **数据依据**：统计已完成分组 7,108 行的 `platform_sync_logs`：已删除 Listing 行 2,473 条（约 35%），其搜索专属字段（亮点/描述/五点/关键词）变更为 **0 条**（这些行仅由 ERP Listing 兜底更新 title/asin/price/currency/status + 成本价），说明 `product/search` 对已删除 Listing 无数据，可安全跳过搜索
- **限流实证**：对 `product/search` 并发 3 个请求全部返回 `3001008 new requests too frequently`，确认令牌桶容量 1（APP ID + URL）只能串行；不同接口 URL 可并行
- **改动**（`backend/scripts/run_full_lingxing_sync.py` 重写为流水线）：
  1. 三条接口链路独立线程并行：Listing 线程（整店分页/小店铺批量，含已删除）→ 过滤已删除 Listing 的 SKU → 搜索线程调 `product/search`；成本线程在 Listing 就绪后查 `productList` 与搜索并行；主线程在搜索完成后计算差异并批量写库（多行 CASE UPDATE + 多值 INSERT 日志），与下一店铺搜索重叠
  2. 已删除 Listing 的 SKU 跳过 `product/search`（省约 35% 搜索调用），仍保留 Listing 标题/ASIN/价格/币种/状态兜底及成本价
  3. 多店铺数组行（582 行、13 个主店铺分组）在流水线末尾复用 `sync_lingxing_platform_info` 按候选店铺顺序回退；被中断的分组（`running`/`pending_fallback`）沿用原 `batch_id`，同店铺整批撤回不拆分
  4. 进度状态新增 `current_key`/`current_stage` 与 `pending_fallback`；`backend/routers/products.py` 的 `full-progress` 接口支持当前分组提示、把 `pending_fallback` 行计入已处理与汇总（避免进度/ETA 偏差）
- **验证与效果**：小店铺 `store:103`（43 行）8s 更新 43/43、`store:182`（172 行）12s 更新 172/172，均 0 错误；全量 18:37:05 续跑 90 组 / 50,909 行，`store:62`（878 行，874 个活跃 SKU）搜索仅约 19s，`store:9`（824 行）43s 完成 0 错误；18:39 接口显示 16/104 组、12,093/60,973 行（19.8%），预计剩余约 40~45 分钟（约 19:20 前后完成）
- **说明**：同一接口受领星令牌桶限制无法再靠多线程提速；当前 `.env` 仅 1 个 APP ID（且 Listing 文档注明同账号多 APP ID 共享令牌桶），本轮先以流水线+跳过已删除搜索提速

### [后端] 全量同步 ETA 口径修正（只按本次运行完成的分组估算）
- **现象**：页面进度条显示「预计剩余约 2 小时 32 分钟」，与 keep-alive 优化后速度不符
- **原因**：`full-progress` 接口 ETA 取最近 5 个已完成分组（含优化前的慢分组 `store:17` 446s、`store:28` 294s、`store:1` 143s 以及启动开销放大的 5 行小分组 `store:72` 7s），把历史慢速速率套到了剩余 5.5 万行上
- **修复**（`backend/routers/products.py`）：ETA 仅使用 `finished_at >= state.last_run_at` 的本次运行已完成分组（无则回退最近完成分组），仍取最近 5 个；修正后接口返回 `eta_seconds≈5690`（约 1 小时 35 分钟，8/104 组、6,181/60,973 行 10.1%）
- **验证**：`py_compile` 通过、直接调用接口核对返回字段；后端重启加载（另：`store:36` 966 行 146s、`store:10` 981 行 56s，不同店铺因活跃 Listing 数量/响应大小不同存在 2~3 倍速度差异）

### [后端] 全量同步提速：HTTP 长连接复用（keep-alive）+ 多线程可行性结论
- **背景**：全量同步耗时较长，评估多线程/多进程拆分优化
- **领星限流约束**（官方文档 + 接入指南）：`product/search`、`erp/sc/data/mws/listing`、`local_inventory/productList` 令牌桶容量均为 1，维度为 APP ID + 接口 URL，令牌在请求完成/异常/超时（2min）后才回收；同一接口并发请求会触发 3001008 限流，因此同接口再多线程/多进程拆分也无法提升吞吐；目前仅 `product/search` 与 `mws/listing` 两条独立接口路径并行（已实现），成本价查询与写库在 search 之后串行执行
- **瓶颈实测**：原来每次 `requests.get/post` 都新建连接，TCP/TLS 握手约 0.75s/次（复用长连接仅 0.015s）；优化前 `product/search`（20 SKU）约 2.07s、`productList` 约 0.96s、Listing 1000 条分页约 8.52s
- **改动**（`backend/services/lingxing_service.py`）：新增全局共享 `requests.Session`（`_get_http_session`，`HTTPAdapter(pool_connections=8, pool_maxsize=16)` 长连接复用），`call_api` 改用该 Session，`RequestException` 时换连接重试（最多 5 次）
- **优化后实测**：`product/search` 1.04~1.30s/次、`productList` 0.24s/次、Listing 1000 条分页 2.96s；`store:10`（981 行）用时 56s（同规模 `store:1` 优化前 143s，0 错误，63 次调用）
- **验证**：`py_compile`、`pytest tests/test_lingxing_info_sync.py` 28 passed；脚本 18:25:48 续跑剩余 98 组（56,767 行），预计剩余约 53~60 分钟（约 19:20 前后完成）；后端已重启加载新代码

### [后端+前端] 全量同步进度可视化（页面进度条）+ 批量写库优化
- **背景**：全量同步脚本在独立后台运行，产品管理页看不到进度；首组 store:17（2,078 行）实测 446s，其中逐行 UPDATE + INSERT 日志在远程 MySQL 上约 90ms/行（写库阶段约 150s）
- **进度接口**（`backend/routers/products.py`）：新增 `GET /api/products/sync-lingxing-info/full-progress`，读取 `backend/backups/full_lingxing_sync_state.json` 与最新 `backend/logs/full_lingxing_sync_*.log`，返回运行状态（日志/状态文件 5 分钟心跳判断 running / stalled）、已完成分组数、按计划行数估算的进度百分比、当前分组与阶段（解析 `x-y/n` SKU 进度）、已用时、预计剩余（按最近完成分组秒/行）、累计汇总、最近完成分组、异常分组；分组行数计划（按 `store_ids[0]` 统计、跳过空 SKU）进程内缓存 5 分钟
- **写库优化**（`backend/services/lingxing_service.py`）：`sync_lingxing_platform_info` 写入改为每 100 行一批——一条多行 `CASE WHEN` UPDATE（仅对发生变更的字段生成 WHEN 子句）+ 一条多值 INSERT 留档日志（新增 `_log_sync_ops_bulk`），替代逐行 UPDATE + INSERT；store:72（5 行）实测更新 5 行、日志 5 条，DB 值与 `after_data` 完全一致；`pytest tests/test_lingxing_info_sync.py` 28 passed
- **前端**（`frontend/src/pages/ProductManagement.tsx`、`frontend/src/api.ts`）：产品管理表格上方新增全量同步进度条——运行中显示进度条、已完成分组、已处理行数、已用时、预计剩余、当前分组阶段；完成后显示更新/补全/覆盖/无数据/异常分组汇总，可关闭并记忆（localStorage）；切页/刷新后自动恢复；运行中每 4 秒、空闲 15 秒轮询；新增 `productsApi.getFullLingxingInfoSyncProgress`；`npm run build` 通过
- **执行进展**：store:17（2,078 行）更新 2,051 行（补全 6,559、覆盖 2,760、已删除 Listing 955、129 次调用、0 错误、446s）；store:28（1,033 行）更新 991 行（294s、0 错误）；store:175（19 行）、store:72（5 行）已同步；18:20 起带批量写库优化续跑剩余分组（约 57,838 行），重算预计剩余约 2.5~3 小时（约 21:00 前后完成）

### [后端] 全量同步领星信息：整店分页 + 双路并行 + 按主店铺分批断点续跑脚本
- **背景**：全量范围租户 1 Amazon 未删除 60,979 行 / 6,872 产品 / 104 个主店铺分组（1 个店铺未匹配领星，6 行空 SKU 跳过，多店铺数组行 582 行按 `store_ids[0]` 归属）；旧逻辑逐批查询 Listing/search 串行约 9,767 次接口调用，估算需 4~6 小时
- **优化**（`backend/services/lingxing_service.py`）：
  1. `call_api` 增加 `return_body` 参数（读取 Listing 响应的 `total`）；`sync_lingxing_platform_info` 增加 `store_id_filter`（按 `store_ids[0]` 分批过滤，避免重复调用）
  2. Listing 查询：店铺 SKU 数 ≥ 100 时改为整店分页（`offset/length=1000`）再按需过滤，小店铺按每批 10 个 `seller_sku` 查询
  3. 两条接口路径用 `ThreadPoolExecutor(max_workers=2)` 并行（`product/search` 每批 20 个 + `mws/listing`）；领星文档确认两个接口令牌桶容量均为 1 且维度为 APP ID + 接口 URL，因此同路径保持串行、跨路径可并行
- **脚本**（`backend/scripts/run_full_lingxing_sync.py`）：按主店铺分组逐组调用同步函数，每组独立 `batch_id`（可在同步记录按组撤回）；进度断点写入 `backend/backups/full_lingxing_sync_state.json`，日志写入 `backend/logs/full_lingxing_sync_YYYYMMDD.log`；支持 `--execute`（默认 dry-run）、`--reset`、`--only-store`、`--retry-errors`
- **耗时估算**（实测：店铺 17 的 100 行 dry-run 37.3s / 10 次调用；单次 `product/search` 0.9~2.1s、Listing 1000 条分页约 8.5s、`productList` 约 1s）：唯一 (sid, sku) 约 63,219 个 → search 约 3,161 次调用 ≈ 80~110 分钟，Listing 整店分页约 35~45 分钟（与 search 并行），成本价查询约 3~5 分钟，全量预计 **1.5~2.5 小时**
- **执行**：后端已重启加载优化代码；小店铺 store:175（19 行）正式执行 9s / 4 次调用，更新 18 行（补全 35、覆盖 18、0 错误，批次 `4613d08232404a3e`）；全量任务于 18:08 后台启动（103 组 / 60,954 行，续跑跳过 store:175）

### [后端+前端] 平台商品新增「亮点」字段（领星 title_differentiation 同步）+ 标题/亮点合并串拆分
- **背景**：领星部分 Listing 的 `summaries.itemName` 会把「标题 | 亮点」用 `|` 拼在一起（如 `décorations marines pour premier anniversaire thème jaune bleu guirlande | décorations marines ... banderole un an après animaux océan`），而领星独立字段 `attributes.item_name` / `attributes.title_differentiation` 分别存标题与亮点；之前只取合并标题、本地无亮点字段导致亮点缺失
- **改动**：
  1. 数据库：`platform_products` 新增 `highlight TEXT NULL` 列（`backend/database/database.py` 启动迁移补列；已对正式库执行 ALTER）
  2. 解析（`backend/services/lingxing_service.py`）：
     - 新增 `split_title_highlight` 拆分 `|`/`｜` 合并串；`parse_published_product_info` 返回 `highlight`
     - 覆盖领星三种实际情况：
       1) 标题/亮点本来就正常分开：标题取 `item_name`，亮点取 `title_differentiation`
       2) 标题与亮点合并进标题且独立亮点字段为空：`item_name`/`summaries.itemName` 含 `|` 时拆分（前标题、后亮点）
       3) 标题是合并串且独立亮点字段也有值：亮点取 `title_differentiation`，标题取 `|` 前部分（纯标题则原样取 `item_name`）
     - `LINGXING_INFO_FIELDS` 加入 `highlight`；新旧两个同步流程（`sync_lingxing_platform_info` 与 `sync_uncovered_platform_info`）均写入/补全 highlight；`rollback_sync_batch` 允许字段加入 `highlight`
  3. 接口（`backend/routers/products.py`）：平台商品查询返回 `highlight`（`get_platform_products` / `get_product`）；新增/编辑平台商品支持 `highlight`；编辑/删除日志 before_data/after_data 包含 highlight
  4. 前端（`frontend/src/pages/ProductManagement.tsx`、`frontend/src/api.ts`）：平台商品编辑弹窗在「标题」下方新增「亮点」输入框；平台商品列表/列设置新增「亮点」列；同步预览字段标签加入「亮点」并在说明中标注标题/亮点拆分规则
- **数据同步**：对产品 `BXHS-CP-00002`「E-水母1岁横幅」（13 行）执行同步（批次 `c45db09d2cec4820`）：9 行补全亮点（如 id=37575 E-BE 亮点=`décorations marines ... banderole un an après animaux océan`），2 行标题按领星独立字段更新，其余价格/成本/描述/五点/关键词/状态按规则同步；本地无合并标题残留
- **测试/验证**：`pytest tests/test_lingxing_info_sync.py tests/test_product_lib_coverage.py` 41 passed（新增标题/亮点三种情况 + 全角分隔符等用例）；真实预览 row id=3581（标题合并串且亮点独立字段为空）正确拆分标题与亮点 `ADULT USE ONLY`；`npm run build` 通过；`get_platform_products` 实测返回 highlight；后端重启并探测路由存活
- **后续**：历史存量标题中仍含 `|` 的行（约 4098 行）未做无差别本地拆分，重新在产品管理勾选对应产品点「同步领星信息」即可按领星字段自动修正标题与亮点

### [后端] 修复同步领星信息未读取本地已有 ASIN（导致已有 ASIN 被误判为空反复补全/覆盖）
- **现象**：管理员执行「同步领星信息」后，产品 `BXHS-CP-00001` 的 12 行本地明明已有 ASIN，结果仍显示并写入 ASIN「补全」（同步记录 `before_data.asin` 为 null）
- **原因**：`sync_lingxing_platform_info` 查询 `platform_products` 的 SELECT 未包含 `asin` 列，`existing` 字典里没有 asin → 每次都被当作“本地为空”，触发 fill/overwrite（同值时写回同值并产生错误日志；若本地不一致还会被覆盖）
- **修复**：SELECT 增加 `asin` 并映射到 `existing["asin"]`，ASIN 与其他字段统一走差异判断：本地无值→补全；本地有值且一致→不产生变更、不写入、预览不显示；本地有值与领星不一致→领星覆盖；领星无值→保留本地；新增单测 `test_existing_asin_only_overwritten_when_different_not_when_equal`
- **数据清理**：核对批次 `dfd5c8531ca64867` 的 12 条日志均为 ASIN 同值空写（当前 DB 值与 after_data 一致，before_data 因缺列记录为 null，若撤回会误把 ASIN 置空）→ 已删除这 12 条无效日志；本地 ASIN 实际值未变
- **验证**：真实预览产品 1 的已有 ASIN 行（177/38552/38557）`rows_changed=0`；`pytest tests/test_lingxing_info_sync.py` 19 passed

### [后端+前端] 两个领星同步任务支持切页返回恢复（异步不中断、返回可接管进度/结果）
- **背景**：产品管理页切换路由会卸载组件，之前离开页面后前端轮询/弹窗状态丢失，返回后需重新点击才能看到任务结果
- **后端**（`backend/routers/products.py`）：`sync-platform-info` 与 `sync-lingxing-info` 任务状态新增 `job_id`、`finished_at`（结束时间戳），新同步额外返回 `product_ids`（用于预览完成后继续执行所选产品）；任务仍在后台线程异步执行，结果保留在进程内按租户任务状态中
- **前端**（`frontend/src/pages/ProductManagement.tsx`）：两个同步任务在页面挂载时自动查询状态——若仍在运行则恢复按钮「预览中/同步中 + 阶段」并接管轮询，完成时自动弹预览/结果弹窗；若刚完成（30 分钟内、本标签页未展示过该 job）则自动恢复结果弹窗；已展示过的任务用 sessionStorage 记录避免重复弹出；任务失败也会恢复报错提示
- **验证**：`py_compile`、`pytest tests/test_lingxing_info_sync.py` 18 passed、`npm run build` 通过、后端重启并探测存活

### [后端+前端] 同步领星信息补齐 ERP Listing 兜底（已删除状态 + ASIN + 价格币种 + 本地 SKU）
- **背景**：实测产品 `BXHS-CP-00001`（G-独家定制海洋爆米花）发现：领星 G-SE（瑞典）Listing 已删除但本地仍显示在售；G-MX/G-CA 的 `product/search` 未返回价格币种导致售价对不上；D-USA-CA `product/search` 无资料导致成本价未补全；同步字段缺少 ASIN、状态缺少「已删除」
- **原因**：`product/search` 不返回已删除/停售 Listing，且部分站点不返回 `purchasable_offer/list_price`；此前仅依赖 `product/search` 判定数据是否存在；平台商品状态原先只有在售/停售
- **修复**：
  1. `backend/services/lingxing_service.py` 新增 `build_lingxing_incoming_fields`：同步查询 ERP Listing（`/erp/sc/data/mws/listing`，不传 `is_delete` 同时拿到已删除记录）；状态以 Listing 为准（`is_delete=1` → **`deleted` 已删除**，`status=0` → `off_sale` 停售，`status=1` → `on_sale` 在售）；标题缺失用 Listing `item_name` 兜底；**新增 ASIN 同步字段**（产品详情 `summaries[0].asin` 优先，缺失用 Listing `asin` 兜底）；价格/币种在产品详情缺失时用 Listing `price/currency_code` 兜底；`local_sku` 直接取 Listing 记录；描述/五点/关键词仍来自产品详情，领星无值时保留本地
  2. 新增平台商品状态 `deleted`（已删除）：`backend/routers/products.py` 状态归一化/导出映射、`frontend/src/pages/ProductManagement.tsx` 状态下拉（在售/停售/已删除）、状态颜色与文案、同步字段标签/展示格式；预览/结果弹窗增加「已删除Listing行」统计；`backend/tests/test_lingxing_info_sync.py` 新增用例（共 18 个）
- **数据核对（产品 BXHS-CP-00001 共 14 行）**：13 行有 SKU、1 行 SKU 为空（id=78582 G-IE，跳过）；已执行同步修正（批次 `d4db0ebf0d2e4e3b`、`944237cb76484734`）：
  - G-SE（id=38557，瑞典）：`status` active→**deleted（已删除）**、`asin` 补全 `B0GXZSJJ1R`、`price` 199.55→201.04 SEK、`cost_price` 补全 7.50
  - G-MX（id=177）：`price` 408.54→314.97 MXN
  - G-CA（id=178）：`price` 28.72→21.22 CAD
  - D-USA-CA（id=1）：`cost_price` 补全 7.50
  - 其余 9 行与领星一致无需变更；本地 G-SE 只有 1 条（id=38557），另一条同 SKU 为 G-ES 西班牙（id=38556），无两条瑞典
- **验证**：真实预览 27 次领星调用、0 异常、未写库；真实执行更新 4+1 行、日志可撤回；`pytest tests/test_lingxing_info_sync.py tests/test_product_lib_coverage.py` 全通过；`npm run build` 通过；后端已重启并探测路由存活

### [后端+前端] 产品管理新增「同步领星信息」按钮；清理平台商品重复行（店铺+SKU 唯一）
- **背景**：产品管理已有平台商品字段需从领星在线商品同步（标题/产品描述/五点描述/关键词/货币/售价/成本价/状态）；本地 `platform_products` 存在历史重复行（同产品+店铺+SKU 多行）及多店铺合并行，需按领星唯一口径清理
- **清理**：
  1. 新增 `backend/services/platform_product_dedupe.py` + `backend/scripts/cleanup_platform_product_duplicates.py`：按领星唯一键（店铺+SKU，单店铺行、SKU 非空）分组；保留字段最完整行（并列取最早创建/最小 id），其余重复行非空字段合并补全到保留行后软删除；多店铺数组行与空 SKU 行跳过
  2. 已执行：租户 1 Amazon 行 61,141 → 60,979（132 组重复共软删 162 行，含 1 组跨产品重复 `EU-G-9999` 保留 id=78583）；清理前完整备份 `backend/backups/platform_products_dup_1_20261224_164401.json`；复核剩余（店铺+SKU）重复组为 0
- **同步功能**：
  1. `backend/services/lingxing_service.py` 新增 `compute_lingxing_info_changes` / `sync_lingxing_platform_info`：按 产品+店铺+SKU 匹配已有 Amazon 平台商品行（不新增、不动其它平台/产品主表）；字段规则：本地空且领星有值→补全，两边有值且不同→领星覆盖，本地有值而领星空→保留本地，相同→不变；成本价取领星本地产品 `cg_price`（人民币原值，经 `/erp/sc/data/mws/listing`→`local_sku`→`productList` 获取）；多店铺数组行按数组顺序取首个查到数据的店铺；状态 DISCOVERABLE→on_sale 否则 off_sale；预览 `dry_run` 不写库，正式同步逐行写 `platform_sync_logs(update_platform)` 支持按批次撤回（`rollback_sync_batch` 放行字段新增 `cost_price`）
  2. `backend/routers/products.py` 新增 `POST /api/products/sync-lingxing-info/preview|execute`、`GET /api/products/sync-lingxing-info/status`（后台任务，按租户单任务，权限 product:edit 或 platform:edit）
  3. `frontend/src/api.ts`、`frontend/src/pages/ProductManagement.tsx`：工具栏新增「同步领星信息」按钮（需先勾选产品）；点击先预览差异弹窗（汇总统计、搜索/筛选、行勾选、展开查看字段「本地原值→领星新值」及补全/覆盖动作），执行后弹出结果弹窗（可进同步记录/撤回本次同步）；与旧「同步产品/信息」按钮互斥禁用
- **测试/验证**：`py_compile` 通过；新增 `backend/tests/test_lingxing_info_sync.py` 11 passed（字段规则 + 清理计划），`pytest tests/test_lingxing_info_sync.py tests/test_product_lib_coverage.py` 24 passed；`npm run build` 通过；真实预览产品 `BXHS-CP-07650`/`EU-C-836` 行：成本价空→补全 6.10 CNY，其它字段一致无变更且预览不改库；真实执行→撤回→再执行验证通过（批次 `a7ae55e2565345ee` 保留，成本价 6.10 已写入）；旧 8002 进程已重启，新路由探测返回 401（存活），Vite 开发服务已编译新页面

### [后端] 等级池排除小站点（土耳其/新加坡/日本/阿联酋）
- **背景**：等级池需剔除四个小站点，不展示也不计入统计；此前仅排除巴西/墨西哥/欧洲小国
- **操作**：
  1. `backend/services/grade_service.py`：`GRADE_EXCLUDED_COUNTRIES` 新增「土耳其、新加坡、日本、阿联酋」——等级池列表、六档统计、国家/店铺筛选候选统一生效；行级等级仍全量落库（库存机器人等级列不受影响）
  2. `_pool_cache_stale` 增加排除国家残留检测：物化池表 `grade_pool_rows` 若仍残留排除国家行则视为过期自动重建（无需等手动重算，部署后首次查询即可清掉旧行）
  3. 更新模块 docstring 口径说明
- **测试**：`backend/tests/test_grade_service.py` 新增 `test_pool_excludes_small_sites`（四国不进池/不统计/筛选为空、行级等级仍生成、物化表残留排除国家行自动重建）
- **验证**：`py_compile` 通过；`pytest tests/test_grade_service.py` 36 passed；只读核查正式库 `grade_pool_rows` 现有四个小站点残留 56 行（日本 31 / 阿联酋 21 / 土耳其 2 / 新加坡 2），重启后首次查询会自动重建清除

### [后端] 库存机器人筛选店铺仅展示 Amazon 平台店铺
- **背景**：库存机器人仅服务 Amazon 平台，但 `/restock/filter-options` 未按平台过滤，店铺筛选混入了 Ozon/Temu/TikTok/Shein 等其它平台店铺
- **操作**：`backend/routers/restock.py` 的 `get_filter_options`：
  1. 店铺查询增加平台限定 `LOWER(stores.platform) IN ('amazon', '亚马逊')`（历史平台值大小写混用，统一小写匹配）
  2. 非管理员用户的国家选项查询（`user_store_sites`）同步限定 Amazon 平台，保持国家-店铺联动口径一致
- **涉及文件**：`backend/routers/restock.py`
- **验证**：`py_compile` 通过；直接调用接口函数校验（真实库）：返回 106 个店铺全部为 Amazon 平台（已过滤 31 个非 Amazon 活跃店铺），按国家「美国」联动后 8 个店铺也全部为 Amazon；无需前端改动

## 2026-12-21

### [前端+后端] 等级池手动重算改为后台非阻塞执行（同租户并发/多人同时点击只触发一次）
- **背景**：原 `POST /grades/recompute` 同步执行约 30 秒，点击后请求阻塞且前端一直弹 loading；多人同时点击可能触发多次全量重算互相覆盖
- **操作**：
  1. `backend/services/grade_service.py`：新增后台重算状态机（`_RECOMPUTE_STATUS` + `_RECOMPUTE_GUARD`）与 `start_recompute_async` / `_do_recompute_background` / `get_recompute_status`。同租户同一时刻仅允许一个任务：运行中再次触发直接返回 `started=False, reason="running"` 与当前状态，不重复起线程；后台线程独立 `SessionLocal` 执行 `recompute_grades`，成功/失败/异常均回收 `is_running` 并记录 `result`/`error`/`finished_at`
  2. `backend/routers/grade.py`：`POST /grades/recompute` 改为调用 `start_recompute_async` 立即返回（仅 admin）；新增 `GET /grades/recompute-status` 供前端轮询当前租户重算状态
  3. `frontend/src/api.ts`：新增 `GradeRecomputeStatus` / `GradeRecomputeStartResult` 类型与 `gradeApi.getRecomputeStatus()`，`recompute` 移除 180s 长超时并返回启动结果
  4. `frontend/src/pages/GradePool.tsx`：点击重算不再阻塞等待，提交后台任务后按钮切「重算中…」loading、显示当前步骤文字，按 1.5s 轮询状态直至完成/失败；完成后成功提示并静默刷新列表；进入页面若发现已有任务在跑（其他管理员触发/刷新页面）自动接入轮询；点击时后端返回 `reason="running"` 则提示「已有重算任务在后台运行中，已接入进度」并接入，不重复触发
  5. `backend/tests/test_grade_service.py`：新增后台重算立即返回、同租户重复/并发调用只起一个线程、完成后可再次触发、结果/异常状态回写等用例
- **涉及文件**：`backend/services/grade_service.py`、`backend/routers/grade.py`、`frontend/src/api.ts`、`frontend/src/pages/GradePool.tsx`、`backend/tests/test_grade_service.py`
- **验证**：`pytest tests/test_grade_service.py` 35 passed（新增 2 个后台任务用例）；`pytest tests/test_grade_service.py tests/test_overseas_dedupe.py tests/test_product_lib_coverage.py` 57 passed；`py_compile` 与路由导入/签名检查通过；`tsc --noEmit` 改动文件无新增报错；`npm run build` 通过（11.63s）；Playwright mock 实测：点击重算后确认框立即关闭、仅 1 次 POST、表格无遮罩且仍可点击刷新、后台轮询 3 次完成后自动刷新列表并提示成功；进入页面时自动接入他人正在运行的任务；点击时返回 `reason="running"` 时接入现有任务而不重复触发
- **说明**：状态机保存在当前后端进程内存（项目约定 `workers=1` 单进程）；重启后端会丢失进行中任务的状态，重新点击即可

### [前端+后端] 等级池移入库存机器人子菜单；等级规则 v4（E 0~10，D 为新品保护等级）
- **背景**：等级池原挂在「进销存」下；原 v3 规则 D=0 销量、E=1~10，仅保护期内新品 1~10 件升 D，3 个月以上 0 销量老品仍在 D；本次拍板 D 专作新品保护等级、E 承接 0~10
- **操作**：
  1. `frontend/src/components/Layout/MainLayout.tsx`：机器人中心 > 库存机器人 改为可展开子菜单（子项「库存总览」`/inventory` + 「等级池」`/grade-pool`），并将等级池从进销存移除；同步调整 `robotPaths`/`inventoryPaths`、二级菜单 `openKeys`（`inventory-robot-group`）自动展开，折叠菜单与菜单搜索兼容嵌套层级
  2. `backend/services/grade_service.py`（规则版本 v3→**v4**）：销量档改为 S[301,+∞)/A[101,300]/B[31,100]/C[11,30]/E[0,10]，D 移出销量档；`classify_grade` 将 0/NULL/负数/10 均归 E；新增 `resolve_grade`——锚定上架时间（首单优先，缺失回退 Listing 创建日期）3 个自然月内且月销 0~10 → D 新品保护（创建 3 个月内无销量进 D，首单 3 个月内 1~10 不掉落 E；新品 ≥11 按销量定档），三个月以上 0 销量 → E；等级池 `_pool_union` 普通行/欧洲四国合并组同步新口径（合并组 0~10 且新品 → D，否则 0~10 → E）
  3. `backend/models/product_grade.py`、`grade_pool_row.py`：规则版本默认值与新品/等级注释同步 v4
  4. 前端描述：`GradeBadge.tsx`、`GradePool.tsx`、`InventoryBot.tsx`、`RatingOptimizationBot.tsx`、`api.ts` —— D 描述为「新品保护（3个月内新品）」并使用紫色徽标与新品保护 Tooltip，E 描述为「微量动销（0~10）」；等级池页头规则说明、统计卡范围、筛选下拉、提示文案同步更新，移除已无意义的 D 档「新品/普通」拆分展示
  5. `backend/tests/test_grade_service.py`：按 v4 更新全部分档预期，新增 `resolve_grade` 用例与 `test_new_product_rule_force_d` 覆盖（新品 0 销量→D、3 个月内首单 1~10→D、新品 15→C、3 个月以上老品 0 销量→E）
- **涉及文件**：`frontend/src/components/Layout/MainLayout.tsx`、`frontend/src/components/GradeBadge.tsx`、`frontend/src/pages/GradePool.tsx`、`frontend/src/pages/InventoryBot.tsx`、`frontend/src/pages/RatingOptimizationBot.tsx`、`frontend/src/api.ts`、`backend/services/grade_service.py`、`backend/models/product_grade.py`、`backend/models/grade_pool_row.py`、`backend/tests/test_grade_service.py`
- **验证**：`pytest tests/test_grade_service.py` 33 passed；`pytest tests/test_grade_service.py tests/test_overseas_dedupe.py tests/test_product_lib_coverage.py` 55 passed；`py_compile` 通过；`tsc --noEmit` 改动文件无新增报错（仅存量 `UploadProps`）；`npm run build` 通过（12.82s）；Playwright mock 实测：进入 `/grade-pool` 时菜单层级为「机器人中心 > 库存机器人 > 等级池」且自动展开/高亮，进销存不再含等级池；点击「库存总览」仍保持库存机器人子菜单展开；等级池页显示 D 新品保护紫色徽标与 Tooltip、E 0~10、统计卡与筛选选项文案正确；无新增运行时报错
- **后续**：后端重启后，需在「等级池」页点「手动重算」（管理员）或调用 `POST /api/grades/recompute` 使当前期存量数据按 v4 重算；后续每月 3 号定时任务自动按 v4 生成

## 2026-12-19

### [后端] 海外仓同步同日多条同键记录改为合并求和（不再只取其中一条）
- **背景**：飞书海外仓源表偶发同一 SKU 同一天存在多条记录（实测示例：`USA-C-887` / 蓝色月亮豪华笨笨熊蛋糕 / 2026-12-21 有「可售」770 与 38 两条），原 `dedupe_latest` 同日期 `>=` 直接覆盖，导致只保留最后一条、漏算库存
- **操作**：`backend/services/overseas_inventory_service.py`
  1. 新增 `_merge_same_day`：同一 `(SKU, 品名)` 同一日期多条记录合并——**可售数量求和**（770 + 38 = 808）、最大库龄取非空最大值、站点/飞书记录ID取首个非空值
  2. `dedupe_latest`：仅当新日期 `>` 当前日期时整体替换（跨日期仍取最新日期，不与旧日期累加）；`==` 时改为合并；缺日期/None 可售等原有兼容行为保持不变（不原地修改入参）
  3. 模块 docstring 去重口径同步说明同日合并规则
- **涉及文件**：`backend/services/overseas_inventory_service.py`、`backend/tests/test_overseas_dedupe.py`（新增）
- **验证**：`pytest tests/test_overseas_dedupe.py` 9 passed（770+38=808、同日三条累加、跨日期替换不累加、旧日期迟到忽略、不同品名/不同 SKU 不合并、缺日期兼容、可售 None 处理）；`py_compile` 通过
- **后续**：重启后端后生效；下次同步（手动或 21:00 定时任务）即按合并求和口径写入 `overseas_inventories` 与最新快照主行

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
## 2026-12-28

### [后端+前端] 修复「同步产品/信息」预览 154 行但列表空白、动作统计全 0
- **现象**：产品库未收录 155 行，点击「同步产品/信息」预览显示本次处理 154 行，但「将新增平台信息」等统计全为 0、列表暂无数据。
- **根因**：覆盖度分类已只按成品（`product_type='finished'`）统计同名，但同步预览的品名归属查询 `name_to_pids` 未过滤成品，同品名配件一起命中后被判为「品名歧义」，154 行全部计入未展示的 `skipped_multi_name` 跳过，最终列表为空。
- **修复**：
  - `sync_uncovered_platform_info` 品名匹配限定 `product_type='finished'`，与收录口径一致
  - 预览/结果弹窗新增「同名多产品跳过」展示 `skipped_multi_name`
  - 预览接口返回统一带 `rows` 字段
- **验证**：真实库预览返回 238 条平台行（全部为新增平台行），单测 `test_uncovered_platform_preview.py` 2 passed
- **涉及文件**：`backend/services/lingxing_service.py`、`frontend/src/pages/ProductManagement.tsx`、`backend/tests/test_uncovered_platform_preview.py`

### [后端+前端] 预览行键补齐店铺去重、勾选按店铺过滤
- 预览行 `row_key` 由「品名+SKU」改为「品名+SKU+店铺」，同一 SKU 多店铺不再出现重复行键（真实库 238 行 / 238 个唯一键，此前 238 行仅 80 个唯一键）。
- 正式同步的 `selected_keys` 过滤改为按「品名+SKU+店铺」匹配；店铺解析前移，未勾选的组合不会创建产品/平台行。
- 预览弹窗新增「展开平台行数」，区分快照行数（154）与平台商品行数（238，按 产品+SKU+店铺 去重后）。
- 数据排查：`platform_products` 现存 2 组完全重复（temu_half 店铺 146：EU-B-520 id 24067/24068、EU-F-468 id 30083/30084），另有 1 条 amazon 遗留多店铺空 SKU 行（id 80844）。未自动删除。
- **涉及文件**：`backend/services/lingxing_service.py`、`frontend/src/pages/ProductManagement.tsx`、`backend/tests/test_uncovered_platform_preview.py`

- **数据清理（2026-12-28）**：软删除 `platform_products` 重复行 id 24068、30084（对应保留 24067、30083）及 Amazon 异常多店铺空 SKU 行 id 80844；复核剩余多店铺行 0、同产品+平台+店铺+SKU 重复 0。

- **同步新增平台行标记已上传**：`sync_uncovered_platform_info` 新增平台行时按是否有 ASIN 写入 `is_uploaded_to_platform`（有 ASIN=1），并记录到同步日志 after_data；已回填该按钮历史新增的 861 行（今日 3 个批次）为已上传平台，剩余有 ASIN 但未标记 0 条。

## 2026-12-28 店铺分组「亚马逊全账号」改造与数据恢复
- **背景**：2026-12-25 17:19 通过批量添加店铺接口把 104 个 Amazon 店铺的 `stores.group_id` 全部改为 79（单值字段导致原分组被搬空）；17:20 批量设置人员删除了这些店铺的 user_stores 并写入 3 人 × 104 条。
- **方案**：`store_groups` 新增 `rule_type` 列，`all_amazon` 表示动态分组（自动包含全部 Amazon 店铺，不占用 stores.group_id）；分组 79「亚马逊全账号」标记为 `all_amazon`，店铺按 `shop_abbr` 恢复原分组。
- **代码**：
  - `backend/migrations/add_store_group_rule_type.py` 新增列迁移
  - `backend/routers/store_groups.py`：列表/树/店铺/人员/驾驶舱选项对动态分组展开全部 Amazon 店铺；禁止对动态分组手动加店/移店/批量覆盖人员
  - `backend/routers/stores.py`：更新/批量分配分组禁止选动态分组
  - `frontend/src/pages/StoreManagement.tsx`：动态分组打标「动态·全部Amazon」，隐藏分配人员/添加店铺/移除，归属分组下拉排除动态分组
  - `frontend/src/pages/OrgManagement.tsx`、`frontend/src/components/StoreGroupPicker.tsx`：跳过多动态分组，避免覆盖店铺真实归属
  - `backend/tests/test_store_group_virtual_all_amazon.py` 单测 1 passed
- **数据恢复**：备份 `backend/backups/store_group79_restore_20261228.json`；82 个 Amazon 店铺按 shop_abbr 恢复到原分组，22 个无对应分组的置为空；删除 12-25 批量写入的 312 条 user_stores（原 10 条旧绑定已被删，日志无法还原）。

- **人员绑定恢复（2026-12-28）**：使用 2026-12-25 04:00 备份 `bxhs_ai_assistance_2026-12-25_04-00-01_mysql_data.sql.gz` 对比，恢复被 12-25 批量设置人员删除的 71 条 Amazon 店铺 `user_stores`（原始 id/created_at 写回）；恢复后 user_stores 178 行与备份完全一致，原分组人员全部回来，动态分组「亚马逊全账号」汇总 10 人；店铺 group_id 与备份逐条比对 0 差异。

### 店铺分组支持多对多（附加分组 + 分组独立人员）
- 新增表 `store_group_stores`（店铺可同时属于多个分组，stores.group_id 仍为原主分组）与 `store_group_users`（分组自身人员名单）。
- 迁移脚本 `backend/migrations/add_store_group_multi_membership.py`：建表并从 user_stores 回填现有分组人员 45 条，与迁移前派生人员逐组比对 0 差异；user_stores 178 条不变。
- `store_groups.py`：分组列表/树/店铺/驾驶舱选项按「主分组 OR 附加分组」取店铺；分组人员读写改为 `store_group_users`；`PUT /{id}/members` 只更新本分组名单，不再删除/重写 user_stores；`POST /{id}/stores` 对已属其他分组的店铺写入附加关系、对未分组店铺设为主分组；删除分组只清理自身关联。
- 删除分组79「亚马逊全账号」后无残留影响。
- 前端批量添加店铺弹窗提示多分组语义；单测 `test_store_group_virtual_all_amazon.py` 2 passed。

## 2026-12-28 拉取上游最新代码
- `git fetch upstream` 后快进到 `upstream/master` (aa0c3e2)，保留本地全部未提交修改；仅 `backend/services/scheduler_config_service.py` 的 `interval()` 辅助函数冲突，已合并为同时支持 `params` 与 `default_enabled`。
- 前端已重新构建并同步到 `backend/static`。

## 2026-12-29 同步上游 master (344ab99) 并解决冲突
- `git fetch upstream` 后快进合并 `upstream/master`（aa0c3e2 → 344ab99，含 PR #132 feat/admin-robot 等 13 个提交），本地未提交改动全部保留。
- 冲突解决（3 个文件）：
  - `backend/routers/products.py`：保留上游 `extra_data`、站点语言与翻译字段及重新翻译接口，同时保留本地 `highlight`；`update_platform_product` 查询合并 `highlight` 与 `extra_data`，并修正 `extra_data` 索引为 `pp_row[12]`。
  - `frontend/src/api.ts`：同时保留上游 `retranslatePlatformProduct` 与本地 `listPlatformProductsToPlatform`（180s 超时）。
  - `frontend/src/pages/ProductManagement.tsx`：合并双方图标；平台商品表格同时保留「亮点」「语言/翻译」两列；移除合并产生的重复 `highlight` 属性定义。
- 验证：`py_compile` 通过；后端相关回归 91 passed（lingxing_asin_sync 13、lingxing_info_sync 29、overseas_dedupe 13、grade_service 36）；前端 `npm run build` 通过；后端重启后关键路由与 28 个定时任务正常。

