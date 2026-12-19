import React, { useEffect, useRef, useState } from 'react'
import {
  Card,
  Button,
  Spin,
  Tag,
  Typography,
  Space,
  Divider,
  message,
  Empty,
  Modal,
  Select,
  Row,
  Col,
  Input,
  Slider,
  Tooltip,
  Pagination,
  Image,
  Dropdown,
  Radio,
} from 'antd'
import {
  UploadOutlined,
  ClearOutlined,
  PictureOutlined,
  BulbOutlined,
  ReloadOutlined,
  VideoCameraOutlined,
  DeleteOutlined,
  HistoryOutlined,
  ThunderboltOutlined,
  AppstoreOutlined,
  UpOutlined,
  DownOutlined,
  FormOutlined,
  MoreOutlined,
  SearchOutlined,
  EyeOutlined,
  LinkOutlined,
  PauseCircleOutlined,
  RocketOutlined,
  DownloadOutlined,
} from '@ant-design/icons'
import type { UploadFile } from 'antd/es/upload'
import { useTheme } from '../contexts/ThemeContext'
import { useAuth } from '../contexts/AuthContext'
import BindProductModal from '../components/BindProductModal'
import {
  aiCreationApi,
  productsApi,
  AmazonProductAnalysisResult,
  VideoConcept,
  VideoMarket,
  VideoDuration,
  VideoRatio,
  VideoModel,
  VideoResolution,
  VoiceoverLanguage,
  VideoType,
  AIVideoTask,
  VoiceoverPlanResult,
} from '../api'
import { strictDims } from '../utils/videoAspect'

const { Text } = Typography
const { TextArea } = Input

const MAX_IMAGES = 9
const MAX_PROMPT_LENGTH = 4000
const PRODUCT_PAGE_SIZE = 8

// ===== 方案临时缓存（sessionStorage，10 分钟滑动过期） =====
// 生成方案后切换页面再切回，可恢复产品信息卡与 3 套方案；关闭标签页即清空。
// 停留在本页期间由心跳持续续期；离开页面超过 10 分钟未回，下次进入时静默清理（不提示）
const PLAN_CACHE_KEY = 'ai_creation_plan_cache'
const PLAN_CACHE_TTL = 10 * 60 * 1000

interface PlanCachePayload {
  ts: number
  result: AmazonProductAnalysisResult | null
  concepts: VideoConcept[] | null
  conceptsDirty: boolean
  planRefreshLeft: number
  planModalOpen: boolean
  selectedProducts: ProductOptionItem[]
  promptText: string
}

const readPlanCache = (): PlanCachePayload | null => {
  try {
    const raw = sessionStorage.getItem(PLAN_CACHE_KEY)
    if (!raw) return null
    const data = JSON.parse(raw) as PlanCachePayload
    if (!data || typeof data.ts !== 'number' || Date.now() - data.ts > PLAN_CACHE_TTL) {
      sessionStorage.removeItem(PLAN_CACHE_KEY)
      return null
    }
    return data
  } catch {
    return null
  }
}

const writePlanCache = (payload: Omit<PlanCachePayload, 'ts'>) => {
  try {
    const hasAny =
      payload.result ||
      (payload.concepts && payload.concepts.length > 0) ||
      payload.promptText.trim() ||
      payload.selectedProducts.length > 0
    if (!hasAny) {
      sessionStorage.removeItem(PLAN_CACHE_KEY)
      return
    }
    sessionStorage.setItem(PLAN_CACHE_KEY, JSON.stringify({ ...payload, ts: Date.now() }))
  } catch {
    // 存储异常（隐私模式/空间已满）时静默忽略，不影响正常流程
  }
}

// 进行中的方案生成请求：切页导致组件卸载后请求仍在后台，切回时接续恢复结果
type InflightPlanPromise = Promise<{
  data: { success: boolean; data: VoiceoverPlanResult }
}>
let inflightPlanReq: InflightPlanPromise | null = null

// ===== 参考图片缓存（IndexedDB 原生支持存 File 对象，与方案缓存同为 10 分钟滑动过期） =====
// SPA 切页用内存快照（blob 地址仍有效）；页面刷新后从 IndexedDB 恢复 File 并重建 blob 地址
let cachedFileList: UploadFile[] | null = null

// 生成历史内存快照：切页返回时先用上次结果秒开，避免每次都等接口返回
let cachedHistory: {
  items: AIVideoTask[]
  total: number
  page: number
  pageSize: number
  keyword: string
  bind: string
  type: string
} | null = null

const openImgCacheDb = (): Promise<IDBDatabase | null> =>
  new Promise((resolve) => {
    try {
      const req = indexedDB.open('ai_creation_img_cache', 1)
      req.onupgradeneeded = () => {
        if (!req.result.objectStoreNames.contains('kv')) req.result.createObjectStore('kv')
      }
      req.onsuccess = () => resolve(req.result)
      req.onerror = () => resolve(null)
    } catch {
      resolve(null)
    }
  })

const saveImgCache = async (items: UploadFile[]) => {
  const db = await openImgCacheDb()
  if (!db) return
  try {
    const tx = db.transaction('kv', 'readwrite')
    const store = tx.objectStore('kv')
    if (items.length === 0) {
      store.delete('fileList')
    } else {
      store.put(
        {
          ts: Date.now(),
          items: items.map((f) => ({
            uid: f.uid,
            name: f.name,
            url: f.url, // 远程图（编辑回填）直接存 URL
            file: f.originFileObj || null, // IndexedDB 原生支持存 File，无需 base64
          })),
        },
        'fileList',
      )
    }
    await new Promise((resolve, reject) => {
      tx.oncomplete = resolve
      tx.onerror = reject
    })
  } catch {
    // 存储异常（隐私模式/空间已满）时静默忽略，不影响正常流程
  } finally {
    db.close()
  }
}

const readImgCache = async (): Promise<UploadFile[]> => {
  const db = await openImgCacheDb()
  if (!db) return []
  try {
    const rec = await new Promise<any>((resolve, reject) => {
      const r = db.transaction('kv').objectStore('kv').get('fileList')
      r.onsuccess = () => resolve(r.result)
      r.onerror = reject
    })
    if (!rec || typeof rec.ts !== 'number' || Date.now() - rec.ts > PLAN_CACHE_TTL) return []
    return (rec.items || [])
      .map((it: any): UploadFile | null => {
        if (it.file) {
          // 本地文件：旧 blob 地址已随页面刷新失效，用恢复出的 File 重建
          return {
            uid: it.uid,
            name: it.name,
            status: 'done',
            thumbUrl: URL.createObjectURL(it.file),
            originFileObj: it.file,
          }
        }
        if (it.url) {
          return { uid: it.uid, name: it.name, status: 'done', url: it.url, thumbUrl: it.url }
        }
        return null
      })
      .filter(Boolean) as UploadFile[]
  } catch {
    return []
  } finally {
    db.close()
  }
}

// 心跳续期：停留在 AI 视频页期间刷新缓存时间戳（滑动过期）；
// 离开页面后时间戳冻结，超过 10 分钟未回来即过期，下次进入时静默清理、不提示
const touchPlanCache = () => {
  try {
    const raw = sessionStorage.getItem(PLAN_CACHE_KEY)
    if (!raw) return
    const data = JSON.parse(raw) as PlanCachePayload
    if (!data || typeof data.ts !== 'number') return
    sessionStorage.setItem(PLAN_CACHE_KEY, JSON.stringify({ ...data, ts: Date.now() }))
  } catch {
    /* ignore */
  }
}

const touchImgCache = async () => {
  const db = await openImgCacheDb()
  if (!db) return
  try {
    const tx = db.transaction('kv', 'readwrite')
    const store = tx.objectStore('kv')
    const req = store.get('fileList')
    req.onsuccess = () => {
      const rec = req.result
      if (rec && typeof rec.ts === 'number') {
        store.put({ ...rec, ts: Date.now() }, 'fileList')
      }
    }
    await new Promise((resolve, reject) => {
      tx.oncomplete = resolve
      tx.onerror = reject
    })
  } catch {
    /* ignore */
  } finally {
    db.close()
  }
}

// ===== 变高清（Topaz 星光 2.6）：档位以输出长边定义 =====
// 720P（长边 1280）+ 当初 0.3 档高清的 ×2 输出档（长边 1472）+ 1080P（长边 1920），
// 按源视频分辨率换算实际放大倍数，保证不同源档的高清成片尺寸一致；
// 所有档位成片上传前都会按成片比例严格裁剪（video_aspect.normalize_video_aspect）
const UPSCALE_OUTPUT_LONG_EDGES = [1280, 1472, 1920] as const
const formatMp = (w?: number | null, h?: number | null): string => {
  if (!w || !h) return '-'
  return `${((w * h) / 1000000).toFixed(1)}MP`
}

// ===== 预计耗时估算（依据实测耗时表线性插值） =====
// H3 生成实测耗时表（分钟）：像素档 × 时长秒，耗时与像素数、时长均近似线性
const H3_COST_TABLE: Record<number, Record<number, number>> = {
  0.3: { 5: 1.6, 10: 3.3, 15: 4.9 },
  0.5: { 5: 2.8, 10: 5.6, 15: 8.4 },
  0.9: { 5: 4.9, 10: 9.9, 15: 14.9 },
}
// 按档位实际像素 MP 在 0.3/0.5/0.9 档间线性插值（超出范围按端点取值，如 768P≈1.0MP 按 0.9 档）
const estimateH3CostMinutes = (resolution: VideoResolution, duration: VideoDuration): number => {
  const [w, h] = H3_SIZE_TABLE[resolution] || H3_SIZE_TABLE['0.5']
  const mp = Math.min(0.9, Math.max(0.3, (w * h) / 1000000))
  const stops = [0.3, 0.5, 0.9]
  let lo = stops[0]
  let hi = stops[stops.length - 1]
  for (let i = 0; i < stops.length - 1; i++) {
    if (mp >= stops[i] && mp <= stops[i + 1]) {
      lo = stops[i]
      hi = stops[i + 1]
      break
    }
  }
  const t = hi === lo ? 0 : (mp - lo) / (hi - lo)
  return H3_COST_TABLE[lo][duration] + (H3_COST_TABLE[hi][duration] - H3_COST_TABLE[lo][duration]) * t
}

// 超分实测耗时（分钟，快路径）拟合：耗时 ≈ 4.05 × 输出MP × 时长秒/5（实测 9 组数据误差 <2%）
const estimateUpscaleCostMinutes = (srcW: number, srcH: number, scale: number, duration: number): number =>
  (((srcW * srcH) / 1000000) * scale * scale * 4.05 * duration) / 5
// 耗时格式化：60 秒内显示「N 秒」，超过显示「N 分 M 秒」
const formatCost = (s?: number | null): string => {
  if (s == null) return '-'
  if (s < 60) return `${s} 秒`
  return `${Math.floor(s / 60)} 分 ${s % 60} 秒`
}
// 由任务的分辨率档位 + 画面比例得出源视频分辨率（H3 官方尺寸表，multiple of 32）
const H3_SIZE_TABLE: Record<string, [number, number]> = {
  '0.2': [608, 352],
  '0.3': [736, 416],
  '0.4': [864, 480],
  '0.5': [960, 544],
  '0.6': [1056, 608],
  '0.7': [1152, 640],
  '0.8': [1216, 672],
  '0.9': [1280, 736],
  '768P': [1344, 768],
}
const RATIO_VALUE: Record<string, number> = {
  '1:1': 1,
  '4:3': 4 / 3,
  '3:4': 3 / 4,
  '21:9': 21 / 9,
}
const round32 = (v: number) => Math.max(32, Math.round(v / 32) * 32)
const estimateRes = (resolution?: string | null, ratio?: string | null): { w: number; h: number } => {
  const base = H3_SIZE_TABLE[resolution || '0.5'] || H3_SIZE_TABLE['0.5']
  // 16:9 / 9:16 直接用官方表（互为转置）
  if (ratio === '16:9') return strictDims(base[0], base[1], ratio)
  if (ratio === '9:16') return strictDims(base[1], base[0], ratio)
  // 其他比例按面积与宽高比推算，宽高取 32 的倍数；auto 按主流竖屏估算
  const rv = RATIO_VALUE[ratio ?? ''] ?? 9 / 16
  const area = base[0] * base[1]
  const h = round32(Math.sqrt(area / rv))
  // 成片上传前已按严格比例裁剪，尺寸推算与超分提交统一使用裁剪后的尺寸
  return strictDims(round32(h * rv), h, ratio)
}
const estimateSourceRes = (task: AIVideoTask | null): { w: number; h: number } | null =>
  task ? estimateRes(task.resolution, task.ratio) : null
const evenDim = (v: number): number => Math.max(2, Math.round(v / 2) * 2)
type UpscaleTierOption = { scale: number; w: number; h: number }
// 按源分辨率换算每个输出档的实际倍数；目标长边小于源长边时按 1.0（只增强不缩小）
const upscaleTierOptions = (source: { w: number; h: number } | null): UpscaleTierOption[] => {
  if (!source || !source.w || !source.h) return []
  const longEdge = Math.max(source.w, source.h)
  return UPSCALE_OUTPUT_LONG_EDGES.map((target) => {
    const scale = Number(Math.max(1, target / longEdge).toFixed(4))
    return { scale, w: evenDim(source.w * scale), h: evenDim(source.h * scale) }
  })
}

interface ProductOptionItem {
  id: number
  product_code: string
  name: string
  images: string[]
}

