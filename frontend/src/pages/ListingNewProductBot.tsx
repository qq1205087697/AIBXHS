import { useEffect, useRef, useState } from 'react'
import { useNavigate } from 'react-router-dom'
import {
  Alert,
  Button,
  Card,
  Divider,
  Empty,
  Form,
  Image,
  Input,
  Modal,
  Pagination,
  Popconfirm,
  Space,
  Spin,
  Table,
  Tag,
  Tooltip,
  Typography,
  Upload,
  message,
} from 'antd'
import type { ColumnsType } from 'antd/es/table'
import {
  ArrowLeftOutlined,
  CloudUploadOutlined,
  CopyOutlined,
  DeleteOutlined,
  EditOutlined,
  FileAddOutlined,
  FileTextOutlined,
  LoadingOutlined,
  PictureOutlined,
  ProfileOutlined,
  ReloadOutlined,
  SearchOutlined,
  ShoppingOutlined,
  ThunderboltOutlined,
  TranslationOutlined,
} from '@ant-design/icons'
import {
  listingGenerationApi,
  uploadApi,
  type ListingGenerationRecord,
} from '../api'
import { useAuth } from '../contexts/AuthContext'
import { useTheme } from '../contexts/ThemeContext'

const { Text, Paragraph } = Typography
const { TextArea } = Input

const MARKET_LABEL_MAP: Record<string, string> = {
  US: '美国',
  UK: '英国',
  EU: '欧洲',
}

// 生成模式标签：1=参考竞品写Listing 2=创建新品Listing
const MODE_LABEL_MAP: Record<number, { label: string; color: string }> = {
  1: { label: '参考竞品', color: 'cyan' },
  2: { label: '新品创作', color: 'purple' },
}

// 竞品ASIN格式：B0开头、共10位
const ASIN_PATTERN = /^B0[A-Z0-9]{8}$/

// 竞品ASIN文本归一化：常见分隔符拆分→大写→去重→剔除不符合格式项→换行显示
const normalizeAsinText = (text: string) =>
  (text || '')
    .split(/[\n、,，;；\s]+/)
    .map((s) => s.trim().toUpperCase())
    .filter((s, i, arr) => s && arr.indexOf(s) === i)
    .filter((s) => ASIN_PATTERN.test(s))
    .join('\n')

// 队列条目：记录 + 客户端生成状态
type QueueItem = ListingGenerationRecord & { status: 'generating' | 'done' | 'failed' }

const toQueueItem = (r: ListingGenerationRecord): QueueItem => ({
  ...r,
  status: r.status === 'generating' ? 'generating' : r.status === 'failed' ? 'failed' : 'done',
})

// 详情弹窗数据
interface DetailData {
  record: ListingGenerationRecord
  bullet_list: string[]
  forbidden_hits: string[]
  translation: string
  fresh: boolean
}

// 输入方式：image=上传图片为主 / text=手动输入（上传区禁用）/ info=产品选择（标题+关键词等信息生成，不落库）
type InputMode = 'image' | 'text' | 'info'

// 产品选择弹窗条目（开发机器人产品库 ad_product_info，仅含英文标题与关键词不为空的记录）
interface ProductOption {
  id: number
  record_id: string
  product_name_zh: string
  title_en: string
  keywords_en: string
  category: string
  seasonality: string
  competitors: string
}

const PROD_PAGE_SIZE = 10

// 生成队列每页条数（服务端分页）
const QUEUE_PAGE_SIZE = 10

/**
 * 创建新品Listing：通过产品图片与提示词生成可直接上架的Listing
 * 布局与「参考竞品写Listing」一致：左侧输入区 + 右侧生成队列（按模式mode=2筛选）
 */
