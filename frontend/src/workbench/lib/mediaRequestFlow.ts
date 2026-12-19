/**
 * 媒体任务中心图片业务线编排（V1.1）：读单据参数 → AI 策划 → 逐张提交生图 → 轮询收片 → 回写单据。
 *
 * 纯编排模块（不依赖 React 组件），两个入口共用：
 * - AmazonPlanner 工作台页：hooks 传组件 setter，编排结果同步落到策划面板；
 * - 媒体任务中心页内后台生成：动态 import 本模块，hooks 全部省略，后台跑完整链路。
 *
 * settings 由调用方传入：工作台传 store 当前值；页内后台用 prepareMediaFlowSettings()
 * 从服务端配置构造（管理员拿整份文档、普通用户走 /entry 代理视图），并写回 store ——
 * submitTaskWithInput 解析生图 profile 只认 store.settings，两边必须一致。
 */
import { authorizedFetch } from './aiStudioAuth'
import type { MediaRequestItem } from '../../api'
import { getAmazonPlannerProfile, getHomeApiProfile, normalizeSettings, validateApiProfile } from './apiProfiles'
import { getInputImageLimitForSettings } from './paramCompatibility'
import { callAmazonPlannerApi, type PlannerApiResult } from './listingPlannerApi'
import { startProductImageImport } from './importProductImages'
import { prepareReferenceImagePayload } from './referenceImagePayload'
import {
  DEFAULT_AMAZON_MARKETPLACE_ID,
  resolveMarketplaceIdFromStore,
  type AmazonMarketplaceId,
} from './amazonMarketplaces'
import {
  buildAmazonAPlusPlanPrompt,
  buildAmazonPlanPrompt,
  composeBrandBannerPrompt,
  DEFAULT_LISTING_IMAGE_COUNT,
  getAPlusModuleSpecs,
  isAmazonListingMainSlot,
  normalizeListingImageCount,
  withAPlusGenerationSizes,
  type APlusContentType,
  type AmazonAPlusModuleSpec,
  type AmazonPlannerMode,
  type AmazonStyleDensityMode,
} from './listingPlanner'
import { DEFAULT_AMAZON_PROMPT_DRAFT, type AmazonPromptDraft } from './amazonPrompt'
import { DEFAULT_STYLE_PRESET_ID, ensureStylePresetImageStored, getStylePresetById } from './stylePresets'
import { loadServerConfig } from './serverConfig'
import { loadServerSettings, loadStudioEntry, mergeServerSettingsInto } from './studioSettingsSync'
import type { StudioEntryProfile, StudioEntryResponse } from './studioSettingsApi'
import { ensureIdentityMatchesStore, submitTaskWithInput, useStore } from '../store'
import { putAmazonPlannerSession } from './db'
import { DEFAULT_PARAMS, type AmazonPlannerSession, type ApiProfile, type AppSettings } from '../types'

/** 编排选中的风格参考（无 UI 状态；工作台版会额外落到组件 state） */
export interface MediaFlowStyleReference {
  imageId: string
  dataUrl: string
  label: string
  description: string
  palette: string[]
}

/** UI 落地钩子：工作台页传组件 setter；页内后台全部省略 */
export interface MediaRequestFlowHooks {
  applyListingText?: (text: string) => void
  applyMarketplaceId?: (id: AmazonMarketplaceId) => void
  applyResolution?: (resolution: '2k' | '4k') => void
  applyListingImageCount?: (count: number) => void
  applyPlannerMode?: (mode: AmazonPlannerMode) => void
  /** 单据产品名称同步到策划面板「产品名称」输入框 */
  applyProductName?: (productName: string) => void
  /** 策划结果落到策划面板（工作台=applyPlannerResult；后台省略） */
  applyPlanResult?: (result: PlannerApiResult, sourceLabel: string, baseDraft: AmazonPromptDraft) => void
  toast?: (message: string, type?: 'info' | 'success' | 'error') => void
}

export interface MediaRequestFlowInput {
  requestId: number
  /** 生图/策划 profile 来源；省略时用 store.settings（页内后台模式先调 prepareMediaFlowSettings 写回 store） */
  settings?: AppSettings
  /** 策划上下文（工作台=组件当前值；后台用默认值） */
  draft?: AmazonPromptDraft
  aPlusType?: APlusContentType
  aPlusSpecs?: AmazonAPlusModuleSpec[]
  styleDensityMode?: AmazonStyleDensityMode
  hooks?: MediaRequestFlowHooks
  /** 调用方已先发送 start 回调（如媒体中心点生成时预置「生成中」并防抢占），跳过内部重复 start */
  skipStartCallback?: boolean
}