const MARKET_OPTIONS: { label: string; value: VideoMarket }[] = [
  { label: '美国', value: 'US' },
  { label: '加拿大', value: 'CA' },
  { label: '澳大利亚', value: 'AU' },
  { label: '英国', value: 'UK' },
  { label: '德国', value: 'DE' },
  { label: '奥地利', value: 'AT' },
  { label: '瑞士', value: 'CH' },
  { label: '法国', value: 'FR' },
  { label: '西班牙', value: 'ES' },
  { label: '墨西哥', value: 'MX' },
  { label: '意大利', value: 'IT' },
  { label: '日本', value: 'JP' },
  { label: '韩国', value: 'KR' },
  { label: '巴西', value: 'BR' },
  { label: '中东', value: 'ME' },
  { label: '东南亚', value: 'SEA' },
]

const getMarketLabel = (m: VideoMarket): string =>
  MARKET_OPTIONS.find((opt) => opt.value === m)?.label || m

// 目标市场 → 默认口播语言（口播语言选“自动”时生效）
const MARKET_LANGUAGE_NAME: Record<VideoMarket, string> = {
  US: '英语',
  CA: '英语',
  AU: '英语',
  UK: '英语（英式拼写）',
  DE: '德语',
  AT: '德语',
  CH: '德语',
  FR: '法语',
  ES: '西班牙语',
  MX: '西班牙语',
  IT: '意大利语',
  JP: '日语',
  KR: '韩语',
  BR: '葡萄牙语',
  ME: '阿拉伯语',
  SEA: '英语（按平台可切换泰语/越南语/印尼语）',
  CN: '中文',
}

const VOICEOVER_LANGUAGE_LABELS: Record<Exclude<VoiceoverLanguage, 'auto'>, string> = {
  English: '英语',
  German: '德语',
  French: '法语',
  Spanish: '西班牙语',
  Italian: '意大利语',
  Japanese: '日语',
  Korean: '韩语',
  Portuguese: '葡萄牙语',
  Arabic: '阿拉伯语',
}

const VOICEOVER_LANGUAGE_OPTIONS: { label: string; value: VoiceoverLanguage }[] = [
  { label: '自动（跟随目标市场）', value: 'auto' },
  ...(Object.keys(VOICEOVER_LANGUAGE_LABELS) as Exclude<VoiceoverLanguage, 'auto'>[]).map((value) => ({
    label: `${value} ${VOICEOVER_LANGUAGE_LABELS[value]}`,
    value,
  })),
]

// 视频类型：口播带货=现有方案逻辑（含口播台词）；产品展示=纯画面展示拍摄方案（无台词）
const VIDEO_TYPE_OPTIONS: { label: string; desc: string; value: VideoType }[] = [
  { label: '口播带货', desc: '模特出镜口播带货台词', value: '口播带货' },
  { label: '产品展示', desc: '纯画面展示，无口播台词', value: '产品展示' },
]

const MODEL_OPTIONS: { label: string; desc: string; value: VideoModel }[] = [
  { label: 'MiniMax H3', desc: '适合批量测款与日常上新', value: 'minimax-h3' },
]

// 分辨率档位已从页面移除选择，统一固定 0.5 档
const H3_FIXED_RESOLUTION: VideoResolution = '0.5'

// MiniMax H3 仅支持 5 / 10 / 15 秒三档时长
const DURATION_MARKS: Record<number, React.ReactNode> = {
  5: '5',
  10: '10',
  15: '15',
}

// 参考图片中的视频比例样式：小方块图标 + 文字，4 个一行
const RATIO_OPTIONS: { label: string; value: VideoRatio; w: number; h: number }[] = [
  { label: '9:16', value: '9:16', w: 15, h: 26 },
  { label: '16:9', value: '16:9', w: 26, h: 15 },
  { label: '1:1', value: '1:1', w: 22, h: 22 },
  { label: '4:3', value: '4:3', w: 26, h: 20 },
  { label: '3:4', value: '3:4', w: 20, h: 26 },
  { label: '21:9', value: '21:9', w: 28, h: 12 },
]

interface ProductDraft {
  product_name_cn: string
  product_size: string
  target_audience: string
  details: string
}

