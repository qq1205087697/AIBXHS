import { useEffect, useRef, useState } from 'react'
import { useNavigate } from 'react-router-dom'
import {
  Alert,
  Button,
  Card,
  Divider,
  Empty,
  Form,
  Input,
  Modal,
  Popconfirm,
  Select,
  Space,
  Spin,
  Tag,
  Tooltip,
  Typography,
  message,
} from 'antd'
import {
  ArrowLeftOutlined,
  CloudDownloadOutlined,
  CopyOutlined,
  DeleteOutlined,
  FileTextOutlined,
  GlobalOutlined,
  LoadingOutlined,
  ReloadOutlined,
  TranslationOutlined,
} from '@ant-design/icons'
import {
  listingGenerationApi,
  type ListingGenerationRecord,
} from '../api'
import { useAuth } from '../contexts/AuthContext'
import { useTheme } from '../contexts/ThemeContext'

const { Text, Paragraph } = Typography
const { TextArea } = Input

// 站点选项：值与后端 listing_generator_config.json 的 market_profiles 键一致
const MARKET_OPTIONS = [
  { value: 'US', label: '美国' },
  { value: 'UK', label: '英国' },
  { value: 'EU', label: '欧洲' },
]

const MARKET_LABEL_MAP: Record<string, string> = {
  US: '美国',
  UK: '英国',
  EU: '欧洲',
}

// 队列条目：记录 + 客户端生成状态（生成中/已生成/失败）
type QueueItem = ListingGenerationRecord & { status: 'generating' | 'done' | 'failed' }

const toQueueItem = (r: ListingGenerationRecord): QueueItem => ({
  ...r,
  status: r.status === 'generating' ? 'generating' : r.status === 'failed' ? 'failed' : 'done',
})

// 详情弹窗数据：record 必有；bullet_list/forbidden_hits/translation 仅刚生成的记录携带
interface DetailData {
  record: ListingGenerationRecord
  bullet_list: string[]
  forbidden_hits: string[]
  translation: string
  fresh: boolean
}