export interface MediaRequestFlowResult {
  mediaUrls: string[]
  taskIds: string[]
  failedTaskCount: number
}

/** 媒体单据回调：start（生成中）/ complete（已生成 + 成片）/ fail */
export async function postMediaRequestCallback(
  requestId: number,
  event: 'start' | 'complete' | 'fail',
  mediaUrls?: string[],
  assets?: Array<{ task_client_id: string; asset_client_key: string }>,
): Promise<void> {
  const resp = await authorizedFetch(`/api/media-requests/${requestId}/workbench-callback`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({
      event,
      ...(mediaUrls ? { media_urls: mediaUrls } : {}),
      ...(assets?.length ? { assets } : {}),
    }),
  })
  if (!resp.ok) {
    const detail = await resp.json().catch(() => null) as { detail?: string } | null
    throw new Error(detail?.detail || `媒体单据回调失败（HTTP ${resp.status}）`)
  }
}

/** 模块内风格参考加载（组件版 selectStylePreset 的无 UI 状态等价） */
async function loadStyleReference(presetId: string, hooks?: MediaRequestFlowHooks): Promise<MediaFlowStyleReference | null> {
  const preset = getStylePresetById(presetId)
  if (!preset) {
    hooks?.toast?.('预设风格不存在', 'error')
    return null
  }
  try {
    const stored = await ensureStylePresetImageStored(preset.id)
    return {
      imageId: stored.imageId,
      dataUrl: stored.dataUrl,
      label: preset.label,
      description: preset.description,
      palette: preset.palette,
    }
  } catch {
    hooks?.toast?.('风格参考图加载失败', 'error')
    return null
  }
}

/**
 * 页内后台生成的 settings 构造：服务端是配置类字段的唯一真源。
 * - 管理员：/settings 整份文档（含明文 Key）合并进本地；
 * - 普通用户：/entry 代理视图构造 profiles（无 Key，applyServerProfile 自动切服务端代理）；
 * - 都失败：退回本地（旧按用途托管表仍会被 applyServerProfile 识别）。
 * 结果写回 store —— submitTaskWithInput 解析 profile 只认 store.settings。
 */
export async function prepareMediaFlowSettings(): Promise<AppSettings> {
  // 媒体中心页内后台生成不挂载工作台 App，先做账号/租户隔离校验：
  // SPA 内切换账号（如管理员 k → demo）后，store 模块单例里可能仍残留上一账号的
  // API 配置（含服务端下发的明文 Key），不校验会让当前账号借用上一账号的 Key 生成。
  ensureIdentityMatchesStore()
  const local = useStore.getState().settings
  // 页内后台生成不挂载工作台 App，启动阶段的托管状态/入口视图不会自动加载；
  // 这里补齐，保证 applyServerProfile 能把服务端已有配置统一路由到 ERP 代理，
  // 并使用入口里的真实 provider（而不是冷启动时的默认 relay）。
  await loadServerConfig().catch(() => {})
  const [serverDoc, entry] = await Promise.all([
    loadServerSettings(true).catch(() => null),
    loadStudioEntry(true).catch(() => null),
  ])
  if (serverDoc?.settings) {
    useStore.getState().setSettings(mergeServerSettingsInto(local, serverDoc.settings))
    return useStore.getState().settings
  }
  if (entry?.has_server_settings && (entry.profiles?.length ?? 0) > 0) {
    useStore.getState().setSettings(entryToAppSettings(entry))
    return useStore.getState().settings
  }
  return local
}

