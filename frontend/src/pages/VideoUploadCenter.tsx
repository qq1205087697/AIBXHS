import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import {
  Alert, Button, Card, Checkbox, Descriptions, Dropdown, Empty, Image, Input, InputNumber, Modal, Pagination, Popover, Radio, Select, Space, Spin,
  Switch, Table, Tabs, Tag, Timeline, Tooltip, Typography, message,
} from 'antd'
import type { ColumnsType } from 'antd/es/table'
import type { MenuProps } from 'antd'
import {
  AppstoreOutlined, CheckCircleOutlined, CloudUploadOutlined, DeleteOutlined, DownOutlined, EyeOutlined,
  BulbOutlined, MoreOutlined, PictureOutlined, PlayCircleOutlined, PlusOutlined, ReloadOutlined, RightOutlined, SendOutlined, ThunderboltOutlined, VideoCameraOutlined,
} from '@ant-design/icons'
import {
  mediaRequestApi, MediaPlan, MediaRequestItem, MediaStage, ProductSkuEntry, ProductSkuGroup, productsApi,
} from '../api'
import AIImageLayoutPicker from '../components/AIImageLayoutPicker'
import TosUpload from '../components/TosUpload'
import { useAuth } from '../contexts/AuthContext'
import { STYLE_PRESETS } from '../workbench/lib/stylePresets'
import {
  confirmLanguageMismatch,
  confirmLanguageUnknown,
  getLanguageMismatch,
  getLanguageUnknown,
  type LanguageMismatchInfo,
  type LanguageUnknownInfo,
} from '../utils/languageMismatch'
import { strictDims } from '../utils/videoAspect'

/**
 * 媒体任务中心
 *
 * 运营提报（提交时按需求类型自动拆单）→ 美工微调提示词并生成 → 美工审核成片
 * → 运营二次审核 → 待高清（强制 Topaz 超分，图片类免高清）→ 自动绑定产品 → 待上传
 * → Amazon（飞书 + RPA）/ Ozon（Seller API）上传 → 已上传
 *
 * 单据存 media_requests，生成走 AI 视频（MiniMax H3），高清复用超分服务，
 * 成片在高清完成/图片确认通过/已有素材提报时自动写入产品（不单独审核绑定），
 * 上传走 video_bindings 统一通道。门禁在后端强校验：未绑定产品的成片不能上传。
 */

const STAGES: MediaStage[] = ['待提交', '待生成', '已生成', '待确认', '待高清', '待上传', '已上传']

const STAGE_HINT: Record<MediaStage, string> = {
  待提交: '运营提报视频需求：选择产品与目标平台 SKU，填写需求类型与需求描述后提交；提交后直接进入「待生成」（多需求类型自动拆单）。可在此阶段修改需求描述/需求类型。',
  待生成: '美工微调提示词、上传参考图（1~9 张）并设置时长/比例，点击生成调用 AI 视频；图片类需求点「生成」按需求类型直接生图，A+ 类需求可在「参数」列设置版式、张数和无文字模式，完成后自动进入已生成。',
  已生成: '美工审核成片内容：通过后进入待确认；不通过退回待生成，需重新生成。',
  待确认: '运营二次审核内容：通过后视频进入待高清、图片类免高清直接绑定产品进入待上传；驳回退回待生成重新生成。',
  待高清: '强制高清门禁：成片必须先完成高清处理（Topaz 超分，档位可选）；高清完成后自动绑定产品并进入待上传，失败可重新提交。',
  待上传: '成片已绑定产品，按提报时选择的平台 SKU 上传：Amazon 写飞书多维表由 RPA 上传，Ozon 走 Seller API 直传（异步审核）。点「上传」后单据变为「上传排队中」（按钮置灰），RPA/平台完成上传后自动进入已上传。',
  已上传: '流程结束：RPA/平台完成上传后进入本页签，可查看上传时间与上传结果。',
}

// 图片类需求类型：与 AI 生图模块的类型清单对齐（白底/场景/特写/卖点/A+）
// 旧 AI 生图链路需求类型：仅作存量单据判断（isImageDemand 等），不再提供新选项
const IMAGE_TYPES = ['白底图', '场景图（不带人物）', '场景图（带人物）', '特写图', '特写白底图', '卖点图', '高级A+图', '普通A+图', '手机A+图']
// 新版图片业务线需求类型（待提交行内下拉选择，提交后映射 image_business_type）
const IMAGE_BIZ_DEMANDS = ['Listing 图片', '普通 A+ 图片']
const DEMAND_TYPES = ['口播带货视频', '产品展示视频', ...IMAGE_BIZ_DEMANDS]
// 与图片工作台 lib/stylePresets.ts 同步的视觉风格预设（生成参数「风格」下拉）
const isImageBizDemand = (t?: string | null) => !!t && IMAGE_BIZ_DEMANDS.includes(t)
// 新版图片业务线（V1.1 P1）：走 Image Studio 新链路的整条业务线，与 demand_types 需求类型不同义
const IMAGE_BIZ_LABEL: Record<string, string> = { listing: 'Listing 图片', aplus_standard: '普通A+图片' }
const IMAGE_BIZ_COLOR: Record<string, string> = { listing: 'geekblue', aplus_standard: 'purple' }
const DEMAND_COLOR: Record<string, string> = {
  口播带货视频: 'purple',
  产品展示视频: 'blue',
  'Listing 图片': 'geekblue',
  '普通 A+ 图片': 'purple',
  白底图: 'gold',
  '场景图（不带人物）': 'cyan',
  '场景图（带人物）': 'geekblue',
  特写图: 'orange',
  特写白底图: 'volcano',
  卖点图: 'lime',
  '高级A+图': 'magenta',
  '普通A+图': 'red',
  '手机A+图': 'green',
}
const isImageDemand = (t?: string | null) => !!t && IMAGE_TYPES.includes(t)
// A+ 类需求：待生成页可设置版式 / 张数 / 无文字模式
const APLUS_DEMAND_TYPES = ['高级A+图', '普通A+图', '手机A+图']
const isAplusDemand = (t?: string | null) => !!t && APLUS_DEMAND_TYPES.includes(t)
const RATIOS = ['9:16', '16:9', '1:1', '3:4']
const DURATIONS = [5, 10, 15]
const PAGE_SIZE = 20

const errText = (e: any) => e?.response?.data?.detail || e?.message || '操作失败'

const platformMeta = (p?: string | null) => {
  const key = (p || '').toLowerCase()
  if (key === 'ozon') return { label: 'Ozon', color: 'blue' }
  if (key === 'amazon') return { label: 'Amazon', color: 'orange' }
  return { label: p || '-', color: 'default' }
}

// 详情弹窗：值单元格不换行（超宽时弹窗内横向滚动）
const NW = { whiteSpace: 'nowrap' } as React.CSSProperties
const nwCell = () => ({ style: { whiteSpace: 'nowrap' as const } })

// 弹窗统一：垂直居中，内容超高时在弹窗内部滚动（外部页面不滚动）
const MODAL_BODY_STYLE = { maxHeight: 'calc(100vh - 240px)', overflowY: 'auto' as const }

// ===== 高清放大弹窗（与 AI 创作中心「视频高清放大」同款逻辑） =====
// 源视频分辨率按生成参数推算（H3 官方尺寸表 + 画面比例）；
// 档位以输出长边定义：720P（1280）+ 原 0.3 高清 ×2 输出档（1472）+ 1080P（1920）
const { Text } = Typography
const HD_UPSCALE_OUTPUT_LONG_EDGES = [1280, 1472, 1920] as const
const HD_H3_SIZE: Record<string, [number, number]> = {
  '0.3': [736, 416], '0.5': [960, 544], '0.9': [1280, 736],
}
const hdSourceRes = (ratio?: string | null, resolution?: string | null): { w: number; h: number } => {
  const base = HD_H3_SIZE[resolution || '0.5'] || HD_H3_SIZE['0.5']
  const r = ratio || '16:9'
  let res: { w: number; h: number }
  if (r === '16:9') {
    res = { w: base[0], h: base[1] }
  } else if (r === '9:16') {
    res = { w: base[1], h: base[0] }
  } else {
    const rv = r === '1:1' ? 1 : r === '3:4' ? 3 / 4 : 9 / 16
    const h = Math.max(32, Math.round(Math.sqrt((base[0] * base[1]) / rv) / 32) * 32)
    const w = Math.max(32, Math.round((base[0] * base[1]) / h / 32) * 32)
    res = { w, h }
  }
  // 成片上传前已按严格比例裁剪，展示与超分提交统一使用裁剪后的尺寸
  return strictDims(res.w, res.h, r)
}
const hdFormatMp = (w: number, h: number) => `${((w * h) / 1000000).toFixed(1)}MP`
// 各输出档对应的实际放大倍数与产出分辨率；目标长边小于源长边时按 1.0（只增强不缩小）
type HdTierOption = { scale: number; w: number; h: number }
const hdTierOptions = (ratio?: string | null, resolution?: string | null): HdTierOption[] => {
  const source = hdSourceRes(ratio, resolution)
  const longEdge = Math.max(source.w, source.h)
  return HD_UPSCALE_OUTPUT_LONG_EDGES.map((target) => {
    const scale = Number(Math.max(1, target / longEdge).toFixed(4))
    return { scale, w: hdEven(source.w * scale), h: hdEven(source.h * scale) }
  })
}
const hdEven = (v: number) => Math.max(2, Math.round(v / 2) * 2)
// 耗时估算（分钟，实测拟合）：耗时 ≈ 4.05 × 输出MP × 时长秒/5
const hdCostMinutes = (w: number, h: number, scale: number, duration: number) =>
  (((w * h) / 1000000) * scale * scale * 4.05 * duration) / 5

