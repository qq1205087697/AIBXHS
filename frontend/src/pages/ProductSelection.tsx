import React, { useState, useEffect, useMemo, useRef } from 'react'
import { Card, Table, Button, Modal, Form, Input, Select, message, Space, Tag, Alert,
  InputNumber, Tooltip, Progress, Statistic, Row, Col, Typography, Drawer, Descriptions, Image, Dropdown, Tabs, Upload, DatePicker
} from 'antd'
import {
  PlusOutlined, DeleteOutlined, EditOutlined, SearchOutlined,
  RobotOutlined, EyeOutlined, BarChartOutlined,
  AlertOutlined, RiseOutlined, StarOutlined, StarFilled, MoreOutlined, QuestionCircleOutlined,
  CheckOutlined, DownOutlined, FileTextOutlined, LinkOutlined, UndoOutlined, CloseOutlined, MinusCircleOutlined, TeamOutlined, SyncOutlined
} from '@ant-design/icons'
import type { ColumnsType } from 'antd/es/table'
import dayjs from 'dayjs'
import { productSelectionApi, storeGroupsApi, uploadApi, developmentBotApi } from '../api'
import { useTheme } from '../contexts/ThemeContext'
import { useAuth } from '../contexts/AuthContext'
import SelectionFavoritesPanel from '../components/SelectionFavoritesPanel'

const { Text, Title } = Typography

interface ProductSelectionItem {
  id: number
  tenant_id: number
  product_title: string
  url: string
  asin: string
  image_url: string
  rating: number | null
  review_count: number | null
  keywords: string
  price: number | null
  commission: number | null
  first_leg_cost: number | null
  last_mile_cost: number | null
  weight_kg: number | null
  cost_at_15_profit: number | null
  scrape_rate: number | null
  realtime_rate: number | null
  category: string[] | null
  product_type: string
  site: string
  monthly_sales: number | null
  traffic_trend: string
  seasonality: string
  infringement_analysis: string
  traffic_score: number | null
  sales_score: number | null
  rating_score: number | null
  penalty_factor: number | null
  composite_score: number | null
  status: string | null
  reject_reason?: string | null
  created_at: string
  updated_at: string
  // 申请选品信息
  ali_1688_url?: string
  purchase_price?: number | null
  purchase_quantity?: number | null
  applicant_id?: number | null
  store_group_id?: number | null
  applicant_name?: string
  store_group_name?: string
  store_group_ids?: number[] | null
  store_group_quantities?: { store_group_id: number; quantity: number }[] | null
  store_group_names?: string[] | null
  ali_1688_urls?: string[] | null
  apply_remark?: string | null
  apply_images?: string[] | null
  moq?: number | null
  group_members?: { user_id: number; username: string; quantity: number; joined_at: string; store_group_id?: number; store_group_name?: string }[] | null
  group_deadline?: string | null
}

interface ProfitSetting {
  ad_fee_rate: number
  storage_fee_rate: number
  tax_rate: number
  return_rate: number
  site_name: string
  currency: string
}

type ProfitSettings = { us: ProfitSetting; de: ProfitSetting; uk: ProfitSetting }

// 站点归一化为 us/de/uk
const getSiteKey = (site: string | undefined): 'us' | 'de' | 'uk' => {
  const s = site || ''
  const lower = s.toLowerCase()
  if (s.includes('德') || lower.includes('de')) return 'de'
  if (s.includes('英') || lower.includes('uk') || lower.includes('gb')) return 'uk'
  return 'us'
}

// 计算实际毛利润（站点货币）与毛利率
const calcActualProfit = (
  item: ProductSelectionItem,
  settings: ProfitSettings | null,
  useRealtimeRate: boolean
): { profit: number; margin: number } | null => {
  if (item.purchase_price == null || item.price == null || !settings) return null
  const rate = useRealtimeRate ? item.realtime_rate : item.scrape_rate
  if (!rate) return null
  const setting = settings[getSiteKey(item.site)]
  const cost = item.purchase_price / rate  // 采购成本（外币）= 采购价(CNY) ÷ 汇率（1外币=X人民币）
  const p = item.price
  const profit = p - cost
    - (item.first_leg_cost ?? 0)
    - (item.last_mile_cost ?? 0)
    - (item.commission ?? 0)
    - p * setting.ad_fee_rate
    - p * setting.storage_fee_rate
    - p * setting.tax_rate
    - p * setting.return_rate
  const margin = p > 0 ? (profit / p) * 100 : 0
  return { profit, margin }
}

// 申请店铺分组表格 -> 提交字段（分组 id 列表 / 逐组数量明细 / 总数量）
// 同分组重复行合并数量，空分组或数量<=0 的行忽略
const buildStoreGroupPayload = (rows: any[] | undefined) => {
  const list: { store_group_id: number; quantity: number }[] = []
  const indexOf: Record<number, number> = {}
  ;(rows || []).forEach(r => {
    const gid = Number(r?.store_group_id) || 0
    const qty = Number(r?.quantity) || 0
    if (!gid || qty <= 0) return
    if (indexOf[gid] !== undefined) {
      list[indexOf[gid]].quantity += qty
      return
    }
    indexOf[gid] = list.length
    list.push({ store_group_id: gid, quantity: qty })
  })
  return {
    store_group_ids: list.map(r => r.store_group_id),
    store_group_quantities: list,
    total_quantity: list.reduce((sum, r) => sum + r.quantity, 0),
    row_count: list.length,
  }
}

const getScoreColor = (score: number | null, max: number = 100): string => {
  if (score === null) return '#d9d9d9'
  const ratio = score / max
  if (ratio >= 0.8) return '#52c41a'
  if (ratio >= 0.6) return '#faad14'
  return '#ff4d4f'
}


const getCurrencySymbol = (site: string | undefined): string => {
  if (!site) return '$'
  const s = site.toLowerCase()
  if (site.includes('德') || site.includes('欧') || s.includes('de')) return '€'
  if (site.includes('英') || s.includes('uk') || s.includes('gb')) return '£'
  return '$'
}

// 产品类型中文映射（key 为数据库原文，德/英文均收录；未收录的原样显示）
const PRODUCT_TYPE_ZH: Record<string, string> = {
  'Dekorationen': '装饰品',
  'Clutches & Evening Bags': '手拿包与晚宴包',
  'Accessories': '配饰',
  'Gastgeschenke': '伴手礼',
  'Masks': '面具',
  'Masken': '面具',
  'Balloons': '气球',
  'Luftballons': '气球',
  'Banners': '横幅彩旗',
  'Top-Handle Bags': '手提包',
  'Henkeltaschen': '手提包',
  'Hobo Bags': '流浪包',
  'Rucksäcke': '双肩包',
  'Fashion Backpacks': '时尚双肩包',
  'Headwear': '头饰',
  'Kostüm-Kopfbedeckung': '演出帽饰',
  'Toys': '玩具',
  'Spielzeug': '玩具',
  'Centerpieces': '桌面装饰',
  'Crossbody Bags': '斜挎包',
  'Umhängetaschen': '斜挎包',
  'Garlands': '彩旗花环',
  'Bekleidung & Zubehör': '服装与配饰',
  'Apparel & Accessories': '服装与配饰',
  'Multi-Item Party Favor Packs': '派对礼包组合',
  'Kuchendekoration': '蛋糕装饰',
  'Cake & Cupcake Toppers': '蛋糕插牌',
  'Cake Decorating Supplies': '蛋糕装饰用品',
  'Shoulder Bags': '单肩包',
  'Schultertaschen': '单肩包',
  'Accessoires': '时尚配饰',
  'Photobooth Props': '拍照道具',
  'Favors': '派对回礼',
  'Totes': '托特包',
  'Apparel': '服装',
  'Clutches': '手拿包',
  'Brillen, Sonnenbrillen & Zubehör': '眼镜与太阳镜配件',
  'Camera & Photo': '相机与摄影',
  'Headphones': '耳机',
  'Wearable Technology': '可穿戴设备',
  'Computers & Accessories': '电脑与配件',
}

// Python repr 字符串 → JSON：按引号 token 逐段转换（字符串统一用双引号包裹并转义内部双引号），
// True/False/None → true/false/null。爬虫存的是 str(dict) 产物，且键含撇号时外层用双引号、
// 内层用单引号（如 {"women's bags": {'2024-10': 1}}），简单的 replace 全部单引号会弄坏撇号。
const pyReprToJson = (raw: string): string => {
  let out = ''
  let i = 0
  while (i < raw.length) {
    const ch = raw[i]
    if (ch === "'" || ch === '"') {
      const quote = ch
      let str = ''
      i++
      while (i < raw.length) {
        const c = raw[i]
        if (c === '\\' && i + 1 < raw.length) {
          const n = raw[i + 1]
          if (n === quote || n === '\\') {
            const lit = n
            str += lit === '"' ? '\\"' : lit === '\\' ? '\\\\' : lit
            i += 2
            continue
          }
          str += c + n // \n、\t、\u... 等 JSON 同义转义，原样保留
          i += 2
          continue
        }
        if (c === quote) break
        if (c === '"') { str += '\\"'; i++; continue }
        str += c
        i++
      }
      i++ // 跳过结束引号
      out += `"${str}"`
      continue
    }
    if (raw.startsWith('True', i)) { out += 'true'; i += 4; continue }
    if (raw.startsWith('False', i)) { out += 'false'; i += 5; continue }
    if (raw.startsWith('None', i)) { out += 'null'; i += 4; continue }
    out += ch
    i++
  }
  return out
}

// 流量趋势解析：优先按标准 JSON 解析；失败再按 Python repr 转换后解析。
const parseTrendData = (raw: string | null | undefined): Record<string, any> | null => {
  if (!raw) return null
  const tryParse = (s: string): Record<string, any> | null => {
    try {
      const d = JSON.parse(s)
      if (d && typeof d === 'object' && !Array.isArray(d)) return d
    } catch { /* ignore */ }
    return null
  }
  return tryParse(raw) ?? tryParse(pyReprToJson(raw))
}

// 待拼团剩余时间文本：每秒自更新（独立小组件，避免整表每秒重渲染）
const GroupingCountdownText: React.FC<{ deadline?: string | null }> = ({ deadline }) => {
  const [now, setNow] = useState(() => Date.now())
  useEffect(() => {
    const t = setInterval(() => setNow(Date.now()), 1000)
    return () => clearInterval(t)
  }, [])
  if (!deadline) return <span>-</span>
  const ms = new Date(deadline.replace(' ', 'T')).getTime() - now
  if (ms <= 0) return <span>已超期</span>
  const d = Math.floor(ms / 86400000)
  const h = Math.floor((ms % 86400000) / 3600000)
  const m = Math.floor((ms % 3600000) / 60000)
  const s = Math.floor((ms % 60000) / 1000)
  const left = d > 0 ? `${d}天${h}时${m}分` : h > 0 ? `${h}时${m}分${s}秒` : `${m}分${s}秒`
  return <span>{left}</span>
}

// 审批弹窗新品表单选项（与开发机器人添加新品一致）
const DEV_CATEGORY_OPTIONS = [
  "BALLOON", "CAKE TOPPER", "PARTY SUPPLIES", "PARTY FAVOR", "DISHWARE PLATE", "ADULT COSTUME",
  "BANNER", "BACKDROP", "GIFT WRAP", "DISPOSABLE NAPKIN", "HANDBAG", "FIGURINE",
  "COSTUME HEADWEAR", "PET SUPPLIES", "ART CRAFT KIT", "CARRIER BAG CASE", "COSTUME OUTFIT",
].map(v => ({ label: v, value: v }))
const DEV_URGENCY_OPTIONS = ["一般", "十分紧急"].map(v => ({ label: v, value: v }))
const DEV_SEASONALITY_OPTIONS = [
  "日常", "夏季", "圣诞节", "万圣节", "狂欢节", "跨年", "冬季", "感恩节", "复活节",
  "5月毕业季", "斋月", "四叶草", "独立日",
].map(v => ({ label: v, value: v }))