/** /entry 代理视图 → AppSettings（profiles 无 Key；随后 applyServerProfile 会套上代理地址） */
function entryToAppSettings(entry: StudioEntryResponse): AppSettings {
  const profiles: ApiProfile[] = (entry.profiles || []).map((profile: StudioEntryProfile) => ({
    id: profile.id,
    name: profile.name,
    provider: (profile.provider || 'openai') as ApiProfile['provider'],
    baseUrl: profile.baseUrl || '',
    apiKey: '',
    model: profile.model || '',
    timeout: profile.timeout ?? 120,
    apiMode: (profile.apiMode || 'images') as ApiProfile['apiMode'],
    codexCli: profile.codexCli ?? false,
    apiProxy: false,
    responseFormatB64Json: profile.responseFormatB64Json,
  }))
  return normalizeSettings({
    profiles,
    activeProfileId: entry.activeProfileId || profiles[0]?.id || '',
    amazonPlannerProfileId: entry.amazonPlannerProfileId || profiles[0]?.id || '',
    seedreamEditorProfileId: entry.seedreamEditorProfileId || profiles[0]?.id || '',
    apiSetupMode: entry.apiSetupMode === 'single-connection' ? 'single-connection' : 'standard',
    customProviders: [],
  })
}

/**
 * 后台编排的策划结果写入工作台「策划历史」（与工作台手动策划同源保存，可查看/恢复）。
 * 工作台跳转版由 hooks.applyPlanResult（组件 applyPlannerResult）保存，不走这里。
 */
async function savePlannerSessionForAutoFlow(args: {
  mode: 'listing' | 'aplus'
  result: PlannerApiResult
  nextDraft: AmazonPromptDraft
  marketplaceId: AmazonMarketplaceId
  listingImageCount: number
  listingText: string
  referenceImageIds: string[]
  aPlusType: APlusContentType
  aPlusSpecs: AmazonAPlusModuleSpec[]
  resolution: '2k' | '4k'
  styleDensityMode: AmazonStyleDensityMode
}): Promise<void> {
  const now = Date.now()
  const draft = {
    kind: args.nextDraft.kind,
    productName: args.nextDraft.productName,
    productTitle: args.nextDraft.productTitle,
    category: args.nextDraft.category,
    brand: args.nextDraft.brand,
    color: args.nextDraft.color,
    material: args.nextDraft.material,
    audience: args.nextDraft.audience,
    sellingPoints: args.nextDraft.sellingPoints,
    packageIncludes: args.nextDraft.packageIncludes,
    scene: args.nextDraft.scene,
    forbidden: args.nextDraft.forbidden,
  }
  const title = (draft.productName || draft.productTitle || args.listingText || '')
    .replace(/\s+/g, ' ')
    .trim()
    .slice(0, 60) || '未命名策划'
  const session: AmazonPlannerSession = {
    id: `amazon-planner-${now}-${Math.random().toString(36).slice(2, 8)}`,
    title,
    mode: args.mode,
    marketplaceId: args.marketplaceId,
    aPlusType: args.aPlusType,
    resolution: args.resolution,
    listingImageCount: args.listingImageCount,
    aPlusModuleSpecs: { [args.aPlusType]: args.aPlusSpecs },
    listingText: args.listingText,
    referenceImageIds: args.referenceImageIds,
    draft,
    seriesStyleGuides: {
      listing: args.mode === 'listing' ? args.result.seriesStyleGuide : '',
      aplus: args.mode === 'aplus' ? args.result.seriesStyleGuide : '',
    },
    styleCandidates: [],
    styleImages: [],
    selectedStyleIndex: null,
    selectedStylePresetId: DEFAULT_STYLE_PRESET_ID,
    selectedStyleReferenceImageId: null,
    selectedCustomStyleReferenceId: null,
    selectedCustomStyleReferenceSnapshot: null,
    selectedUploadedStyleReferenceId: null,
    selectedUploadedStyleReferenceSnapshot: null,
    styleDensityMode: args.styleDensityMode,
    imagePlans: args.mode === 'listing'
      ? args.result.plans.map((plan) => ({
          slot: plan.slot,
          label: plan.label || plan.slot,
          ...(plan.kind ? { kind: plan.kind } : {}),
          planMarkdown: plan.planMarkdown || '',
          prompt: plan.prompt || '',
          negativePrompt: plan.negativePrompt || '',
        }))
      : [],
    aPlusPlans: args.mode === 'aplus'
      ? withAPlusGenerationSizes(args.result.aPlusPlans, args.resolution === '4k' ? '4K' : '2K').map((plan) => ({
          slot: plan.slot,
          label: plan.label || plan.slot,
          moduleType: plan.moduleType,
          uploadSize: plan.uploadSize || '',
          generationSize: plan.generationSize || '',
          planMarkdown: plan.planMarkdown || '',
          textTitle: plan.textTitle || '',
          textBody: plan.textBody || '',
          prompt: plan.prompt || '',
          negativePrompt: plan.negativePrompt || '',
        }))
      : [],
    selectedPlanIndex: args.mode === 'listing' && args.result.plans.length ? 0 : null,
    selectedAPlusPlanIndex: args.mode === 'aplus' && args.result.aPlusPlans.length ? 0 : null,
    createdAt: now,
    updatedAt: now,
  }
  await putAmazonPlannerSession(session)
}

