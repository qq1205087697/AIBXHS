import { useCallback, useEffect, useMemo, useRef, useState, type ChangeEvent, type MouseEvent as ReactMouseEvent } from 'react'
import { addImageFromFile, createCompressedInputImageFromFile, ensureImageCached, submitTask, submitTaskWithInput, useStore } from '../store'
import { getAmazonPlannerProfile, getHomeApiProfile, isAliyunQwenImageProfile, isOfficialDeepSeekPlannerProfile, validateApiProfile } from '../lib/apiProfiles'
import { getInputImageLimitForSettings } from '../lib/paramCompatibility'
import {
  DEFAULT_AMAZON_PROMPT_DRAFT,
  type AmazonPromptDraft,
} from '../lib/amazonPrompt'
import {
  A_PLUS_CONTENT_TYPES,
  BRAND_BANNER_THEME_LABELS,
  buildAmazonAPlusPlanPrompt,
  buildAmazonPlanPrompt,
  composeBrandBannerPrompt,
  DEFAULT_LISTING_IMAGE_COUNT,
  formatAmazonListingSlotRange,
  formatAPlusModuleText,
  areAPlusModuleSpecsEquivalent,
  insertAPlusModuleSpecAfter,
  LISTING_IMAGE_COUNT_OPTIONS,
  MAX_A_PLUS_MODULE_COUNT,
  MIN_A_PLUS_MODULE_COUNT,
  getAPlusContentTypeLabel,
  getAPlusModuleDisplayName,
  getAPlusModuleEnglishName,
  getAPlusModuleGenerationSize,
  getAPlusModuleSpecs,
  getAPlusModuleUploadSize,
  isAmazonListingMainSlot,
  isAPlusTextModule,
  normalizeAPlusModuleSpecs,
  normalizeListingImageCount,
  removeAPlusModuleSpecAt,
  withAPlusGenerationSizes,
  type APlusContentType,
  type AmazonAPlusModuleSpec,
  type AmazonAPlusPlan,
  type AmazonImagePlan,
  type AmazonPlannerMode,
  type AmazonStyleDensityMode,
} from '../lib/listingPlanner'
import { callAmazonPlannerApi, type PlannerApiResult } from '../lib/listingPlannerApi'
import { deleteAmazonPlannerSession, fetchPlannerSessionsPage, getAmazonPlannerSession, putAmazonPlannerSession, type PlannerSessionSummary } from '../lib/db'
import { startProductImageImport } from '../lib/importProductImages'
import ProductLibraryPicker, { type PickedProductInfo } from './ProductLibraryPicker'
import InputImageThumbState from './InputImageThumbState'
import ReferenceThumbImage from './ReferenceThumbImage'
import {
  AMAZON_MARKETPLACES,
  DEFAULT_AMAZON_MARKETPLACE_ID,
  getAmazonMarketplace,
  getAmazonMarketplaceLabel,
  normalizeAmazonMarketplaceId,
  resolveMarketplaceIdFromStore,
  type AmazonMarketplaceId,
} from '../lib/amazonMarketplaces'
import { prepareReferenceImagePayload, type PlannerReferenceImagePayload } from '../lib/referenceImagePayload'
import {
  DEFAULT_STYLE_PRESET_ID,
  STYLE_PRESETS,
  ensureStylePresetImageStored,
  getStylePresetAssetUrl,
  getStylePresetById,
  type StylePreset,
} from '../lib/stylePresets'
import {
  createStyleReferenceEditStateFromPreset,
  ensureCustomStyleReferenceImageStored,
  getCustomStyleReferenceDescription,
  getCustomStyleReferenceVisualMeta,
  renderStyleReferenceDataUrl,
  sanitizeStyleReferenceEditState,
} from '../lib/styleReferences'
import { DEFAULT_PARAMS } from '../types'
import type { AmazonPlannerSession, AmazonUploadedStyleReference, CustomStyleReference, StyleReferenceEditState } from '../types'
import StyleReferenceEditorModal from './StyleReferenceEditorModal'
import StylePaletteLegend from './StylePaletteLegend'
import { ChevronLeftIcon, ChevronRightIcon, CloseIcon, CopyIcon, EditIcon, EyeIcon, HistoryIcon, PhotoIcon, PlusIcon, RefreshIcon, TrashIcon } from './icons'
import { useStudioAdmin } from '../lib/studioUser'
import { authorizedFetch } from '../lib/aiStudioAuth'
import { toFixedLocal } from '../lib/fixedViewport'
import type { MediaRequestItem } from '../../api'

const FIELD_CLASS = 'ios-field w-full px-3 py-2 text-sm text-gray-800 placeholder:text-gray-400 dark:text-gray-100 dark:placeholder:text-gray-500'
const LABEL_CLASS = 'mb-1.5 block text-[11px] font-semibold uppercase tracking-[0.07em] text-gray-500 dark:text-gray-400'
const PLAN_LIST_CLASS = 'grid max-h-[420px] gap-2 overflow-y-auto overscroll-contain pr-1 custom-scrollbar sm:max-h-[480px]'
const GUIDE_HINT_CLASS = 'mb-3 rounded-[var(--ios-radius-md)] bg-[hsl(var(--ios-blue-tint))] px-3 py-2 text-xs font-medium leading-relaxed text-[hsl(var(--primary))]'
const DEEPSEEK_PLANNER_NOTICE = '当前 AI 策划配置为 DeepSeek 官方接口。DeepSeek 策划阶段不会读取参考图，系统会仅用 Listing 文本和你填写的商品信息生成策划；参考图仍会在正式生图时随生图请求发送。请把产品颜色、形状、结构、配件、Logo、套装数量等关键特征写进 Listing 或商品信息中。'
const STYLE_PREVIEW_WIDTH = 420
const STYLE_PREVIEW_HEIGHT = 500
const STYLE_PREVIEW_OFFSET = 16
const STYLE_DENSITY_OPTIONS: Array<{ value: AmazonStyleDensityMode; label: string }> = [
  { value: 'rich', label: '信息丰富' },
  { value: 'minimal', label: '简约' },
]
type ComplianceStatus = 'ready' | 'warning' | 'missing'
type WorkflowStepStatus = 'done' | 'current' | 'todo'
type PlannerGuideTarget = 'planner-api' | 'planner-input' | 'planner-action' | 'style' | 'style-choice' | 'plan-list' | 'action-bar'
type PlannerGuideState = {
  target: PlannerGuideTarget
  message: string
}
type GuidePanelTone = 'white' | 'muted'
type PlannerActionProgress = 'filled' | 'submitted'
type PlannerActionProgressMap = Record<string, PlannerActionProgress>
type MobileActionDock = 'left' | 'right' | null
type APlusModuleSpecsByType = Partial<Record<APlusContentType, AmazonAPlusModuleSpec[]>>

/** 策划历史每页条数（卡片较大，一页 6 个约一屏半） */
const PLANNER_PAGE_SIZE = 6
type SelectedStyleReference = {
  source: 'preset' | 'custom' | 'uploaded'
  presetId: string | null
  customStyleReferenceId: string | null
  uploadedStyleReferenceId: string | null
  imageId: string
  dataUrl: string
  label: string
  description: string
  palette: string[]
}
type StylePreviewState = {
  dataUrl: string
  label: string
  description: string
  left: number
  top: number
}

function createPlannerSessionId() {
  return `amazon-planner-${Date.now()}-${Math.random().toString(36).slice(2, 8)}`
}

function createCustomStyleReferenceId() {
  return `custom-style-${Date.now()}-${Math.random().toString(36).slice(2, 8)}`
}

function createUploadedStyleReferenceId() {
  return `uploaded-style-${Date.now()}-${Math.random().toString(36).slice(2, 8)}`
}

function getNextUploadedStyleReferenceTitle(references: AmazonUploadedStyleReference[]) {
  const usedTitles = new Set(references.map((reference) => reference.title.trim()))
  const baseTitle = '我的模板图'
  let index = references.length === 0 ? 0 : references.length
  let candidate = index === 0 ? baseTitle : `${baseTitle}${index}`
  while (usedTitles.has(candidate)) {
    index += 1
    candidate = `${baseTitle}${index}`
  }
  return candidate
}

function getUploadedStyleReferenceVisualMeta(reference: AmazonUploadedStyleReference) {
  return {
    label: reference.title,
    description: '参考上传图片的配色、光影、对比度、材质和整体视觉质感，不复制原图文字、布局、产品或场景。',
    palette: [] as string[],
  }
}

function normalizeHistoryTitle(value: string) {
  const chars = Array.from(value.replace(/\s+/g, ' ').trim())
  if (chars.length <= 40) return chars.join('')
  return `${chars.slice(0, 37).join('')}...`
}

function getPlannerSessionTitle(draft: AmazonPromptDraft, listingText: string) {
  return normalizeHistoryTitle(draft.productTitle) || normalizeHistoryTitle(listingText) || '未命名策划'
}

function getSessionListingImageCount(session: AmazonPlannerSession) {
  if (session.listingImageCount != null) return normalizeListingImageCount(session.listingImageCount)
  return normalizeListingImageCount(session.imagePlans.length || DEFAULT_LISTING_IMAGE_COUNT)
}

function getSessionMarketplaceId(session: { marketplaceId?: string | null }): AmazonMarketplaceId {
  return normalizeAmazonMarketplaceId(session.marketplaceId)
}

function getSessionAPlusModuleSpecsByType(session: AmazonPlannerSession): APlusModuleSpecsByType {
  const sessionSpecs = session.aPlusModuleSpecs ?? {}
  return A_PLUS_CONTENT_TYPES.reduce<APlusModuleSpecsByType>((result, type) => {
    const specs = sessionSpecs[type]
    if (Array.isArray(specs) && specs.length) {
      const normalizedSpecs = normalizeAPlusModuleSpecs(type, specs as Array<Partial<AmazonAPlusModuleSpec>>)
      if (!areAPlusModuleSpecsEquivalent(normalizedSpecs, getAPlusModuleSpecs(type))) {
        result[type] = normalizedSpecs
      }
    }
    return result
  }, {})
}

function getAPlusModuleSpecsForSession(
  specsByType: APlusModuleSpecsByType,
): AmazonPlannerSession['aPlusModuleSpecs'] {
  const entries = A_PLUS_CONTENT_TYPES
    .map((type) => {
      const specs = specsByType[type]
      if (!specs?.length || areAPlusModuleSpecsEquivalent(specs, getAPlusModuleSpecs(type))) return null
      return [type, specs] as const
    })
    .filter((entry): entry is readonly [APlusContentType, AmazonAPlusModuleSpec[]] => Boolean(entry))

  return entries.length ? Object.fromEntries(entries) : undefined
}

function formatPlannerSessionTime(value: number) {
  if (!Number.isFinite(value)) return ''
  return new Date(value).toLocaleString('zh-CN', {
    month: '2-digit',
    day: '2-digit',
    hour: '2-digit',
    minute: '2-digit',
  })
}

function toSessionDraft(draft: AmazonPromptDraft): AmazonPlannerSession['draft'] {
  return {
    kind: draft.kind,
    productTitle: draft.productTitle,
    category: draft.category,
    brand: draft.brand,
    color: draft.color,
    material: draft.material,
    audience: draft.audience,
    sellingPoints: draft.sellingPoints,
    packageIncludes: draft.packageIncludes,
    scene: draft.scene,
    forbidden: draft.forbidden,
  }
}

function fromSessionDraft(draft: AmazonPlannerSession['draft']): AmazonPromptDraft {
  return {
    ...DEFAULT_AMAZON_PROMPT_DRAFT,
    ...draft,
    kind: (draft.kind as AmazonPromptDraft['kind']) || DEFAULT_AMAZON_PROMPT_DRAFT.kind,
  }
}

function getActionStepClass(status: WorkflowStepStatus) {
  if (status === 'done') return 'bg-emerald-50 text-emerald-800 dark:bg-emerald-400/10 dark:text-emerald-200'
  if (status === 'current') return 'bg-[hsl(var(--ios-blue-tint))] text-[hsl(var(--primary))] ring-2 ring-[hsl(var(--primary)/0.16)]'
  return 'bg-[hsl(var(--muted))] text-gray-500 dark:text-gray-400'
}

/**
 * 新手引导的高亮。
 *
 * 原来整块面板会套 `ring-2` + 淡底，加上输入框自己那圈 ring，视觉上是**双层大框**
 * （换成主题色后尤其明显）。现在面板不加任何装饰，只在真正要操作的控件上加一圈细描边。
 */
function getGuidePanelClass(isActive: boolean, tone: GuidePanelTone = 'white') {
  // 引导态：整块面板铺一层主色浅底（内部的提示条同色叠加，形成层次）
  if (isActive) return 'bg-[hsl(var(--ios-blue-tint))]'
  if (tone === 'muted') return 'bg-[hsl(var(--muted)/0.72)]'
  return 'bg-[hsl(var(--surface)/0.94)]'
}

function getGuideFocusClass(isActive: boolean) {
  return isActive ? 'ring-1 ring-[hsl(var(--primary)/0.22)]' : ''
}

function getPlannerActionKey(mode: AmazonPlannerMode, planIndex: number | null, slot: string | undefined | null) {
  if (planIndex == null || !slot) return ''
  return `${mode}:${planIndex}:${slot}`
}

function getPlannerFailureDetail(err: unknown): string {
  const rawMessage = err instanceof Error ? err.message : String(err)
  const message = rawMessage.trim() || '未知错误'
  const lower = message.toLowerCase()
  const hints: string[] = []

  if (/401|invalid api key|incorrect api key|unauthorized|forbidden|权限|认证|鉴权/.test(lower)) {
    hints.push('请检查 AI 策划配置里的 API Key 是否正确，并确认该 Key 有所选聊天/策划接口权限。')
  }
  if (/404|not found|responses|endpoint|route|路径|不存在/.test(lower)) {
    hints.push('请确认 AI 策划配置的 API URL 支持当前接口：DeepSeek 请使用 Chat Completions（/chat/completions），不要使用只开放 /v1/images 的图片中转。')
  }
  if (/model|does not exist|unsupported|not supported|模型/.test(lower)) {
    hints.push('请确认 AI 策划配置使用的是文本/多模态模型，而不是 gpt-image-2。')
  }
  if (/json_schema|schema|structured|text\.format|response_format|strict/.test(lower)) {
    hints.push('该接口可能不支持当前 JSON 输出参数；Chat Completions 需要支持 response_format=json_object。')
  }
  if (/failed to fetch|network|cors|load failed|连接|网络|跨域/.test(lower)) {
    hints.push('浏览器未能连接到策划接口；请检查网络、跨域设置，或确认部署端 API 代理配置。')
  }

  return [message, ...hints].join('\n\n')
}

function updateDraft<K extends keyof AmazonPromptDraft>(
  draft: AmazonPromptDraft,
  key: K,
  value: AmazonPromptDraft[K],
) {
  return { ...draft, [key]: value }
}

function isAbortError(err: unknown): boolean {
  return (typeof DOMException !== 'undefined' && err instanceof DOMException && err.name === 'AbortError') ||
    (err instanceof Error && err.name === 'AbortError')
}

function getStylePreviewPosition(clientX: number, clientY: number) {
  if (typeof window === 'undefined') {
    return { left: clientX + STYLE_PREVIEW_OFFSET, top: clientY + STYLE_PREVIEW_OFFSET }
  }
  // 预览层是 fixed：嵌入 ERP 后包含块是 #wb-root 而非视口，坐标与边界都要换算
  const local = toFixedLocal(clientX, clientY)
  const x = local.x
  const y = local.y
  const viewportPadding = 12
  const rightLeft = x + STYLE_PREVIEW_OFFSET
  const left = rightLeft + STYLE_PREVIEW_WIDTH <= local.viewport.width - viewportPadding
    ? rightLeft
    : Math.max(viewportPadding, x - STYLE_PREVIEW_WIDTH - STYLE_PREVIEW_OFFSET)
  const maxTop = Math.max(viewportPadding, local.viewport.height - STYLE_PREVIEW_HEIGHT - viewportPadding)
  const top = Math.min(Math.max(viewportPadding, y - 160), maxTop)
  return { left, top }
}