const ProductSelection: React.FC = () => {
  const { currentTheme } = useTheme()
  const { hasPermission, user } = useAuth()
  const [items, setItems] = useState<ProductSelectionItem[]>([])
  const [loading, setLoading] = useState(false)
  const [analyzingIds, setAnalyzingIds] = useState<Set<number>>(new Set())
  const [recalcing, setRecalcing] = useState(false)
  const [scoreRecalcing, setScoreRecalcing] = useState(false)
  const [useRealtimeRate, setUseRealtimeRate] = useState(false)
  const [switchingRate, setSwitchingRate] = useState(false)
  const [batchProgress, setBatchProgress] = useState<{ total: number; completed: number; success: number; failed: number; status: string } | null>(null)
  const batchPollTimerRef = useRef<ReturnType<typeof setInterval> | null>(null)
  const [analyzeModal, setAnalyzeModal] = useState<{
    open: boolean;
    mode: 'single' | 'batch';
    targetId?: number;
    targetItem?: ProductSelectionItem | null;
    targetIds?: number[];
    targetItems?: ProductSelectionItem[];
  }>({ open: false, mode: 'single', targetItems: [] })
  const [modalOpen, setModalOpen] = useState(false)
  const [editingItem, setEditingItem] = useState<ProductSelectionItem | null>(null)
  const [detailOpen, setDetailOpen] = useState(false)
  const [detailItem, setDetailItem] = useState<ProductSelectionItem | null>(null)
  const [chartHover, setChartHover] = useState<{ x: number; y: number; month: string; value: number; rect: DOMRect | null } | null>(null)

  // 流量趋势：关键词下拉切换 / 容器宽度自适应（不溢出抽屉）
  const [trendKeyword, setTrendKeyword] = useState<string>('')
  const [chartW, setChartW] = useState(0)
  const chartWrapRef = useRef<HTMLDivElement | null>(null)
  const measureChartW = (el: HTMLDivElement | null) => {
    chartWrapRef.current = el
    if (el && el.clientWidth > 0 && el.clientWidth !== chartW) setChartW(el.clientWidth)
  }
  useEffect(() => {
    const el = chartWrapRef.current
    if (!el) return
    const ro = new ResizeObserver(() => setChartW(el.clientWidth))
    ro.observe(el)
    return () => ro.disconnect()
  }, [detailItem])
  // 列表表格高度自适应容器：扣除表头与分页，避免底部被裁切
  const tableWrapRef = useRef<HTMLDivElement | null>(null)
  const [tableScrollY, setTableScrollY] = useState(420)
  useEffect(() => {
    const el = tableWrapRef.current
    if (!el) return
    const ro = new ResizeObserver(() => {
      setTableScrollY(Math.max(240, el.clientHeight - 120))
    })
    ro.observe(el)
    return () => ro.disconnect()
  }, [loading])
  const [form] = Form.useForm()
  const [pagination, setPagination] = useState({ current: 1, pageSize: 20, total: 0 })
  const [typeOptions, setTypeOptions] = useState<{ label: string; value: string }[]>([])
  const [siteOptions, setSiteOptions] = useState<{ label: string; value: string }[]>([])
  const [searchText, setSearchText] = useState('')
  const [productTypeFilter, setProductTypeFilter] = useState<string | undefined>(undefined)
  const [siteFilter, setSiteFilter] = useState<string | undefined>(undefined)
  const [localSort, setLocalSort] = useState<{ field: string | null; order: 'ascend' | 'descend' | null }>({
    field: null, order: null,
  })
  const [selectedRowKeys, setSelectedRowKeys] = useState<React.Key[]>([])
  const [activeTab, setActiveTab] = useState<'all' | 'pending' | 'grouping' | 'approved' | 'rejected' | 'empty' | 'favorites'>('all')
  // 收藏夹：当前用户已收藏的选品ID集合 + 变更版本号（驱动收藏面板刷新）
  const [favoriteIds, setFavoriteIds] = useState<Set<number>>(new Set())
  const [favoriteVersion, setFavoriteVersion] = useState(0)
  const [statusFilter, setStatusFilter] = useState<string[]>([])
  // 创建日期区间筛选（null = 不按日期过滤）
  const [dateFilter, setDateFilter] = useState<[dayjs.Dayjs, dayjs.Dayjs] | null>(null)
  // 申请选品弹窗（单个或批量）
  const [applyModal, setApplyModal] = useState<{
    open: boolean
    ids: number[]
    item?: ProductSelectionItem | null
  }>({ open: false, ids: [] })
  const [applySubmitting, setApplySubmitting] = useState(false)
  const [applyForm] = Form.useForm()
  // 申请店铺分组表格实时值（用于同一分组不被重复选择）
  const applyStoreRowsWatch = Form.useWatch('store_rows', applyForm) as
    | { store_group_id?: number; quantity?: number }[]
    | undefined
  // 申请弹窗已上传图片列表（antd Upload fileList）
  const [applyImgFiles, setApplyImgFiles] = useState<any[]>([])
  // 申请图片页内预览（替代默认新开页签）
  const [applyPreview, setApplyPreview] = useState<{ open: boolean; url: string }>({ open: false, url: '' })
  // 申请图片上传序号（文件名后缀：ASIN_申请选品_N）
  const applyUploadSeqRef = useRef(0)
  // 批量申请分页向导：当前页码、每页表单值与图片快照、逐条记录
  const [batchStep, setBatchStep] = useState(0)
  const [batchPageData, setBatchPageData] = useState<Record<number, any>>({})
  const [batchImgs, setBatchImgs] = useState<Record<number, any[]>>({})
  const batchWizardItems = useMemo(
    () => (applyModal.ids && applyModal.ids.length > 1 ? items.filter(i => applyModal.ids.includes(i.id)) : []),
    [items, applyModal.ids]
  )
  const isBatchWizard = batchWizardItems.length > 1
  // 拼团弹窗
  const [groupBuyModal, setGroupBuyModal] = useState<{ open: boolean; item: ProductSelectionItem | null; quantity?: number }>({ open: false, item: null })
  const [groupBuySubmitting, setGroupBuySubmitting] = useState(false)
  // ASIN 导入选品（拼接亚马逊链接自动抓取）
  const [amazonModal, setAmazonModal] = useState({ open: false, submitting: false })
  const [amazonForm] = Form.useForm()
  const [amazonResults, setAmazonResults] = useState<{ asin: string; ok: boolean; title?: string; error?: string }[] | null>(null)
  // 审批：弹窗内嵌开发机器人新品表单，提交表单后自动审批通过并创建产品与补货单（唯一审批路径）
  const [devApproveModal, setDevApproveModal] = useState<{ open: boolean; item?: ProductSelectionItem | null }>({ open: false })
  const [devApproveForm] = Form.useForm()
  const [devApproveSubmitting, setDevApproveSubmitting] = useState(false)
  const [devApproveLoading, setDevApproveLoading] = useState(false)
  // 批量审批弹窗（分页向导，每页完整新品表单，逐条联动审批）
  const [batchApproveModalOpen, setBatchApproveModalOpen] = useState(false)
  const [batchApproveSubmitting, setBatchApproveSubmitting] = useState(false)
  const [batchApproveLoading, setBatchApproveLoading] = useState(false)
  const [batchApproveItems, setBatchApproveItems] = useState<ProductSelectionItem[]>([])
  const [batchApproveStep, setBatchApproveStep] = useState(0)
  // 每页表单值快照 + 页码镜像（ref 管理：异步预填/翻页读写实时值，避免闭包旧 state 串页）
  const batchApprovePageDataRef = useRef<Record<number, any>>({})
  const batchApproveStepRef = useRef(0)
  useEffect(() => { batchApproveStepRef.current = batchApproveStep }, [batchApproveStep])
  // 利润计算设置
  const [profitSettings, setProfitSettings] = useState<ProfitSettings | null>(null)
  const [settingsOpen, setSettingsOpen] = useState(false)
  const [settingsTab, setSettingsTab] = useState<string>('us')
  const [settingsSaving, setSettingsSaving] = useState(false)
  const [storeGroupOptions, setStoreGroupOptions] = useState<{ label: string; value: number }[]>([])
  const [myStoreGroup, setMyStoreGroup] = useState<{ id: number; name: string } | null>(null)

  // 初始化加载配置数据（类型选项由 siteFilter effect 加载）
  useEffect(() => {
    fetchSites()
    fetchProfitSettings()
    fetchStoreGroups()
    fetchFavoriteIds()
  }, [])

  const fetchFavoriteIds = async () => {
    try {
      const res = await productSelectionApi.getFavoriteIds()
      if (res.data.success) setFavoriteIds(new Set(res.data.data || []))
    } catch {}
  }

  // 收藏夹：加入/取消收藏（列表星标）
  const handleToggleFavorite = async (id: number) => {
    const isFav = favoriteIds.has(id)
    try {
      if (isFav) {
        await productSelectionApi.removeFavorite(id)
        message.success('已移出收藏夹')
      } else {
        await productSelectionApi.addFavorites([id])
        message.success('已加入收藏夹')
      }
      const next = new Set(favoriteIds)
      if (isFav) next.delete(id)
      else next.add(id)
      setFavoriteIds(next)
      setFavoriteVersion(v => v + 1)
    } catch (e: any) {
      message.error(e.response?.data?.detail || '收藏操作失败')
    }
  }

  // 收藏夹：批量加入
  const handleBatchAddFavorite = async () => {
    if (selectedRowKeys.length === 0) return
    const ids = selectedRowKeys as number[]
    try {
      const res = await productSelectionApi.addFavorites(ids)
      message.success(`已加入收藏夹 ${res.data.added ?? ids.length} 个商品`)
      await fetchFavoriteIds()
      setFavoriteVersion(v => v + 1)
    } catch (e: any) {
      message.error(e.response?.data?.detail || '加入收藏夹失败')
    }
  }

  // 收藏夹：批量移出
  const handleBatchRemoveFavorite = async () => {
    if (selectedRowKeys.length === 0) return
    const ids = selectedRowKeys as number[]
    try {
      const res = await productSelectionApi.removeFavorites(ids)
      message.success(`已移出收藏夹 ${res.data.removed ?? 0} 个商品`)
      await fetchFavoriteIds()
      setFavoriteVersion(v => v + 1)
    } catch (e: any) {
      message.error(e.response?.data?.detail || '移出收藏夹失败')
    }
  }

  // 收藏夹中查看详情：按ID拉取完整选品数据后复用详情抽屉
  const handleViewFavoriteDetail = async (id: number) => {
    try {
      const res = await productSelectionApi.getById(id)
      if (res.data?.success && res.data.data) {
        setDetailItem(res.data.data)
        setDetailOpen(true)
      } else {
        message.error('获取选品详情失败')
      }
    } catch {
      message.error('获取选品详情失败')
    }
  }

  const fetchProfitSettings = async () => {
    try {
      const res = await productSelectionApi.getProfitSettings()
      if (res.data.success) setProfitSettings(res.data.data)
    } catch {}
  }

  const fetchStoreGroups = async () => {
    try {
      const res = await storeGroupsApi.getList()
      if (res.data.success) {
        const groups = (res.data.data || []).map((g: any) => ({ label: g.name, value: g.id }))
        setStoreGroupOptions(groups)
      }
    } catch {}
    // 获取当前用户默认店铺分组（用于申请选品时自动带出）
    try {
      const res = await storeGroupsApi.getMyGroup()
      if (res.data.success && res.data.data) {
        setMyStoreGroup(res.data.data)
      }
    } catch {}
  }

  // 数据刷新（筛选条件变化或初始化）
  useEffect(() => {
    fetchData()
  }, [pagination.current, pagination.pageSize, searchText, productTypeFilter, siteFilter, activeTab, statusFilter, dateFilter, localSort.field, localSort.order, useRealtimeRate])

  const fetchTypes = async (site?: string) => {
    try {
      const res = await productSelectionApi.getTypes(site)
      if (res.data.success) {
        const types: string[] = res.data.data
        // 筛选框显示中文（未收录的原样显示），值仍为数据库原文
        setTypeOptions(types.map(t => ({ label: PRODUCT_TYPE_ZH[t] ? `${PRODUCT_TYPE_ZH[t]} (${t})` : t, value: t })))
        // 当前选中类型在新站点不存在时自动清空
        setProductTypeFilter(prev => (prev && types.includes(prev) ? prev : undefined))
      }
    } catch {}
  }

  // 站点变化时，类型选项只显示该站点已有的类型
  useEffect(() => {
    fetchTypes(siteFilter)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [siteFilter])

  const fetchSites = async () => {
    try {
      const res = await productSelectionApi.getSites()
      if (res.data.success) {
        const sites: string[] = res.data.data
        setSiteOptions(sites.map(s => ({ label: s, value: s })))
      }
    } catch {}
  }

  const fetchData = async () => {
    if (activeTab === 'favorites') return
    setLoading(true)
    try {
      const statusParams: string[] = [
        ...(activeTab === 'all' ? [] : [activeTab]),
        ...statusFilter,
      ].filter((v, idx, arr) => arr.indexOf(v) === idx)
      const res = await productSelectionApi.getList({
        page: pagination.current,
        page_size: pagination.pageSize,
        search: searchText || undefined,
        product_type: productTypeFilter,
        site: siteFilter,
        start_date: dateFilter?.[0]?.format('YYYY-MM-DD') || undefined,
        end_date: dateFilter?.[1]?.format('YYYY-MM-DD') || undefined,
        status: statusParams.length ? statusParams : undefined,
        sort_by: localSort.field || undefined,
        sort_order: localSort.order === 'ascend' ? 'asc' : localSort.order === 'descend' ? 'desc' : undefined,
        rate_mode: useRealtimeRate ? 'realtime' : 'scrape',
      })
      if (res.data.success) {
        setItems(res.data.data)
        setPagination(prev => ({ ...prev, total: res.data.total }))
      }
    } catch (e) {
      message.error('获取数据失败')
    } finally {
      setLoading(false)
    }
  }

  const handleSearch = (value: string) => {
    setSearchText(value)
    setPagination(prev => ({ ...prev, current: 1 }))
  }

  const handleReset = () => {
    setSearchText('')
    setProductTypeFilter(undefined)
    setSiteFilter(undefined)
    setStatusFilter([])
    setDateFilter(null)
    setLocalSort({ field: null, order: null })
    setPagination(prev => ({ ...prev, current: 1 }))
  }


  const handleEdit = (item: ProductSelectionItem) => {
    setEditingItem(item)
    form.setFieldsValue({
      product_title: item.product_title,
      url: item.url || '',
      asin: item.asin || '',
      image_url: item.image_url || '',
      rating: item.rating,
      review_count: item.review_count,
      keywords: item.keywords || '',
      price: item.price,
      commission: item.commission,
      first_leg_cost: item.first_leg_cost,
      last_mile_cost: item.last_mile_cost,
      weight_kg: item.weight_kg,
      cost_at_15_profit: item.cost_at_15_profit,
      product_type: item.product_type || undefined,
      monthly_sales: item.monthly_sales,
      traffic_trend: item.traffic_trend || '',
      category: (item.category || []).join(' > '),
    })
    setModalOpen(true)
  }

  const handleSubmit = async () => {
    try {
      const values = await form.validateFields()
      // 类目：输入框为 "a > b > c" 文本，转换为列表存储
      const categoryText: string = (values.category || '').trim()
      const categoryList = categoryText
        ? categoryText.split(/[>\/]/).map((s: string) => s.trim()).filter(Boolean)
        : []
      const payload = { ...values, category: categoryList }
      delete (payload as any).categoryText
      if (editingItem) {
        await productSelectionApi.update(editingItem.id, payload)
        message.success('更新成功')
      } else {
        await productSelectionApi.create(payload)
        message.success('创建成功')
      }
      setModalOpen(false)
      fetchData()
    } catch (e: any) {
      if (e.response?.data?.detail) {
        message.error(e.response.data.detail)
      } else if (!e.errorFields) {
        message.error('操作失败')
      }
    }
  }

  const handleDelete = async (id: number) => {
    try {
      await productSelectionApi.delete(id)
      message.success('删除成功')
      fetchData()
    } catch (e) {
      message.error('删除失败')
    }
  }

  const handleAnalyze = (id: number) => {
    const item = items.find(i => i.id === id)
    setAnalyzeModal({ open: true, mode: 'single', targetId: id, targetItem: item || null })
  }

  const handleBatchAnalyze = () => {
    if (selectedRowKeys.length === 0) {
      message.warning('请先选择要分析的产品')
      return
    }
    const ids = selectedRowKeys as number[]
    const targetItems = selectedItems.filter(i => ids.includes(i.id))
    setAnalyzeModal({ open: true, mode: 'batch', targetIds: ids, targetItems })
  }

  // 执行单条AI分析
  const doSingleAnalyze = async () => {
    if (!analyzeModal.targetId) return
    const id = analyzeModal.targetId
    setAnalyzingIds(prev => new Set(prev).add(id))
    setAnalyzeModal(prev => ({ ...prev, open: false }))
    try {
      const res = await productSelectionApi.analyze(id)
      if (res.data.success) {
        message.success('AI分析完成')
        fetchData()
        // 同步更新详情抽屉数据
        if (detailItem && detailItem.id === id) {
          setDetailItem({
            ...detailItem,
            seasonality: res.data.data.seasonality || '',
            infringement_analysis: res.data.data.infringement_analysis || '',
            infringement_conclusion: res.data.data.infringement_conclusion || '',
            traffic_score: res.data.data.traffic_score ?? null,
            sales_score: res.data.data.sales_score ?? null,
            rating_score: res.data.data.rating_score ?? null,
            penalty_factor: res.data.data.penalty_factor ?? null,
            composite_score: res.data.data.composite_score ?? null,
          })
        }
      } else {
        message.error('AI分析失败')
      }
    } catch (e: any) {
      message.error(e.response?.data?.detail || 'AI分析失败')
    } finally {
      setAnalyzingIds(prev => { const next = new Set(prev); next.delete(id); return next })
    }
  }

  // 执行批量AI分析（后台异步并发，轮询进度）
  const doBatchAnalyze = async (skipExisting: boolean = false) => {
    if (!analyzeModal.targetIds?.length) return
    let ids = analyzeModal.targetIds
    if (skipExisting) {
      ids = ids.filter(id => {
        const item = analyzeModal.targetItems?.find(i => i.id === id)
        return !(item?.seasonality || item?.infringement_analysis)
      })
      if (ids.length === 0) {
        message.info('所有选中的产品都已进行过AI分析')
        setAnalyzeModal(prev => ({ ...prev, open: false }))
        return
      }
    }
    setAnalyzingIds(new Set(ids))
    setAnalyzeModal(prev => ({ ...prev, open: false }))
    try {
      const res = await productSelectionApi.batchAnalyze(ids)
      if (res.data.success) {
        const batchId = res.data.data.batch_id
        const total = res.data.data.total
        message.info(`已启动批量AI分析，共 ${total} 条，后台并发处理中`)
        setBatchProgress({ total, completed: 0, success: 0, failed: 0, status: 'running' })
        if (batchPollTimerRef.current) clearInterval(batchPollTimerRef.current)
        batchPollTimerRef.current = setInterval(async () => {
          try {
            const p = await productSelectionApi.batchAnalyzeProgress(batchId)
            if (p.data.success) {
              const d = p.data.data
              setBatchProgress(d)
              if (d.status === 'done') {
                if (batchPollTimerRef.current) clearInterval(batchPollTimerRef.current)
                batchPollTimerRef.current = null
                setBatchProgress(null)
                setAnalyzingIds(new Set())
                message.success(`批量分析完成，成功 ${d.success}/${d.total} 条${d.failed > 0 ? `，失败 ${d.failed} 条` : ''}`)
                setSelectedRowKeys([])
                fetchData()
              }
            }
          } catch {
            // 任务不存在（如后端重启），停止轮询
            if (batchPollTimerRef.current) clearInterval(batchPollTimerRef.current)
            batchPollTimerRef.current = null
            setBatchProgress(null)
            setAnalyzingIds(new Set())
            message.warning('批量分析任务状态丢失，请刷新页面查看结果')
          }
        }, 3000)
      }
    } catch (e: any) {
      message.error(e.response?.data?.detail || '批量分析失败')
      setAnalyzingIds(new Set())
    }
  }

  // 详情抽屉内的分析按钮也走弹窗确认
  useEffect(() => {
    return () => {
      if (batchPollTimerRef.current) clearInterval(batchPollTimerRef.current)
    }
  }, [])

  const handleDetailAnalyze = () => {
    if (!detailItem) return
    setAnalyzeModal({ open: true, mode: 'single', targetId: detailItem.id, targetItem: detailItem })
  }

  // 拼团信息：已拼采购数（所有成员数量之和，发起人可累加）
  const groupInfoOf = (item: ProductSelectionItem | null) => {
    if (!item) return { joined: 0, moq: 0, members: [] as NonNullable<ProductSelectionItem['group_members']> }
    const members = Array.isArray(item.group_members) ? item.group_members : []
    // 已拼总数 = 所有成员数量之和（发起人成员记录与其申请数量同基数；members 为空时回退申请数量）
    const memberTotal = members.reduce((s, m) => s + (m.quantity || 0), 0)
    const joined = memberTotal > 0 ? memberTotal : (item.purchase_quantity || 0)
    return { joined, moq: item.moq || 0, members }
  }

  // 提交拼团
  const handleGroupBuySubmit = async () => {
    const item = groupBuyModal.item
    if (!item) return
    if (!groupBuyModal.quantity || groupBuyModal.quantity <= 0) {
      message.warning('请填写拼团数量')
      return
    }
    setGroupBuySubmitting(true)
    try {
      const res = await productSelectionApi.groupBuy(item.id, groupBuyModal.quantity)
      if (res.data.success) {
        message.success(res.data.data?.status === 'pending' ? '拼团成功，已达到起订量，进入待审批' : '拼团成功')
        setGroupBuyModal({ open: false, item: null })
        fetchData()
      } else {
        message.error(res.data.message || '拼团失败')
      }
    } catch (e: any) {
      message.error(e.response?.data?.detail || '拼团失败')
    } finally {
      setGroupBuySubmitting(false)
    }
  }

  // ASIN 导入选品：拼接亚马逊链接自动抓取（标题/价格/评分/星级/评论数 + 卖家精灵FBA费用）
  const handleAmazonImport = async () => {
    try {
      const values = await amazonForm.validateFields()
      const asins: string[] = (values.asins || '')
        .split(/[\n,;，；\s]+/)
        .map((s: string) => s.trim().toUpperCase())
        .filter(Boolean)
      if (asins.length === 0) {
        message.warning('请输入ASIN')
        return
      }
      if (asins.length > 20) {
        message.warning('单次最多导入 20 个 ASIN')
        return
      }
      setAmazonModal(prev => ({ ...prev, submitting: true }))
      setAmazonResults(null)
      const res = await productSelectionApi.importFromAmazon({ site: values.site, asins })
      if (res.data.success) {
        const results = res.data.data?.results || []
        setAmazonResults(results)
        fetchData()
      } else {
        message.error(res.data.message || '导入失败')
      }
    } catch (e: any) {
      if (e.errorFields) return
      message.error(e.response?.data?.detail || '导入失败')
    } finally {
      setAmazonModal(prev => ({ ...prev, submitting: false }))
    }
  }

  // 申请店铺分组表格回填：优先按已保存的「分组+数量」明细；无明细时按分组列表 + 申请总数兜底；
  // 完全没有分组时给出一个空行（至少填写一行）
  const applyStoreRows = (item?: ProductSelectionItem | null) => {
    const saved = (item?.store_group_quantities || []).filter(r => r && r.store_group_id)
    if (saved.length > 0) {
      return saved.map(r => ({ store_group_id: r.store_group_id, quantity: r.quantity ?? undefined }))
    }
    const ids = (item?.store_group_ids && item.store_group_ids.length > 0)
      ? item.store_group_ids
      : (item?.store_group_id ? [item.store_group_id] : (myStoreGroup ? [myStoreGroup.id] : []))
    if (ids.length === 0) return [{ store_group_id: undefined, quantity: undefined }]
    return ids.map(gid => ({ store_group_id: gid, quantity: item?.purchase_quantity ?? undefined }))
  }

  // 申请表单默认值（单条/批量向导共用）：优先回填记录已有信息
  const defaultApplyValues = (item?: ProductSelectionItem | null) => {
    const urls = Array.isArray(item?.ali_1688_urls) && item.ali_1688_urls && item.ali_1688_urls.length > 0
      ? item.ali_1688_urls
      : (item?.ali_1688_url ? [item.ali_1688_url] : [''])
    return {
      ali_1688_urls: urls,
      purchase_price: item?.purchase_price ?? undefined,
      moq: item?.moq ?? 1,  // 起订量最低为 1，新申请默认填 1
      apply_remark: item?.apply_remark || undefined,
      store_rows: applyStoreRows(item),
    }
  }
  // 记录已有图片 → Upload fileList
  const imgFilesFromItem = (item?: ProductSelectionItem | null) => {
    const imgs = Array.isArray(item?.apply_images) ? item.apply_images : []
    return imgs.map((u, i) => ({ uid: `exist-${i}`, name: `图片${i + 1}`, status: 'done', url: u }))
  }

  const handleSubmitForApproval = (item: ProductSelectionItem) => {
    setApplyImgFiles(imgFilesFromItem(item))
    applyUploadSeqRef.current = 0
    setBatchStep(0)
    setBatchPageData({})
    setBatchImgs({})
    // 预填在弹窗 afterOpenChange 中执行（Modal destroyOnClose，打开前 Form 未挂载，setFieldsValue 会丢失）
    setApplyModal({ open: true, ids: [item.id], item })
  }

  // 申请弹窗确认提交
  const handleApplySubmit = async () => {
    // 批量向导模式：走逐条提交
    if (isBatchWizard) return handleBatchWizardSubmit()
    const doSingleSubmit = async () => {
    try {
      const values = await applyForm.validateFields()
      // 收集非空链接，至少一个
      const urls: string[] = (values.ali_1688_urls || [])
        .map((u: string) => (u || '').trim())
        .filter((u: string) => u)
      if (urls.length === 0) {
        message.error('请至少填写一个1688链接')
        return
      }
      // 收集上传完成的图片 URL（回填的存量图片直接带 url）
      const imgUrls: string[] = applyImgFiles
        .filter((f: any) => f.status === 'done' && (f.url || f.response?.url))
        .map((f: any) => f.url || f.response.url)
      setApplySubmitting(true)
      const storePayload = buildStoreGroupPayload(values.store_rows)
      const payload = {
        ali_1688_url: urls[0],
        ali_1688_urls: urls,
        purchase_price: values.purchase_price ?? undefined,
        // 数量改为表格逐行填写：总数 = 各行数量之和，逐组明细一并提交（审批按组生成补货单）
        purchase_quantity: storePayload.total_quantity || undefined,
        store_group_ids: storePayload.store_group_ids.length > 0 ? storePayload.store_group_ids : undefined,
        store_group_quantities: storePayload.store_group_quantities.length > 0 ? storePayload.store_group_quantities : undefined,
        apply_remark: values.apply_remark?.trim() || undefined,
        apply_images: imgUrls,
        moq: values.moq ?? undefined,
      }
      let successCount = 0
      let lastError = ''
      for (const id of applyModal.ids) {
        try {
          const res = await productSelectionApi.submitForApproval(id, payload)
          if (res.data.success) successCount++
        } catch (e: any) {
          lastError = e.response?.data?.detail || '申请选品失败'
        }
      }
      if (successCount > 0) {
        message.success(`已申请 ${successCount} 条选品`)
      }
      if (successCount < applyModal.ids.length) {
        message.warning(lastError || `${applyModal.ids.length - successCount} 条申请失败`)
      }
      setApplyModal({ open: false, ids: [] })
      setSelectedRowKeys([])
      fetchData()
    } catch (e: any) {
      if (e.errorFields) return  // 表单校验错误
      message.error(e.response?.data?.detail || '申请选品失败')
    } finally {
      setApplySubmitting(false)
    }
    }
    // 数量不足起订量：提醒后进入待拼团（期限7天）——数量为表格各行数量之和
    const qtyTotal = buildStoreGroupPayload(applyForm.getFieldValue('store_rows')).total_quantity
    const moq = (applyForm.getFieldValue('moq') as number | undefined) ?? undefined
    if (moq && qtyTotal && qtyTotal < moq) {
      Modal.confirm({
        title: '数量达不到起订量',
        content: `当前申请数量合计 ${qtyTotal} 低于起订量 ${moq}，确定后状态将变更为「待拼团」，期限 7 天，其他用户可在待拼团列表参与拼团。`,
        okText: '确定',
        cancelText: '取消',
        onOk: doSingleSubmit,
      })
      return
    }
    return doSingleSubmit()
  }

  // 打开批量申请选品弹窗（分页向导：每页一条 ASIN）
  const handleBatchSubmitForApproval = () => {
    if (selectedRowKeys.length === 0) {
      message.warning('请先选择要申请选品的产品')
      return
    }
    const ids = selectedRowKeys as number[]
    const emptyItems = selectedItems.filter(i => ids.includes(i.id) && !i.status)
    const emptyIds = emptyItems.map(i => i.id)
    if (emptyIds.length === 0) {
      message.warning('所选选品中没有可申请的产品')
      return
    }
    const first = emptyItems[0]
    setApplyImgFiles(imgFilesFromItem(first))
    applyUploadSeqRef.current = 0
    setBatchStep(0)
    setBatchPageData({})
    setBatchImgs({})
    // 预填在弹窗 afterOpenChange 中执行（Modal destroyOnClose，打开前 Form 未挂载，setFieldsValue 会丢失）
    setApplyModal({ open: true, ids: emptyIds })
  }

  // 向导翻页：保存当前页快照，载入目标页
  const goBatchStep = (next: number) => {
    if (next < 0 || next >= batchWizardItems.length) return
    const curValues = applyForm.getFieldsValue()
    const curImgs = applyImgFiles
    const target = batchWizardItems[next]
    setBatchPageData(prev => ({ ...prev, [batchStep]: curValues }))
    setBatchImgs(prev => ({ ...prev, [batchStep]: curImgs }))
    applyForm.setFieldsValue(batchPageData[next] ?? defaultApplyValues(target))
    setApplyImgFiles(batchImgs[next] ?? imgFilesFromItem(target))
    applyUploadSeqRef.current = 0
    setBatchStep(next)
  }

  // 批量向导提交：逐条校验并提交
  const handleBatchWizardSubmit = async () => {
    // 保存当前页快照
    const pageData: Record<number, any> = { ...batchPageData, [batchStep]: applyForm.getFieldsValue() }
    const pageImgs: Record<number, any[]> = { ...batchImgs, [batchStep]: applyImgFiles }
    // 逐条校验完整性（数量改为店铺分组表格逐行填写）
    for (let i = 0; i < batchWizardItems.length; i++) {
      const v = pageData[i] || {}
      const urls: string[] = (v.ali_1688_urls || []).map((u: string) => (u || '').trim()).filter((u: string) => u)
      const storePayload = buildStoreGroupPayload(v.store_rows)
      if (urls.length === 0 || v.purchase_price == null || storePayload.row_count === 0) {
        message.error(`第 ${i + 1} 条（${batchWizardItems[i].asin}）信息不完整：需至少一个1688链接、采购价格，以及至少一行申请店铺分组（分组+数量）`)
        if (i !== batchStep) goBatchStep(i)
        return
      }
      if (v.moq == null) {
        message.error(`第 ${i + 1} 条（${batchWizardItems[i].asin}）未填写起订量，无法判断是否需要拼团`)
        if (i !== batchStep) goBatchStep(i)
        return
      }
    }
    const doWizardSubmit = async () => {
    setApplySubmitting(true)
    try {
      const results = await Promise.all(batchWizardItems.map((item, i) => {
        const v = pageData[i] || {}
        const urls: string[] = (v.ali_1688_urls || []).map((u: string) => (u || '').trim()).filter((u: string) => u)
        const files: any[] = pageImgs[i] || []
        const imgUrls = files.filter(f => f.status === 'done' && (f.url || f.response?.url)).map(f => f.url || f.response.url)
        const storePayload = buildStoreGroupPayload(v.store_rows)
        return productSelectionApi.submitForApproval(item.id, {
          ali_1688_url: urls[0],
          ali_1688_urls: urls,
          purchase_price: v.purchase_price ?? undefined,
          purchase_quantity: storePayload.total_quantity || undefined,
          store_group_ids: storePayload.store_group_ids.length > 0 ? storePayload.store_group_ids : undefined,
          store_group_quantities: storePayload.store_group_quantities.length > 0 ? storePayload.store_group_quantities : undefined,
          apply_remark: v.apply_remark?.trim() || undefined,
          apply_images: imgUrls,
          moq: v.moq ?? undefined,
        })
      }))
      const failed = results.filter((r: any) => !r.data.success)
      if (failed.length > 0) {
        message.warning(`${batchWizardItems.length - failed.length} 条申请成功，${failed.length} 条失败：${failed[0].data.message || ''}`)
      } else {
        message.success(`已提交 ${batchWizardItems.length} 条选品申请`)
      }
      setApplyModal({ open: false, ids: [] })
      setSelectedRowKeys([])
      fetchData()
    } catch (e: any) {
      message.error(e.response?.data?.detail || '批量申请选品失败')
    } finally {
      setApplySubmitting(false)
    }
    }
    // 数量不足起订量的记录：提醒后将进入待拼团（期限7天）——数量为表格各行数量之和
    const groupingAsins = batchWizardItems
      .map((item, i) => ({ item, v: pageData[i] || {} }))
      .filter(({ v }) => {
        const total = buildStoreGroupPayload(v.store_rows).total_quantity
        return v.moq && total > 0 && total < v.moq
      })
      .map(({ item }) => item.asin)
    if (groupingAsins.length > 0) {
      Modal.confirm({
        title: '数量达不到起订量',
        content: `${groupingAsins.length} 条（${groupingAsins.join('、')}）数量低于起订量，确定后状态将变更为「待拼团」，期限 7 天，其他用户可在待拼团列表参与拼团。`,
        okText: '确定',
        cancelText: '取消',
        onOk: doWizardSubmit,
      })
      return
    }
    return doWizardSubmit()
  }

  // 保存当前站点的利润设置
  const handleSaveSettings = async () => {
    if (!profitSettings) return
    const s = profitSettings[settingsTab as keyof ProfitSettings]
    setSettingsSaving(true)
    try {
      const res = await productSelectionApi.saveProfitSettings({
        site: settingsTab,
        ad_fee_rate: s.ad_fee_rate,
        storage_fee_rate: s.storage_fee_rate,
        tax_rate: s.tax_rate,
        return_rate: s.return_rate,
      })
      if (res.data.success) {
        setProfitSettings(res.data.data)
        message.success('利润计算逻辑已保存，列表将按新逻辑计算')
      }
    } catch (e: any) {
      message.error(e.response?.data?.detail || '保存失败')
    } finally {
      setSettingsSaving(false)
    }
  }

  // 恢复默认利润逻辑
  const handleResetSettings = async () => {
    setSettingsSaving(true)
    try {
      const res = await productSelectionApi.resetProfitSettings()
      if (res.data.success) {
        setProfitSettings(res.data.data)
        message.success('已恢复默认逻辑')
      }
    } catch (e: any) {
      message.error(e.response?.data?.detail || '恢复默认失败')
    } finally {
      setSettingsSaving(false)
    }
  }

  // 选品详情 -> 新品表单默认值（单条审批与批量审批共用同一份口径，保证带出信息完全一致）
  const buildDevApproveValues = (d: any) => {
    // 数量按分组汇总：有拼团成员时按成员分组（与补货单口径一致），
    // 否则用申请时表格填写的逐组数量，最后才用申请分组 + 申请总数兜底
    const qtyById: Record<number, number> = {}
    const qtyByName: Record<string, number> = {}
    ;(d.group_members || []).forEach((m: any) => {
      const gid = Number(m.store_group_id) || 0
      const q = Number(m.quantity) || 0
      if (gid) qtyById[gid] = (qtyById[gid] || 0) + q
      else if (m.store_group_name) qtyByName[m.store_group_name] = (qtyByName[m.store_group_name] || 0) + q
    })
    let storeRows: { group: any; quantity?: number }[] = [
      ...Object.entries(qtyById).map(([gid, q]) => ({ group: Number(gid), quantity: q })),
      ...Object.entries(qtyByName).map(([n, q]) => ({
        group: storeGroupOptions.find(o => o.label === n)?.value ?? n,
        quantity: q,
      })),
    ]
    if (storeRows.length === 0) {
      storeRows = ((d.store_group_quantities || []) as { store_group_id: number; quantity: number }[])
        .filter(q => q?.store_group_id)
        .map(q => ({ group: q.store_group_id, quantity: q.quantity ?? undefined }))
    }
    if (storeRows.length === 0) {
      const ids: number[] = (d.store_group_ids?.length ? d.store_group_ids : (d.store_group_id ? [d.store_group_id] : []))
      storeRows = ids.map(gid => ({ group: gid, quantity: d.purchase_quantity ?? undefined }))
    }
    return {
      title: d.product_title || '',
      product_title: (Array.isArray(d.keywords) && d.keywords.length ? d.keywords.join('，') : d.product_title) || '',
      product_name_zh: '',
      category: undefined,
      urgency: '一般',
      seasonality: '日常',
      development_date: dayjs(),
      competitors: d.asin || '',
      purchase_price: d.purchase_price ?? undefined,
      selling_price: d.price ?? undefined,
      purchase_link: d.ali_1688_url || (d.ali_1688_urls && d.ali_1688_urls[0]) || '',
      purchase_info: d.apply_remark || '',
      store_rows: storeRows.length > 0 ? storeRows : [{ group: undefined, quantity: undefined }],
    }
  }

  // 打开审批弹窗：拉取选品详情预填开发机器人新品表单（数量按拼团成员分组汇总，与补货单口径一致）
  const openDevApproveModal = (item: ProductSelectionItem) => {
    setDevApproveModal({ open: true, item })
    setDevApproveLoading(true)
    devApproveForm.resetFields()
    productSelectionApi.getById(item.id)
      .then(res => {
        if (!res.data?.success || !res.data.data) {
          message.warning('加载选品申请信息失败，请手动填写')
          devApproveForm.setFieldsValue({ urgency: '一般', seasonality: '日常', development_date: dayjs() })
          return
        }
        devApproveForm.setFieldsValue(buildDevApproveValues(res.data.data))
      })
      .catch(() => {
        message.warning('加载选品申请信息失败，请手动填写')
        devApproveForm.setFieldsValue({ urgency: '一般', seasonality: '日常', development_date: dayjs() })
      })
      .finally(() => setDevApproveLoading(false))
  }

  // 提交审批弹窗：保存新品 + 联动审批（创建产品与补货单，选品置为已审批）
  const handleDevApproveSubmit = async () => {
    if (!devApproveModal.item) return
    const values = await devApproveForm.validateFields()
    setDevApproveSubmitting(true)
    try {
      const res = await developmentBotApi.create(buildDevProductPayload(values, devApproveModal.item.id))
      if (res.data?.data?.selection_approved === false) {
        message.warning('新品已保存，但选品联动审批未执行（选品状态可能已变化），请刷新列表核对选品状态')
      } else {
        message.success('新品已保存，选品已审批通过，产品与补货单已自动创建')
      }
      setDevApproveModal({ open: false })
      fetchData()
    } catch (e: any) {
      if (e?.errorFields) return
      message.error(e.response?.data?.detail || '提交失败，请稍后重试')
    } finally {
      setDevApproveSubmitting(false)
    }
  }

  const handleCancelApprovalApplication = async (id: number) => {
    try {
      const res = await productSelectionApi.cancelApprovalApplication(id)
      if (res.data.success) {
        message.success('已取消申请')
        fetchData()
      }
    } catch (e: any) {
      message.error(e.response?.data?.detail || '取消申请失败')
    }
  }

  // 撤回审批：仅回退状态，已生成的成品和补货单不受影响
  const handleRevokeApproval = (id: number) => {
    Modal.confirm({
      title: '撤回审批',
      content: '撤回后选品将回到待审批状态，已生成的成品和补货单不受影响。确定撤回吗？',
      okText: '撤回',
      okType: 'danger',
      cancelText: '取消',
      onOk: async () => {
        try {
          const res = await productSelectionApi.revokeApproval(id)
          if (res.data.success) {
            message.success('已撤回审批')
            fetchData()
          }
        } catch (e: any) {
          message.error(e.response?.data?.detail || '撤回审批失败')
        }
      },
    })
  }

  const handleBatchApprove = () => {
    if (selectedRowKeys.length === 0) {
      message.warning('请先选择要审批的选品')
      return
    }
    const ids = selectedRowKeys as number[]
    const pendingItems = selectedItems.filter(i => ids.includes(i.id) && i.status === 'pending')
    if (pendingItems.length === 0) {
      message.warning('所选选品中没有待审批状态的记录')
      return
    }
    setBatchApproveItems(pendingItems)
    batchApproveStepRef.current = 0
    batchApprovePageDataRef.current = {}
    setBatchApproveStep(0)
    setBatchApproveModalOpen(true)
    // 显式传入本次待审批列表：setState 后同一轮渲染内 batchApproveItems 仍是旧值，直接读会取不到第一条
    prefillBatchApprovePage(0, pendingItems)
  }

  // 批量审批页预填：拉取选品详情生成新品表单默认值（与单条审批弹窗共用 buildDevApproveValues）
  const prefillBatchApprovePage = (idx: number, list?: ProductSelectionItem[]) => {
    const it = (list || batchApproveItems)[idx]
    if (!it) return
    setBatchApproveLoading(true)
    productSelectionApi.getById(it.id)
      .then(res => {
        if (!res.data?.success || !res.data.data) {
          if (idx === batchApproveStepRef.current) {
            message.warning('加载选品申请信息失败，请手动填写')
            devApproveForm.setFieldsValue({ urgency: '一般', seasonality: '日常', development_date: dayjs() })
          }
          return
        }
        const vals = buildDevApproveValues(res.data.data)
        batchApprovePageDataRef.current = { ...batchApprovePageDataRef.current, [idx]: vals }
        // 仅当该页仍是当前页（用户尚未翻走）才回填表单，避免串页
        if (idx === batchApproveStepRef.current) devApproveForm.setFieldsValue(vals)
      })
      .catch(() => {
        if (idx === batchApproveStepRef.current) {
          message.warning('加载选品申请信息失败，请手动填写')
          devApproveForm.setFieldsValue({ urgency: '一般', seasonality: '日常', development_date: dayjs() })
        }
      })
      .finally(() => {
        if (idx === batchApproveStepRef.current) setBatchApproveLoading(false)
      })
  }

  // 新品表单必填校验（弹窗提交与批量逐条提交共用）
  const validateDevProductValues = (v: any): string | null => {
    if (!v?.title?.trim()) return '英文标题'
    if (!v?.product_title?.trim()) return '英文标题关键词'
    if (!v?.product_name_zh?.trim()) return '产品中文名称'
    if (!v?.category) return '类目'
    if (!v?.development_date) return '日期'
    return null
  }

  // 新品 payload 组装（单条审批弹窗与批量逐条提交共用）
  const buildDevProductPayload = (v: any, selectionId: number) => {
    // 店铺分组下拉的值为分组 id，提交给开发机器人时统一转为分组名称
    const groupName = (g: any): string => {
      if (g == null || g === '') return ''
      const gid = Number(g)
      if (Number.isFinite(gid)) {
        return storeGroupOptions.find(o => o.value === gid)?.label || String(g)
      }
      return String(g)
    }
    const rows = (v.store_rows || []).filter((r: any) => r && r.group != null && r.group !== '')
    return {
      title: v.title?.trim(),
      product_title: v.product_title?.trim(),
      product_name_zh: v.product_name_zh?.trim(),
      category: v.category,
      urgency: v.urgency || '一般',
      seasonality: v.seasonality || '日常',
      competitors: v.competitors?.trim() || undefined,
      purchase_price: v.purchase_price ?? undefined,
      // 选品价格回传开发机器人售价（后端按选品站点补齐货币符号，如 $14.99）
      selling_price: v.selling_price ?? undefined,
      development_date: v.development_date ? v.development_date.format('YYYY-MM-DD') : undefined,
      purchase_links: v.purchase_link?.trim() ? [v.purchase_link.trim()] : undefined,
      purchase_items: (v.purchase_link?.trim() || v.purchase_info?.trim()) ? [{
        link: v.purchase_link?.trim() || undefined,
        images: [],
        info: v.purchase_info?.trim() || undefined,
      }] : undefined,
      related_store: rows.map((r: any) => groupName(r.group)).filter(Boolean).join('，') || undefined,
      store_quantities: rows.map((r: any) => ({ store: groupName(r.group), quantity: r.quantity ?? 0 })),
      selection_id: selectionId,
    }
  }

  // 批量审批向导翻页：快照当前页 -> 清空表单载入目标页（快照或默认值）-> 懒加载预填
  const goBatchApproveStep = (next: number) => {
    if (next < 0 || next >= batchApproveItems.length) return
    batchApprovePageDataRef.current = {
      ...batchApprovePageDataRef.current,
      [batchApproveStepRef.current]: devApproveForm.getFieldsValue(),
    }
    const snap = batchApprovePageDataRef.current[next]
    // resetFields 清空上一页残留字段，再载入目标页数据（setFieldsValue 是 merge 语义）
    devApproveForm.resetFields()
    devApproveForm.setFieldsValue(snap ?? {
      urgency: '一般', seasonality: '日常', development_date: dayjs(),
    })
    batchApproveStepRef.current = next
    setBatchApproveStep(next)
    if (snap) {
      setBatchApproveLoading(false)
    } else {
      prefillBatchApprovePage(next)
    }
  }

  const handleBatchApproveSubmit = async () => {
    // 合并当前页输入到快照，逐条校验必填
    batchApprovePageDataRef.current = {
      ...batchApprovePageDataRef.current,
      [batchApproveStepRef.current]: devApproveForm.getFieldsValue(),
    }
    const pages = batchApproveItems.map((_, i) => batchApprovePageDataRef.current[i])
    for (let i = 0; i < pages.length; i++) {
      const miss = validateDevProductValues(pages[i])
      if (miss) {
        message.warning(`第 ${i + 1} 条「${batchApproveItems[i].asin}」未填写：${miss}`)
        batchApproveStepRef.current = i
        setBatchApproveStep(i)
        setBatchApproveLoading(false)
        devApproveForm.resetFields()
        devApproveForm.setFieldsValue(pages[i] || {})
        return
      }
    }
    setBatchApproveSubmitting(true)
    const failures: string[] = []
    try {
      for (let i = 0; i < batchApproveItems.length; i++) {
        try {
          const res = await developmentBotApi.create(buildDevProductPayload(pages[i], batchApproveItems[i].id))
          if (res.data?.data?.selection_approved === false) {
            failures.push(`第 ${i + 1} 条（${batchApproveItems[i].asin}）联动未执行（选品状态已变化）`)
          }
        } catch (e: any) {
          failures.push(`第 ${i + 1} 条（${batchApproveItems[i].asin}）：${e.response?.data?.detail || '提交失败'}`)
        }
      }
      if (failures.length > 0) {
        message.warning(`部分条目未完成联动审批：${failures.join('；')}`)
      } else {
        message.success(`已提交 ${batchApproveItems.length} 条新品，全部审批通过并生成产品与补货单`)
      }
      setBatchApproveModalOpen(false)
      setSelectedRowKeys([])
      fetchData()
    } finally {
      setBatchApproveSubmitting(false)
    }
  }

  const handleBatchCancelApprovalApplication = async () => {
    if (selectedRowKeys.length === 0) {
      message.warning('请先选择要取消申请的选品')
      return
    }
    const ids = selectedRowKeys as number[]
    const cancelIds = selectedItems.filter(i => ids.includes(i.id) && (i.status === 'pending' || i.status === 'grouping')).map(i => i.id)
    if (cancelIds.length === 0) {
      message.warning('所选选品中没有待审批或待拼团状态的记录')
      return
    }
    try {
      const res = await productSelectionApi.batchCancelApproval(cancelIds)
      if (res.data.success) {
        message.success(res.data.message || `成功取消 ${cancelIds.length} 条选品申请`)
        setSelectedRowKeys([])
        fetchData()
      }
    } catch (e: any) {
      message.error(e.response?.data?.detail || '批量取消申请失败')
    }
  }

  // 批量撤回审批：仅回退状态，已生成的成品和补货单不受影响
  const handleBatchRevokeApproval = async () => {
    if (selectedRowKeys.length === 0) {
      message.warning('请先选择要撤回审批的选品')
      return
    }
    const ids = selectedRowKeys as number[]
    const approvedIds = selectedItems.filter(i => ids.includes(i.id) && i.status === 'approved').map(i => i.id)
    if (approvedIds.length === 0) {
      message.warning('所选选品中没有已审批状态的记录')
      return
    }
    try {
      const res = await productSelectionApi.batchRevokeApproval(approvedIds)
      if (res.data.success) {
        message.success(res.data.message || `成功撤回 ${approvedIds.length} 条选品审批`)
        setSelectedRowKeys([])
        fetchData()
      }
    } catch (e: any) {
      message.error(e.response?.data?.detail || '批量撤回审批失败')
    }
  }

  // 拒绝审批弹窗（单个/批量共用，拒绝原因选填）
  const [rejectModal, setRejectModal] = useState<{ open: boolean; ids: number[] }>({ open: false, ids: [] })
  const [rejectSubmitting, setRejectSubmitting] = useState(false)
  const [rejectReason, setRejectReason] = useState('')

  const openRejectModal = (ids: number[]) => {
    setRejectReason('')
    setRejectModal({ open: true, ids })
  }

  const handleRejectSubmit = async () => {
    try {
      setRejectSubmitting(true)
      const res = await productSelectionApi.reject({
        ids: rejectModal.ids,
        reason: rejectReason.trim() || undefined,
      })
      if (res.data.success) {
        message.success(res.data.message || '已拒绝审批')
        setRejectModal({ open: false, ids: [] })
        setSelectedRowKeys([])
        fetchData()
      }
    } catch (e: any) {
      message.error(e.response?.data?.detail || '拒绝审批失败')
    } finally {
      setRejectSubmitting(false)
    }
  }

  const handleBatchDelete = async () => {
    if (selectedRowKeys.length === 0) {
      message.warning('请先选择要删除的选品')
      return
    }
    Modal.confirm({
      title: '确认删除',
      content: `确定删除选中的 ${selectedRowKeys.length} 条选品吗？`,
      onOk: async () => {
        try {
          for (const id of selectedRowKeys as number[]) {
            await productSelectionApi.delete(id)
          }
          message.success(`成功删除 ${selectedRowKeys.length} 条选品`)
          setSelectedRowKeys([])
          fetchData()
        } catch (e: any) {
          message.error(e.response?.data?.detail || '批量删除失败')
        }
      },
    })
  }

  // ===== FBA利润重抓：确认弹窗 + 后台进度轮询（/rescrape-fba-fees/progress，每2秒） =====
  const rescrapePollTimer = useRef<ReturnType<typeof setInterval> | null>(null)
  const rescrapeIdlePolls = useRef(0)
  const [rescrapeProgressOpen, setRescrapeProgressOpen] = useState(false)
  const [rescrapeProgress, setRescrapeProgress] = useState<any>(null)

  const stopRescrapePolling = () => {
    if (rescrapePollTimer.current) {
      clearInterval(rescrapePollTimer.current)
      rescrapePollTimer.current = null
    }
  }

  useEffect(() => () => stopRescrapePolling(), [])

  const startRescrapeProgressPolling = () => {
    stopRescrapePolling()
    rescrapeIdlePolls.current = 0
    setRescrapeProgress(null)
    setRescrapeProgressOpen(true)
    rescrapePollTimer.current = setInterval(async () => {
      try {
        const res = await productSelectionApi.rescrapeFbaProgress()
        const d = res.data
        setRescrapeProgress(d)
        if (d.running) return
        if (d.note) {
          // 后端标记结束且带说明（任务锁被占用跳过 / 没有需要重抓的记录 / 异常）
          stopRescrapePolling()
          setRescrapeProgressOpen(false)
          message.warning(d.note)
        } else if (d.total > 0 && d.done >= d.total) {
          stopRescrapePolling()
          message.success(`FBA利润重抓完成：更新 ${d.updated} 条（恢复显示 ${d.restored}、隐藏 ${d.hidden}、确认无数据 ${d.nodata}、失败 ${d.failed}），列表已刷新`)
          fetchData()
          setTimeout(() => setRescrapeProgressOpen(false), 1500)
        } else if (++rescrapeIdlePolls.current > 15) {
          // 30秒仍未启动：任务可能启动失败
          stopRescrapePolling()
          setRescrapeProgressOpen(false)
          message.warning('FBA利润重抓任务未启动，请检查后端日志 backend/logs/backend.log')
        }
      } catch {
        // 进度查询偶发失败不打断轮询
      }
    }, 2000)
  }

  // 启动FBA利润重抓（ids为空=全量），成功后开始轮询进度
  const launchRescrapeFba = (ids: number[] | undefined) => {
    setRecalcing(true)
    productSelectionApi.rescrapeFbaFees(ids)
      .then(res => {
        if (res.data.success) {
          message.success(res.data.message || 'FBA利润重抓已在后台启动')
          startRescrapeProgressPolling()
        } else {
          message.error('启动FBA利润重抓失败')
        }
      })
      .catch((e: any) => message.error(e.response?.data?.detail || '启动FBA利润重抓失败'))
      .finally(() => setRecalcing(false))
  }

  // 顶部按钮：全量重算FBA利润（耗时较长，必须确认）
  const handleRescrapeFbaAll = () => {
    Modal.confirm({
      title: '重新计算FBA利润',
      content: '将对全部选品重新抓取FBA费用与最新售价，并重算头程、进货价上限（后台执行，期间列表数据逐步更新），确定继续吗？',
      okText: '开始重算',
      cancelText: '取消',
      onOk: () => launchRescrapeFba(undefined),
    })
  }

  // 重算评分：调 /recalc-scores，后端后台执行；ids 为空=全量，否则仅重算指定记录
  const launchRecalcScores = (ids: number[] | undefined, setBusy?: (v: boolean) => void) => {
    setBusy?.(true)
    productSelectionApi.recalcScores(ids)
      .then(res => {
        if (res.data.success) {
          message.success(res.data.message || '评分重算已在后台启动')
          // 单条/批量秒级完成，延时刷新列表取最新分数；全量需几分钟，请稍后手动刷新
          if (ids && ids.length > 0) setTimeout(() => fetchData(), 3000)
        } else {
          message.error('启动评分重算失败')
        }
      })
      .catch((e: any) => message.error(e.response?.data?.detail || '启动评分重算失败'))
      .finally(() => setBusy?.(false))
  }

  // 重算全部评分（顶部按钮）
  const handleRecalcAllScores = () => {
    Modal.confirm({
      title: '重算全部评分',
      content: '将对全部选品重新计算流量/销量/星级/综合评分（后台执行，约几分钟，完成后请手动刷新列表查看），确定继续吗？',
      okText: '开始重算',
      cancelText: '取消',
      onOk: () => launchRecalcScores(undefined, setScoreRecalcing),
    })
  }

  // 批量重算勾选记录的评分
  const handleBatchRecalcScores = () => {
    if (selectedRowKeys.length === 0) return
    Modal.confirm({
      title: '重算勾选评分',
      content: `将对勾选的 ${selectedRowKeys.length} 条选品重新计算评分（后台执行，完成后数据自动更新），确定继续吗？`,
      okText: '开始重算',
      cancelText: '取消',
      onOk: () => launchRecalcScores(selectedRowKeys as number[]),
    })
  }

  // 单条重算评分
  const handleRecalcScoreSingle = (record: ProductSelectionItem) => {
    Modal.confirm({
      title: '重算评分',
      content: `将重新计算「${record.product_title || record.asin}」的流量/销量/星级/综合评分（后台执行，完成后数据自动更新），确定继续吗？`,
      okText: '开始重算',
      cancelText: '取消',
      onOk: () => launchRecalcScores([record.id]),
    })
  }

  // 批量重算FBA利润：勾选时确认后只重算勾选记录，未勾选时提示将全量重算
  const handleBatchRescrapeFba = () => {
    if (selectedRowKeys.length === 0) {
      Modal.confirm({
        title: '未勾选记录',
        content: '当前未勾选任何记录，将对全部选品重新计算FBA利润（后台执行），确定继续吗？',
        okText: '全部重算',
        cancelText: '取消',
        onOk: () => launchRescrapeFba(undefined),
      })
      return
    }
    const ids = selectedRowKeys as number[]
    Modal.confirm({
      title: '重算FBA利润',
      content: `将对勾选的 ${ids.length} 条选品重新抓取FBA费用与最新售价，并重算头程、进货价上限（后台执行，完成后数据自动更新），确定继续吗？`,
      okText: '开始重算',
      cancelText: '取消',
      onOk: () => launchRescrapeFba(ids),
    })
  }

  const handleViewDetail = (item: ProductSelectionItem) => {
    setDetailItem(item)
    setDetailOpen(true)
  }

  const handleSwitchRate = async () => {
    const target = !useRealtimeRate
    setSwitchingRate(true)
    try {
      const res = await productSelectionApi.switchRate(target)
      if (res.data.success) {
        setUseRealtimeRate(target)
        const rates = res.data.rates || {}
        const rateStr = Object.entries(rates).map(([k, v]) => `${k}: ${v}`).join('，')
        message.success(target ? `已切换为实时汇率并重算（${rateStr}）` : '已切换为抓取时汇率并重算')
        fetchData()
      } else {
        message.error('切换汇率失败')
      }
    } catch (e: any) {
      message.error(e.response?.data?.detail || '切换汇率失败')
    } finally {
      setSwitchingRate(false)
    }
  }

  // 计算类型列的最大宽度（自适应最长类型文本）
  const productTypeMaxWidth = useMemo(() => {
    if (!items.length) return 100
    const canvas = document.createElement('canvas')
    const ctx = canvas.getContext('2d')
    if (!ctx) return 100
    ctx.font = '14px -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, "Helvetica Neue", Arial'
    let maxWidth = 0
    for (const item of items) {
      if (item.product_type) {
        const textWidth = ctx.measureText(item.product_type).width
        maxWidth = Math.max(maxWidth, textWidth)
      }
    }
    // Tag 左右padding 14px + 边框 2px + 右margin 8px + 单元格padding 16px ≈ 40px，再留 8px 余量
    return Math.max(80, Math.min(300, Math.ceil(maxWidth) + 48))
  }, [items])

  // 当前使用的汇率（按站点货币去重，供问号提示展示）
  const currentRates = useMemo(() => {
    const getCurrencyCode = (site: string | undefined): string => {
      if (!site) return 'USD'
      if (site.includes('德') || site.toLowerCase().includes('de')) return 'EUR'
      if (site.includes('英') || site.toLowerCase().includes('uk')) return 'GBP'
      return 'USD'
    }
    const rateMap = new Map<string, string>()
    items.forEach(item => {
      const rate = useRealtimeRate ? item.realtime_rate : item.scrape_rate
      if (rate != null) {
        const code = getCurrencyCode(item.site)
        if (!rateMap.has(code)) {
          rateMap.set(code, String(rate))
        }
      }
    })
    return Array.from(rateMap.entries()).map(([currency, rate]) => ({ currency, rate }))
  }, [items, useRealtimeRate])

  const columns: ColumnsType<ProductSelectionItem> = useMemo(() => [
    {
      title: '产品标题',
      dataIndex: 'product_title',
      key: 'product_title',
      width: 265,
      fixed: 'left',
      render: (text: string, record: ProductSelectionItem) => (
        <Tooltip
          placement="right"
          overlayStyle={{ maxWidth: 360, fontSize: 13 }}
          title={
            <div style={{ padding: 4 }}>
              <div style={{ color: '#fff', lineHeight: 1.6 }}>{text}</div>
            </div>
          }
        >
          <a
            onClick={() => handleViewDetail(record)}
            style={{
              color: currentTheme.primary,
              display: 'inline-block',
              maxWidth: '100%',
              overflow: 'hidden',
              textOverflow: 'ellipsis',
              whiteSpace: 'nowrap',
              verticalAlign: 'middle',
            }}
          >
            {text}
          </a>
        </Tooltip>
      ),
    },
    {
      title: 'ASIN',
      dataIndex: 'asin',
      key: 'asin',
      width: 150,
      ellipsis: true,
    },
    {
      title: '综合评分',
      dataIndex: 'composite_score',
      key: 'composite_score',
      width: 115,
      sorter: true,
      render: (score: number | null) => {
        if (score === null) return <Tag color="default">未分析</Tag>
        return (
          <Progress
            percent={score}
            size="small"
            format={() => score.toFixed(1)}
            strokeColor={getScoreColor(score)}
            style={{ minWidth: 80 }}
          />
        )
      },
    },
    {
      title: '图片',
      dataIndex: 'image_url',
      key: 'image_url',
      width: 70,
      render: (url: string) => url ? (
        <Image
          src={url}
          alt=""
          width={48}
          height={48}
          style={{ objectFit: 'cover', borderRadius: 4 }}
          preview={{ mask: <EyeOutlined /> }}
        />
      ) : '-',
    },
    {
      title: '类型',
      dataIndex: 'product_type',
      key: 'product_type',
      width: productTypeMaxWidth,
      ellipsis: true,
      render: (text: string) => text ? <Tooltip title={text}><Tag>{text}</Tag></Tooltip> : '-',
    },
    {
      title: '站点',
      dataIndex: 'site',
      key: 'site',
      width: 90,
      ellipsis: true,
      render: (text: string) => text ? <Tooltip title={text}>{text}</Tooltip> : '-',
    },
    {
      title: '价格',
      dataIndex: 'price',
      key: 'price',
      width: 100,
      sorter: true,
      render: (price: number | null, record: ProductSelectionItem) => price != null ? `${getCurrencySymbol(record.site)}${price.toFixed(2)}` : '-',
    },
    {
      title: '佣金',
      dataIndex: 'commission',
      key: 'commission',
      width: 95,
      sorter: true,
      render: (val: number | null, record: ProductSelectionItem) => val != null ? `${getCurrencySymbol(record.site)}${val.toFixed(2)}` : '-',
    },
    {
      title: '头程',
      dataIndex: 'first_leg_cost',
      key: 'first_leg_cost',
      width: 95,
      sorter: true,
      render: (val: number | null, record: ProductSelectionItem) => val != null ? `${getCurrencySymbol(record.site)}${val.toFixed(3)}` : '-',
    },
    {
      title: '尾程',
      dataIndex: 'last_mile_cost',
      key: 'last_mile_cost',
      width: 95,
      sorter: true,
      render: (val: number | null, record: ProductSelectionItem) => val != null ? `${getCurrencySymbol(record.site)}${val.toFixed(2)}` : '-',
    },
    {
      title: '重量(kg)',
      dataIndex: 'weight_kg',
      key: 'weight_kg',
      width: 110,
      sorter: true,
      render: (val: number | null) => val != null ? val : '-',
    },
    {
      title: '进货价（需低于）',
      dataIndex: 'cost_at_15_profit',
      key: 'cost_at_15_profit',
      width: 170,
      sorter: true,
      render: (val: number | null) => val != null ? `¥${val.toFixed(2)}` : '-',
    },
    {
      title: (
        <span>
          汇率{' '}
          <Tooltip title={useRealtimeRate
            ? `${dayjs().format('YYYY-MM-DD')} 最新汇率`
            : '抓取时汇率（抓取日期见各记录悬浮提示）'}>
            <QuestionCircleOutlined style={{ color: '#999' }} />
          </Tooltip>
        </span>
      ),
      key: 'exchange_rates',
      width: 140,
      render: (_: any, record: ProductSelectionItem) => {
        const rate = useRealtimeRate ? record.realtime_rate : record.scrape_rate
        const fmtRate = (r: number | null | undefined) => (r != null && r > 0 ? r.toFixed(4) : '-')
        const tip = useRealtimeRate
          ? `${dayjs().format('YYYY-MM-DD')}（最新）实时汇率`
          : `${record.created_at ? String(record.created_at).slice(0, 10) : '-'}（抓取日期）抓取时汇率`
        return (
          <Tooltip title={tip}>
            <span style={{ whiteSpace: 'nowrap' }}>{fmtRate(rate)}</span>
          </Tooltip>
        )
      },
    },
    {
      title: '15%毛利',
      dataIndex: 'price',
      key: 'profit_15',
      width: 110,
      sorter: true,
      render: (_: number | null, record: ProductSelectionItem) => {
        const rate = useRealtimeRate ? record.realtime_rate : record.scrape_rate
        if (record.price != null && rate) return `¥${(record.price * 0.15 * rate).toFixed(2)}`
        return '-'
      },
    },
    {
      title: '评分',
      dataIndex: 'rating',
      key: 'rating',
      width: 105,
      sorter: true,
      render: (val: number | null) => {
        if (val == null) return '-'
        return (
          <span style={{ whiteSpace: 'nowrap' }}>
            <StarFilled style={{ color: '#faad14', fontSize: 13 }} />
            <span style={{ marginLeft: 4, fontSize: 13 }}>{val}</span>
          </span>
        )
      },
    },
    {
      title: '评论数',
      dataIndex: 'review_count',
      key: 'review_count',
      width: 100,
      sorter: true,
    },
    {
      title: '月销量',
      dataIndex: 'monthly_sales',
      key: 'monthly_sales',
      width: 100,
      sorter: true,
    },
    {
      title: '流量趋势',
      dataIndex: 'traffic_trend',
      key: 'traffic_trend',
      width: 220,
      render: (val: string) => {
        if (!val) return '-'
        let data: Record<string, number | null> | null = parseTrendData(val)
        if (!data || typeof data !== 'object') return <span style={{ fontSize: 12 }}>{val}</span>

        // 多关键词嵌套格式 {关键词: {月份: 流量}}：按月对所有关键词求和，展示整体趋势
        const src = data as Record<string, unknown>
        if (Object.values(src).some(v => v && typeof v === 'object')) {
          const monthSet = new Set<string>()
          Object.values(src).forEach(sub => {
            if (sub && typeof sub === 'object') Object.keys(sub as Record<string, unknown>).forEach(m => monthSet.add(m))
          })
          const summed: Record<string, number | null> = {}
          Array.from(monthSet).sort().forEach(m => {
            let total: number | null = null
            Object.values(src).forEach(sub => {
              const v = (sub as Record<string, unknown>)[m]
              if (typeof v === 'number') total = (total ?? 0) + v
            })
            summed[m] = total
          })
          data = summed
        }

        // 解析后保留所有月份，处理 None 值
        const entries = Object.entries(data)
          .sort((a, b) => a[0].localeCompare(b[0]))
          .map(([k, v]) => [k, typeof v === 'number' ? v : null] as [string, number | null])

        const validValues = entries.map(([, v]) => v).filter((v): v is number => v != null)
        if (validValues.length === 0) return '-'

        const maxVal = Math.max(...validValues)
        const minVal = Math.min(...validValues)
        const range = maxVal - minVal || 1

        // 折线图参数 - 固定在列宽内自适应分布（任意月份数都不溢出）
        const chartW = 200 // 列宽220 - 单元格padding
        const padX = 6
        const padY = 4
        const chartH = 36
        const pointGap = entries.length > 1 ? (chartW - padX * 2) / (entries.length - 1) : 0
        const totalW = chartW

        // 生成折线路径和点坐标
        let pathD = ''
        let areaD = ''
        const points: { x: number; y: number; month: string; value: number | null }[] = []

        entries.forEach(([month, value], i) => {
          const x = padX + i * pointGap
          if (value == null) {
            points.push({ x, y: chartH / 2, month, value: null })
            return
          }
          const y = chartH - padY - ((value - minVal) / range) * (chartH - padY * 2)
          points.push({ x, y, month, value })

          if (!pathD) {
            pathD = `M ${x} ${y}`
            areaD = `M ${x} ${chartH} L ${x} ${y}`
          } else {
            // 检查前一个点是否为空值（断开路径）
            const prev = entries[i - 1]
            const prevVal = prev ? prev[1] : null
            if (prevVal == null || typeof prevVal !== 'number') {
              pathD += ` M ${x} ${y}`
              areaD += ` L ${x} ${chartH} M ${x} ${y}`
            } else {
              pathD += ` L ${x} ${y}`
              areaD += ` L ${x} ${y}`
            }
          }
        })
        areaD += ` L ${padX + (entries.length - 1) * pointGap} ${chartH} Z`

        const isLastValid = entries.length > 0 && entries[entries.length - 1][1] != null

        return (
          <Tooltip
            color="#fff"
            title={
              <div style={{ maxWidth: 280, color: '#333' }}>
                <div style={{ marginBottom: 6, fontWeight: 500, borderBottom: '1px solid #eee', paddingBottom: 4 }}>月度流量趋势</div>
                {entries.map(([k, v]) => (
                  <div key={k} style={{ display: 'flex', justifyContent: 'space-between', lineHeight: '20px', fontSize: 12 }}>
                    <span>{k}</span>
                    <span style={{ color: v == null ? '#999' : '#1677ff', fontWeight: v == null ? 400 : 500 }}>
                      {v == null ? '无数据' : v.toLocaleString()}
                    </span>
                  </div>
                ))}
              </div>
            }
          >
            <div style={{ display: 'inline-block', lineHeight: 1 }}>
              <svg width={totalW} height={chartH} style={{ verticalAlign: 'middle', display: 'block' }}>
                {/* 渐变填充区域 */}
                <defs>
                  <linearGradient id="areaGrad" x1="0" y1="0" x2="0" y2="1">
                    <stop offset="0%" stopColor="#1677ff" stopOpacity="0.25" />
                    <stop offset="100%" stopColor="#1677ff" stopOpacity="0.02" />
                  </linearGradient>
                </defs>

                {/* 面积填充 */}
                <path d={areaD} fill="url(#areaGrad)" />

                {/* 折线 */}
                <path d={pathD} fill="none" stroke="#1677ff" strokeWidth={1.8} strokeLinecap="round" strokeLinejoin="round" />

                {/* 数据点 */}
                {points.map(({ x, y, month, value }, i) => {
                  if (value == null) {
                    return (
                      <line key={month} x1={x - 3} y1={chartH / 2} x2={x + 3} y2={chartH / 2}
                        stroke="#d9d9d9" strokeWidth={1.5} strokeDasharray="2 2" />
                    )
                  }
                  const isLast = i === points.length - 1
                  return (
                    <g key={month}>
                      <circle cx={x} cy={y} r={isLast ? (pointGap < 8 ? 2.5 : 3.5) : (pointGap < 8 ? 1.4 : 2)} fill="#fff" stroke="#1677ff" strokeWidth={isLast ? 2 : 1.2} />
                    </g>
                  )
                })}

                {/* 最新数值标签 */}
                {isLastValid && (() => {
                  const lastPoint = points[points.length - 1]
                  const lastEntry = entries[entries.length - 1]
                  const val = lastEntry[1]
                  if (val == null) return null
                  const label = val >= 10000 ? `${(val / 10000).toFixed(1)}w` : String(val)
                  // 标签水平夹在图表宽度内，垂直不越过顶边
                  const labelHalf = label.length * 3
                  const lx = Math.min(Math.max(lastPoint.x, labelHalf), totalW - labelHalf)
                  const ly = Math.max(lastPoint.y - 7, 8)
                  return (
                    <text x={lx} y={ly} textAnchor="middle" fill="#1677ff" fontSize={9} fontWeight={600}>
                      {label}
                    </text>
                  )
                })()}
              </svg>
            </div>
          </Tooltip>
        )
      },
    },
    {
      title: '1688链接',
      dataIndex: 'ali_1688_url',
      key: 'ali_1688_url',
      width: 95,
      render: (url: string | undefined) => url ? (
        <Tooltip title={url}>
          <a href={url} target="_blank" rel="noopener noreferrer">
            <LinkOutlined />
          </a>
        </Tooltip>
      ) : '-',
    },
    {
      title: '采购价格',
      dataIndex: 'purchase_price',
      key: 'purchase_price',
      width: 110,
      sorter: true,
      render: (val: number | null | undefined) => val != null ? `¥${val.toFixed(2)}` : '-',
    },
    {
      title: '数量',
      dataIndex: 'purchase_quantity',
      key: 'purchase_quantity',
      width: 80,
      sorter: true,
      render: (val: number | null | undefined, record: ProductSelectionItem) => {
        // 发起人补数后，数量跟随拼团成员总数更新（与拼团弹窗口径一致）
        const members = Array.isArray(record.group_members) ? record.group_members : []
        const memberTotal = members.reduce((s, m) => s + (m.quantity || 0), 0)
        const qty = memberTotal > 0 ? memberTotal : val
        return qty != null ? qty : '-'
      },
    },
    {
      title: '实际毛利润',
      dataIndex: 'actual_profit',
      key: 'actual_profit',
      width: 118,
      sorter: true,
      render: (_: any, record: ProductSelectionItem) => {
        const result = calcActualProfit(record, profitSettings, useRealtimeRate)
        if (!result) return '-'
        const symbol = getCurrencySymbol(record.site)
        return (
          <span style={{ color: result.profit >= 0 ? '#52c41a' : '#ff4d4f', fontWeight: 'bold' }}>
            {symbol}{result.profit.toFixed(2)}
          </span>
        )
      },
    },
    {
      title: '实际毛利率',
      dataIndex: 'actual_profit_margin',
      key: 'actual_profit_margin',
      width: 118,
      sorter: true,
      render: (_: any, record: ProductSelectionItem) => {
        const result = calcActualProfit(record, profitSettings, useRealtimeRate)
        if (!result) return '-'
        return (
          <span style={{ color: result.margin >= 0 ? '#52c41a' : '#ff4d4f', fontWeight: 'bold' }}>
            {result.margin.toFixed(1)}%
          </span>
        )
      },
    },
    {
      title: '申请人',
      dataIndex: 'applicant_name',
      key: 'applicant_name',
      width: 120,
      ellipsis: true,
      render: (text: string | undefined, record: ProductSelectionItem) => {
        if (!text) return '-'
        const members = Array.isArray(record.group_members) ? record.group_members : []
        if (members.length === 0) return text
        // 标签形式：xxx：50
        return (
          <Space size={4} wrap>
            {members.map((m: any) => (
              <Tag
                key={m.user_id}
                color={m.user_id === record.applicant_id ? 'blue' : 'default'}
                style={{ margin: 0 }}
              >
                {`${m.username}：${m.quantity}`}
              </Tag>
            ))}
          </Space>
        )
      },
    },
    {
      title: '申请店铺分组',
      dataIndex: 'store_group_name',
      key: 'store_group_name',
      width: 130,
      ellipsis: true,
      render: (_: string | undefined, record: ProductSelectionItem) => {
        const names = (record.store_group_names && record.store_group_names.length > 0)
          ? record.store_group_names
          : (record.store_group_name ? [record.store_group_name] : [])
        if (names.length === 0) return '-'
        return (
          <Tooltip title={names.join('、')}>
            <span>
              <Tag color="blue">{names[0]}</Tag>
              {names.length > 1 && <Tag color="blue">+{names.length - 1}</Tag>}
            </span>
          </Tooltip>
        )
      },
    },
    {
      title: '状态',
      dataIndex: 'status',
      key: 'status',
      width: 90,
      align: 'center',
      render: (status: string | null, record: ProductSelectionItem) => {
        if (!status) return null
        if (status === 'pending') return <Tag color="processing">待审批</Tag>
        if (status === 'grouping') {
          const expired = record.group_deadline
            ? new Date(record.group_deadline.replace(' ', 'T')).getTime() <= Date.now()
            : false
          const tip = (
            <>
              <div>剩余：<GroupingCountdownText deadline={record.group_deadline} /></div>
              {record.group_deadline && <div>拼团期限：{record.group_deadline}</div>}
            </>
          )
          return (
            <Tooltip title={tip}>
              <Tag color={expired ? 'error' : 'warning'}>待拼团</Tag>
            </Tooltip>
          )
        }
        if (status === 'approved') return <Tag color="success">已审批</Tag>
        if (status === 'rejected') {
          const tag = <Tag color="error">审批未通过</Tag>
          return record.reject_reason
            ? <Tooltip title={`拒绝原因：${record.reject_reason}`}>{tag}</Tooltip>
            : tag
        }
        return <Tag color="default">{status}</Tag>
      },
    },
    {
      title: '抓取日期',
      dataIndex: 'created_at',
      key: 'created_at',
      width: 170,
      render: (text: string) => text ? <span style={{ whiteSpace: 'nowrap' }}>{text.slice(0, 19)}</span> : '-',
    },
    {
      title: '更新日期',
      dataIndex: 'updated_at',
      key: 'updated_at',
      width: 170,
      render: (text: string) => text ? <span style={{ whiteSpace: 'nowrap' }}>{text.slice(0, 19)}</span> : '-',
    },
    {
      title: '操作',
      key: 'actions',
      width: 208,
      fixed: 'right',
      align: 'center',
      render: (_: any, record: ProductSelectionItem) => {
        const canApprove = hasPermission('product_selection:approve')
        const dropdownItems: any[] = [
          {
            key: 'analyze',
            icon: <RobotOutlined />,
            label: 'AI分析',
            onClick: () => handleAnalyze(record.id),
          },
          {
            key: 'recalc-score',
            icon: <SyncOutlined />,
            label: '重算评分',
            onClick: () => handleRecalcScoreSingle(record),
          },
          { key: 'edit', icon: <EditOutlined />, label: '编辑', onClick: () => handleEdit(record) },
        ]
        if (!record.status) {
          dropdownItems.push({
            key: 'submit-approval',
            icon: <FileTextOutlined />,
            label: '申请选品',
            onClick: () => handleSubmitForApproval(record),
          })
        }
        if (record.status === 'pending' && canApprove) {
          dropdownItems.push({
            key: 'approve',
            icon: <CheckOutlined />,
            label: '审批',
            onClick: () => openDevApproveModal(record),
          })
          dropdownItems.push({
            key: 'reject',
            icon: <CloseOutlined />,
            label: '拒绝审批',
            danger: true,
            onClick: () => openRejectModal([record.id]),
          })
        }
        if (record.status === 'pending' || record.status === 'grouping') {
          dropdownItems.push({
            key: 'cancel-application',
            icon: <DeleteOutlined />,
            label: '取消申请',
            danger: true,
            onClick: () => handleCancelApprovalApplication(record.id),
          })
        }
        if (record.status === 'grouping') {
          dropdownItems.push({
            key: 'group-buy',
            icon: <TeamOutlined />,
            label: '拼团',
            onClick: () => setGroupBuyModal({ open: true, item: record, quantity: undefined }),
          })
        }
        if (record.status === 'approved' && canApprove) {
          dropdownItems.push({
            key: 'revoke-approval',
            icon: <UndoOutlined />,
            label: '撤回审批',
            danger: true,
            onClick: () => handleRevokeApproval(record.id),
          })
        }
        dropdownItems.push({
          key: 'delete',
          icon: <DeleteOutlined />,
          label: '删除',
          danger: true,
          onClick: () => {
            Modal.confirm({
              title: '确认删除',
              content: `确定删除该选品吗？`,
              okText: '删除',
              okType: 'danger',
              cancelText: '取消',
              onOk: () => handleDelete(record.id),
            })
          },
        })
        return (
          <Space size="small" style={{ justifyContent: 'center' }}>
            <Tooltip title={favoriteIds.has(record.id) ? '取消收藏' : '加入收藏夹'}>
              <Button
                size="small"
                type="text"
                icon={
                  favoriteIds.has(record.id)
                    ? <StarFilled style={{ color: '#faad14' }} />
                    : <StarOutlined />
                }
                onClick={() => handleToggleFavorite(record.id)}
              />
            </Tooltip>
            <Button
              size="small"
              icon={<EyeOutlined />}
              onClick={() => handleViewDetail(record)}
            >
              详情
            </Button>
            <Dropdown
              menu={{ items: dropdownItems }}
              trigger={['click']}
              getPopupContainer={() => document.body}
            >
              <Button size="small" icon={<MoreOutlined />} />
            </Dropdown>
          </Space>
        )
      },
    },
  ].map(col => ({
    ...col,
    sortDirections: col.sorter ? ['descend', 'ascend'] : undefined,
    sortOrder: col.sorter && col.key === localSort.field ? localSort.order : col.sortOrder,
  })), [localSort, productTypeMaxWidth, useRealtimeRate, profitSettings, favoriteIds])

  // 跨页保留勾选：preserveSelectedRowKeys 让翻页/数据刷新不清除已选 keys；
  // 勾选缓存记录已选项的完整数据（含非当前页），供批量操作按状态过滤。
  // 缓存随每次渲染同步（当前页 items 一定最新），历史页条目以最近一次可见时的数据为准，
  // 批量操作的最终状态校验仍由后端兜底
  const selectedItemsCacheRef = useRef<Map<number, ProductSelectionItem>>(new Map())
  items.forEach(i => selectedItemsCacheRef.current.set(i.id, i))
  const selectedItems = (selectedRowKeys as number[])
    .map(id => selectedItemsCacheRef.current.get(id))
    .filter(Boolean) as ProductSelectionItem[]

  const rowSelection = {
    selectedRowKeys,
    preserveSelectedRowKeys: true,
    onChange: (keys: React.Key[]) => setSelectedRowKeys(keys),
    getCheckboxProps: () => ({}),
  }

  return (
    <>
      <style>{`
        .ps-card .ant-card-head .ant-btn {
          padding: 0 11px;
        }
        .ps-card .ant-card-head .ant-select-selector {
          padding: 0 8px !important;
        }
        .ps-table .ant-table-thead > tr > th {
          text-align: center;
          white-space: nowrap;
          padding-left: 8px;
          padding-right: 8px;
        }
        .ps-table .ant-table-tbody > tr > td {
          text-align: center;
          vertical-align: middle;
        }
        .ps-table .ant-table-column-sorters {
          color: inherit;
          justify-content: center;
          gap: 4px;
          flex-wrap: nowrap;
        }
        .ps-table .ant-table-column-title {
          color: inherit;
          position: static;
          flex: none;
          white-space: nowrap;
        }
        .ps-table .ant-table-column-sorter {
          margin-left: 0;
          flex-shrink: 0;
        }
        .ps-table .ant-table-thead > tr > th.ant-table-column-sort {
          background: transparent !important;
        }
        .ps-table .ant-table-tbody > tr > td.ant-table-column-sort {
          background: transparent !important;
        }
      `}</style>
      <div style={{ padding: '8px 16px 16px', flex: 1, display: 'flex', flexDirection: 'column', overflow: 'hidden', minHeight: 0, position: 'relative' }}>
      <Tabs
        activeKey={activeTab}
        onChange={(key) => {
          setActiveTab(key as 'all' | 'pending' | 'approved' | 'empty' | 'favorites')
          setPagination(prev => ({ ...prev, current: 1 }))
          setSelectedRowKeys([])
        }}
        items={[
          { key: 'all', label: '全部' },
          { key: 'favorites', label: '收藏夹' },
          { key: 'empty', label: '未申请' },
          { key: 'grouping', label: '待拼团' },
          { key: 'pending', label: '待审批' },
          { key: 'approved', label: '已审批' },
          { key: 'rejected', label: '审批未通过' },
        ]}
        style={{ marginBottom: 8, flexShrink: 0 }}
        tabBarStyle={{ marginBottom: 0 }}
      />
      <Card
        style={{ flex: 1, display: 'flex', flexDirection: 'column', minHeight: 0 }}
        styles={{ body: { flex: 1, padding: 0, display: 'flex', flexDirection: 'column', overflow: 'hidden' } }}
        className="ps-card"
      >
        {activeTab !== 'favorites' && (
          <>
        {/* 筛选工具栏：筛选与操作分区，避免挤在卡片标题里错乱换行 */}
        <div
          style={{
            padding: '10px 16px',
            borderBottom: '1px solid #f0f0f0',
            display: 'flex',
            flexDirection: 'column',
            gap: 8,
            flexShrink: 0,
          }}
        >
          <div style={{ display: 'flex', flexWrap: 'wrap', alignItems: 'center', gap: 8 }}>
              <Input
                placeholder="搜索ASIN、产品标题、关键词..."
                prefix={<SearchOutlined />}
                allowClear
                style={{ width: 280 }}
                value={searchText}
                onChange={(e) => handleSearch(e.target.value)}
              />
              <Select
                placeholder="产品类型"
                options={typeOptions}
                allowClear
                showSearch
                optionFilterProp="label"
                style={{ width: 210 }}
                value={productTypeFilter}
                onChange={(v) => { setProductTypeFilter(v); setPagination(prev => ({ ...prev, current: 1 })) }}
              />
              <Select
                placeholder="站点"
                options={siteOptions}
                allowClear
                style={{ width: 90 }}
                value={siteFilter}
                onChange={(v) => { setSiteFilter(v); setPagination(prev => ({ ...prev, current: 1 })) }}
              />
              <Select
                mode="multiple"
                placeholder="状态"
                allowClear
                style={{ minWidth: 160, maxWidth: 280 }}
                value={statusFilter}
                options={[
                  { label: '未申请', value: 'empty' },
                  { label: '待审批', value: 'pending' },
                  { label: '已审批', value: 'approved' },
                  { label: '审批未通过', value: 'rejected' },
                ]}
                onChange={(v) => { setStatusFilter(v); setPagination(prev => ({ ...prev, current: 1 })) }}
              />
              <DatePicker.RangePicker
                placeholder={['开始日期', '结束日期']}
                style={{ width: 235 }}
                value={dateFilter}
                onChange={(v) => { setDateFilter(v as [dayjs.Dayjs, dayjs.Dayjs] | null); setPagination(prev => ({ ...prev, current: 1 })) }}
              />
              <Button onClick={handleReset}>重置</Button>
          </div>
          <div style={{ display: 'flex', flexWrap: 'wrap', alignItems: 'center', gap: 8, justifyContent: 'space-between' }}>
            <Space wrap size={8}>
              <Dropdown
                menu={{
                  items: [
                    {
                      key: 'batch-submit-approval',
                      icon: <FileTextOutlined />,
                      label: '批量申请选品',
                      disabled: selectedRowKeys.length === 0 || !selectedItems.some(i => !i.status),
                      onClick: handleBatchSubmitForApproval,
                    },
                    hasPermission('product_selection:approve') && {
                      key: 'batch-approve',
                      icon: <CheckOutlined />,
                      label: '批量审批',
                      disabled: selectedRowKeys.length === 0 || !selectedItems.some(i => i.status === 'pending'),
                      onClick: handleBatchApprove,
                    },
                    hasPermission('product_selection:approve') && {
                      key: 'batch-revoke-approval',
                      icon: <UndoOutlined />,
                      label: '批量撤回审批',
                      danger: true,
                      disabled: selectedRowKeys.length === 0 || !selectedItems.some(i => i.status === 'approved'),
                      onClick: handleBatchRevokeApproval,
                    },
                    hasPermission('product_selection:approve') && {
                      key: 'batch-reject',
                      icon: <CloseOutlined />,
                      label: '批量拒绝',
                      danger: true,
                      disabled: selectedRowKeys.length === 0 || !selectedItems.some(i => i.status === 'pending'),
                      onClick: () => openRejectModal(
                        selectedItems.filter(i => i.status === 'pending').map(i => i.id)
                      ),
                    },
                    {
                      key: 'batch-cancel-application',
                      icon: <DeleteOutlined />,
                      label: '批量取消申请',
                      danger: true,
                      disabled: selectedRowKeys.length === 0 || !selectedItems.some(i => i.status === 'pending'),
                      onClick: handleBatchCancelApprovalApplication,
                    },
                    {
                      key: 'batch-rescrape-fba',
                      icon: <SyncOutlined />,
                      label: '重算FBA利润',
                      onClick: handleBatchRescrapeFba,
                    },
                    {
                      key: 'batch-recalc-scores',
                      icon: <SyncOutlined />,
                      label: '重算评分',
                      disabled: selectedRowKeys.length === 0,
                      onClick: handleBatchRecalcScores,
                    },
                    {
                      key: 'batch-analyze',
                      icon: <RobotOutlined />,
                      label: batchProgress ? `AI分析中 ${batchProgress.completed}/${batchProgress.total}` : 'AI分析',
                      disabled: selectedRowKeys.length === 0 || !!batchProgress,
                      onClick: handleBatchAnalyze,
                    },
                    {
                      key: 'batch-add-favorite',
                      icon: <StarOutlined />,
                      label: '加入收藏夹',
                      disabled: selectedRowKeys.length === 0,
                      onClick: handleBatchAddFavorite,
                    },
                    {
                      key: 'batch-remove-favorite',
                      icon: <StarFilled />,
                      label: '移出收藏夹',
                      disabled: selectedRowKeys.length === 0 || !selectedItems.some(i => favoriteIds.has(i.id)),
                      onClick: handleBatchRemoveFavorite,
                    },
                    {
                      key: 'batch-delete',
                      icon: <DeleteOutlined />,
                      label: '删除',
                      danger: true,
                      disabled: selectedRowKeys.length === 0,
                      onClick: handleBatchDelete,
                    },
                  ].filter(Boolean) as any[],
                }}
                trigger={['click']}
                getPopupContainer={() => document.body}
              >
                <Button
                  loading={analyzingIds.size > 0}
                  disabled={selectedRowKeys.length === 0}
                >
                  <Space size={2}>
                    批量({selectedRowKeys.length})
                    <DownOutlined />
                  </Space>
                </Button>
              </Dropdown>
              <Button
                icon={<StarFilled style={{ color: '#faad14' }} />}
                onClick={() => {
                  setActiveTab('favorites')
                  setPagination(prev => ({ ...prev, current: 1 }))
                  setSelectedRowKeys([])
                }}
              >
                收藏夹
              </Button>
              {hasPermission('product_selection:settings') && (
                <Button onClick={() => setSettingsOpen(true)}>
                  利润计算逻辑
                </Button>
              )}
              <Button
                icon={<PlusOutlined />}
                type="primary"
                onClick={() => {
                  amazonForm.resetFields()
                  amazonForm.setFieldsValue({ site: 'us' })
                  setAmazonResults(null)
                  setAmazonModal({ open: true, submitting: false })
                }}
              >
                ASIN导入
              </Button>
              <Button onClick={handleRescrapeFbaAll} loading={recalcing}>
                重新计算FBA利润
              </Button>
              <Button onClick={handleRecalcAllScores} loading={scoreRecalcing}>
                重算评分
              </Button>
              <Button
                onClick={handleSwitchRate}
                loading={switchingRate}
                type={useRealtimeRate ? 'primary' : 'default'}
              >
                切换汇率
              </Button>
              <Tooltip
                title={
                  <div>
                    <div>当前使用：{useRealtimeRate ? '实时汇率' : '抓取时汇率'}</div>
                    {currentRates.length > 0 ? (
                      currentRates.map(r => (
                        <div key={r.currency}>1 {r.currency} = {r.rate} CNY</div>
                      ))
                    ) : (
                      <div>暂无汇率数据，请先切换汇率</div>
                    )}
                  </div>
                }
              >
                <Space size={4} style={{ color: '#8c8c8c', fontSize: 13, cursor: 'help' }}>
                  <QuestionCircleOutlined style={{ fontSize: 14 }} />
                  <span>{useRealtimeRate ? '实时汇率' : '抓取时汇率'}</span>
                </Space>
              </Tooltip>
            </Space>
          </div>
        </div>
        <div ref={tableWrapRef} style={{ flex: 1, minHeight: 0, padding: '0 16px' }}>
          <Table
            className="ps-table"
            size="middle"
            loading={loading}
            rowSelection={rowSelection}
            dataSource={items}
            columns={columns}
            rowKey="id"
            scroll={{ x: 3593, y: tableScrollY }}
            onChange={(pg, _, sorter) => {
              setPagination(prev => ({ ...prev, current: pg.current, pageSize: pg.pageSize || 20 }))
              if (sorter && !Array.isArray(sorter) && sorter.columnKey) {
                const newSort = {
                  field: sorter.columnKey as string,
                  order: sorter.order as 'ascend' | 'descend' | null,
                }
                // 如果排序变化，重置到第一页
                if (newSort.field !== localSort.field || newSort.order !== localSort.order) {
                  setPagination(prev => ({ ...prev, current: 1 }))
                }
                setLocalSort(newSort)
              } else if (!sorter || !sorter.columnKey) {
                setLocalSort({ field: null, order: null })
              }
            }}
            pagination={{
              current: pagination.current,
              pageSize: pagination.pageSize,
              total: pagination.total,
              showSizeChanger: true,
              showQuickJumper: true,
              showTotal: total => `共 ${total} 条`,
            }}
            sticky={{ offsetHeader: 0 }}
          />
        </div>
          </>
        )}
        {activeTab === 'favorites' && (
          <SelectionFavoritesPanel
            refreshKey={favoriteVersion}
            onViewDetail={handleViewFavoriteDetail}
            onChanged={() => {
              fetchFavoriteIds()
              setFavoriteVersion(v => v + 1)
            }}
          />
        )}
      </Card>

      <Modal
        title={editingItem ? '编辑选品' : '新增选品'}
        open={modalOpen}
        onOk={handleSubmit}
        onCancel={() => setModalOpen(false)}
        width={800}
        destroyOnClose
      >
        <Form form={form} layout="vertical">
          <Row gutter={16}>
            <Col span={12}>
              <Form.Item
                name="product_title"
                label="产品标题"
                rules={[{ required: true, message: '请输入产品标题' }]}
              >
                <Input placeholder="请输入产品标题" />
              </Form.Item>
            </Col>
            <Col span={12}>
              <Form.Item name="asin" label="ASIN">
                <Input placeholder="请输入ASIN" />
              </Form.Item>
            </Col>
          </Row>
          <Row gutter={16}>
            <Col span={12}>
              <Form.Item name="url" label="URL">
                <Input placeholder="请输入产品URL" />
              </Form.Item>
            </Col>
            <Col span={12}>
              <Form.Item name="image_url" label="图片链接">
                <Input placeholder="请输入图片链接" />
              </Form.Item>
            </Col>
          </Row>
          <Row gutter={16}>
            <Col span={8}>
              <Form.Item name="price" label="价格">
                <InputNumber style={{ width: '100%' }} placeholder="价格" min={0} precision={2} prefix="$" />
              </Form.Item>
            </Col>
            <Col span={8}>
              <Form.Item name="commission" label="佣金">
                <InputNumber style={{ width: '100%' }} placeholder="佣金" min={0} precision={2} prefix="$" />
              </Form.Item>
            </Col>
            <Col span={8}>
              <Form.Item name="weight_kg" label="重量(kg)">
                <InputNumber style={{ width: '100%' }} placeholder="重量" min={0} precision={2} />
              </Form.Item>
            </Col>
          </Row>
          <Row gutter={16}>
            <Col span={8}>
              <Form.Item name="first_leg_cost" label="头程">
                <InputNumber style={{ width: '100%' }} placeholder="头程费用" min={0} precision={2} prefix="$" />
              </Form.Item>
            </Col>
            <Col span={8}>
              <Form.Item name="last_mile_cost" label="尾程">
                <InputNumber style={{ width: '100%' }} placeholder="尾程费用" min={0} precision={2} prefix="$" />
              </Form.Item>
            </Col>
            <Col span={8}>
              <Form.Item name="cost_at_15_profit" label="进货价（需低于）">
                <InputNumber style={{ width: '100%' }} placeholder="成本" min={0} precision={2} prefix="¥" />
              </Form.Item>
            </Col>
          </Row>
          <Row gutter={16}>
            <Col span={8}>
              <Form.Item name="rating" label="评分">
                <InputNumber style={{ width: '100%' }} placeholder="评分" min={0} max={5} precision={1} />
              </Form.Item>
            </Col>
            <Col span={8}>
              <Form.Item name="review_count" label="评论数">
                <InputNumber style={{ width: '100%' }} placeholder="评论数" min={0} />
              </Form.Item>
            </Col>
            <Col span={8}>
              <Form.Item name="monthly_sales" label="近一个月销量">
                <InputNumber style={{ width: '100%' }} placeholder="月销量" min={0} />
              </Form.Item>
            </Col>
          </Row>
          <Row gutter={16}>
            <Col span={8}>
              <Form.Item name="product_type" label="类型">
                <Select placeholder="选择类型" options={typeOptions} allowClear />
              </Form.Item>
            </Col>
            <Col span={8}>
              <Form.Item name="traffic_trend" label="流量趋势">
                <Input placeholder="如：上升、下降、平稳" />
              </Form.Item>
            </Col>
            <Col span={8}>
              <Form.Item name="keywords" label="关键词">
                <Input placeholder="请输入关键词" />
              </Form.Item>
            </Col>
          </Row>
          <Row gutter={16}>
            <Col span={8}>
              <Form.Item name="category" label="类目">
                <Input placeholder="多级类目用 > 分隔，如：家居 > 厨房 > 水杯" />
              </Form.Item>
            </Col>
          </Row>
        </Form>
      </Modal>

      {/* 参与拼团弹窗 */}
      <Modal
        title="参与拼团"
        open={groupBuyModal.open}
        onOk={handleGroupBuySubmit}
        onCancel={() => setGroupBuyModal({ open: false, item: null })}
        okText="确定"
        cancelText="取消"
        confirmLoading={groupBuySubmitting}
        width={440}
        destroyOnClose
      >
        {groupBuyModal.item && (() => {
          const info = groupInfoOf(groupBuyModal.item)
          const percent = info.moq > 0 ? Math.min(100, Math.round((info.joined / info.moq) * 100)) : 0
          return (
            <>
              <Descriptions column={1} size="small" style={{ marginBottom: 12 }}>
                <Descriptions.Item label="ASIN">{groupBuyModal.item.asin}</Descriptions.Item>
                <Descriptions.Item label="产品">
                  <Text style={{ maxWidth: 280, display: 'inline-block', overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
                    {groupBuyModal.item.product_title}
                  </Text>
                </Descriptions.Item>
                <Descriptions.Item label="拼团剩余">
                  <GroupingCountdownText deadline={groupBuyModal.item.group_deadline} />
                </Descriptions.Item>
              </Descriptions>
              <div style={{ marginBottom: 4 }}>
                <Text strong>已拼采购数：{info.joined}</Text>
                <Text type="secondary"> / 起订量：{info.moq}</Text>
              </div>
              <Progress percent={percent} status={info.joined >= info.moq && info.moq > 0 ? 'success' : 'active'} />
              {info.members.length > 0 && (
                <div style={{ marginTop: 4, marginBottom: 12 }}>
                  {info.members.map((m, idx) => (
                    <Tag key={`${m.user_id}-${idx}`} color={m.user_id === groupBuyModal.item?.applicant_id ? 'blue' : 'default'}>
                      {`${m.username}${m.store_group_name ? `·${m.store_group_name}` : ''}：${m.quantity}`}
                    </Tag>
                  ))}
                </div>
              )}
              {user && groupBuyModal.item.applicant_id === user.id && (
                <Alert
                  type="info"
                  showIcon
                  style={{ marginBottom: 12 }}
                  message={`您是发起人，输入的数量将累加到您已拼的数量（当前 ${info.members.find(m => m.user_id === user.id)?.quantity ?? info.joined}）`}
                />
              )}
              <Form layout="vertical">
                <Form.Item label="我要拼的数量" required style={{ marginBottom: 0 }}>
                  <InputNumber
                    min={1}
                    precision={0}
                    style={{ width: '100%' }}
                    placeholder="请输入拼团数量"
                    value={groupBuyModal.quantity}
                    onChange={(v) => setGroupBuyModal(prev => ({ ...prev, quantity: v ?? undefined }))}
                  />
                </Form.Item>
              </Form>
            </>
          )
        })()}
      </Modal>

      {/* ASIN 导入选品弹窗：拼接亚马逊链接自动抓取 */}
      <Modal
        title="ASIN导入选品"
        open={amazonModal.open}
        onOk={handleAmazonImport}
        onCancel={() => setAmazonModal({ open: false, submitting: false })}
        okText="导入"
        cancelText="取消"
        confirmLoading={amazonModal.submitting}
        width={520}
        destroyOnClose
      >
        <Alert
          type="info"
          showIcon
          style={{ marginBottom: 12 }}
          message="输入 ASIN 后自动拼接亚马逊链接抓取：标题/售价/评分/评论数/主图，FBA费用（佣金/尾程/重量）调卖家精灵接口，头程按重量自动计算"
        />
        <Form form={amazonForm} layout="vertical">
          <Form.Item name="site" label="站点" rules={[{ required: true, message: '请选择站点' }]}>
            <Select
              options={[
                { label: '美国站', value: 'us' },
                { label: '德国站', value: 'de' },
                { label: '英国站', value: 'uk' },
              ]}
              placeholder="选择站点"
            />
          </Form.Item>
          <Form.Item
            name="asins"
            label="ASIN（每行一个，可逗号分隔，单次最多 20 个）"
            rules={[{ required: true, message: '请输入ASIN' }]}
          >
            <Input.TextArea rows={6} placeholder={'B0CXYZ1234\nB0ABCD5678'} />
          </Form.Item>
        </Form>
        {amazonResults && (
          <div style={{ maxHeight: 220, overflow: 'auto' }}>
            {amazonResults.map(r => (
              <div key={r.asin} style={{ display: 'flex', gap: 8, alignItems: 'flex-start', padding: '4px 0', borderBottom: '1px solid #f0f0f0' }}>
                {r.ok
                  ? <CheckOutlined style={{ color: '#52c41a', marginTop: 3 }} />
                  : <CloseOutlined style={{ color: '#ff4d4f', marginTop: 3 }} />}
                <div style={{ flex: 1, minWidth: 0 }}>
                  <div>
                    <Text strong>{r.asin}</Text>
                    {r.ok && r.title && (
                      <Text type="secondary" style={{ marginLeft: 8, fontSize: 12 }}>
                        {r.title.slice(0, 40)}{r.title.length > 40 ? '...' : ''}
                      </Text>
                    )}
                  </div>
                  {!r.ok && r.error && <Text type="danger" style={{ fontSize: 12 }}>{r.error}</Text>}
                </div>
              </div>
            ))}
          </div>
        )}
      </Modal>

      {/* 申请选品弹窗（批量时为分页向导：每页一条 ASIN） */}
      <Modal
        title={isBatchWizard
          ? `批量申请选品（第 ${batchStep + 1}/${batchWizardItems.length} 个）`
          : `申请选品${applyModal.ids.length > 1 ? `（${applyModal.ids.length} 条）` : ''}`}
        open={applyModal.open}
        onOk={handleApplySubmit}
        onCancel={() => setApplyModal({ open: false, ids: [] })}
        confirmLoading={applySubmitting}
        width={560}
        destroyOnClose
        maskClosable={false}
        afterOpenChange={(open) => {
          // 打开动画结束后（Form 已挂载）再回填，否则 setFieldsValue 丢失
          if (open) {
            applyForm.resetFields()
            const cur = isBatchWizard ? batchWizardItems[batchStep] : applyModal.item
            applyForm.setFieldsValue(batchPageData[batchStep] ?? defaultApplyValues(cur))
          }
        }}
        footer={isBatchWizard ? [
          <Button key="cancel" onClick={() => setApplyModal({ open: false, ids: [] })}>取消</Button>,
          <Button key="prev" disabled={batchStep === 0} onClick={() => goBatchStep(batchStep - 1)}>上一页</Button>,
          batchStep < batchWizardItems.length - 1
            ? <Button key="next" type="primary" onClick={() => goBatchStep(batchStep + 1)}>下一页</Button>
            : <Button key="submit" type="primary" loading={applySubmitting} onClick={handleApplySubmit}>提交申请（{batchWizardItems.length} 条）</Button>,
        ] : undefined}
      >
        {isBatchWizard && batchWizardItems[batchStep] ? (
          <div style={{ display: 'flex', alignItems: 'center', gap: 12, marginBottom: 12 }}>
            {batchWizardItems[batchStep].image_url ? (
              <Image src={batchWizardItems[batchStep].image_url} width={48} height={48} style={{ objectFit: 'cover', borderRadius: 4 }} />
            ) : (
              <div style={{ width: 48, height: 48, background: '#f5f5f5', borderRadius: 4 }} />
            )}
            <div style={{ flex: 1, minWidth: 0 }}>
              <div style={{ fontWeight: 600 }}>ASIN：{batchWizardItems[batchStep].asin}</div>
              <Text type="secondary" ellipsis style={{ maxWidth: 360, display: 'block' }}>{batchWizardItems[batchStep].product_title}</Text>
            </div>
          </div>
        ) : (
          applyModal.item && applyModal.ids.length === 1 && (
            <div style={{ marginBottom: 16 }}>
              <Text type="secondary">产品：</Text>
              <Text ellipsis style={{ maxWidth: 380 }}>{applyModal.item.product_title}</Text>
            </div>
          )
        )}
        <Form form={applyForm} layout="vertical">
          <Form.Item label="1688链接" required style={{ marginBottom: 4 }}>
            <Form.List name="ali_1688_urls">
              {(fields, { add, remove }, { errors }) => (
                <>
                  {fields.map((field, index) => (
                    <Row key={field.key} gutter={8} align="middle" style={{ marginBottom: 4 }}>
                      <Col flex="auto">
                        <Form.Item
                          name={field.name}
                          noStyle
                          rules={[
                            { required: index === 0, message: '请输入1688链接' },
                            { type: 'url', message: '请输入有效的链接地址' },
                          ]}
                        >
                          <Input placeholder="https://detail.1688.com/..." />
                        </Form.Item>
                      </Col>
                      <Col flex="none">
                        <Space size={0}>
                          {fields.length > 1 && (
                            <Button type="text" size="small" icon={<MinusCircleOutlined />} onClick={() => remove(field.name)} />
                          )}
                          {index === fields.length - 1 && (
                            <Button type="text" size="small" icon={<PlusOutlined />} onClick={() => add('')} />
                          )}
                        </Space>
                      </Col>
                    </Row>
                  ))}
                  <Form.ErrorList errors={errors} />
                </>
              )}
            </Form.List>
          </Form.Item>
          <Row gutter={16}>
            <Col span={12}>
              <Form.Item
                name="purchase_price"
                label="采购价格（¥）"
                rules={[{ required: true, message: '请输入采购价格' }]}
              >
                <InputNumber style={{ width: '100%' }} min={0} precision={2} placeholder="人民币" />
              </Form.Item>
            </Col>
            <Col span={12}>
              <Form.Item
                name="moq"
                label={
                  <Space size={4}>
                    <span>起订量</span>
                    <Tooltip title="起订量最低为 1">
                      <QuestionCircleOutlined style={{ color: 'rgba(0,0,0,0.45)', cursor: 'help' }} />
                    </Tooltip>
                  </Space>
                }
                rules={[{ required: true, message: '请输入起订量' }]}
              >
                <InputNumber style={{ width: '100%' }} min={1} precision={0} placeholder="MOQ" />
              </Form.Item>
            </Col>
          </Row>
          {/* 申请店铺分组：表格形式（店铺分组 | 数量），数量在此逐行填写，至少填写一行 */}
          <Form.Item label="申请店铺分组" required style={{ marginBottom: 8 }}>
            <Form.List
              name="store_rows"
              initialValue={[{ store_group_id: undefined, quantity: undefined }]}
              rules={[
                {
                  validator: async (_, rows) => {
                    if (!Array.isArray(rows) || rows.length === 0) {
                      throw new Error('请至少填写一行申请店铺分组')
                    }
                  },
                },
              ]}
            >
              {(fields, { add, remove }, { errors }) => (
                <div>
                  <div style={{ border: '1px solid #f0f0f0', borderRadius: 6, overflow: 'hidden' }}>
                    <div style={{ display: 'flex', background: '#fafafa', padding: '6px 8px', fontSize: 13, color: 'rgba(0,0,0,0.65)' }}>
                      <div style={{ flex: '1 1 auto', minWidth: 0, boxSizing: 'border-box' }}>店铺分组</div>
                      <div style={{ width: 120, paddingLeft: 8, boxSizing: 'border-box' }}>数量</div>
                      <div style={{ width: 32, boxSizing: 'border-box' }} />
                    </div>
                    {fields.map((field, index) => {
                      const selectedIds = (applyStoreRowsWatch || [])
                        .map((r: any) => r?.store_group_id)
                        .filter((v: any) => v != null)
                      const currentGid = (applyStoreRowsWatch || [])[index]?.store_group_id
                      return (
                        <div
                          key={field.key}
                          style={{ display: 'flex', alignItems: 'flex-start', padding: '8px 8px 0', borderTop: index === 0 ? 'none' : '1px solid #f0f0f0' }}
                        >
                          <div style={{ flex: '1 1 auto', minWidth: 0 }}>
                            <Form.Item
                              name={[field.name, 'store_group_id']}
                              rules={[{ required: true, message: '请选择店铺分组' }]}
                              style={{ marginBottom: 8 }}
                            >
                              <Select
                                placeholder="选择店铺分组"
                                showSearch
                                allowClear
                                optionFilterProp="label"
                                options={storeGroupOptions.filter(o => o.value === currentGid || !selectedIds.includes(o.value))}
                              />
                            </Form.Item>
                          </div>
                          <div style={{ width: 120, paddingLeft: 8, boxSizing: 'border-box' }}>
                            <Form.Item
                              name={[field.name, 'quantity']}
                              rules={[{ required: true, message: '请输入数量' }]}
                              style={{ marginBottom: 8 }}
                            >
                              <InputNumber style={{ width: '100%' }} min={1} precision={0} placeholder="数量" />
                            </Form.Item>
                          </div>
                          <div style={{ width: 32, paddingTop: 4, boxSizing: 'border-box' }}>
                            <Button
                              type="text"
                              danger
                              icon={<MinusCircleOutlined />}
                              disabled={fields.length <= 1}
                              onClick={() => remove(field.name)}
                            />
                          </div>
                        </div>
                      )
                    })}
                  </div>
                  <Button
                    type="dashed"
                    block
                    icon={<PlusOutlined />}
                    style={{ marginTop: 8 }}
                    onClick={() => add({ store_group_id: undefined, quantity: undefined })}
                  >
                    添加一行
                  </Button>
                  <Form.ErrorList errors={errors} />
                </div>
              )}
            </Form.List>
          </Form.Item>
          <Form.Item name="apply_remark" label="备注">
            <Input.TextArea rows={2} maxLength={500} showCount placeholder="选品备注说明（选填）" />
          </Form.Item>
          <Form.Item label="上传图片">
            <Upload
              listType="picture-card"
              fileList={applyImgFiles}
              accept="image/*"
              multiple
              customRequest={async (options: any) => {
                const { file, onSuccess, onError } = options
                try {
                  // TOS 存放：选品/{ASIN}_申请选品_{序号}.{ext}
                  const seq = ++applyUploadSeqRef.current
                  const curAsin = isBatchWizard ? batchWizardItems[batchStep]?.asin : applyModal.item?.asin
                  const asin = curAsin || String(Date.now())
                  const res = await uploadApi.uploadImage(file as File, `${asin}_申请选品_${seq}`, '选品')
                  if (res.data.success) onSuccess?.(res.data.data)
                  else onError?.(new Error(res.data.message || '上传失败'))
                } catch (err: any) {
                  onError?.(err)
                }
              }}
              onChange={({ fileList }) => setApplyImgFiles(fileList)}
              onPreview={(file) => {
                const url: string | undefined = file.url || file.response?.url || file.thumbUrl
                if (url) setApplyPreview({ open: true, url })
              }}
            >
              {applyImgFiles.length >= 8 ? null : (
                <div><PlusOutlined /><div style={{ marginTop: 4 }}>上传</div></div>
              )}
            </Upload>
            <Image
              style={{ display: 'none' }}
              src={applyPreview.url}
              preview={{
                visible: applyPreview.open,
                src: applyPreview.url,
                onVisibleChange: (v) => setApplyPreview(prev => ({ ...prev, open: v })),
              }}
            />
          </Form.Item>
        </Form>
      </Modal>

      {/* 审批弹窗：内嵌开发机器人新品表单，提交后自动审批通过并创建产品与补货单 */}
      <Modal
        title={`审批 - 完善新品信息${devApproveModal.item ? `（${devApproveModal.item.asin || devApproveModal.item.product_title || ''}）` : ''}`}
        open={devApproveModal.open}
        onCancel={() => setDevApproveModal({ open: false })}
        width={860}
        destroyOnClose
        footer={[
          <Button key="cancel" onClick={() => setDevApproveModal({ open: false })}>取消</Button>,
          <Button key="ok" type="primary" loading={devApproveSubmitting} onClick={handleDevApproveSubmit}>
            提交并审批通过
          </Button>,
        ]}
      >
        <Alert
          type="info"
          showIcon
          style={{ marginBottom: 16 }}
          message="已带出选品申请信息，请补全必填项；提交后自动创建新品、产品与补货单，选品标记为已审批"
        />
        <Form form={devApproveForm} layout="vertical" disabled={devApproveLoading}>
          <Row gutter={12}>
            <Col span={12}>
              <Form.Item name="title" label="英文标题" rules={[{ required: true, message: '请输入英文标题' }]}>
                <Input placeholder="只填英文" maxLength={75} showCount />
              </Form.Item>
            </Col>
            <Col span={12}>
              <Form.Item name="product_title" label="英文标题关键词" rules={[{ required: true, message: '请输入英文标题关键词' }]}>
                <Input.TextArea rows={1} placeholder="只填英文，多个关键词用逗号分隔" />
              </Form.Item>
            </Col>
          </Row>
          <Row gutter={12}>
            <Col span={12}>
              <Form.Item name="product_name_zh" label="产品中文名称" rules={[{ required: true, message: '请输入产品中文名称' }]}>
                <Input placeholder="产品中文名称" maxLength={200} />
              </Form.Item>
            </Col>
            <Col span={12}>
              <Form.Item name="category" label="类目" rules={[{ required: true, message: '请选择类目' }]}>
                <Select placeholder="选择商品类目" options={DEV_CATEGORY_OPTIONS} showSearch />
              </Form.Item>
            </Col>
          </Row>
          <Row gutter={12}>
            <Col span={8}>
              <Form.Item name="urgency" label="产品紧急度">
                <Select options={DEV_URGENCY_OPTIONS} />
              </Form.Item>
            </Col>
            <Col span={8}>
              <Form.Item name="seasonality" label="产品季节性">
                <Select options={DEV_SEASONALITY_OPTIONS} />
              </Form.Item>
            </Col>
            <Col span={8}>
              <Form.Item name="development_date" label="日期" rules={[{ required: true, message: '请选择日期' }]}>
                <DatePicker style={{ width: '100%' }} />
              </Form.Item>
            </Col>
          </Row>
          <Row gutter={12}>
            <Col span={8}>
              <Form.Item name="purchase_price" label="进货价">
                <InputNumber style={{ width: '100%' }} min={0} precision={2} prefix="¥" placeholder="进货价" />
              </Form.Item>
            </Col>
            <Col span={8}>
              <Form.Item name="selling_price" label="售价">
                <InputNumber style={{ width: '100%' }} min={0} precision={2} placeholder="售价" />
              </Form.Item>
            </Col>
            <Col span={8}>
              <Form.Item name="competitors" label="竞品ASIN">
                <Input placeholder="竞品ASIN" maxLength={100} />
              </Form.Item>
            </Col>
          </Row>
          <Form.Item name="purchase_link" label="采购链接">
            <Input placeholder="粘贴采购链接（1688/淘宝等）" allowClear />
          </Form.Item>
          <Form.Item name="purchase_info" label="采购信息备注">
            <Input.TextArea rows={2} placeholder="采购信息备注（选填）" maxLength={500} />
          </Form.Item>
          <Form.Item label="关联店铺分组与采购数量" style={{ marginBottom: 4 }}>
            <Form.List name="store_rows">
              {(fields, { add, remove }) => (
                <>
                  {fields.map(field => (
                    <Row key={field.key} gutter={8} style={{ marginBottom: 8 }}>
                      <Col span={12}>
                        <Form.Item name={[field.name, 'group']} noStyle>
                          <Select placeholder="选择店铺分组" options={storeGroupOptions} showSearch allowClear />
                        </Form.Item>
                      </Col>
                      <Col span={8}>
                        <Form.Item name={[field.name, 'quantity']} noStyle>
                          <InputNumber style={{ width: '100%' }} min={1} precision={0} placeholder="采购数量" />
                        </Form.Item>
                      </Col>
                      <Col span={4}>
                        <Button type="text" danger icon={<MinusCircleOutlined />} onClick={() => remove(field.name)} />
                      </Col>
                    </Row>
                  ))}
                  <Button type="dashed" block icon={<PlusOutlined />} onClick={() => add({ group: undefined, quantity: undefined })}>
                    添加店铺分组
                  </Button>
                </>
              )}
            </Form.List>
          </Form.Item>
        </Form>
      </Modal>

      {/* 批量审批弹窗：分页向导（每页一条选品 + 完整新品表单，逐条联动审批） */}
      <Modal
        title={batchApproveItems.length > 1
          ? `批量审批（第 ${batchApproveStep + 1}/${batchApproveItems.length} 条）`
          : '批量审批'}
        open={batchApproveModalOpen}
        onCancel={() => setBatchApproveModalOpen(false)}
        confirmLoading={batchApproveSubmitting}
        width={860}
        destroyOnClose
        afterOpenChange={(open) => {
          // Modal destroyOnClose：打开前 setFieldsValue 会丢失，挂载后按当前页快照兜底回填
          if (!open) return
          const snap = batchApprovePageDataRef.current[batchApproveStepRef.current]
          devApproveForm.resetFields()
          if (snap) devApproveForm.setFieldsValue(snap)
        }}
        footer={[
          <Button key="cancel" onClick={() => setBatchApproveModalOpen(false)}>取消</Button>,
          <Button key="prev" disabled={batchApproveStep === 0} onClick={() => goBatchApproveStep(batchApproveStep - 1)}>上一页</Button>,
          batchApproveStep < batchApproveItems.length - 1
            ? <Button key="next" type="primary" onClick={() => goBatchApproveStep(batchApproveStep + 1)}>下一页</Button>
            : <Button key="submit" type="primary" loading={batchApproveSubmitting} onClick={handleBatchApproveSubmit}>提交审批（{batchApproveItems.length} 条）</Button>,
        ]}
      >
        {batchApproveItems.length > 0 && (() => {
          const item = batchApproveItems[batchApproveStep]
          const sgNames = (item.store_group_names && item.store_group_names.length > 0)
            ? item.store_group_names
            : (item.store_group_name ? [item.store_group_name] : [])
          return (
            <>
              <Alert
                type="info"
                showIcon
                style={{ marginBottom: 12 }}
                message={`第 ${batchApproveStep + 1} 条，共 ${batchApproveItems.length} 条；已带出申请信息，补全必填项后提交，将自动创建新品、产品与补货单`}
              />
              <Descriptions column={3} size="small" style={{ marginBottom: 12 }}>
                <Descriptions.Item label="ASIN">{item.asin || '-'}</Descriptions.Item>
                <Descriptions.Item label="申请人">{item.applicant_name || '-'}</Descriptions.Item>
                <Descriptions.Item label="采购价格">
                  {item.purchase_price != null ? `¥${Number(item.purchase_price).toFixed(2)}` : '-'}
                </Descriptions.Item>
                <Descriptions.Item label="店铺分组" span={3}>
                  {sgNames.length > 0
                    ? sgNames.map((n, i) => <Tag key={i} color="blue">{n}</Tag>)
                    : '-'}
                </Descriptions.Item>
                <Descriptions.Item label="拼团成员" span={3}>
                  {(item.group_members || []).length > 0
                    ? item.group_members!.map((m, idx) => (
                      <Tag key={`${m.user_id}-${idx}`} color={m.store_group_name ? 'blue' : 'default'}>
                        {`${m.username}${m.store_group_name ? `·${m.store_group_name}` : ''}：${m.quantity}`}
                      </Tag>
                    ))
                    : '-'}
                </Descriptions.Item>
              </Descriptions>
              <Form form={devApproveForm} layout="vertical" disabled={batchApproveLoading}>
                <Row gutter={12}>
                  <Col span={12}>
                    <Form.Item name="title" label="英文标题" rules={[{ required: true, message: '请输入英文标题' }]}>
                      <Input placeholder="只填英文" maxLength={75} showCount />
                    </Form.Item>
                  </Col>
                  <Col span={12}>
                    <Form.Item name="product_title" label="英文标题关键词" rules={[{ required: true, message: '请输入英文标题关键词' }]}>
                      <Input.TextArea rows={1} placeholder="只填英文，多个关键词用逗号分隔" />
                    </Form.Item>
                  </Col>
                </Row>
                <Row gutter={12}>
                  <Col span={12}>
                    <Form.Item name="product_name_zh" label="产品中文名称" rules={[{ required: true, message: '请输入产品中文名称' }]}>
                      <Input placeholder="产品中文名称" maxLength={200} />
                    </Form.Item>
                  </Col>
                  <Col span={12}>
                    <Form.Item name="category" label="类目" rules={[{ required: true, message: '请选择类目' }]}>
                      <Select placeholder="选择商品类目" options={DEV_CATEGORY_OPTIONS} showSearch />
                    </Form.Item>
                  </Col>
                </Row>
                <Row gutter={12}>
                  <Col span={8}>
                    <Form.Item name="urgency" label="产品紧急度">
                      <Select options={DEV_URGENCY_OPTIONS} />
                    </Form.Item>
                  </Col>
                  <Col span={8}>
                    <Form.Item name="seasonality" label="产品季节性">
                      <Select options={DEV_SEASONALITY_OPTIONS} />
                    </Form.Item>
                  </Col>
                  <Col span={8}>
                    <Form.Item name="development_date" label="日期" rules={[{ required: true, message: '请选择日期' }]}>
                      <DatePicker style={{ width: '100%' }} />
                    </Form.Item>
                  </Col>
                </Row>
                <Row gutter={12}>
                  <Col span={8}>
                    <Form.Item name="purchase_price" label="进货价">
                      <InputNumber style={{ width: '100%' }} min={0} precision={2} prefix="¥" placeholder="进货价" />
                    </Form.Item>
                  </Col>
                  <Col span={8}>
                    <Form.Item name="selling_price" label="售价">
                      <InputNumber style={{ width: '100%' }} min={0} precision={2} placeholder="售价" />
                    </Form.Item>
                  </Col>
                  <Col span={8}>
                    <Form.Item name="competitors" label="竞品ASIN">
                      <Input placeholder="竞品ASIN" maxLength={100} />
                    </Form.Item>
                  </Col>
                </Row>
                <Form.Item name="purchase_link" label="采购链接">
                  <Input placeholder="粘贴采购链接（1688/淘宝等）" allowClear />
                </Form.Item>
                <Form.Item name="purchase_info" label="采购信息备注">
                  <Input.TextArea rows={2} placeholder="采购信息备注（选填）" maxLength={500} />
                </Form.Item>
                <Form.Item label="关联店铺分组与采购数量" style={{ marginBottom: 4 }}>
                  <Form.List name="store_rows">
                    {(fields, { add, remove }) => (
                      <>
                        {fields.map(field => (
                          <Row key={field.key} gutter={8} style={{ marginBottom: 8 }}>
                            <Col span={12}>
                              <Form.Item name={[field.name, 'group']} noStyle>
                                <Select placeholder="选择店铺分组" options={storeGroupOptions} showSearch allowClear />
                              </Form.Item>
                            </Col>
                            <Col span={8}>
                              <Form.Item name={[field.name, 'quantity']} noStyle>
                                <InputNumber style={{ width: '100%' }} min={1} precision={0} placeholder="采购数量" />
                              </Form.Item>
                            </Col>
                            <Col span={4}>
                              <Button type="text" danger icon={<MinusCircleOutlined />} onClick={() => remove(field.name)} />
                            </Col>
                          </Row>
                        ))}
                        <Button type="dashed" block icon={<PlusOutlined />} onClick={() => add({ group: undefined, quantity: undefined })}>
                          添加店铺分组
                        </Button>
                      </>
                    )}
                  </Form.List>
                </Form.Item>
              </Form>
            </>
          )
        })()}
      </Modal>

      {/* 拒绝审批弹窗：拒绝原因选填 */}
      <Modal
        title={rejectModal.ids.length > 1 ? `批量拒绝（${rejectModal.ids.length} 条）` : '拒绝审批'}
        open={rejectModal.open}
        onOk={handleRejectSubmit}
        onCancel={() => setRejectModal({ open: false, ids: [] })}
        confirmLoading={rejectSubmitting}
        okText="确认拒绝"
        okType="danger"
        cancelText="取消"
        width={480}
        destroyOnClose
      >
        <div style={{ marginBottom: 12 }}>
          <Text type="secondary">拒绝后选品状态将变为"审批未通过"，拒绝原因选填。</Text>
        </div>
        <Input.TextArea
          rows={3}
          maxLength={500}
          placeholder="请输入拒绝原因（可留空）"
          value={rejectReason}
          onChange={(e) => setRejectReason(e.target.value)}
        />
      </Modal>

      {/* 利润计算逻辑设置弹窗 */}
      <Modal
        title="利润计算逻辑设置"
        open={settingsOpen}
        onCancel={() => setSettingsOpen(false)}
        width={640}
        footer={[
          <Button key="reset" icon={<UndoOutlined />} onClick={handleResetSettings} loading={settingsSaving}>
            恢复默认
          </Button>,
          <Button key="cancel" onClick={() => setSettingsOpen(false)}>取消</Button>,
          <Button key="save" type="primary" onClick={handleSaveSettings} loading={settingsSaving}>
            保存
          </Button>,
        ]}
      >
        {profitSettings && (
          <>
            <Alert
              type="info"
              showIcon
              style={{ marginBottom: 16 }}
              message="实际毛利润 = 价格 - 采购成本（按汇率换算为站点货币）- 头程 - 尾程 - 佣金 - 广告费 - 仓储费 - 税金 - 退货；实际毛利率 = 实际毛利润 ÷ 价格。汇率方向为 1外币兑人民币；默认税金/退货率：美国站税金0%、退货6%，德国/英国站税金20%、退货6%。"
            />
            <Tabs
              activeKey={settingsTab}
              onChange={setSettingsTab}
              items={(['us', 'de', 'uk'] as const).map(key => ({
                key,
                label: `${profitSettings[key].site_name}站`,
              }))}
            />
            {(() => {
              const s = profitSettings[settingsTab as keyof ProfitSettings]
              const fields: { key: keyof ProfitSetting; label: string }[] = [
                { key: 'ad_fee_rate', label: '广告费（价格×）' },
                { key: 'storage_fee_rate', label: '仓储费（价格×）' },
                { key: 'tax_rate', label: '税金（价格×）' },
                { key: 'return_rate', label: '退货（价格×）' },
              ]
              return (
                <div>
                  <Text type="secondary" style={{ display: 'block', marginBottom: 12 }}>
                    {s.site_name}站（{s.currency}）计算参数，单位为百分比：
                  </Text>
                  <Row gutter={[16, 8]}>
                    {fields.map(f => (
                      <Col span={12} key={f.key}>
                        <div style={{ marginBottom: 4 }}>
                          <Text>{f.label}</Text>
                        </div>
                        <InputNumber
                          style={{ width: '100%' }}
                          min={0}
                          max={100}
                          precision={2}
                          formatter={v => v != null ? `${v}%` : ''}
                          parser={v => (v || '').replace('%', '') as unknown as number}
                          value={Math.round((s[f.key] as number) * 10000) / 100}
                          onChange={v => {
                            if (v == null) return
                            setProfitSettings(prev => prev ? {
                              ...prev,
                              [settingsTab]: { ...prev[settingsTab as keyof ProfitSettings], [f.key]: v / 100 },
                            } : prev)
                          }}
                        />
                      </Col>
                    ))}
                  </Row>
                  <div style={{ marginTop: 16, padding: 12, background: 'rgba(0,0,0,0.03)', borderRadius: 6, fontSize: 13 }}>
                    <Text type="secondary">
                      毛利润（{s.currency}）= 价格 - 采购成本（CNY÷汇率）- 头程 - 尾程 - 佣金 - 价格×{(s.ad_fee_rate * 100).toFixed(1)}%（广告费）- 价格×{(s.storage_fee_rate * 100).toFixed(1)}%（仓储费）- 价格×{(s.tax_rate * 100).toFixed(1)}%（税金）{s.return_rate > 0 ? ` - 价格×${(s.return_rate * 100).toFixed(1)}%（退货）` : ''}
                    </Text>
                  </div>
                </div>
              )
            })()}
          </>
        )}
      </Modal>

      {/* FBA利润重抓实时进度弹窗：触发后自动弹出，每2秒轮询，完成自动刷新列表 */}
      <Modal
        title="FBA利润重抓进度"
        open={rescrapeProgressOpen}
        onCancel={() => setRescrapeProgressOpen(false)}
        width={440}
        footer={null}
      >
        {rescrapeProgress ? (
          <div>
            {rescrapeProgress.note && (
              <Alert type="info" showIcon message={rescrapeProgress.note} style={{ marginBottom: 12 }} />
            )}
            <Progress
              percent={rescrapeProgress.total > 0
                ? Math.min(100, Math.round((rescrapeProgress.done / rescrapeProgress.total) * 100))
                : 0}
              status={rescrapeProgress.running ? 'active' : 'success'}
            />
            <Typography.Text type="secondary" style={{ fontSize: 12 }}>
              {rescrapeProgress.running ? '正在抓取' : '已完成'}：已处理 {rescrapeProgress.done}/{rescrapeProgress.total || '?'} · 更新 {rescrapeProgress.updated} · 恢复显示 {rescrapeProgress.restored} · 隐藏 {rescrapeProgress.hidden} · 失败 {rescrapeProgress.failed}
            </Typography.Text>
            <div style={{ marginTop: 6, fontSize: 12 }}>
              <Typography.Text type="secondary">
                范围：{rescrapeProgress.ids_count > 0
                  ? `勾选的 ${rescrapeProgress.ids_count} 条`
                  : rescrapeProgress.full ? '全部选品' : '费用缺失记录（定时补缺）'}
              </Typography.Text>
            </div>
            <div style={{ marginTop: 8, fontSize: 12 }}>
              <Typography.Text type="secondary">完成时列表自动刷新；详细日志见后端 backend/logs/backend.log</Typography.Text>
            </div>
          </div>
        ) : (
          <div style={{ padding: '8px 0' }}>
            <Typography.Text type="secondary">正在启动后台任务…</Typography.Text>
          </div>
        )}
      </Modal>

      <Drawer
        title="选品详情"
        open={detailOpen}
        onClose={() => setDetailOpen(false)}
        width={980}
      >
        {detailItem && (
          <div>
            <Title level={4} style={{ marginBottom: 8 }}>{detailItem.product_title}</Title>
            {detailItem.image_url && (
              <div style={{ textAlign: 'center', marginBottom: 16 }}>
                <Image
                  src={detailItem.image_url}
                  alt={detailItem.product_title}
                  style={{ maxWidth: '100%', maxHeight: 300, borderRadius: 8, objectFit: 'contain' }}
                  preview
                />
              </div>
            )}

            <Descriptions bordered column={3} size="small" style={{ marginBottom: 24 }} labelStyle={{ width: 110 }}>
              <Descriptions.Item label="ASIN">
                <span style={{ fontFamily: 'monospace', fontSize: 13, whiteSpace: 'nowrap' }}>{detailItem.asin || '-'}</span>
              </Descriptions.Item>
              <Descriptions.Item label="类型">
                {detailItem.product_type ? <Tag>{detailItem.product_type}</Tag> : '-'}
              </Descriptions.Item>
              <Descriptions.Item label="站点">
                {detailItem.site || '-'}
              </Descriptions.Item>
              <Descriptions.Item label="价格">
                {detailItem.price != null ? `${getCurrencySymbol(detailItem.site)}${detailItem.price.toFixed(2)}` : '-'}
              </Descriptions.Item>
              <Descriptions.Item label="佣金">
                {detailItem.commission != null ? `${getCurrencySymbol(detailItem.site)}${detailItem.commission.toFixed(2)}` : '-'}
              </Descriptions.Item>
              <Descriptions.Item label="头程">
                {detailItem.first_leg_cost != null ? `${getCurrencySymbol(detailItem.site)}${detailItem.first_leg_cost.toFixed(3)}` : '-'}
              </Descriptions.Item>
              <Descriptions.Item label="尾程">
                {detailItem.last_mile_cost != null ? `${getCurrencySymbol(detailItem.site)}${detailItem.last_mile_cost.toFixed(2)}` : '-'}
              </Descriptions.Item>
              <Descriptions.Item label="重量(kg)">{detailItem.weight_kg ?? '-'}</Descriptions.Item>
              <Descriptions.Item label="抓取时汇率">
                {detailItem.scrape_rate != null ? detailItem.scrape_rate : '-'}
              </Descriptions.Item>
              <Descriptions.Item label="实时汇率">
                {detailItem.realtime_rate != null ? detailItem.realtime_rate : '-'}
              </Descriptions.Item>
              <Descriptions.Item label="进货价（需低于）">
                {detailItem.cost_at_15_profit != null ? `¥${detailItem.cost_at_15_profit.toFixed(2)}` : '-'}
              </Descriptions.Item>
              <Descriptions.Item label="15%毛利">
                {(() => {
                  const rate = useRealtimeRate ? detailItem.realtime_rate : detailItem.scrape_rate
                  if (detailItem.price != null && rate) return `¥${(detailItem.price * 0.15 * rate).toFixed(2)}`
                  return '-'
                })()}
              </Descriptions.Item>
              <Descriptions.Item label="1688链接" span={3}>
                {detailItem.ali_1688_url ? (
                  <a href={detailItem.ali_1688_url} target="_blank" rel="noopener noreferrer" style={{ wordBreak: 'break-all', fontSize: 12 }}>
                    {detailItem.ali_1688_url}
                  </a>
                ) : '-'}
              </Descriptions.Item>
              <Descriptions.Item label="采购价格">
                {detailItem.purchase_price != null ? `¥${detailItem.purchase_price.toFixed(2)}` : '-'}
              </Descriptions.Item>
              <Descriptions.Item label="数量">{detailItem.purchase_quantity ?? '-'}</Descriptions.Item>
              <Descriptions.Item label="申请人">{detailItem.applicant_name || '-'}</Descriptions.Item>
              <Descriptions.Item label="申请店铺分组" labelStyle={{ whiteSpace: 'nowrap' }}>
                {(() => {
                  // 逐组数量明细（表格填写）：标签显示「分组 × 数量」
                  const qtyMap: Record<number, number> = {}
                  ;(detailItem.store_group_quantities || []).forEach(q => {
                    if (q?.store_group_id) qtyMap[q.store_group_id] = q.quantity
                  })
                  const ids = detailItem.store_group_ids?.length
                    ? detailItem.store_group_ids
                    : (detailItem.store_group_id ? [detailItem.store_group_id] : [])
                  if (ids.length > 0) {
                    return ids.map((gid, i) => {
                      const name = storeGroupOptions.find(o => o.value === gid)?.label
                        || detailItem.store_group_names?.[i]
                        || String(gid)
                      const qty = qtyMap[gid]
                      return <Tag key={gid} color="blue">{qty != null ? `${name} × ${qty}` : name}</Tag>
                    })
                  }
                  const names = detailItem.store_group_names?.length
                    ? detailItem.store_group_names
                    : (detailItem.store_group_name ? [detailItem.store_group_name] : [])
                  if (names.length === 0) return '-'
                  return names.map((n, i) => <Tag key={i} color="blue">{n}</Tag>)
                })()}
              </Descriptions.Item>
              <Descriptions.Item label="实际毛利润">
                {(() => {
                  const r = calcActualProfit(detailItem, profitSettings, useRealtimeRate)
                  if (!r) return '-'
                  return (
                    <span style={{ color: r.profit >= 0 ? '#52c41a' : '#ff4d4f', fontWeight: 'bold' }}>
                      {getCurrencySymbol(detailItem.site)}{r.profit.toFixed(2)}
                    </span>
                  )
                })()}
              </Descriptions.Item>
              <Descriptions.Item label="实际毛利率">
                {(() => {
                  const r = calcActualProfit(detailItem, profitSettings, useRealtimeRate)
                  if (!r) return '-'
                  return (
                    <span style={{ color: r.margin >= 0 ? '#52c41a' : '#ff4d4f', fontWeight: 'bold' }}>
                      {r.margin.toFixed(1)}%
                    </span>
                  )
                })()}
              </Descriptions.Item>
              <Descriptions.Item label="状态">
                {detailItem.status === 'pending'
                  ? <Tag color="processing">待审批</Tag>
                  : detailItem.status === 'approved'
                    ? <Tag color="success">已审批</Tag>
                    : detailItem.status === 'rejected'
                      ? <Tag color="error">审批未通过</Tag>
                      : <Tag>未申请</Tag>}
              </Descriptions.Item>
              <Descriptions.Item label="拒绝原因" span={2}>
                {detailItem.status === 'rejected'
                  ? (detailItem.reject_reason
                    ? <Text type="danger">{detailItem.reject_reason}</Text>
                    : <Text type="secondary">未填写</Text>)
                  : '-'}
              </Descriptions.Item>
              <Descriptions.Item label="评分">
                {detailItem.rating != null ? (
                  <span><StarFilled style={{ color: '#faad14' }} /> {detailItem.rating}</span>
                ) : '-'}
              </Descriptions.Item>
              <Descriptions.Item label="评论数">{detailItem.review_count ?? '-'}</Descriptions.Item>
              <Descriptions.Item label="月销量">{detailItem.monthly_sales ?? '-'}</Descriptions.Item>
              <Descriptions.Item label="类目" span={3}>
                {detailItem.category && detailItem.category.length > 0 ? detailItem.category.join(' > ') : '-'}
              </Descriptions.Item>
              <Descriptions.Item label="关键词" span={3}>
                <Text type="secondary" style={{ fontSize: 12 }}>{detailItem.keywords || '-'}</Text>
              </Descriptions.Item>
              <Descriptions.Item label="URL" span={3}>
                {detailItem.url ? (
                  <a href={detailItem.url} target="_blank" rel="noopener noreferrer" style={{ wordBreak: 'break-all', fontSize: 12 }}>
                    {detailItem.url}
                  </a>
                ) : '-'}
              </Descriptions.Item>
            </Descriptions>

            {/* 流量趋势折线图 - 独立区块 */}
            {(() => {
              const val = detailItem.traffic_trend
              if (!val) return null
              const parsed = parseTrendData(val)
              if (!parsed || typeof parsed !== 'object') return null

              // 多关键词嵌套格式 {关键词: {月份: 流量}}：每个关键词一张折线图；老格式为单关键词
              const toEntries = (obj: Record<string, unknown>) =>
                Object.entries(obj)
                  .sort((a, b) => a[0].localeCompare(b[0]))
                  .map(([k, v]) => [k, typeof v === 'number' ? v : null] as [string, number | null])
              const isNested = Object.values(parsed).some(v => v && typeof v === 'object')
              const seriesList: { name: string; entries: [string, number | null][] }[] = isNested
                ? Object.entries(parsed)
                    .filter(([, v]) => v && typeof v === 'object')
                    .map(([name, sub]) => ({ name, entries: toEntries(sub as Record<string, unknown>) }))
                : [{ name: '', entries: toEntries(parsed) }]

              const activeSeries = seriesList.find(s => s.name === trendKeyword) || seriesList[0]
              if (!activeSeries) return null

              const entries = activeSeries.entries

              const validValues = entries.map(([, v]) => v).filter((v): v is number => v != null)
              if (validValues.length === 0) return null

              const maxVal = Math.max(...validValues)
              const minVal = Math.min(...validValues)
              const range = maxVal - minVal || 1

              // 宽度自适应：SVG 宽度 = 容器实测宽度，坐标间隔 = 可用宽度 / 点数（带下限），不产生横向滚动
              const padY = 16
              const leftW = 60 // Y轴区域宽度
              const rightPad = 40 // 右侧留白（容纳末点数值气泡）
              const bottomH = 28 // X轴区域高度
              const chartH = 200
              const chartInnerH = chartH - padY - bottomH
              const totalW = Math.max(320, chartW || 600)
              const usableW = totalW - leftW - rightPad
              const pointGap = entries.length > 1 ? Math.max(4, usableW / (entries.length - 1)) : usableW / 2
              const labelEvery = Math.max(1, Math.ceil(56 / pointGap))

              let pathD = ''
              let areaD = ''
              const points: { x: number; y: number; month: string; value: number | null }[] = []

              entries.forEach(([month, value], i) => {
                const x = leftW + i * pointGap
                if (value == null) {
                  points.push({ x, y: chartH / 2, month, value: null })
                  return
                }
                const y = padY + chartInnerH - ((value - minVal) / range) * chartInnerH
                points.push({ x, y, month, value })

                if (!pathD) {
                  pathD = `M ${x} ${y}`
                  areaD = `M ${x} ${chartH - bottomH} L ${x} ${y}`
                } else {
                  const prev = entries[i - 1]
                  const prevVal = prev ? prev[1] : null
                  if (prevVal == null || typeof prevVal !== 'number') {
                    pathD += ` M ${x} ${y}`
                    areaD += ` L ${x} ${chartH - bottomH} M ${x} ${y}`
                  } else {
                    pathD += ` L ${x} ${y}`
                    areaD += ` L ${x} ${y}`
                  }
                }
              })
              areaD += ` L ${leftW + (entries.length - 1) * pointGap} ${chartH - bottomH} Z`

              // Y轴刻度（4档）
              const yTicks = [0, 1, 2, 3, 4].map(i => ({
                val: minVal + (range / 4) * i,
                y: padY + chartInnerH - (chartInnerH / 4) * i,
              }))

              // 网格线
              const gridLines = yTicks.slice(0, -1).map(t => t.y)

              const dense = pointGap < 14
              const dotR = dense ? 2 : 4
              const lastR = dense ? 3 : 6
              const heatR = dense ? 7 : 18
              const containerId = 'detail-chart-container-0'
              const gradId = 'detailAreaGrad-0'
              const displayName = activeSeries.name ? `流量趋势 · ${activeSeries.name}` : '流量趋势'

              const formatNum = (n: number) => n >= 10000 ? `${(n / 10000).toFixed(1)}w` : String(Math.round(n))

              return (
                <Card size="small"
                  title={<span><RiseOutlined style={{ marginRight: 6 }} />{displayName || '流量趋势'}</span>}
                  extra={isNested && (
                    <Select size="small" style={{ minWidth: 150 }} showSearch
                      value={activeSeries.name}
                      onChange={(v: string) => setTrendKeyword(v)}
                      options={seriesList.map(s => ({ value: s.name, label: s.name }))} />
                  )}
                  style={{ marginBottom: 16, overflow: 'hidden' }}>
                  <div ref={measureChartW} id={containerId} style={{ position: 'relative', overflow: 'visible' }}>
                    <svg width={totalW} height={chartH} style={{ verticalAlign: 'middle', overflow: 'visible', display: 'block', maxWidth: '100%' }}>
                      <defs>
                        <linearGradient id={gradId} x1="0" y1="0" x2="0" y2="1">
                          <stop offset="0%" stopColor="#1677ff" stopOpacity="0.15" />
                          <stop offset="100%" stopColor="#1677ff" stopOpacity="0.01" />
                        </linearGradient>
                      </defs>

                      {/* 网格线 */}
                      {gridLines.map((gy, i) => (
                        <line key={`g${i}`} x1={leftW} y1={gy} x2={totalW - 10} y2={gy}
                          stroke="#f0f0f0" strokeWidth={1} strokeDasharray="3 3" />
                      ))}

                      {/* X轴基线 */}
                      <line x1={leftW} y1={chartH - bottomH} x2={totalW - 10} y2={chartH - bottomH}
                        stroke="#e8e8e8" strokeWidth={1} />

                      {/* Y轴 */}
                      <line x1={leftW} y1={padY} x2={leftW} y2={chartH - bottomH}
                        stroke="#e8e8e8" strokeWidth={1} />

                      {/* Y轴刻度文字 */}
                      {yTicks.map((t, i) => (
                        <text key={`yt${i}`} x={leftW - 6} y={t.y + 4} textAnchor="end"
                          fill="#999" fontSize={10}>{formatNum(t.val)}</text>
                      ))}

                      {/* X轴时间标签（间隔自适应，避免拥挤） */}
                      {points.map(({ x, month }, i) => (
                        (i % labelEvery === 0) ? (
                          <text key={`xt${i}`} x={x} y={chartH - bottomH + 14}
                            textAnchor="middle" fill="#999" fontSize={10}>
                            {month}
                          </text>
                        ) : null
                      ))}

                      {/* 面积填充 */}
                      <path d={areaD} fill={`url(#${gradId})`} />

                      {/* 折线 */}
                      <path d={pathD} fill="none" stroke="#1677ff" strokeWidth={2.5}
                        strokeLinecap="round" strokeLinejoin="round" />

                      {/* 数据点 + hover热区 */}
                      {points.map(({ x, y, month, value }, i) => {
                        if (value == null) {
                          return <line key={month} x1={x - 3} y1={chartH / 2} x2={x + 3} y2={chartH / 2}
                            stroke="#d9d9d9" strokeWidth={2} strokeDasharray="3 3" />
                        }
                        const isLast = i === points.length - 1
                        return (
                          <g key={month}>
                            <circle cx={x} cy={y} r={isLast ? lastR : dotR} fill="#fff" stroke="#1677ff"
                              strokeWidth={isLast ? 2.5 : 1.5} />
                            {isLast && !dense && (
                              <>
                                <rect x={x - 24} y={y - 26} width={48} height={20} rx={4}
                                  fill="#1677ff" opacity={0.92} />
                                <text x={x} y={y - 12} textAnchor="middle" fill="#fff"
                                  fontSize={10} fontWeight={600}>{formatNum(value)}</text>
                              </>
                            )}
                            <circle cx={x} cy={y} r={heatR} fill="transparent" style={{ cursor: 'pointer' }}
                              onMouseEnter={() => {
                                const container = document.getElementById(containerId)
                                setChartHover({ x, y, month, value, rect: container?.getBoundingClientRect() || null })
                              }}
                              onMouseLeave={() => setChartHover(null)}
                            />
                          </g>
                        )
                      })}
                    </svg>

                    {/* fixed定位tooltip - 完全脱离文档流，不被任何容器裁剪 */}
                    {chartHover && chartHover.rect && (
                      <div style={{
                        position: 'fixed',
                        left: chartHover.rect.left + chartHover.x,
                        top: chartHover.rect.top + chartHover.y - 56,
                        transform: 'translateX(-50%)',
                        zIndex: 10000,
                        pointerEvents: 'none',
                      }}>
                        <div style={{
                          background: '#fff',
                          border: '1px solid #e8e8e8',
                          borderRadius: 8,
                          padding: '8px 14px',
                          boxShadow: '0 4px 16px rgba(0,0,0,0.15)',
                          textAlign: 'center',
                          whiteSpace: 'nowrap',
                        }}>
                          <div style={{ color: '#666', fontSize: 12, fontWeight: 500 }}>{chartHover.month}</div>
                          <div style={{ color: '#1677ff', fontSize: 14, fontWeight: 700, marginTop: 2 }}>
                            {chartHover.value.toLocaleString()}
                          </div>
                        </div>
                      </div>
                    )}
                  </div>
                </Card>
              )
            })()}

            {/* 得分详情：独立于AI分析，有评分数据就显示 */}
            {(detailItem.composite_score != null || detailItem.traffic_score != null || detailItem.sales_score != null || detailItem.rating_score != null) && (
              <>
                <Title level={5}>
                  <BarChartOutlined style={{ marginRight: 8 }} />
                  得分详情
                </Title>
                <Row gutter={[16, 16]} style={{ marginBottom: 24 }}>
                  <Col span={8}>
                    <Card size="small">
                      <Statistic
                        title={<>
                          综合评分
                          <Tooltip title={
                            <div style={{ maxWidth: 260 }}>
                              <div><strong>计算公式</strong></div>
                              <div style={{ marginTop: 4 }}>惩罚因子 × 流量评分 × 0.6 + 销量评分 × 5 × 0.4</div>
                              <div style={{ marginTop: 8 }}><strong>满分：100</strong></div>
                              <div>流量权重60%，销量权重40%</div>
                            </div>
                          }><QuestionCircleOutlined style={{ marginLeft: 4, color: '#999', fontSize: 12 }} /></Tooltip>
                        </>}
                        value={detailItem.composite_score ?? 0}
                        precision={1}
                        valueStyle={{ color: getScoreColor(detailItem.composite_score) }}
                        suffix="/100"
                      />
                    </Card>
                  </Col>
                  <Col span={8}>
                    <Card size="small">
                      <Statistic
                        title={<>
                          流量评分
                          <Tooltip title={
                            <div style={{ maxWidth: 280 }}>
                              <div><strong>基于流量趋势数据公式计算，满分100</strong></div>
                              <div style={{ marginTop: 6 }}>
                                <div>• 趋势方向强度（25分）：近3月/前3月均值比</div>
                                <div>• 趋势一致性（10分）：近6月上涨月数占比</div>
                                <div>• 相对增长倍数（20分）：最新值/历史最低</div>
                                <div>• 月均增长率（10分）：4个月复合增长率</div>
                                <div>• 趋势连续性（15分）：连续上涨月数阶梯</div>
                                <div>• 波动惩罚（10分）：CV越小分数越高</div>
                              </div>
                            </div>
                          }><QuestionCircleOutlined style={{ marginLeft: 4, color: '#999', fontSize: 12 }} /></Tooltip>
                        </>}
                        value={detailItem.traffic_score ?? 0}
                        precision={1}
                        valueStyle={{ color: getScoreColor(detailItem.traffic_score) }}
                        suffix="/100"
                      />
                    </Card>
                  </Col>
                  <Col span={8}>
                    <Card size="small">
                      <Statistic
                        title={<>
                          销量评分
                          <Tooltip title={
                            <div style={{ maxWidth: 240 }}>
                              <div><strong>根据月销量查表得分，满分20</strong></div>
                              <div style={{ marginTop: 6 }}>
                                <div>0件 → 0分 | 1-5件 → 3分 | 6-10件 → 6分</div>
                                <div>11-15件 → 9分 | 16-20件 → 12分</div>
                                <div>21-25件 → 15分 | 26-30件 → 18分 | &gt;30件 → 20分</div>
                              </div>
                            </div>
                          }><QuestionCircleOutlined style={{ marginLeft: 4, color: '#999', fontSize: 12 }} /></Tooltip>
                        </>}
                        value={detailItem.sales_score ?? 0}
                        precision={1}
                        valueStyle={{ color: getScoreColor(detailItem.sales_score, 20) }}
                        suffix="/20"
                      />
                    </Card>
                  </Col>
                  <Col span={8}>
                    <Card size="small">
                      <Statistic
                        title={<>
                          星级评分
                          <Tooltip title={
                            <div style={{ maxWidth: 260 }}>
                              <div><strong>根据产品星级评分查表，满分20</strong></div>
                              <div style={{ marginTop: 6 }}>
                                <div>4.8+→18 | 4.5+→16 | 4.2+→13 | 4.0+→10 | 更低→5</div>
                                <div>评论≤3条时打9折</div>
                                <div>无评分时默认20分</div>
                              </div>
                            </div>
                          }><QuestionCircleOutlined style={{ marginLeft: 4, color: '#999', fontSize: 12 }} /></Tooltip>
                        </>}
                        value={detailItem.rating_score ?? 0}
                        precision={1}
                        valueStyle={{ color: getScoreColor(detailItem.rating_score, 20) }}
                        suffix="/20"
                      />
                    </Card>
                  </Col>
                  <Col span={8}>
                    <Card size="small">
                      <Statistic
                        title={<>
                          惩罚因子
                          <Tooltip title={
                            <div style={{ maxWidth: 240 }}>
                              <div><strong>根据星级评分阶梯取值，范围0.50~1.00</strong></div>
                              <div style={{ marginTop: 6 }}>
                                <div>星级≥16 → 1.00（无惩罚）</div>
                                <div>星级≥13 → 0.95（轻微）</div>
                                <div>星级≥10 → 0.85（中等）</div>
                                <div>星级≥5 → 0.70（较重）</div>
                                <div>星级&lt;5 → 0.50（严重）</div>
                              </div>
                              <div style={{ marginTop: 6 }}>乘以综合评分中的流量部分</div>
                            </div>
                          }><QuestionCircleOutlined style={{ marginLeft: 4, color: '#999', fontSize: 12 }} /></Tooltip>
                        </>}
                        value={detailItem.penalty_factor ?? 0}
                        precision={2}
                        valueStyle={{ color: detailItem.penalty_factor && detailItem.penalty_factor > 1 ? '#ff4d4f' : '#52c41a' }}
                      />
                    </Card>
                  </Col>
                </Row>
              </>
            )}

            {/* AI分析结果：季节性判断 + 侵权分析 */}
            {detailItem.seasonality || detailItem.infringement_analysis ? (
              <>
                <Card size="small" title={<span><AlertOutlined /> 季节性判断</span>} style={{ marginBottom: 12 }}>
                  {(() => {
                    try {
                      const seasData = typeof detailItem.seasonality === 'string'
                        ? JSON.parse(detailItem.seasonality)
                        : detailItem.seasonality
                      if (seasData && typeof seasData === 'object') {
                        return (
                          <div>
                            <div style={{ marginBottom: 8, display: 'flex', gap: 16 }}>
                              <Tag color={seasData['是否季节性'] === '是' ? 'blue' : 'default'}>
                                {seasData['是否季节性'] || '-'}
                              </Tag>
                              <span>强度：<strong>{seasData['季节性强度'] || '-'}</strong></span>
                            </div>
                            {seasData['高峰期']?.length > 0 && (
                              <div style={{ marginBottom: 8 }}>
                                高峰期：
                                {seasData['高峰期'].map((m: string, i: number) => (
                                  <Tag key={i} color="processing" style={{ marginLeft: 4 }}>{m}</Tag>
                                ))}
                              </div>
                            )}
                            {seasData['分析理由'] && (
                              <Text type="secondary" style={{ fontSize: 13 }}>{seasData['分析理由']}</Text>
                            )}
                          </div>
                        )
                      }
                    } catch {}
                    return <Text>{detailItem.seasonality || '-'}</Text>
                  })()}
                </Card>

                <Card size="small" title={<span><AlertOutlined /> 侵权分析</span>} style={{ marginBottom: 0 }}>
                  {(() => {
                    try {
                      const infrData = typeof detailItem.infringement_analysis === 'string'
                        ? JSON.parse(detailItem.infringement_analysis)
                        : detailItem.infringement_analysis
                      if (infrData && typeof infrData === 'object') {
                        return (
                          <div>
                            <div style={{ marginBottom: 12, display: 'flex', gap: 16, alignItems: 'center' }}>
                              <Tag color={infrData['总体风险等级'] === '低' ? 'green' : infrData['总体风险等级'] === '高' ? 'red' : 'orange'}>
                                风险等级：{infrData['总体风险等级']}
                              </Tag>
                              <span>评分：<strong>{infrData['总体风险评分']}</strong>/100</span>
                            </div>
                            {infrData['侵权类型分析'] && Object.entries(infrData['侵权类型分析']).map(([type, info]: [string, any]) => {
                              const riskColor = (info?.风险评分 || 0) >= 70 ? 'red' : (info?.风险评分 || 0) >= 40 ? 'orange' : 'green'
                              return (
                                <div key={type} style={{
                                  marginBottom: 8, padding: '8px 12px',
                                  background: '#fafafa', borderRadius: 6, borderLeft: `3px solid ${riskColor === 'red' ? '#ff4d4f' : riskColor === 'orange' ? '#faad14' : '#52c41a'}`
                                }}>
                                  <div style={{ fontWeight: 500, marginBottom: 4 }}>
                                    {type}
                                    <Tag color={riskColor} style={{ marginLeft: 8 }}>{info?.是否可能侵权}</Tag>
                                    <span style={{ marginLeft: 8, fontSize: 13 }}>评分: {info?.风险评分}</span>
                                  </div>
                                  {info?.证据?.length > 0 && (
                                    <ul style={{ margin: 0, paddingLeft: 18, fontSize: 13, color: '#666' }}>
                                      {info.证据.map((e: string, i: number) => <li key={i}>{e}</li>)}
                                    </ul>
                                  )}
                                </div>
                              )
                            })}
                            {infrData['最终结论总结'] && (
                              <div style={{ marginTop: 12, padding: '8px 12px', background: '#fff7e6', borderRadius: 6, border: '1px solid #ffd591' }}>
                                <strong>结论：</strong>{infrData['最终结论总结']}
                              </div>
                            )}
                          </div>
                        )
                      }
                    } catch {}
                    return <Text>{detailItem.infringement_analysis || '-'}</Text>
                  })()}
                </Card>
              </>
            ) : (
              <Card style={{ textAlign: 'center', padding: 48 }}>
                <RobotOutlined style={{ fontSize: 48, color: '#d9d9d9', marginBottom: 16 }} />
                <br />
                <Text type="secondary">暂未进行AI分析</Text>
                <br />
                <Button
                  type="primary"
                  icon={<RobotOutlined />}
                  onClick={() => handleDetailAnalyze()}
                  style={{ marginTop: 16 }}
                  loading={analyzingIds.has(detailItem.id)}
                >
                  开始AI分析
                </Button>
              </Card>
            )}

            <div style={{ marginTop: 16, color: '#999', fontSize: 12 }}>
              创建时间：{detailItem.created_at}
            </div>
          </div>
        )}
      </Drawer>

      {/* AI分析确认弹窗 */}
      <Modal
        title={analyzeModal.mode === 'batch' ? '批量AI分析' : 'AI分析确认'}
        open={analyzeModal.open}
        onCancel={() => setAnalyzeModal(prev => ({ ...prev, open: false }))}
        footer={null}
        width={520}
        destroyOnHidden
        zIndex={2000}
      >
        {analyzeModal.mode === 'single' && analyzeModal.targetItem && (
          <div>
            {(analyzeModal.targetItem.seasonality || analyzeModal.targetItem.infringement_analysis) ? (
              <Alert
                message="该产品已存在AI分析数据（侵权分析 + 季节性分析），重新分析将覆盖原有结果"
                type="warning"
                showIcon
                style={{ marginBottom: 16 }}
              />
            ) : (
              <Alert
                message="AI分析将执行侵权分析和季节性分析，整个过程需要一段时间，请耐心等待"
                type="info"
                showIcon
                style={{ marginBottom: 16 }}
              />
            )}

            <div style={{ textAlign: 'right', marginTop: 8 }}>
              <Space>
                <Button onClick={() => setAnalyzeModal(prev => ({ ...prev, open: false }))}>取消</Button>
                <Button type="primary" icon={<RobotOutlined />} loading={analyzingIds.has(analyzeModal.targetId!)} onClick={doSingleAnalyze}>
                  确认分析
                </Button>
              </Space>
            </div>
          </div>
        )}

        {analyzeModal.mode === 'batch' && (
          <div>
            <div style={{ marginBottom: 12 }}>
              <Text>已选择 <Text strong>{analyzeModal.targetIds?.length}</Text> 条产品进行AI分析</Text>
            </div>

            <Alert
              message="AI分析需要逐条执行，整个过程可能需要较长时间，请耐心等待"
              type="info"
              showIcon
              style={{ marginBottom: 16 }}
            />

            {/* 统计已分析/未分析数量 */}
            {analyzeModal.targetItems && (() => {
              const analyzed = analyzeModal.targetItems!.filter(i => i.seasonality || i.infringement_analysis).length
              const unanalyzed = (analyzeModal.targetItems?.length || 0) - analyzed
              return (
                <div style={{ display: 'flex', gap: 24, marginBottom: 16 }}>
                  <Tag color="green">已分析：{analyzed}</Tag>
                  <Tag color="blue">未分析：{unanalyzed}</Tag>
                </div>
              )
            })()}

            {(analyzeModal.targetItems?.some(i => i.seasonality || i.infringement_analysis)) && (
              <Alert
                message={`其中 ${analyzeModal.targetItems?.filter(i => i.seasonality || i.infringement_analysis).length} 条已有AI分析数据`}
                description="可选择「跳过已分析的」仅对未分析的产品执行"
                type="info"
                showIcon
                style={{ marginBottom: 16 }}
              />
            )}

            <div style={{ textAlign: 'right', marginTop: 20 }}>
              <Space>
                <Button onClick={() => setAnalyzeModal(prev => ({ ...prev, open: false }))}>取消</Button>
                {analyzeModal.targetItems?.some(i => i.seasonality || i.infringement_analysis) && (
                  <Button icon={<RobotOutlined />} loading={analyzingIds.size > 0} onClick={() => doBatchAnalyze(true)}>
                    跳过已分析的
                  </Button>
                )}
                <Button type="primary" icon={<RobotOutlined />} loading={analyzingIds.size > 0} onClick={() => doBatchAnalyze(false)}>
                  全部重新分析
                </Button>
              </Space>
            </div>
          </div>
        )}
      </Modal>
      </div>
    </>
  )
}

export default ProductSelection