const VideoUploadCenter: React.FC = () => {
  const { hasPermission } = useAuth()
  const canReport = hasPermission('media_task:report') || hasPermission('product:edit')
  const canGenerate = hasPermission('media_task:generate') || hasPermission('product:edit')
  const canReview = hasPermission('media_task:approve') || hasPermission('product:edit')
  const canUpload = hasPermission('media_task:upload') || hasPermission('product:edit')
  const canDelete = hasPermission('media_task:delete') || hasPermission('product:edit')

  // ===== 列表 =====
  const [stage, setStage] = useState<MediaStage>('待提交')
  const [items, setItems] = useState<MediaRequestItem[]>([])
  const [counts, setCounts] = useState<Record<string, number>>({})
  const [total, setTotal] = useState(0)
  const [page, setPage] = useState(1)
  const [loading, setLoading] = useState(false)
  const [filters, setFilters] = useState<{ op: string; platform?: string; keyword: string }>({ op: '', keyword: '' })
  const [filterInput, setFilterInput] = useState({ op: '', keyword: '' })
  const [selectedRowKeys, setSelectedRowKeys] = useState<React.Key[]>([])
  const [batchLoading, setBatchLoading] = useState(false)
  // A+ 版式选择弹窗（与 AI生图同款），保存到当前单据的 gen_options
  const [aplusPickerItem, setAplusPickerItem] = useState<MediaRequestItem | null>(null)
  // 表格铺满剩余高度：测量容器高度，扣除表头与分页后作为 scroll.y
  const tableWrapRef = useRef<HTMLDivElement | null>(null)
  const [tableBodyHeight, setTableBodyHeight] = useState(480)

  useEffect(() => {
    const el = tableWrapRef.current
    if (!el) return
    const update = () => {
      // 92 ≈ 表头 + 分页高度（含间距）；留一点余量避免分页被裁切
      setTableBodyHeight(Math.max(180, Math.floor(el.clientHeight - 92)))
    }
    update()
    const ro = typeof ResizeObserver !== 'undefined' ? new ResizeObserver(update) : null
    ro?.observe(el)
    window.addEventListener('resize', update)
    return () => {
      ro?.disconnect()
      window.removeEventListener('resize', update)
    }
  }, [])

  // ===== 弹窗 =====
  const [detailItem, setDetailItem] = useState<MediaRequestItem | null>(null)
  const [detailLoading, setDetailLoading] = useState(false)
  const [logItem, setLogItem] = useState<MediaRequestItem | null>(null)
  const [videoUrl, setVideoUrl] = useState<string | null>(null)
  const [planLoadingId, setPlanLoadingId] = useState<number | null>(null)
  // 高清放大弹窗（单行 / 批量共用）；tierIdx 表示输出长边档位下标（1280/1472/1920）
  const [hdModal, setHdModal] = useState<{ ids: number[]; label: string; tierIdx: number } | null>(null)
  const [planModal, setPlanModal] = useState<{ open: boolean; plan?: MediaPlan | null; item?: MediaRequestItem | null }>({ open: false })
  const [pickerOpen, setPickerOpen] = useState(false)
  const [pickerLoading, setPickerLoading] = useState(false)
  const [pickerImages, setPickerImages] = useState<string[]>([])
  const [pickerSelected, setPickerSelected] = useState<string[]>([])
  // 行内需求类型下拉（待提交）
  const [dtPopId, setDtPopId] = useState<number | null>(null)
  const [pickerTarget, setPickerTarget] = useState<{ kind: 'row'; item: MediaRequestItem } | null>(null)

  // ===== 新增提报 =====
  const [createOpen, setCreateOpen] = useState(false)
  const [creating, setCreating] = useState(false)
  // 已有素材（选填）：上传后跳过生成/审核/高清，自动绑定产品直接落待上传；不上传则走正常生成流程
  const [extKind, setExtKind] = useState<'video' | 'image'>('video')
  const [extStyle, setExtStyle] = useState<'主图' | '附图' | 'A+'>('附图')
  const [extUrl, setExtUrl] = useState<string | undefined>()
  // 提报弹窗：按产品分组（展开选择具体店铺/SKU），选中项落到「待提交」后逐条填写需求
  const [skuGroups, setSkuGroups] = useState<ProductSkuGroup[]>([])
  const [skuTotal, setSkuTotal] = useState(0)
  const [skuPage, setSkuPage] = useState(1)
  const [skuLoading, setSkuLoading] = useState(false)
  const [skuKeyword, setSkuKeyword] = useState('')
  const [skuKeywordInput, setSkuKeywordInput] = useState('')
  const [skuPlatform, setSkuPlatform] = useState<string | undefined>()
  const [skuSelected, setSkuSelected] = useState<Record<string, ProductSkuEntry>>({})
  const reasonRef = useRef('')
  // 请求序号：切换页签/翻页后，丢弃旧页签迟到的响应，避免列表和计数显示到错误页签
  const loadSeqRef = useRef(0)

  const load = useCallback(async (silent = false) => {
    const seq = ++loadSeqRef.current
    if (!silent) setLoading(true)
    try {
      const resp = await mediaRequestApi.list({
        stage,
        page,
        page_size: PAGE_SIZE,
        op: filters.op || undefined,
        platform: filters.platform || undefined,
        keyword: filters.keyword || undefined,
      })
      if (seq !== loadSeqRef.current) return
      const d = resp.data?.data
      setItems(d?.items || [])
      setCounts(d?.counts || {})
      setTotal(d?.total || 0)
    } catch (e: any) {
      if (seq === loadSeqRef.current && !silent) message.error(errText(e))
    } finally {
      if (seq === loadSeqRef.current && !silent) setLoading(false)
    }
  }, [stage, page, filters])

  useEffect(() => {
    setSelectedRowKeys([])
    // 页签/分页/筛选变化时先清空旧数据，避免上一个页签的行在新页签短暂显示
    setItems([])
    setTotal(0)
    load()
  }, [load])

  // A+ 版式库加载器：媒体任务中心用户可能没有 ai_image:use 权限，
  // 走 /media-requests/aplus-layouts（READ_PERM）而不是 AI生图 的版式接口。
  const loadAplusLayoutsForPicker = useCallback(async () => {
    const resp = await mediaRequestApi.getAplusLayouts()
    return resp.data.data
  }, [])

  // 有「排队中 / 生成中 / 高清中 / 上传排队中」单据时轮询，后台任务完成后会自动流转到下一阶段
  useEffect(() => {
    const busy = items.some((i) => i.gen_status === '排队中' || i.gen_status === '生成中' || i.hd_status === '高清中' || i.upload_status === '上传排队中' || i.upload_status === '上传中')
    if (!busy) return
    const timer = setInterval(() => load(true), 10000)
    return () => clearInterval(timer)
  }, [items, load])

  const skuKeyOf = (e: { pp_id: number; store_id: number }) => `${e.pp_id}_${e.store_id}`

  // ===== 提报弹窗：产品分组 / 勾选 / 添加 =====
  const loadSkus = useCallback(async (page = 1, keyword = skuKeyword, platform = skuPlatform, silent = false) => {
    if (!silent) setSkuLoading(true)
    try {
      const resp = await mediaRequestApi.listProductSkus({ page, page_size: 10, keyword: keyword || undefined, platform: platform || undefined })
      const d = resp.data?.data
      setSkuGroups(d?.items || [])
      setSkuTotal(d?.total || 0)
      setSkuPage(page)
    } catch (e: any) {
      message.error(errText(e))
    } finally {
      if (!silent) setSkuLoading(false)
    }
  }, [skuKeyword, skuPlatform])

  const openCreate = () => {
    setSkuKeyword(''); setSkuKeywordInput(''); setSkuPlatform(undefined)
    setSkuSelected({}); setSkuPage(1)
    setExtKind('video'); setExtStyle('附图'); setExtUrl(undefined)
    setCreateOpen(true)
    loadSkus(1, '', undefined)
  }

  const toggleSku = (entry: ProductSkuEntry) => {
    const key = skuKeyOf(entry)
    setSkuSelected((prev) => {
      if (prev[key]) {
        const next = { ...prev }
        delete next[key]
        return next
      }
      if (!entry.usable) {
        message.warning(entry.unusable_reason || '该 SKU 暂不可上传')
        return prev
      }
      return { ...prev, [key]: entry }
    })
  }

  // 勾选整个产品的全部可上传 SKU / 取消该产品全部勾选
  const toggleGroup = (group: ProductSkuGroup, checked: boolean) => {
    setSkuSelected((prev) => {
      const next = { ...prev }
      group.entries.forEach((e) => {
        if (!e.usable) return
        if (checked) next[skuKeyOf(e)] = e
        else delete next[skuKeyOf(e)]
      })
      return next
    })
  }

  const groupSelCount = (group: ProductSkuGroup) =>
    group.entries.filter((e) => skuSelected[skuKeyOf(e)]).length
  const groupUsableCount = (group: ProductSkuGroup) =>
    group.entries.filter((e) => e.usable).length

  const resetCreate = () => {
    setSkuSelected({})
  }

  const handleCreate = async () => {
    const selected = Object.values(skuSelected)
    if (!selected.length) { message.warning('请先展开勾选要提报的店铺/SKU'); return }
    // 已有素材（选填）：上传后跳过生成流程，自动绑定产品直接进「待上传」
    const isMedia = !!extUrl

    // 按产品分组：同一产品的多个 SKU 合为一张提报单；需求在添加后逐条填写（提交前必填）
    const byProduct = new Map<number, ProductSkuEntry[]>()
    selected.forEach((e) => {
      const list = byProduct.get(e.product_id) || []
      list.push(e)
      byProduct.set(e.product_id, list)
    })

    setCreating(true)
    let okCount = 0
    let failCount = 0
    try {
      for (const [pid, entries] of byProduct) {
        try {
          await mediaRequestApi.create({
            product_id: pid,
            demand_types: [],
            platform_items: entries.map((e) => ({ pp_id: e.pp_id, store_id: e.store_id })),
            ...(isMedia ? { media_url: extUrl, media_kind: extKind, media_style: extKind === 'image' ? extStyle : undefined } : {}),
          })
          okCount += 1
        } catch {
          failCount += 1
        }
      }
      if (okCount) {
        if (isMedia) {
          message.success(`已创建 ${okCount} 张素材提报单${failCount ? `，失败 ${failCount} 张` : ''}，已自动绑定产品并进入「待上传」`)
          setCreateOpen(false)
          resetCreate()
          setStage('待上传'); setPage(1)
          load()
        } else {
          message.success(`已添加 ${okCount} 张提报单${failCount ? `，失败 ${failCount} 张` : ''}，请在「待提交」逐条填写需求后提交`)
          setCreateOpen(false)
          resetCreate()
          setStage('待提交'); setPage(1)
          load()
        }
      } else {
        message.error('提报创建失败，请重试')
      }
    } finally {
      setCreating(false)
    }
  }

  // ===== 单据操作 =====
  const refreshAfter = async (msg: string) => {
    message.success(msg)
    await load(true)
  }

  const doSubmit = async (id: number) => {
    try {
      const r = await mediaRequestApi.submit(id)
      await refreshAfter(r.data?.message || '已提交至「待生成」')
    } catch (e: any) { message.error(errText(e)) }
  }

  // 取消待提交单据（软删，不可恢复）
  const doCancel = async (id: number) => {
    try {
      const r = await mediaRequestApi.remove(id)
      await refreshAfter(r.data?.message || '已取消')
    } catch (e: any) { message.error(errText(e)) }
  }

  // 删除任意阶段单据（软删，不可恢复）
  const doDelete = async (id: number) => {
    try {
      const r = await mediaRequestApi.remove(id)
      await refreshAfter(r.data?.message || '已删除')
    } catch (e: any) { message.error(errText(e)) }
  }

  const askReason = (title: string, onOk: (reason: string) => void) => {
    reasonRef.current = ''
    Modal.confirm({
      title,
      content: (
        <Input.TextArea
          rows={3}
          placeholder="填写原因（选填）"
          onChange={(e) => { reasonRef.current = e.target.value }}
          style={{ marginTop: 8 }}
        />
      ),
      okText: '确认',
      cancelText: '取消',
      onOk: () => onOk(reasonRef.current),
    })
  }

  const doGenerate = async (id: number) => {
    try {
      const r = await mediaRequestApi.generate(id)
      await refreshAfter(r.data?.message || '已提交 AI 生成')
    } catch (e: any) { message.error(errText(e)) }
  }

  // 图片类需求：任务中心内直接提交 AI 生图（按需求类型映射），完成后自动流转
  const doGenerateImage = async (id: number) => {
    try {
      const r = await mediaRequestApi.generateImage(id)
      await refreshAfter(r.data?.message || '已提交 AI 生图')
    } catch (e: any) { message.error(errText(e)) }
  }

  const doGenReview = async (id: number, passed: boolean, reason?: string) => {
    try {
      const r = await mediaRequestApi.genReview(id, { passed, reason })
      await refreshAfter(r.data?.message || (passed ? '成片审核通过' : '已退回重新生成'))
    } catch (e: any) { message.error(errText(e)) }
  }

  const doConfirm = async (id: number, passed: boolean, reason?: string) => {
    try {
      const r = await mediaRequestApi.confirm(id, { passed, reason })
      await refreshAfter(r.data?.message || (passed ? '二次审核通过' : '已驳回'))
    } catch (e: any) { message.error(errText(e)) }
  }

  // 打开高清放大弹窗（单行 / 批量共用），确认后在弹窗内选输出档位提交
  const openHdModal = (ids: number[], label: string) => {
    if (!ids.length) { message.warning('请先勾选要提交高清的单据'); return }
    // 默认选「原 0.3 高清 ×2」档（长边 1472），与历史默认一致
    setHdModal({ ids, label, tierIdx: 1 })
  }

  // 单据对应的实际放大倍数：按该单据源分辨率换算，保证各档输出长边一致
  const hdScaleForItem = (id: number, tierIdx: number) => {
    const item = items.find((i) => i.id === id)
    if (!item) return hdTierOptions('16:9', '0.5')[tierIdx]?.scale ?? 1
    return hdTierOptions(item.ratio, item.resolution)[tierIdx]?.scale ?? 1
  }

  const submitHdModal = async () => {
    if (!hdModal) return
    setBatchLoading(true)
    try {
      if (hdModal.ids.length === 1) {
        const r = await mediaRequestApi.upscale(hdModal.ids[0], hdScaleForItem(hdModal.ids[0], hdModal.tierIdx))
        message.success(r.data?.message || '已提交高清处理，可随时查看进度')
      } else {
        let ok = 0
        let fail = 0
        for (const id of hdModal.ids) {
          try { await mediaRequestApi.upscale(id, hdScaleForItem(id, hdModal.tierIdx)); ok += 1 } catch { fail += 1 }
        }
        message.info(`批量高清提交完成：成功 ${ok} 条${fail ? `，失败 ${fail} 条` : ''}`)
      }
      setHdModal(null)
      load()
    } catch (e: any) {
      message.error(errText(e))
    } finally {
      setBatchLoading(false)
    }
  }

  // 真正发起上传；两个 confirmed 分别表示已确认「语言不匹配」「语言无法识别」弹窗
  const runUpload = async (id: number, languageConfirmed = false, unknownConfirmed = false) => {
    try {
      await mediaRequestApi.upload(id, languageConfirmed, unknownConfirmed)
      message.success('已添加上传任务', 3)
      await load(true)
    } catch (e: any) {
      const mismatch = getLanguageMismatch(e)
      if (mismatch) {
        confirmLanguageMismatch(mismatch, () => runUpload(id, true, unknownConfirmed), '上传')
        return
      }
      const unknown = getLanguageUnknown(e)
      if (unknown) {
        confirmLanguageUnknown(unknown, () => runUpload(id, languageConfirmed, true), '上传')
        return
      }
      message.error(errText(e))
    }
  }

  const doUpload = (id: number) => {
    const target = items.find((i) => i.id === id)
    const isImage = target?.media_type === 'image'
    Modal.confirm({
      title: '确认上传至所属平台？',
      content: isImage
        ? '将按提报时选择的 Amazon SKU 把图片写入图片上传多维表（ASIN / 紫鸟账号 / 店铺 / 站点 / 图片 / 类型），单据变为「上传排队中」，影刀 RPA 完成后自动进入已上传。Ozon 图片上传暂未接入。'
        : '将按提报时选择的平台 SKU 上传成片：Amazon 写入飞书多维表、Ozon 走 Seller API 直传。提交后单据变为「上传排队中」，RPA/平台完成后自动进入已上传。',
      okText: '开始上传',
      cancelText: '取消',
      onOk: () => runUpload(id),
    })
  }

  // 批量上传：逐条上传；语言不匹配 / 无法识别语言的单据聚合后各弹一次确认框，确认后带标记重试
  const runBatchUpload = async () => {
    const keys = selectedRowKeys
    if (!keys.length) return
    setBatchLoading(true)
    let ok = 0
    let fail = 0
    const errs: string[] = []
    const pendingMismatch: { id: number; info: LanguageMismatchInfo }[] = []
    const pendingUnknown: { id: number; info: LanguageUnknownInfo }[] = []
    for (const key of keys) {
      try {
        const r = await mediaRequestApi.upload(Number(key))
        if (r.data?.success === false) throw new Error(r.data?.message || '上传失败')
        ok += 1
      } catch (e: any) {
        const mismatch = getLanguageMismatch(e)
        if (mismatch) {
          pendingMismatch.push({ id: Number(key), info: mismatch })
          continue
        }
        const unknown = getLanguageUnknown(e)
        if (unknown) {
          pendingUnknown.push({ id: Number(key), info: unknown })
          continue
        }
        fail += 1
        errs.push(`单据 #${key}：${errText(e)}`)
      }
    }
    setBatchLoading(false)
    setSelectedRowKeys([])
    await load(true)

    const finalize = () => {
      if (fail > 0) {
        const failNote = errs.slice(0, 3).join('；')
        message.warning(
          `已添加上传任务：成功 ${ok} 条，失败 ${fail} 条${failNote ? `（${failNote}${errs.length > 3 ? ' 等' : ''}）` : ''}`,
          8,
        )
      } else {
        message.success('已添加上传任务', 3)
      }
    }

    const retryUpload = async (items: { id: number; mismatch: boolean; unknown: boolean }[]) => {
      for (const item of items) {
        try {
          const r = await mediaRequestApi.upload(item.id, item.mismatch, item.unknown)
          if (r.data?.success === false) throw new Error(r.data?.message || '上传失败')
          ok += 1
        } catch (e: any) {
          fail += 1
          errs.push(`单据 #${item.id}：${errText(e)}`)
        }
      }
      await load(true)
    }

    // 先处理语言不匹配，再处理无法识别语言（两类互斥，顺序弹窗）
    const askUnknown = () => {
      if (!pendingUnknown.length) {
        finalize()
        return
      }
      const sites = Array.from(new Set(pendingUnknown.flatMap((p) => p.info.sites || []).filter(Boolean)))
      confirmLanguageUnknown({ sites }, async () => {
        await retryUpload(pendingUnknown.map((p) => ({ id: p.id, mismatch: false, unknown: true })))
        finalize()
      }, '上传')
    }

    if (pendingMismatch.length) {
      const merged: LanguageMismatchInfo = { video_language: pendingMismatch[0].info.video_language, mismatches: [] }
      const seen = new Set<string>()
      pendingMismatch.forEach(({ info }) => info.mismatches.forEach((m) => {
        const key = `${m.site}_${m.site_language}`
        if (!seen.has(key)) { seen.add(key); merged.mismatches.push(m) }
      }))
      confirmLanguageMismatch(merged, async () => {
        await retryUpload(pendingMismatch.map((p) => ({ id: p.id, mismatch: true, unknown: false })))
        askUnknown()
      }, '上传')
      return
    }
    askUnknown()
  }

  const runBatch = async (label: string, fn: (id: number) => Promise<void>, ids?: React.Key[]) => {
    const keys = ids ?? selectedRowKeys
    if (!keys.length) return
    setBatchLoading(true)
    let ok = 0
    let fail = 0
    const errs: string[] = []
    for (const key of keys) {
      try {
        await fn(Number(key))
        ok += 1
      } catch (e: any) {
        fail += 1
        errs.push(`单据 #${key}：${errText(e)}`)
      }
    }
    setBatchLoading(false)
    setSelectedRowKeys([])
    await load(true)
    const failNote = errs.slice(0, 3).join('；')
    const text = `${label}完成：成功 ${ok} 条${fail ? `，失败 ${fail} 条${failNote ? `（${failNote}${errs.length > 3 ? ' 等' : ''}）` : ''}` : ''}`
    // message 第二参数必须是数字秒数（传对象会导致提示常驻不消失）
    message[fail ? 'warning' : 'success'](text, fail ? 8 : 3)
  }

  // ===== 行内编辑（待生成） =====
  const patch = async (id: number, data: Parameters<typeof mediaRequestApi.update>[1], ok = '已保存') => {
    try {
      await mediaRequestApi.update(id, data)
      if (ok) message.success(ok)
      await load(true)
    } catch (e: any) { message.error(errText(e)) }
  }

  // ===== AI 生成方案（只生成 1 套，回填提示词） =====
  const doGeneratePlan = async (item: MediaRequestItem) => {
    if (!(item.ref_images || []).length) {
      message.warning('请先选择/上传参考图，再生成方案')
      return
    }
    setPlanLoadingId(item.id)
    const hide = message.loading('AI 正在生成方案，约需 1~5 分钟…', 0)
    try {
      const resp = await mediaRequestApi.generatePlan(item.id)
      hide()
      const plan = resp.data?.data?.plan || null
      message.success(resp.data?.message || '已生成 1 套方案并回填提示词')
      setPlanModal({ open: true, plan, item })
      await load(true)
    } catch (e: any) {
      hide()
      message.error(errText(e))
    } finally {
      setPlanLoadingId(null)
    }
  }

  // ===== 从产品管理选择参考图（待生成行内） =====
  const openProductPicker = async (productId: number, item: MediaRequestItem) => {
    setPickerTarget({ kind: 'row', item })
    setPickerOpen(true)
    setPickerLoading(true)
    setPickerImages([])
    setPickerSelected([])
    try {
      const resp = await productsApi.getById(productId)
      const p = (resp.data?.data || {}) as { main_image?: string; images?: string[] | string }
      let images = p.images
      if (typeof images === 'string') {
        try { images = JSON.parse(images) } catch { images = [] }
      }
      const urls = [p.main_image, ...(Array.isArray(images) ? images : [])].filter(Boolean) as string[]
      const unique = Array.from(new Set(urls))
      setPickerImages(unique)
      setPickerSelected((item.ref_images || []).filter((u) => unique.includes(u)))
    } catch (e: any) {
      message.error(errText(e))
    } finally {
      setPickerLoading(false)
    }
  }

  const confirmPicker = async () => {
    if (!pickerTarget) { setPickerOpen(false); return }
    const current = pickerTarget.item.ref_images || []
    const merged = [...current, ...pickerSelected.filter((u) => !current.includes(u))].slice(0, 9)
    await patch(pickerTarget.item.id, { ref_images: merged }, '参考图已更新')
    setPickerOpen(false)
  }

  const togglePicker = (url: string) => {
    setPickerSelected((prev) => {
      if (prev.includes(url)) return prev.filter((u) => u !== url)
      if (prev.length >= 9) {
        message.warning('参考图最多 9 张')
        return prev
      }
      return [...prev, url]
    })
  }

  const openDetail = async (id: number) => {
    setDetailLoading(true)
    setDetailItem(null)
    try {
      const resp = await mediaRequestApi.get(id)
      setDetailItem(resp.data?.data || null)
    } catch (e: any) {
      message.error(errText(e))
    } finally {
      setDetailLoading(false)
    }
  }

  const openLog = async (id: number) => {
    setLogItem(null)
    try {
      const resp = await mediaRequestApi.get(id)
      setLogItem(resp.data?.data || null)
    } catch (e: any) {
      message.error(errText(e))
    }
  }

  const savePrompt = (item: MediaRequestItem, value: string) => {
    const next = value.trim()
    if (next === (item.prompt || '')) return
    patch(item.id, { prompt: next }, '提示词已保存')
  }

  // 行内保存需求类型（待提交）：本地即时更新 + 静默保存，不整表刷新以免下拉关闭
  const saveDemands = async (item: MediaRequestItem, types: string[]) => {
    setItems((prev) => prev.map((i) => (i.id === item.id ? { ...i, demand_types: types } : i)))
    try {
      await mediaRequestApi.update(item.id, { demand_types: types })
    } catch (e: any) {
      message.error(errText(e))
      load(true)
    }
  }

  // 行内保存需求描述（待提交）：静默保存，不打断填写
  const saveDesc = (item: MediaRequestItem, value: string) => {
    const next = value.trim()
    if (next === (item.description || '')) return
    patch(item.id, { description: next }, '')
  }

  const addRefImage = (item: MediaRequestItem, url: string) => {
    if (!url) return
    if ((item.ref_images || []).includes(url)) return
    patch(item.id, { ref_images: [...(item.ref_images || []), url] }, '参考图已添加')
  }

  const removeRefImage = (item: MediaRequestItem, url: string) => {
    patch(item.id, { ref_images: (item.ref_images || []).filter((u) => u !== url) }, '参考图已删除')
  }

  // ===== 表格 =====
  // 成片地址列表：图片类多版式/多张生成时返回全部图片
  const mediaUrlsOf = (item?: MediaRequestItem | null): string[] => {
    if (!item) return []
    const urls = (item.media_urls || []).length ? item.media_urls! : (item.media_url ? [item.media_url] : [])
    return Array.from(new Set(urls.filter(Boolean)))
  }
  // 成片缩略图：视频显示首帧 + 播放图标；图片只显示首张，多张用 +N 角标，
  // 点开预览后可左右切换（与差评机器人的图片展示一致）
  const mediaThumb = (url?: string | null, item?: MediaRequestItem) => {
    const isImage = item?.media_type === 'image' || isImageDemand(item?.demand_type)
    if (isImage) {
      const urls = mediaUrlsOf(item)
      if (url && !urls.includes(url)) urls.unshift(url)
      if (!urls.length) return <span style={{ color: '#bfbfbf' }}>—</span>
      return (
        <div style={{ position: 'relative', display: 'inline-block', lineHeight: 0 }}>
          {/* 预览组包含全部图片：多余的隐藏占位，放大后可左右切换 */}
          <Image.PreviewGroup>
            <Image
              src={urls[0]}
              width={64}
              height={44}
              style={{ objectFit: 'cover', borderRadius: 6, cursor: 'pointer' }}
              preview={{ mask: <EyeOutlined /> }}
            />
            {urls.slice(1).map((u, idx) => (
              <Image key={`hidden-${idx}`} src={u} style={{ display: 'none' }} />
            ))}
          </Image.PreviewGroup>
          {urls.length > 1 && (
            <span
              style={{
                position: 'absolute',
                right: -6,
                top: -6,
                background: 'rgba(0,0,0,0.6)',
                color: '#fff',
                borderRadius: 10,
                fontSize: 10,
                padding: '1px 5px',
                lineHeight: 1.4,
                pointerEvents: 'none',
              }}
            >
              +{urls.length - 1}
            </span>
          )}
        </div>
      )
    }
    if (!url) return <span style={{ color: '#bfbfbf' }}>—</span>
    return (
      <Tooltip title="点击查看成片">
        <div
          onClick={() => setVideoUrl(url)}
          style={{
            position: 'relative',
            width: 72,
            height: 44,
            borderRadius: 6,
            overflow: 'hidden',
            background: '#000',
            cursor: 'pointer',
            flexShrink: 0,
            margin: '0 auto',
          }}
        >
          <video
            src={`${url}#t=0.1`}
            preload="metadata"
            muted
            playsInline
            style={{ width: '100%', height: '100%', objectFit: 'cover', display: 'block' }}
          />
          <div
            style={{
              position: 'absolute',
              inset: 0,
              display: 'flex',
              alignItems: 'center',
              justifyContent: 'center',
              color: '#fff',
              fontSize: 18,
              background: 'rgba(0, 0, 0, 0.18)',
            }}
          >
            <PlayCircleOutlined />
          </div>
        </div>
      </Tooltip>
    )
  }

  const columns: ColumnsType<MediaRequestItem> = (() => {
    const editable = stage === '待生成'

    const base: ColumnsType<MediaRequestItem> = [
      {
        title: '', key: 'no', width: 48, fixed: 'left', align: 'center',
        render: (_v, _r, idx) => (
          <span style={{ color: '#98a2b3', fontWeight: 600, fontVariantNumeric: 'tabular-nums' }}>
            {(page - 1) * PAGE_SIZE + idx + 1}
          </span>
        ),
        onCell: () => ({
          style: {
            textAlign: 'center', background: '#f7f9fc',
            borderRight: '2px solid #cbd6e6', paddingLeft: 0, paddingRight: 0,
          },
        }),
        onHeaderCell: () => ({
          style: {
            textAlign: 'center', background: '#f7f9fc',
            borderRight: '2px solid #cbd6e6', paddingLeft: 0, paddingRight: 0,
          },
        }),
      },
      {
        title: '单据关联号', dataIndex: 'seq', width: 96,
        render: (v: string) => {
          const i = String(v || '').indexOf('-')
          return i < 0
            ? <span style={{ fontWeight: 700 }}>{v}</span>
            : <span style={{ fontWeight: 700 }}>{String(v).slice(0, i)}<span style={{ color: '#1677ff' }}>-{String(v).slice(i + 1)}</span></span>
        },
      },
      { title: '运营', dataIndex: 'submitter_name', width: 96, render: (v) => v || '-' },
      {
        title: '平台', dataIndex: 'platform', width: 96,
        render: (v) => {
          const m = platformMeta(v)
          return <Tag color={m.color}>{m.label}</Tag>
        },
      },
      {
        title: '商品', dataIndex: 'product_code', width: 230,
        render: (_, r) => (
          <Space size={8} align="center" style={{ width: '100%', justifyContent: 'center' }}>
            {r.product_image
              ? <Image src={r.product_image} width={42} height={42} style={{ objectFit: 'cover', borderRadius: 6 }} preview={false} />
              : <div style={{ width: 42, height: 42, borderRadius: 6, background: '#f5f5f5' }} />}
            <div style={{ minWidth: 0, textAlign: 'center' }}>
              <div style={{ fontWeight: 500 }}>{r.product_code}</div>
              <div style={{ color: '#8c8c8c', fontSize: 12, maxWidth: 150, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }} title={r.product_name}>
                {r.product_name}
              </div>
            </div>
          </Space>
        ),
      },
      {
        title: '目标 SKU', dataIndex: 'platform_items', width: 170,
        render: (_, r) => {
          const list = r.platform_items || []
          if (!list.length) return '-'
          const first = list[0]
          return (
            <Tooltip
              title={list.map((i) => `${platformMeta(i.platform).label} · ${i.store_name || `店铺#${i.store_id}`} · ${i.sku || '-'}`).join('；')}
            >
              <div style={{ textAlign: 'center' }}>
                <div style={{ fontFamily: 'Consolas, Menlo, monospace', fontSize: 12 }}>{first.sku || '-'}</div>
                <div style={{ color: '#8c8c8c', fontSize: 12 }}>
                  {first.store_name || `店铺#${first.store_id}`}{first.site ? ` · ${first.site}` : ''}{list.length > 1 ? ` 等 ${list.length} 个` : ''}
                </div>
              </div>
            </Tooltip>
          )
        },
      },
      {
        title: '需求 / 业务类型', dataIndex: 'demand_type', width: 190,
        render: (_, r) => {
          // 新版图片业务线（V1.1 P1）：展示业务类型标签，无需需求类型（生成内容由工作台策划决定）
          if (r.image_business_type) {
            return (
              <Tag color={IMAGE_BIZ_COLOR[r.image_business_type] || 'default'}>
                {IMAGE_BIZ_LABEL[r.image_business_type] || r.image_business_type}
              </Tag>
            )
          }
          const types = r.demand_type ? [r.demand_type] : (r.demand_types || [])
          if (stage === '待提交') {
            // 行内下拉多选：勾选即静默保存；已选类型直接展示在单元格内
            const sel = r.demand_types || []
            return (
              <Popover
                trigger="click"
                placement="bottomLeft"
                open={dtPopId === r.id}
                onOpenChange={(o) => setDtPopId(o ? r.id : null)}
                content={
                  <div style={{ minWidth: 240, maxHeight: 340, overflowY: 'auto' }}>
                    {DEMAND_TYPES.map((t) => (
                      <div
                        key={t}
                        onClick={() => saveDemands(r, sel.includes(t) ? sel.filter((x) => x !== t) : [...sel, t])}
                        style={{ display: 'flex', alignItems: 'center', gap: 10, padding: '7px 10px', borderRadius: 6, cursor: 'pointer', fontSize: 13 }}
                        onMouseEnter={(e) => { e.currentTarget.style.background = '#f2f6ff' }}
                        onMouseLeave={(e) => { e.currentTarget.style.background = 'transparent' }}
                      >
                        <Checkbox checked={sel.includes(t)} style={{ transform: 'scale(1.2)' }} />
                        <Tag color={DEMAND_COLOR[t] || 'default'} style={{ margin: 0, fontSize: 12, lineHeight: '20px', padding: '0 8px' }}>{t}</Tag>
                      </div>
                    ))}
                    <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', borderTop: '1px solid #f0f0f0', marginTop: 6, paddingTop: 6 }}>
                      <span style={{ color: '#a5adba', fontSize: 12 }}>可多选，勾选即生效</span>
                      <Button type="link" size="small" style={{ padding: 0 }} onClick={() => saveDemands(r, [])}>清空</Button>
                    </div>
                  </div>
                }
              >
                <div
                  style={{
                    display: 'inline-flex', alignItems: 'center', gap: 6, width: 172,
                    minHeight: 30, padding: '2px 8px', background: '#fff',
                    border: '1px solid #d9d9d9', borderRadius: 6, cursor: 'pointer',
                  }}
                  onMouseEnter={(e) => { e.currentTarget.style.borderColor = '#1677ff' }}
                  onMouseLeave={(e) => { e.currentTarget.style.borderColor = '#d9d9d9' }}
                >
                  <div style={{ flex: 1, display: 'flex', flexWrap: 'wrap', gap: 3, overflow: 'hidden', justifyContent: 'center' }}>
                    {sel.length
                      ? sel.map((t) => <Tag key={t} color={DEMAND_COLOR[t] || 'default'} style={{ margin: 0, fontSize: 12, lineHeight: '20px', padding: '0 8px' }}>{t}</Tag>)
                      : <span style={{ color: '#b7bec9', fontSize: 12 }}>请选择需求类型</span>}
                  </div>
                  <DownOutlined style={{ fontSize: 10, color: '#a8b0bd' }} />
                </div>
              </Popover>
            )
          }
          return types.length
            ? <>{types.map((t) => <Tag key={t} color={DEMAND_COLOR[t] || 'default'} style={{ marginBottom: 2 }}>{t}</Tag>)}</>
            : <span style={{ color: '#bfbfbf' }}>未选择</span>
        },
      },
      {
        title: '需求描述', dataIndex: 'description', width: 200,
        render: (_, r) => stage === '待提交'
          ? (
            <Input.TextArea
              key={`${r.id}-${r.description || ''}`}
              defaultValue={r.description || ''}
              placeholder="请填写需求描述（提交前必填）"
              autoSize={{ minRows: 2, maxRows: 4 }}
              style={{ width: 180, fontSize: 12 }}
              onBlur={(e) => saveDesc(r, e.target.value)}
            />
          )
          : (
            <Tooltip title={r.description || ''} placement="topLeft">
              <div style={{ maxHeight: 44, overflow: 'hidden', lineHeight: 1.55, color: r.description ? undefined : '#bfbfbf' }}>{r.description || '—'}</div>
            </Tooltip>
          ),
      },
    ]

    if (['待生成', '已生成', '待确认', '待上传', '已上传'].includes(stage)) {
      base.push({
        title: '提示词 / 方案', dataIndex: 'prompt', width: 280,
        render: (_, r) => editable
          ? (
            <div style={{ display: 'flex', flexDirection: 'column', gap: 4 }}>
              {isImageBizDemand(r.demand_type) ? (
                <>
                  <Input.TextArea
                    key={`${r.id}-tb-${r.gen_options?.title_bullets || ''}`}
                    defaultValue={r.gen_options?.title_bullets || ''}
                    placeholder="填写 Amazon 标题与五点描述文案，点击「生成」后 AI 智能策划使用"
                    autoSize={{ minRows: 2, maxRows: 5 }}
                    style={{ width: 250, fontSize: 12 }}
                    onBlur={(e) => patch(r.id, { gen_options: { ...(r.gen_options || {}), title_bullets: e.target.value } }, '文案已保存')}
                  />
                  {r.demand_type === '普通 A+ 图片' && (
                    <Input.TextArea
                      key={`${r.id}-bn-${r.gen_options?.brand_note || ''}`}
                      defaultValue={r.gen_options?.brand_note || ''}
                      placeholder="填写品牌说明（选填），如品牌调性、视觉规范"
                      autoSize={{ minRows: 1, maxRows: 3 }}
                      style={{ width: 250, fontSize: 12 }}
                      onBlur={(e) => patch(r.id, { gen_options: { ...(r.gen_options || {}), brand_note: e.target.value } }, '品牌说明已保存')}
                    />
                  )}
                </>
              ) : (
                <>
                  <Input.TextArea
                    key={`${r.id}-${r.prompt || ''}`}
                    defaultValue={r.prompt || ''}
                    placeholder={isImageDemand(r.demand_type) ? 'AI生图提示词（选填，也可在 AI生图 页填写）' : '填写/微调视频提示词，或点下方 AI 生成方案'}
                    autoSize={{ minRows: 2, maxRows: 4 }}
                    style={{ width: 250, fontSize: 12 }}
                    onBlur={(e) => savePrompt(r, e.target.value)}
                  />
                  {!isImageDemand(r.demand_type) && (
                    <Space size={4} wrap>
                      <Button
                        size="small" type="link" icon={<BulbOutlined />}
                        loading={planLoadingId === r.id}
                        onClick={() => doGeneratePlan(r)}
                      >
                        {r.plan ? '重新生成方案' : 'AI生成方案'}
                      </Button>
                      {r.plan && (
                        <Button size="small" type="link" onClick={() => setPlanModal({ open: true, plan: r.plan, item: r })}>
                          查看方案
                        </Button>
                      )}
                    </Space>
                  )}
                </>
              )}
            </div>
          )
          : (
            <div>
              {isImageBizDemand(r.demand_type) ? (
                <Tooltip title={r.gen_options?.title_bullets || ''} placement="topLeft">
                  <div style={{ maxHeight: 44, overflow: 'hidden', lineHeight: 1.55, color: r.gen_options?.title_bullets ? undefined : '#bfbfbf' }}>
                    {r.gen_options?.title_bullets || '未填写文案'}
                  </div>
                </Tooltip>
              ) : (
                <>
                  <Tooltip title={r.prompt || ''} placement="topLeft">
                    <div style={{ maxHeight: 44, overflow: 'hidden', lineHeight: 1.55, color: r.prompt ? undefined : '#bfbfbf' }}>{r.prompt || '未填写'}</div>
                  </Tooltip>
                  {r.plan && (
                    <Button size="small" type="link" style={{ paddingInline: 0 }} onClick={() => setPlanModal({ open: true, plan: r.plan, item: r })}>
                      查看方案
                    </Button>
                  )}
                </>
              )}
            </div>
          ),
      })
      base.push({
        title: '参考图', dataIndex: 'ref_images', width: 190,
        render: (_, r) => (
          <div style={{ display: 'flex', flexDirection: 'column', gap: 4, alignItems: 'center' }}>
            <div style={{ display: 'flex', flexWrap: 'wrap', gap: 4, maxWidth: 180, justifyContent: 'center' }}>
              {(r.ref_images || []).map((url) => (
                <div key={url} style={{ position: 'relative' }}>
                  <Image src={url} width={34} height={34} style={{ objectFit: 'cover', borderRadius: 4 }} />
                  {editable && (
                    <Button
                      size="small" type="text" danger icon={<DeleteOutlined />}
                      style={{ position: 'absolute', top: -8, right: -10, width: 18, height: 18 }}
                      onClick={() => removeRefImage(r, url)}
                    />
                  )}
                </div>
              ))}
              {editable && (r.ref_images || []).length < 9 && (
                <TosUpload
                  key={`${r.id}-${(r.ref_images || []).length}`}
                  type="image"
                  placeholder="+ 参考图"
                  onChange={(url) => addRefImage(r, url || '')}
                />
              )}
              {!editable && !(r.ref_images || []).length && <span style={{ color: '#bfbfbf' }}>未上传</span>}
            </div>
            {editable && (
              <Button
                size="small" type="link" icon={<PictureOutlined />} style={{ paddingInline: 0 }}
                onClick={() => openProductPicker(r.product_id, r)}
              >
                从产品图选择
              </Button>
            )}
          </div>
        ),
      })
      base.push({
        title: '参数', dataIndex: 'ratio', width: 210,
        render: (_, r) => {
          // 新版图片业务线（V1.1）：与图片工作台同步的生成参数
          if (isImageBizDemand(r.demand_type)) {
            const opts = r.gen_options || {}
            const isAplus = r.image_business_type === 'aplus_standard'
            const firstSite = (r.platform_items || [])[0]?.site || ''
            const styleLabel = STYLE_PRESETS.find((s) => s.id === (opts.style || 'natural-warm'))?.label || '自然暖调'
            const save = (next: Record<string, unknown>, ok: string) =>
              patch(r.id, { gen_options: { ...opts, ...next } }, ok)
            if (!editable) {
              return (
                <span style={{ fontSize: 12 }}>
                  {isAplus ? `品牌：${opts.brand_name || '未填'}` : `${opts.image_count || 7} 张`}
                  {' · '}{opts.resolution || '2K'}{' · '}{styleLabel}
                  {firstSite ? ` · ${firstSite}` : ''}
                </span>
              )
            }
            return (
              <Space direction="vertical" size={4} style={{ width: 190 }}>
                <Space size={4} align="center">
                  {firstSite && <Tag style={{ margin: 0 }} color="blue">{firstSite}</Tag>}
                  <span style={{ fontSize: 11, color: '#8c8c8c' }}>生图站点</span>
                </Space>
                {isAplus && (
                  <Input
                    size="small"
                    placeholder="品牌名（必填）"
                    defaultValue={opts.brand_name || ''}
                    style={{ width: 190 }}
                    onBlur={(e) => save({ brand_name: e.target.value.trim() }, '品牌名已保存')}
                  />
                )}
                <Space size={4} align="center">
                  {!isAplus && (
                    <>
                      <span style={{ fontSize: 12, color: '#8c8c8c' }}>张数</span>
                      <Select
                        size="small"
                        value={opts.image_count || 7}
                        style={{ width: 62 }}
                        options={Array.from({ length: 10 }, (_, i) => ({ value: i + 1, label: `${i + 1}` }))}
                        onChange={(v) => save({ image_count: Number(v) }, '张数已保存')}
                      />
                    </>
                  )}
                  <Select
                    size="small"
                    value={opts.resolution || '2K'}
                    style={{ width: 64 }}
                    options={[{ value: '2K', label: '2K' }, { value: '4K', label: '4K' }]}
                    onChange={(v) => save({ resolution: v }, '分辨率已保存')}
                  />
                  <Select
                    size="small"
                    value={opts.style || 'natural-warm'}
                    style={{ width: 92 }}
                    options={STYLE_PRESETS.map((s) => ({ value: s.id, label: s.label }))}
                    onChange={(v) => save({ style: v }, '风格已保存')}
                  />
                </Space>
              </Space>
            )
          }
          if (isImageDemand(r.demand_type)) {
            if (!isAplusDemand(r.demand_type)) return <span style={{ color: '#bfbfbf' }}>—</span>
            const opts = r.gen_options || {}
            const layoutIds = opts.aplus_layout_ids || []
            const count = opts.aplus_image_count ?? 1
            const noText = (opts.aplus_text_mode || 'no_text') !== 'with_text'
            const save = (next: Partial<NonNullable<MediaRequestItem['gen_options']>>, ok: string) =>
              patch(r.id, { gen_options: { ...opts, ...next } }, ok)
            if (!editable) {
              return (
                <span style={{ fontSize: 12 }}>
                  {layoutIds.length ? `版式×${layoutIds.length}` : `${count} 张`} · {noText ? '无文字' : '含文字'}
                </span>
              )
            }
            return (
              <Space direction="vertical" size={4} style={{ width: 190 }}>
                <div
                  onClick={() => setAplusPickerItem(r)}
                  style={{
                    display: 'flex', alignItems: 'center', gap: 8, cursor: 'pointer',
                    padding: '6px 8px', borderRadius: 6, width: 190,
                    border: `1px solid ${layoutIds.length ? '#91caff' : '#d9d9d9'}`,
                    background: layoutIds.length ? '#f0f7ff' : '#fafafa',
                  }}
                >
                  <div
                    style={{
                      width: 24, height: 24, borderRadius: 5, flex: '0 0 24px',
                      background: '#e6f4ff', display: 'flex', alignItems: 'center', justifyContent: 'center',
                    }}
                  >
                    <AppstoreOutlined style={{ color: '#1677ff', fontSize: 13 }} />
                  </div>
                  <div style={{ flex: 1, minWidth: 0, textAlign: 'left' }}>
                    <div style={{ fontSize: 12, lineHeight: 1.4 }}>选择版式</div>
                    <div style={{ fontSize: 11, color: '#8c8c8c', lineHeight: 1.4 }}>
                      {layoutIds.length ? `已选 ${layoutIds.length} 个 · 每种一张` : '未选 · 随机官方版式'}
                    </div>
                  </div>
                  <RightOutlined style={{ fontSize: 10, color: '#8c8c8c' }} />
                </div>
                <Space size={6} align="center">
                  <span style={{ fontSize: 12, color: '#8c8c8c' }}>张数</span>
                  <InputNumber
                    size="small"
                    min={1}
                    max={4}
                    value={layoutIds.length || count}
                    disabled={layoutIds.length > 0}
                    onChange={(v) => save({ aplus_image_count: Number(v) || 1 }, '张数已保存')}
                    style={{ width: 60 }}
                  />
                  <span style={{ fontSize: 12, color: '#8c8c8c' }}>无文字</span>
                  <Switch
                    size="small"
                    checked={noText}
                    onChange={(checked) => save({ aplus_text_mode: checked ? 'no_text' : 'with_text' }, '文字模式已保存')}
                  />
                </Space>
              </Space>
            )
          }
          return editable
            ? (
              <Space size={4} align="center" style={{ width: 170 }}>
                <Select size="small" value={r.ratio} style={{ width: 78 }} options={RATIOS.map((v) => ({ value: v, label: v }))}
                  onChange={(v) => patch(r.id, { ratio: v }, '比例已保存')} />
                <Select size="small" value={String(r.duration)} style={{ width: 76 }} options={DURATIONS.map((v) => ({ value: String(v), label: `${v}s` }))}
                  onChange={(v) => patch(r.id, { duration: Number(v) }, '时长已保存')} />
              </Space>
            )
            : <span style={{ fontSize: 12 }}>{r.ratio} · {r.duration}s</span>
        },
      })
    }

    // 参考图由美工在「待生成」阶段上传（主管审核后），待提交不显示参考图列

    if (stage === '待生成') {
      base.push({
        title: '生成状态', dataIndex: 'gen_status', width: 110,
        render: (_, r) => {
          return r.gen_status === '排队中'
            ? <Tag color="cyan">排队中</Tag>
            : r.gen_status === '生成中'
              ? <Tag color="processing">生成中</Tag>
              : r.gen_status === '失败'
                ? <Tag color="error">生成失败</Tag>
                : r.media_url ? <Tag color="success">已生成</Tag> : <Tag>未生成</Tag>
        },
      })
    }

    if (['待生成', '已生成', '待确认', '待上传', '已上传'].includes(stage)) {
      base.push({ title: '生成时间', dataIndex: 'gen_time', width: 150, render: (v) => v || '-' })
    }

    if (stage === '待高清') {
      base.push({
        title: '高清状态', dataIndex: 'hd_status', width: 110,
        render: (_, r) => r.hd_status === '高清中'
          ? <Tag color="processing">高清中</Tag>
          : r.hd_status === '失败'
            ? <Tag color="error">高清失败</Tag>
            : <Tag>待高清</Tag>,
      })
    }

    if (['待高清', '待上传', '已上传'].includes(stage)) {
      base.push({ title: '高清时间', dataIndex: 'hd_time', width: 150, render: (v) => v || '-' })
    }

    if (['已生成', '待确认', '待高清'].includes(stage)) {
      base.push({
        title: '成片', dataIndex: 'media_url', width: 120,
        render: (_, r) => mediaThumb(r.media_url, r),
      })
    }

    // 待上传/已上传只保留一列成片：视频优先生效高清成片，图片用原图
    if (['待上传', '已上传'].includes(stage)) {
      base.push({
        title: '成片', dataIndex: 'hd_url', width: 120,
        render: (_, r) => {
          const isImage = r.media_type === 'image' || isImageDemand(r.demand_type)
          const url = isImage ? mediaUrlsOf(r)[0] : r.hd_url
          if (url) return mediaThumb(url, r)
          return <span style={{ color: '#bfbfbf' }}>—</span>
        },
      })
    }

    if (stage === '待上传' || stage === '已上传') {
      base.push({
        title: '上传状态', dataIndex: 'upload_status', width: 110,
        render: (v) => v === '上传失败'
          ? <Tag color="error">上传失败</Tag>
          : v === '上传排队中' || v === '上传中'
            ? <Tag color="processing">{v}</Tag>
            : v ? <Tag color="success">{v}</Tag> : <Tag>待上传</Tag>,
      })
      base.push({ title: '上传时间', dataIndex: 'upload_time', width: 150, render: (v) => v || '-' })
    }

    base.push({
      // 行内只保留主操作（通过 / 不通过，或当前阶段的主按钮），其余统一收进「更多」，
      // 避免按钮把固定列宽撑破导致表头 / 表体错位
      title: '操作', key: 'ops', width: 190, fixed: 'right',
      render: (_, r) => {
        const primary: React.ReactNode[] = []
        const more: NonNullable<MenuProps['items']> = []

        if (stage === '待提交' && canReport) {
          primary.push(
            <Button key="submit" size="small" type="primary" icon={<SendOutlined />} onClick={() => doSubmit(r.id)}>提交</Button>,
          )
        }
        if (stage === '待生成' && canGenerate) {
          // 新版图片业务线（Listing/普通A+）：跳转图片工作台，携带提报单上下文
          // （media_request_id），工作台载入文案/站点/参数后走已有智能策划与生图路径
          if (isImageBizDemand(r.demand_type)) {
            const isAplusBiz = r.image_business_type === 'aplus_standard'
            primary.push(
              <Tooltip key="gen" title="进入图片工作台：载入文案与参数后 AI 智能策划并生成">
                <Button
                  size="small" type="primary" icon={<ThunderboltOutlined />}
                  onClick={async () => {
                    if (!(r.gen_options?.title_bullets || '').trim()) {
                      message.warning('请先在「提示词/方案」列填写标题与五点描述文案')
                      return
                    }
                    if (isAplusBiz && !(r.gen_options?.brand_name || '').trim()) {
                      message.warning('普通 A+ 需要先在「参数」列填写品牌名（必填）')
                      return
                    }
                    try {
                      // 先置「生成中」再跳转：媒体中心立即显示进行中，并防止重复发起
                      await mediaRequestApi.workbenchCallback(r.id, 'start')
                      window.location.href = `/image-workbench?media_request_id=${r.id}`
                    } catch (e: any) {
                      message.error(errText(e))
                    }
                  }}
                >
                  {r.gen_status === '失败' ? '重新生成' : '生成'}
                </Button>
              </Tooltip>,
            )
          } else {
            // 图片类 / 视频类统一用「生成」按钮：图片走 AI生图，视频走 AI视频
            const busy = r.gen_status === '生成中' || r.gen_status === '排队中'
            const isImg = isImageDemand(r.demand_type)
            primary.push(
              <Tooltip
                key="gen"
                title={isImg ? '按需求类型 + 参考图调用 AI 生图，完成后自动进入「已生成」' : undefined}
              >
                <Button
                  size="small" type="primary" icon={<ThunderboltOutlined />}
                  loading={busy} disabled={busy} onClick={() => (isImg ? doGenerateImage(r.id) : doGenerate(r.id))}
                >
                  {r.gen_status === '排队中' ? '排队中…' : busy ? '生成中…' : r.gen_status === '失败' ? '重新生成' : '生成'}
                </Button>
              </Tooltip>,
            )
          }
        }
        if (stage === '已生成' && canReview) {
          primary.push(
            <Button key="pass" size="small" type="primary" icon={<CheckCircleOutlined />} onClick={() => doGenReview(r.id, true)}>通过</Button>,
            <Button key="reject" size="small" danger onClick={() => askReason('成片审核不通过（退回待生成）', (reason) => doGenReview(r.id, false, reason))}>不通过</Button>,
          )
        }
        if (stage === '待确认' && canReview) {
          primary.push(
            <Button key="pass" size="small" type="primary" icon={<CheckCircleOutlined />} onClick={() => doConfirm(r.id, true)}>通过</Button>,
            <Button key="reject" size="small" danger onClick={() => askReason('运营驳回（退回待生成）', (reason) => doConfirm(r.id, false, reason))}>不通过</Button>,
          )
        }
        if (stage === '待高清' && canGenerate) {
          const hdBusy = r.hd_status === '高清中'
          primary.push(
            <Tooltip key="hd" title={r.media_url ? '' : '缺少成片地址，无法提交高清'}>
              <Button
                size="small" type="primary" icon={<ThunderboltOutlined />}
                loading={hdBusy} disabled={hdBusy || !r.media_url}
                onClick={() => openHdModal([r.id], r.product_name || `单据 #${r.id}`)}
              >
                {hdBusy ? '高清中…' : r.hd_status === '失败' ? '重新高清' : '提交高清'}
              </Button>
            </Tooltip>,
          )
        }
        if (stage === '待上传' && canUpload) {
          const bound = r.bind_status === '已通过'
          const queued = r.upload_status === '上传排队中'
          const running = r.upload_status === '上传中'
          primary.push(
            <Tooltip key="upload" title={queued ? '已提交上传、排队等待 RPA 处理' : running ? 'RPA 正在上传中，完成后自动进入已上传' : bound ? '' : '成片尚未绑定到产品（自动绑定失败），点「上传」会先重试绑定'}>
              <Button
                size="small" type="primary" icon={<CloudUploadOutlined />}
                disabled={queued || running} onClick={() => doUpload(r.id)}
              >
                {queued ? '排队中…' : running ? '上传中…' : r.upload_status === '上传失败' ? '重新上传' : '上传'}
              </Button>
            </Tooltip>,
          )
        }

        // 「更多」：日志 / 详情 / 取消或删除
        more.push(
          { key: 'log', label: '日志', onClick: () => openLog(r.id) },
          { key: 'detail', label: '详情', onClick: () => openDetail(r.id) },
        )
        if (stage === '待提交' && canReport) {
          more.push(
            { type: 'divider' },
            {
              key: 'cancel', danger: true, label: '取消',
              onClick: () => {
                Modal.confirm({
                  title: '取消这条提报？',
                  content: '取消后单据将被删除，不可恢复',
                  okText: '取消单据',
                  cancelText: '返回',
                  okButtonProps: { danger: true },
                  onOk: () => doCancel(r.id),
                })
              },
            },
          )
        } else if (stage !== '待提交' && canDelete) {
          // 待提交已有「取消」（同为软删）；其余页签统一提供「删除」
          more.push(
            { type: 'divider' },
            {
              key: 'delete', danger: true, label: '删除',
              onClick: () => {
                Modal.confirm({
                  title: '删除这条单据？',
                  content: '删除后单据不可恢复',
                  okText: '删除',
                  cancelText: '返回',
                  okButtonProps: { danger: true },
                  onOk: () => doDelete(r.id),
                })
              },
            },
          )
        }

        return (
          <div style={{ display: 'flex', gap: 4, justifyContent: 'center', alignItems: 'center', whiteSpace: 'nowrap' }}>
            {primary}
            {more.length > 0 && (
              <Dropdown menu={{ items: more }} trigger={['click']} placement="bottomRight">
                <Button size="small" icon={<MoreOutlined />} />
              </Dropdown>
            )}
          </div>
        )
      },
    })

    // 所有列名列头与单元格内容统一居中；操作列减小内边距保证按钮完整
    return base.map((col) => ({
      ...col,
      align: 'center' as const,
      onHeaderCell: () => ({ style: { textAlign: 'center' as const } }),
      onCell: col.key === 'ops'
        ? () => ({ style: { textAlign: 'center' as const, padding: '4px 6px' } })
        : () => ({ style: { textAlign: 'center' as const } }),
    }))
  })()

  // ===== 批量按钮 =====
  const batchActions = useMemo(() => {
    const list: { label: string; type?: 'primary' | 'default'; danger?: boolean; onClick: () => void }[] = []
    if (!selectedRowKeys.length) return list
    if (stage === '待提交' && canReport) {
      list.push({ label: '批量提交', type: 'primary', onClick: () => runBatch('批量提交', async (id) => { await mediaRequestApi.submit(id) }) })
    }
    if (stage === '待生成' && canGenerate) {
      list.push({
        label: '批量生成', type: 'primary',
        onClick: () => {
          // 排队中 / 生成中的单据自动跳过（后端也会拦截重复提交，前端直接跳过避免误报失败）
          const sel = items.filter((i) => selectedRowKeys.includes(i.id))
          const busy = sel.filter((i) => i.gen_status === '生成中' || i.gen_status === '排队中')
          const ids = sel.filter((i) => i.gen_status !== '生成中' && i.gen_status !== '排队中').map((i) => i.id)
          if (!ids.length) { message.warning('所选单据全部正在生成/排队中，无需重复提交'); return }
          if (busy.length) message.info(`已自动跳过 ${busy.length} 条生成中/排队中的单据`)
          runBatch('批量生成', async (id) => {
            // 图片类走 AI 生图（不要求视频提示词），视频类走 AI 视频
            const row = items.find((i) => i.id === id)
            if (row && isImageDemand(row.demand_type)) await mediaRequestApi.generateImage(id)
            else await mediaRequestApi.generate(id)
          }, ids)
        },
      })
    }
    if (stage === '已生成' && canReview) {
      list.push({ label: '批量通过', type: 'primary', onClick: () => runBatch('批量成片审核通过', async (id) => { await mediaRequestApi.genReview(id, { passed: true }) }) })
      list.push({
        label: '批量不通过', danger: true,
        onClick: () => askReason('批量成片审核不通过（退回待生成）', (reason) => runBatch('批量成片审核不通过', async (id) => { await mediaRequestApi.genReview(id, { passed: false, reason }) })),
      })
    }
    if (stage === '待确认' && canReview) {
      list.push({ label: '批量确认', type: 'primary', onClick: () => runBatch('批量二次审核通过', async (id) => { await mediaRequestApi.confirm(id, { passed: true }) }) })
      list.push({
        label: '批量驳回', danger: true,
        onClick: () => askReason('批量运营驳回（退回待生成）', (reason) => runBatch('批量运营驳回', async (id) => { await mediaRequestApi.confirm(id, { passed: false, reason }) })),
      })
    }
    if (stage === '待高清' && canGenerate) {
      list.push({
        label: '批量高清', type: 'primary',
        onClick: () => openHdModal(
          items.filter((i) => selectedRowKeys.includes(i.id)).map((i) => i.id),
          `${selectedRowKeys.length} 条单据`,
        ),
      })
    }
    if (stage === '待上传' && canUpload) {
      list.push({ label: '批量上传', type: 'primary', onClick: () => runBatchUpload() })
    }
    return list
  }, [stage, selectedRowKeys, canReport, canReview, canGenerate, canUpload, load, items])

  if (!canReport && !canReview && !canGenerate && !canUpload && !canDelete) {
    return (
      <div style={{ padding: 24 }}>
        <Alert type="warning" showIcon message="无权限" description="需要「媒体任务中心」相关权限（提报/生成/审批/上传/删除）或「产品编辑」权限才能使用媒体任务流转。" />
      </div>
    )
  }

  return (
    <div
      style={{
        // MainLayout：Header 56 + Content 上边距 16，页面根高度直接锁定到视口剩余高度，
        // 不依赖父级百分比高度链（避免表格只占内容高度、下方留白）
        padding: 24, height: 'calc(100vh - 72px)', minHeight: 0,
        overflow: 'hidden', boxSizing: 'border-box',
        display: 'flex', flexDirection: 'column', gap: 16,
      }}
    >
      <Card
        size="small"
        style={{ flexShrink: 0 }}
        title={<Space><VideoCameraOutlined /> 媒体任务中心</Space>}
        extra={<span style={{ color: '#8c8c8c', fontSize: 12 }}>运营提报 → 美工生成 → 成片审核 → 运营二次审核 → 高清 → 自动绑定产品 → 平台上传</span>}
      >
        <Alert type="info" showIcon message={STAGE_HINT[stage]} />
      </Card>

      <Card
        size="small"
        style={{ flex: 1, minHeight: 0, display: 'flex', flexDirection: 'column' }}
        styles={{
          body: {
            flex: 1, minHeight: 0, paddingTop: 8, overflow: 'hidden',
            display: 'flex', flexDirection: 'column',
          },
        }}
      >
        {/* key 随各阶段数量变化：计数加载后重渲染页签条，修复动态标签导致的下划线错位 */}
        <Tabs
          key={STAGES.map((s) => counts[s] || 0).join('-')}
          style={{ flexShrink: 0 }}
          activeKey={stage}
          onChange={(key) => {
            if (key === stage) return
            // 立即清空旧页签列表：新页签数据返回前不显示上一页签的行，避免列/计数错位
            setItems([])
            setTotal(0)
            setStage(key as MediaStage)
            setPage(1)
          }}
          items={STAGES.map((s) => ({ key: s, label: `${s}${counts[s] ? ` (${counts[s]})` : ''}` }))}
        />

        <div style={{ display: 'flex', flexWrap: 'wrap', gap: 10, alignItems: 'center', marginBottom: 12, flexShrink: 0 }}>
          {stage === '待提交' && canReport && (
            <Button type="primary" icon={<PlusOutlined />} onClick={() => openCreate()}>
              新增提报
            </Button>
          )}
          {batchActions.map((b) => (
            <Button key={b.label} type={b.type} danger={b.danger} loading={batchLoading} onClick={b.onClick}>{b.label}</Button>
          ))}
          <span style={{ color: selectedRowKeys.length ? '#1677ff' : '#bfbfbf', fontSize: 12 }}>
            {selectedRowKeys.length ? `已选 ${selectedRowKeys.length} 条` : '勾选后可批量操作'}
          </span>
          <div style={{ marginLeft: 'auto', display: 'flex', gap: 8, flexWrap: 'wrap' }}>
            <Input
              allowClear placeholder="运营"
              style={{ width: 120 }}
              value={filterInput.op}
              onChange={(e) => setFilterInput((f) => ({ ...f, op: e.target.value }))}
              onPressEnter={() => { setPage(1); setFilters((f) => ({ ...f, op: filterInput.op })) }}
            />
            <Select
              allowClear placeholder="平台" style={{ width: 110 }}
              value={filters.platform}
              options={[{ value: 'amazon', label: 'Amazon' }, { value: 'ozon', label: 'Ozon' }]}
              onChange={(v) => { setPage(1); setFilters((f) => ({ ...f, platform: v })) }}
            />
            <Input.Search
              allowClear placeholder="编码 / 品名 / 单据号"
              style={{ width: 200 }}
              value={filterInput.keyword}
              onChange={(e) => setFilterInput((f) => ({ ...f, keyword: e.target.value }))}
              onSearch={(v) => { setPage(1); setFilters((f) => ({ ...f, keyword: v })) }}
            />
            <Button icon={<ReloadOutlined />} onClick={() => { setFilterInput({ op: '', keyword: '' }); setFilters({ op: '', keyword: '' }); setPage(1); load() }}>刷新</Button>
          </div>
        </div>

        <div
          ref={tableWrapRef}
          className={`media-task-table${items.length ? '' : ' is-empty'}`}
          style={{
            flex: 1, minHeight: 0, overflow: 'hidden',
            ...({ '--media-table-body-height': `${tableBodyHeight}px` } as React.CSSProperties),
          }}
        >
          <Table<MediaRequestItem>
            rowKey="id"
            size="small"
            loading={loading}
            columns={columns}
            dataSource={items}
            scroll={{ x: stage === '待提交' ? 1964 : 2194, y: tableBodyHeight }}
            rowSelection={stage === '已上传' ? undefined : {
              selectedRowKeys,
              onChange: setSelectedRowKeys,
              preserveSelectedRowKeys: true,
            }}
            pagination={{
              current: page,
              pageSize: PAGE_SIZE,
              total,
              showSizeChanger: false,
              showTotal: (t) => `共 ${t} 条`,
              onChange: (p) => setPage(p),
            }}
            locale={{ emptyText: <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="该阶段暂无单据" /> }}
          />
        </div>
      </Card>

      {/* ===== 新增提报（按产品分组，展开勾选店铺/SKU；需求添加后逐条填写） ===== */}
      <Modal
        open={createOpen}
        title={<span>新增提报<span style={{ color: '#8c8c8c', fontSize: 12, fontWeight: 400, marginLeft: 10 }}>展开产品勾选店铺/SKU；已有素材选填——上传后自动绑定产品直接进「待上传」，不上传则加入「待提交」走生成流程</span></span>}
        width={1000} centered bodyStyle={MODAL_BODY_STYLE}
        okText="确认添加"
        cancelText="取消"
        confirmLoading={creating}
        onCancel={() => setCreateOpen(false)}
        onOk={handleCreate}
        destroyOnClose
      >
        <div style={{ display: 'flex', gap: 8, marginBottom: 10, flexWrap: 'wrap' }}>
          <Input
            allowClear placeholder="筛选产品编码 / 品名 / SKU"
            style={{ width: 240 }}
            value={skuKeywordInput}
            onChange={(e) => setSkuKeywordInput(e.target.value)}
            onPressEnter={() => loadSkus(1, skuKeywordInput.trim(), skuPlatform)}
          />
          <Select
            allowClear placeholder="平台" style={{ width: 120 }}
            value={skuPlatform}
            options={[{ value: 'amazon', label: 'Amazon' }, { value: 'ozon', label: 'Ozon' }]}
            onChange={(v) => { setSkuPlatform(v); loadSkus(1, skuKeywordInput.trim(), v) }}
          />
          <Button onClick={() => loadSkus(1, skuKeywordInput.trim(), skuPlatform)}>查询</Button>
        </div>

        <Table
          rowKey="product_id"
          size="small"
          loading={skuLoading}
          dataSource={skuGroups}
          pagination={false}
          scroll={{ y: 340 }}
          expandable={{
            expandedRowRender: (group) => (
              <Table
                rowKey={skuKeyOf}
                size="small"
                showHeader={false}
                pagination={false}
                dataSource={group.entries}
                columns={[
                  {
                    title: '', key: 'ck', width: 44,
                    render: (_, e) => <Checkbox checked={!!skuSelected[skuKeyOf(e)]} onChange={() => toggleSku(e)} />,
                  },
                  { title: 'SKU', dataIndex: 'sku', width: 190, render: (v) => <span style={{ fontFamily: 'Consolas, Menlo, monospace', fontSize: 12 }}>{v}</span> },
                  { title: 'ASIN', dataIndex: 'asin', width: 130, render: (v) => v ? <span style={{ fontFamily: 'Consolas, Menlo, monospace', fontSize: 12 }}>{v}</span> : '-' },
                  { title: '店铺', dataIndex: 'store_name', width: 150, ellipsis: true },
                  { title: '站点', dataIndex: 'site', width: 110, render: (v) => v ? <Tag>{v}</Tag> : '-' },
                  { title: '平台', dataIndex: 'platform', width: 100, render: (v) => <Tag color={platformMeta(v).color}>{platformMeta(v).label}</Tag> },
                  {
                    title: '状态', key: 'st', width: 110,
                    render: (_, e) => e.usable
                      ? <Tag color="green">可上传</Tag>
                      : <Tooltip title={e.unusable_reason}><Tag color="error">{e.unusable_reason || '不可上传'}</Tag></Tooltip>,
                  },
                ]}
              />
            ),
            rowExpandable: (group) => group.entries.length > 0,
          }}
          columns={[
            {
              title: '', key: 'ck', width: 44,
              render: (_, g) => {
                const usableN = groupUsableCount(g)
                const selN = groupSelCount(g)
                return (
                  <Checkbox
                    checked={usableN > 0 && selN === usableN}
                    indeterminate={selN > 0 && selN < usableN}
                    disabled={usableN === 0}
                    onChange={(e) => toggleGroup(g, e.target.checked)}
                  />
                )
              },
            },
            {
              title: '产品图片', key: 'img', width: 90,
              render: (_, g) => (
                <div style={{ display: 'flex', alignItems: 'center' }}>
                  {g.product_image
                    ? <Image src={g.product_image} width={42} height={42} style={{ objectFit: 'cover', borderRadius: 6, display: 'block' }} preview={false} />
                    : <div style={{ width: 42, height: 42, borderRadius: 6, background: '#f5f5f5', flex: 'none' }} />}
                </div>
              ),
            },
            {
              title: '产品编码 / 品名', key: 'product', width: 230,
              render: (_, g) => (
                <div style={{ minWidth: 0 }}>
                  <div style={{ fontWeight: 500, whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis' }} title={g.product_code}>{g.product_code}</div>
                  <div style={{ color: '#8c8c8c', fontSize: 12, whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis' }} title={g.product_name}>{g.product_name}</div>
                </div>
              ),
            },
            {
              title: 'SKU', key: 'sku', width: 200,
              render: (_, g) => {
                const selN = groupSelCount(g)
                return selN > 0
                  ? <span style={{ color: '#1677ff', fontWeight: 600 }}>已选 {selN} / {g.entries.length} 个</span>
                  : <span style={{ color: '#8c8c8c' }}>共 {g.entries.length} 个，展开选择</span>
              },
            },
            {
              title: '平台', key: 'plat', width: 140,
              render: (_, g) => {
                const plats = Array.from(new Set(g.entries.map((e) => e.platform)))
                return <>{plats.map((p) => <Tag key={p} color={platformMeta(p).color}>{platformMeta(p).label}</Tag>)}</>
              },
            },
            {
              title: '状态', key: 'st', width: 130,
              render: (_, g) => {
                const usableN = groupUsableCount(g)
                if (usableN === 0) return <Tag color="error">不可上传</Tag>
                if (usableN < g.entries.length) return <Tag color="warning">部分可上传</Tag>
                return <Tag color="green">可上传</Tag>
              },
            },
          ]}
          locale={{ emptyText: <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="无匹配商品" /> }}
        />
        <div style={{ marginTop: 8, display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
          <span style={{ color: '#1677ff', fontWeight: 600, fontSize: 13 }}>
            已选 {Object.keys(skuSelected).length} 个 SKU · {new Set(Object.values(skuSelected).map((e) => e.product_id)).size} 个产品
          </span>
          <span style={{ color: '#8c8c8c', fontSize: 12 }}>共 {skuTotal} 个产品 · 每页 10 个</span>
        </div>
        <div style={{ margin: '8px 0 0', display: 'flex', justifyContent: 'center' }}>
          <Pagination
            size="small" current={skuPage} pageSize={10} total={skuTotal}
            showSizeChanger={false} onChange={(p) => loadSkus(p, skuKeyword, skuPlatform, true)}
          />
        </div>

        <div style={{ marginTop: 16, border: '1px solid #f0f0f0', borderRadius: 8, padding: '12px 16px' }}>
          <div style={{ fontWeight: 600, marginBottom: 8 }}>
            已有素材<span style={{ color: '#8c8c8c', fontSize: 12, fontWeight: 400, marginLeft: 8 }}>选填，多个产品共用同一素材会各建一条单据</span>
          </div>
          <Space align="center" style={{ marginBottom: 8 }} wrap>
            <Radio.Group
              size="small" value={extKind}
              onChange={(e) => { setExtKind(e.target.value); setExtUrl(undefined) }}
            >
              <Radio.Button value="video">视频</Radio.Button>
              <Radio.Button value="image">图片</Radio.Button>
            </Radio.Group>
            {extKind === 'image' && (
              <Radio.Group
                size="small" value={extStyle}
                onChange={(e) => setExtStyle(e.target.value)}
                options={[
                  { value: '主图', label: '主图' },
                  { value: '附图', label: '附图' },
                  { value: 'A+', label: 'A+' },
                ]}
                optionType="button"
              />
            )}
            <span style={{ color: '#8c8c8c', fontSize: 12 }}>
              上传后跳过生成/高清，自动绑定产品直接进入「待上传」
            </span>
          </Space>
          <TosUpload type={extKind} value={extUrl} onChange={(v) => setExtUrl(v)} />
        </div>
      </Modal>

      {/* ===== 日志 ===== */}
      <Modal open={!!logItem} title={`操作日志${logItem ? ` · 单据 ${logItem.seq}` : ''}`} footer={null} width={620} centered bodyStyle={MODAL_BODY_STYLE} onCancel={() => setLogItem(null)}>
        {logItem?.logs?.length
          ? (
            <Timeline
              style={{ paddingTop: 8 }}
              items={logItem.logs.map((l) => ({
                children: (
                  <div>
                    <div style={{ color: '#8c8c8c', fontSize: 12 }}>
                      {l.created_at} · 操作人：<span style={{ color: '#1677ff', fontWeight: 600 }}>{l.actor_name || '系统'}</span>
                    </div>
                    <div style={{ fontWeight: 600 }}>{l.action}</div>
                    <div style={{ color: '#595959', fontSize: 12 }}>{l.note}</div>
                  </div>
                ),
              }))}
            />
          )
          : <Empty description="暂无操作记录" />}
      </Modal>

      {/* ===== 详情 ===== */}
      <Modal
        open={!!detailItem || detailLoading}
        title={`单据详情${detailItem ? ` · ${detailItem.seq}` : ''}`}
        footer={null}
        width={1040} centered bodyStyle={MODAL_BODY_STYLE}
        onCancel={() => setDetailItem(null)}
      >
        {detailLoading && <div style={{ textAlign: 'center', padding: 40 }}><Spin /></div>}
        {detailItem && (
          <Space direction="vertical" size={14} style={{ width: '100%' }}>
            <div style={{ overflowX: 'auto' }}>
              <Descriptions size="small" column={2} bordered labelStyle={{ width: 96, whiteSpace: 'nowrap' }}>
                <Descriptions.Item label="单据关联号" contentStyle={NW}>{detailItem.seq}</Descriptions.Item>
                <Descriptions.Item label="当前阶段" contentStyle={NW}><Tag color="blue">{detailItem.stage}</Tag></Descriptions.Item>
                <Descriptions.Item label="产品编码" contentStyle={NW}>{detailItem.product_code}</Descriptions.Item>
                <Descriptions.Item label="产品名称" contentStyle={NW}>{detailItem.product_name}</Descriptions.Item>
                <Descriptions.Item label="运营" contentStyle={NW}>{detailItem.submitter_name || '-'}</Descriptions.Item>
                <Descriptions.Item label="提交时间" contentStyle={NW}>{detailItem.submit_time || '-'}</Descriptions.Item>
                <Descriptions.Item label={detailItem.image_business_type ? '业务类型' : '需求类型'} span={2} contentStyle={NW}>
                  {detailItem.image_business_type
                    ? <Tag color={IMAGE_BIZ_COLOR[detailItem.image_business_type]}>{IMAGE_BIZ_LABEL[detailItem.image_business_type] || detailItem.image_business_type}</Tag>
                    : (detailItem.demand_type ? [detailItem.demand_type] : detailItem.demand_types).map((t) => <Tag key={t} color={DEMAND_COLOR[t]}>{t}</Tag>)}
                </Descriptions.Item>
                <Descriptions.Item label="需求描述" span={2}>{detailItem.description || '—'}</Descriptions.Item>
                <Descriptions.Item label="提示词" span={2}>{detailItem.prompt || '—'}</Descriptions.Item>
                {/* 视频参数在审核拆单后才生效；已有素材单显示素材信息；未选需求类型 / 图片类不显示 */}
                <Descriptions.Item label="视频参数" span={2} contentStyle={NW}>
                  {detailItem.media_type === 'image'
                    ? `已有图片素材${detailItem.media_style ? `（${detailItem.media_style}）` : ''}`
                    : detailItem.media_type === 'video'
                      ? '已有视频素材'
                      : detailItem.demand_type && !isImageDemand(detailItem.demand_type)
                        ? `${detailItem.ratio} · ${detailItem.duration}s`
                        : '—'}
                </Descriptions.Item>
                <Descriptions.Item label="生成时间" contentStyle={NW}>{detailItem.gen_time || '-'}</Descriptions.Item>
                {(detailItem.upload_status || detailItem.upload_time) && (
                  <Descriptions.Item label="上传状态" contentStyle={NW}>
                    <Tag color={detailItem.upload_status === '上传失败' ? 'error' : ['上传排队中', '上传中'].includes(detailItem.upload_status || '') ? 'processing' : 'success'}>
                      {detailItem.upload_status || '已完成'}
                    </Tag>
                  </Descriptions.Item>
                )}
                <Descriptions.Item label="上传时间" contentStyle={NW}>{detailItem.upload_time || '-'}</Descriptions.Item>
                <Descriptions.Item label="高清状态" contentStyle={NW}>
                  {detailItem.hd_status === '高清中' ? '高清中' : detailItem.hd_status === '失败' ? '高清失败' : detailItem.hd_url ? '已完成' : '-'}
                </Descriptions.Item>
                <Descriptions.Item label="高清时间" contentStyle={NW}>{detailItem.hd_time || '-'}</Descriptions.Item>
                <Descriptions.Item label="绑定状态" contentStyle={NW}>
                  {detailItem.bind_status === '审核中' ? '审核中' : detailItem.bind_status === '已通过' ? '已通过' : detailItem.bind_status === '已拒绝' ? '已拒绝' : '-'}
                </Descriptions.Item>
                <Descriptions.Item label="绑定申请" contentStyle={NW}>{detailItem.binding_request_id ? `#${detailItem.binding_request_id}` : '-'}</Descriptions.Item>
              </Descriptions>
            </div>

            {detailItem.plan && (
              <div>
                <div style={{ fontWeight: 600, marginBottom: 6 }}>视频方案</div>
                <div style={{ background: '#fafafa', border: '1px solid #f0f0f0', borderRadius: 8, padding: 12, display: 'flex', alignItems: 'center', gap: 10, flexWrap: 'wrap' }}>
                  <span style={{ fontWeight: 500 }}>{detailItem.plan.concept_title}</span>
                  <Tag color={DEMAND_COLOR[detailItem.plan.video_type || ''] || 'default'}>{detailItem.plan.video_type}</Tag>
                  <span style={{ color: '#8c8c8c', fontSize: 12 }}>
                    {detailItem.plan.duration}s · {detailItem.plan.ratio} · 分镜 {(detailItem.plan.storyboard || []).length} 个镜头
                  </span>
                  <Button size="small" type="link" onClick={() => setPlanModal({ open: true, plan: detailItem.plan, item: detailItem })}>
                    查看完整方案
                  </Button>
                </div>
              </div>
            )}

            <div>
              <div style={{ fontWeight: 600, marginBottom: 6 }}>目标平台 SKU</div>
              <Table
                size="small" rowKey={(r) => `${r.pp_id}_${r.store_id}`} pagination={false}
                dataSource={detailItem.platform_items || []}
                scroll={{ x: 'max-content' }}
                columns={[
                  { title: '平台', dataIndex: 'platform', onCell: nwCell, render: (v) => <Tag color={platformMeta(v).color}>{platformMeta(v).label}</Tag> },
                  { title: '店铺', dataIndex: 'store_name', onCell: nwCell },
                  { title: '站点', dataIndex: 'site', onCell: nwCell },
                  { title: 'SKU / 货号', dataIndex: 'sku', onCell: nwCell },
                  { title: 'ASIN', dataIndex: 'asin', onCell: nwCell, render: (v) => v || '-' },
                ]}
              />
            </div>

            {detailItem.ref_images?.length > 0 && (
              <div>
                <div style={{ fontWeight: 600, marginBottom: 6 }}>参考图</div>
                <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap' }}>
                  {detailItem.ref_images.map((u) => <Image key={u} src={u} width={64} height={64} style={{ objectFit: 'cover', borderRadius: 6 }} />)}
                </div>
              </div>
            )}

            {(() => {
              const urls = mediaUrlsOf(detailItem)
              if (!urls.length) return null
              const isImage = detailItem.media_type === 'image' || isImageDemand(detailItem.demand_type)
              return (
                <div>
                  <div style={{ fontWeight: 600, marginBottom: 6 }}>
                    成片{isImage && urls.length > 1 ? `（${urls.length} 张）` : ''}
                  </div>
                  {isImage ? (
                    <Image.PreviewGroup>
                      <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap' }}>
                        {urls.map((u) => (
                          <Image
                            key={u}
                            src={u}
                            width={160}
                            height={120}
                            style={{ objectFit: 'cover', borderRadius: 6, cursor: 'pointer' }}
                          />
                        ))}
                      </div>
                    </Image.PreviewGroup>
                  ) : (
                    <video src={urls[0]} controls style={{ width: 360, maxWidth: '100%', borderRadius: 8, background: '#000' }} />
                  )}
                </div>
              )
            })()}

            {detailItem.hd_url && (
              <div>
                <div style={{ fontWeight: 600, marginBottom: 6 }}>高清成片</div>
                <video src={detailItem.hd_url} controls style={{ width: 360, maxWidth: '100%', borderRadius: 8, background: '#000' }} />
              </div>
            )}

            {detailItem.upload_result && (
              <div>
                <div style={{ fontWeight: 600, marginBottom: 6 }}>上传结果</div>
                <pre style={{ background: '#fafafa', border: '1px solid #f0f0f0', borderRadius: 6, padding: 10, maxHeight: 220, overflow: 'auto', fontSize: 12 }}>
                  {JSON.stringify(detailItem.upload_result, null, 2)}
                </pre>
              </div>
            )}
          </Space>
        )}
      </Modal>

      {/* ===== 成片预览（视频 / AI图片） ===== */}
      <Modal open={!!videoUrl} footer={null} width={720} centered bodyStyle={MODAL_BODY_STYLE} destroyOnClose onCancel={() => setVideoUrl(null)}>
        {videoUrl && (
          /\.(jpg|jpeg|png|gif|webp|bmp)(\?|$)/i.test(videoUrl)
            ? <Image src={videoUrl} width="100%" style={{ borderRadius: 8 }} />
            : <video src={videoUrl} controls autoPlay style={{ width: '100%', borderRadius: 8, background: '#000' }} />
        )}
      </Modal>

      {/* ===== 视频方案 ===== */}
      <Modal
        open={planModal.open}
        title={`视频方案${planModal.plan ? ` · ${planModal.plan.concept_title}` : ''}`}
        width={860} centered bodyStyle={MODAL_BODY_STYLE}
        footer={null}
        onCancel={() => setPlanModal({ open: false })}
      >
        {planModal.plan ? (
          <Space direction="vertical" size={14} style={{ width: '100%' }}>
            <Descriptions size="small" column={2} bordered>
              <Descriptions.Item label="方案名称">{planModal.plan.concept_title}</Descriptions.Item>
              <Descriptions.Item label="视频类型">{planModal.plan.video_type || '-'}</Descriptions.Item>
              <Descriptions.Item label="时长 / 比例">{planModal.plan.duration}s · {planModal.plan.ratio}</Descriptions.Item>
              <Descriptions.Item label="口播语言">{planModal.plan.video_type === '产品展示' ? '无口播' : (planModal.plan.language || '英语')}</Descriptions.Item>
              <Descriptions.Item label="生成时间" span={2}>{planModal.plan.generated_at || '-'}</Descriptions.Item>
            </Descriptions>
            {(planModal.plan.story || planModal.plan.character || planModal.plan.environment || planModal.plan.music) && (
              <div style={{ background: '#fafafa', border: '1px solid #f0f0f0', borderRadius: 8, padding: 12, fontSize: 12.5, lineHeight: 1.8 }}>
                {planModal.plan.story && <div><b>情节：</b>{planModal.plan.story}</div>}
                {planModal.plan.character && <div><b>模特：</b>{planModal.plan.character}</div>}
                {planModal.plan.environment && <div><b>环境：</b>{planModal.plan.environment}</div>}
                {planModal.plan.music && <div><b>音乐：</b>{planModal.plan.music}</div>}
              </div>
            )}
            <Table
              size="small"
              pagination={false}
              rowKey={(_, idx) => String(idx)}
              dataSource={planModal.plan.storyboard || []}
              columns={[
                { title: '镜头', width: 62, render: (_v, _r, idx) => idx + 1 },
                { title: '时间码', dataIndex: 'timestamp', width: 110 },
                { title: '画面内容', dataIndex: 'description' },
                ...(planModal.plan.video_type === '产品展示'
                  ? []
                  : [{ title: '口播台词', dataIndex: 'voiceover' }]),
              ]}
            />
            <Alert
              type="info"
              showIcon
              message="每次只生成 1 套方案，不再提供多套选择；口播带货包含分镜与口播台词，产品展示仅画面分镜。"
            />
          </Space>
        ) : <Empty description="暂无方案" />}
      </Modal>

      {/* ===== 高清放大（待高清 → Topaz 超分）：与 AI 创作中心「视频高清放大」同款 ===== */}
      <Modal
        open={!!hdModal}
        title="视频高清放大"
        okText="提交任务"
        cancelText="取消"
        centered
        width={480}
        confirmLoading={batchLoading}
        onOk={submitHdModal}
        onCancel={() => setHdModal(null)}
      >
        {hdModal && (() => {
          const row = hdModal.ids.length === 1 ? items.find((i) => i.id === hdModal.ids[0]) : null
          const res = row ? hdSourceRes(row.ratio, row.resolution) : null
          const optionItem = row || items.find((i) => i.id === hdModal.ids[0])
          const options = optionItem ? hdTierOptions(optionItem.ratio, optionItem.resolution) : []
          const selOpt = options[hdModal.tierIdx]
          return (
            <>
              <div style={{ marginBottom: 12 }}><Text strong>品名：</Text><Text>{hdModal.label}</Text></div>
              {res ? (
                <div style={{ marginBottom: 8 }}>
                  <Text strong>当前分辨率：</Text>
                  <Text>{res.w}×{res.h}（{hdFormatMp(res.w, res.h)}）</Text>
                </div>
              ) : (
                <div style={{ marginBottom: 8 }}><Text type="secondary">批量提交：按各单据成片参数分别计算</Text></div>
              )}
              <div style={{ border: '1px solid #f0f0f0', borderRadius: 8, padding: '12px 16px 8px' }}>
                <div style={{ marginBottom: 2 }}>
                  <Text strong style={{ fontSize: 13 }}>高清档位</Text>
                </div>
                <Radio.Group
                  value={hdModal.tierIdx}
                  onChange={(e) => setHdModal({ ...hdModal, tierIdx: e.target.value })}
                >
                  {options.map((o, idx) => (
                    <Radio.Button key={`${o.w}x${o.h}`} value={idx}>{o.w}×{o.h}</Radio.Button>
                  ))}
                </Radio.Group>
                <div style={{ marginTop: 6 }}>
                  <Text type="secondary" style={{ fontSize: 12 }}>
                    {row && selOpt
                      ? `高清后分辨率：${selOpt.w}×${selOpt.h}（${hdFormatMp(selOpt.w, selOpt.h)}）`
                      : `批量提交：各单据按自身源分辨率换算倍数，输出长边统一为 ${HD_UPSCALE_OUTPUT_LONG_EDGES[hdModal.tierIdx]}`}
                  </Text>
                </div>
                {res && row && selOpt && (
                  <div><Text type="secondary" style={{ fontSize: 12 }}>
                    预计耗时：约 {Math.max(1, Math.round(hdCostMinutes(res.w, res.h, selOpt.scale, row.duration || 15)))} 分钟
                  </Text></div>
                )}
              </div>
            </>
          )
        })()}
      </Modal>

      {/* ===== 产品图库选参考图 ===== */}
      <Modal
        open={pickerOpen}
        title="从产品管理选择参考图"
        width={780} centered bodyStyle={MODAL_BODY_STYLE}
        okText={pickerSelected.length ? `添加（${pickerSelected.length}）` : '添加'}
        cancelText="取消"
        confirmLoading={pickerLoading}
        onOk={confirmPicker}
        onCancel={() => setPickerOpen(false)}
        destroyOnClose
      >
        {pickerLoading ? (
          <div style={{ textAlign: 'center', padding: 40 }}><Spin /></div>
        ) : pickerImages.length === 0 ? (
          <Empty description="该产品暂无产品图片，可先在产品管理上传" />
        ) : (
          <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fill, minmax(120px, 1fr))', gap: 12, maxHeight: 440, overflow: 'auto' }}>
            {pickerImages.map((url) => {
              const checked = pickerSelected.includes(url)
              return (
                <div
                  key={url}
                  onClick={() => togglePicker(url)}
                  style={{
                    border: `2px solid ${checked ? '#1677ff' : '#f0f0f0'}`,
                    borderRadius: 8, padding: 6, cursor: 'pointer',
                    background: checked ? '#f0f7ff' : '#fff',
                  }}
                >
                  <Image src={url} width="100%" height={100} style={{ objectFit: 'cover', borderRadius: 6 }} preview={false} />
                  <Checkbox checked={checked} style={{ marginTop: 6 }}>选择</Checkbox>
                </div>
              )
            })}
          </div>
        )}
        <div style={{ color: '#8c8c8c', fontSize: 12, marginTop: 8 }}>已选 {pickerSelected.length} 张 · 参考图最多 9 张</div>
      </Modal>

      {/* A+ 版式选择：与 AI生图同款弹窗，仅用于选择，不提供上传/收藏/结构编辑 */}
      <AIImageLayoutPicker
        open={!!aplusPickerItem}
        value={aplusPickerItem?.gen_options?.aplus_layout_ids || []}
        limit={8}
        selectionOnly
        loadLayouts={loadAplusLayoutsForPicker}
        onClose={() => setAplusPickerItem(null)}
        onConfirm={(keys) => {
          const item = aplusPickerItem
          setAplusPickerItem(null)
          if (item) {
            const opts = item.gen_options || {}
            patch(item.id, { gen_options: { ...opts, aplus_layout_ids: keys } }, '版式已保存')
          }
        }}
      />
    </div>
  )
}

export default VideoUploadCenter