function getPlanSummary(planMarkdown: string) {
  const lines = planMarkdown
    .split(/\r?\n/)
    .map((line) => line.replace(/^#+\s*/, '').replace(/^\s*[-*]\s*/, '').trim())
    .filter(Boolean)
  return lines[0] ?? ''
}

function getAmazonAPlusComplianceChecks(
  draft: AmazonPromptDraft,
  plan: AmazonAPlusPlan | null,
  aPlusType: APlusContentType,
  marketplaceId: AmazonMarketplaceId,
  referenceImageCount: number,
  hasStyleReference: boolean,
): Array<{ label: string; status: ComplianceStatus; detail: string }> {
  return [
    {
      label: '目标站点',
      status: 'ready',
      detail: getAmazonMarketplaceLabel(marketplaceId),
    },
    {
      label: '商品名称',
      status: draft.productTitle.trim() ? 'ready' : 'missing',
      detail: draft.productTitle.trim() ? '已填写' : '需要填写准确商品名',
    },
    {
      label: 'A+ 类型',
      status: 'ready',
      detail: `${getAPlusContentTypeLabel(aPlusType)} A+ 编排`,
    },
    {
      label: 'A+ 尺寸',
      status: plan ? 'ready' : 'warning',
      detail: plan ? `${plan.generationSize} 生成，上传建议 ${plan.uploadSize}` : '请选择一个 A+ 模块',
    },
    {
      label: '参考图',
      status: referenceImageCount > 0 ? 'ready' : 'warning',
      detail: referenceImageCount > 0 ? `${referenceImageCount} 张参考图` : '建议上传产品实拍参考图',
    },
    {
      label: '风格参考',
      status: hasStyleReference ? 'ready' : 'warning',
      detail: hasStyleReference ? '已选择隐藏风格参考' : '正式生成前请选择风格参考',
    },
  ]
}

function getAmazonListingPlannerChecks(
  draft: AmazonPromptDraft,
  size: string,
  marketplaceId: AmazonMarketplaceId,
  referenceImageCount: number,
  hasStyleReference: boolean,
  styleReferenceRequired: boolean,
): Array<{ label: string; status: ComplianceStatus; detail: string }> {
  return [
    {
      label: '目标站点',
      status: 'ready',
      detail: getAmazonMarketplaceLabel(marketplaceId),
    },
    {
      label: '商品名称',
      status: draft.productTitle.trim() ? 'ready' : 'missing',
      detail: draft.productTitle.trim() ? '已填写' : '等待 AI 从 Listing 解析',
    },
    {
      label: '图片规格',
      status: /^(2048|4096)x(2048|4096)$/.test(size) ? 'ready' : 'warning',
      detail: /4096x4096/.test(size) ? '4K 方图' : /2048x2048/.test(size) ? '2K 方图' : size || '未选择 2K/4K',
    },
    {
      label: '参考图',
      status: referenceImageCount > 0 ? 'ready' : 'warning',
      detail: referenceImageCount > 0 ? `${referenceImageCount} 张产品参考图` : '建议上传产品实拍参考图',
    },
    {
      label: '风格参考',
      status: !styleReferenceRequired || hasStyleReference ? 'ready' : 'warning',
      detail: !styleReferenceRequired
        ? 'MAIN 主图不使用隐藏风格参考'
        : hasStyleReference ? '已选择隐藏风格参考' : '正式生成前请选择风格参考',
    },
  ]
}

export default function AmazonPlanner() {
  const prompt = useStore((s) => s.prompt)
  const inputImages = useStore((s) => s.inputImages)
  const settings = useStore((s) => s.settings)
  const homeProfile = getHomeApiProfile(settings)
  const isAliyunQwenProvider = isAliyunQwenImageProfile(homeProfile)
  const inputImageLimit = getInputImageLimitForSettings(settings)
  const setSettings = useStore((s) => s.setSettings)
  const setPrompt = useStore((s) => s.setPrompt)
  const setParams = useStore((s) => s.setParams)
  const setPendingTaskCategory = useStore((s) => s.setPendingTaskCategory)
  const isAdmin = useStudioAdmin()
  const removeInputImage = useStore((s) => s.removeInputImage)
  const clearInputImages = useStore((s) => s.clearInputImages)
  const addInputImage = useStore((s) => s.addInputImage)
  const replaceInputImage = useStore((s) => s.replaceInputImage)
  const setInputImages = useStore((s) => s.setInputImages)
  const setLightboxImageId = useStore((s) => s.setLightboxImageId)
  const showToast = useStore((s) => s.showToast)
  const fileInputRef = useRef<HTMLInputElement>(null)
  const cameraInputRef = useRef<HTMLInputElement>(null)
  const brandInputRef = useRef<HTMLInputElement>(null)
  const plannerAbortControllerRef = useRef<AbortController | null>(null)
  const stylePresetAbortControllerRef = useRef<AbortController | null>(null)
  // 媒体单据自动编排只跑一次（防 React 18 StrictMode 双挂载 / 依赖变化重复触发）
  const mediaRequestAutoFlowStartedRef = useRef(false)
  const [draft, setDraft] = useState<AmazonPromptDraft>(DEFAULT_AMAZON_PROMPT_DRAFT)
  const [resolution, setResolution] = useState<'2k' | '4k'>('2k')
  const [listingImageCount, setListingImageCount] = useState(DEFAULT_LISTING_IMAGE_COUNT)
  const [plannerMode, setPlannerMode] = useState<AmazonPlannerMode>('listing')
  const [marketplaceId, setMarketplaceId] = useState<AmazonMarketplaceId>(DEFAULT_AMAZON_MARKETPLACE_ID)
  const [aPlusType, setAPlusType] = useState<APlusContentType>('standard-large')
  const [aPlusModuleSpecsByType, setAPlusModuleSpecsByType] = useState<APlusModuleSpecsByType>({})
  const [listingText, setListingText] = useState('')
  const [imagePlans, setImagePlans] = useState<AmazonImagePlan[]>([])
  const [aPlusPlans, setAPlusPlans] = useState<AmazonAPlusPlan[]>([])
  const [seriesStyleGuides, setSeriesStyleGuides] = useState<{ listing: string; aplus: string }>({
    listing: '',
    aplus: '',
  })
  const [selectedStylePresetId, setSelectedStylePresetId] = useState<string | null>(DEFAULT_STYLE_PRESET_ID)
  // 视觉风格选择区默认折叠成一小条（约 1/4 高度），点「展开」才铺开全套模板
  const [stylePanelExpanded, setStylePanelExpanded] = useState(false)
  const [selectedStyleReference, setSelectedStyleReference] = useState<SelectedStyleReference | null>(null)
  const [styleDensityMode, setStyleDensityMode] = useState<AmazonStyleDensityMode>('rich')
  const [stylePreview, setStylePreview] = useState<StylePreviewState | null>(null)
  const [isLoadingStylePreset, setIsLoadingStylePreset] = useState(false)
  const [styleError, setStyleError] = useState('')
  const [customStyleImageDataUrls, setCustomStyleImageDataUrls] = useState<Record<string, string>>({})
  const [uploadedStyleImageDataUrls, setUploadedStyleImageDataUrls] = useState<Record<string, string>>({})
  const [isUploadingStyleReference, setIsUploadingStyleReference] = useState(false)
  const [renamingUploadedStyleReferenceId, setRenamingUploadedStyleReferenceId] = useState<string | null>(null)
  const [uploadedStyleTitleDraft, setUploadedStyleTitleDraft] = useState('')
  const [styleEditor, setStyleEditor] = useState<{
    mode: 'preset' | 'custom'
    title: string
    basePresetId: string | null
    customStyleId: string | null
    initialState: StyleReferenceEditState
  } | null>(null)
  const [isSavingStyleEditor, setIsSavingStyleEditor] = useState(false)
  const [selectedPlanIndex, setSelectedPlanIndex] = useState<number | null>(null)
  const [selectedAPlusPlanIndex, setSelectedAPlusPlanIndex] = useState<number | null>(null)
  // 策划历史分页：列表只拿摘要（每页 10），完整内容点「恢复」时才请求
  const [plannerSessions, setPlannerSessions] = useState<PlannerSessionSummary[]>([])
  const [plannerPage, setPlannerPage] = useState(1)
  const [plannerTotal, setPlannerTotal] = useState(0)
  const [plannerLoading, setPlannerLoading] = useState(false)
  // 已取过的完整会话（编辑/再次恢复时复用，避免重复请求）
  const plannerDetailCache = useRef<Record<string, AmazonPlannerSession>>({})
  const [currentPlannerSessionId, setCurrentPlannerSessionId] = useState<string | null>(null)
  const [showPlannerHistory, setShowPlannerHistory] = useState(false)
  const [isPlanning, setIsPlanning] = useState(false)
  const [plannerError, setPlannerError] = useState('')
  const [isPreparingReferencePayload, setIsPreparingReferencePayload] = useState(false)
  const [referencePayloadNotice, setReferencePayloadNotice] = useState('')
  const [actionProgress, setActionProgress] = useState<PlannerActionProgressMap>({})
  const [mobileActionDock, setMobileActionDock] = useState<MobileActionDock>(null)
  const styleFileInputRef = useRef<HTMLInputElement>(null)
  const lastAppliedStyleImageIdRef = useRef<string | null>(null)
  const resolutionTier = resolution === '4k' ? '4K' : '2K'
  const marketplace = useMemo(() => getAmazonMarketplace(marketplaceId), [marketplaceId])
  const listingSlotRange = formatAmazonListingSlotRange(listingImageCount)
  const aPlusSpecs = useMemo(
    () => normalizeAPlusModuleSpecs(aPlusType, aPlusModuleSpecsByType[aPlusType]),
    [aPlusModuleSpecsByType, aPlusType],
  )
  const aPlusDefaultSpecs = useMemo(() => getAPlusModuleSpecs(aPlusType), [aPlusType])
  const aPlusSpecsAreDefault = areAPlusModuleSpecsEquivalent(aPlusSpecs, aPlusDefaultSpecs)
  const aPlusPlansWithSizes = useMemo(() => withAPlusGenerationSizes(aPlusPlans, resolutionTier), [aPlusPlans, resolutionTier])
  const selectedPlan = selectedPlanIndex == null ? null : imagePlans[selectedPlanIndex] ?? null
  const selectedAPlusPlan = selectedAPlusPlanIndex == null ? null : aPlusPlansWithSizes[selectedAPlusPlanIndex] ?? null
  const selectedAPlusText = selectedAPlusPlan ? formatAPlusModuleText(selectedAPlusPlan) : ''
  const customStyleReferences = settings.customStyleReferences ?? []
  const uploadedStyleReferences = settings.amazonUploadedStyleReferences ?? []
  const selectedStylePreset = getStylePresetById(selectedStylePresetId)
  const selectedStyleImage = selectedStyleReference
  const selectedStyleLabel = selectedStyleReference?.label ?? selectedStylePreset?.label ?? ''
  const selectedVisualStyle = selectedStyleReference
    ? {
        label: selectedStyleReference.label,
        description: selectedStyleReference.description,
        palette: selectedStyleReference.palette,
      }
    : selectedStylePreset
  const activeSeriesStyleGuide = plannerMode === 'aplus' ? seriesStyleGuides.aplus : seriesStyleGuides.listing
  const isMainListingPlan = plannerMode === 'listing' && isAmazonListingMainSlot(selectedPlan?.slot)
  const isBrandBannerPlan = plannerMode === 'aplus' && selectedAPlusPlan?.moduleType === 'brand-banner'
  const hasBrandBannerModule = aPlusSpecs.some((spec) => spec.moduleType === 'brand-banner')
  // 品牌横幅的调性取自商品参考图，不强制挂风格参考板（风格板会覆盖产品调性）。
  const styleReferenceRequired = !isMainListingPlan && !isBrandBannerPlan
  const hasStyleReference = Boolean(selectedStyleImage?.imageId)
  const usesStyleReferenceForActivePlan = styleReferenceRequired && hasStyleReference
  const effectiveReferenceCount = inputImages.length + (usesStyleReferenceForActivePlan && selectedStyleImage?.imageId && !inputImages.some((image) => image.id === selectedStyleImage.imageId) ? 1 : 0)
  const styleReferenceLimitExceeded = usesStyleReferenceForActivePlan && effectiveReferenceCount > inputImageLimit
  const activePrompt = plannerMode === 'aplus'
    ? selectedAPlusPlan ? (() => {
      const basePrompt = buildAmazonAPlusPlanPrompt({
        ...selectedAPlusPlan,
        seriesStyleGuide: activeSeriesStyleGuide,
        styleReferenceAttached: usesStyleReferenceForActivePlan,
        styleDensityMode,
        marketplaceId,
        selectedVisualStyle: usesStyleReferenceForActivePlan ? selectedVisualStyle : null,
      })
      // 品牌横幅：固定硬约束由代码前置、品牌名由代码后置，AI 只写中间的视觉设计段。
      return selectedAPlusPlan.moduleType === 'brand-banner'
        ? composeBrandBannerPrompt(basePrompt, draft.brand, selectedAPlusPlan.brandBannerTheme ?? 'none', selectedAPlusPlan.brandBannerSkeleton ?? '')
        : basePrompt
    })() : ''
    : selectedPlan ? buildAmazonPlanPrompt({
      ...selectedPlan,
      seriesStyleGuide: isMainListingPlan ? null : activeSeriesStyleGuide,
      styleReferenceAttached: usesStyleReferenceForActivePlan,
      styleDensityMode,
      marketplaceId,
      selectedVisualStyle: usesStyleReferenceForActivePlan ? selectedVisualStyle : null,
    }) : ''
  const activePlanMarkdown = plannerMode === 'aplus' ? selectedAPlusPlan?.planMarkdown ?? '' : selectedPlan?.planMarkdown ?? ''
  const activePlanPreview = activePlanMarkdown
    ? [
        activePlanMarkdown,
        '',
        `英文生图提示词 Prompt / ${marketplace.copyLanguage}可见文案`,
        activePrompt,
      ].join('\n')
    : activePrompt
  const plannerProfile = getAmazonPlannerProfile(settings)
  const plannerProfileValidation = plannerProfile ? validateApiProfile(plannerProfile) : '未选择支持 Chat Completions 或 Responses API 的 AI 策划配置'
  const plannerApiLabel = plannerProfile?.apiMode === 'chat' ? 'Chat Completions' : 'Responses API'
  const plannerUsesOfficialDeepSeek = plannerProfile ? isOfficialDeepSeekPlannerProfile(plannerProfile) : false
  const listingTargetSize = resolution === '4k' ? '4096x4096' : '2048x2048'
  const targetSize = plannerMode === 'aplus' && selectedAPlusPlan ? selectedAPlusPlan.generationSize : listingTargetSize
  const generationParamLabel = `${DEFAULT_PARAMS.output_format.toUpperCase()} / ${DEFAULT_PARAMS.quality} / 压缩率${DEFAULT_PARAMS.output_compression}`
  const visiblePlanCount = plannerMode === 'aplus' ? aPlusPlansWithSizes.length : imagePlans.length
  const visiblePlanIndex = plannerMode === 'aplus' ? selectedAPlusPlanIndex : selectedPlanIndex
  const actionSlot = plannerMode === 'aplus' ? selectedAPlusPlan?.slot : selectedPlan?.slot
  const actionLabel = plannerMode === 'aplus' ? selectedAPlusPlan?.label : selectedPlan?.label
  const showStickyActions = plannerMode === 'aplus' ? aPlusPlansWithSizes.length > 0 : imagePlans.length > 0
  const actionDisabled = plannerMode === 'aplus' ? !selectedAPlusPlan : !activePrompt.trim()
  const submitDisabled = actionDisabled || (styleReferenceRequired && !hasStyleReference) || styleReferenceLimitExceeded
  const hasPlanOptions = visiblePlanCount > 0
  const hasSelectedPlan = plannerMode === 'aplus' ? Boolean(selectedAPlusPlan) : Boolean(selectedPlan)
  const canGoPrev = visiblePlanCount > 0 && visiblePlanIndex != null && visiblePlanIndex > 0
  const canGoNext = visiblePlanCount > 0 && visiblePlanIndex != null && visiblePlanIndex < visiblePlanCount - 1
  const actionPositionLabel = visiblePlanCount > 0 && visiblePlanIndex != null
    ? `${visiblePlanIndex + 1}/${visiblePlanCount}`
    : plannerMode === 'aplus'
      ? `${aPlusSpecs.length} 个待策划模块`
      : '未选择'
  const currentActionKey = getPlannerActionKey(plannerMode, visiblePlanIndex, actionSlot)
  const currentActionProgress = currentActionKey ? actionProgress[currentActionKey] ?? null : null
  const currentActionFilled = currentActionProgress === 'filled' || currentActionProgress === 'submitted'
  const currentActionSubmitted = currentActionProgress === 'submitted'
  const actionKindLabel = plannerMode === 'aplus' ? '模块' : isMainListingPlan ? '主图' : '图片'
  const actionGuidance = !hasSelectedPlan
    ? plannerMode === 'aplus' ? '先选择一个 A+ 模块' : '先选择一个图片位'
    : currentActionSubmitted
      ? `已提交 ${actionSlot ?? '当前'} ${actionKindLabel}，${canGoNext ? '点击下一张继续' : '已是最后一张'}`
      : currentActionFilled
        ? '已填入右侧输入框，下一步提交生成'
        : `先填入当前 ${actionSlot ?? '当前'} ${actionKindLabel}提示词`
  const mainStyleGuidance = isMainListingPlan
    ? hasStyleReference
      ? 'MAIN 主图不附加风格参考图；附图和 A+ 会使用已选风格。'
      : 'MAIN 主图不附加风格参考图；附图和 A+ 可选择风格参考。'
    : ''
  const actionProgressSteps = [
    {
      label: '1 填入',
      detail: currentActionFilled ? '已填入' : '待填入',
      status: currentActionFilled ? 'done' : 'current',
    },
    {
      label: '2 提交生成',
      detail: currentActionSubmitted ? '已提交' : currentActionFilled ? '下一步' : '待提交',
      status: currentActionSubmitted ? 'done' : currentActionFilled ? 'current' : 'todo',
    },
    {
      label: '3 下一张',
      detail: currentActionSubmitted ? (canGoNext ? '继续下一张' : '最后一张') : '提交后继续',
      status: currentActionSubmitted ? (canGoNext ? 'current' : 'done') : 'todo',
    },
  ] satisfies Array<{ label: string; detail: string; status: WorkflowStepStatus }>
  const hasListingText = Boolean(listingText.trim())
  const hasUsablePlannerProfile = Boolean(plannerProfile && !plannerProfileValidation)
  const seriesStyleReferenceNeeded = plannerMode === 'aplus'
    ? hasPlanOptions
    : imagePlans.some((plan) => !isAmazonListingMainSlot(plan.slot))
  const guideState: PlannerGuideState = !hasUsablePlannerProfile
    ? {
        target: 'planner-api',
        message: isAdmin
          ? (plannerProfileValidation ? `下一步：先配置 AI 策划 API（${plannerProfileValidation}）` : '下一步：先配置 AI 策划 API')
          : 'AI 策划 API 未配置，请联系管理员',
      }
    : !hasListingText
      ? {
          target: 'planner-input',
          message: plannerMode === 'aplus' ? '下一步：粘贴标题、五点描述或品牌说明' : '下一步：粘贴标题和五点描述',
        }
      : !hasPlanOptions
        ? {
            target: 'planner-action',
            message: plannerMode === 'aplus' ? '下一步：点击 AI策划A+ 生成模块方案' : '下一步：点击 AI策划生成逐张方案',
          }
        : seriesStyleReferenceNeeded && !hasStyleReference
          ? {
              target: 'style-choice',
              message: isLoadingStylePreset
                ? '正在加载风格参考图'
                : '下一步：选择一套风格参考，统一附图和 A+ 视觉',
            }
          : !hasSelectedPlan
            ? {
                target: 'plan-list',
                message: plannerMode === 'aplus' ? '下一步：选择要生成的 A+ 模块' : '下一步：选择要生成的图片位',
              }
            : {
                target: 'action-bar',
                message: currentActionSubmitted
                  ? canGoNext ? '下一步：点击下一张继续处理' : '当前图片已提交，已是最后一张'
                  : currentActionFilled
                    ? '下一步：提交生成当前图片'
                    : `下一步：填入当前 ${actionSlot ?? '当前'} ${actionKindLabel}提示词`,
              }
  const plannerGuideActive = guideState.target === 'planner-api' || guideState.target === 'planner-input' || guideState.target === 'planner-action'
  const styleGuideActive = guideState.target === 'style' || guideState.target === 'style-choice'
  const planListGuideActive = guideState.target === 'plan-list'
  const actionBarGuideActive = guideState.target === 'action-bar'
  const checks = plannerMode === 'aplus'
    ? getAmazonAPlusComplianceChecks(draft, selectedAPlusPlan, aPlusType, marketplaceId, inputImages.length, hasStyleReference)
    : getAmazonListingPlannerChecks(draft, targetSize, marketplaceId, inputImages.length, hasStyleReference, styleReferenceRequired)
  const atImageLimit = inputImages.length >= inputImageLimit

  // 产品库选图：插入 pending 占位图并显示转圈，真正的下载/转存/取 base64 在后台完成，
  // 成功后原位替换占位图。弹窗关闭由选图器自己播放收起动画后回调 onClose，这里不再直接关。
  const [showProductPicker, setShowProductPicker] = useState(false)
  const handleImportProductImages = (
    urls: string[],
    product: PickedProductInfo | null,
  ) => {
    if (!urls.length) return
    try {
      const job = startProductImageImport(urls, {
        limit: inputImageLimit,
        addInputImage,
        getInputImages: () => useStore.getState().inputImages,
        replaceInputImage,
      })
      if (!job) {
        showToast('参考图数量已满，无法继续添加', 'error')
        return
      }
      showToast(`正在添加 ${job.slots} 张产品图…`, 'info')
      void job.done.then(({ added, failed }) => {
        showToast(
          added > 0
            ? `已添加 ${added} 张产品图${failed.length ? `，${failed.length} 张失败（可删除后重试）` : ''}`
            : `添加失败：${failed[0]?.reason || '未知错误'}`,
          added > 0 && failed.length === 0 ? 'success' : 'info',
        )
      })

      // 标题代入：Listing 文本框与 PRODUCT PROFILE 的「商品标题」都用所选店铺的本地化标题
      // （platform_products.title），该店铺没有标题时才退回产品名。
      // 两个字段各自只在为空时填，避免覆盖用户已写好的内容。
      let titleFilled = false
      let productTitleFilled = false
      const listingTitle = (product?.title || '').trim() || (product?.name || '').trim()
      if (listingTitle) {
        if (!listingText.trim()) {
          setListingText(`Title: ${listingTitle}`)
          titleFilled = true
        }
        if (!draft.productTitle?.trim()) {
          setDraft((current) =>
            current.productTitle?.trim() ? current : { ...current, productTitle: listingTitle },
          )
          productTitleFilled = true
        }
      }

      // 站点同步：选了店铺，就把该店铺所在国家设成生图目标站点
      // （决定可见文案语言与站点合规说明）。已有方案时不静默清场，只提示。
      let marketplaceSwitched: string | null = null
      let marketplaceBlocked: string | null = null
      const nextMarketplaceId = product?.marketplace_id ?? null
      if (nextMarketplaceId && nextMarketplaceId !== marketplaceId) {
        if (imagePlans.length === 0 && aPlusPlans.length === 0) {
          changeMarketplaceId(nextMarketplaceId)
          marketplaceSwitched = getAmazonMarketplaceLabel(nextMarketplaceId)
        } else {
          marketplaceBlocked = getAmazonMarketplaceLabel(nextMarketplaceId)
        }
      }

      // 标题 / 站点同步的提示独立给出；添加结果由后台 done 回调提示
      const storeHint = product?.store_name ? `（${product.store_name}）` : ''
      const hints: string[] = []
      if (titleFilled) hints.push(`已代入标题${storeHint}`)
      else if (productTitleFilled) hints.push(`已填入商品标题${storeHint}`)
      if (marketplaceSwitched) hints.push(`目标站点已切到「${marketplaceSwitched}」`)
      else if (marketplaceBlocked) hints.push(`该店铺属于「${marketplaceBlocked}」，因已有方案未自动切换站点`)
      if (hints.length) showToast(hints.join('；'), marketplaceBlocked ? 'info' : 'success')
    } catch (err) {
      showToast(`产品图导入失败：${err instanceof Error ? err.message : String(err)}`, 'error')
    }
  }

  const loadPlannerPage = useCallback(async (page: number) => {
    setPlannerLoading(true)
    try {
      const res = await fetchPlannerSessionsPage(page, PLANNER_PAGE_SIZE)
      setPlannerSessions(res.items)
      setPlannerTotal(res.total)
      setPlannerPage(page)
    } catch (err) {
      showToast(`策划历史加载失败：${err instanceof Error ? err.message : String(err)}`, 'error')
    } finally {
      setPlannerLoading(false)
    }
  }, [showToast])

  useEffect(() => {
    void loadPlannerPage(1)
  }, [loadPlannerPage])

  useEffect(() => {
    return () => {
      plannerAbortControllerRef.current?.abort()
      plannerAbortControllerRef.current = null
      stylePresetAbortControllerRef.current?.abort()
      stylePresetAbortControllerRef.current = null
    }
  }, [])

  useEffect(() => {
    setReferencePayloadNotice('')
  }, [inputImages])

  useEffect(() => {
    if (!showStickyActions && mobileActionDock) setMobileActionDock(null)
  }, [mobileActionDock, showStickyActions])

  useEffect(() => {
    let cancelled = false
    Promise.all(customStyleReferences.map(async (style) => {
      const cached = style.imageId ? await ensureImageCached(style.imageId) : ''
      if (cached) return [style.id, cached] as const
      try {
        return [style.id, renderStyleReferenceDataUrl(style.editState)] as const
      } catch {
        return [style.id, ''] as const
      }
    }))
      .then((entries) => {
        if (cancelled) return
        setCustomStyleImageDataUrls(Object.fromEntries(entries.filter(([, dataUrl]) => Boolean(dataUrl))))
      })
      .catch(() => {
        if (!cancelled) setCustomStyleImageDataUrls({})
      })
    return () => {
      cancelled = true
    }
  }, [customStyleReferences])

  useEffect(() => {
    let cancelled = false
    Promise.all(uploadedStyleReferences.map(async (reference) => {
      const dataUrl = reference.imageId ? await ensureImageCached(reference.imageId) : ''
      return [reference.id, dataUrl] as const
    }))
      .then((entries) => {
        if (cancelled) return
        const loaded = entries.reduce<Record<string, string>>((result, [id, dataUrl]) => {
          if (dataUrl) result[id] = dataUrl
          return result
        }, {})
        setUploadedStyleImageDataUrls(loaded)
      })
      .catch(() => {
        if (!cancelled) setUploadedStyleImageDataUrls({})
      })
    return () => {
      cancelled = true
    }
  }, [uploadedStyleReferences])

  const selectedStyleSyncKey = selectedStyleImage?.imageId
    ? `${selectedStyleReference?.source ?? ''}:${selectedStyleImage.imageId}:${selectedStyleLabel}`
    : ''

  useEffect(() => {
    if (!currentActionFilled) {
      lastAppliedStyleImageIdRef.current = null
      return
    }
    if (!selectedStyleSyncKey || !activePrompt.trim() || lastAppliedStyleImageIdRef.current === selectedStyleSyncKey) return
    lastAppliedStyleImageIdRef.current = selectedStyleSyncKey
    setPrompt(activePrompt)
    setPendingTaskCategory({
      mode: 'prompt-match',
      prompt: activePrompt,
      category: {
        productTitle: draft.productTitle.trim(),
        workflow: plannerMode === 'aplus' ? 'amazon-aplus' : 'amazon-listing',
        amazonSlot: plannerMode === 'aplus' ? selectedAPlusPlan?.slot : selectedPlan?.slot,
        ...(plannerMode === 'aplus' ? { aPlusType } : {}),
        marketplaceId,
        ...(usesStyleReferenceForActivePlan && selectedStyleImage?.imageId ? { styleReferenceImageId: selectedStyleImage.imageId } : {}),
      },
    })
  }, [
    activePrompt,
    aPlusType,
    currentActionFilled,
    draft.productTitle,
    marketplaceId,
    plannerMode,
    selectedAPlusPlan?.slot,
    selectedPlan?.slot,
    selectedStyleImage?.imageId,
    selectedStyleSyncKey,
    setPendingTaskCategory,
    setPrompt,
    usesStyleReferenceForActivePlan,
  ])

  const upsertPlannerSessionList = (session: AmazonPlannerSession) => {
    // 摘要列表由服务端分页维护，保存后刷新当前页即可（不本地拼装摘要）
    plannerDetailCache.current[session.id] = session
    void loadPlannerPage(plannerPage)
  }

  const createPlannerSessionSnapshot = (overrides: Partial<AmazonPlannerSession> = {}): AmazonPlannerSession => {
    const now = Date.now()
    const targetSessionId = overrides.id ?? currentPlannerSessionId
    const existing = targetSessionId ? plannerDetailCache.current[targetSessionId] ?? null : null
    const snapshotDraft = overrides.draft ? fromSessionDraft(overrides.draft) : draft
    const snapshotListingText = overrides.listingText ?? listingText
    const hasOverride = (key: keyof AmazonPlannerSession) => Object.prototype.hasOwnProperty.call(overrides, key)
    return {
      id: targetSessionId ?? createPlannerSessionId(),
      title: overrides.title ?? getPlannerSessionTitle(snapshotDraft, snapshotListingText),
      mode: overrides.mode ?? plannerMode,
      marketplaceId: overrides.marketplaceId ?? marketplaceId,
      aPlusType: overrides.aPlusType ?? aPlusType,
      resolution: overrides.resolution ?? resolution,
      listingImageCount: overrides.listingImageCount ?? listingImageCount,
      aPlusModuleSpecs: hasOverride('aPlusModuleSpecs')
        ? overrides.aPlusModuleSpecs
        : getAPlusModuleSpecsForSession(aPlusModuleSpecsByType),
      listingText: snapshotListingText,
      referenceImageIds: overrides.referenceImageIds ?? inputImages.map((image) => image.id),
      draft: overrides.draft ?? toSessionDraft(draft),
      seriesStyleGuides: overrides.seriesStyleGuides ?? seriesStyleGuides,
      styleCandidates: overrides.styleCandidates ?? [],
      styleImages: overrides.styleImages ?? [],
      selectedStyleIndex: overrides.selectedStyleIndex ?? null,
      selectedStylePresetId: hasOverride('selectedStylePresetId') ? overrides.selectedStylePresetId : selectedStylePresetId,
      selectedStyleReferenceImageId: hasOverride('selectedStyleReferenceImageId') ? overrides.selectedStyleReferenceImageId : selectedStyleReference?.imageId ?? null,
      selectedCustomStyleReferenceId: hasOverride('selectedCustomStyleReferenceId') ? overrides.selectedCustomStyleReferenceId : selectedStyleReference?.customStyleReferenceId ?? null,
      selectedCustomStyleReferenceSnapshot: hasOverride('selectedCustomStyleReferenceSnapshot') ? overrides.selectedCustomStyleReferenceSnapshot : (
        selectedStyleReference?.customStyleReferenceId
          ? customStyleReferences.find((style) => style.id === selectedStyleReference.customStyleReferenceId) ?? null
          : null
      ),
      selectedUploadedStyleReferenceId: hasOverride('selectedUploadedStyleReferenceId') ? overrides.selectedUploadedStyleReferenceId : selectedStyleReference?.uploadedStyleReferenceId ?? null,
      selectedUploadedStyleReferenceSnapshot: hasOverride('selectedUploadedStyleReferenceSnapshot') ? overrides.selectedUploadedStyleReferenceSnapshot : (
        selectedStyleReference?.uploadedStyleReferenceId
          ? uploadedStyleReferences.find((reference) => reference.id === selectedStyleReference.uploadedStyleReferenceId) ?? null
          : null
      ),
      styleDensityMode: overrides.styleDensityMode ?? styleDensityMode,
      imagePlans: overrides.imagePlans ?? imagePlans,
      aPlusPlans: overrides.aPlusPlans ?? aPlusPlansWithSizes,
      selectedPlanIndex: hasOverride('selectedPlanIndex') ? overrides.selectedPlanIndex ?? null : selectedPlanIndex,
      selectedAPlusPlanIndex: hasOverride('selectedAPlusPlanIndex') ? overrides.selectedAPlusPlanIndex ?? null : selectedAPlusPlanIndex,
      createdAt: overrides.createdAt ?? existing?.createdAt ?? now,
      updatedAt: now,
    }
  }

  const savePlannerSession = async (overrides: Partial<AmazonPlannerSession> = {}) => {
    const session = createPlannerSessionSnapshot(overrides)
    await putAmazonPlannerSession(session)
    setCurrentPlannerSessionId(session.id)
    upsertPlannerSessionList(session)
    return session
  }

  const updateCurrentPlannerSession = (overrides: Partial<AmazonPlannerSession>) => {
    if (!currentPlannerSessionId) return
    void savePlannerSession(overrides).catch((err) => {
      showToast(`策划历史保存失败：${err instanceof Error ? err.message : String(err)}`, 'error')
    })
  }

  const markActionProgress = (key: string, progress: PlannerActionProgress) => {
    if (!key) return
    setActionProgress((current) => ({
      ...current,
      [key]: progress,
    }))
  }

  const applyPrompt = (options: { requireStyle?: boolean } = {}) => {
    // 产品库选图可能还在后台导入：此时 dataUrl 为空，发出去会变成空参考图
    if (inputImages.some((image) => image.status === 'pending')) {
      showToast('参考图仍在导入中，请稍候再生成', 'info')
      return false
    }
    if (plannerMode === 'aplus' && !selectedAPlusPlan) {
      showToast('请先 AI 策划并选择一个 A+ 模块', 'error')
      return false
    }
    if (!activePrompt.trim()) {
      showToast(plannerMode === 'aplus' ? '请先 AI 策划并选择一个 A+ 模块' : '请先 AI 策划并选择一个图片位', 'error')
      return false
    }
    // 品牌横幅：画面唯一文字就是品牌名，未确定品牌名时不允许进入生图。
    if (isBrandBannerPlan && !draft.brand.trim()) {
      showToast('品牌横幅必须以品牌名为唯一文字，请先在「品牌 / 型号」填写品牌名', 'error')
      brandInputRef.current?.focus()
      brandInputRef.current?.scrollIntoView({ block: 'center', behavior: 'smooth' })
      return false
    }
    const shouldRequireStyle = options.requireStyle && styleReferenceRequired
    if (shouldRequireStyle && !selectedStyleImage?.imageId) {
      showToast('请先选择一套风格参考', 'error')
      return false
    }
    if (shouldRequireStyle && styleReferenceLimitExceeded) {
      showToast(`已选择隐藏风格参考板，实际参考图数量不能超过 ${inputImageLimit} 张；请删除一张产品参考图后再提交。`, 'error')
      return false
    }

    setPrompt(activePrompt)
    setPendingTaskCategory({
      mode: 'prompt-match',
      prompt: activePrompt,
      category: {
        productTitle: draft.productTitle.trim(),
        workflow: plannerMode === 'aplus' ? 'amazon-aplus' : 'amazon-listing',
        amazonSlot: plannerMode === 'aplus' ? selectedAPlusPlan?.slot : selectedPlan?.slot,
        ...(plannerMode === 'aplus' ? { aPlusType } : {}),
        marketplaceId,
        ...(usesStyleReferenceForActivePlan && selectedStyleImage?.imageId ? { styleReferenceImageId: selectedStyleImage.imageId } : {}),
      },
    })
    setParams({
      size: targetSize,
      quality: DEFAULT_PARAMS.quality,
      output_format: DEFAULT_PARAMS.output_format,
      output_compression: DEFAULT_PARAMS.output_compression,
      n: 1,
    })
    markActionProgress(currentActionKey, 'filled')
    showToast(plannerMode === 'aplus' ? '已填入 A+ 图片提示词' : '已填入亚马逊图片提示词', 'success')
    return true
  }

  const applyAndSubmit = () => {
    if (!applyPrompt({ requireStyle: true })) return
    const submittedActionKey = currentActionKey
    queueMicrotask(() => {
      void submitTask().then((submitted) => {
        if (submitted) markActionProgress(submittedActionKey, 'submitted')
      })
    })
  }

  const copyPrompt = async () => {
    if (plannerMode === 'aplus' && !selectedAPlusPlan) {
      showToast('请先 AI 策划并选择一个 A+ 模块', 'error')
      return
    }
    if (!activePrompt.trim()) {
      showToast(plannerMode === 'aplus' ? '请先 AI 策划并选择一个 A+ 模块' : '请先 AI 策划并选择一个图片位', 'error')
      return
    }

    try {
      await navigator.clipboard.writeText(activePrompt)
      showToast('提示词已复制', 'success')
    } catch {
      showToast('复制失败，请手动选择提示词', 'error')
    }
  }

  const copyAPlusText = async () => {
    if (!selectedAPlusText.trim()) {
      showToast('当前 A+ 模块没有可复制文案', 'error')
      return
    }

    try {
      await navigator.clipboard.writeText(selectedAPlusText)
      showToast('A+ 文案已复制', 'success')
    } catch {
      showToast('复制失败，请手动选择文案', 'error')
    }
  }

  const prepareReferencePayloadForRequest = async (dataUrls: string[], signal?: AbortSignal): Promise<PlannerReferenceImagePayload> => {
    if (!dataUrls.length) {
      setReferencePayloadNotice('')
      return prepareReferenceImagePayload([], { signal })
    }

    setIsPreparingReferencePayload(true)
    setReferencePayloadNotice('')
    try {
      const payload = await prepareReferenceImagePayload(dataUrls, { signal })
      if (payload.notice) setReferencePayloadNotice(payload.notice)
      return payload
    } finally {
      setIsPreparingReferencePayload(false)
    }
  }

  const selectStylePreset = async (presetId: string, options: { silent?: boolean; persist?: boolean } = {}) => {
    const preset = getStylePresetById(presetId)
    if (!preset) {
      showToast('预设风格不存在', 'error')
      return null
    }

    stylePresetAbortControllerRef.current?.abort()
    const controller = new AbortController()
    stylePresetAbortControllerRef.current = controller
    setSelectedStylePresetId(preset.id)
    setIsLoadingStylePreset(true)
    setStyleError('')

    try {
      const result = await ensureStylePresetImageStored(preset.id, controller.signal)
      if (stylePresetAbortControllerRef.current !== controller) return null
      const reference: SelectedStyleReference = {
        source: 'preset',
        presetId: preset.id,
        customStyleReferenceId: null,
        uploadedStyleReferenceId: null,
        imageId: result.imageId,
        dataUrl: result.dataUrl,
        label: preset.label,
        description: preset.description,
        palette: preset.palette,
      }
      setSelectedStyleReference(reference)
      setPendingTaskCategory(null)
      lastAppliedStyleImageIdRef.current = null
      if (options.persist !== false) {
        await savePlannerSession({
          selectedStylePresetId: preset.id,
          selectedStyleReferenceImageId: result.imageId,
          selectedCustomStyleReferenceId: null,
          selectedCustomStyleReferenceSnapshot: null,
          selectedUploadedStyleReferenceId: null,
          selectedUploadedStyleReferenceSnapshot: null,
          styleCandidates: [],
          styleImages: [],
          selectedStyleIndex: null,
        })
      }
      if (!options.silent) showToast(`已选择「${preset.label}」风格参考`, 'success')
      return reference
    } catch (err) {
      if (controller.signal.aborted || isAbortError(err)) return null
      const message = err instanceof Error ? err.message : String(err)
      setSelectedStyleReference(null)
      setStyleError(message)
      showToast('风格参考图加载失败', 'error')
      return null
    } finally {
      if (stylePresetAbortControllerRef.current === controller) {
        stylePresetAbortControllerRef.current = null
        setIsLoadingStylePreset(false)
      }
    }
  }

  const selectCustomStyleReference = async (
    customStyle: CustomStyleReference,
    options: { silent?: boolean; persist?: boolean } = {},
  ) => {
    setIsLoadingStylePreset(true)
    setStyleError('')
    try {
      let imageId = customStyle.imageId
      let dataUrl = imageId ? await ensureImageCached(imageId) : ''
      let normalizedCustomStyle = customStyle
      if (!dataUrl) {
        const rendered = await ensureCustomStyleReferenceImageStored(customStyle.editState)
        imageId = rendered.imageId
        dataUrl = rendered.dataUrl
        normalizedCustomStyle = {
          ...customStyle,
          editState: rendered.editState,
          imageId,
          updatedAt: Date.now(),
        }
        const latestSettings = useStore.getState().settings
        setSettings({
          customStyleReferences: (latestSettings.customStyleReferences ?? []).map((item) =>
            item.id === customStyle.id ? normalizedCustomStyle : item,
          ),
        })
      }

      const meta = getCustomStyleReferenceVisualMeta(normalizedCustomStyle)
      const reference: SelectedStyleReference = {
        source: 'custom',
        presetId: normalizedCustomStyle.basePresetId ?? null,
        customStyleReferenceId: normalizedCustomStyle.id,
        uploadedStyleReferenceId: null,
        imageId,
        dataUrl,
        label: meta.label,
        description: meta.description,
        palette: meta.palette,
      }
      setSelectedStylePresetId(normalizedCustomStyle.basePresetId ?? null)
      setSelectedStyleReference(reference)
      setPendingTaskCategory(null)
      lastAppliedStyleImageIdRef.current = null
      setCustomStyleImageDataUrls((current) => ({ ...current, [normalizedCustomStyle.id]: dataUrl }))
      if (options.persist !== false) {
        await savePlannerSession({
          selectedStylePresetId: normalizedCustomStyle.basePresetId ?? null,
          selectedStyleReferenceImageId: imageId,
          selectedCustomStyleReferenceId: normalizedCustomStyle.id,
          selectedCustomStyleReferenceSnapshot: normalizedCustomStyle,
          selectedUploadedStyleReferenceId: null,
          selectedUploadedStyleReferenceSnapshot: null,
          styleDensityMode: normalizedCustomStyle.editState.density,
          styleCandidates: [],
          styleImages: [],
          selectedStyleIndex: null,
        })
      }
      setStyleDensityMode(normalizedCustomStyle.editState.density)
      if (!options.silent) showToast(`已选择「${meta.label}」自定义风格`, 'success')
      return reference
    } catch (err) {
      const message = err instanceof Error ? err.message : String(err)
      setStyleError(message)
      showToast('自定义风格图加载失败', 'error')
      return null
    } finally {
      setIsLoadingStylePreset(false)
    }
  }

  const selectUploadedStyleReference = async (
    uploadedStyle: AmazonUploadedStyleReference,
    options: { silent?: boolean; persist?: boolean; dataUrl?: string } = {},
  ) => {
    stylePresetAbortControllerRef.current?.abort()
    stylePresetAbortControllerRef.current = null
    setIsLoadingStylePreset(true)
    setStyleError('')
    try {
      const dataUrl = options.dataUrl || (uploadedStyle.imageId ? await ensureImageCached(uploadedStyle.imageId) : '')
      if (!dataUrl) throw new Error('用户模板图不存在，请重新上传。')
      const meta = getUploadedStyleReferenceVisualMeta(uploadedStyle)
      const reference: SelectedStyleReference = {
        source: 'uploaded',
        presetId: null,
        customStyleReferenceId: null,
        uploadedStyleReferenceId: uploadedStyle.id,
        imageId: uploadedStyle.imageId,
        dataUrl,
        label: meta.label,
        description: meta.description,
        palette: meta.palette,
      }
      setSelectedStylePresetId(null)
      setSelectedStyleReference(reference)
      setPendingTaskCategory(null)
      lastAppliedStyleImageIdRef.current = null
      setUploadedStyleImageDataUrls((current) => ({ ...current, [uploadedStyle.id]: dataUrl }))
      if (options.persist !== false) {
        await savePlannerSession({
          selectedStylePresetId: null,
          selectedStyleReferenceImageId: uploadedStyle.imageId,
          selectedCustomStyleReferenceId: null,
          selectedCustomStyleReferenceSnapshot: null,
          selectedUploadedStyleReferenceId: uploadedStyle.id,
          selectedUploadedStyleReferenceSnapshot: uploadedStyle,
          styleCandidates: [],
          styleImages: [],
          selectedStyleIndex: null,
        })
      }
      if (!options.silent) showToast(`已选择「${uploadedStyle.title}」用户模板`, 'success')
      return reference
    } catch (err) {
      const message = err instanceof Error ? err.message : String(err)
      setStyleError(message)
      showToast('用户模板图加载失败', 'error')
      return null
    } finally {
      setIsLoadingStylePreset(false)
    }
  }

  const handleUploadedStyleReferenceFile = async (file: File) => {
    if (!file.type.startsWith('image/')) {
      showToast('请选择图片文件', 'error')
      return
    }
    if (isUploadingStyleReference) return

    stylePresetAbortControllerRef.current?.abort()
    stylePresetAbortControllerRef.current = null
    setIsUploadingStyleReference(true)
    setStyleError('')
    try {
      const result = await createCompressedInputImageFromFile(file)
      if (!result) return

      const latestSettings = useStore.getState().settings
      const currentLibrary = latestSettings.amazonUploadedStyleReferences ?? []
      const existing = currentLibrary.find((reference) => reference.imageId === result.image.id)
      if (existing) {
        await selectUploadedStyleReference(existing, { silent: true, dataUrl: result.image.dataUrl })
        showToast(`这张图片已存在，已切换到「${existing.title}」`, 'info')
        return
      }

      const now = Date.now()
      const uploadedStyle: AmazonUploadedStyleReference = {
        id: createUploadedStyleReferenceId(),
        title: getNextUploadedStyleReferenceTitle(currentLibrary),
        imageId: result.image.id,
        createdAt: now,
        updatedAt: now,
      }
      setSettings({ amazonUploadedStyleReferences: [uploadedStyle, ...currentLibrary] })
      setUploadedStyleImageDataUrls((current) => ({ ...current, [uploadedStyle.id]: result.image.dataUrl }))
      const reference = await selectUploadedStyleReference(uploadedStyle, {
        silent: true,
        dataUrl: result.image.dataUrl,
      })
      if (!reference) return
      const compressionNotice = result.payload.notice.replace('参考图', '模板图')
      showToast(`${compressionNotice || '模板图已压缩'}，已保存并选中「${uploadedStyle.title}」`, 'success')
    } catch (err) {
      const message = err instanceof Error ? err.message : String(err)
      showToast(`模板图上传失败：${message.replace(/参考图/g, '模板图')}`, 'error')
    } finally {
      setIsUploadingStyleReference(false)
    }
  }

  const handleUploadedStyleReferenceFileChange = async (event: ChangeEvent<HTMLInputElement>) => {
    const file = event.target.files?.[0]
    event.target.value = ''
    if (file) await handleUploadedStyleReferenceFile(file)
  }

  const beginRenameUploadedStyleReference = (reference: AmazonUploadedStyleReference) => {
    setRenamingUploadedStyleReferenceId(reference.id)
    setUploadedStyleTitleDraft(reference.title)
  }

  const cancelRenameUploadedStyleReference = () => {
    setRenamingUploadedStyleReferenceId(null)
    setUploadedStyleTitleDraft('')
  }

  const saveUploadedStyleReferenceTitle = (reference: AmazonUploadedStyleReference) => {
    const title = uploadedStyleTitleDraft.replace(/\s+/g, ' ').trim()
    if (!title) {
      showToast('模板名称不能为空', 'error')
      return
    }
    const latestSettings = useStore.getState().settings
    const currentLibrary = latestSettings.amazonUploadedStyleReferences ?? []
    if (currentLibrary.some((item) => item.id !== reference.id && item.title.trim() === title)) {
      showToast('模板名称已存在，请换一个名称', 'error')
      return
    }
    const updatedReference = { ...reference, title, updatedAt: Date.now() }
    setSettings({
      amazonUploadedStyleReferences: currentLibrary.map((item) => item.id === reference.id ? updatedReference : item),
    })
    if (selectedStyleReference?.uploadedStyleReferenceId === reference.id) {
      setSelectedStyleReference((current) => current ? { ...current, label: title } : current)
      updateCurrentPlannerSession({
        selectedUploadedStyleReferenceId: reference.id,
        selectedUploadedStyleReferenceSnapshot: updatedReference,
      })
    }
    cancelRenameUploadedStyleReference()
    showToast('模板名称已更新', 'success')
  }

  const deleteUploadedStyleReference = (reference: AmazonUploadedStyleReference) => {
    const latestSettings = useStore.getState().settings
    setSettings({
      amazonUploadedStyleReferences: (latestSettings.amazonUploadedStyleReferences ?? []).filter((item) => item.id !== reference.id),
    })
    setUploadedStyleImageDataUrls((current) => {
      const next = { ...current }
      delete next[reference.id]
      return next
    })
    if (selectedStyleReference?.uploadedStyleReferenceId === reference.id) {
      void selectStylePreset(DEFAULT_STYLE_PRESET_ID, { silent: true })
    }
    if (renamingUploadedStyleReferenceId === reference.id) cancelRenameUploadedStyleReference()
    showToast('用户模板已删除', 'success')
  }

  const openStyleEditorFromPreset = (preset: StylePreset) => {
    setStyleEditor({
      mode: 'preset',
      title: `编辑「${preset.label}」`,
      basePresetId: preset.id,
      customStyleId: null,
      initialState: createStyleReferenceEditStateFromPreset(preset),
    })
  }

  const openStyleEditorFromCustom = (customStyle: CustomStyleReference) => {
    setStyleEditor({
      mode: 'custom',
      title: `编辑「${customStyle.title}」`,
      basePresetId: customStyle.basePresetId ?? null,
      customStyleId: customStyle.id,
      initialState: sanitizeStyleReferenceEditState(customStyle.editState),
    })
  }

  const saveStyleEditor = async (editState: StyleReferenceEditState) => {
    if (!styleEditor) return
    setIsSavingStyleEditor(true)
    try {
      const rendered = await ensureCustomStyleReferenceImageStored(editState)
      const now = Date.now()
      const latestSettings = useStore.getState().settings
      const currentLibrary = latestSettings.customStyleReferences ?? []
      const existing = styleEditor.customStyleId
        ? currentLibrary.find((item) => item.id === styleEditor.customStyleId)
        : null
      const title = rendered.editState.title || existing?.title || 'Custom style'
      const nextStyle: CustomStyleReference = {
        id: existing?.id ?? createCustomStyleReferenceId(),
        basePresetId: styleEditor.basePresetId,
        title,
        editState: rendered.editState,
        imageId: rendered.imageId,
        createdAt: existing?.createdAt ?? now,
        updatedAt: now,
      }
      const nextLibrary = existing
        ? currentLibrary.map((item) => item.id === existing.id ? nextStyle : item)
        : [nextStyle, ...currentLibrary]
      setSettings({ customStyleReferences: nextLibrary })
      setStyleEditor(null)
      await selectCustomStyleReference(nextStyle, { silent: true })
      showToast(existing ? '自定义风格已更新' : '自定义风格已保存', 'success')
    } catch (err) {
      showToast(`风格保存失败：${err instanceof Error ? err.message : String(err)}`, 'error')
    } finally {
      setIsSavingStyleEditor(false)
    }
  }

  const deleteCustomStyleReference = (customStyle: CustomStyleReference) => {
    const latestSettings = useStore.getState().settings
    setSettings({
      customStyleReferences: (latestSettings.customStyleReferences ?? []).filter((item) => item.id !== customStyle.id),
    })
    setCustomStyleImageDataUrls((current) => {
      const next = { ...current }
      delete next[customStyle.id]
      return next
    })
    if (selectedStyleReference?.customStyleReferenceId === customStyle.id) {
      void selectStylePreset(DEFAULT_STYLE_PRESET_ID, { silent: true })
    }
    showToast('自定义风格已删除', 'success')
  }

  const updateStylePreview = (
    preset: StylePreset,
    event: ReactMouseEvent<HTMLElement>,
  ) => {
    setStylePreview({
      dataUrl: getStylePresetAssetUrl(preset),
      label: preset.label,
      description: preset.description,
      ...getStylePreviewPosition(event.clientX, event.clientY),
    })
  }

  const updateCustomStylePreview = (
    customStyle: CustomStyleReference,
    event: ReactMouseEvent<HTMLElement>,
  ) => {
    const meta = getCustomStyleReferenceVisualMeta(customStyle)
    setStylePreview({
      dataUrl: customStyleImageDataUrls[customStyle.id] || renderStyleReferenceDataUrl(customStyle.editState),
      label: meta.label,
      description: meta.description,
      ...getStylePreviewPosition(event.clientX, event.clientY),
    })
  }

  const updateUploadedStylePreview = (
    uploadedStyle: AmazonUploadedStyleReference,
    event: ReactMouseEvent<HTMLElement>,
  ) => {
    const dataUrl = uploadedStyleImageDataUrls[uploadedStyle.id]
    if (!dataUrl) return
    const meta = getUploadedStyleReferenceVisualMeta(uploadedStyle)
    setStylePreview({
      dataUrl,
      label: meta.label,
      description: meta.description,
      ...getStylePreviewPosition(event.clientX, event.clientY),
    })
  }

  const openStylePresetPreview = async (presetId: string) => {
    const reference = selectedStyleReference?.presetId === presetId
      ? selectedStyleReference
      : await selectStylePreset(presetId, { silent: true })
    if (reference?.imageId) setLightboxImageId(reference.imageId, [reference.imageId])
  }

  const openCustomStylePreview = async (customStyle: CustomStyleReference) => {
    const reference = selectedStyleReference?.customStyleReferenceId === customStyle.id
      ? selectedStyleReference
      : await selectCustomStyleReference(customStyle, { silent: true })
    if (reference?.imageId) setLightboxImageId(reference.imageId, [reference.imageId])
  }

  const openUploadedStylePreview = async (uploadedStyle: AmazonUploadedStyleReference) => {
    const reference = selectedStyleReference?.uploadedStyleReferenceId === uploadedStyle.id
      ? selectedStyleReference
      : await selectUploadedStyleReference(uploadedStyle, { silent: true })
    if (reference?.imageId) setLightboxImageId(reference.imageId, [reference.imageId])
  }

  const applyPlannerResult = (result: PlannerApiResult, sourceLabel: string, options: { baseDraft?: AmazonPromptDraft } = {}) => {
    // 自动编排传显式 baseDraft：闭包里的 draft 是渲染时旧值，会丢掉编排刚填的品牌名等字段
    const baseDraft = options.baseDraft ?? draft
    const resultMarketplaceId = normalizeAmazonMarketplaceId(result.marketplaceId)
    const firstPlan = result.plans[0]
    const nextDraft = {
      ...baseDraft,
      ...result.parsed.inferred,
      productTitle: result.parsed.title || baseDraft.productTitle,
      sellingPoints: result.parsed.bullets.length ? result.parsed.bullets.join('\n') : baseDraft.sellingPoints,
      ...(firstPlan?.kind ? { kind: firstPlan.kind } : {}),
    }
    const nextSeriesStyleGuides = {
      ...seriesStyleGuides,
      [result.mode === 'aplus' ? 'aplus' : 'listing']: result.seriesStyleGuide,
    }
    const nextImagePlans = result.mode === 'listing' ? result.plans : []
    const nextAPlusPlans = result.mode === 'aplus' ? withAPlusGenerationSizes(result.aPlusPlans, resolutionTier) : []
    const nextSelectedPlanIndex = result.mode === 'listing' && result.plans.length ? 0 : null
    const nextSelectedAPlusPlanIndex = result.mode === 'aplus' && result.aPlusPlans.length ? 0 : null

    setDraft(nextDraft)
    setMarketplaceId(resultMarketplaceId)
    if (result.mode === 'aplus') {
      setAPlusPlans(nextAPlusPlans)
      setImagePlans([])
      setSelectedAPlusPlanIndex(nextSelectedAPlusPlanIndex)
      setSelectedPlanIndex(null)
    } else {
      setImagePlans(nextImagePlans)
      setAPlusPlans([])
      setSelectedPlanIndex(nextSelectedPlanIndex)
      setSelectedAPlusPlanIndex(null)
    }
    setSeriesStyleGuides(nextSeriesStyleGuides)
    setSelectedStylePresetId(DEFAULT_STYLE_PRESET_ID)
    setSelectedStyleReference(null)
    setStylePreview(null)
    setStyleError('')
    setPlannerError('')
    setActionProgress({})
    void savePlannerSession({
      id: createPlannerSessionId(),
      mode: result.mode,
      marketplaceId: resultMarketplaceId,
      listingImageCount,
      aPlusModuleSpecs: getAPlusModuleSpecsForSession(aPlusModuleSpecsByType),
      draft: toSessionDraft(nextDraft),
      seriesStyleGuides: nextSeriesStyleGuides,
      styleCandidates: [],
      styleImages: [],
      selectedStyleIndex: null,
      selectedStylePresetId: DEFAULT_STYLE_PRESET_ID,
      selectedStyleReferenceImageId: null,
      selectedCustomStyleReferenceId: null,
      selectedCustomStyleReferenceSnapshot: null,
      selectedUploadedStyleReferenceId: null,
      selectedUploadedStyleReferenceSnapshot: null,
      styleDensityMode,
      imagePlans: nextImagePlans,
      aPlusPlans: nextAPlusPlans,
      selectedPlanIndex: nextSelectedPlanIndex,
      selectedAPlusPlanIndex: nextSelectedAPlusPlanIndex,
    })
      .then((session) => selectStylePreset(DEFAULT_STYLE_PRESET_ID, { silent: true, persist: false })
        .then((reference) => {
          if (!reference) return
          const nextSession = {
            ...session,
            selectedStylePresetId: reference.presetId,
            selectedStyleReferenceImageId: reference.imageId,
            selectedCustomStyleReferenceId: null,
            selectedCustomStyleReferenceSnapshot: null,
            selectedUploadedStyleReferenceId: null,
            selectedUploadedStyleReferenceSnapshot: null,
            updatedAt: Date.now(),
          }
          void putAmazonPlannerSession(nextSession)
            .then(() => upsertPlannerSessionList(nextSession))
            .catch((err) => {
              showToast(`策划历史保存失败：${err instanceof Error ? err.message : String(err)}`, 'error')
            })
        }))
      .catch((err) => {
      showToast(`策划历史保存失败：${err instanceof Error ? err.message : String(err)}`, 'error')
    })
    showToast(`${sourceLabel}已生成 ${result.mode === 'aplus' ? result.aPlusPlans.length : result.plans.length} 张图片策划`, 'success')
  }

  // 返回策划结果供调用方使用（媒体单据自动编排需要直接读 plans/aPlusPlans，不依赖异步的 React 状态）
  const createAiPlan = async (): Promise<PlannerApiResult | undefined> => {
    if (plannerAbortControllerRef.current) {
      showToast('AI 策划正在进行中', 'info')
      return undefined
    }
    if (!listingText.trim()) {
      showToast('请先粘贴标题和五点描述', 'error')
      return undefined
    }
    if (inputImages.some((image) => image.status === 'pending')) {
      showToast('参考图仍在导入中，请稍候再策划', 'info')
      return undefined
    }

    if (!plannerProfile) {
      setPlannerError('未选择支持 Chat Completions 或 Responses API 的 AI 策划配置。\n\n请在设置 -> API 中创建或选择一个 Chat Completions 配置，例如 DeepSeek 文本模型；生图配置继续使用 Images API，不要把 gpt-image-2 用作策划模型。')
      showToast('AI 策划配置缺失', 'error')
      return undefined
    }
    if (plannerProfileValidation) {
      setPlannerError(`AI 策划配置「${plannerProfile.name}」不完整：${plannerProfileValidation}`)
      showToast('AI 策划配置不完整', 'error')
      return undefined
    }

    const controller = new AbortController()
    plannerAbortControllerRef.current = controller
    setIsPlanning(true)
    setPlannerError('')
    try {
      const currentMarketplaceId = marketplaceId
      const referencePayload = await prepareReferencePayloadForRequest(inputImages.map((image) => image.dataUrl), controller.signal)
      const result = await callAmazonPlannerApi({
        listingText,
        baseDraft: draft,
        profile: plannerProfile,
        referenceImageDataUrls: referencePayload.dataUrls,
        mode: plannerMode,
        marketplaceId: currentMarketplaceId,
        listingImageCount,
        aPlusType,
        aPlusModuleSpecs: aPlusSpecs,
        aPlusGenerationTier: resolutionTier,
        signal: controller.signal,
      })
      if (controller.signal.aborted) return undefined
      applyPlannerResult(result, plannerMode === 'aplus' ? 'A+ AI 策划' : 'AI 策划')
      return result
    } catch (err) {
      if (controller.signal.aborted || isAbortError(err)) return undefined
      setPlannerError(getPlannerFailureDetail(err))
      showToast('AI 策划失败，请查看详情', 'error')
      return undefined
    } finally {
      if (plannerAbortControllerRef.current === controller) {
        plannerAbortControllerRef.current = null
        setIsPlanning(false)
      }
    }
  }

  const stopAiPlan = () => {
    const controller = plannerAbortControllerRef.current
    if (!controller) return
    controller.abort()
    plannerAbortControllerRef.current = null
    setIsPlanning(false)
    showToast('AI 策划已停止', 'info')
  }

  // ==================== 媒体任务中心图片业务线：自动策划 + 生图编排（V1.1 P2/P3） ====================
  // 媒体任务中心「生成」按钮跳转过来（?media_request_id=，App.tsx 已捕获到 sessionStorage）：
  // 拉单据上下文（文案/站点/张数/分辨率/风格/参考图）→ AI 策划 → 逐张提交生图 →
  // 轮询完成后把成片 URL 回写单据「已生成」。复用工作台既有策划与生图链路，
  // 服务端关联由 upsert_tasks 从 TaskRecord.category.mediaRequestId 核验落库。

  const postMediaRequestCallback = async (
    requestId: number,
    event: 'start' | 'complete' | 'fail',
    mediaUrls?: string[],
  ) => {
    const resp = await authorizedFetch(`/api/media-requests/${requestId}/workbench-callback`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ event, ...(mediaUrls ? { media_urls: mediaUrls } : {}) }),
    })
    if (!resp.ok) {
      const detail = await resp.json().catch(() => null) as { detail?: string } | null
      throw new Error(detail?.detail || `媒体单据回调失败（HTTP ${resp.status}）`)
    }
  }

  const runMediaRequestAutoFlow = async (requestId: number) => {
    setPlannerError('')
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
    const nextDraft: AmazonPromptDraft = { ...draft, ...(brandName ? { brand: brandName } : {}) }

    // 2. 状态落到工作台 UI（用户可看见自动填入的文案/站点/参数）
    setListingText(listingTextFromOrder)
    setMarketplaceId(finalMarketplaceId)
    setResolution(nextResolution)
    setListingImageCount(nextListingImageCount)
    if (isAplus) setPlannerMode('aplus')

    // 3. 通知后端开始生成（gen_status=生成中；媒体中心显示进行中并防止他人抢占）
    await postMediaRequestCallback(requestId, 'start')

    // 4. 导入单据参考图（运营提报时上传的产品参考图；导入完成前不提交策划）
    const refImageUrls = (row.ref_images || []).filter(Boolean)
    if (refImageUrls.length) {
      showToast(`正在导入单据参考图（${refImageUrls.length} 张）…`, 'info')
      const importing = startProductImageImport(refImageUrls, {
        limit: getInputImageLimitForSettings(useStore.getState().settings),
        addInputImage: useStore.getState().addInputImage,
        getInputImages: () => useStore.getState().inputImages,
        replaceInputImage: useStore.getState().replaceInputImage,
      })
      if (importing) {
        const importResult = await importing.done
        if (importResult.failed.length) {
          showToast(`${importResult.failed.length} 张参考图导入失败，已跳过`, 'info')
        }
      }
    }

    // 5. AI 策划：显式传参调用策划 API（与手动「AI 策划」同一底层），结果落到策划面板
    const plannerProfile = getAmazonPlannerProfile(useStore.getState().settings)
    if (!plannerProfile) {
      throw new Error('未选择支持 Chat Completions 或 Responses API 的 AI 策划配置，请先在工作台设置 -> API 中配置')
    }
    const plannerValidationError = validateApiProfile(plannerProfile)
    if (plannerValidationError) throw new Error(`AI 策划配置不可用：${plannerValidationError}`)

    const usableImages = useStore.getState().inputImages.filter(
      (image) => image.dataUrl && image.status !== 'pending' && image.status !== 'error',
    )
    const flowController = new AbortController()
    const referencePayload = await prepareReferencePayloadForRequest(
      usableImages.map((image) => image.dataUrl),
      flowController.signal,
    )
    const planResult = await callAmazonPlannerApi({
      listingText: listingTextFromOrder,
      baseDraft: nextDraft,
      profile: plannerProfile,
      referenceImageDataUrls: referencePayload.dataUrls,
      mode: isAplus ? 'aplus' : 'listing',
      marketplaceId: finalMarketplaceId,
      listingImageCount: nextListingImageCount,
      aPlusType,
      aPlusModuleSpecs: aPlusSpecs,
      aPlusGenerationTier: nextResolution === '4k' ? '4K' : '2K',
      signal: flowController.signal,
    })
    applyPlannerResult(planResult, isAplus ? 'A+ 自动策划' : '自动策划', { baseDraft: nextDraft })

    // 6. 逐张构造提示词并提交生图（不经过首页输入状态，直接走 submitTaskWithInput）
    //    风格参考：单据参数带有效风格预设 id 时用它，否则用默认预设；
    //    MAIN 主图与品牌横幅不挂风格参考（与手动提交流程一致）。
    const stylePresetId = opts.style && getStylePresetById(opts.style) ? opts.style : DEFAULT_STYLE_PRESET_ID
    const styleReference = await selectStylePreset(stylePresetId, { silent: true, persist: false })
    const selectedVisualStyle = styleReference
      ? { label: styleReference.label, description: styleReference.description, palette: styleReference.palette }
      : null
    const imageLimit = getInputImageLimitForSettings(useStore.getState().settings)
    // 参考图上限：产品图优先，风格参考放不下就降级（宁缺风格不断流程）
    const allowStyleImage = Boolean(styleReference) && usableImages.length + 1 <= imageLimit
    if (styleReference && !allowStyleImage) {
      showToast(`参考图已达上限（${imageLimit} 张），本次生成不带隐藏风格参考`, 'info')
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
      for (const plan of planResult.plans) {
        const isMain = isAmazonListingMainSlot(plan.slot)
        const attached = !isMain && allowStyleImage
        submissions.push({
          apiProfileId: getHomeApiProfile(useStore.getState().settings).id,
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
            productTitle: nextDraft.productTitle || planResult.parsed.title || '',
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
          apiProfileId: getHomeApiProfile(useStore.getState().settings).id,
          prompt: isBrandBanner
            ? composeBrandBannerPrompt(basePrompt, brandName, plan.brandBannerTheme ?? 'none', plan.brandBannerSkeleton ?? '')
            : basePrompt,
          inputImages: inputImagesForTask,
          params: generationParams(plan.generationSize),
          category: {
            productTitle: nextDraft.productTitle || planResult.parsed.title || '',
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
    let failedTaskCount = 0
    for (const taskId of taskIds) {
      const record = useStore.getState().tasks.find((task) => task.id === taskId)
      if (record?.status !== 'done') {
        failedTaskCount += 1
        continue
      }
      let collected: string[] = []
      for (let attempt = 0; attempt < 2; attempt += 1) {
        try {
          const assetsResp = await authorizedFetch(`/api/ai-studio/tasks/${encodeURIComponent(taskId)}/assets`)
          if (assetsResp.ok) {
            const assetsPayload = await assetsResp.json() as { by_role?: { output?: Array<{ url?: string }> } }
            collected = (assetsPayload.by_role?.output || [])
              .map((asset) => asset?.url || '')
              .filter(Boolean)
          }
        } catch {
          /* 网络抖动：走下面的重试 */
        }
        if (collected.length) break
        if (attempt === 0) await new Promise((resolve) => setTimeout(resolve, 1500))
      }
      mediaUrls.push(...collected)
    }

    if (mediaUrls.length) {
      await postMediaRequestCallback(requestId, 'complete', mediaUrls)
      const failedNote = failedTaskCount ? `（另有 ${failedTaskCount} 张任务失败未计入）` : ''
      showToast(`已生成 ${mediaUrls.length} 张图片并回写媒体单据「已生成」${failedNote}`, 'success')
    } else {
      throw new Error(failedTaskCount
        ? `${failedTaskCount} 张生图任务全部失败，请检查图片生成 API 配置后重试`
        : '生图任务完成但未收集到成片地址')
    }
  }

  // 一次性编排入口：sessionStorage 里的 wb_media_request_id 由 App.tsx 模块加载时
  // 从 URL 捕获；读取后立即消费移除，刷新页面（URL 无参数）不会重复触发。
  useEffect(() => {
    if (mediaRequestAutoFlowStartedRef.current) return
    let raw: string | null = null
    try {
      raw = window.sessionStorage.getItem('wb_media_request_id')
    } catch {
      raw = null
    }
    const requestId = raw && /^\d+$/.test(raw) ? Number(raw) : null
    if (!requestId) return
    mediaRequestAutoFlowStartedRef.current = true
    try {
      window.sessionStorage.removeItem('wb_media_request_id')
    } catch {
      /* ignore */
    }
    showToast('正在载入媒体单据上下文并自动策划…', 'info')
    runMediaRequestAutoFlow(requestId)
      .then(() => {
        setPlannerError('')
      })
      .catch((err) => {
        const message = err instanceof Error ? err.message : String(err)
        setPlannerError(`媒体单据自动生成失败：${message}`)
        showToast(`媒体单据自动生成失败：${message}`, 'error')
        postMediaRequestCallback(requestId, 'fail').catch(() => {
          /* 回调失败不再叠加提示（单据保持「生成中」，可回媒体中心重新点生成） */
        })
      })
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])

  const changeStyleDensityMode = (mode: AmazonStyleDensityMode) => {
    setStyleDensityMode(mode)
    updateCurrentPlannerSession({ styleDensityMode: mode })
  }

  const selectPlan = (index: number) => {
    const plan = imagePlans[index]
    setSelectedPlanIndex(plan ? index : null)
    if (plan) {
      setDraft((current) => plan.kind ? { ...current, kind: plan.kind } : current)
    }
    updateCurrentPlannerSession({
      selectedPlanIndex: plan ? index : null,
      draft: toSessionDraft(plan?.kind ? { ...draft, kind: plan.kind } : draft),
    })
  }

  const selectAPlusPlan = (index: number) => {
    const plan = aPlusPlansWithSizes[index]
    setSelectedAPlusPlanIndex(plan ? index : null)
    updateCurrentPlannerSession({
      selectedAPlusPlanIndex: plan ? index : null,
    })
  }

  const selectVisiblePlan = (index: number) => {
    if (plannerMode === 'aplus') selectAPlusPlan(index)
    else selectPlan(index)
  }

  const stepVisiblePlan = (direction: -1 | 1) => {
    if (visiblePlanCount === 0 || visiblePlanIndex == null) return
    const nextIndex = Math.min(visiblePlanCount - 1, Math.max(0, visiblePlanIndex + direction))
    if (nextIndex !== visiblePlanIndex) selectVisiblePlan(nextIndex)
  }

  const changePlannerMode = (mode: AmazonPlannerMode) => {
    if (mode === plannerMode) return
    setPlannerMode(mode)
    setStylePreview(null)
    setStyleError('')
    setActionProgress({})
  }

  const changeAPlusType = (nextType: APlusContentType) => {
    setAPlusType(nextType)
    if (nextType !== aPlusType) {
      setAPlusPlans([])
      setSelectedAPlusPlanIndex(null)
      setSeriesStyleGuides((current) => ({ ...current, aplus: '' }))
      setSelectedStylePresetId(DEFAULT_STYLE_PRESET_ID)
      setSelectedStyleReference(null)
      setStylePreview(null)
      setStyleError('')
      setActionProgress({})
    }
  }

  const changeMarketplaceId = (value: string) => {
    const nextMarketplaceId = normalizeAmazonMarketplaceId(value)
    if (nextMarketplaceId === marketplaceId) return
    const clearedStyleGuides = { listing: '', aplus: '' }
    setMarketplaceId(nextMarketplaceId)
    setImagePlans([])
    setAPlusPlans([])
    setSeriesStyleGuides(clearedStyleGuides)
    setSelectedPlanIndex(null)
    setSelectedAPlusPlanIndex(null)
    setPlannerError('')
    setActionProgress({})
    updateCurrentPlannerSession({
      marketplaceId: nextMarketplaceId,
      seriesStyleGuides: clearedStyleGuides,
      imagePlans: [],
      aPlusPlans: [],
      selectedPlanIndex: null,
      selectedAPlusPlanIndex: null,
    })
  }

  const changeListingImageCount = (value: string) => {
    const nextCount = normalizeListingImageCount(value)
    setListingImageCount(nextCount)
    updateCurrentPlannerSession({ listingImageCount: nextCount })
  }

  const saveAPlusModuleSpecsByType = (nextSpecsByType: APlusModuleSpecsByType) => {
    const sessionSpecs = getAPlusModuleSpecsForSession(nextSpecsByType)
    updateCurrentPlannerSession({ aPlusModuleSpecs: sessionSpecs })
  }

  const updateCurrentAPlusModuleSpecs = (nextSpecs: AmazonAPlusModuleSpec[]) => {
    const normalizedSpecs = normalizeAPlusModuleSpecs(aPlusType, nextSpecs)
    const next = { ...aPlusModuleSpecsByType }
    if (areAPlusModuleSpecsEquivalent(normalizedSpecs, getAPlusModuleSpecs(aPlusType))) {
      delete next[aPlusType]
    } else {
      next[aPlusType] = normalizedSpecs
    }
    setAPlusModuleSpecsByType(next)
    saveAPlusModuleSpecsByType(next)
  }

  const addAPlusModuleAfter = (index: number) => {
    if (isPlanning || aPlusPlans.length > 0 || aPlusSpecs.length >= MAX_A_PLUS_MODULE_COUNT) return
    updateCurrentAPlusModuleSpecs(insertAPlusModuleSpecAfter(aPlusType, aPlusSpecs, index))
  }

  const removeAPlusModuleAt = (index: number) => {
    if (isPlanning || aPlusPlans.length > 0 || aPlusSpecs.length <= MIN_A_PLUS_MODULE_COUNT) return
    updateCurrentAPlusModuleSpecs(removeAPlusModuleSpecAt(aPlusType, aPlusSpecs, index))
  }

  const restoreDefaultAPlusModules = () => {
    if (isPlanning || aPlusPlans.length > 0 || aPlusSpecsAreDefault) return
    const next = { ...aPlusModuleSpecsByType }
    delete next[aPlusType]
    setAPlusModuleSpecsByType(next)
    saveAPlusModuleSpecsByType(next)
  }

  const clearListingPlan = () => {
    setListingText('')
    setMarketplaceId(DEFAULT_AMAZON_MARKETPLACE_ID)
    setListingImageCount(DEFAULT_LISTING_IMAGE_COUNT)
    setAPlusModuleSpecsByType({})
    setImagePlans([])
    setAPlusPlans([])
    setSeriesStyleGuides({ listing: '', aplus: '' })
    setSelectedStylePresetId(DEFAULT_STYLE_PRESET_ID)
    setSelectedStyleReference(null)
    setStyleDensityMode('rich')
    setStylePreview(null)
    setStyleError('')
    setSelectedPlanIndex(null)
    setSelectedAPlusPlanIndex(null)
    setPlannerError('')
    setCurrentPlannerSessionId(null)
    setActionProgress({})
  }

  const restorePlannerSession = async (session: AmazonPlannerSession) => {
    const restoredReferences = []
    for (const imageId of session.referenceImageIds) {
      const dataUrl = await ensureImageCached(imageId)
      if (dataUrl) restoredReferences.push({ id: imageId, dataUrl })
    }

    const nextStylePresetId = getStylePresetById(session.selectedStylePresetId)
      ? session.selectedStylePresetId!
      : DEFAULT_STYLE_PRESET_ID
    let restoredStyleReference: SelectedStyleReference | null = null
    let restoredCustomStyleReference: CustomStyleReference | null = null
    let restoredUploadedStyleReference: AmazonUploadedStyleReference | null = null
    let restoredStyleError = ''

    const sessionUploadedStyle = session.selectedUploadedStyleReferenceId
      ? uploadedStyleReferences.find((reference) => reference.id === session.selectedUploadedStyleReferenceId) ?? session.selectedUploadedStyleReferenceSnapshot ?? null
      : session.selectedUploadedStyleReferenceSnapshot ?? null
    if (sessionUploadedStyle) {
      const dataUrl = sessionUploadedStyle.imageId ? await ensureImageCached(sessionUploadedStyle.imageId) : ''
      if (dataUrl) {
        const meta = getUploadedStyleReferenceVisualMeta(sessionUploadedStyle)
        restoredUploadedStyleReference = sessionUploadedStyle
        restoredStyleReference = {
          source: 'uploaded',
          presetId: null,
          customStyleReferenceId: null,
          uploadedStyleReferenceId: sessionUploadedStyle.id,
          imageId: sessionUploadedStyle.imageId,
          dataUrl,
          label: meta.label,
          description: meta.description,
          palette: meta.palette,
        }
        setUploadedStyleImageDataUrls((current) => ({ ...current, [sessionUploadedStyle.id]: dataUrl }))
      } else {
        restoredStyleError = '历史中的用户模板图不存在，已切换为默认风格参考。'
      }
    }

    const sessionCustomStyle = session.selectedCustomStyleReferenceId
      ? customStyleReferences.find((style) => style.id === session.selectedCustomStyleReferenceId) ?? session.selectedCustomStyleReferenceSnapshot ?? null
      : session.selectedCustomStyleReferenceSnapshot ?? null
    if (!restoredStyleReference && sessionCustomStyle) {
      try {
        let customStyle = sessionCustomStyle
        let dataUrl = customStyle.imageId ? await ensureImageCached(customStyle.imageId) : ''
        if (!dataUrl) {
          const rendered = await ensureCustomStyleReferenceImageStored(customStyle.editState)
          customStyle = {
            ...customStyle,
            editState: rendered.editState,
            imageId: rendered.imageId,
            updatedAt: Date.now(),
          }
          dataUrl = rendered.dataUrl
          if (customStyleReferences.some((style) => style.id === customStyle.id)) {
            setSettings({
              customStyleReferences: customStyleReferences.map((style) =>
                style.id === customStyle.id ? customStyle : style,
              ),
            })
          }
        }
        const meta = getCustomStyleReferenceVisualMeta(customStyle)
        restoredCustomStyleReference = customStyle
        restoredStyleReference = {
          source: 'custom',
          presetId: customStyle.basePresetId ?? null,
          customStyleReferenceId: customStyle.id,
          uploadedStyleReferenceId: null,
          imageId: customStyle.imageId,
          dataUrl,
          label: meta.label,
          description: meta.description,
          palette: meta.palette,
        }
      } catch (err) {
        restoredStyleError = `历史中的自定义风格恢复失败：${err instanceof Error ? err.message : String(err)}`
      }
    }

    if (!restoredStyleReference && session.selectedStyleReferenceImageId) {
      const dataUrl = await ensureImageCached(session.selectedStyleReferenceImageId)
      if (dataUrl) {
        const preset = getStylePresetById(nextStylePresetId)
        restoredStyleReference = {
          source: 'preset',
          presetId: preset?.id ?? null,
          customStyleReferenceId: null,
          uploadedStyleReferenceId: null,
          imageId: session.selectedStyleReferenceImageId,
          dataUrl,
          label: preset?.label ?? '历史风格',
          description: preset?.description ?? '从策划历史恢复的隐藏风格参考。',
          palette: preset?.palette ?? [],
        }
      }
    }

    if (!restoredStyleReference && session.selectedStyleIndex != null) {
      const legacyStyle = session.styleImages.find((image) => image.candidateIndex === session.selectedStyleIndex)
      if (legacyStyle?.imageId) {
        const dataUrl = await ensureImageCached(legacyStyle.imageId)
        if (dataUrl) {
          const legacyCandidate = session.styleCandidates[session.selectedStyleIndex]
          restoredStyleReference = {
            source: 'custom',
            presetId: null,
            customStyleReferenceId: null,
            uploadedStyleReferenceId: null,
            imageId: legacyStyle.imageId,
            dataUrl,
            label: legacyCandidate?.label || '历史风格板',
            description: legacyCandidate?.description || '从旧版策划历史恢复的隐藏风格参考。',
            palette: [],
          }
        } else {
          restoredStyleError = '历史中的风格板图片不存在，已切换为默认风格参考。'
        }
      }
    }

    if (!restoredStyleReference && nextStylePresetId) {
      try {
        const result = await ensureStylePresetImageStored(nextStylePresetId)
        restoredStyleReference = {
          source: 'preset',
          presetId: nextStylePresetId,
          customStyleReferenceId: null,
          uploadedStyleReferenceId: null,
          imageId: result.imageId,
          dataUrl: result.dataUrl,
          label: result.preset.label,
          description: result.preset.description,
          palette: result.preset.palette,
        }
      } catch (err) {
        restoredStyleError = err instanceof Error ? err.message : String(err)
      }
    }

    const restoredAPlusModuleSpecsByType = getSessionAPlusModuleSpecsByType(session)
    const restoredMarketplaceId = getSessionMarketplaceId(session)
    setPlannerMode(session.mode)
    setMarketplaceId(restoredMarketplaceId)
    setAPlusType(session.aPlusType)
    setResolution(session.resolution)
    setListingImageCount(getSessionListingImageCount(session))
    setAPlusModuleSpecsByType(restoredAPlusModuleSpecsByType)
    setListingText(session.listingText)
    setInputImages(restoredReferences)
    setDraft(fromSessionDraft(session.draft))
    setSeriesStyleGuides(session.seriesStyleGuides)
    setSelectedStylePresetId(restoredStyleReference ? restoredStyleReference.presetId : nextStylePresetId)
    setSelectedStyleReference(restoredStyleReference)
    setStyleDensityMode(restoredCustomStyleReference?.editState.density ?? session.styleDensityMode ?? 'rich')
    setStylePreview(null)
    setImagePlans(session.imagePlans as AmazonImagePlan[])
    setAPlusPlans(session.aPlusPlans as AmazonAPlusPlan[])
    setSelectedPlanIndex(session.selectedPlanIndex != null && session.imagePlans[session.selectedPlanIndex] ? session.selectedPlanIndex : null)
    setSelectedAPlusPlanIndex(session.selectedAPlusPlanIndex != null && session.aPlusPlans[session.selectedAPlusPlanIndex] ? session.selectedAPlusPlanIndex : null)
    setPlannerError('')
    setStyleError(restoredStyleError)
    setCurrentPlannerSessionId(session.id)
    setShowPlannerHistory(false)
    setActionProgress({})
    const restoredSession = {
      ...session,
      marketplaceId: restoredMarketplaceId,
      listingImageCount: getSessionListingImageCount(session),
      aPlusModuleSpecs: getAPlusModuleSpecsForSession(restoredAPlusModuleSpecsByType),
      selectedStylePresetId: restoredStyleReference ? restoredStyleReference.presetId : nextStylePresetId,
      selectedStyleReferenceImageId: restoredStyleReference?.imageId ?? null,
      selectedCustomStyleReferenceId: restoredCustomStyleReference?.id ?? null,
      selectedCustomStyleReferenceSnapshot: restoredCustomStyleReference,
      selectedUploadedStyleReferenceId: restoredUploadedStyleReference?.id ?? null,
      selectedUploadedStyleReferenceSnapshot: restoredUploadedStyleReference,
      styleDensityMode: restoredCustomStyleReference?.editState.density ?? session.styleDensityMode ?? 'rich',
      updatedAt: Date.now(),
    }
    void putAmazonPlannerSession(restoredSession)
      .then(() => upsertPlannerSessionList(restoredSession))
      .catch((err) => {
        showToast(`策划历史保存失败：${err instanceof Error ? err.message : String(err)}`, 'error')
      })
    showToast('策划历史已恢复', 'success')
  }

  const removePlannerSession = async (sessionId: string) => {
    try {
      await deleteAmazonPlannerSession(sessionId)
      setPlannerSessions((current) => current.filter((session) => session.id !== sessionId))
      if (currentPlannerSessionId === sessionId) setCurrentPlannerSessionId(null)
      showToast('策划历史已删除', 'success')
    } catch (err) {
      showToast(`策划历史删除失败：${err instanceof Error ? err.message : String(err)}`, 'error')
    }
  }

  const copyPlannerError = async () => {
    try {
      await navigator.clipboard.writeText(plannerError)
      showToast('错误详情已复制', 'success')
    } catch {
      showToast('复制错误详情失败', 'error')
    }
  }

  const handleFiles = async (files: FileList | File[]) => {
    const accepted = Array.from(files).filter((file) => file.type.startsWith('image/'))
    if (accepted.length === 0) {
      showToast('请选择图片文件', 'error')
      return
    }

    const currentCount = useStore.getState().inputImages.length
    if (currentCount >= inputImageLimit) {
      showToast(`参考图数量已达上限（${inputImageLimit} 张），无法继续添加`, 'error')
      return
    }

    const remaining = inputImageLimit - currentCount
    const toAdd = accepted.slice(0, remaining)
    const discarded = accepted.length - toAdd.length

    try {
      for (const file of toAdd) {
        await addImageFromFile(file)
      }

      const added = useStore.getState().inputImages.length - currentCount
      updateCurrentPlannerSession({
        referenceImageIds: useStore.getState().inputImages.map((image) => image.id),
      })
      if (discarded > 0) {
        showToast(
          added > 0
            ? `已上传 ${added} 张参考图，已达上限 ${inputImageLimit} 张，${discarded} 张被丢弃`
            : `已达上限 ${inputImageLimit} 张，${discarded} 张图片被丢弃`,
          added > 0 ? 'success' : 'error',
        )
        return
      }

      showToast(added > 0 ? `已上传 ${added} 张参考图` : '参考图已存在', added > 0 ? 'success' : 'info')
    } catch (err) {
      showToast(`参考图上传失败：${err instanceof Error ? err.message : String(err)}`, 'error')
    }
  }

  const handleFileUpload = async (event: ChangeEvent<HTMLInputElement>) => {
    await handleFiles(event.target.files || [])
    event.target.value = ''
  }

  return (
    <>
    {styleEditor && (
      <StyleReferenceEditorModal
        title={styleEditor.title}
        initialState={styleEditor.initialState}
        saving={isSavingStyleEditor}
        onClose={() => setStyleEditor(null)}
        onSave={(state) => void saveStyleEditor(state)}
      />
    )}
    <section data-no-drag-select className="ios-surface mt-6 overflow-hidden">
      <div className="border-b border-[hsl(var(--separator))] px-4 py-4 sm:px-5">
        <div className="flex flex-col gap-4 lg:flex-row lg:items-center lg:justify-between">
          <div>
            <div className="flex flex-wrap items-center gap-2 text-xs text-gray-500 dark:text-gray-400">
              <span>{isAliyunQwenProvider ? 'Qwen-Image 3.0 Pro' : 'OpenAI gpt-image-2'}</span>
              <span className="h-1 w-1 rounded-full bg-gray-300 dark:bg-gray-600" />
              <span>2K / 4K</span>
              <span className="h-1 w-1 rounded-full bg-gray-300 dark:bg-gray-600" />
              <span>主图、附图与 A+ 策划</span>
            </div>
            <div className="ios-segmented mt-3">
              {([
                ['listing', 'Listing 图'],
                ['aplus', 'A+ 图'],
              ] as const).map(([mode, label]) => (
                <button
                  key={mode}
                  type="button"
                  onClick={() => changePlannerMode(mode)}
                  data-active={plannerMode === mode}
                  className={`ios-segment h-8 px-3 text-sm font-medium ${plannerMode === mode ? 'text-gray-900 dark:text-white' : 'text-gray-500 hover:text-gray-800 dark:hover:text-gray-200'}`}
                >
                  {label}
                </button>
              ))}
            </div>
          </div>
          <div className="flex flex-wrap items-center gap-2">
            <label className="inline-flex h-10 items-center gap-2 rounded-[var(--ios-radius-md)] bg-[hsl(var(--muted))] px-3 text-sm font-medium text-gray-600 dark:text-gray-300">
              <span className="text-xs text-gray-400 dark:text-gray-500">目标站点</span>
              <select
                value={marketplaceId}
                onChange={(event) => changeMarketplaceId(event.target.value)}
                className="h-7 bg-transparent px-2 text-sm font-semibold text-gray-900 dark:text-gray-100"
              >
                {AMAZON_MARKETPLACES.map((item) => (
                  <option key={item.id} value={item.id}>{item.label}</option>
                ))}
              </select>
            </label>
            {plannerMode === 'listing' && (
              <label className="inline-flex h-10 items-center gap-2 rounded-[var(--ios-radius-md)] bg-[hsl(var(--muted))] px-3 text-sm font-medium text-gray-600 dark:text-gray-300">
                <span className="text-xs text-gray-400 dark:text-gray-500">图片数</span>
                <select
                  value={listingImageCount}
                  onChange={(event) => changeListingImageCount(event.target.value)}
                  className="h-7 bg-transparent px-2 text-sm font-semibold text-gray-900 dark:text-gray-100"
                >
                  {LISTING_IMAGE_COUNT_OPTIONS.map((count) => (
                    <option key={count} value={count}>{count} 张</option>
                  ))}
                </select>
              </label>
            )}
            <div className="ios-segmented">
              {(['2k', '4k'] as const).map((item) => (
                <button
                  key={item}
                  type="button"
                  onClick={() => setResolution(item)}
                  data-active={resolution === item}
                  className={`ios-segment h-8 min-w-14 px-3 text-sm font-medium ${resolution === item ? 'text-gray-900 dark:text-white' : 'text-gray-500 hover:text-gray-800 dark:hover:text-gray-200'}`}
                >
                  {item.toUpperCase()}
                </button>
              ))}
            </div>
            <button
              type="button"
              onClick={() => setShowPlannerHistory((value) => !value)}
              className={`ios-button inline-flex h-10 items-center gap-2 px-3 text-sm font-medium ${showPlannerHistory ? 'ios-button-tinted' : 'bg-[hsl(var(--muted))] text-gray-700 dark:text-gray-200'}`}
            >
              <HistoryIcon className="h-4 w-4" />
              策划历史
              {plannerSessions.length > 0 && (
                <span className="rounded-full bg-gray-100 px-1.5 py-0.5 text-[10px] font-semibold text-gray-500 dark:bg-white/[0.08] dark:text-gray-300">
                  {plannerSessions.length}
                </span>
              )}
            </button>
          </div>
        </div>
        {showPlannerHistory && (
          <div className="ios-material mt-4 p-3">
            <div className="mb-2 flex items-center justify-between gap-2">
              <div>
                <div className="text-sm font-semibold text-gray-800 dark:text-gray-100">策划历史</div>
                <div className="mt-0.5 text-xs text-gray-500 dark:text-gray-400">
                  保存在服务器上，换电脑登录同一账号也能恢复；恢复后会带回 Listing、策划卡片和已选风格参考。
                </div>
              </div>
              <button
                type="button"
                onClick={() => setShowPlannerHistory(false)}
                className="rounded-lg px-2 py-1 text-xs font-medium text-gray-500 transition hover:bg-gray-100 hover:text-gray-800 dark:text-gray-400 dark:hover:bg-white/[0.06] dark:hover:text-gray-200"
              >
                收起
              </button>
            </div>
            {plannerSessions.length > 0 ? (
              <>
                <div className="grid gap-2 sm:grid-cols-2 xl:grid-cols-3">
                  {plannerSessions.map((session) => (
                    <div key={session.id} className="ios-card p-3">
                      <div className="flex items-start justify-between gap-2">
                        <div className="min-w-0">
                          <div className="truncate text-sm font-semibold text-gray-900 dark:text-gray-100">{session.title}</div>
                          <div className="mt-1 flex flex-wrap items-center gap-1.5 text-[11px] text-gray-500 dark:text-gray-400">
                            {session._owner && (
                              <span
                                className="inline-flex items-center gap-0.5 rounded bg-amber-50 px-1 py-0.5 font-medium text-amber-700 dark:bg-amber-500/10 dark:text-amber-400"
                                title={`由 ${session._owner} 创建`}
                              >
                                <svg className="h-3 w-3 flex-shrink-0" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                                  <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M16 7a4 4 0 11-8 0 4 4 0 018 0zM12 14a7 7 0 00-7 7h14a7 7 0 00-7-7z" />
                                </svg>
                                {session._owner}
                              </span>
                            )}
                            <span>{session.mode === 'aplus' ? 'A+ 图' : 'Listing 图'}</span>
                            <span>·</span>
                            <span>{getAmazonMarketplaceLabel(getSessionMarketplaceId(session))}</span>
                            <span>·</span>
                            <span>{session.mode === 'aplus'
                              ? getAPlusContentTypeLabel(session.aPlusType as APlusContentType)
                              : `${session.plannedCount ?? 0} 张`}</span>
                            <span>·</span>
                            <span>{formatPlannerSessionTime(session.updatedAt)}</span>
                          </div>
                        </div>
                        {currentPlannerSessionId === session.id && (
                          <span className="shrink-0 rounded bg-blue-600 px-1.5 py-0.5 text-[10px] font-bold text-white">当前</span>
                        )}
                      </div>
                      <div className="mt-2 line-clamp-2 text-xs leading-relaxed text-gray-500 dark:text-gray-400">
                        {session.listingPreview || '无 Listing 文本'}
                      </div>
                      <div className="mt-3 flex items-center justify-end gap-2">
                        <button
                          type="button"
                          onClick={() => {
                            void (async () => {
                              try {
                                // 摘要不含正文：点「恢复」才拉完整策划内容
                                const full = plannerDetailCache.current[session.id]
                                  ?? (await getAmazonPlannerSession(session.id))
                                plannerDetailCache.current[session.id] = full
                                await restorePlannerSession(full)
                              } catch (err) {
                                showToast(`策划历史恢复失败：${err instanceof Error ? err.message : String(err)}`, 'error')
                              }
                            })()
                          }}
                          className="inline-flex h-8 items-center rounded-lg bg-gray-900 px-3 text-xs font-semibold text-white transition hover:bg-gray-700 dark:bg-white dark:text-gray-950 dark:hover:bg-gray-200"
                        >
                          恢复
                        </button>
                        <button
                          type="button"
                          onClick={() => void removePlannerSession(session.id)}
                          className="inline-flex h-8 items-center rounded-lg px-2 text-xs font-medium text-red-600 transition hover:bg-red-50 dark:text-red-300 dark:hover:bg-red-400/10"
                        >
                          删除
                        </button>
                      </div>
                    </div>
                  ))}
                </div>
                {/* 分页：每页 6 */}
                {plannerTotal > PLANNER_PAGE_SIZE && (
                  <div className="mt-3 flex items-center justify-center gap-2 text-xs">
                    <button
                      type="button"
                      disabled={plannerPage <= 1 || plannerLoading}
                      onClick={() => void loadPlannerPage(plannerPage - 1)}
                      className={`rounded-lg px-2.5 py-1.5 font-medium ${
                        plannerPage <= 1 || plannerLoading
                          ? 'cursor-not-allowed bg-gray-100 text-gray-300 dark:bg-white/[0.04] dark:text-gray-600'
                          : 'bg-[hsl(var(--muted))] text-gray-700 dark:text-gray-200'
                      }`}
                    >
                      上一页
                    </button>
                    <span className="text-gray-600 dark:text-gray-300">
                      第 {plannerPage} / {Math.max(1, Math.ceil(plannerTotal / PLANNER_PAGE_SIZE))} 页 · 共 {plannerTotal} 条
                    </span>
                    <button
                      type="button"
                      disabled={plannerPage >= Math.ceil(plannerTotal / PLANNER_PAGE_SIZE) || plannerLoading}
                      onClick={() => void loadPlannerPage(plannerPage + 1)}
                      className={`rounded-lg px-2.5 py-1.5 font-medium ${
                        plannerPage >= Math.ceil(plannerTotal / PLANNER_PAGE_SIZE) || plannerLoading
                          ? 'cursor-not-allowed bg-gray-100 text-gray-300 dark:bg-white/[0.04] dark:text-gray-600'
                          : 'bg-[hsl(var(--muted))] text-gray-700 dark:text-gray-200'
                      }`}
                    >
                      下一页
                    </button>
                  </div>
                )}
              </>
            ) : (
              <div className="rounded-lg border border-dashed border-gray-200 bg-white px-3 py-4 text-center text-xs text-gray-500 dark:border-white/[0.08] dark:bg-gray-900 dark:text-gray-400">
                暂无策划历史。AI 策划成功后会自动保存。
              </div>
            )}
          </div>
        )}
      </div>

      <div className="grid gap-0 lg:grid-cols-[minmax(0,1.1fr)_minmax(360px,0.9fr)]">
        <div className="border-b border-[hsl(var(--separator))] p-4 sm:p-5 lg:border-b-0 lg:border-r lg:border-[hsl(var(--separator))]">
          <div className={`ios-group p-4 ${getGuidePanelClass(plannerGuideActive)}`}>
            <div className="flex flex-col gap-2 sm:flex-row sm:items-start sm:justify-between">
              <div>
                <div className="text-sm font-semibold text-gray-800 dark:text-gray-100">
                  {plannerMode === 'aplus' ? 'A+ 图片策划' : 'Listing 智能策划'}
                </div>
                <div className="mt-0.5 text-xs text-gray-500 dark:text-gray-400">
                  {plannerMode === 'aplus'
                    ? `面向${marketplace.label}，生成普通A+ / 标准A+ / 高级A+ / 手机A+模块编排、英文生图提示词和${marketplace.copyLanguage}文案。`
                    : `面向${marketplace.label}，生成 ${listingSlotRange} 的逐张方案、英文生图提示词和${marketplace.copyLanguage}图片文案。`}
                </div>
              </div>
              <div className="rounded-lg bg-gray-100 px-2 py-1 text-[11px] font-medium text-gray-500 dark:bg-white/[0.06] dark:text-gray-400">
                双配置
              </div>
            </div>
            {plannerGuideActive && (
              <div className={`${GUIDE_HINT_CLASS} mt-3`}>
                {guideState.message}
              </div>
            )}
            {plannerMode === 'aplus' && (
              <div className="ios-segmented mt-3">
                {([
                  ['standard-large', '普通A+'],
                  ['standard', '标准A+'],
                  ['premium', '高级A+'],
                  ['mobile', '手机A+'],
                ] as const).map(([type, label]) => (
                  <button
                    key={type}
                    type="button"
                    onClick={() => changeAPlusType(type)}
                    data-active={aPlusType === type}
                    className={`ios-segment h-8 px-3 text-sm font-medium ${aPlusType === type ? 'text-gray-900 dark:text-white' : 'text-gray-500 hover:text-gray-800 dark:hover:text-gray-200'}`}
                  >
                    {label}
                  </button>
                ))}
              </div>
            )}
            {/* 不再给输入框外层加引导 ring：聚焦时输入框自带 3px 光晕，两层会叠成「双框」 */}
            <label className="mt-3 block rounded-xl">
              <span className={LABEL_CLASS}>{plannerMode === 'aplus' ? '标题 / 五点描述 / 品牌说明' : '标题 / 五点描述'}</span>
              <textarea
                value={listingText}
                onChange={(event) => setListingText(event.target.value)}
                className={`${FIELD_CLASS} min-h-[138px] resize-y`}
                placeholder={plannerMode === 'aplus'
                  ? 'Title: ...\n\nAbout this item\n- Bullet 1...\n- Bullet 2...\n\nBrand story / tone: ...'
                  : 'Title: ...\n\nAbout this item\n- Bullet 1...\n- Bullet 2...\n- Bullet 3...\n- Bullet 4...\n- Bullet 5...'}
              />
            </label>
            <div className="mt-3 grid gap-3 sm:grid-cols-[minmax(0,1fr)_auto] sm:items-end">
              <div className={`rounded-[var(--ios-radius-md)] px-3 py-2 ${guideState.target === 'planner-api' ? 'bg-[hsl(var(--ios-blue-tint))] text-[hsl(var(--primary))] ring-2 ring-[hsl(var(--primary)/0.18)]' : plannerProfile && !plannerProfileValidation ? 'bg-emerald-50 text-emerald-800 dark:bg-emerald-400/10 dark:text-emerald-200' : 'bg-amber-50 text-amber-800 dark:bg-amber-400/10 dark:text-amber-200'}`}>
                <div className="text-xs font-semibold">AI 策划配置</div>
                <div className="mt-1 text-xs leading-relaxed">
                  {plannerProfile ? `${plannerProfile.name} · ${plannerProfile.model} · ${plannerApiLabel}` : '未配置，请在设置中选择一个 Chat Completions 策划配置'}
                  {plannerProfileValidation ? `（${plannerProfileValidation}）` : ''}
                </div>
              </div>
              <div className={`flex flex-wrap items-center gap-2 rounded-xl transition sm:justify-end ${getGuideFocusClass(guideState.target === 'planner-action')}`}>
                <button
                  type="button"
                  onClick={createAiPlan}
                  disabled={isPlanning || Boolean(plannerProfileValidation)}
                  className={`ios-button h-10 px-4 text-sm font-semibold ${isPlanning ? 'cursor-wait bg-gray-400 text-white' : plannerProfileValidation ? 'cursor-not-allowed bg-gray-300 text-white dark:bg-white/[0.12]' : 'ios-button-filled'} ${guideState.target === 'planner-action' ? 'ring-2 ring-[hsl(var(--primary)/0.25)] ring-offset-2 ring-offset-white dark:ring-offset-gray-950' : ''}`}
                >
                  {isPlanning ? '策划中...' : plannerMode === 'aplus' ? 'AI策划A+' : 'AI策划'}
                </button>
                {isPlanning && (
                  <button
                    type="button"
                    onClick={stopAiPlan}
                    className="inline-flex h-10 items-center gap-1.5 rounded-xl border border-red-200 bg-white px-3 text-sm font-semibold text-red-600 transition hover:bg-red-50 dark:border-red-400/20 dark:bg-gray-900 dark:text-red-300 dark:hover:bg-red-400/10"
                  >
                    <CloseIcon className="h-4 w-4" />
                    停止
                  </button>
                )}
                {(listingText.trim() || imagePlans.length > 0 || aPlusPlans.length > 0) && (
                  <button
                    type="button"
                    onClick={clearListingPlan}
                    className="inline-flex h-10 items-center rounded-xl px-3 text-sm font-medium text-gray-500 transition hover:bg-gray-100 hover:text-gray-800 dark:text-gray-400 dark:hover:bg-white/[0.06] dark:hover:text-gray-200"
                  >
                    清空
                  </button>
                )}
              </div>
            </div>
            <div className="mt-3 rounded-[var(--ios-radius-md)] bg-[hsl(var(--ios-blue-tint))] px-3 py-2 text-xs leading-relaxed text-[hsl(var(--primary))]">
              {isAdmin ? 'AI策划使用设置中的策划配置，生图配置保持不变。' : 'AI 策划使用管理员配置好的模型设置，如需调整请联系管理员。'}
            </div>
            {plannerUsesOfficialDeepSeek && (
              <div className="mt-3 rounded-lg border border-amber-200 bg-amber-50 px-3 py-2 text-xs leading-relaxed text-amber-800 dark:border-amber-400/25 dark:bg-amber-400/10 dark:text-amber-100">
                {DEEPSEEK_PLANNER_NOTICE}
              </div>
            )}
            {plannerError && (
              <div className="mt-3 rounded-lg border border-red-200 bg-red-50 px-3 py-2 text-xs leading-relaxed text-red-800 dark:border-red-400/20 dark:bg-red-400/10 dark:text-red-200">
                <div className="mb-2 flex items-center justify-between gap-2">
                  <span className="font-semibold">AI 策划失败详情</span>
                  <button
                    type="button"
                    onClick={copyPlannerError}
                    className="rounded-md px-2 py-1 text-[11px] font-medium text-red-700 transition hover:bg-red-100 dark:text-red-200 dark:hover:bg-red-400/10"
                  >
                    复制错误
                  </button>
                </div>
                <pre className="max-h-48 overflow-auto whitespace-pre-wrap break-words font-mono text-[11px] leading-relaxed">{plannerError}</pre>
              </div>
            )}
          </div>

          <div className="ios-group mt-5 p-4">
            <div className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
              <div>
                <div className="text-sm font-semibold text-gray-800 dark:text-gray-100">参考图</div>
                <div className="mt-0.5 text-xs text-gray-500 dark:text-gray-400">
                  {inputImages.length > 0
                    ? `${inputImages.length}/${inputImageLimit} 张产品参考图${usesStyleReferenceForActivePlan ? `；正式生成时另附 1 张隐藏风格参考图（实际 ${effectiveReferenceCount}/${inputImageLimit}）` : '，将随生成请求一起发送'}`
                    : usesStyleReferenceForActivePlan
                      ? `未上传产品参考图；正式生成时会附 1 张隐藏风格参考图`
                      : '建议上传产品实拍、包装或结构参考图'}
                </div>
              </div>
              <div className="flex flex-wrap items-center gap-2">
                <button
                  type="button"
                  onClick={() => !atImageLimit && fileInputRef.current?.click()}
                  disabled={atImageLimit}
                  className={`ios-button h-9 gap-2 px-3 text-sm font-medium ${atImageLimit ? 'cursor-not-allowed bg-gray-200 text-gray-400 dark:bg-white/[0.04] dark:text-gray-500' : 'bg-[hsl(var(--muted))] text-gray-700 dark:text-gray-200'}`}
                >
                  <PlusIcon className="h-4 w-4" />
                  上传参考图
                </button>
                <button
                  type="button"
                  onClick={() => !atImageLimit && setShowProductPicker(true)}
                  disabled={atImageLimit}
                  className={`ios-button h-9 gap-2 px-3 text-sm font-medium ${atImageLimit ? 'cursor-not-allowed bg-gray-200 text-gray-400 dark:bg-white/[0.04] dark:text-gray-500' : 'bg-[hsl(var(--muted))] text-gray-700 dark:text-gray-200'}`}
                >
                  <svg className="h-4 w-4" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                    <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M20 7l-8-4-8 4m16 0l-8 4m8-4v10l-8 4m0-10L4 7m8 4v10M4 7v10l8 4" />
                  </svg>
                  产品库选图
                </button>
                <button
                  type="button"
                  onClick={() => !atImageLimit && cameraInputRef.current?.click()}
                  disabled={atImageLimit}
                  className={`inline-flex h-9 items-center gap-2 rounded-lg px-3 text-sm font-medium transition sm:hidden ${atImageLimit ? 'cursor-not-allowed bg-gray-200 text-gray-400 dark:bg-white/[0.04] dark:text-gray-500' : 'bg-white text-gray-700 shadow-sm hover:bg-gray-100 dark:bg-gray-900 dark:text-gray-200 dark:hover:bg-white/[0.06]'}`}
                >
                  <PhotoIcon className="h-4 w-4" />
                  拍照
                </button>
                {inputImages.length > 0 && (
                  <button
                    type="button"
                    onClick={() => {
                      clearInputImages()
                      updateCurrentPlannerSession({ referenceImageIds: [] })
                    }}
                    className="inline-flex h-9 items-center gap-2 rounded-lg border border-red-200 bg-white px-3 text-sm font-medium text-red-600 transition hover:bg-red-50 dark:border-red-400/20 dark:bg-gray-900 dark:text-red-300 dark:hover:bg-red-400/10"
                  >
                    <TrashIcon className="h-4 w-4" />
                    清空
                  </button>
                )}
              </div>
              <ProductLibraryPicker
                open={showProductPicker}
                remainingSlots={Math.max(0, inputImageLimit - inputImages.length)}
                onClose={() => setShowProductPicker(false)}
                onConfirm={handleImportProductImages}
              />
            </div>

            {(isPreparingReferencePayload || referencePayloadNotice) && (
              <div className={`mt-3 rounded-lg border px-3 py-2 text-xs leading-relaxed ${isPreparingReferencePayload ? 'border-blue-200 bg-blue-50 text-blue-800 dark:border-blue-400/20 dark:bg-blue-400/10 dark:text-blue-200' : 'border-emerald-200 bg-emerald-50 text-emerald-800 dark:border-emerald-400/20 dark:bg-emerald-400/10 dark:text-emerald-200'}`}>
                {isPreparingReferencePayload ? '正在压缩参考图...' : referencePayloadNotice}
              </div>
            )}
            {inputImages.length > 0 ? (
              <div className="mt-3 grid grid-cols-[repeat(auto-fill,minmax(64px,1fr))] gap-2 sm:grid-cols-[repeat(auto-fill,72px)]">
                {inputImages.map((image, index) => {
                  return (
                  <div key={image.id} className="group relative aspect-square overflow-hidden rounded-xl border border-gray-200 bg-white shadow-sm dark:border-white/[0.08] dark:bg-gray-900">
                    {image.status ? (
                      <InputImageThumbState image={image} className="h-full w-full" />
                    ) : (
                    <ReferenceThumbImage image={image} alt={`参考图 ${index + 1}`} />
                    )}
                    <span className="absolute bottom-1 left-1 flex h-5 min-w-5 items-center justify-center rounded-full bg-black/60 px-1.5 text-[10px] font-semibold text-white">
                      {index + 1}
                    </span>
                    <button
                      type="button"
                      onClick={() => {
                        const nextReferenceImageIds = inputImages.filter((_, imageIndex) => imageIndex !== index).map((item) => item.id)
                        removeInputImage(index)
                        updateCurrentPlannerSession({ referenceImageIds: nextReferenceImageIds })
                      }}
                      className="absolute right-1 top-1 flex h-6 w-6 items-center justify-center rounded-full bg-black/55 text-white opacity-100 transition hover:bg-red-500 sm:opacity-0 sm:group-hover:opacity-100"
                      aria-label={`删除参考图 ${index + 1}`}
                    >
                      <svg className="h-3.5 w-3.5" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                        <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2.5} d="M6 18L18 6M6 6l12 12" />
                      </svg>
                    </button>
                  </div>
                  )
                })}
              </div>
            ) : (
              <button
                type="button"
                onClick={() => fileInputRef.current?.click()}
                className="mt-3 flex min-h-[96px] w-full flex-col items-center justify-center rounded-[var(--ios-radius-md)] bg-[hsl(var(--muted)/0.72)] text-center transition-colors hover:bg-[hsl(var(--ios-blue-tint))]"
              >
                <PhotoIcon className="h-5 w-5 text-gray-400" />
                <span className="mt-2 text-sm font-medium text-gray-700 dark:text-gray-200">上传产品参考图</span>
                <span className="mt-1 text-xs text-gray-400">支持多选、拖到底部输入栏或直接在这里选择文件</span>
              </button>
            )}

            {atImageLimit && (
              <div className="mt-3 rounded-lg border border-amber-200 bg-amber-50 px-3 py-2 text-xs text-amber-800 dark:border-amber-400/20 dark:bg-amber-400/10 dark:text-amber-200">
                参考图数量已达上限（{inputImageLimit} 张），请删除不需要的图片后再上传。
              </div>
            )}

            <input ref={fileInputRef} type="file" accept="image/*" multiple className="hidden" onChange={handleFileUpload} />
            <input ref={cameraInputRef} type="file" accept="image/*" capture="environment" className="hidden" onChange={handleFileUpload} />
          </div>

          <div className="mt-5 space-y-5">
            <section>
              <div className="ios-group-title">Product Profile</div>
              <div className="ios-group grid gap-px bg-[hsl(var(--separator))] md:grid-cols-2">
                {([
                  ['productTitle', '商品标题', '例：Stainless Steel Insulated Travel Mug'],
                  ['category', '类目', '例：Kitchen / Sports / Home'],
                  ['brand', '品牌 / 型号', '只填商品真实品牌或型号'],
                  ['color', '颜色', '例：matte black'],
                  ['material', '材质 / 表面工艺', '例：304 stainless steel, silicone lid'],
                  ['audience', '目标人群', '例：commuters, office workers'],
                ] as const).map(([field, label, placeholder]) => (
                  <label
                    key={field}
                    className={`ios-group-row bg-[hsl(var(--surface))] ${field === 'productTitle' ? 'md:col-span-2' : ''}`}
                  >
                    <span className={LABEL_CLASS}>{label}</span>
                    <input
                      ref={field === 'brand' ? brandInputRef : undefined}
                      value={draft[field]}
                      onChange={(event) => setDraft((current) => updateDraft(current, field, event.target.value))}
                      className={FIELD_CLASS}
                      placeholder={field === 'brand' && hasBrandBannerModule ? '品牌横幅必填：逐字使用真实品牌名' : placeholder}
                    />
                  </label>
                ))}
              </div>
            </section>

            <section>
              <div className="ios-group-title">Selling Story</div>
              <div className="ios-group grid gap-px bg-[hsl(var(--separator))] md:grid-cols-2">
                <label className="ios-group-row bg-[hsl(var(--surface))] md:col-span-2">
                  <span className={LABEL_CLASS}>卖点</span>
                  <textarea
                    value={draft.sellingPoints}
                    onChange={(event) => setDraft((current) => updateDraft(current, 'sellingPoints', event.target.value))}
                    className={`${FIELD_CLASS} min-h-[86px] resize-y`}
                    placeholder="一行一个卖点，或用分号分隔"
                  />
                </label>
                <label className="ios-group-row bg-[hsl(var(--surface))]">
                  <span className={LABEL_CLASS}>包装清单</span>
                  <textarea
                    value={draft.packageIncludes}
                    onChange={(event) => setDraft((current) => updateDraft(current, 'packageIncludes', event.target.value))}
                    className={`${FIELD_CLASS} min-h-[76px] resize-y`}
                    placeholder="例：1 mug, 1 lid, 1 straw"
                  />
                </label>
                <label className="ios-group-row bg-[hsl(var(--surface))]">
                  <span className={LABEL_CLASS}>场景 / 构图</span>
                  <textarea
                    value={draft.scene}
                    onChange={(event) => setDraft((current) => updateDraft(current, 'scene', event.target.value))}
                    className={`${FIELD_CLASS} min-h-[76px] resize-y`}
                    placeholder="例：白底产品构图 / 厨房台面场景 / 尺寸标注信息图"
                  />
                </label>
              </div>
            </section>

            <section>
              <div className="ios-group-title">Guardrails</div>
              <label className="ios-group ios-group-row block">
                <span className={LABEL_CLASS}>禁用元素</span>
                <input
                  value={draft.forbidden}
                  onChange={(event) => setDraft((current) => updateDraft(current, 'forbidden', event.target.value))}
                  className={FIELD_CLASS}
                  placeholder="例：do not show phone, laptop, gift box"
                />
              </label>
            </section>
          </div>
        </div>

        <div className="p-4 sm:p-5">
          {showStickyActions && (
            <>
              {mobileActionDock && (
                <button
                  type="button"
                  data-amazon-action-dock
                  onClick={() => setMobileActionDock(null)}
                  className={`fixed top-[7.25rem] z-30 flex min-h-[104px] w-12 flex-col items-center justify-center gap-1 border border-blue-200 bg-white/95 px-1.5 py-2 text-blue-700 shadow-lg shadow-gray-900/10 backdrop-blur transition hover:bg-blue-50 sm:hidden dark:border-blue-300/25 dark:bg-gray-950/95 dark:text-blue-200 dark:hover:bg-blue-400/10 ${mobileActionDock === 'left' ? 'left-0 rounded-r-xl border-l-0' : 'right-0 rounded-l-xl border-r-0'}`}
                  aria-label="展开移动端生成操作窗"
                  title="展开操作窗"
                >
                  {mobileActionDock === 'left' ? (
                    <ChevronRightIcon className="h-4 w-4" />
                  ) : (
                    <ChevronLeftIcon className="h-4 w-4" />
                  )}
                  <span className="rounded bg-blue-600 px-1.5 py-0.5 text-[10px] font-bold leading-none text-white">
                    {actionSlot ?? (plannerMode === 'aplus' ? 'A+' : '当前')}
                  </span>
                  <span className="[writing-mode:vertical-rl] text-[11px] font-semibold tracking-wide">展开</span>
                </button>
              )}
              <div data-amazon-action-bar className={`z-30 rounded-xl border p-3 shadow-lg shadow-gray-900/5 backdrop-blur transition dark:shadow-black/20 sm:sticky sm:left-auto sm:right-auto sm:top-20 sm:mb-4 ${mobileActionDock ? 'hidden sm:block' : 'fixed left-3 right-3 top-[7.25rem]'} ${getGuidePanelClass(actionBarGuideActive)}`}>
                <button
                  type="button"
                  onClick={() => setMobileActionDock('left')}
                  className="absolute -left-3 top-1/2 flex h-24 w-7 -translate-y-1/2 items-center justify-center rounded-r-xl border border-blue-200 bg-white/95 text-blue-700 shadow-sm transition hover:bg-blue-50 sm:hidden dark:border-blue-300/25 dark:bg-gray-950/95 dark:text-blue-200 dark:hover:bg-blue-400/10"
                  aria-label="收起到左侧"
                  title="收起到左侧"
                >
                  <ChevronLeftIcon className="h-4 w-4" />
                </button>
                <button
                  type="button"
                  onClick={() => setMobileActionDock('right')}
                  className="absolute -right-3 top-1/2 flex h-24 w-7 -translate-y-1/2 items-center justify-center rounded-l-xl border border-blue-200 bg-white/95 text-blue-700 shadow-sm transition hover:bg-blue-50 sm:hidden dark:border-blue-300/25 dark:bg-gray-950/95 dark:text-blue-200 dark:hover:bg-blue-400/10"
                  aria-label="收起到右侧"
                  title="收起到右侧"
                >
                  <ChevronRightIcon className="h-4 w-4" />
                </button>
                <div className="flex flex-col gap-3">
                  {actionBarGuideActive && (
                    <div className={GUIDE_HINT_CLASS}>
                      {guideState.message}
                    </div>
                  )}
                  <div className="flex flex-col gap-2 sm:flex-row sm:items-center sm:justify-between">
                    <div className="min-w-0">
                      <div className="flex flex-wrap items-center gap-2">
                        <span className="rounded-md bg-blue-600 px-2 py-0.5 text-[11px] font-bold text-white">
                          {actionSlot ?? (plannerMode === 'aplus' ? 'A+' : '当前')}
                        </span>
                        <span className="truncate text-sm font-semibold text-gray-900 dark:text-gray-100">
                          {actionLabel ?? (plannerMode === 'aplus' ? '请选择 A+ 模块' : '当前图片方案')}
                        </span>
                        <span className="rounded-md bg-gray-100 px-2 py-0.5 text-[11px] font-medium text-gray-500 dark:bg-white/[0.08] dark:text-gray-300">
                          {actionPositionLabel}
                        </span>
                      </div>
                      <div className="mt-1 text-[11px] text-gray-500 dark:text-gray-400">
                        {targetSize} / {generationParamLabel}{plannerMode === 'aplus' && selectedAPlusPlan ? ` · 上传建议 ${selectedAPlusPlan.uploadSize}` : ''}
                      </div>
                    </div>
                    <div className="flex flex-wrap items-center gap-2">
                      <button
                        type="button"
                        onClick={() => stepVisiblePlan(-1)}
                        disabled={!canGoPrev}
                        className={`inline-flex h-9 items-center gap-1 rounded-lg border px-2.5 text-xs font-medium transition ${canGoPrev ? 'border-gray-200 bg-white text-gray-700 hover:bg-gray-50 dark:border-white/[0.08] dark:bg-gray-900 dark:text-gray-200 dark:hover:bg-white/[0.06]' : 'cursor-not-allowed border-gray-100 bg-gray-100 text-gray-300 dark:border-white/[0.04] dark:bg-white/[0.04] dark:text-gray-600'}`}
                      >
                        <ChevronLeftIcon className="h-3.5 w-3.5" />
                        上一张
                      </button>
                      <button
                        type="button"
                        onClick={() => stepVisiblePlan(1)}
                        disabled={!canGoNext}
                        className={`inline-flex h-9 items-center gap-1 rounded-lg border px-2.5 text-xs font-medium transition ${currentActionSubmitted && canGoNext ? 'border-blue-600 bg-blue-600 text-white shadow-sm hover:bg-blue-500' : canGoNext ? 'border-gray-200 bg-white text-gray-700 hover:bg-gray-50 dark:border-white/[0.08] dark:bg-gray-900 dark:text-gray-200 dark:hover:bg-white/[0.06]' : 'cursor-not-allowed border-gray-100 bg-gray-100 text-gray-300 dark:border-white/[0.04] dark:bg-white/[0.04] dark:text-gray-600'}`}
                      >
                        下一张
                        <ChevronRightIcon className="h-3.5 w-3.5" />
                      </button>
                    </div>
                  </div>

                  <div className={`rounded-lg border px-3 py-2 text-xs font-medium ${currentActionSubmitted ? 'border-emerald-200 bg-emerald-50 text-emerald-800 dark:border-emerald-400/20 dark:bg-emerald-400/10 dark:text-emerald-200' : currentActionFilled ? 'border-blue-200 bg-blue-50 text-blue-800 dark:border-blue-400/20 dark:bg-blue-400/10 dark:text-blue-200' : 'border-gray-200 bg-gray-50 text-gray-700 dark:border-white/[0.08] dark:bg-white/[0.04] dark:text-gray-200'}`}>
                    {actionGuidance}
                    {mainStyleGuidance && (
                      <span className="mt-1 block text-[11px] font-normal opacity-80">{mainStyleGuidance}</span>
                    )}
                  </div>

                  <div className="grid grid-cols-3 gap-2">
                    {actionProgressSteps.map((step) => (
                      <div key={step.label} className={`rounded-lg border px-2 py-1.5 ${getActionStepClass(step.status)}`}>
                        <div className="truncate text-[10px] font-bold">{step.label}</div>
                        <div className="mt-0.5 truncate text-[10px] opacity-80">{step.detail}</div>
                      </div>
                    ))}
                  </div>

                  <div className="grid grid-cols-3 gap-2">
                    <button
                      type="button"
                      onClick={copyPrompt}
                      disabled={actionDisabled}
                      className={`inline-flex h-9 items-center justify-center gap-1.5 rounded-lg border px-2 text-xs font-medium transition ${actionDisabled ? 'cursor-not-allowed border-gray-100 bg-gray-100 text-gray-300 dark:border-white/[0.04] dark:bg-white/[0.04] dark:text-gray-600' : 'border-gray-200 bg-white text-gray-700 hover:bg-gray-50 dark:border-white/[0.08] dark:bg-gray-900 dark:text-gray-200 dark:hover:bg-white/[0.06]'}`}
                    >
                      <CopyIcon className="h-3.5 w-3.5" />
                      复制
                    </button>
                    <button
                      type="button"
                      onClick={() => applyPrompt()}
                      disabled={actionDisabled}
                      className={`inline-flex h-9 items-center justify-center gap-1.5 rounded-lg px-2 text-xs font-semibold transition ${actionDisabled ? 'cursor-not-allowed bg-gray-200 text-gray-400 dark:bg-white/[0.06] dark:text-gray-600' : currentActionFilled ? 'bg-emerald-600 text-white hover:bg-emerald-500' : 'bg-gray-900 text-white hover:bg-gray-700 dark:bg-white dark:text-gray-950 dark:hover:bg-gray-200'}`}
                    >
                      {currentActionFilled ? (
                        <svg className="h-3.5 w-3.5" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                          <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2.5} d="M5 13l4 4L19 7" />
                        </svg>
                      ) : (
                        <PhotoIcon className="h-3.5 w-3.5" />
                      )}
                      {currentActionFilled ? '已填入' : '填入'}
                    </button>
                    <button
                      type="button"
                      onClick={applyAndSubmit}
                      disabled={submitDisabled || currentActionSubmitted}
                      className={`inline-flex h-9 items-center justify-center rounded-lg px-2 text-xs font-semibold transition ${currentActionSubmitted ? 'cursor-default bg-emerald-600 text-white' : submitDisabled ? 'cursor-not-allowed bg-gray-200 text-gray-400 dark:bg-white/[0.06] dark:text-gray-600' : 'bg-blue-600 text-white hover:bg-blue-500'}`}
                    >
                      {currentActionSubmitted ? '已提交' : '提交生成'}
                    </button>
                  </div>
                </div>
              </div>
              <div className={mobileActionDock ? 'h-16 sm:hidden' : 'h-[218px] sm:hidden'} aria-hidden="true" />
            </>
          )}
          {hasPlanOptions && (
            <div className={`mb-4 rounded-xl border p-3 transition ${getGuidePanelClass(styleGuideActive, 'muted')}`}>
              {styleGuideActive && (
                <div className={GUIDE_HINT_CLASS}>
                  {guideState.message}
                </div>
              )}
              <div className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
                <div>
                  <div className="text-sm font-semibold text-gray-800 dark:text-gray-100">视觉风格选择</div>
                  <div className="mt-0.5 text-xs text-gray-500 dark:text-gray-400">
                    内置模板主要提供色卡和基础视觉方向。如果你不想使用色卡式模板，可以上传一张喜欢的图片作为替代模板。上传后会替换当前模板，旧模板不会参与生图。
                  </div>
                </div>
                <div className="flex flex-wrap items-center gap-2">
                  <div className="inline-flex h-9 rounded-lg border border-gray-200 bg-white p-0.5 text-xs font-semibold dark:border-white/[0.08] dark:bg-gray-900">
                    {STYLE_DENSITY_OPTIONS.map((option) => (
                      <button
                        key={option.value}
                        type="button"
                        onClick={() => changeStyleDensityMode(option.value)}
                        className={`rounded-md px-2.5 transition ${styleDensityMode === option.value ? 'bg-gray-900 text-white dark:bg-white dark:text-gray-950' : 'text-gray-500 hover:text-gray-800 dark:text-gray-400 dark:hover:text-gray-100'}`}
                      >
                        {option.label}
                      </button>
                    ))}
                  </div>
                </div>
              </div>
              {(isLoadingStylePreset || isUploadingStyleReference) && (
                <div className="mt-3 rounded-lg border border-blue-200 bg-blue-50 px-3 py-2 text-xs leading-relaxed text-blue-800 dark:border-blue-400/20 dark:bg-blue-400/10 dark:text-blue-200">
                  {isUploadingStyleReference ? '正在压缩并保存模板图...' : '正在加载风格参考图...'}
                </div>
              )}
              {styleError && (
                <div className="mt-3 rounded-lg border border-red-200 bg-red-50 px-3 py-2 text-xs leading-relaxed text-red-800 dark:border-red-400/20 dark:bg-red-400/10 dark:text-red-200">
                  {styleError}
                </div>
              )}
              <div className={`mt-3 space-y-4 rounded-xl transition ${getGuideFocusClass(guideState.target === 'style-choice')} ${stylePanelExpanded ? '' : 'max-h-[176px] overflow-hidden'}`}>
                <div>
                  <div className="mb-2 flex items-center justify-between gap-2">
                    <div className="text-xs font-semibold text-gray-500 dark:text-gray-400">内置预设</div>
                  </div>
                  <div className="grid gap-2 sm:grid-cols-2 xl:grid-cols-4">
                    {STYLE_PRESETS.map((preset) => {
                      const isSelected = selectedStyleReference?.source === 'preset' && selectedStyleReference.presetId === preset.id
                      const isLoading = isLoadingStylePreset && selectedStylePresetId === preset.id
                      const assetUrl = getStylePresetAssetUrl(preset)
                      return (
                        <div
                          key={preset.id}
                          onMouseEnter={(event) => updateStylePreview(preset, event)}
                          onMouseMove={(event) => updateStylePreview(preset, event)}
                          onMouseLeave={() => setStylePreview(null)}
                          className={`min-w-0 overflow-hidden rounded-xl border text-left transition ${isSelected ? 'border-brand-400 bg-brand-50 ring-2 ring-brand-500/15 dark:border-brand-300/70 dark:bg-brand-500/10' : 'border-gray-200 bg-white hover:bg-gray-50 dark:border-white/[0.08] dark:bg-gray-900 dark:hover:bg-white/[0.05]'}`}
                        >
                          <button
                            type="button"
                            onClick={() => void selectStylePreset(preset.id)}
                            className="block w-full text-left"
                          >
                            <div className="aspect-square bg-gray-100 dark:bg-white/[0.04]">
                              <img src={assetUrl} alt={preset.label} className="h-full w-full object-cover" />
                            </div>
                            <div className="p-2">
                              <div className="flex items-center justify-between gap-2">
                                <span className="min-w-0 truncate text-xs font-semibold text-gray-900 dark:text-gray-100">{preset.label}</span>
                                {isSelected && (
                                  <span className="shrink-0 rounded bg-brand-600 px-1.5 py-0.5 text-[10px] font-bold text-white">已选</span>
                                )}
                                {isLoading && !isSelected && (
                                  <span className="shrink-0 rounded bg-blue-600 px-1.5 py-0.5 text-[10px] font-bold text-white">加载中</span>
                                )}
                              </div>
                              <div className="mt-1 line-clamp-2 text-[11px] leading-relaxed text-gray-500 dark:text-gray-400">{preset.description}</div>
                              <div className="mt-2 flex gap-1">
                                {preset.palette.map((color) => (
                                  <span
                                    key={color}
                                    className="h-3 flex-1 rounded-sm border border-black/5 dark:border-white/10"
                                    style={{ backgroundColor: color }}
                                    aria-hidden="true"
                                  />
                                ))}
                              </div>
                              <StylePaletteLegend palette={preset.palette} className="mt-2" />
                            </div>
                          </button>
                          <div className="grid grid-cols-2 gap-1 border-t border-gray-100 p-2 dark:border-white/[0.08]">
                            <button
                              type="button"
                              onClick={() => void openStylePresetPreview(preset.id)}
                              className="inline-flex h-8 items-center justify-center gap-1 rounded-lg text-[11px] font-semibold text-gray-600 transition hover:bg-gray-100 hover:text-gray-900 dark:text-gray-300 dark:hover:bg-white/[0.06] dark:hover:text-white"
                            >
                              <EyeIcon className="h-3.5 w-3.5" />
                              预览
                            </button>
                            <button
                              type="button"
                              onClick={() => openStyleEditorFromPreset(preset)}
                              className="inline-flex h-8 items-center justify-center gap-1 rounded-lg text-[11px] font-semibold text-gray-600 transition hover:bg-gray-100 hover:text-gray-900 dark:text-gray-300 dark:hover:bg-white/[0.06] dark:hover:text-white"
                            >
                              <EditIcon className="h-3.5 w-3.5" />
                              编辑
                            </button>
                          </div>
                        </div>
                      )
                    })}
                  </div>
                </div>

                <div>
                  <div className="mb-2 flex items-center justify-between gap-2">
                    <div className="text-xs font-semibold text-gray-500 dark:text-gray-400">我的风格</div>
                    <span className="text-[11px] text-gray-400">{customStyleReferences.length + uploadedStyleReferences.length} 套</span>
                  </div>
                  <input
                    ref={styleFileInputRef}
                    type="file"
                    accept="image/*"
                    className="hidden"
                    onChange={(event) => void handleUploadedStyleReferenceFileChange(event)}
                  />
                  <div className="grid gap-2 sm:grid-cols-2 xl:grid-cols-4">
                    <button
                      type="button"
                      onClick={() => styleFileInputRef.current?.click()}
                      disabled={isUploadingStyleReference}
                      className="flex min-h-[250px] min-w-0 flex-col items-center justify-center rounded-xl border border-dashed border-brand-300 bg-brand-50/70 px-4 py-5 text-center transition hover:border-brand-400 hover:bg-brand-50 disabled:cursor-wait disabled:opacity-70 dark:border-brand-300/30 dark:bg-brand-500/10 dark:hover:bg-brand-500/15"
                    >
                      <PhotoIcon className="h-8 w-8 text-brand-600 dark:text-brand-300" />
                      <span className="mt-3 text-xs font-bold text-brand-800 dark:text-brand-100">不想用色卡？上传模板图</span>
                      <span className="mt-2 text-[11px] leading-relaxed text-brand-700/80 dark:text-brand-200/80">上传后立即替换当前模板，图片会先压缩并保存到这里。</span>
                    </button>
                    {customStyleReferences.map((customStyle) => {
                      const meta = getCustomStyleReferenceVisualMeta(customStyle)
                      const isSelected = selectedStyleReference?.source === 'custom' && selectedStyleReference.customStyleReferenceId === customStyle.id
                      const imageUrl = customStyleImageDataUrls[customStyle.id] || ''
                      return (
                        <div
                          key={customStyle.id}
                          onMouseEnter={(event) => updateCustomStylePreview(customStyle, event)}
                          onMouseMove={(event) => updateCustomStylePreview(customStyle, event)}
                          onMouseLeave={() => setStylePreview(null)}
                          className={`min-w-0 overflow-hidden rounded-xl border text-left transition ${isSelected ? 'border-brand-400 bg-brand-50 ring-2 ring-brand-500/15 dark:border-brand-300/70 dark:bg-brand-500/10' : 'border-gray-200 bg-white hover:bg-gray-50 dark:border-white/[0.08] dark:bg-gray-900 dark:hover:bg-white/[0.05]'}`}
                        >
                          <button
                            type="button"
                            onClick={() => void selectCustomStyleReference(customStyle)}
                            className="block w-full text-left"
                          >
                            <div className="aspect-square bg-gray-100 dark:bg-white/[0.04]">
                              {imageUrl ? (
                                <img src={imageUrl} alt={meta.label} className="h-full w-full object-cover" />
                              ) : (
                                <div className="flex h-full items-center justify-center text-xs text-gray-400">加载中</div>
                              )}
                            </div>
                            <div className="p-2">
                              <div className="flex items-center justify-between gap-2">
                                <span className="min-w-0 truncate text-xs font-semibold text-gray-900 dark:text-gray-100">{meta.label}</span>
                                {isSelected && (
                                  <span className="shrink-0 rounded bg-brand-600 px-1.5 py-0.5 text-[10px] font-bold text-white">已选</span>
                                )}
                              </div>
                              <div className="mt-1 line-clamp-2 text-[11px] leading-relaxed text-gray-500 dark:text-gray-400">{meta.description}</div>
                              <div className="mt-2 flex gap-1">
                                {meta.palette.map((color, index) => (
                                  <span
                                    key={`${customStyle.id}-${color}-${index}`}
                                    className="h-3 flex-1 rounded-sm border border-black/5 dark:border-white/10"
                                    style={{ backgroundColor: color }}
                                    aria-hidden="true"
                                  />
                                ))}
                              </div>
                              <StylePaletteLegend palette={meta.palette} className="mt-2" />
                            </div>
                          </button>
                          <div className="grid grid-cols-3 gap-1 border-t border-gray-100 p-2 dark:border-white/[0.08]">
                            <button
                              type="button"
                              onClick={() => void openCustomStylePreview(customStyle)}
                              className="inline-flex h-8 items-center justify-center gap-1 rounded-lg text-[11px] font-semibold text-gray-600 transition hover:bg-gray-100 hover:text-gray-900 dark:text-gray-300 dark:hover:bg-white/[0.06] dark:hover:text-white"
                            >
                              <EyeIcon className="h-3.5 w-3.5" />
                              预览
                            </button>
                            <button
                              type="button"
                              onClick={() => openStyleEditorFromCustom(customStyle)}
                              className="inline-flex h-8 items-center justify-center gap-1 rounded-lg text-[11px] font-semibold text-gray-600 transition hover:bg-gray-100 hover:text-gray-900 dark:text-gray-300 dark:hover:bg-white/[0.06] dark:hover:text-white"
                            >
                              <EditIcon className="h-3.5 w-3.5" />
                              编辑
                            </button>
                            <button
                              type="button"
                              onClick={() => deleteCustomStyleReference(customStyle)}
                              className="inline-flex h-8 items-center justify-center gap-1 rounded-lg text-[11px] font-semibold text-red-500 transition hover:bg-red-50 hover:text-red-700 dark:text-red-300 dark:hover:bg-red-400/10 dark:hover:text-red-200"
                            >
                              <TrashIcon className="h-3.5 w-3.5" />
                              删除
                            </button>
                          </div>
                        </div>
                      )
                    })}
                    {uploadedStyleReferences.map((uploadedStyle) => {
                      const meta = getUploadedStyleReferenceVisualMeta(uploadedStyle)
                      const isSelected = selectedStyleReference?.source === 'uploaded' && selectedStyleReference.uploadedStyleReferenceId === uploadedStyle.id
                      const imageUrl = uploadedStyleImageDataUrls[uploadedStyle.id] || ''
                      const isRenaming = renamingUploadedStyleReferenceId === uploadedStyle.id
                      return (
                        <div
                          key={uploadedStyle.id}
                          onMouseEnter={(event) => updateUploadedStylePreview(uploadedStyle, event)}
                          onMouseMove={(event) => updateUploadedStylePreview(uploadedStyle, event)}
                          onMouseLeave={() => setStylePreview(null)}
                          className={`min-w-0 overflow-hidden rounded-xl border text-left transition ${isSelected ? 'border-brand-400 bg-brand-50 ring-2 ring-brand-500/15 dark:border-brand-300/70 dark:bg-brand-500/10' : 'border-gray-200 bg-white hover:bg-gray-50 dark:border-white/[0.08] dark:bg-gray-900 dark:hover:bg-white/[0.05]'}`}
                        >
                          <button
                            type="button"
                            onClick={() => void selectUploadedStyleReference(uploadedStyle)}
                            className="block w-full text-left"
                          >
                            <div className="flex h-[168px] items-center justify-center bg-gray-100 p-2 dark:bg-white/[0.04]">
                              {imageUrl ? (
                                <img src={imageUrl} alt={uploadedStyle.title} className="max-h-full max-w-full object-contain" />
                              ) : (
                                <div className="text-xs text-gray-400">加载中</div>
                              )}
                            </div>
                            <div className="p-2">
                              <div className="flex items-center justify-between gap-2">
                                <span className="min-w-0 truncate text-xs font-semibold text-gray-900 dark:text-gray-100">{uploadedStyle.title}</span>
                                <span className="shrink-0 rounded bg-gray-100 px-1.5 py-0.5 text-[10px] font-semibold text-gray-500 dark:bg-white/[0.08] dark:text-gray-300">用户上传</span>
                              </div>
                              <div className="mt-1 line-clamp-2 text-[11px] leading-relaxed text-gray-500 dark:text-gray-400">{meta.description}</div>
                              {isSelected && (
                                <div className="mt-2 inline-flex rounded bg-brand-600 px-1.5 py-0.5 text-[10px] font-bold text-white">已选</div>
                              )}
                            </div>
                          </button>
                          {isRenaming ? (
                            <form
                              className="border-t border-gray-100 p-2 dark:border-white/[0.08]"
                              onSubmit={(event) => {
                                event.preventDefault()
                                saveUploadedStyleReferenceTitle(uploadedStyle)
                              }}
                            >
                              <input
                                value={uploadedStyleTitleDraft}
                                onChange={(event) => setUploadedStyleTitleDraft(event.target.value)}
                                autoFocus
                                className="ios-field h-8 w-full px-2 text-xs text-gray-800 dark:text-gray-100"
                                aria-label="模板名称"
                              />
                              <div className="mt-1 grid grid-cols-2 gap-1">
                                <button type="submit" className="h-7 rounded-lg bg-brand-600 text-[11px] font-semibold text-white hover:bg-brand-500">保存</button>
                                <button type="button" onClick={cancelRenameUploadedStyleReference} className="h-7 rounded-lg text-[11px] font-semibold text-gray-600 hover:bg-gray-100 dark:text-gray-300 dark:hover:bg-white/[0.06]">取消</button>
                              </div>
                            </form>
                          ) : (
                            <div className="grid grid-cols-3 gap-1 border-t border-gray-100 p-2 dark:border-white/[0.08]">
                              <button
                                type="button"
                                onClick={() => void openUploadedStylePreview(uploadedStyle)}
                                className="inline-flex h-8 items-center justify-center gap-1 rounded-lg text-[11px] font-semibold text-gray-600 transition hover:bg-gray-100 hover:text-gray-900 dark:text-gray-300 dark:hover:bg-white/[0.06] dark:hover:text-white"
                              >
                                <EyeIcon className="h-3.5 w-3.5" />
                                预览
                              </button>
                              <button
                                type="button"
                                onClick={() => beginRenameUploadedStyleReference(uploadedStyle)}
                                className="inline-flex h-8 items-center justify-center gap-1 rounded-lg text-[11px] font-semibold text-gray-600 transition hover:bg-gray-100 hover:text-gray-900 dark:text-gray-300 dark:hover:bg-white/[0.06] dark:hover:text-white"
                              >
                                <EditIcon className="h-3.5 w-3.5" />
                                重命名
                              </button>
                              <button
                                type="button"
                                onClick={() => deleteUploadedStyleReference(uploadedStyle)}
                                className="inline-flex h-8 items-center justify-center gap-1 rounded-lg text-[11px] font-semibold text-red-500 transition hover:bg-red-50 hover:text-red-700 dark:text-red-300 dark:hover:bg-red-400/10 dark:hover:text-red-200"
                              >
                                <TrashIcon className="h-3.5 w-3.5" />
                                删除
                              </button>
                            </div>
                          )}
                        </div>
                      )
                    })}
                  </div>
                  {customStyleReferences.length === 0 && uploadedStyleReferences.length === 0 && (
                    <div className="mt-2 rounded-xl border border-dashed border-gray-300 bg-white/60 px-3 py-3 text-center text-xs text-gray-500 dark:border-white/[0.12] dark:bg-gray-900/50 dark:text-gray-400">
                      还没有保存的自定义风格或用户模板。也可以点击内置预设的“编辑”保存一套自己的风格。
                    </div>
                  )}
                </div>
              </div>
              <button
                type="button"
                onClick={() => setStylePanelExpanded((value) => !value)}
                className="mt-2 flex w-full items-center justify-center gap-1 rounded-lg border border-gray-200 bg-white/70 py-1.5 text-[11px] font-semibold text-gray-600 transition hover:bg-gray-100 hover:text-gray-900 dark:border-white/[0.08] dark:bg-white/[0.03] dark:text-gray-300 dark:hover:bg-white/[0.06]"
              >
                {stylePanelExpanded ? '收起模板' : '展开全部模板'}
                <svg
                  className={`h-3.5 w-3.5 transition-transform ${stylePanelExpanded ? 'rotate-180' : ''}`}
                  fill="none"
                  stroke="currentColor"
                  viewBox="0 0 24 24"
                >
                  <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M19 9l-7 7-7-7" />
                </svg>
              </button>
              {stylePreview && (
                <div
                  className="ios-menu pointer-events-none fixed z-50 hidden w-[420px] max-w-[calc(100vw-24px)] overflow-hidden sm:block"
                  style={{ left: stylePreview.left, top: stylePreview.top }}
                >
                  <img src={stylePreview.dataUrl} alt="" className="aspect-square w-full bg-gray-100 object-contain dark:bg-white/[0.04]" />
                  <div className="border-t border-gray-100 p-3 dark:border-white/[0.08]">
                    <div className="truncate text-sm font-semibold text-gray-900 dark:text-gray-100">{stylePreview.label}</div>
                    <div className="mt-1 line-clamp-2 text-xs leading-relaxed text-gray-500 dark:text-gray-400">{stylePreview.description}</div>
                  </div>
                </div>
              )}
              {selectedStyleImage?.imageId && selectedStyleLabel && (
                <div className="mt-3 rounded-lg border border-brand-200 bg-brand-50 px-3 py-2 text-xs leading-relaxed text-brand-800 dark:border-brand-300/20 dark:bg-brand-400/10 dark:text-brand-200">
                  {isMainListingPlan
                    ? `已选择「${selectedStyleLabel}」，但当前 MAIN 主图不会附加这张风格参考图；切换到附图或 A+ 时才会作为隐藏参考。`
                    : selectedStyleReference?.source === 'uploaded'
                      ? `已选择「${selectedStyleLabel}」用户模板，已替换色卡式内置模板。正式生成时只会把这张图片作为最后一张隐藏风格参考图，用于参考配色、光影、材质和整体视觉质感，不复制原图文字、布局、产品或场景。`
                      : `已选择「${selectedStyleLabel}」。正式生成时会隐藏附加这张风格参考图作为最后一张参考图，用于统一字体感觉、色板、光影、材质和标注样式，不复制其中占位文字、固定版式或产品摆放。`}
                  <StylePaletteLegend palette={selectedVisualStyle?.palette ?? []} mode="summary" className="mt-2" />
                </div>
              )}
              {styleReferenceLimitExceeded && (
                <div className="mt-3 rounded-lg border border-amber-200 bg-amber-50 px-3 py-2 text-xs text-amber-800 dark:border-amber-400/20 dark:bg-amber-400/10 dark:text-amber-200">
                  当前产品参考图加隐藏风格参考图共 {effectiveReferenceCount} 张，超过上限 {inputImageLimit} 张，请删除一张产品参考图后再提交。
                </div>
              )}
            </div>
          )}
          {plannerMode === 'listing' && imagePlans.length > 0 && (
            <div className={`mb-4 rounded-xl border p-3 transition ${getGuidePanelClass(planListGuideActive)}`}>
              {planListGuideActive && (
                <div className={GUIDE_HINT_CLASS}>
                  {guideState.message}
                </div>
              )}
              <div className="mb-2 flex items-center justify-between gap-2">
                <div>
                  <div className="text-sm font-semibold text-gray-800 dark:text-gray-100">逐张策划</div>
                  <div className="mt-0.5 text-xs text-gray-500 dark:text-gray-400">
                    选择图片位后，Prompt Preview 和生成按钮会切换到对应提示词。
                  </div>
                </div>
                <span className="shrink-0 rounded-lg bg-gray-100 px-2 py-1 text-xs font-medium text-gray-500 dark:bg-white/[0.06] dark:text-gray-400">
                  {imagePlans.length} 张
                </span>
              </div>
              <div className={PLAN_LIST_CLASS}>
                {imagePlans.map((plan, index) => {
                  const isSelected = selectedPlanIndex === index
                  const planActionProgress = actionProgress[getPlannerActionKey('listing', index, plan.slot)]
                  return (
                    <button
                      key={`${plan.slot}-${index}`}
                      type="button"
                      onClick={() => selectPlan(index)}
                      className={`rounded-xl border p-3 text-left transition ${isSelected ? 'border-blue-400 bg-blue-50 ring-2 ring-blue-500/15 dark:border-blue-400/70 dark:bg-blue-500/10' : 'border-gray-200 bg-white hover:bg-gray-50 dark:border-white/[0.08] dark:bg-gray-950 dark:hover:bg-white/[0.05]'}`}
                    >
                      <div className="flex flex-wrap items-center gap-2">
                        <span className={`rounded-md px-2 py-0.5 text-[11px] font-bold ${isSelected ? 'bg-blue-600 text-white' : 'bg-gray-100 text-gray-600 dark:bg-white/[0.08] dark:text-gray-300'}`}>
                          {plan.slot}
                        </span>
                        <span className="text-sm font-semibold text-gray-900 dark:text-gray-100">{plan.label}</span>
                        {isSelected && (
                          <span className="rounded bg-blue-600 px-1.5 py-0.5 text-[10px] font-bold text-white">当前</span>
                        )}
                        {planActionProgress && (
                          <span className={`rounded px-1.5 py-0.5 text-[10px] font-bold ${planActionProgress === 'submitted' ? 'bg-emerald-600 text-white' : 'bg-emerald-50 text-emerald-700 dark:bg-emerald-400/10 dark:text-emerald-200'}`}>
                            {planActionProgress === 'submitted' ? '已提交' : '已填入'}
                          </span>
                        )}
                      </div>
                      <div className="mt-2 line-clamp-3 text-xs leading-relaxed text-gray-600 dark:text-gray-300">{getPlanSummary(plan.planMarkdown)}</div>
                      <div className="mt-2 line-clamp-2 rounded-lg bg-white/70 px-2 py-1 text-[11px] leading-relaxed text-gray-500 dark:bg-white/[0.05] dark:text-gray-300">
                        Negative：{plan.negativePrompt || '未提供'}
                      </div>
                    </button>
                  )
                })}
              </div>
            </div>
          )}
          {plannerMode === 'aplus' && aPlusPlansWithSizes.length > 0 && (
            <div className={`mb-4 rounded-xl border p-3 transition ${getGuidePanelClass(planListGuideActive)}`}>
              {planListGuideActive && (
                <div className={GUIDE_HINT_CLASS}>
                  {guideState.message}
                </div>
              )}
              <div className="mb-2 flex items-center justify-between gap-2">
                <div>
                  <div className="text-sm font-semibold text-gray-800 dark:text-gray-100">A+ 模块编排</div>
                  <div className="mt-0.5 text-xs text-gray-500 dark:text-gray-400">
                    选择模块后，Prompt Preview 和生成按钮会切换到对应 A+ 提示词与尺寸。
                  </div>
                </div>
                <span className="shrink-0 rounded-lg bg-gray-100 px-2 py-1 text-xs font-medium text-gray-500 dark:bg-white/[0.06] dark:text-gray-400">
                  {aPlusPlansWithSizes.length} 张
                </span>
              </div>
              <div className={PLAN_LIST_CLASS}>
                {aPlusPlansWithSizes.map((plan, index) => {
                  const isSelected = selectedAPlusPlanIndex === index
                  const externalText = formatAPlusModuleText(plan)
                  const planActionProgress = actionProgress[getPlannerActionKey('aplus', index, plan.slot)]
                  return (
                    <button
                      key={`${plan.slot}-${index}`}
                      type="button"
                      onClick={() => selectAPlusPlan(index)}
                      className={`rounded-xl border p-3 text-left transition ${isSelected ? 'border-blue-400 bg-blue-50 ring-2 ring-blue-500/15 dark:border-blue-400/70 dark:bg-blue-500/10' : 'border-gray-200 bg-white hover:bg-gray-50 dark:border-white/[0.08] dark:bg-gray-950 dark:hover:bg-white/[0.05]'}`}
                    >
                      <div className="flex flex-wrap items-center gap-2">
                        <span className={`rounded-md px-2 py-0.5 text-[11px] font-bold ${isSelected ? 'bg-blue-600 text-white' : 'bg-gray-100 text-gray-600 dark:bg-white/[0.08] dark:text-gray-300'}`}>
                          {plan.slot}
                        </span>
                        <span className="text-sm font-semibold text-gray-900 dark:text-gray-100">{getAPlusModuleDisplayName(plan)}</span>
                        <span className="text-xs text-gray-400">{getAPlusModuleEnglishName(plan)}</span>
                        {isSelected && (
                          <span className="rounded bg-blue-600 px-1.5 py-0.5 text-[10px] font-bold text-white">当前</span>
                        )}
                        {planActionProgress && (
                          <span className={`rounded px-1.5 py-0.5 text-[10px] font-bold ${planActionProgress === 'submitted' ? 'bg-emerald-600 text-white' : 'bg-emerald-50 text-emerald-700 dark:bg-emerald-400/10 dark:text-emerald-200'}`}>
                            {planActionProgress === 'submitted' ? '已提交' : '已填入'}
                          </span>
                        )}
                      </div>
                      <div className="mt-2 flex flex-wrap gap-2 text-[11px] text-gray-500 dark:text-gray-400">
                        <span className="rounded-md bg-white/70 px-2 py-0.5 dark:bg-white/[0.05]">上传 {plan.uploadSize}</span>
                        <span className="rounded-md bg-white/70 px-2 py-0.5 dark:bg-white/[0.05]">生成 {plan.generationSize}</span>
                        {plan.moduleType === 'brand-banner' && (
                          <span className="rounded-md bg-brand-50 px-2 py-0.5 font-medium text-brand-700 dark:bg-brand-500/10 dark:text-brand-200">
                            主题：{BRAND_BANNER_THEME_LABELS[plan.brandBannerTheme ?? 'none']}
                          </span>
                        )}
                        {plan.moduleType === 'brand-banner' && plan.brandBannerSkeleton && (
                          <span className="rounded-md bg-white/70 px-2 py-0.5 dark:bg-white/[0.05]">
                            骨架：{plan.brandBannerSkeleton}
                          </span>
                        )}
                      </div>
                      <div className="mt-2 line-clamp-3 text-xs leading-relaxed text-gray-600 dark:text-gray-300">{getPlanSummary(plan.planMarkdown)}</div>
                      {(isAPlusTextModule(plan) || externalText) && externalText && (
                        <div className="mt-2 rounded-lg bg-white/70 px-2 py-1 text-xs leading-relaxed text-gray-700 dark:bg-white/[0.05] dark:text-gray-200">
                          {plan.textTitle && <div className="font-semibold">{plan.textTitle}</div>}
                          {plan.textBody && <div className="mt-0.5 line-clamp-2 text-gray-500 dark:text-gray-300">{plan.textBody}</div>}
                        </div>
                      )}
                      <div className="mt-2 line-clamp-2 rounded-lg bg-white/70 px-2 py-1 text-[11px] leading-relaxed text-gray-500 dark:bg-white/[0.05] dark:text-gray-300">
                        Negative：{plan.negativePrompt || '未提供'}
                      </div>
                    </button>
                  )
                })}
              </div>
            </div>
          )}
          {plannerMode === 'aplus' && aPlusPlansWithSizes.length === 0 && (
            <div className="mb-4 rounded-xl border border-gray-200 bg-gray-50 p-3 dark:border-white/[0.08] dark:bg-gray-950">
              <div className="mb-2 flex items-center justify-between gap-2">
                <div>
                  <div className="text-sm font-semibold text-gray-800 dark:text-gray-100">A+ 模块编排</div>
                  <div className="mt-0.5 text-xs text-gray-500 dark:text-gray-400">
                    当前选择 {getAPlusContentTypeLabel(aPlusType)}，可先调整模块数量，再点击 AI策划A+。
                  </div>
                </div>
                <div className="flex shrink-0 items-center gap-2">
                  <button
                    type="button"
                    onClick={restoreDefaultAPlusModules}
                    disabled={isPlanning || aPlusSpecsAreDefault}
                    title="恢复当前 A+ 类型默认模块"
                    className={`inline-flex h-8 items-center gap-1.5 rounded-lg border px-2 text-xs font-medium transition ${!isPlanning && !aPlusSpecsAreDefault ? 'border-gray-200 bg-white text-gray-600 hover:bg-gray-50 hover:text-gray-900 dark:border-white/[0.08] dark:bg-gray-900 dark:text-gray-300 dark:hover:bg-white/[0.06] dark:hover:text-white' : 'cursor-not-allowed border-gray-100 bg-gray-100 text-gray-300 dark:border-white/[0.04] dark:bg-white/[0.04] dark:text-gray-600'}`}
                  >
                    <RefreshIcon className="h-3.5 w-3.5" />
                    恢复默认
                  </button>
                  <span className="rounded-lg bg-gray-100 px-2 py-1 text-xs font-medium text-gray-500 dark:bg-white/[0.06] dark:text-gray-400">
                    {aPlusSpecs.length} 张
                  </span>
                </div>
              </div>
              <div className={PLAN_LIST_CLASS}>
                {aPlusSpecs.map((spec, index) => (
                  <div key={spec.slot} className="rounded-xl border border-dashed border-gray-200 bg-white px-3 py-2 dark:border-white/[0.08] dark:bg-gray-900">
                    <div className="flex items-center gap-3">
                      <div className="min-w-0 flex-1">
                        <div className="flex flex-wrap items-center gap-2">
                          <span className="rounded-md bg-gray-100 px-2 py-0.5 text-[11px] font-bold text-gray-600 dark:bg-white/[0.08] dark:text-gray-300">
                            {spec.slot}
                          </span>
                          <span className="text-sm font-semibold text-gray-800 dark:text-gray-100">{getAPlusModuleDisplayName(spec)}</span>
                          <span className="text-xs text-gray-400">{getAPlusModuleEnglishName(spec)}</span>
                        </div>
                        <div className="mt-1 text-[11px] text-gray-500 dark:text-gray-400">
                          上传 {getAPlusModuleUploadSize(spec)} · 生成 {getAPlusModuleGenerationSize(spec, resolutionTier)}
                          {isAPlusTextModule(spec) ? ' · 含标题/正文' : ''}
                        </div>
                      </div>
                      <div className="flex shrink-0 items-center gap-1">
                        <button
                          type="button"
                          onClick={() => addAPlusModuleAfter(index)}
                          disabled={isPlanning || aPlusSpecs.length >= MAX_A_PLUS_MODULE_COUNT}
                          aria-label={`在 ${spec.slot} 后添加同尺寸 A+ 模块`}
                          title={aPlusSpecs.length >= MAX_A_PLUS_MODULE_COUNT ? `最多 ${MAX_A_PLUS_MODULE_COUNT} 张` : '添加同尺寸模块'}
                          className={`inline-flex h-8 w-8 items-center justify-center rounded-lg border transition ${!isPlanning && aPlusSpecs.length < MAX_A_PLUS_MODULE_COUNT ? 'border-blue-100 bg-blue-50 text-blue-700 hover:bg-blue-100 dark:border-blue-400/20 dark:bg-blue-400/10 dark:text-blue-200 dark:hover:bg-blue-400/20' : 'cursor-not-allowed border-gray-100 bg-gray-100 text-gray-300 dark:border-white/[0.04] dark:bg-white/[0.04] dark:text-gray-600'}`}
                        >
                          <PlusIcon className="h-3.5 w-3.5" />
                        </button>
                        <button
                          type="button"
                          onClick={() => removeAPlusModuleAt(index)}
                          disabled={isPlanning || aPlusSpecs.length <= MIN_A_PLUS_MODULE_COUNT}
                          aria-label={`删除 ${spec.slot} A+ 模块`}
                          title={aPlusSpecs.length <= MIN_A_PLUS_MODULE_COUNT ? `至少保留 ${MIN_A_PLUS_MODULE_COUNT} 张` : '删除模块'}
                          className={`inline-flex h-8 w-8 items-center justify-center rounded-lg border transition ${!isPlanning && aPlusSpecs.length > MIN_A_PLUS_MODULE_COUNT ? 'border-red-100 bg-red-50 text-red-600 hover:bg-red-100 dark:border-red-400/20 dark:bg-red-400/10 dark:text-red-200 dark:hover:bg-red-400/20' : 'cursor-not-allowed border-gray-100 bg-gray-100 text-gray-300 dark:border-white/[0.04] dark:bg-white/[0.04] dark:text-gray-600'}`}
                        >
                          <TrashIcon className="h-3.5 w-3.5" />
                        </button>
                      </div>
                    </div>
                  </div>
                ))}
              </div>
            </div>
          )}
          <div className="grid grid-cols-2 gap-2">
            {checks.map((check) => (
              <div
                key={check.label}
                className={`rounded-[var(--ios-radius-md)] px-3 py-2 ${check.status === 'ready' ? 'bg-emerald-50 text-emerald-800 dark:bg-emerald-400/10 dark:text-emerald-200' : check.status === 'missing' ? 'bg-red-50 text-red-800 dark:bg-red-400/10 dark:text-red-200' : 'bg-amber-50 text-amber-800 dark:bg-amber-400/10 dark:text-amber-200'}`}
              >
                <div className="text-xs font-semibold">{check.label}</div>
                <div className="mt-0.5 text-[11px] opacity-80">{check.detail}</div>
              </div>
            ))}
          </div>
          <div className="ios-group mt-4 p-4">
            <div className="mb-2 flex items-center justify-between gap-2">
              <span className="text-xs font-semibold text-gray-500 dark:text-gray-400">
                Prompt Preview{plannerMode === 'aplus' && selectedAPlusPlan ? ` · ${selectedAPlusPlan.slot}` : selectedPlan ? ` · ${selectedPlan.slot}` : ''}
              </span>
              <span className="text-xs text-gray-400">{targetSize} / {generationParamLabel}</span>
            </div>
            <textarea
              value={plannerMode === 'aplus' && !selectedAPlusPlan
                ? '请先点击 AI策划A+，再在右侧选择一个 A+ 模块。'
                : activePlanPreview || '请先粘贴 Listing 并点击 AI策划，LLM 会生成中文策划、英文 Prompt 和 Negative Prompt。'}
              className="ios-field h-[430px] w-full resize-none p-3 font-mono text-xs leading-relaxed text-gray-700 dark:text-gray-200"
              spellCheck={false}
              readOnly
            />
          </div>
          {plannerMode === 'aplus' && selectedAPlusPlan && (
            <div className="ios-group mt-3 p-4">
              <div className="mb-2 flex items-center justify-between gap-2">
                <span className="text-xs font-semibold text-gray-500 dark:text-gray-400">
                  A+ 文案 · {selectedAPlusPlan.slot}
                </span>
                <button
                  type="button"
                  onClick={copyAPlusText}
                  disabled={!selectedAPlusText.trim()}
                  className={`inline-flex h-8 items-center gap-1.5 rounded-lg border px-2 text-xs font-medium transition ${selectedAPlusText.trim() ? 'border-gray-200 bg-white text-gray-700 hover:bg-gray-50 dark:border-white/[0.08] dark:bg-gray-900 dark:text-gray-200 dark:hover:bg-white/[0.06]' : 'cursor-not-allowed border-gray-100 bg-gray-100 text-gray-300 dark:border-white/[0.04] dark:bg-white/[0.04] dark:text-gray-600'}`}
                >
                  <CopyIcon className="h-3.5 w-3.5" />
                  复制文案
                </button>
              </div>
              <textarea
                value={selectedAPlusText || (isAPlusTextModule(selectedAPlusPlan) ? '该模块暂未生成标题/正文文案。' : '当前模块通常不需要外部标题/正文文案。')}
                className="ios-field h-28 w-full resize-none p-3 text-xs leading-relaxed text-gray-700 dark:text-gray-200"
                spellCheck={false}
                readOnly
              />
              <div className="mt-2 text-[11px] text-gray-400">
                外部 A+ 文案用于亚马逊模块文本区，不会写入图片生成 Prompt。
              </div>
            </div>
          )}
          {activePrompt.trim() && prompt.trim() && prompt !== activePrompt && (
            <div className="mt-3 rounded-[var(--ios-radius-md)] bg-[hsl(var(--ios-blue-tint))] px-3 py-2 text-xs text-[hsl(var(--primary))]">
              底部输入框已有内容，点击“填入”会用当前亚马逊提示词覆盖。
            </div>
          )}
        </div>
      </div>
    </section>
    </>
  )
}