const AICreationCenter: React.FC = () => {
  const { currentTheme } = useTheme()
  const { hasPermission } = useAuth()
  const [fileList, setFileList] = useState<UploadFile[]>([])
  const [result, setResult] = useState<AmazonProductAnalysisResult | null>(null)
  const [concepts, setConcepts] = useState<VideoConcept[] | null>(null)
  const [conceptsDirty, setConceptsDirty] = useState(false)
  const [loading, setLoading] = useState(false)
  const [market, setMarket] = useState<VideoMarket>('US')
  const [videoType, setVideoType] = useState<VideoType>('口播带货')
  const [voiceoverLanguage, setVoiceoverLanguage] = useState<VoiceoverLanguage>('auto')
  const [duration, setDuration] = useState<VideoDuration>(15)
  const [ratio, setRatio] = useState<VideoRatio>('9:16')
  const [model, setModel] = useState<VideoModel>('minimax-h3')
  const [promptText, setPromptText] = useState('')
  // 人工填写的品名：生成方案前必填，AI 不再自动识别命名
  const [productName, setProductName] = useState('')
  const [planModalOpen, setPlanModalOpen] = useState(false)
  const [planRefreshLeft, setPlanRefreshLeft] = useState(2)
  const [productInfoExpanded, setProductInfoExpanded] = useState(false)
  const [draftProduct, setDraftProduct] = useState<ProductDraft | null>(null)
  const [productDraftDirty, setProductDraftDirty] = useState(false)
  const [history, setHistory] = useState<AIVideoTask[]>([])
  const [tasksLoading, setTasksLoading] = useState(false)
  // 失败任务重试中标记（一次只允许一个重试请求，防止重复提交）
  const [retryingId, setRetryingId] = useState<number | null>(null)
  const [previewTask, setPreviewTask] = useState<AIVideoTask | null>(null)
  // 详情弹窗内编辑品名：行内输入 + 保存（同步任务标题与关联品名）
  const [previewTitleEditing, setPreviewTitleEditing] = useState(false)
  const [previewTitleDraft, setPreviewTitleDraft] = useState('')
  const [previewTitleSaving, setPreviewTitleSaving] = useState(false)
  // 生成历史缩略图大图预览：记录当前打开的历史项 id 与图片下标（受控，支持"+N"直达后面的图）
  const [historyPreview, setHistoryPreview] = useState<{ id: number; index: number } | null>(null)
  // ===== 绑定至产品 / 变高清（仅已完成任务）=====
  const [bindModalOpen, setBindModalOpen] = useState(false)
  const [bindTask, setBindTask] = useState<AIVideoTask | null>(null)
  // 变高清前置确认：月销量门槛提示（取消 / 已满足），点「已满足」才进分辨率选择弹窗
  const [upscaleConfirmOpen, setUpscaleConfirmOpen] = useState(false)
  const [upscaleConfirmTask, setUpscaleConfirmTask] = useState<AIVideoTask | null>(null)
  // 申请备注（选填）：如满足月销量 50 的 SKU，随申请一起给审批人看
  const [upscaleConfirmRemark, setUpscaleConfirmRemark] = useState('')
  const [upscaleModalOpen, setUpscaleModalOpen] = useState(false)
  const [upscaleTask, setUpscaleTask] = useState<AIVideoTask | null>(null)
  const [upscaleRes, setUpscaleRes] = useState<{ w: number; h: number } | null>(null)
  const [upscaleScale, setUpscaleScale] = useState<number | null>(null)
  const [upscaleSubmitting, setUpscaleSubmitting] = useState(false)
  const [hoverId, setHoverId] = useState<number | null>(null)
  const [activeHistoryId, setActiveHistoryId] = useState<number | null>(null)
  const localInputRef = useRef<HTMLInputElement>(null)
  const [uploadAreaHover, setUploadAreaHover] = useState(false)
  const [productModalOpen, setProductModalOpen] = useState(false)
  const [productSearchText, setProductSearchText] = useState('')
  const [productKeyword, setProductKeyword] = useState('')
  const [productOptions, setProductOptions] = useState<ProductOptionItem[]>([])
  const [productTotal, setProductTotal] = useState(0)
  const [productPage, setProductPage] = useState(1)
  const [productPageSize, setProductPageSize] = useState(PRODUCT_PAGE_SIZE)
  const [productLoading, setProductLoading] = useState(false)
  const [selectedImageUrls, setSelectedImageUrls] = useState<string[]>([])
  // 从产品库选图时记录来源产品（编码/品名随任务落库）
  const [selectedProducts, setSelectedProducts] = useState<ProductOptionItem[]>([])

  // 参考图变动后：旧方案与商品分析全部失效（否则旧产品名会混入下一次方案生成）
  const invalidatePlans = () => {
    setConceptsDirty(true)
    setResult(null)
    setDraftProduct(null)
    setProductDraftDirty(false)
  }

  // 追加本地图片文件（校验类型与数量上限）—— 改图后方案失效，需重新生成
  const appendFiles = (files: File[]) => {
    const images = files.filter((f) => f.type?.startsWith('image/'))
    if (images.length < files.length) {
      message.error('存在非图片文件，已自动忽略')
    }
    if (images.length > 0) invalidatePlans()
    setFileList((prev) => {
      const remain = MAX_IMAGES - prev.length
      if (images.length > remain) {
        message.warning(`最多上传 ${MAX_IMAGES} 张图片`)
      }
      const accepted = images.slice(0, Math.max(0, remain))
      const items: UploadFile[] = accepted.map((f, i) => ({
        uid: `local-${Date.now()}-${i}-${f.name}`,
        name: f.name,
        status: 'done',
        thumbUrl: URL.createObjectURL(f),
        originFileObj: f,
      }))
      return [...prev, ...items]
    })
  }

  const handleLocalFileSelect = (e: React.ChangeEvent<HTMLInputElement>) => {
    const files = Array.from(e.target.files || [])
    if (files.length > 0) appendFiles(files)
    e.target.value = ''
  }

  const handleRemoveImage = (uid: string) => {
    invalidatePlans()
    const target = fileList.find((f) => f.uid === uid)
    if (target?.thumbUrl?.startsWith('blob:')) URL.revokeObjectURL(target.thumbUrl)
    const next = fileList.filter((f) => f.uid !== uid)
    setFileList(next)
    // 产品图片被移除后同步取消该产品标记，防止下个任务误挂上一个产品编码
    const remainUrls = new Set(
      next.map((f) => f.url || f.thumbUrl).filter((u): u is string => !!u),
    )
    setSelectedProducts((prev) =>
      prev.filter((p) => (p.images || []).some((u) => remainUrls.has(u))),
    )
  }

  const handleClear = () => {
    fileList.forEach((f) => {
      if (f.thumbUrl?.startsWith('blob:')) URL.revokeObjectURL(f.thumbUrl)
    })
    setFileList([])
    setSelectedProducts([])
    setResult(null)
    setConcepts(null)
    setConceptsDirty(false)
    setPromptText('')
    setProductName('')
    setPlanRefreshLeft(2)
    setPlanModalOpen(false)
  }

  // 当前生效的口播语言名称：指定语言优先，否则跟随目标市场
  const resolveVoiceoverLanguageName = (): string =>
    voiceoverLanguage === 'auto'
      ? MARKET_LANGUAGE_NAME[market]
      : VOICEOVER_LANGUAGE_LABELS[voiceoverLanguage]

  const getRatioLabel = (r: VideoRatio): string =>
    RATIO_OPTIONS.find((opt) => opt.value === r)?.label || r

  const getModelLabel = (m: VideoModel): string =>
    MODEL_OPTIONS.find((opt) => opt.value === m)?.label || m

  // 目标语言展示：「自动」跟随市场，否则显示语言中文名
  const getVoiceoverLabel = (item: AIVideoTask): string => {
    const lang = item.voiceover_language
    if (!lang || lang === '自动') {
      return `自动（${MARKET_LANGUAGE_NAME[item.market] || '英语'}）`
    }
    return VOICEOVER_LANGUAGE_LABELS[lang as Exclude<VoiceoverLanguage, 'auto'>] || lang
  }

  // 提示词摘要：最多 30 字，超出省略
  const truncatePrompt = (p: string): string => (p.length > 30 ? `${p.slice(0, 30)}…` : p)

  // 分镜文本：新方案输出 [镜头X]：时间码 | 标签 + [内容]：画面描述；口播：台词
  const formatShotText = (shot: VideoConcept['storyboard'][0], idx: number): string => {
    const numText = ['一', '二', '三', '四', '五', '六', '七', '八', '九', '十', '十一', '十二', '十三', '十四'][idx] || String(idx + 1)
    const head = `[镜头${numText}]：${shot.timestamp}${shot.shot_purpose ? ` | ${shot.shot_purpose}` : ''}`
    const desc =
      shot.description ||
      [
        shot.shot_type,
        shot.camera_movement,
        shot.character_action,
        shot.character_expression,
        shot.product_action,
        shot.product_position,
        shot.composition,
        shot.environment,
      ]
        .filter(Boolean)
        .join('，')
    const content = `[内容]：${desc}${shot.voiceover ? `；口播：${shot.voiceover}` : ''}`
    return `${head}\n${content}`
  }

  const formatSelectedConcept = (concept: VideoConcept): string => {
    const lines: string[] = []
    if (videoType !== '产品展示') {
      lines.push(`[目标语言]：${resolveVoiceoverLanguageName()}口播`)
    }
    lines.push(`[情节]：${concept.story}`)
    lines.push(`[模特]：${concept.character}`)
    lines.push(`[环境]：${concept.environment}`)
    lines.push(`[音乐]：${concept.music}`)
    lines.push(`[分镜]：`)
    concept.storyboard.forEach((shot, idx) => {
      lines.push(formatShotText(shot, idx))
    })
    return lines.join('\n')
  }

  // ===== 生成历史（后端任务表）：进入页面拉取，未完成的任务每 15 秒轮询一次 =====
  const [historyPage, setHistoryPage] = useState(1)
  const [historyPageSize, setHistoryPageSize] = useState(20)
  const [historyTotal, setHistoryTotal] = useState(0)
  const [historyKeyword, setHistoryKeyword] = useState('')
  // 绑定状态页签：all=全部 / unbound=未绑定 / bound=已绑定
  const [historyBindFilter, setHistoryBindFilter] = useState<'all' | 'unbound' | 'bound'>('all')
  // 视频类型筛选：all=全部 / 口播带货 / 产品展示
  const [historyTypeFilter, setHistoryTypeFilter] = useState<'all' | '口播带货' | '产品展示'>('all')
  const [cancellingId, setCancellingId] = useState<number | null>(null)
  // 成片下载中（后端代理 TOS 流式返回，文件名：产品名称_视频类型_站点.mp4）
  const [downloadingId, setDownloadingId] = useState<number | null>(null)
  // 插队弹窗：排队任务选择「取消当前执行中任务」或「等待当前执行中任务完成后执行」
  const [prioritizeTask, setPrioritizeTask] = useState<AIVideoTask | null>(null)
  const [prioritizeMode, setPrioritizeMode] = useState<'interrupt' | 'wait'>('interrupt')
  const [prioritizingId, setPrioritizingId] = useState<number | null>(null)
  const keywordTimerRef = useRef<number | null>(null)
  // 图片缓存恢复完成前禁止写入缓存，防止挂载时空列表先把 IndexedDB 里的图片清掉
  const fileListCacheReadyRef = useRef(false)

  const loadTasks = async (
    page = historyPage,
    size = historyPageSize,
    kw = historyKeyword,
    bind = historyBindFilter,
    type = historyTypeFilter,
  ) => {
    setTasksLoading(true)
    try {
      const resp = await aiCreationApi.listVideoTasks(page, size, kw, bind, type)
      const items = resp.data.data.items || []
      const total = resp.data.data.total || 0
      setHistory(items)
      setHistoryTotal(total)
      cachedHistory = { items, total, page, pageSize: size, keyword: kw, bind, type }
    } catch {
      // 拉取失败时保留原有列表，避免界面闪烁
    } finally {
      setTasksLoading(false)
    }
  }

  // 方案生成成功后的统一落位（含缓存写入）：handleGeneratePlans 与切页接续恢复共用
  const applyPlanResult = (
    data: { product: AmazonProductAnalysisResult; concepts: VideoConcept[] },
    isRefresh: boolean,
    productForState?: AmazonProductAnalysisResult,
  ) => {
    // 品名以人工填写为准：AI 返回卡片里的名称强制回写为人工品名，避免模型另起命名
    const manual = productName.trim()
    const finalResult = productForState
      ? productForState
      : manual
        ? { ...data.product, product_name_cn: manual }
        : data.product
    setResult(finalResult)
    setConcepts(data.concepts)
    setConceptsDirty(false)
    // 商品信息默认展开：打开弹窗即可查看/修改，保存后可刷新方案
    setProductInfoExpanded(true)
    setDraftProduct(buildProductDraft(finalResult))
    setProductDraftDirty(false)
    setPlanModalOpen(true)
    if (isRefresh) {
      setPlanRefreshLeft((n) => n - 1)
    } else {
      setPlanRefreshLeft(2)
    }
    message.success(isRefresh ? '已重新生成 3 套方案' : '已生成 3 套方案，请选择一套')
    // 组件已卸载时（切页后请求才完成）setter 全部无效，显式写缓存保证切回后可恢复
    writePlanCache({
      result: finalResult,
      concepts: data.concepts,
      conceptsDirty: false,
      planRefreshLeft: isRefresh ? planRefreshLeft - 1 : 2,
      planModalOpen: true,
      selectedProducts,
      promptText,
    })
  }

  useEffect(() => {
    // 切页返回：先用上次「全部/第1页/无搜索」的快照秒开列表，再由 loadTasks 后台刷新
    if (
      cachedHistory &&
      cachedHistory.page === 1 &&
      cachedHistory.pageSize === historyPageSize &&
      !cachedHistory.keyword &&
      cachedHistory.bind === 'all' &&
      cachedHistory.type === 'all'
    ) {
      setHistory(cachedHistory.items)
      setHistoryTotal(cachedHistory.total)
    }
    loadTasks(1)
    setHistoryPage(1)
    // 恢复 30 分钟内的方案缓存（切页/刷新回来不丢已生成的方案）
    const cached = readPlanCache()
    if (cached) {
      setResult(cached.result)
      setConcepts(cached.concepts)
      setConceptsDirty(cached.conceptsDirty)
      setPlanRefreshLeft(cached.planRefreshLeft)
      setSelectedProducts(cached.selectedProducts)
      setPromptText(cached.promptText)
      if (cached.planModalOpen && cached.concepts && cached.concepts.length > 0) {
        // 商品信息默认展开，与新生成方案后的展示一致
        if (cached.result) {
          setProductInfoExpanded(true)
          setDraftProduct(buildProductDraft(cached.result))
          setProductDraftDirty(false)
        }
        setPlanModalOpen(true)
      }
      if (cached.result || (cached.concepts && cached.concepts.length > 0)) {
        message.info('已恢复 10 分钟内生成的方案')
      }
    }
    // 生成中切页再切回：接续等待进行中的请求，完成后直接展示
    if (inflightPlanReq) {
      setLoading(true)
      inflightPlanReq
        .then((res) => {
          if (res.data?.success && res.data?.data) {
            applyPlanResult(res.data.data, false)
          }
        })
        .catch(() => {})
        .finally(() => setLoading(false))
    }
    // 恢复参考图片：SPA 切页用内存快照；页面刷新后 blob 地址失效，从 IndexedDB 恢复 File 并重建预览
    if (cachedFileList && cachedFileList.length > 0) {
      setFileList(cachedFileList)
      fileListCacheReadyRef.current = true
    } else {
      readImgCache().then((items) => {
        if (items.length > 0) setFileList(items)
        fileListCacheReadyRef.current = true
      })
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])

  // 方案相关状态变化时同步临时缓存（选择方案/编辑提示词/关闭弹窗/清空等自动更新或失效）
  useEffect(() => {
    writePlanCache({
      result,
      concepts,
      conceptsDirty,
      planRefreshLeft,
      planModalOpen,
      selectedProducts,
      promptText,
    })
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [result, concepts, conceptsDirty, planRefreshLeft, planModalOpen, selectedProducts, promptText])

  // 参考图片变化时同步缓存（内存快照 + IndexedDB，跨刷新可恢复 File）；恢复完成前不写入
  useEffect(() => {
    if (!fileListCacheReadyRef.current) return
    cachedFileList = fileList
    saveImgCache(fileList)
  }, [fileList])

  // 停留心跳：每分钟刷新两类缓存的时间戳——只要停留在 AI 视频页就一直保持不过期；
  // 切到其他页面后时间戳冻结，超过 10 分钟未回来即过期，下次进入时静默清理（无提示）
  useEffect(() => {
    const timer = window.setInterval(() => {
      touchPlanCache()
      touchImgCache()
    }, 60_000)
    return () => window.clearInterval(timer)
  }, [])

  // 历史搜索：300ms 防抖后回到第 1 页重新加载
  const handleHistoryKeywordChange = (kw: string) => {
    setHistoryKeyword(kw)
    if (keywordTimerRef.current) window.clearTimeout(keywordTimerRef.current)
    keywordTimerRef.current = window.setTimeout(() => {
      setHistoryPage(1)
      loadTasks(1, historyPageSize, kw)
    }, 300)
  }

  // 绑定状态页签切换：回到第 1 页重新加载
  const handleHistoryBindFilterChange = (v: 'all' | 'unbound' | 'bound') => {
    setHistoryBindFilter(v)
    loadTasks(1, historyPageSize, historyKeyword, v, historyTypeFilter)
  }

  // 视频类型筛选切换：回到第 1 页重新加载
  const handleHistoryTypeFilterChange = (v: 'all' | '口播带货' | '产品展示') => {
    setHistoryTypeFilter(v)
    loadTasks(1, historyPageSize, historyKeyword, historyBindFilter, v)
  }

  // 历史列表初次加载已由上面的挂载 effect（含缓存恢复）统一处理，这里不再重复请求

  useEffect(() => {
    const running = history.some((t) => t.status === '排队中' || t.status === '生成中')
    if (!running) return
    const timer = window.setInterval(() => loadTasks(historyPage), 15000)
    return () => window.clearInterval(timer)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [history, historyPage, historyPageSize, historyKeyword, historyBindFilter, historyTypeFilter])

  // 下载 URL 图片为 Blob：先浏览器直连，被 CORS 拦截或网络失败时改走后端代理
  const fetchImageBlob = async (url: string): Promise<Blob | null> => {
    try {
      const resp = await fetch(url)
      if (resp.ok) return await resp.blob()
    } catch {
      // 直连失败（跨域等），尝试后端代理
    }
    try {
      const resp = await aiCreationApi.proxyImage(url)
      return resp.data
    } catch {
      return null
    }
  }

  // 收集所有图片为 File：本地文件直接用，产品图片 URL 并行下载转 File（串行取图会让
  // 编辑回填场景的提交等待数十秒）
  const collectFilesFrom = async (items: UploadFile[]): Promise<File[]> => {
    const results: (File | null)[] = []
    const urlEntries: { idx: number; url: string; name: string }[] = []
    items.forEach((f, i) => {
      if (f.originFileObj instanceof File) {
        results[i] = f.originFileObj
      } else if (f.url || f.thumbUrl) {
        urlEntries.push({ idx: i, url: f.url || f.thumbUrl!, name: f.name || `image-${f.uid}.jpg` })
      }
    })
    await Promise.all(
      urlEntries.map(async ({ idx, url, name }) => {
        const blob = await fetchImageBlob(url)
        if (blob) {
          results[idx] = new File([blob], name, { type: blob.type || 'image/jpeg' })
        }
      })
    )
    return results.filter((f): f is File => !!f)
  }
  const collectFiles = (): Promise<File[]> => collectFilesFrom(fileList)

  // 复制二次优化后的 H3 提示词
  const copyH3Prompt = async (text: string) => {
    try {
      await navigator.clipboard.writeText(text)
      message.success('已复制 H3 提示词')
    } catch {
      message.error('复制失败，请手动选择复制')
    }
  }

  // 生成三套方案（新方案）：一次调用完成商品分析 + 3 套口播方案
  const handleGeneratePlans = async (
    isRefresh = false,
    confirmedCard?: string,
    productForState?: AmazonProductAnalysisResult,
  ) => {
    // 先置 loading 再取图：URL 图并行下载仍可能耗时数秒，避免按钮无反馈
    setLoading(true)
    // 品名必须人工填写：AI 不再自动识别命名，人工品名随 confirmed_card 交给 AI 直接采用
    const manualName = (productForState?.product_name_cn || productName).trim()
    if (!manualName) {
      message.warning('请先填写产品名称再生成方案')
      setLoading(false)
      return
    }
    const files = await collectFiles()

    if (files.length === 0) {
      message.warning('请先上传商品图片')
      setLoading(false)
      return
    }
    if (isRefresh && planRefreshLeft <= 0) {
      setLoading(false)
      return
    }

    let reqPromise: InflightPlanPromise | null = null
    try {
      reqPromise = aiCreationApi.generateVoiceoverPlans(files, {
        duration,
        target_market: getMarketLabel(market),
        voiceover_language: voiceoverLanguage,
        video_type: videoType,
        aspect_ratio: ratio,
        product_name: manualName,
        avoid_types:
          isRefresh && concepts
            ? concepts.map((c) => c.marketing_goal).filter(Boolean)
            : undefined,
        confirmed_card: confirmedCard || `[产品名称] ${manualName}`,
      })
      // 注册进行中请求：生成期间切页后，切回时可接续恢复结果
      inflightPlanReq = reqPromise
      const res = await reqPromise
      if (res.data?.success && res.data?.data) {
        applyPlanResult(res.data.data, isRefresh, productForState)
      } else {
        message.error('方案生成异常，请稍后重试')
      }
    } catch (error: any) {
      const msg = error.response?.data?.detail || error.message || '方案生成失败'
      message.error(msg)
    } finally {
      if (inflightPlanReq && inflightPlanReq === reqPromise) inflightPlanReq = null
      setLoading(false)
    }
  }

  // 选择方案：只填入提示词，不写入生成历史（历史仅在点「立即生成」时记录）
  const handleSelectPlan = (idx: number) => {
    if (!concepts || !concepts[idx]) return
    const concept = concepts[idx]
    setPromptText(formatSelectedConcept(concept))
    setPlanModalOpen(false)
    message.success(`已选择方案 ${['一', '二', '三'][idx]}，提示词已填入`)
  }

  // 立即生成：提交 MiniMax H3 视频生成任务，任务状态与成片由后端轮询回写
  const handleGenerateVideo = async () => {
    if (fileList.length === 0) {
      message.warning('请先上传商品图片')
      return
    }
    if (!promptText.trim()) {
      message.warning('请先生成或填写视频提示词')
      return
    }
    // 编辑回填后重新生成：沿用原任务的标题与产品信息，避免丢失后落到默认值
    const restored = activeHistoryId ? history.find((h) => h.id === activeHistoryId) : null
    const title = result?.product_name_cn || result?.product_name_en || restored?.title || '视频生成任务'
    // 产品归属（蓝字）只跟当前参考图的真实来源走：
    // 清空/换成纯本地传图后，不再沿用旧产品或编辑回填历史的 product_code
    const fileUrls = fileList.map((f) => f.url || f.thumbUrl).filter((u): u is string => !!u)
    const urlSet = new Set(fileUrls)
    const activeProducts = selectedProducts.filter((p) => (p.images || []).some((u) => urlSet.has(u)))
    const historyImages = restored?.images || []
    const fromHistoryOnly = !activeProducts.length && historyImages.length > 0
      && fileUrls.length > 0 && fileUrls.every((u) => historyImages.includes(u))
    const productCode = activeProducts[0]?.product_code || (fromHistoryOnly ? restored?.product_code : '') || ''
    const productName = activeProducts[0]?.name || (fromHistoryOnly ? restored?.product_name : '') || ''
    // 先置 loading 再取图：URL 图下载可能耗时数秒，避免按钮无反馈
    setLoading(true)
    const files = await collectFiles()
    if (files.length === 0) {
      message.warning('参考图片读取失败，请重新上传')
      setLoading(false)
      return
    }
    try {
      const resp = await aiCreationApi.generateVideo(files, {
        prompt: promptText,
        duration,
        resolution: H3_FIXED_RESOLUTION,
        ratio,
        model,
        market,
        voiceover_language: voiceoverLanguage,
        video_type: videoType,
        title,
        product_code: productCode,
        product_name: productName,
      })
      const task = resp.data.data
      // 新任务在最前：跳回第 1 页刷新
      setHistoryPage(1)
      loadTasks(1)
      setActiveHistoryId(task.id)
      message.success('视频生成任务已提交，排队中')
    } catch (e: any) {
      message.error(e?.response?.data?.detail || '提交视频生成任务失败')
    } finally {
      setLoading(false)
    }
  }

  // 编辑：把该条历史的参考图、提示词与全部参数回填到左侧方案
  // 左侧已有内容时先确认，避免误覆盖
  const applyRestore = (item: AIVideoTask) => {
    // 替换上传区图片前先释放旧的 blob 地址
    fileList.forEach((f) => {
      if (f.thumbUrl?.startsWith('blob:')) URL.revokeObjectURL(f.thumbUrl)
    })
    setFileList(
      (item.images || []).map((url, i) => ({
        uid: `history-${item.id}-${i}`,
        name: `参考图${i + 1}.jpg`,
        status: 'done' as const,
        url,
        thumbUrl: url,
      }))
    )
    setMarket(item.market)
    setModel(item.model)
    setDuration(item.duration)
    setRatio(item.ratio)
    setVideoType(item.video_type === '产品展示' ? '产品展示' : '口播带货')
    if (item.voiceover_language) {
      setVoiceoverLanguage(
        (item.voiceover_language === '自动' ? 'auto' : item.voiceover_language) as VoiceoverLanguage
      )
    }
    setPromptText(item.prompt)
    // 回填该历史的品名：重新生成方案时继续沿用人工品名
    setProductName(item.product_name || item.title || '')
    // 恢复编辑来源的产品信息：重新生成时标题与产品关联不再丢失
    setSelectedProducts(
      item.product_code
        ? [{ id: 0, product_code: item.product_code, name: item.product_name || '', images: [] }]
        : []
    )
    setActiveHistoryId(item.id)
    // 图片与参数已换，原方案与商品分析失效，需重新生成
    invalidatePlans()
    message.success('已填入该历史的参考图、提示词与参数')
  }

  const restoreHistory = (item: AIVideoTask) => {
    const hasExisting = fileList.length > 0 || promptText.trim().length > 0
    if (!hasExisting) {
      applyRestore(item)
      return
    }
    Modal.confirm({
      title: '覆盖当前内容？',
      content: '左侧已上传的参考图和已填写的提示词、参数将被该历史记录覆盖，确定继续吗？',
      okText: '覆盖',
      okButtonProps: { danger: true },
      cancelText: '取消',
      onOk: () => applyRestore(item),
    })
  }

  const removeHistory = (id: number) => {
    Modal.confirm({
      title: '确认删除',
      content: '删除后不可恢复，确定要删除该条生成记录吗？',
      centered: true,
      okText: '删除',
      okButtonProps: { danger: true },
      cancelText: '取消',
      onOk: async () => {
        setActiveHistoryId((prev) => (prev === id ? null : prev))
        try {
          await aiCreationApi.deleteVideoTask(id)
          // 当前页删空且不是第 1 页时回退上一页，否则刷新当前页
          if (history.length <= 1 && historyPage > 1) {
            setHistoryPage(historyPage - 1)
            loadTasks(historyPage - 1)
          } else {
            loadTasks()
          }
        } catch {
          message.error('删除失败，请稍后重试')
        }
      },
    })
  }

  // ===== 失败任务重试：用历史存储的参考图与原参数重新提交（生成新任务记录，原记录保留）=====
  // 取消排队中/生成中的任务：确认后调用取消接口（同步移除/中断 ComfyUI 任务）
  const confirmCancelTask = (item: AIVideoTask) => {
    Modal.confirm({
      title: '取消该任务？',
      content: `「${item.title}」将被取消，ComfyUI 中排队/执行中的任务也会同步移除，确定继续吗？`,
      centered: true,
      okText: '取消任务',
      okButtonProps: { danger: true },
      cancelText: '再想想',
      onOk: async () => {
        setCancellingId(item.id)
        try {
          const resp = await aiCreationApi.cancelVideoTask(item.id)
          message.success(resp.data.message || '任务已取消')
          loadTasks()
        } catch (e: any) {
          message.error(e?.response?.data?.detail || '取消失败，请稍后重试')
        } finally {
          setCancellingId(null)
        }
      },
    })
  }

  // ===== 排队任务插队：弹窗选择插队方式后调用后端重排 ComfyUI 队列 =====
  const openPrioritizeModal = (item: AIVideoTask) => {
    setPrioritizeMode('interrupt')
    setPrioritizeTask(item)
  }

  const handlePrioritizeSubmit = async () => {
    if (!prioritizeTask || prioritizingId != null) return
    setPrioritizingId(prioritizeTask.id)
    try {
      const resp = await aiCreationApi.prioritizeVideoTask(prioritizeTask.id, prioritizeMode)
      message.success(resp.data.message || '已插队')
      setPrioritizeTask(null)
      loadTasks()
    } catch (e: any) {
      message.error(e?.response?.data?.detail || '插队失败，请稍后重试')
    } finally {
      setPrioritizingId(null)
    }
  }

  const retryTask = async (item: AIVideoTask) => {
    if (retryingId != null) return
    setRetryingId(item.id)
    try {
      // 原位重试：后端智能恢复（ComfyUI 可接续则接续收片），
      // 否则服务端直接下载历史参考图并复用原记录重新提交，无需前端取图
      const resp = await aiCreationApi.recoverVideoTask(item.id)
      message.success(resp.data.message || '已重新提交生成，排队中')
      setActiveHistoryId(item.id)
      loadTasks()
    } catch (e: any) {
      message.error(e?.response?.data?.detail || '重试失败，请稍后再试')
    } finally {
      setRetryingId(null)
    }
  }

  // 下载成片：与高清处理页一致走后端代理（跨域 <a download> 不生效）
  const handleDownloadVideo = async (item: AIVideoTask) => {
    if (downloadingId != null) return
    setDownloadingId(item.id)
    message.loading({ content: '正在下载视频，请稍候...', key: `dl-${item.id}`, duration: 0 })
    try {
      const res = await aiCreationApi.downloadVideoTask(item.id)
      const url = window.URL.createObjectURL(new Blob([res.data], { type: 'video/mp4' }))
      const link = document.createElement('a')
      link.href = url
      const stem = [
        item.product_name || item.title || `AI视频-${item.id}`,
        item.video_type || '视频',
        item.market || '',
      ].filter(Boolean).join('_')
      link.download = `${stem}.mp4`
      document.body.appendChild(link)
      link.click()
      document.body.removeChild(link)
      window.URL.revokeObjectURL(url)
      message.success('下载成功')
    } catch {
      message.error('下载失败，请稍后重试')
    } finally {
      message.destroy(`dl-${item.id}`)
      setDownloadingId(null)
    }
  }

  // ===== 绑定至产品 / 变高清 =====
  // 详情弹窗：列表接口不返回 h3_prompt 长文本，先立即打开已有数据，再按需补拉完整详情
  const openPreviewModal = (item: AIVideoTask) => {
    setPreviewTask(item)
    setPreviewTitleEditing(false)
    setPreviewTitleDraft('')
    if (item.h3_prompt) return
    aiCreationApi
      .getVideoTask(item.id)
      .then((resp) => {
        const detail = resp.data?.data
        if (detail?.h3_prompt) {
          setPreviewTask((prev) => (prev && prev.id === item.id ? { ...prev, ...detail } : prev))
        }
      })
      .catch(() => {})
  }

  const openBindModal = (item: AIVideoTask) => {
    setBindTask(item)
    setBindModalOpen(true)
  }

  // 点「变高清」：先弹月销量门槛提示（不直接提交/不直接进分辨率选择）
  const openUpscaleConfirm = (item: AIVideoTask) => {
    setUpscaleConfirmTask(item)
    setUpscaleConfirmRemark('')
    setUpscaleConfirmOpen(true)
  }

  // 提示弹窗点「已满足」：关闭提示，再打开分辨率选择弹窗（提交后进入审批）
  const handleUpscaleConfirmOk = () => {
    const item = upscaleConfirmTask
    setUpscaleConfirmOpen(false)
    setUpscaleConfirmTask(null)
    if (item) openUpscaleModal(item)
  }

  const openUpscaleModal = (item: AIVideoTask) => {
    setUpscaleTask(item)
    // 分辨率档位 + 画面比例直接换算；默认选「原 0.3 高清 ×2」档（长边 1472），与历史默认一致
    const res = estimateSourceRes(item)
    setUpscaleRes(res)
    setUpscaleScale(upscaleTierOptions(res)[1]?.scale ?? upscaleTierOptions(res)[0]?.scale ?? null)
    setUpscaleModalOpen(true)
  }

  // 详情弹窗内保存修改后的品名：更新任务标题，原记录有品名时同步更新
  const savePreviewTitle = async () => {
    if (!previewTask) return
    const title = previewTitleDraft.trim()
    if (!title) {
      message.warning('品名不能为空')
      return
    }
    setPreviewTitleSaving(true)
    try {
      const resp = await aiCreationApi.updateVideoTask(previewTask.id, {
        title,
        product_name: previewTask.product_name ? title : undefined,
      })
      const updated = resp.data?.data
      if (updated) {
        setPreviewTask((prev) => (prev && prev.id === updated.id ? { ...prev, ...updated } : prev))
        // 当前正在编辑该历史时，同步左侧方案卡片名称，避免编辑回填拿到旧品名
        if (activeHistoryId === updated.id && result) {
          setResult({ ...result, product_name_cn: title })
        }
      }
      setPreviewTitleEditing(false)
      message.success('品名已更新')
      loadTasks() // 刷新历史列表标题
    } catch (e: any) {
      message.error(e?.response?.data?.detail || '品名更新失败，请稍后重试')
    } finally {
      setPreviewTitleSaving(false)
    }
  }

  // 提交变高清申请（进「待审批」，审批通过后才真正开始高清处理）
  const handleUpscaleSubmit = async () => {
    if (!upscaleTask?.video_url || !upscaleRes || !upscaleScale) return
    setUpscaleSubmitting(true)
    try {
      const resp = await aiCreationApi.createUpscaleTask({
        title: upscaleTask.title || '超分任务',
        source_video_url: upscaleTask.video_url,
        source_width: upscaleRes.w,
        source_height: upscaleRes.h,
        scale: upscaleScale,
        remark: upscaleConfirmRemark.trim() || undefined,
      })
      message.success(resp.data.message || '高清处理申请已提交，等待审批')
      setUpscaleModalOpen(false)
      setUpscaleConfirmRemark('')
    } catch (e: any) {
      message.error(e?.response?.data?.detail || '提交失败')
    } finally {
      setUpscaleSubmitting(false)
    }
  }

  // ===== 商品信息编辑（默认收起，展开后可改，保存后重新生成方案）=====
  const buildDetailsText = (p: AmazonProductAnalysisResult): string =>
    [
      `[卖点描述] ${(p.selling_points || []).join('；')}`,
      `[材质描述] ${(p.material || []).join('；')}`,
      `[使用方式] ${(p.usage_methods || []).join('；')}`,
      `[产品类目] ${p.amazon_category || ''}`,
    ].join('\n')

  // 解析多行描述：[标签]内容，按标签回填到对应字段
  const parseDetailsText = (text: string) => {
    const parsed = { selling_points: [] as string[], material: [] as string[], usage_methods: [] as string[], amazon_category: '' }
    text.split('\n').forEach((raw) => {
      const line = raw.trim()
      if (!line) return
      const matched = line.match(/^[[【](.+?)[\]】]\s*(.*)$/)
      const label = matched ? matched[1] : ''
      const content = matched ? matched[2] : line
      if (!content) return
      const items = content.split(/[；;]/).map((s) => s.trim()).filter(Boolean)
      if (label.includes('材质')) parsed.material.push(...items)
      else if (label.includes('使用')) parsed.usage_methods.push(...items)
      else if (label.includes('类目')) parsed.amazon_category = content
      else parsed.selling_points.push(...items)
    })
    return parsed
  }

  // 由产品信息卡构建编辑表单草稿（默认展开与手动展开共用）
  const buildProductDraft = (p: AmazonProductAnalysisResult): ProductDraft => ({
    product_name_cn: p.product_name_cn || p.product_name_en || '',
    product_size: p.product_size || '',
    target_audience: (p.target_audience || []).join('、'),
    details: buildDetailsText(p),
  })

  const startEditProduct = () => {
    if (!result) return
    setDraftProduct(buildProductDraft(result))
    setProductDraftDirty(false)
    setProductInfoExpanded(true)
  }

  const cancelEditProduct = () => {
    setProductInfoExpanded(false)
    setDraftProduct(null)
    setProductDraftDirty(false)
  }

  const updateDraft = (patch: Partial<ProductDraft>) => {
    setDraftProduct((prev) => (prev ? { ...prev, ...patch } : prev))
    setProductDraftDirty(true)
  }

  // 保存编辑后的商品信息，并据此重新生成方案
  const handleSaveProductAndRefresh = async () => {
    if (!result || !draftProduct) return
    const parsed = parseDetailsText(draftProduct.details)
    const merged: AmazonProductAnalysisResult = {
      ...result,
      product_name_cn: draftProduct.product_name_cn,
      product_size: draftProduct.product_size,
      target_audience: draftProduct.target_audience.split(/[、,，;；]/).map((s) => s.trim()).filter(Boolean),
      selling_points: parsed.selling_points,
      material: parsed.material,
      usage_methods: parsed.usage_methods,
      amazon_category: parsed.amazon_category || result.amazon_category,
    }
    setResult(merged)
    // 已确认的商品信息（含人工补充的名称/尺寸/受众）一并交给 AI 直接采用
    const confirmedCard = [
      merged.product_name_cn ? `[产品名称] ${merged.product_name_cn}` : '',
      merged.product_size ? `[产品尺寸] ${merged.product_size}` : '',
      merged.target_audience?.length ? `[目标受众] ${merged.target_audience.join('、')}` : '',
      buildDetailsText(merged),
    ]
      .filter(Boolean)
      .join('\n')
    cancelEditProduct()
    await handleGeneratePlans(false, confirmedCard, merged)
  }

  // 从产品管理选择图片（只列成品，配件/耗材不作为视频参考图）
  const fetchProductOptions = async (page: number, keyword: string, size?: number) => {
    setProductLoading(true)
    try {
      const res = await productsApi.getList({
        search: keyword || undefined,
        page,
        page_size: size ?? productPageSize,
        product_type: 'finished',
      })
      if (res.data?.success && res.data?.data) {
        // 兼容两种返回结构：data 为数组 或 data 为 { items, total, page }
        const payload: any = res.data.data
        const items: any[] = Array.isArray(payload) ? payload : payload?.items || []
        const total = Array.isArray(payload) ? (res.data.total ?? items.length) : (payload?.total ?? 0)
        const curPage = Array.isArray(payload) ? (res.data.page ?? page) : (payload?.page ?? page)
        setProductOptions(
          items.map((p) => ({
            id: p.id,
            product_code: p.product_code || '',
            name: p.name || '',
            images: Array.from(
              new Set([...(p.images || []), ...(p.main_image ? [p.main_image] : [])])
            ).filter(Boolean) as string[],
          }))
        )
        setProductTotal(total)
        setProductPage(curPage)
      } else {
        message.error('获取产品列表失败')
      }
    } catch (err: any) {
      message.error(err.response?.data?.detail || '获取产品列表失败')
    } finally {
      setProductLoading(false)
    }
  }

  const openProductModal = () => {
    setSelectedImageUrls([])
    setProductSearchText('')
    setProductKeyword('')
    setProductModalOpen(true)
    fetchProductOptions(1, '')
  }

  const toggleProductImage = (url: string) => {
    setSelectedImageUrls((prev) =>
      prev.includes(url) ? prev.filter((u) => u !== url) : [...prev, url]
    )
  }

  const handleConfirmProductImages = () => {
    if (selectedImageUrls.length === 0) {
      message.warning('请先勾选产品图片')
      return
    }
        setFileList((prev) => {
      const existUrls = new Set(prev.map((f) => f.url || f.thumbUrl).filter(Boolean))
      const freshUrls = selectedImageUrls.filter((url) => !existUrls.has(url))
      const remain = MAX_IMAGES - prev.length
      if (freshUrls.length > remain) {
        message.warning(`最多上传 ${MAX_IMAGES} 张图片`)
      }
      const urls = freshUrls.slice(0, Math.max(0, remain))
      if (urls.length > 0) invalidatePlans()
      const items: UploadFile[] = urls.map((url, i) => ({
        uid: `pm-${Date.now()}-${i}`,
        name: url.split('/').pop() || 'product-image',
        status: 'done',
        url,
        thumbUrl: url,
      }))
      return [...prev, ...items]
    })
    // 记录选图来源产品（编码/品名随任务落库，供历史搜索与展示）
    const matched = productOptions.filter((p) => selectedImageUrls.some((u) => p.images?.includes(u)))
    setSelectedProducts((prev) => {
      const ids = new Set(prev.map((p) => p.id))
      return [...prev, ...matched.filter((p) => !ids.has(p.id))]
    })
    // 品名为空时用所选产品名称自动回填，减少手工输入（已有输入不覆盖）
    if (!productName.trim() && matched.length > 0 && matched[0].name) {
      setProductName(matched[0].name)
    }
    setSelectedImageUrls([])
    setProductModalOpen(false)
    message.success('已添加所选产品图片')
  }

  const renderProductModal = () => (
    <Modal
      title="从产品管理选择图片"
      open={productModalOpen}
      onCancel={() => setProductModalOpen(false)}
      width={860}
      footer={[
        <Button key="cancel" onClick={() => setProductModalOpen(false)}>
          取消
        </Button>,
        <Button
          key="ok"
          type="primary"
          disabled={selectedImageUrls.length === 0}
          onClick={handleConfirmProductImages}
        >
          确认{selectedImageUrls.length > 0 ? `（已选 ${selectedImageUrls.length} 张）` : ''}
        </Button>,
      ]}
    >
      <Input.Search
        placeholder="搜索产品编码 / 品名 / SKU"
        allowClear
        enterButton
        value={productSearchText}
        onChange={(e) => setProductSearchText(e.target.value)}
        onSearch={(v) => {
          setProductKeyword(v)
          fetchProductOptions(1, v)
        }}
        style={{ marginBottom: 12 }}
      />
      {productLoading ? (
        <div style={{ textAlign: 'center', padding: '40px 0' }}>
          <Spin />
        </div>
      ) : productOptions.length === 0 ? (
        <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="未找到相关产品" />
      ) : (
        <>
          <div style={{ display: 'flex', flexDirection: 'column', gap: 8, maxHeight: '52vh', overflowY: 'auto' }}>
            {productOptions.map((p) => (
              <div key={p.id} style={{ border: '1px solid #f0f0f0', borderRadius: 8, padding: 10 }}>
                <div style={{ marginBottom: 8, display: 'flex', alignItems: 'center', gap: 8, minWidth: 0 }}>
                  <Text strong style={{ fontSize: 13, flexShrink: 0 }}>{p.product_code}</Text>
                  <Text style={{ fontSize: 13, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
                    {p.name}
                  </Text>
                </div>
                <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap' }}>
                  {p.images.length === 0 ? (
                    <Text type="secondary" style={{ fontSize: 12 }}>该产品暂无图片</Text>
                  ) : (
                    p.images.map((url) => {
                      const checked = selectedImageUrls.includes(url)
                      return (
                        <div
                          key={url}
                          onClick={() => toggleProductImage(url)}
                          style={{
                            position: 'relative',
                            width: 64,
                            height: 64,
                            cursor: 'pointer',
                            border: `2px solid ${checked ? currentTheme.primary : '#f0f0f0'}`,
                            borderRadius: 6,
                            overflow: 'hidden',
                          }}
                        >
                          <img alt="" src={url} style={{ width: '100%', height: '100%', objectFit: 'cover' }} />
                          {checked && (
                            <div
                              style={{
                                position: 'absolute',
                                top: 0,
                                right: 0,
                                width: 18,
                                height: 18,
                                background: currentTheme.primary,
                                color: '#fff',
                                fontSize: 11,
                                display: 'flex',
                                alignItems: 'center',
                                justifyContent: 'center',
                                borderBottomLeftRadius: 6,
                              }}
                            >
                              ✓
                            </div>
                          )}
                        </div>
                      )
                    })
                  )}
                </div>
              </div>
            ))}
          </div>
          <div style={{ marginTop: 12, display: 'flex', justifyContent: 'flex-end' }}>
            <Pagination
              size="small"
              current={productPage}
              total={productTotal}
              pageSize={productPageSize}
              onChange={(p, size) => {
                if (size !== productPageSize) {
                  // 切换每页条数：回到第1页重新拉取
                  setProductPageSize(size)
                  fetchProductOptions(1, productKeyword, size)
                } else {
                  fetchProductOptions(p, productKeyword, size)
                }
              }}
            />
          </div>
        </>
      )}
    </Modal>
  )

  // 分镜完整展示：全部镜头 + 画面内容 + 口播台词
  const renderStoryboard = (concept: VideoConcept) => {
    const numTexts = ['一', '二', '三', '四', '五', '六', '七', '八', '九', '十', '十一', '十二', '十三', '十四']
    return (
      <div>
        {concept.storyboard.map((shot, sidx) => {
          const desc =
            shot.description ||
            [
              shot.shot_type,
              shot.camera_movement,
              shot.character_action,
              shot.character_expression,
              shot.product_action,
              shot.product_position,
              shot.composition,
              shot.environment,
            ]
              .filter(Boolean)
              .join('，')
          const legacyFields = [
            shot.voiceover_cn ? `口播中文：${shot.voiceover_cn}` : '',
            shot.sound ? `音效：${shot.sound}` : '',
          ].filter(Boolean)
          return (
            <div key={sidx} style={{ marginBottom: 12, fontSize: 12, lineHeight: 1.7 }}>
              <Text strong>
                {`[镜头${numTexts[sidx] || sidx + 1}]：${shot.timestamp}${shot.shot_purpose ? ` | ${shot.shot_purpose}` : ''}`}
              </Text>
              {desc && <div>[内容]：{desc}</div>}
              {shot.voiceover && <div>[口播]：{shot.voiceover}</div>}
              {legacyFields.map((line, i) => (
                <div key={i} style={{ color: 'rgba(0,0,0,0.45)' }}>{line}</div>
              ))}
            </div>
          )
        })}
      </div>
    )
  }

  const renderConceptField = (label: string, content: React.ReactNode, color: string) => (
    <div style={{ marginBottom: 10 }}>
      <Tag color={color} style={{ marginBottom: 4 }}>{label}</Tag>
      <div
        style={{
          fontSize: 13,
          lineHeight: 1.6,
          color: 'rgba(0,0,0,0.85)',
          whiteSpace: 'pre-wrap',
          wordBreak: 'break-word',
          overflowWrap: 'anywhere',
        }}
      >
        {content}
      </div>
    </div>
  )

  const renderRatioGrid = () => (
    <div style={{ display: 'grid', gridTemplateColumns: 'repeat(4, 1fr)', gap: 8 }}>
      {RATIO_OPTIONS.map((opt) => {
        const active = ratio === opt.value
        return (
          <div
            key={opt.value}
            onClick={() => !loading && setRatio(opt.value)}
            style={{
              border: `1px solid ${active ? currentTheme.primary : '#e8e8e8'}`,
              background: active ? currentTheme.selectedBg : '#fafafa',
              borderRadius: 8,
              padding: '8px 0 6px',
              display: 'flex',
              flexDirection: 'column',
              alignItems: 'center',
              cursor: loading ? 'not-allowed' : 'pointer',
              opacity: loading ? 0.6 : 1,
            }}
          >
            <div style={{ height: 28, display: 'flex', alignItems: 'center' }}>
              <div
                style={{
                  width: opt.w,
                  height: opt.h,
                  border: `1.5px solid ${active ? currentTheme.primary : '#bfbfbf'}`,
                  borderRadius: 3,
                }}
              />
            </div>
            <span style={{ fontSize: 12, marginTop: 2, color: active ? currentTheme.primary : '#666' }}>
              {opt.label}
            </span>
          </div>
        )
      })}
    </div>
  )

  const renderPlanModal = () => {
    return (
      <Modal
        title="商品信息"
        open={planModalOpen}
        onCancel={() => setPlanModalOpen(false)}
        footer={null}
        width={1200}
        styles={{ body: { maxHeight: '72vh', overflowY: 'auto', overflowX: 'hidden' } }}
      >
        {/* 商品信息：默认收起，展开后可编辑并刷新方案 */}
        {result && (
          <div style={{ border: '1px solid #f0f0f0', borderRadius: 8, marginBottom: 16 }}>
            <div
              style={{
                display: 'flex',
                justifyContent: 'space-between',
                alignItems: 'center',
                gap: 12,
                padding: '12px 16px',
              }}
            >
              <Space size={[8, 8]} wrap style={{ minWidth: 0 }}>
                <Text strong style={{ fontSize: 15 }}>
                  {result.product_name_cn || result.product_name_en || '产品信息卡'}
                </Text>
                {(result.target_audience || []).slice(0, 2).map((t, i) => (
                  <Tag key={i} color="blue">{t}</Tag>
                ))}
                <Tag color="purple">{getMarketLabel(market)} · {resolveVoiceoverLanguageName()}口播</Tag>
                <Tag color="cyan">{getRatioLabel(ratio)}</Tag>
              </Space>
              <Button
                type="link"
                size="small"
                style={{ flexShrink: 0, color: currentTheme.primary, paddingInlineEnd: 0 }}
                icon={productInfoExpanded ? <UpOutlined /> : <DownOutlined />}
                onClick={productInfoExpanded ? cancelEditProduct : startEditProduct}
              >
                {productInfoExpanded ? '收起商品信息' : '展开商品信息'}
              </Button>
            </div>

            {productInfoExpanded && draftProduct && (
              <div style={{ borderTop: '1px solid #f0f0f0', padding: 16 }}>
                <Row gutter={16}>
                  <Col span={12}>
                    <div style={{ fontSize: 13, color: '#666', marginBottom: 6 }}>产品名称</div>
                    <Input
                      value={draftProduct.product_name_cn}
                      onChange={(e) => updateDraft({ product_name_cn: e.target.value })}
                      placeholder="请输入产品名称"
                    />
                  </Col>
                  <Col span={12}>
                    <div style={{ fontSize: 13, color: '#666', marginBottom: 6 }}>产品尺寸</div>
                    <Input
                      value={draftProduct.product_size}
                      onChange={(e) => updateDraft({ product_size: e.target.value })}
                      placeholder="例如：30.5'D x 27'W x 30'H"
                    />
                  </Col>
                </Row>
                <div style={{ marginTop: 12 }}>
                  <div style={{ fontSize: 13, color: '#666', marginBottom: 6 }}>目标受众</div>
                  <Input
                    value={draftProduct.target_audience}
                    onChange={(e) => updateDraft({ target_audience: e.target.value })}
                    placeholder="多个受众用、分隔"
                  />
                </div>
                <div style={{ marginTop: 12 }}>
                  <div style={{ fontSize: 13, color: '#666', marginBottom: 6 }}>卖点描述</div>
                  <Input.TextArea
                    rows={5}
                    value={draftProduct.details}
                    onChange={(e) => updateDraft({ details: e.target.value })}
                    style={{ fontFamily: 'inherit' }}
                  />
                </div>
                <div style={{ marginTop: 12, display: 'flex', justifyContent: 'flex-end', gap: 8 }}>
                  <Button onClick={cancelEditProduct}>取消</Button>
                  <Button
                    type="primary"
                    disabled={!productDraftDirty || loading}
                    onClick={handleSaveProductAndRefresh}
                  >
                    保存并刷新提示词方案
                  </Button>
                </div>
              </div>
            )}
          </div>
        )}

        <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 12 }}>
          <Text strong style={{ fontSize: 15 }}>推荐方案</Text>
          <Button
            size="small"
            icon={<ReloadOutlined />}
            disabled={planRefreshLeft <= 0 || loading}
            onClick={() => handleGeneratePlans(true)}
          >
            换一换{planRefreshLeft > 0 ? `（剩 ${planRefreshLeft} 次）` : '（次数已用完）'}
          </Button>
        </div>

        {loading && (
          <div style={{ textAlign: 'center', padding: '48px 0' }}>
            <Spin tip={result ? '正在生成方案，请稍候...' : '正在根据品名与参考图生成方案，请稍候...'} />
          </div>
        )}

        {!loading && concepts && (
          <Row gutter={16}>
            {concepts.map((concept, idx) => (
              <Col span={8} key={idx}>
                <Card
                  type="inner"
                  title={
                    <div>
                      <Text strong style={{ fontSize: 14 }}>方案{['一', '二', '三'][idx]}：{concept.concept_title}</Text>
                      <div style={{ marginTop: 6 }}>
                        <Tag color="orange">{concept.marketing_goal}</Tag>
                      </div>
                    </div>
                  }
                  bodyStyle={{ padding: 0 }}
                >
                  <div style={{ height: 460, display: 'flex', flexDirection: 'column' }}>
                    {/* 内容区独立滚动，按钮固定 */}
                    <div style={{ flex: 1, minHeight: 0, overflowY: 'auto', overflowX: 'hidden', padding: 16 }}>
                      {renderConceptField('情节', concept.story, 'purple')}
                      {renderConceptField(
                        '模特',
                        [
                          concept.character,
                          concept.creative_strategy?.age,
                          concept.creative_strategy?.persona_identity,
                          concept.creative_strategy?.persona_role,
                        ]
                          .filter(Boolean)
                          .join('；'),
                        'cyan'
                      )}
                      {renderConceptField('环境', concept.environment, 'green')}
                      {renderConceptField('音乐', concept.music, 'orange')}
                      {renderConceptField('分镜', renderStoryboard(concept), 'geekblue')}
                    </div>

                    {/* 固定底部按钮：白色背景盖住滚动内容，浅色底 + 主题色边框 */}
                    <div
                      style={{
                        flexShrink: 0,
                        padding: 12,
                        background: '#fff',
                        borderTop: '1px solid #f0f0f0',
                        position: 'relative',
                        zIndex: 1,
                      }}
                    >
                      <Button
                        block
                        onClick={() => handleSelectPlan(idx)}
                        style={{
                          background: currentTheme.selectedBg,
                          borderColor: currentTheme.primary,
                          color: currentTheme.primary,
                        }}
                      >
                        选择此方案
                      </Button>
                    </div>
                  </div>
                </Card>
              </Col>
            ))}
          </Row>
        )}
      </Modal>
    )
  }

  const renderHistoryCard = () => (
    <Card
      title={
        <Space>
          <HistoryOutlined />
          <span>生成历史</span>
        </Space>
      }
      extra={
        <Space size={8}>
          <Select
            size="small"
            style={{ width: 92 }}
            value={historyBindFilter}
            onChange={(v) => handleHistoryBindFilterChange(v as 'all' | 'unbound' | 'bound')}
            options={[
              { label: '全部', value: 'all' },
              { label: '未绑定', value: 'unbound' },
              { label: '已绑定', value: 'bound' },
            ]}
          />
          <Select
            size="small"
            style={{ width: 104 }}
            value={historyTypeFilter}
            onChange={(v) => handleHistoryTypeFilterChange(v as 'all' | '口播带货' | '产品展示')}
            options={[
              { label: '全部类型', value: 'all' },
              { label: '口播带货', value: '口播带货' },
              { label: '产品展示', value: '产品展示' },
            ]}
          />
          <Input
            size="small"
            allowClear
            prefix={<SearchOutlined style={{ color: '#999' }} />}
            placeholder="搜索产品编码 / 品名"
            style={{ width: 190 }}
            value={historyKeyword}
            onChange={(e) => handleHistoryKeywordChange(e.target.value)}
          />
        </Space>
      }
      style={{ flex: 1, minWidth: 0, minHeight: 0, display: 'flex', flexDirection: 'column' }}
      styles={{ body: { flex: 1, minHeight: 0, padding: 16, display: 'flex', flexDirection: 'column', overflow: 'hidden' } }}
    >
      {history.length === 0 ? (
        tasksLoading ? (
          <div style={{ textAlign: 'center', padding: '24px 0' }}>
            <Spin />
          </div>
        ) : (
          <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="暂无生成历史" />
        )
      ) : (
        <div style={{ flex: 1, minHeight: 0, overflowY: 'auto' }}>
          {history.map((item) => (
            <div
              key={item.id}
              style={{
                padding: '8px 10px',
                borderRadius: 6,
                background: hoverId === item.id ? '#f5f5f5' : 'transparent',
                border: `1px solid ${activeHistoryId === item.id ? currentTheme.primary : '#f0f0f0'}`,
                marginBottom: 6,
              }}
              onMouseEnter={() => setHoverId(item.id)}
              onMouseLeave={() => setHoverId(null)}
            >
              {/* 第一行：左上角参考图缩略图 + 标题 + 编辑 + 更多 */}
              <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
                {item.images.length > 0 && (
                  <Image.PreviewGroup
                    preview={{
                      visible: historyPreview?.id === item.id,
                      current: historyPreview?.id === item.id ? historyPreview.index : 0,
                      // 仅负责关闭；打开时下标由缩略图/"+N"的 onClick 写入，
                      // 不能在这里写 index——rc-image 在布局效果阶段才回调 onVisibleChange，会覆盖先写入的下标
                      onVisibleChange: (vis) => {
                        if (!vis) setHistoryPreview(null)
                      },
                      onChange: (cur) =>
                        setHistoryPreview((prev) =>
                          prev && prev.id === item.id ? { ...prev, index: cur } : prev,
                        ),
                    }}
                  >
                    <div style={{ display: 'flex', gap: 4, flexShrink: 0 }}>
                      {item.images.slice(0, 3).map((url, i) => (
                        // 外层 span 记录所点缩略图下标：rc-image 打开预览后冒泡到此，覆盖为"从第几张打开"
                        <span
                          key={`${item.id}-${i}`}
                          onClick={() => setHistoryPreview({ id: item.id, index: i })}
                          style={{ display: 'inline-flex', lineHeight: 0, cursor: 'zoom-in' }}
                        >
                          <Image
                            src={url}
                            width={32}
                            height={32}
                            style={{ objectFit: 'cover', borderRadius: 4, border: '1px solid #f0f0f0' }}
                            preview={{ mask: false }}
                          />
                        </span>
                      ))}
                      {/* 前三张之后的图片仅在打开预览时挂载：避免列表一次性下载全部参考图 */}
                      {historyPreview?.id === item.id &&
                        item.images.slice(3).map((url, i) => (
                          <Image key={`${item.id}-hidden-${i}`} src={url} style={{ display: 'none' }} />
                        ))}
                      {item.images.length > 3 && (
                        <span
                          onClick={() => setHistoryPreview({ id: item.id, index: 3 })}
                          style={{ fontSize: 12, color: '#999', alignSelf: 'center', cursor: 'pointer', userSelect: 'none' }}
                        >
                          +{item.images.length - 3}
                        </span>
                      )}
                    </div>
                  </Image.PreviewGroup>
                )}
                <Text strong ellipsis style={{ fontSize: 13, flex: '0 1 auto', minWidth: 0 }}>
                  {item.title}
                </Text>
                {/* 排队中/生成中：紧贴标题右侧转圈（排队中带前方任务数）；失败：红色标签；已完成：显示生成总耗时 */}
                {item.status === '排队中' || item.status === '生成中' ? (
                  <span style={{ display: 'inline-flex', alignItems: 'center', gap: 4, flexShrink: 0 }}>
                    <Spin size="small" />
                    <Text type="secondary" style={{ fontSize: 12 }}>
                      {item.status === '排队中'
                        ? `排队中${item.queue_ahead != null ? ` · 前方${item.queue_ahead}条任务` : ''}`
                        : '生成中'}
                    </Text>
                  </span>
                ) : item.status === '失败' ? (
                  <Tag color="error" style={{ flexShrink: 0, marginRight: 0 }}>
                    失败
                  </Tag>
                ) : item.status === '已完成' && item.cost_seconds != null ? (
                  <>
                    {item.bound ? (
                      <Tag color="success" style={{ flexShrink: 0, marginRight: 0 }}>
                        已绑定
                      </Tag>
                    ) : (
                      <Tag style={{ flexShrink: 0, marginRight: 0, color: '#999' }}>未绑定</Tag>
                    )}
                    <Text type="secondary" style={{ fontSize: 12, flexShrink: 0 }}>
                      耗时 {formatCost(item.cost_seconds)}
                    </Text>
                  </>
                ) : null}
                <div style={{ flex: 1 }} />
                <Button icon={<EyeOutlined />} onClick={() => openPreviewModal(item)}>
                  详情
                </Button>
                <Button icon={<FormOutlined />} onClick={() => restoreHistory(item)}>
                  编辑
                </Button>
                <Dropdown
                  trigger={['click']}
                  menu={{
                    items: [
                      ...(item.status === '失败'
                        ? [
                            {
                              key: 'retry',
                              label: retryingId === item.id ? '重试中…' : '重试生成',
                              icon: <ReloadOutlined />,
                              disabled: retryingId != null,
                              onClick: () => retryTask(item),
                            },
                          ]
                        : []),
                      ...(item.status === '已完成' && item.video_url
                        ? [
                            {
                              key: 'download',
                              label: downloadingId === item.id ? '下载中…' : '下载视频',
                              icon: <DownloadOutlined />,
                              disabled: downloadingId != null,
                              onClick: () => handleDownloadVideo(item),
                            },
                            {
                              key: 'bind',
                              label: '绑定至产品',
                              icon: <LinkOutlined />,
                              onClick: () => openBindModal(item),
                            },
                            ...(hasPermission('upscale:use')
                              ? [
                                  {
                                    key: 'upscale',
                                    label: '变高清',
                                    icon: <ThunderboltOutlined />,
                                    disabled: !!item.upscale_video_url,
                                    onClick: () => openUpscaleConfirm(item),
                                  },
                                ]
                              : []),
                          ]
                        : []),
                      ...(item.status === '排队中' && hasPermission('ai_video:prioritize')
                        ? [
                            {
                              key: 'prioritize',
                              label: prioritizingId === item.id ? '插队中…' : '插队',
                              icon: <RocketOutlined />,
                              disabled: prioritizingId != null,
                              onClick: () => openPrioritizeModal(item),
                            },
                          ]
                        : []),
                      ...(item.status === '排队中' || item.status === '生成中'
                        ? [
                            {
                              key: 'cancel',
                              label: cancellingId === item.id ? '取消中…' : '取消任务',
                              icon: <PauseCircleOutlined />,
                              danger: true,
                              disabled: cancellingId != null,
                              onClick: () => confirmCancelTask(item),
                            },
                          ]
                        : []),
                      ...(hasPermission('media:delete_video')
                        ? [
                            {
                              key: 'delete',
                              label: '删除记录',
                              icon: <DeleteOutlined />,
                              danger: true,
                              onClick: () => removeHistory(item.id),
                            },
                          ]
                        : []),
                    ],
                  }}
                >
                  <Button type="text" icon={<MoreOutlined />} />
                </Dropdown>
              </div>

              {/* 第二行：时间 + 参数 + 提示词摘要（30 字，悬停看全文） */}
              <div style={{ marginTop: 2 }}>
                <Tooltip
                  title={item.prompt}
                  overlayStyle={{ maxWidth: 560 }}
                  overlayInnerStyle={{
                    maxWidth: 560,
                    width: 560,
                    maxHeight: 420,
                    overflowY: 'auto',
                    whiteSpace: 'pre-wrap',
                    fontSize: 12,
                    lineHeight: 1.7,
                  }}
                >
                  <Text type="secondary" style={{ fontSize: 12 }}>
                    {item.product_code && (
                      <span style={{ color: currentTheme.primary }}>
                        [{item.product_code}] {item.product_name || ''}
                        {' · '}
                      </span>
                    )}
                    {item.created_at} · {item.creator_name || '-'} · {getMarketLabel(item.market)} · {getModelLabel(item.model)} · {item.resolution} · {item.duration}秒 · {getRatioLabel(item.ratio)} · {truncatePrompt(item.prompt)}
                  </Text>
                </Tooltip>
              </div>

              {/* 失败原因：直接展示，超长悬停看全文 */}
              {item.status === '失败' && item.error_message && (
                <div style={{ marginTop: 2 }}>
                  <Tooltip
                    title={item.error_message}
                    overlayStyle={{ maxWidth: 560 }}
                    overlayInnerStyle={{ maxWidth: 560, maxHeight: 300, overflowY: 'auto', fontSize: 12, lineHeight: 1.7 }}
                  >
                    <Text type="danger" style={{ fontSize: 12, display: 'block', maxWidth: '100%' }} ellipsis>
                      失败原因：{item.error_message}
                    </Text>
                  </Tooltip>
                </div>
              )}

              {/* 成片小窗：悬停时循环播放，点击打开全屏弹窗 */}
              {item.video_url && (
                <video
                  src={item.video_url}
                  muted
                  loop
                  playsInline
                  preload="none"
                  onMouseEnter={(e) => {
                    e.currentTarget.play().catch(() => {})
                  }}
                  onMouseLeave={(e) => {
                    e.currentTarget.pause()
                  }}
                  onClick={() => openPreviewModal(item)}
                  style={{
                    width: 220,
                    maxHeight: 200,
                    marginTop: 8,
                    background: '#000',
                    borderRadius: 6,
                    display: 'block',
                    cursor: 'pointer',
                    objectFit: 'cover',
                  }}
                />
              )}
            </div>
          ))}
        </div>
      )}
        {history.length > 0 && (
          <div style={{ flexShrink: 0, marginTop: 8, display: 'flex', justifyContent: 'flex-end' }}>
            <Pagination
              size="small"
              current={historyPage}
              pageSize={historyPageSize}
              total={historyTotal}
              showSizeChanger
              showQuickJumper
              showTotal={(total) => `共 ${total} 条`}
              pageSizeOptions={[10, 20, 50, 100]}
              onChange={(p, s) => {
                if (s !== historyPageSize) {
                  // 切换每页条数：回到第 1 页
                  setHistoryPageSize(s)
                  setHistoryPage(1)
                  loadTasks(1, s)
                } else {
                  setHistoryPage(p)
                  loadTasks(p)
                }
              }}
            />
          </div>
        )}
      </Card>
  )

  const renderSpeechTab = () => (
    <div style={{ display: 'flex', gap: 16, height: '100%', alignItems: 'stretch' }}>
      {/* 左侧：图片上传 + 参数 + 提示词（独立滚动），立即生成按钮固定在底部 */}
      <div style={{ width: 400, flexShrink: 0, display: 'flex', flexDirection: 'column' }}>
        <div style={{ flex: 1, minHeight: 0, overflowY: 'auto', paddingBottom: 4 }}>
        <Card
          title={
            <Space>
              <PictureOutlined />
              <span>多视角白底商品&amp;实拍图</span>
            </Space>
          }
          extra={
            <Button
              size="small"
              icon={<ClearOutlined />}
              onClick={handleClear}
              disabled={fileList.length === 0 && !result}
            >
              清空
            </Button>
          }
        >
          {/* 上传区域：图片填充在区域内，数量多时区域自动撑高，悬停按钮固定在底部 */}
          {fileList.length < MAX_IMAGES ? (
            <div
              onMouseEnter={() => setUploadAreaHover(true)}
              onMouseLeave={() => setUploadAreaHover(false)}
              onClick={(e) => {
                // 点击空白区域直接选图；缩略图与操作按钮不触发，避免误开文件框
                const el = e.target as HTMLElement
                if (el.closest('[data-upload-action]')) return
                localInputRef.current?.click()
              }}
              style={{
                border: `1px dashed ${uploadAreaHover ? currentTheme.primary : '#d9d9d9'}`,
                borderRadius: 8,
                background: '#fafafa',
                padding: '20px 16px 12px',
                textAlign: 'center',
                cursor: 'pointer',
              }}
            >
              {fileList.length === 0 && (
                <div style={{ display: 'flex', flexDirection: 'column', alignItems: 'center' }}>
                  <div
                    style={{
                      width: 48,
                      height: 48,
                      borderRadius: 10,
                      background: currentTheme.selectedBg,
                      display: 'flex',
                      alignItems: 'center',
                      justifyContent: 'center',
                    }}
                  >
                    <PictureOutlined style={{ fontSize: 22, color: currentTheme.primary }} />
                  </div>
                  <div style={{ marginTop: 8, color: '#666', fontSize: 13 }}>上传商品图片</div>
                </div>
              )}

              {fileList.length > 0 && (
                <div data-upload-action style={{ display: 'flex', flexWrap: 'wrap', gap: 8, textAlign: 'left', cursor: 'default' }}>
                  {fileList.map((f) => (
                    <div key={f.uid} style={{ position: 'relative', width: 80, height: 80 }}>
                      <img
                        alt={f.name}
                        src={f.thumbUrl || f.url}
                        style={{ width: '100%', height: '100%', objectFit: 'cover', borderRadius: 6, border: '1px solid #f0f0f0' }}
                      />
                      <Button
                        danger
                        size="small"
                        shape="circle"
                        icon={<DeleteOutlined style={{ fontSize: 10 }} />}
                        style={{ position: 'absolute', top: -8, right: -8, width: 20, height: 20, minWidth: 20 }}
                        onClick={() => handleRemoveImage(f.uid)}
                      />
                    </div>
                  ))}
                </div>
              )}

              {/* 固定高度按钮行：悬停时显示，点击区域本身不触发上传 */}
              <div
                data-upload-action
                style={{ height: 32, marginTop: 6, display: 'flex', justifyContent: 'center', alignItems: 'center', cursor: 'default' }}
              >
                {uploadAreaHover && (
                  <Space size={12}>
                    <Button
                      type="primary"
                      size="small"
                      icon={<UploadOutlined />}
                      onClick={() => localInputRef.current?.click()}
                    >
                      本地上传
                    </Button>
                    <Button size="small" icon={<AppstoreOutlined />} onClick={openProductModal}>
                      从产品管理选择
                    </Button>
                  </Space>
                )}
              </div>
            </div>
          ) : (
            <div
              onMouseEnter={() => setUploadAreaHover(true)}
              onMouseLeave={() => setUploadAreaHover(false)}
              style={{
                border: '1px dashed #d9d9d9',
                borderRadius: 8,
                background: '#fafafa',
                padding: '20px 16px 12px',
              }}
            >
              <div style={{ display: 'flex', flexWrap: 'wrap', gap: 8 }}>
                {fileList.map((f) => (
                  <div key={f.uid} style={{ position: 'relative', width: 80, height: 80 }}>
                    <img
                      alt={f.name}
                      src={f.thumbUrl || f.url}
                      style={{ width: '100%', height: '100%', objectFit: 'cover', borderRadius: 6, border: '1px solid #f0f0f0' }}
                    />
                    <Button
                      danger
                      size="small"
                      shape="circle"
                      icon={<DeleteOutlined style={{ fontSize: 10 }} />}
                      style={{ position: 'absolute', top: -8, right: -8, width: 20, height: 20, minWidth: 20 }}
                      onClick={() => handleRemoveImage(f.uid)}
                    />
                  </div>
                ))}
              </div>
              {uploadAreaHover && (
                <div style={{ marginTop: 8, textAlign: 'center', color: '#999', fontSize: 12 }}>
                  已达 {MAX_IMAGES} 张上限
                </div>
              )}
            </div>
          )}

          <input
            ref={localInputRef}
            type="file"
            accept="image/*"
            multiple
            style={{ display: 'none' }}
            onChange={handleLocalFileSelect}
          />

          <Divider style={{ margin: '12px 0' }} />
          <Text type="secondary" style={{ fontSize: 12 }}>
            已上传 {fileList.length}/{MAX_IMAGES}
          </Text>
        </Card>

        <Card
          title={
            <Space>
              <VideoCameraOutlined />
              <span>视频提示词</span>
            </Space>
          }
          style={{ marginTop: 16 }}
          bodyStyle={{ padding: 16 }}
        >
          <div style={{ display: 'flex', alignItems: 'center', marginBottom: 12 }}>
            <Text strong style={{ flexShrink: 0, position: 'relative' }}>
              {/* 必填星号悬挂在标签左侧负偏移处，不挤占标签宽度，保证四行标题对齐 */}
              <span style={{ color: '#ff4d4f', position: 'absolute', left: -10 }}>*</span>产品名称：
            </Text>
            <Input
              value={productName}
              onChange={(e) => {
                setProductName(e.target.value)
                // 品名变化后旧方案基于旧命名，需重新生成
                if (concepts && e.target.value.trim() !== productName.trim()) invalidatePlans()
              }}
              placeholder="必填，方案与任务标题将使用该品名（不再由 AI 自动识别）"
              maxLength={100}
              allowClear
              disabled={loading}
            />
          </div>

          <div style={{ display: 'flex', alignItems: 'center', marginBottom: 12 }}>
            <Text strong style={{ flexShrink: 0 }}>视频类型：</Text>
            <Select<VideoType>
              value={videoType}
              onChange={(v) => {
                // 切换类型后旧方案（口播/展示体系不同）失效，需重新生成
                if (v !== videoType) {
                  setVideoType(v)
                  invalidatePlans()
                  setConcepts(null)
                }
              }}
              style={{ flex: 1, minWidth: 0 }}
              disabled={loading}
              options={VIDEO_TYPE_OPTIONS.map((opt) => ({
                value: opt.value,
                label: (
                  <span>
                    {opt.label}
                    <span style={{ color: '#999', fontSize: 12, marginLeft: 8 }}>{opt.desc}</span>
                  </span>
                ),
              }))}
            />
          </div>

          <div style={{ display: 'flex', alignItems: 'center', marginBottom: 12 }}>
            <Text strong style={{ flexShrink: 0 }}>目标市场：</Text>
            <Select<VideoMarket>
              value={market}
              onChange={setMarket}
              style={{ flex: 1, minWidth: 0 }}
              disabled={loading}
              options={MARKET_OPTIONS}
              showSearch
              optionFilterProp="label"
            />
          </div>

          {videoType === '口播带货' && (
            <div style={{ display: 'flex', alignItems: 'center', marginBottom: 12 }}>
              <Text strong style={{ flexShrink: 0 }}>口播语言：</Text>
              <Select<VoiceoverLanguage>
                value={voiceoverLanguage}
                onChange={setVoiceoverLanguage}
                style={{ flex: 1, minWidth: 0 }}
                disabled={loading}
                options={VOICEOVER_LANGUAGE_OPTIONS}
              />
            </div>
          )}

          <div style={{ position: 'relative' }}>
            <TextArea
              value={promptText}
              onChange={(e) => setPromptText(e.target.value)}
              rows={11}
              maxLength={MAX_PROMPT_LENGTH}
              placeholder={'填写产品名称并上传参考图后，点击右下角"生成方案"，AI 将基于人工品名生成 3 套视频方案，选择一套后自动填入；也可直接在此编辑提示词'}
              style={{ fontFamily: 'monospace', fontSize: 13, paddingBottom: 44, resize: 'none' }}
            />
            <Button
              type="primary"
              size="small"
              icon={<BulbOutlined />}
              onClick={() => {
                // 参考图有删改或无结果时重新生成；结果未变时直接回看，不重复调用 AI
                if (concepts && concepts.length > 0 && !conceptsDirty) {
                  // 商品信息默认展开，与生成后展示一致
                  if (result) {
                    setProductInfoExpanded(true)
                    setDraftProduct(buildProductDraft(result))
                    setProductDraftDirty(false)
                  }
                  setPlanModalOpen(true)
                } else {
                  handleGeneratePlans(false)
                }
              }}
              loading={loading}
              style={{ position: 'absolute', right: 12, bottom: 10 }}
            >
              {concepts && !conceptsDirty ? '查看方案' : '生成方案'}
            </Button>
          </div>

          <Divider style={{ margin: '16px 0 12px' }} />

          <Text strong style={{ display: 'block', marginBottom: 8 }}>视频模型</Text>
          <Select<VideoModel>
            value={model}
            onChange={setModel}
            style={{ width: '100%' }}
            disabled={loading}
            options={MODEL_OPTIONS.map((opt) => ({
              value: opt.value,
              label: (
                <span>
                  {opt.label}
                  <span style={{ color: '#999', fontSize: 12, marginLeft: 8 }}>{opt.desc}</span>
                </span>
              ),
            }))}
          />

          <Text strong style={{ display: 'block', margin: '16px 0 4px' }}>生成设置</Text>
          <Text type="secondary" style={{ fontSize: 12 }}>视频时长（5 / 10 / 15 秒）</Text>
          <div style={{ display: 'flex', alignItems: 'center', gap: 12 }}>
            <Slider
              min={5}
              max={15}
              step={null}
              value={duration}
              onChange={(v: number) => {
                if (v !== duration) {
                  setDuration(v as VideoDuration)
                  // 时长影响分镜结构，改后方案需重新生成
                  setConceptsDirty(true)
                }
              }}
              disabled={loading}
              marks={DURATION_MARKS}
              style={{ flex: 1, minWidth: 0 }}
            />
            <Text strong style={{ flexShrink: 0, width: 48, textAlign: 'right' }}>
              {duration}秒
            </Text>
          </div>

          <Text type="secondary" style={{ display: 'block', fontSize: 12, margin: '12px 0 8px' }}>
            视频比例
          </Text>
          {renderRatioGrid()}
        </Card>
        </div>

        {/* 固定在左栏底部的立即生成按钮（不随左侧滚动），按钮内展示预计耗时 */}
        <div style={{ flexShrink: 0, paddingTop: 12, background: '#fff' }}>
          <Button
            type="primary"
            block
            size="large"
            icon={<ThunderboltOutlined />}
            onClick={handleGenerateVideo}
            disabled={loading}
          >
            立即生成
            <span style={{ fontSize: 12, marginLeft: 8, opacity: 0.85 }}>
              （预计耗时约 {Math.round(estimateH3CostMinutes(H3_FIXED_RESOLUTION, duration))} 分钟）
            </span>
          </Button>
        </div>
      </div>

      {/* 右侧：生成历史（拉满到页面底部，列表内部滚动） */}
      <div style={{ flex: 1, minWidth: 0, display: 'flex', flexDirection: 'column', overflow: 'hidden' }}>
        {renderHistoryCard()}
      </div>

      {renderPlanModal()}
      {renderProductModal()}
    </div>
  )

// 生成历史通用操作弹窗：在页面根节点渲染，保证历史列表里的
// 「详情 / 绑定至产品 / 变高清」点击后能正常弹出
const renderHistoryModals = () => (
  <>
      {/* 绑定至产品：选择产品后直接绑定写入产品详情（绑定审核页已取消，无视频小窗） */}
      <BindProductModal
        open={bindModalOpen}
        videoUrl={bindTask?.video_url || ''}
        source="ai_video"
        taskTitle={bindTask?.title}
        onClose={() => setBindModalOpen(false)}
      />

      {/* 变高清前置提示：月销量门槛确认（取消 / 已满足），不直接提交任务；可选填 SKU 备注 */}
      <Modal
        open={upscaleConfirmOpen}
        title="变高清申请"
        okText="已满足"
        cancelText="取消"
        centered
        width={480}
        onOk={handleUpscaleConfirmOk}
        onCancel={() => {
          setUpscaleConfirmOpen(false)
          setUpscaleConfirmTask(null)
        }}
      >
        <div style={{ fontSize: 14, lineHeight: 1.8, padding: '4px 0 12px' }}>
          产品月销量50以上可进行高清处理，未满足请勿发起申请
        </div>
        <div style={{ marginBottom: 6 }}>
          <Text type="secondary" style={{ fontSize: 12 }}>
            备注（选填）：填写满足条件的 SKU 或其他说明，方便审批人核对
          </Text>
        </div>
        <Input.TextArea
          rows={3}
          maxLength={200}
          placeholder="如：SKU B0XXXXXXXX，近 30 天月销 120 单"
          value={upscaleConfirmRemark}
          onChange={(e) => setUpscaleConfirmRemark(e.target.value)}
        />
        <div style={{ textAlign: 'right', fontSize: 12, color: '#999', marginTop: 4 }}>
          {upscaleConfirmRemark.length} / 200
        </div>
      </Modal>

      {/* 视频高清放大：显示品名 + 两个高清档位（沿用 0.3 档高清输出尺寸，按源分辨率换算倍数） */}
      <Modal
        open={upscaleModalOpen}
        title="视频高清放大申请"
        okText="提交申请"
        cancelText="取消"
        centered
        confirmLoading={upscaleSubmitting}
        okButtonProps={{ disabled: !upscaleRes }}
        onOk={handleUpscaleSubmit}
        onCancel={() => setUpscaleModalOpen(false)}
      >
        <div style={{ marginBottom: 12 }}>
          <Text strong>品名：</Text>
          <Text>{upscaleTask?.product_name || upscaleTask?.title || '-'}</Text>
        </div>
        <div style={{ marginBottom: 8 }}>
          <Text strong>当前分辨率：</Text>
          {upscaleRes ? (
            <Text>
              {upscaleRes.w}×{upscaleRes.h}（{formatMp(upscaleRes.w, upscaleRes.h)}）
            </Text>
          ) : (
            <Text type="secondary">读取中…</Text>
          )}
        </div>
        <div
          style={{
            border: '1px solid #f0f0f0',
            borderRadius: 8,
            padding: '12px 16px 8px',
          }}
        >
          <div style={{ marginBottom: 2 }}>
            <Text strong style={{ fontSize: 13 }}>
              高清档位
            </Text>
          </div>
          <Radio.Group
            value={upscaleScale ?? undefined}
            disabled={!upscaleRes}
            onChange={(e) => setUpscaleScale(e.target.value)}
          >
            {upscaleTierOptions(upscaleRes).map((o) => (
              <Radio.Button key={`${o.w}x${o.h}`} value={o.scale}>{o.w}×{o.h}</Radio.Button>
            ))}
          </Radio.Group>
          <div style={{ marginTop: 6 }}>
            <Text type="secondary" style={{ fontSize: 12 }}>
              预计耗时：约{' '}
              {upscaleRes && upscaleScale
                ? Math.round(
                    estimateUpscaleCostMinutes(upscaleRes.w, upscaleRes.h, upscaleScale, upscaleTask?.duration || 15),
                  )
                : '-'}{' '}
              分钟
            </Text>
          </div>
          <div>
            <Text type="secondary" style={{ fontSize: 12 }}>
              高清后分辨率：
              {(() => {
                const opt = upscaleTierOptions(upscaleRes).find((o) => o.scale === upscaleScale)
                return opt ? `${opt.w}×${opt.h}（${formatMp(opt.w, opt.h)}）` : '-'
              })()}
            </Text>
          </div>
        </div>
        <div style={{ marginTop: 10 }}>
          <Text type="secondary" style={{ fontSize: 12 }}>
            提交后为「待审批」申请，需在「高清处理」页面审批通过才开始处理。
          </Text>
        </div>
      </Modal>

      {/* 排队任务插队：取消当前执行中任务立即执行，或等当前任务完成后立即执行 */}
      <Modal
        open={!!prioritizeTask}
        title={`插队：${prioritizeTask?.title || '排队任务'}`}
        okText="确定插队"
        cancelText="取消"
        centered
        confirmLoading={prioritizingId != null}
        onOk={handlePrioritizeSubmit}
        onCancel={() => setPrioritizeTask(null)}
      >
        <div style={{ marginBottom: 12 }}>
          <Text type="secondary" style={{ fontSize: 12 }}>
            本任务当前为「排队中」状态，选择插队方式：
          </Text>
        </div>
        <Radio.Group
          value={prioritizeMode}
          onChange={(e) => setPrioritizeMode(e.target.value)}
          style={{ display: 'flex', flexDirection: 'column', gap: 10 }}
        >
          <Radio value="interrupt">
            <span style={{ fontSize: 13 }}>取消当前执行中任务，本任务立即开始生成</span>
          </Radio>
          <Radio value="wait">
            <span style={{ fontSize: 13 }}>等待当前执行中任务完成后，本任务立即执行</span>
          </Radio>
        </Radio.Group>
      </Modal>

      {/* 成片全屏预览：左侧视频，右侧参数 */}
      <Modal
        open={!!previewTask}
        onCancel={() => setPreviewTask(null)}
        footer={null}
        width="90vw"
        centered
        destroyOnClose
        styles={{ body: { padding: 0 } }}
        title={previewTask?.title}
      >
        {previewTask && (
          <div style={{ display: 'flex', height: '78vh' }}>
            {/* 左侧：视频播放区 */}
            <div
              style={{
                flex: 1,
                minWidth: 0,
                background: '#000',
                display: 'flex',
                alignItems: 'center',
                justifyContent: 'center',
              }}
            >
              {previewTask.video_url && (
                <video
                  src={previewTask.video_url}
                  controls
                  controlsList="nodownload"
                  autoPlay
                  playsInline
                  style={{ width: '100%', height: '100%', objectFit: 'contain' }}
                />
              )}
            </div>
            {/* 右侧：参数面板 */}
            <div
              style={{
                width: 320,
                flexShrink: 0,
                overflowY: 'auto',
                padding: '20px 24px',
                borderLeft: '1px solid #f0f0f0',
                background: '#fff',
              }}
            >
              {/* 下载成片：走新命名（产品名称_视频类型_站点.mp4），避免用浏览器原生下载拿到 TOS 旧编码名 */}
              {previewTask.video_url && (
                <Button
                  type="primary"
                  icon={<DownloadOutlined />}
                  block
                  loading={downloadingId === previewTask.id}
                  disabled={downloadingId != null && downloadingId !== previewTask.id}
                  onClick={() => handleDownloadVideo(previewTask)}
                  style={{ marginBottom: 16 }}
                >
                  下载视频
                </Button>
              )}

              {/* 品名：支持行内编辑，保存后同步历史列表与任务标题 */}
              <div style={{ marginBottom: 16 }}>
                <Text strong style={{ fontSize: 13, display: 'block' }}>产品品名：</Text>
                {previewTitleEditing ? (
                  <div style={{ marginTop: 6, display: 'flex', gap: 8 }}>
                    <Input
                      value={previewTitleDraft}
                      onChange={(e) => setPreviewTitleDraft(e.target.value)}
                      onPressEnter={savePreviewTitle}
                      maxLength={100}
                      disabled={previewTitleSaving}
                      autoFocus
                    />
                    <Button
                      type="primary"
                      size="small"
                      loading={previewTitleSaving}
                      onClick={savePreviewTitle}
                    >
                      保存
                    </Button>
                    <Button
                      size="small"
                      disabled={previewTitleSaving}
                      onClick={() => setPreviewTitleEditing(false)}
                    >
                      取消
                    </Button>
                  </div>
                ) : (
                  <div style={{ marginTop: 6, display: 'flex', alignItems: 'center', gap: 8 }}>
                    <Text style={{ fontSize: 13, wordBreak: 'break-all', flex: 1, minWidth: 0 }}>
                      {previewTask.title || '-'}
                    </Text>
                    <Tooltip title="编辑品名">
                      <Button
                        type="link"
                        size="small"
                        icon={<FormOutlined />}
                        style={{ padding: 0, flexShrink: 0 }}
                        onClick={() => {
                          setPreviewTitleDraft(previewTask.title || '')
                          setPreviewTitleEditing(true)
                        }}
                      />
                    </Tooltip>
                  </div>
                )}
              </div>

              {[
                { label: '任务ID：', value: previewTask.h3_prompt_id || '-' },
                { label: '生成状态：', value: previewTask.status },
                { label: '生成者：', value: previewTask.creator_name || '-' },
                { label: '视频模型：', value: getModelLabel(previewTask.model) },
                { label: '视频分辨率：', value: previewTask.resolution },
                { label: '视频长度：', value: `${previewTask.duration} 秒` },
                { label: '视频比例：', value: getRatioLabel(previewTask.ratio) },
                { label: '销售国家/地区：', value: getMarketLabel(previewTask.market) },
                { label: '视频类型：', value: previewTask.video_type || '口播带货' },
                ...(previewTask.video_type === '产品展示'
                  ? []
                  : [{ label: '目标语言：', value: getVoiceoverLabel(previewTask) }]),
              ].map((row) => (
                <div key={row.label} style={{ marginBottom: 16 }}>
                  <Text strong style={{ fontSize: 13, display: 'block' }}>{row.label}</Text>
                  <Text style={{ fontSize: 13, wordBreak: 'break-all' }}>{row.value}</Text>
                </div>
              ))}

              {/* 原始参考图 */}
              <div style={{ marginBottom: 16 }}>
                <Text strong style={{ fontSize: 13, display: 'block' }}>原始参考图：</Text>
                {previewTask.images.length > 0 ? (
                  <Image.PreviewGroup>
                    <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap', marginTop: 6 }}>
                      {previewTask.images.map((url, i) => (
                        <Image
                          key={`preview-${previewTask.id}-${i}`}
                          src={url}
                          width={40}
                          height={40}
                          style={{ objectFit: 'cover', borderRadius: 4, border: '1px solid #f0f0f0' }}
                          preview={{ mask: false }}
                        />
                      ))}
                    </div>
                  </Image.PreviewGroup>
                ) : (
                  <Text type="secondary" style={{ fontSize: 12 }}>-</Text>
                )}
              </div>

              {/* 提示词描述 */}
              <div style={{ marginBottom: 16 }}>
                <Text strong style={{ fontSize: 13, display: 'block' }}>提示词描述：</Text>
                <div
                  style={{
                    marginTop: 6,
                    fontSize: 12,
                    lineHeight: 1.7,
                    whiteSpace: 'pre-wrap',
                    wordBreak: 'break-all',
                    maxHeight: '30vh',
                    overflowY: 'auto',
                  }}
                >
                  {previewTask.prompt || '-'}
                </div>
              </div>

              {/* 优化后的 H3 结构化提示词：按官方指南二次改写，实际提交给模型 */}
              {previewTask.h3_prompt && (
                <div>
                  <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between' }}>
                    <Text strong style={{ fontSize: 13 }}>H3 提示词（优化后）：</Text>
                    <Button
                      type="link"
                      size="small"
                      style={{ padding: 0 }}
                      onClick={() => copyH3Prompt(previewTask.h3_prompt || '')}
                    >
                      复制
                    </Button>
                  </div>
                  <Text type="secondary" style={{ fontSize: 12 }}>
                    按官方 h3-prompt-writing 指南改写的 Ref2VA 结构化提示词，实际提交给 H3 模型
                  </Text>
                  <div
                    style={{
                      marginTop: 6,
                      fontSize: 12,
                      lineHeight: 1.7,
                      whiteSpace: 'pre-wrap',
                      wordBreak: 'break-word',
                      maxHeight: '40vh',
                      overflowY: 'auto',
                      background: '#fafafa',
                      border: '1px solid #f0f0f0',
                      borderRadius: 4,
                      padding: 8,
                    }}
                  >
                    {previewTask.h3_prompt}
                  </div>
                </div>
              )}
            </div>
          </div>
        )}
      </Modal>
    </>
)

  return (
    // 保留 ai-creation-tabs 类名：复用细滚动条样式
    <div className="ai-creation-tabs" style={{ height: '100%', overflow: 'hidden', padding: 24, boxSizing: 'border-box' }}>
      {renderSpeechTab()}
      {renderHistoryModals()}
    </div>
  )
}

export default AICreationCenter