export default function ListingGenerationBot() {
  const { hasPermission, user } = useAuth()
  const { currentTheme } = useTheme()
  const navigate = useNavigate()
  const [form] = Form.useForm()
  const [loading, setLoading] = useState(false)
  const [fetching, setFetching] = useState(false)
  const [queueList, setQueueList] = useState<QueueItem[]>([])
  const [queueLoading, setQueueLoading] = useState(false)
  const [detail, setDetail] = useState<DetailData | null>(null)
  const [detailOpen, setDetailOpen] = useState(false)
  const [showTranslation, setShowTranslation] = useState(false)
  const [translating, setTranslating] = useState(false)

  const canGenerate = hasPermission('robot:listing:generate')
  const canDelete = hasPermission('robot:listing:delete')

  // ====== 生成队列（mode=1 参考竞品模式） ======
  const loadQueue = async () => {
    setQueueLoading(true)
    try {
      const resp = await listingGenerationApi.getList({ mode: 1 })
      if (resp.data.success) {
        const serverItems = resp.data.data.map(toQueueItem)
        // 保留本地"生成中"占位条目，但服务端已存在同产品同站点的生成中记录时丢弃本地占位，避免重复
        const localPending = queueList.filter(
          (it) =>
            it.status === 'generating' &&
            it.id < 0 &&
            !serverItems.some(
              (s) => s.status === 'generating' && s.product_asin === it.product_asin && s.marketplace === it.marketplace,
            ),
        )
        setQueueList([...localPending, ...serverItems])
      }
    } catch {
      // 静默失败：列表加载失败不打断页面使用
    } finally {
      setQueueLoading(false)
    }
  }

  // ====== 异步生成轮询：队列存在"生成中"条目时每3秒刷新一次列表，全部完成后停止 ======
  const pollTimerRef = useRef<ReturnType<typeof setInterval> | null>(null)
  useEffect(() => {
    const hasGenerating = queueList.some((it) => it.status === 'generating')
    if (hasGenerating && !pollTimerRef.current) {
      pollTimerRef.current = setInterval(loadQueue, 3000)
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

  useEffect(() => {
    loadQueue()
  }, [])

  const copyText = async (text: string) => {
    if (!text) return
    try {
      await navigator.clipboard.writeText(text)
      message.success('已复制')
    } catch {
      message.error('复制失败')
    }
  }

  // ====== 抓取ASIN页面信息并填充详情文本框 ======
  const handleFetchPages = async () => {
    const productAsin = (form.getFieldValue('product_asin') || '').trim().toUpperCase()
    const competitors = (form.getFieldValue('competitor_asins') || '')
      .split('\n')
      .map((s: string) => s.trim().toUpperCase())
      .filter((s: string, i: number, arr: string[]) => s && arr.indexOf(s) === i)
    const allAsins = [productAsin, ...competitors].filter(
      (s) => s && /^[A-Z0-9]{10}$/.test(s),
    )
    if (allAsins.length === 0) {
      message.warning('请先填写产品ASIN或竞品ASIN')
      return
    }
    setFetching(true)
    try {
      const marketplace = form.getFieldValue('marketplace') || 'US'
      const resp = await listingGenerationApi.fetchAsins({ asins: allAsins, marketplace })
      if (!resp.data.success) {
        message.error(resp.data.message || '抓取失败')
        return
      }
      const productTexts: string[] = []
      const competitorTexts: string[] = []
      const failed: string[] = []
      for (const item of resp.data.data) {
        if (item.success && item.text) {
          if (item.asin === productAsin) productTexts.push(item.text)
          else competitorTexts.push(item.text)
        } else {
          failed.push(`${item.asin}（${item.message}）`)
        }
      }
      const patch: Record<string, string> = {}
      if (productTexts.length > 0) patch.product_details = productTexts.join('\n\n')
      if (competitorTexts.length > 0) patch.competitor_details = competitorTexts.join('\n\n')
      if (Object.keys(patch).length > 0) {
        form.setFieldsValue(patch)
        message.success(
          `已获取并填充 ${Object.keys(patch).length} 项页面信息（覆盖原内容）` +
            (failed.length > 0 ? `；${failed.length} 个ASIN抓取失败` : ''),
        )
        if (failed.length > 0) {
          message.warning(`抓取失败：${failed.join('；')}`)
        }
      } else {
        message.warning('所有ASIN均抓取失败' + (failed.length > 0 ? `：${failed.join('；')}` : ''))
      }
    } catch (e: any) {
      message.error(e?.response?.data?.detail || e?.message || '抓取失败，请重试')
    } finally {
      setFetching(false)
    }
  }

  // ====== 生成 ======
  const handleGenerate = async () => {
    let values: any
    try {
      values = await form.validateFields()
    } catch (e: any) {
      if (e?.errorFields) return // 表单校验错误，无需提示
      throw e
    }
    // 竞品ASIN按行拆分：去空、去重、统一大写
    const competitorAsins = (values.competitor_asins || '')
      .split('\n')
      .map((s: string) => s.trim().toUpperCase())
      .filter((s: string, i: number, arr: string[]) => s && arr.indexOf(s) === i)
    if (competitorAsins.length === 0) {
      message.warning('请至少填写一个竞品ASIN')
      return
    }

    const productAsin = values.product_asin.trim().toUpperCase()
    // 立即在队列顶部插入"生成中"占位条目并清空填写框
    const tempId = -Date.now()
    const tempItem: QueueItem = {
      id: tempId,
      product_asin: productAsin,
      competitor_asins: competitorAsins,
      marketplace: values.marketplace,
      mode: 1,
      prompt: '',
      images: [],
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

    setLoading(true)
    try {
      // 异步生成：后端立即返回生成中记录，AI生成由后台任务执行，队列轮询自动更新状态
      const resp = await listingGenerationApi.generate({
        product_asin: productAsin,
        competitor_asins: competitorAsins,
        marketplace: values.marketplace,
        product_details: values.product_details || '',
        competitor_details: values.competitor_details || '',
        extra_requirements: values.extra_requirements || '',
      })
      if (resp.data.success) {
        message.success('已加入生成队列，完成后自动更新状态')
        // 本地占位条目替换为服务端记录（status=generating，轮询接管后续更新）
        setQueueList((list) =>
          list.map((it) => (it.id === tempId ? toQueueItem(resp.data.data.record) : it)),
        )
        loadQueue()
      } else {
        setQueueList((list) => list.filter((it) => it.id !== tempId))
        message.error(resp.data.message || '提交生成失败')
      }
    } catch (e: any) {
      // 请求失败移除占位条目（后端可能已落库，刷新列表以服务端为准）
      setQueueList((list) => list.filter((it) => it.id !== tempId))
      message.error(e?.response?.data?.detail || e?.message || '提交生成失败，请重试')
      loadQueue()
    } finally {
      setLoading(false)
    }
  }

  // ====== 详情弹窗 ======
  const openDetail = (record: ListingGenerationRecord, extra?: Omit<DetailData, 'record'>) => {
    setDetail({
      record,
      // 历史记录的五点存库为换行拼接文本，拆回数组展示
      bullet_list: extra?.bullet_list?.length
        ? extra.bullet_list
        : (record.bullet_points || '').split('\n').map((s) => s.trim()).filter(Boolean),
      forbidden_hits: extra?.forbidden_hits || [],
      translation: extra?.translation || record.translation || '',
      fresh: extra?.fresh || false,
    })
    // 已有翻译时自动侧拉展示，无翻译时由用户点击「中文翻译」按钮触发
    setShowTranslation(Boolean(extra?.translation || record.translation))
    setDetailOpen(true)
  }

  // ====== 中文翻译：无翻译时调用AI生成并落库，已有则直接侧拉展示 ======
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
        // 同步更新队列列表中该记录的翻译，避免重复调用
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

  // ====== 删除记录 ======
  const handleDelete = async (record: ListingGenerationRecord) => {
    try {
      const resp = await listingGenerationApi.remove(record.id)
      if (resp.data.success) {
        message.success('已删除')
        loadQueue()
        // 详情弹窗开着时删除当前记录则关闭弹窗
        if (detail?.record.id === record.id) {
          setDetailOpen(false)
          setDetail(null)
        }
      } else {
        message.error(resp.data.message || '删除失败')
      }
    } catch (e: any) {
      message.error(e?.response?.data?.detail || e?.message || '删除失败')
    }
  }

  // 翻译分区标签匹配：标签行加粗展示，内容换行显示
  const TRANSLATION_SECTION_RE =
    /^(标题 Title|要点摘要 Item Highlights|五点描述 Bullet Points|产品描述 Product Description|后台搜索词 Search Terms|主题词 Subject Matter)\s*[:：]?\s*(.*)$/

  // 把翻译文本按分区拆块渲染：标签行加粗，块内内容保持换行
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
  const renderSection = (
    label: string,
    content: string,
    opts?: { charCount?: boolean; byteCount?: boolean },
  ) => {
    if (!content) return null
    return (
      <div style={{ marginBottom: 16 }}>
        <div style={{ display: 'flex', alignItems: 'center', gap: 8, marginBottom: 6 }}>
          <Text strong style={{ fontSize: 13 }}>{label}</Text>
          {opts?.charCount && (
            <Tag style={{ marginRight: 0, fontSize: 12, color: '#999' }}>{content.length} 字符</Tag>
          )}
          {opts?.byteCount && (
            <Tag style={{ marginRight: 0, fontSize: 12, color: '#999' }}>
              {new TextEncoder().encode(content).length} 字节
            </Tag>
          )}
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
            lineHeight: 1.7,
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
      open={detailOpen}
      title="Listing 详情"
      width={860}
      centered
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
      onCancel={() => setDetailOpen(false)}
      // 弹窗大小固定不变：开启翻译侧拉后由内部左右分栏，各栏独立滚动
      styles={{ body: { paddingTop: 16, display: 'flex', overflow: 'hidden' } }}
    >
      {detail && (
        <div style={{ display: 'flex', gap: 16, width: '100%', minHeight: 0 }}>
          {/* 左侧：Listing内容（开启侧拉时缩进变窄） */}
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
        {/* 左侧：ASIN与站点填写（独立滚动），生成按钮固定在底部 */}
        <div style={{ width: 400, flexShrink: 0, display: 'flex', flexDirection: 'column' }}>
          <div style={{ flex: 1, minHeight: 0, overflowY: 'auto', paddingBottom: 4 }}>
            <Card
              title={
                <Space>
                  <FileTextOutlined />
                  <span>Listing 生成</span>
                </Space>
              }
              extra={
                <Tooltip title="抓取已填ASIN的亚马逊页面信息（标题/五点/描述/参数），自动填充到详情文本框">
                  <Button
                    size="small"
                    icon={fetching ? <LoadingOutlined /> : <CloudDownloadOutlined />}
                    onClick={handleFetchPages}
                    loading={fetching}
                  >
                    获取页面信息
                  </Button>
                </Tooltip>
              }
            >
              <Form form={form} layout="vertical" requiredMark={false} initialValues={{ marketplace: 'US' }}>
                <Form.Item
                  label="产品 ASIN"
                  name="product_asin"
                  rules={[
                    { required: true, message: '请填写我方产品ASIN' },
                    { pattern: /^[A-Za-z0-9]{10}$/, message: 'ASIN为10位字母数字组合' },
                  ]}
                >
                  <Input
                    placeholder="我方在售产品的ASIN，如 B0XXXXXXX1"
                    maxLength={10}
                    allowClear
                    disabled={loading}
                  />
                </Form.Item>

                <Form.Item
                  label="竞品 ASIN（每行一个）"
                  name="competitor_asins"
                  rules={[{ required: true, message: '请至少填写一个竞品ASIN' }]}
                  extra="参考竞品页面做差异化分析，禁止照搬竞品品牌与原文句式"
                >
                  <TextArea
                    rows={4}
                    placeholder={'B0XXXXXXX1\nB0XXXXXXX2\nB0XXXXXXX3'}
                    disabled={loading}
                  />
                </Form.Item>

                <Form.Item label="站点" name="marketplace" rules={[{ required: true, message: '请选择站点' }]}>
                  <Select
                    options={MARKET_OPTIONS}
                    disabled={loading}
                    suffixIcon={<GlobalOutlined />}
                  />
                </Form.Item>

                <Form.Item
                  label="我方产品详情（选填）"
                  name="product_details"
                  extra="产品参数、套装清单、卖点等已确认信息；不填则AI不虚构具体参数"
                >
                  <TextArea
                    rows={4}
                    placeholder="粘贴产品页面详情或补充说明，AI 仅基于此处可确认信息生成"
                    disabled={loading}
                  />
                </Form.Item>

                <Form.Item
                  label="竞品详情（选填）"
                  name="competitor_details"
                  extra="竞品页面标题/五点/描述等，提供后差异化分析更准确"
                >
                  <TextArea
                    rows={4}
                    placeholder="粘贴竞品页面详情（可多个竞品依次粘贴）"
                    disabled={loading}
                  />
                </Form.Item>

                <Form.Item label="附加要求（选填）" name="extra_requirements">
                  <TextArea
                    rows={2}
                    placeholder="如：突出节日礼盒场景"
                    disabled={loading}
                  />
                </Form.Item>
              </Form>
            </Card>
          </div>

          {/* 固定在左栏底部的生成按钮（不随左侧滚动） */}
          <div style={{ flexShrink: 0, paddingTop: 12, background: '#fff' }}>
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
            {/* 使用步骤提醒 */}
            <Text
              type="secondary"
              style={{ display: 'block', textAlign: 'center', fontSize: 12, marginTop: 8 }}
            >
              使用步骤：填入产品和竞品ASIN → 点击获取页面信息 → 生成Listing
            </Text>
          </div>
        </div>

        {/* 右侧：生成队列（拉满到页面底部，列表内部滚动），点详情弹窗查看结果 */}
        <div style={{ flex: 1, minWidth: 0, display: 'flex', flexDirection: 'column', overflow: 'hidden' }}>
          <Card
            title={
              <Space>
                <FileTextOutlined />
                <span>生成队列</span>
                <Tag style={{ marginRight: 0, color: '#999' }}>{queueList.length}</Tag>
              </Space>
            }
            extra={
              <Button
                size="small"
                icon={<ReloadOutlined />}
                onClick={loadQueue}
                loading={queueLoading}
              >
                刷新
              </Button>
            }
            style={{ flex: 1, minWidth: 0, minHeight: 0, display: 'flex', flexDirection: 'column' }}
            styles={{ body: { flex: 1, minHeight: 0, padding: 16, overflowY: 'auto' } }}
          >
            {queueLoading && queueList.length === 0 ? (
              <div style={{ textAlign: 'center', padding: '32px 0' }}>
                <Spin />
              </div>
            ) : queueList.length === 0 ? (
              <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'center', height: '100%' }}>
                <Empty
                  image={Empty.PRESENTED_IMAGE_SIMPLE}
                  description={
                    <span style={{ color: '#999' }}>
                      暂无生成记录，在左侧填写信息后点击「生成 Listing」
                    </span>
                  }
                />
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
                      {/* 标题：视觉主体，独占一行 */}
                      <Text strong ellipsis style={{ fontSize: 14, display: 'block', marginBottom: 8 }}>
                        {item.title || item.product_asin}
                      </Text>
                      {/* 状态芯片行：站点 + 生成状态 */}
                      <div style={{ display: 'flex', alignItems: 'center', gap: 6, flexWrap: 'wrap', marginBottom: 8 }}>
                        <Tag color="blue" style={{ marginRight: 0 }}>
                          {MARKET_LABEL_MAP[item.marketplace] || item.marketplace}
                        </Tag>
                        {/* 生成状态：生成中（带转圈）/ 已生成 / 失败（悬停看原因） */}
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
                      {/* 元信息：弱化灰字，中点分隔 */}
                      <Text type="secondary" style={{ fontSize: 12 }}>
                        产品 {item.product_asin} · 竞品 ×{item.competitor_asins.length} · {item.created_at} · {item.created_by}
                      </Text>
                    </div>
                    {item.status === 'done' && (
                      <Button
                        size="small"
                        type="primary"
                        ghost
                        onClick={() => openDetail(item)}
                      >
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
          </Card>
        </div>
      </div>

      {renderDetailModal()}
    </div>
  )
}