export default function ListingNewProductBot() {
  const { hasPermission, user } = useAuth()
  const { currentTheme } = useTheme()
  const navigate = useNavigate()
  const [form] = Form.useForm()
  const [loading, setLoading] = useState(false)
  const [inputMode, setInputMode] = useState<InputMode>('image')
  const [images, setImages] = useState<string[]>([])
  const [uploading, setUploading] = useState(false)
  const [optimizing, setOptimizing] = useState(false)
  const [queueList, setQueueList] = useState<QueueItem[]>([])
  const [queueLoading, setQueueLoading] = useState(false)
  const [detail, setDetail] = useState<DetailData | null>(null)
  const [detailOpen, setDetailOpen] = useState(false)
  const [showTranslation, setShowTranslation] = useState(false)
  const [translating, setTranslating] = useState(false)
  // 产品选择弹窗（开发机器人产品库）
  const [prodModalOpen, setProdModalOpen] = useState(false)
  const [prodKeyword, setProdKeyword] = useState('')
  const [prodList, setProdList] = useState<ProductOption[]>([])
  const [prodTotal, setProdTotal] = useState(0)
  const [prodPage, setProdPage] = useState(1)
  const [prodLoading, setProdLoading] = useState(false)
  // 已导入产品的中文名（按钮上回显）
  const [selectedProduct, setSelectedProduct] = useState('')
  // 生成队列分页（服务端分页）
  const [queuePage, setQueuePage] = useState(1)
  const [queueTotal, setQueueTotal] = useState(0)

  const canGenerate = hasPermission('robot:listing:generate')
  const canDelete = hasPermission('robot:listing:delete')
  // 提示词内容监听：为空时「优化提示词」按钮禁用
  const promptValue = Form.useWatch('prompt', form)

  useEffect(() => {
    loadQueue()
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])

  // ====== 生成队列（数据库全部记录，服务端分页；本地占位条目置顶） ======
  const loadQueue = async (page = queuePage) => {
    setQueueLoading(true)
    try {
      // 显示数据库全部记录（含参考竞品/新品创作各模式），带模式标签区分
      const resp = await listingGenerationApi.getList({ page, page_size: QUEUE_PAGE_SIZE })
      if (resp.data.success) {
        const serverItems = resp.data.data.map(toQueueItem)
        setQueueTotal(resp.data.total || serverItems.length)
        setQueuePage(page)
        // 保留本地"生成中"占位条目，服务端已有同站点生成中记录时丢弃本地占位，避免重复
        const localPending = queueList.filter(
          (it) =>
            it.status === 'generating' &&
            it.id < 0 &&
            !serverItems.some((s) => s.status === 'generating' && s.marketplace === it.marketplace),
        )
        setQueueList([...localPending, ...serverItems])
      }
    } catch {
      // 静默失败
    } finally {
      setQueueLoading(false)
    }
  }

  // ====== 异步生成轮询：存在"生成中"条目时每3秒刷新，全部完成后停止 ======
  const pollTimerRef = useRef<ReturnType<typeof setInterval> | null>(null)
  useEffect(() => {
    const hasGenerating = queueList.some((it) => it.status === 'generating')
    if (hasGenerating && !pollTimerRef.current) {
      pollTimerRef.current = setInterval(() => loadQueue(), 3000)
    } else if (!hasGenerating && pollTimerRef.current) {
      clearInterval(pollTimerRef.current)
      pollTimerRef.current = null
    }
    return () => {
      if (pollTimerRef.current) {
        clearInterval(pollTimerRef.current)
        pollTimerRef.current = null
      }
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [queueList])

  // ====== 图片上传（TOS存储，返回公网URL） ======
  const customUpload = async (options: any) => {
    const { file, onSuccess, onError } = options
    setUploading(true)
    try {
      const resp = await uploadApi.uploadImage(file as File, '', 'listing-new-product')
      if (resp.data.success) {
        setImages((prev) => [...prev, resp.data.data.url])
        onSuccess?.(resp.data)
      } else {
        onError?.(new Error(resp.data.message || '上传失败'))
        message.error(resp.data.message || '图片上传失败')
      }
    } catch (e: any) {
      onError?.(e)
      message.error(e?.response?.data?.detail || e?.message || '图片上传失败')
    } finally {
      setUploading(false)
    }
  }

  const beforeUpload = (file: File) => {
    const isImage = /\.(jpe?g|png|gif|webp|bmp)$/i.test(file.name)
    if (!isImage) {
      message.error('仅支持 jpg/png/gif/webp/bmp 格式图片')
      return Upload.LIST_IGNORE
    }
    if (file.size > 10 * 1024 * 1024) {
      message.error('图片大小不能超过10MB')
      return Upload.LIST_IGNORE
    }
    return true
  }

  // ====== 提示词优化：AI将输入整理为【场景】/【卖点】/【适用人群】；有图时先识别图片再一同分析 ======
  const handleOptimizePrompt = async () => {
    const prompt = (form.getFieldValue('prompt') || '').trim()
    const currentImages = inputMode === 'image' ? images : []
    if (!prompt && currentImages.length === 0) {
      message.warning('请先输入产品提示词或上传产品图片')
      return
    }
    setOptimizing(true)
    try {
      const resp = await listingGenerationApi.optimizePrompt(prompt, currentImages)
      if (resp.data.success) {
        form.setFieldValue('prompt', resp.data.data.prompt)
        message.success('提示词已优化')
      } else {
        message.error(resp.data.message || '提示词优化失败')
      }
    } catch (e: any) {
      message.error(e?.response?.data?.detail || e?.message || '提示词优化失败，请重试')
    } finally {
      setOptimizing(false)
    }
  }

  // ====== 生成（异步：立即入队显示生成中，轮询更新状态） ======
  const handleGenerate = async () => {
    // 产品选择模式：走「标题+关键词等信息」生成链路，不落库
    if (inputMode === 'info') {
      return handleGenerateFromInfo()
    }
    let values: any
    try {
      values = await form.validateFields()
    } catch (e: any) {
      if (e?.errorFields) return
      throw e
    }
    const prompt = (values.prompt || '').trim()
    if (!prompt) {
      message.warning('请填写产品提示词')
      return
    }
    // 竞品ASIN校验：B0开头、共10位，不符合的去掉
    const rawAsinList = (values.competitor_asins || '')
      .split(/[\n、,，;；\s]+/)
      .map((s: string) => s.trim().toUpperCase())
      .filter((s: string, i: number, arr: string[]) => s && arr.indexOf(s) === i)
    const competitorAsins = rawAsinList.filter((s: string) => ASIN_PATTERN.test(s))
    if (rawAsinList.length > competitorAsins.length) {
      message.info(`已忽略 ${rawAsinList.length - competitorAsins.length} 个不符合格式的竞品ASIN（需B0开头、共10位）`)
    }

    const tempId = -Date.now()
    const tempItem: QueueItem = {
      id: tempId,
      product_asin: '',
      competitor_asins: competitorAsins,
      marketplace: '',
      mode: 2,
      prompt,
      images: inputMode === 'image' ? images : [],
      title: '',
      item_highlights: '',
      bullet_points: '',
      product_description: '',
      search_terms: '',
      subject_matter: '',
      translation: '',
      status: 'generating',
      error_message: '',
      created_by: user?.username || '',
      created_at: new Date().toLocaleString('sv-SE').slice(0, 16),
      updated_at: '',
    }
    setQueueList((list) => [tempItem, ...list])
    form.resetFields()
    // 生成提交后清空已上传图片（payload已携带图片快照）
    setImages([])

    setLoading(true)
    try {
      const resp = await listingGenerationApi.generate({
        product_asin: '',
        competitor_asins: competitorAsins,
        marketplace: '',
        mode: 2,
        prompt,
        images: inputMode === 'image' ? images : [],
      })
      if (resp.data.success) {
        message.success('已加入生成队列，完成后自动更新状态')
        setQueueList((list) =>
          list.map((it) => (it.id === tempId ? toQueueItem(resp.data.data.record) : it)),
        )
        loadQueue()
      } else {
        setQueueList((list) => list.filter((it) => it.id !== tempId))
        message.error(resp.data.message || '提交生成失败')
      }
    } catch (e: any) {
      setQueueList((list) => list.filter((it) => it.id !== tempId))
      message.error(e?.response?.data?.detail || e?.message || '提交生成失败，请重试')
      loadQueue()
    } finally {
      setLoading(false)
    }
  }

  // ====== 产品选择模式生成：标题/关键词/类目/季节性/竞品（选填）→ 异步加入生成队列 ======
  // 关键词直接作为后台搜索词提交；完成后在队列点「详情」查看（与其他输入方式同一弹窗布局）
  const handleGenerateFromInfo = async () => {
    let values: any
    try {
      values = await form.validateFields()
    } catch (e: any) {
      if (e?.errorFields) return
      throw e
    }
    const infoTitle = (values.info_title || '').trim()
    const infoKeywords = (values.info_keywords || '').trim()
    const infoCategory = (values.info_category || '').trim()
    const infoSeasonality = (values.info_seasonality || '').trim()
    if (!infoTitle || !infoKeywords || !infoCategory || !infoSeasonality) {
      message.warning('标题、关键词、产品类目、产品季节性均为必填项')
      return
    }
    // 竞品ASIN校验：B0开头、共10位，不符合的去掉
    const rawAsinList = (values.info_competitors || '')
      .split(/[\n、,，;；\s]+/)
      .map((s: string) => s.trim().toUpperCase())
      .filter((s: string, i: number, arr: string[]) => s && arr.indexOf(s) === i)
    const competitors = rawAsinList.filter((s: string) => ASIN_PATTERN.test(s))
    if (rawAsinList.length > competitors.length) {
      message.info(`已忽略 ${rawAsinList.length - competitors.length} 个不符合格式的竞品ASIN（需B0开头、共10位）`)
    }

    const tempId = -Date.now()
    const tempItem: QueueItem = {
      id: tempId,
      product_asin: '',
      competitor_asins: competitors,
      marketplace: '',
      mode: 2,
      prompt: '',
      images: [],
      title: infoTitle,
      item_highlights: '',
      bullet_points: '',
      product_description: '',
      search_terms: '',
      subject_matter: '',
      translation: '',
      status: 'generating',
      error_message: '',
      created_by: user?.username || '',
      created_at: new Date().toLocaleString('sv-SE').slice(0, 16),
      updated_at: '',
    }
    setQueueList((list) => [tempItem, ...list])
    form.resetFields()
    setSelectedProduct('')

    setLoading(true)
    try {
      const resp = await listingGenerationApi.generate({
        product_asin: '',
        competitor_asins: competitors,
        marketplace: '',
        mode: 2,
        prompt: '',
        images: [],
        info_title: infoTitle,
        info_keywords: infoKeywords,
        info_category: infoCategory,
        info_seasonality: infoSeasonality,
      })
      if (resp.data.success) {
        message.success('已加入生成队列，完成后自动更新状态')
        setQueueList((list) =>
          list.map((it) => (it.id === tempId ? toQueueItem(resp.data.data.record) : it)),
        )
        loadQueue(1)
      } else {
        setQueueList((list) => list.filter((it) => it.id !== tempId))
        message.error(resp.data.message || '提交生成失败')
      }
    } catch (e: any) {
      setQueueList((list) => list.filter((it) => it.id !== tempId))
      message.error(e?.response?.data?.detail || e?.message || '提交生成失败，请重试')
      loadQueue()
    } finally {
      setLoading(false)
    }
  }

  // ====== 产品选择弹窗：拉取开发机器人产品库（标题+关键词不为空），中文名模糊搜索 ======
  const loadProductOptions = async (page = 1, keyword = '') => {
    setProdLoading(true)
    try {
      const resp = await listingGenerationApi.getProductOptions({ keyword, page, page_size: PROD_PAGE_SIZE })
      if (resp.data.success) {
        setProdList(resp.data.data.items)
        setProdTotal(resp.data.data.total)
        setProdPage(page)
      } else {
        message.error(resp.data.message || '获取产品列表失败')
      }
    } catch (e: any) {
      message.error(e?.response?.data?.detail || e?.message || '获取产品列表失败')
    } finally {
      setProdLoading(false)
    }
  }

  // ====== 导入产品：覆盖产品选择模式的输入框 ======
  // 标题/关键词必覆盖（数据源已保证非空）；类目/季节性/竞品有值才覆盖，避免清空已填内容
  const handleImportProduct = (item: ProductOption) => {
    // 竞品ASIN校验：B0开头、10位，不符合的去掉，换行显示
    const competitorsText = normalizeAsinText(item.competitors)
    // 关键词压缩为单行：换行符替换为空格（后台搜索词为空格分隔格式）
    const keywordsText = (item.keywords_en || '').replace(/\s*[\r\n]+\s*/g, ' ').trim()
    form.setFieldsValue({
      info_title: item.title_en,
      info_keywords: keywordsText,
      ...(item.category ? { info_category: item.category } : {}),
      ...(item.seasonality ? { info_seasonality: item.seasonality } : {}),
      ...(competitorsText ? { info_competitors: competitorsText } : {}),
    })
    setSelectedProduct(item.product_name_zh || `产品#${item.id}`)
    setProdModalOpen(false)
    message.success('已导入产品信息')
  }

  // 产品选择弹窗列定义
  const prodColumns: ColumnsType<ProductOption> = [
    {
      title: '产品中文名',
      dataIndex: 'product_name_zh',
      width: 200,
      ellipsis: true,
      render: (v: string) => v || '-',
    },
    {
      title: '英文标题',
      dataIndex: 'title_en',
      ellipsis: true,
    },
    {
      title: '关键词',
      dataIndex: 'keywords_en',
      ellipsis: true,
      render: (v: string) => <Text type="secondary">{v}</Text>,
    },
    {
      title: '操作',
      key: 'action',
      width: 80,
      align: 'center',
      render: (_: unknown, record: ProductOption) => (
        <Button type="primary" size="small" onClick={() => handleImportProduct(record)}>
          导入
        </Button>
      ),
    },
  ]

  // ====== 删除记录 ======
  const handleDelete = async (item: QueueItem) => {
    try {
      const resp = await listingGenerationApi.remove(item.id)
      if (resp.data.success) {
        message.success('已删除')
        loadQueue()
      } else {
        message.error(resp.data.message || '删除失败')
      }
    } catch (e: any) {
      message.error(e?.response?.data?.detail || e?.message || '删除失败')
    }
  }

  // ====== 复制 ======
  const copyText = async (text: string) => {
    if (!text) return
    try {
      await navigator.clipboard.writeText(text)
      message.success('已复制')
    } catch {
      message.error('复制失败，请手动复制')
    }
  }

  // ====== 详情弹窗 ======
  const openDetail = (record: ListingGenerationRecord, extra?: Omit<DetailData, 'record'>) => {
    setDetail({
      record,
      bullet_list: extra?.bullet_list?.length
        ? extra.bullet_list
        : (record.bullet_points || '').split('\n').map((s) => s.trim()).filter(Boolean),
      forbidden_hits: extra?.forbidden_hits || [],
      translation: extra?.translation || record.translation || '',
      fresh: extra?.fresh || false,
    })
    setShowTranslation(Boolean(extra?.translation || record.translation))
    setDetailOpen(true)
  }

  // ====== 中文翻译：无翻译时调用AI生成并落库 ======
  const handleTranslate = async () => {
    if (!detail) return
    if (showTranslation) {
      setShowTranslation(false)
      return
    }
    if (detail.record.translation) {
      setShowTranslation(true)
      return
    }
    setTranslating(true)
    try {
      const resp = await listingGenerationApi.translate(detail.record.id)
      if (resp.data.success) {
        const updated = { ...detail, record: { ...detail.record, translation: resp.data.data.translation } }
        setDetail(updated)
        setQueueList((list) =>
          list.map((r) => (r.id === detail.record.id ? { ...r, translation: resp.data.data.translation } : r)),
        )
        setShowTranslation(true)
        message.success('翻译生成成功')
      } else {
        message.error(resp.data.message || '翻译失败')
      }
    } catch (e: any) {
      message.error(e?.response?.data?.detail || e?.message || '翻译失败，请重试')
    } finally {
      setTranslating(false)
    }
  }

  // 翻译分区标签匹配：标签行加粗，内容换行
  const TRANSLATION_SECTION_RE =
    /^(标题 Title|要点摘要 Item Highlights|五点描述 Bullet Points|产品描述 Product Description|后台搜索词 Search Terms|主题词 Subject Matter)\s*[:：]?\s*(.*)$/

  const renderTranslationBlocks = (text: string) => {
    const lines = (text || '').split('\n')
    const blocks: { label?: string; lines: string[] }[] = [{ lines: [] }]
    for (const raw of lines) {
      const m = raw.match(TRANSLATION_SECTION_RE)
      if (m) {
        blocks.push({ label: m[1], lines: m[2] ? [m[2]] : [] })
      } else {
        blocks[blocks.length - 1].lines.push(raw)
      }
    }
    return blocks
      .map((b, i) => ({ ...b, isLast: i === blocks.length - 1 }))
      .filter((b) => b.label || b.lines.some((l) => l.trim()))
      .map((b, i, arr) => (
        <div key={i} style={{ marginBottom: i === arr.length - 1 ? 0 : 12 }}>
          {b.label && (
            <Text strong style={{ display: 'block', fontSize: 13, marginBottom: 4 }}>
              {b.label}
            </Text>
          )}
          <div style={{ whiteSpace: 'pre-wrap', wordBreak: 'break-word', fontSize: 13, lineHeight: 1.8 }}>
            {b.lines.join('\n')}
          </div>
        </div>
      ))
  }

  // 结果分区：标题行 + 复制按钮 + 内容
  const renderSection = (label: string, content: string, opts?: { charCount?: boolean; byteCount?: boolean }) => {
    if (!content) return null
    const countText = opts?.byteCount
      ? `${new TextEncoder().encode(content).length} 字节`
      : opts?.charCount
        ? `${content.length} 字符`
        : ''
    return (
      <div style={{ marginBottom: 16 }}>
        <div style={{ display: 'flex', alignItems: 'center', gap: 8, marginBottom: 6 }}>
          <Text strong style={{ fontSize: 13 }}>{label}</Text>
          {countText && <Tag style={{ marginRight: 0, fontSize: 12, color: '#999' }}>{countText}</Tag>}
          <div style={{ flex: 1 }} />
          <Button size="small" type="text" icon={<CopyOutlined />} onClick={() => copyText(content)}>
            复制
          </Button>
        </div>
        <div
          style={{
            background: '#f7f8fa',
            border: '1px solid #f0f0f0',
            borderRadius: 8,
            padding: '10px 12px',
            fontSize: 13,
            lineHeight: 1.8,
            whiteSpace: 'pre-wrap',
            wordBreak: 'break-word',
          }}
        >
          {content}
        </div>
      </div>
    )
  }

  const renderDetailModal = () => (
    <Modal
      title="Listing 详情"
      open={detailOpen}
      width={860}
      onCancel={() => setDetailOpen(false)}
      footer={[
        <Button
          key="translate"
          icon={<TranslationOutlined />}
          loading={translating}
          type={showTranslation ? 'primary' : 'default'}
          ghost={showTranslation}
          onClick={handleTranslate}
        >
          {showTranslation ? '收起翻译' : '中文翻译'}
        </Button>,
        <Button key="copy-all" icon={<CopyOutlined />} onClick={() => detail && copyText([
          detail.record.title,
          detail.record.bullet_points,
          detail.record.product_description,
          detail.record.search_terms,
          detail.record.subject_matter,
        ].filter(Boolean).join('\n\n'))}>
          复制全部
        </Button>,
        <Button key="close" type="primary" onClick={() => setDetailOpen(false)}>
          关闭
        </Button>,
      ]}
      styles={{ body: { paddingTop: 16, display: 'flex', overflow: 'hidden' } }}
    >
      {detail && (
        <div style={{ display: 'flex', gap: 16, width: '100%', minHeight: 0 }}>
          {/* 左侧：Listing内容 */}
          <div style={{ flex: 1, minWidth: 0, maxHeight: '65vh', overflowY: 'auto' }}>
            {detail.fresh && detail.forbidden_hits.length > 0 && (
              <Alert
                type="warning"
                showIcon
                style={{ marginBottom: 16 }}
                message={`生成内容命中 ${detail.forbidden_hits.length} 个禁用词`}
                description={
                  <span style={{ fontSize: 12 }}>
                    命中词：{detail.forbidden_hits.join('、')}。请人工确认后修改相关表述再上架。
                  </span>
                }
              />
            )}

            {/* 提示词与产品图片（新品模式输入信息回显） */}
            {(detail.record.prompt || detail.record.images.length > 0) && (
              <div
                style={{
                  background: '#fafaff',
                  border: '1px solid #eeeaff',
                  borderRadius: 8,
                  padding: '10px 12px',
                  marginBottom: 16,
                }}
              >
                {detail.record.prompt && (
                  <Paragraph style={{ fontSize: 12, color: '#666', marginBottom: detail.record.images.length ? 8 : 0, whiteSpace: 'pre-wrap', wordBreak: 'break-word' }}>
                    <Text strong style={{ fontSize: 12 }}>提示词：</Text>
                    {detail.record.prompt}
                  </Paragraph>
                )}
                {detail.record.images.length > 0 && (
                  <Image.PreviewGroup>
                    <Space size={6} wrap>
                      {detail.record.images.map((u, i) => (
                        <Image
                          key={i}
                          src={u}
                          width={56}
                          height={56}
                          style={{ objectFit: 'cover', borderRadius: 6 }}
                        />
                      ))}
                    </Space>
                  </Image.PreviewGroup>
                )}
              </div>
            )}

            {renderSection('标题 Title', detail.record.title, { charCount: true })}
            {renderSection('要点摘要 Item Highlights', detail.record.item_highlights)}
            {detail.bullet_list.length > 0 && (
              <div style={{ marginBottom: 16 }}>
                <div style={{ display: 'flex', alignItems: 'center', gap: 8, marginBottom: 6 }}>
                  <Text strong style={{ fontSize: 13 }}>五点描述 Bullet Points</Text>
                  <Tag style={{ marginRight: 0, fontSize: 12, color: '#999' }}>
                    {detail.bullet_list.length} 条
                  </Tag>
                  <div style={{ flex: 1 }} />
                  <Button
                    size="small"
                    type="text"
                    icon={<CopyOutlined />}
                    onClick={() => copyText(detail.record.bullet_points)}
                  >
                    复制全部
                  </Button>
                </div>
                <div style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
                  {detail.bullet_list.map((b, i) => (
                    <div
                      key={i}
                      style={{
                        background: '#f7f8fa',
                        border: '1px solid #f0f0f0',
                        borderRadius: 8,
                        padding: '10px 12px',
                        display: 'flex',
                        gap: 8,
                        alignItems: 'flex-start',
                      }}
                    >
                      <Tag
                        style={{
                          flexShrink: 0,
                          marginTop: 2,
                          color: currentTheme.primary,
                          borderColor: currentTheme.primary,
                          background: 'transparent',
                        }}
                      >
                        {i + 1}
                      </Tag>
                      <div style={{ flex: 1, minWidth: 0, fontSize: 13, lineHeight: 1.7, wordBreak: 'break-word' }}>
                        {b}
                      </div>
                      <Button size="small" type="text" icon={<CopyOutlined />} onClick={() => copyText(b)} />
                    </div>
                  ))}
                </div>
              </div>
            )}
            {renderSection('产品描述 Product Description', detail.record.product_description)}
            {renderSection('后台搜索词 Search Terms', detail.record.search_terms, { byteCount: true })}
            {renderSection('主题词 Subject Matter', detail.record.subject_matter)}

            <Paragraph type="secondary" style={{ fontSize: 12, marginTop: 8, marginBottom: 0 }}>
              生成时间：{detail.record.created_at}；仅基于已确认信息生成，上架前请人工复核参数与合规表述。
            </Paragraph>
          </div>

          {/* 右侧：中文翻译侧拉面板 */}
          {showTranslation && (
            <div
              style={{
                width: 300,
                flexShrink: 0,
                maxHeight: '65vh',
                overflowY: 'auto',
                borderLeft: '1px solid #f0f0f0',
                paddingLeft: 16,
              }}
            >
              <div style={{ display: 'flex', alignItems: 'center', gap: 8, marginBottom: 6 }}>
                <Text strong style={{ fontSize: 13 }}>
                  <Space>
                    <TranslationOutlined />
                    <span>中文翻译</span>
                  </Space>
                </Text>
                <div style={{ flex: 1 }} />
                <Button
                  size="small"
                  type="text"
                  icon={<CopyOutlined />}
                  disabled={!detail.translation}
                  onClick={() => copyText(detail.translation)}
                >
                  复制
                </Button>
              </div>
              <div
                style={{
                  background: '#f7f8fa',
                  border: '1px solid #f0f0f0',
                  borderRadius: 8,
                  padding: '10px 12px',
                  fontSize: 13,
                  lineHeight: 1.8,
                }}
              >
                {renderTranslationBlocks(detail.translation || '—')}
              </div>
              <Divider style={{ margin: '12px 0' }} />
              <Paragraph type="secondary" style={{ fontSize: 12 }}>
                翻译仅供参考对照；历史记录首次点开时由AI生成并自动保存。
              </Paragraph>
            </div>
          )}
        </div>
      )}
    </Modal>
  )

  return (
    <div style={{ height: '100%', overflow: 'hidden', padding: 24, boxSizing: 'border-box' }}>
      {/* 返回上一级：回到Listing创作入口卡片页 */}
      <div style={{ marginBottom: 8 }}>
        <Button
          type="link"
          size="small"
          icon={<ArrowLeftOutlined />}
          onClick={() => navigate('/listing-creation')}
          style={{ paddingLeft: 0 }}
        >
          返回上一级
        </Button>
      </div>
      <div style={{ display: 'flex', gap: 16, height: 'calc(100% - 32px)', alignItems: 'stretch' }}>
        {/* 左侧：输入区域（独立滚动），按钮固定在底部 */}
        <div style={{ width: 400, flexShrink: 0, display: 'flex', flexDirection: 'column' }}>
          <div style={{ flex: 1, minHeight: 0, overflowY: 'auto', paddingBottom: 4 }}>
            <Card
              title={
                <Space>
                  <FileAddOutlined />
                  <span>创建新品 Listing</span>
                </Space>
              }
              styles={{ body: { padding: '16px 20px' } }}
            >
              <Form form={form} layout="vertical" size="middle">
                {/* 输入方式：上传图片 / 手动输入 / 产品选择（三按钮与表单两侧对齐） */}
                <Form.Item label="输入方式">
                  <div style={{ display: 'flex', gap: 8 }}>
                    <Tooltip title="只有产品图：上传图片，再补一句品牌和卖点">
                      <Button
                        type={inputMode === 'image' ? 'primary' : 'default'}
                        icon={<PictureOutlined />}
                        onClick={() => setInputMode('image')}
                        style={{ flex: 1 }}
                      >
                        上传图片
                      </Button>
                    </Tooltip>
                    <Tooltip title="手头只有产品资料或现成文案，没有ASIN">
                      <Button
                        type={inputMode === 'text' ? 'primary' : 'default'}
                        icon={<EditOutlined />}
                        onClick={() => setInputMode('text')}
                        style={{ flex: 1 }}
                      >
                        手动输入
                      </Button>
                    </Tooltip>
                    <Tooltip title="已定标题和关键词：导入产品信息，加入生成队列，完成后在队列查看详情">
                      <Button
                        type={inputMode === 'info' ? 'primary' : 'default'}
                        icon={<ProfileOutlined />}
                        onClick={() => setInputMode('info')}
                        style={{ flex: 1 }}
                      >
                        产品选择
                      </Button>
                    </Tooltip>
                  </div>
                  <Text type="secondary" style={{ display: 'block', fontSize: 12, marginTop: 6 }}>
                    {inputMode === 'image'
                      ? '只有产品图：上传图片，再补一句品牌和卖点'
                      : inputMode === 'text'
                        ? '手头只有产品资料或现成文案，没有ASIN'
                        : '已定标题和关键词：导入产品信息，加入生成队列，完成后在队列查看详情'}
                  </Text>
                </Form.Item>

                {/* 产品选择按钮：仅产品选择输入方式显示 */}
                {inputMode === 'info' && (
                <Form.Item
                  label="产品选择"
                  extra="从开发机器人产品库导入，自动填入标题、关键词、类目等信息"
                >
                  <Button
                    block
                    icon={<ShoppingOutlined />}
                    onClick={() => {
                      setProdModalOpen(true)
                      setProdKeyword('')
                      loadProductOptions(1, '')
                    }}
                  >
                    {selectedProduct || '点击选择产品'}
                  </Button>
                </Form.Item>
                )}

                {/* 上传图片区域（手动输入/产品选择模式下禁用） */}
                {inputMode !== 'info' && (
                <Form.Item label={inputMode === 'image' ? '产品图片' : '产品图片（手动输入模式下禁用）'}>
                  <div style={{ opacity: inputMode === 'text' ? 0.5 : 1 }}>
                    <Upload.Dragger
                      multiple
                      accept=".jpg,.jpeg,.png,.gif,.webp,.bmp"
                      listType="picture"
                      customRequest={customUpload}
                      beforeUpload={beforeUpload}
                      fileList={images.map((url, i) => ({ uid: url, name: `图片${i + 1}`, status: 'done' as const, url }))}
                      onRemove={(file) => {
                        setImages((prev) => prev.filter((u) => u !== file.url))
                        return true
                      }}
                      disabled={inputMode === 'text' || uploading}
                    >
                      <p className="ant-upload-drag-icon">
                        {uploading ? <LoadingOutlined /> : <CloudUploadOutlined />}
                      </p>
                      <p className="ant-upload-text" style={{ fontSize: 13 }}>
                        {uploading ? '上传中…' : '点击或拖拽上传产品图片'}
                      </p>
                      <p className="ant-upload-hint" style={{ fontSize: 12 }}>
                        支持多张，jpg/png/webp 等，单张≤10MB
                      </p>
                    </Upload.Dragger>
                  </div>
                </Form.Item>
                )}

                {inputMode !== 'info' && (
                <Form.Item
                  label="竞品ASIN（选填，可多个，辅助抓取数据）"
                  name="competitor_asins"
                  extra="每行一个ASIN；生成时自动抓取竞品页面信息辅助参考，抓取失败则仅引用提示词"
                >
                  <TextArea
                    rows={2}
                    placeholder={'如：\nB0XXXXXXX1\nB0XXXXXXX2'}
                  />
                </Form.Item>
                )}

                {inputMode !== 'info' && (
                <Form.Item
                  label="产品提示词"
                  name="prompt"
                  rules={[{ required: true, message: '请填写产品提示词' }]}
                  extra="描述品牌、卖点、规格、场景等；上传图片时AI按图识别外观、结构、配件与使用场景"
                >
                  <TextArea
                    rows={6}
                    placeholder={
                      '填入相关信息如图片/ASIN，点击生成提示词，待提示词生成后点击生成Listing，也可自行编辑提示词'
                    }
                  />
                </Form.Item>
                )}

                {/* 产品选择模式专属：标题/关键词/类目/季节性/竞品（选填），不写数据库，仅揉入提示词 */}
                {inputMode === 'info' && (
                  <>
                    <Form.Item
                      label="标题"
                      name="info_title"
                      rules={[{ required: true, message: '请填写产品标题' }]}
                      extra="围绕标题生成，标题为既定事实不重写（建议不超过75字符）"
                    >
                      <TextArea rows={2} placeholder="产品英文标题（已定稿）" />
                    </Form.Item>
                    <Form.Item
                      label="关键词"
                      name="info_keywords"
                      rules={[{ required: true, message: '请填写关键词' }]}
                      extra="关键词将直接作为后台搜索词（Search Terms）提交，AI创作五点与描述时自然融入相关表达"
                    >
                      <TextArea rows={3} placeholder="核心关键词，空格或逗号分隔，如：car seat protector auto seat cover" />
                    </Form.Item>
                    <Form.Item
                      label="产品类目"
                      name="info_category"
                      rules={[{ required: true, message: '请填写产品类目' }]}
                    >
                      <Input placeholder="如：汽车内饰用品 / 家居收纳" />
                    </Form.Item>
                    <Form.Item
                      label="产品季节性"
                      name="info_seasonality"
                      rules={[{ required: true, message: '请填写产品季节性' }]}
                    >
                      <Input placeholder="如：全年通用 / 夏季热销 / 圣诞节日款" />
                    </Form.Item>
                    <Form.Item
                      label="竞品ASIN（选填）"
                      name="info_competitors"
                      extra="生成时将抓取竞品页面信息辅助参考卖点角度（需B0开头、共10位），禁止照搬品牌与句式"
                    >
                      <TextArea rows={2} placeholder={'如：\nB0XXXXXXX1\nB0XXXXXXX2'} />
                    </Form.Item>
                  </>
                )}
              </Form>
            </Card>
          </div>

          {/* 固定在左栏底部：提示词优化 + 生成按钮（产品选择模式无提示词优化） */}
          <div style={{ flexShrink: 0, paddingTop: 12, background: '#fff' }}>
            {inputMode !== 'info' && (
              <Tooltip title={canGenerate ? 'AI将填入的信息与图片整理为【场景】/【卖点】/【适用人群】提示词' : '暂无AI生成权限，请联系管理员在功能权限中分配'}>
                <Button
                  block
                  icon={optimizing ? <LoadingOutlined /> : <ThunderboltOutlined />}
                  onClick={handleOptimizePrompt}
                  loading={optimizing}
                  disabled={!canGenerate || (!(promptValue || '').trim() && images.length === 0)}
                  style={{ marginBottom: 8 }}
                >
                  {optimizing ? '生成中…' : '生成提示词'}
                </Button>
              </Tooltip>
            )}
            <Tooltip title={canGenerate ? '' : '暂无AI生成权限，请联系管理员在功能权限中分配'}>
              <Button
                type="primary"
                block
                size="large"
                icon={loading ? <LoadingOutlined /> : <FileTextOutlined />}
                onClick={handleGenerate}
                loading={loading}
                disabled={!canGenerate}
              >
                {loading ? '生成中…' : '生成 Listing'}
              </Button>
            </Tooltip>
          </div>
        </div>

        {/* 右侧：生成队列（mode=2 新品模式），内部滚动 */}
        <div style={{ flex: 1, minWidth: 0, minHeight: 0, display: 'flex', flexDirection: 'column' }}>
          <Card
            title={
              <Space>
                <FileTextOutlined />
                <span>生成队列</span>
                <Tag style={{ marginRight: 0, color: '#999' }}>{queueTotal || queueList.length}</Tag>
              </Space>
            }
            extra={
              <Button size="small" icon={<ReloadOutlined />} onClick={() => loadQueue()} loading={queueLoading}>
                刷新
              </Button>
            }
            styles={{ body: { flex: 1, minHeight: 0, display: 'flex', flexDirection: 'column', padding: 0, overflow: 'hidden' } }}
            style={{
              flex: 1,
              minHeight: 0,
              display: 'flex',
              flexDirection: 'column',
              width: '100%',
              overflow: 'hidden',
            }}
          >
            <div style={{ flex: 1, minHeight: 0, overflowY: 'auto', padding: '12px 20px' }}>
            {queueList.length === 0 ? (
              <div style={{ padding: '40px 0', textAlign: 'center' }}>
                <Empty description="暂无生成记录" />
              </div>
            ) : (
              <div style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
                {queueList.map((item) => (
                  <div
                    key={item.id}
                    style={{
                      background: '#fff',
                      border: '1px solid #eef0f3',
                      borderRadius: 12,
                      padding: '14px 16px',
                      display: 'flex',
                      alignItems: 'center',
                      gap: 12,
                      transition: 'border-color 0.2s ease, box-shadow 0.2s ease',
                    }}
                    onMouseEnter={(e) => {
                      e.currentTarget.style.borderColor = '#d8dce4'
                      e.currentTarget.style.boxShadow = '0 2px 10px rgba(15, 23, 42, 0.06)'
                    }}
                    onMouseLeave={(e) => {
                      e.currentTarget.style.borderColor = '#eef0f3'
                      e.currentTarget.style.boxShadow = 'none'
                    }}
                  >
                    <div style={{ flex: 1, minWidth: 0 }}>
                      {/* 标题：视觉主体，独占一行（参考竞品记录无标题时回退产品ASIN） */}
                      <Text strong ellipsis style={{ fontSize: 14, display: 'block', marginBottom: 8 }}>
                        {item.title || item.product_asin || item.prompt?.slice(0, 30) || '新品Listing'}
                      </Text>
                      {/* 状态芯片行：生成模式 + 站点 + 生成状态 */}
                      <div style={{ display: 'flex', alignItems: 'center', gap: 6, flexWrap: 'wrap', marginBottom: 8 }}>
                        {MODE_LABEL_MAP[item.mode] && (
                          <Tag color={MODE_LABEL_MAP[item.mode].color} style={{ marginRight: 0 }}>
                            {MODE_LABEL_MAP[item.mode].label}
                          </Tag>
                        )}
                        {/* 站点标签：新品页未选择站点时不显示 */}
                        {item.marketplace && (
                          <Tag color="blue" style={{ marginRight: 0 }}>
                            {MARKET_LABEL_MAP[item.marketplace] || item.marketplace}
                          </Tag>
                        )}
                        {item.status === 'generating' ? (
                          <Tag color="processing" style={{ marginRight: 0 }}>
                            <Space size={4}>
                              <Spin size="small" />
                              <span>生成中</span>
                            </Space>
                          </Tag>
                        ) : item.status === 'failed' ? (
                          <Tooltip title={item.error_message || '生成失败'}>
                            <Tag color="error" style={{ marginRight: 0, cursor: 'default' }}>生成失败</Tag>
                          </Tooltip>
                        ) : (
                          <Tag color="success" style={{ marginRight: 0 }}>已生成</Tag>
                        )}
                      </div>
                      {/* 元信息：弱化灰字，中点分隔（参考竞品记录显示产品ASIN） */}
                      <Text type="secondary" style={{ fontSize: 12 }}>
                        {item.product_asin && `产品 ${item.product_asin} · `}
                        {item.competitor_asins.length > 0 && `竞品 ×${item.competitor_asins.length} · `}
                        {item.images.length > 0 && `图片 ×${item.images.length} · `}
                        {item.created_at} · {item.created_by}
                      </Text>
                    </div>
                    {item.status === 'done' && (
                      <Button size="small" type="primary" ghost onClick={() => openDetail(item)}>
                        详情
                      </Button>
                    )}
                    {item.status === 'done' && canDelete && (
                      <Popconfirm
                        title="确认删除该记录？"
                        okText="删除"
                        cancelText="取消"
                        onConfirm={() => handleDelete(item)}
                      >
                        <Button size="small" danger icon={<DeleteOutlined />} />
                      </Popconfirm>
                    )}
                  </div>
                ))}
              </div>
            )}
            </div>
            {queueTotal > QUEUE_PAGE_SIZE && (
              <div
                style={{
                  flexShrink: 0,
                  padding: '8px 16px',
                  borderTop: '1px solid #f0f0f0',
                  display: 'flex',
                  justifyContent: 'flex-end',
                }}
              >
                <Pagination
                  size="small"
                  current={queuePage}
                  pageSize={QUEUE_PAGE_SIZE}
                  total={queueTotal}
                  showSizeChanger={false}
                  showTotal={(t) => `共 ${t} 条`}
                  onChange={(p) => loadQueue(p)}
                />
              </div>
            )}
          </Card>
        </div>
      </div>

      {renderDetailModal()}

      {/* 产品选择弹窗：开发机器人产品库（标题+关键词不为空），导入覆盖生成输入框 */}
      <Modal
        title="选择产品"
        open={prodModalOpen}
        onCancel={() => setProdModalOpen(false)}
        footer={null}
        width={880}
      >
        <div style={{ display: 'flex', gap: 8, marginBottom: 12 }}>
          <Input
            allowClear
            placeholder="输入产品中文名模糊搜索"
            value={prodKeyword}
            onChange={(e) => setProdKeyword(e.target.value)}
            onPressEnter={() => loadProductOptions(1, prodKeyword)}
            prefix={<SearchOutlined style={{ color: '#bfbfbf' }} />}
            style={{ width: 300 }}
          />
          <Button type="primary" icon={<SearchOutlined />} onClick={() => loadProductOptions(1, prodKeyword)}>
            搜索
          </Button>
          <Button
            onClick={() => {
              setProdKeyword('')
              loadProductOptions(1, '')
            }}
          >
            重置
          </Button>
        </div>
        <Table
          size="small"
          rowKey="id"
          loading={prodLoading}
          dataSource={prodList}
          columns={prodColumns}
          locale={{ emptyText: '暂无数据：仅显示已填写英文标题和关键词的产品' }}
          pagination={{
            current: prodPage,
            pageSize: PROD_PAGE_SIZE,
            total: prodTotal,
            showSizeChanger: false,
            showTotal: (t) => `共 ${t} 条`,
            onChange: (p) => loadProductOptions(p, prodKeyword),
          }}
        />
      </Modal>
    </div>
  )
}