/**
 * 媒体单据自动编排（V1.1 P2/P3 编排骨架的共享版）：
 * 拉单据上下文（文案/站点/张数/分辨率/风格/参考图）→ AI 策划 → 逐张提交生图 →
 * 轮询完成后把成片 URL 回写单据「已生成」。服务端关联由 upsert_tasks 从
 * TaskRecord.category.mediaRequestId 核验落库。
 */
export async function runMediaRequestAutoFlow(input: MediaRequestFlowInput): Promise<MediaRequestFlowResult> {
  const { requestId, hooks } = input
  ensureIdentityMatchesStore()
  // submitTaskWithInput 解析生图 profile 只认 store.settings，未显式传入时直接取 store
  const settings = input.settings ?? useStore.getState().settings
  const draft = input.draft ?? DEFAULT_AMAZON_PROMPT_DRAFT
  const aPlusType = input.aPlusType ?? 'standard-large'
  const aPlusSpecs = input.aPlusSpecs ?? getAPlusModuleSpecs(aPlusType)
  const styleDensityMode = input.styleDensityMode ?? 'rich'
  const toast = hooks?.toast

  // 1. 拉取单据上下文并校验
  const detailResp = await authorizedFetch(`/api/media-requests/${requestId}`)
  if (!detailResp.ok) throw new Error(`拉取媒体单据失败（HTTP ${detailResp.status}）`)
  const detailPayload = await detailResp.json() as { data?: MediaRequestItem }
  const row = detailPayload.data
  if (!row) throw new Error('媒体单据数据为空')
  const ibt = (row.image_business_type || '').trim()
  if (!ibt) throw new Error('该单据不是新版图片业务线（Listing/普通A+），无法自动编排')
  if (row.stage !== '待生成') throw new Error(`单据当前状态为「${row.stage}」，只有「待生成」的单据可以自动生成`)
  const opts = row.gen_options || {}
  const isAplus = ibt === 'aplus_standard'
  const brandName = (opts.brand_name || '').trim()
  if (isAplus && !brandName) throw new Error('普通 A+ 单据缺少品牌名，请回媒体任务中心补填后再生成')
  const orderText = (opts.title_bullets || row.prompt || '').trim()
  if (!orderText) throw new Error('单据缺少「标题/五点描述」文案，请回媒体任务中心补填后再生成')
  // 品牌说明（A+ 选填）拼进策划输入，让 AI 一并读取
  const brandNote = isAplus ? (opts.brand_note || '').trim() : ''
  const listingTextFromOrder = brandNote ? `${orderText}\n\n品牌说明：${brandNote}` : orderText
  const nextResolution = (opts.resolution || '').trim().toLowerCase() === '4k' ? '4k' : '2k'
  const nextListingImageCount = normalizeListingImageCount(opts.image_count || DEFAULT_LISTING_IMAGE_COUNT)
  const firstItem = row.platform_items?.[0]
  const finalMarketplaceId = resolveMarketplaceIdFromStore(firstItem?.site, firstItem?.store_name)
    ?? DEFAULT_AMAZON_MARKETPLACE_ID
  const orderProductName = (row.product_name || '').trim() || (draft.productName || '').trim()
  const nextDraft: AmazonPromptDraft = {
    ...draft,
    productName: orderProductName,
    ...(brandName ? { brand: brandName } : {}),
  }

  // 2. 状态落到工作台 UI（用户可看见自动填入的文案/站点/参数；后台模式无 UI 跳过）
  hooks?.applyListingText?.(listingTextFromOrder)
  hooks?.applyMarketplaceId?.(finalMarketplaceId)
  hooks?.applyResolution?.(nextResolution)
  hooks?.applyListingImageCount?.(nextListingImageCount)
  if (isAplus) hooks?.applyPlannerMode?.('aplus')
  if (orderProductName) hooks?.applyProductName?.(orderProductName)

  // 3. 通知后端开始生成（gen_status=生成中；媒体中心显示进行中并防止他人抢占）
  //    调用方已发过 start 时跳过，避免同一次生成重复记「工作台开始生成」日志
  if (!input.skipStartCallback) {
    await postMediaRequestCallback(requestId, 'start')
  }

  // 4. 导入单据参考图（运营提报时上传的产品参考图；导入完成前不提交策划）。
  //    先清空工作台残留输入图：上次编排/手动生成留下的其他产品参考图若不清掉，
  //    会连同本次单据参考图一起提交给生图任务（串图）。
  useStore.getState().clearInputImages()
  const refImageUrls = (row.ref_images || []).filter(Boolean)
  if (refImageUrls.length) {
    toast?.(`正在导入单据参考图（${refImageUrls.length} 张）…`, 'info')
    const importing = startProductImageImport(refImageUrls, {
      limit: getInputImageLimitForSettings(settings),
      addInputImage: useStore.getState().addInputImage,
      getInputImages: () => useStore.getState().inputImages,
      replaceInputImage: useStore.getState().replaceInputImage,
    })
    if (importing) {
      const importResult = await importing.done
      if (importResult.failed.length) {
        toast?.(`${importResult.failed.length} 张参考图导入失败，已跳过`, 'info')
      }
    }
  }

  // 5. AI 策划：显式传参调用策划 API（与手动「AI 策划」同一底层），结果落到策划面板
  const plannerProfile = getAmazonPlannerProfile(settings)
  if (!plannerProfile) {
    throw new Error('未选择支持 Chat Completions 或 Responses API 的 AI 策划配置，请先在工作台设置 -> API 中配置')
  }
  const plannerValidationError = validateApiProfile(plannerProfile)
  if (plannerValidationError) throw new Error(`AI 策划配置不可用：${plannerValidationError}`)

  const usableImages = useStore.getState().inputImages.filter(
    (image) => image.dataUrl && image.status !== 'pending' && image.status !== 'error',
  )
  const flowController = new AbortController()
  const referencePayload = await prepareReferenceImagePayload(
    usableImages.map((image) => image.dataUrl),
    { signal: flowController.signal },
  )
  // Listing 数量 <7 张：只生成附图（PT 图，不含 MAIN）——策划时多要 1 张以补足 PT 数量，
  // 产出后剔除 MAIN 计划（提交生图与策划历史都只用剔除后的计划）；>=7 张走完整 MAIN + PT 逻辑
  const listingPtOnly = !isAplus && nextListingImageCount < 7
  const plannerListingCount = listingPtOnly ? nextListingImageCount + 1 : nextListingImageCount
  const planResult = await callAmazonPlannerApi({
    listingText: listingTextFromOrder,
    baseDraft: nextDraft,
    profile: plannerProfile,
    referenceImageDataUrls: referencePayload.dataUrls,
    mode: isAplus ? 'aplus' : 'listing',
    marketplaceId: finalMarketplaceId,
    listingImageCount: plannerListingCount,
    aPlusType,
    aPlusModuleSpecs: aPlusSpecs,
    aPlusGenerationTier: nextResolution === '4k' ? '4K' : '2K',
    signal: flowController.signal,
  })
  const effectivePlanResult: PlannerApiResult = listingPtOnly
    ? {
        ...planResult,
        plans: planResult.plans
          .filter((plan) => !isAmazonListingMainSlot(plan.slot))
          .slice(0, nextListingImageCount),
      }
    : planResult
  const resolvedProductName = nextDraft.productName.trim()
    || planResult.parsed.title
    || nextDraft.productTitle.trim()
  const finalDraft: AmazonPromptDraft = {
    ...nextDraft,
    productName: resolvedProductName,
    productTitle: nextDraft.productTitle.trim() || planResult.parsed.title || '',
  }
  if (resolvedProductName && resolvedProductName !== nextDraft.productName) {
    hooks?.applyProductName?.(resolvedProductName)
  }
  hooks?.applyPlanResult?.(effectivePlanResult, isAplus ? 'A+ 自动策划' : '自动策划', finalDraft)
  // 策划历史：工作台版由 applyPlanResult 保存（含完整 UI 状态）；页面内后台编排
  // 没有组件回调，这里补写策划历史，工作台「策划历史」可查看/恢复这次自动策划
  if (!hooks?.applyPlanResult) {
    try {
      await savePlannerSessionForAutoFlow({
        mode: isAplus ? 'aplus' : 'listing',
        result: effectivePlanResult,
        nextDraft: finalDraft,
        marketplaceId: finalMarketplaceId,
        listingImageCount: nextListingImageCount,
        listingText: listingTextFromOrder,
        referenceImageIds: usableImages.map((image) => image.id),
        aPlusType,
        aPlusSpecs,
        resolution: nextResolution,
        styleDensityMode,
      })
    } catch {
      /* 策划历史保存失败不阻断编排 */
    }
  }

  // 6. 逐张构造提示词并提交生图（不经过首页输入状态，直接走 submitTaskWithInput）
  //    风格参考：单据参数带有效风格预设 id 时用它，否则用默认预设；
  //    MAIN 主图与品牌横幅不挂风格参考（与手动提交流程一致）。
  const stylePresetId = opts.style && getStylePresetById(opts.style) ? opts.style : DEFAULT_STYLE_PRESET_ID
  const styleReference = await loadStyleReference(stylePresetId, hooks)
  const selectedVisualStyle = styleReference
    ? { label: styleReference.label, description: styleReference.description, palette: styleReference.palette }
    : null
  const imageLimit = getInputImageLimitForSettings(settings)
  // 参考图上限：产品图优先，风格参考放不下就降级（宁缺风格不断流程）
  const allowStyleImage = Boolean(styleReference) && usableImages.length + 1 <= imageLimit
  if (styleReference && !allowStyleImage) {
    toast?.(`参考图已达上限（${imageLimit} 张），本次生成不带隐藏风格参考`, 'info')
  }
  const inputImagesForTask = allowStyleImage && styleReference
    ? [...usableImages, { id: styleReference.imageId, dataUrl: styleReference.dataUrl }]
    : usableImages
  const listingSize = nextResolution === '4k' ? '4096x4096' : '2048x2048'
  const generationParams = (size: string) => ({
    size,
    quality: DEFAULT_PARAMS.quality,
    output_format: DEFAULT_PARAMS.output_format,
    output_compression: DEFAULT_PARAMS.output_compression,
    moderation: DEFAULT_PARAMS.moderation,
    n: 1,
  })
  const submissions: Array<Parameters<typeof submitTaskWithInput>[0]> = []
  if (!isAplus) {
    for (const plan of effectivePlanResult.plans) {
      const isMain = isAmazonListingMainSlot(plan.slot)
      const attached = !isMain && allowStyleImage
      submissions.push({
        apiProfileId: getHomeApiProfile(settings).id,
        prompt: buildAmazonPlanPrompt({
          ...plan,
          seriesStyleGuide: isMain ? null : planResult.seriesStyleGuide,
          styleReferenceAttached: attached,
          styleDensityMode,
          marketplaceId: finalMarketplaceId,
          selectedVisualStyle: attached && selectedVisualStyle ? selectedVisualStyle : null,
        }),
        inputImages: inputImagesForTask,
        params: generationParams(listingSize),
        category: {
          productName: finalDraft.productName || finalDraft.productTitle || planResult.parsed.title || '',
          productTitle: finalDraft.productTitle || planResult.parsed.title || '',
          workflow: 'amazon-listing',
          amazonSlot: plan.slot,
          marketplaceId: finalMarketplaceId,
          ...(attached && styleReference ? { styleReferenceImageId: styleReference.imageId } : {}),
          mediaRequestId: requestId,
        },
      })
    }
  } else {
    const aPlusPlansSized = withAPlusGenerationSizes(planResult.aPlusPlans, nextResolution === '4k' ? '4K' : '2K')
    for (const plan of aPlusPlansSized) {
      const isBrandBanner = plan.moduleType === 'brand-banner'
      const attached = !isBrandBanner && allowStyleImage
      const basePrompt = buildAmazonAPlusPlanPrompt({
        ...plan,
        seriesStyleGuide: planResult.seriesStyleGuide,
        styleReferenceAttached: attached,
        styleDensityMode,
        marketplaceId: finalMarketplaceId,
        selectedVisualStyle: attached && selectedVisualStyle ? selectedVisualStyle : null,
      })
      submissions.push({
        apiProfileId: getHomeApiProfile(settings).id,
        prompt: isBrandBanner
          ? composeBrandBannerPrompt(basePrompt, brandName, plan.brandBannerTheme ?? 'none', plan.brandBannerSkeleton ?? '')
          : basePrompt,
        inputImages: inputImagesForTask,
        params: generationParams(plan.generationSize),
        category: {
          productName: finalDraft.productName || finalDraft.productTitle || planResult.parsed.title || '',
          productTitle: finalDraft.productTitle || planResult.parsed.title || '',
          workflow: 'amazon-aplus',
          amazonSlot: plan.slot,
          aPlusType,
          marketplaceId: finalMarketplaceId,
          ...(attached && styleReference ? { styleReferenceImageId: styleReference.imageId } : {}),
          mediaRequestId: requestId,
        },
      })
    }
  }
  if (!submissions.length) throw new Error('AI 策划没有产出任何可生成的图片方案')

  const taskIds: string[] = []
  for (const submission of submissions) {
    const taskId = await submitTaskWithInput(submission)
    if (!taskId) {
      if (!taskIds.length) throw new Error('生图任务提交失败，请检查图片生成 API 配置')
      break
    }
    taskIds.push(taskId)
  }

  // 7. 轮询任务至终态（store 任务列表由 executeTask 更新）
  const POLL_INTERVAL_MS = 3000
  const POLL_TIMEOUT_MS = 20 * 60 * 1000
  const deadline = Date.now() + POLL_TIMEOUT_MS
  while (Date.now() < deadline) {
    const tasks = useStore.getState().tasks
    const stillRunning = taskIds.some((id) => tasks.find((task) => task.id === id)?.status === 'running')
    if (!stillRunning) break
    await new Promise((resolve) => setTimeout(resolve, POLL_INTERVAL_MS))
  }

  // 8. 收集成片：任务 done 时输出图已上传 TOS，但任务记录落服务端是异步的，
  //    稍等后逐任务拉 /tasks/{id}/assets 取 output 公网地址（无地址时重试一次）。
  await new Promise((resolve) => setTimeout(resolve, 2000))
  const mediaUrls: string[] = []
  const collectedAssets: Array<{ task_client_id: string; asset_client_key: string }> = []
  let failedTaskCount = 0
  for (const taskId of taskIds) {
    const record = useStore.getState().tasks.find((task) => task.id === taskId)
    if (record?.status !== 'done') {
      failedTaskCount += 1
      continue
    }
    let outputs: Array<{ url: string; client_key: string }> = []
    for (let attempt = 0; attempt < 2; attempt += 1) {
      try {
        const assetsResp = await authorizedFetch(`/api/ai-studio/tasks/${encodeURIComponent(taskId)}/assets`)
        if (assetsResp.ok) {
          const assetsPayload = await assetsResp.json() as { by_role?: { output?: Array<{ url?: string; client_key?: string }> } }
          outputs = (assetsPayload.by_role?.output || [])
            .map((asset) => ({ url: asset?.url || '', client_key: asset?.client_key || '' }))
            .filter((asset) => asset.url || asset.client_key)
        }
      } catch {
        /* 网络抖动：走下面的重试 */
      }
      if (outputs.length) break
      if (attempt === 0) await new Promise((resolve) => setTimeout(resolve, 1500))
    }
    mediaUrls.push(...outputs.filter((item) => item.url).map((item) => item.url))
    collectedAssets.push(...outputs
      .filter((item) => item.client_key)
      .map((item) => ({ task_client_id: taskId, asset_client_key: item.client_key })))
  }

  if (!mediaUrls.length) {
    throw new Error(failedTaskCount
      ? `${failedTaskCount} 张生图任务全部失败，请检查图片生成 API 配置后重试`
      : '生图任务完成但未收集到成片地址')
  }

  await postMediaRequestCallback(requestId, 'complete', mediaUrls, collectedAssets)
  const failedNote = failedTaskCount ? `（另有 ${failedTaskCount} 张任务失败未计入）` : ''
  toast?.(`已生成 ${mediaUrls.length} 张图片并回写媒体单据「已生成」${failedNote}`, 'success')
  return { mediaUrls, taskIds, failedTaskCount }
}
