/**
 * 产品库选图弹窗：为「参考图」从 ERP 产品库直接挑图。
 *
 * 数据链路：/api/ai-studio/products 搜产品 → 勾选其 images →
 * /api/ai-studio/assets/import 转成工作台资产（自有 CDN 直接引用，
 * 领星/亚马逊等外部图床由服务端下载后转存 TOS）→ 调用方再取 base64 加进参考图。
 *
 * 这里只负责「选」，不负责「改成什么状态」——导入与限额判断留在调用方。
 */
import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { createPortal } from 'react-dom'
import { getPortalRoot } from '../lib/portalRoot'
import {
  searchProducts,
  importAssetsFromUrls,
  fetchProductListings,
  type StudioProduct,
  type ProductListing,
} from '../lib/db'
import {
  getAmazonMarketplaceLabel,
  resolveMarketplaceIdFromStore,
  type AmazonMarketplaceId,
} from '../lib/amazonMarketplaces'
import FadeInImage from './FadeInImage'

/** 选中的产品信息：title 是所选店铺的本地化标题，没有 listing 时退回产品名 */
export type PickedProductInfo = {
  product_code: string
  name: string
  title: string
  store_name?: string
  /** 店铺站点原文（ERP stores.site，如「比利时」/「US」） */
  site?: string
  /** 由站点推断出的目标站点；识别不出为 null（调用方保持当前选择） */
  marketplace_id?: AmazonMarketplaceId | null
  asin?: string
  sku?: string
}

interface Props {
  open: boolean
  /** 还能再加几张（已扣除当前参考图数量），0 表示已满 */
  remainingSlots: number
  onClose: () => void
  /**
   * product 为所选图片的归属产品（跨产品多选时取第一张的来源），
   * 供调用方把产品标题代入策划输入框。
   */
  onConfirm: (urls: string[], product: PickedProductInfo | null) => void | Promise<void>
}

const PAGE_SIZE = 24
/** 单次最多导入张数（服务端同样限制，避免一次下载过多大图把请求拖死） */
const BATCH_MAX = 12

export default function ProductLibraryPicker({ open, remainingSlots, onClose, onConfirm }: Props) {
  const [keyword, setKeyword] = useState('')
  const [products, setProducts] = useState<StudioProduct[]>([])
  const [total, setTotal] = useState(0)
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [activeCode, setActiveCode] = useState<string | null>(null)
  const [selected, setSelected] = useState<string[]>([])
  // 记录每张已选图片来自哪个产品 / 用哪条店铺标题：跨产品选、或选完换搜索词时靠它回溯
  const [pickedMeta, setPickedMeta] = useState<
    Record<
      string,
      {
        code: string
        name: string
        title: string
        store?: string
        site?: string
        marketplace?: AmazonMarketplaceId | null
        asin?: string
        sku?: string
      }
    >
  >({})
  const [listings, setListings] = useState<ProductListing[]>([])
  const [listingId, setListingId] = useState<number | null>(null)
  const [listingLoading, setListingLoading] = useState(false)
  const [submitting, setSubmitting] = useState(false)
  // 关闭过渡：点「添加」后不要瞬间消失（用户会以为没点上），先播放 200ms 收起动画，
  // 动画期间后台导入已经开始（占位图已插入），动画结束后才真正卸载。
  const [closing, setClosing] = useState<'confirm' | 'cancel' | null>(null)
  const closeTimerRef = useRef<number | null>(null)
  const onCloseRef = useRef(onClose)
  onCloseRef.current = onClose
  const reqId = useRef(0)

  const requestClose = useCallback((reason: 'confirm' | 'cancel') => {
    setClosing((prev) => prev ?? reason)
  }, [])

  useEffect(() => {
    if (!closing) return
    const delay = closing === 'confirm' ? 260 : 160
    closeTimerRef.current = window.setTimeout(() => {
      closeTimerRef.current = null
      onCloseRef.current()
      setClosing(null)
    }, delay)
    return () => {
      if (closeTimerRef.current) {
        window.clearTimeout(closeTimerRef.current)
        closeTimerRef.current = null
      }
    }
  }, [closing])

  // 父组件直接关闭（或重新打开）时清掉过渡态，避免下次打开停在淡出状态
  useEffect(() => {
    if (open) setClosing(null)
  }, [open])

  const load = useCallback(async (kw: string) => {
    const myId = ++reqId.current
    setLoading(true)
    setError(null)
    try {
      const res = await searchProducts(kw, PAGE_SIZE, 0)
      if (myId !== reqId.current) return
      setProducts(res.items || [])
      setTotal(res.total || 0)
      setActiveCode((prev) => {
        if (prev && (res.items || []).some((p) => p.product_code === prev)) return prev
        return res.items?.[0]?.product_code ?? null
      })
    } catch (err) {
      if (myId !== reqId.current) return
      setError(err instanceof Error ? err.message : String(err))
    } finally {
      if (myId === reqId.current) setLoading(false)
    }
  }, [])

  useEffect(() => {
    if (!open) return
    setSelected([])
    setPickedMeta({})
    void load('')
  }, [open, load])

  useEffect(() => {
    if (!open) return
    const timer = window.setTimeout(() => void load(keyword), 300)
    return () => window.clearTimeout(timer)
  }, [keyword, open, load])

  const active = useMemo(
    () => products.find((p) => p.product_code === activeCode) ?? null,
    [products, activeCode],
  )

  // 本次还能加几张：同时受「参考图剩余位」和「单批上限」约束
  const slotBudget = Math.max(0, Math.min(remainingSlots, BATCH_MAX))

  // 当前产品的店铺 Listing（标题按店铺本地化，必须让用户选一个店铺）
  useEffect(() => {
    if (!open || !activeCode) {
      setListings([])
      setListingId(null)
      return
    }
    let cancelled = false
    setListingLoading(true)
    fetchProductListings(activeCode)
      .then((res) => {
        if (cancelled) return
        setListings(res.items)
        setListingId(res.items[0]?.id ?? null)
      })
      .catch(() => {
        if (cancelled) return
        setListings([])
        setListingId(null)
      })
      .finally(() => {
        if (!cancelled) setListingLoading(false)
      })
    return () => {
      cancelled = true
    }
  }, [open, activeCode])

  const selectedListing = listings.find((l) => l.id === listingId) ?? null
  // 店铺站点 → 工作台目标站点（图像文案语言、站点合规说明都跟着它走）
  const selectedMarketplaceId = resolveMarketplaceIdFromStore(
    selectedListing?.site,
    selectedListing?.store_name,
  )

  const metaOf = (): {
    code: string
    name: string
    title: string
    store?: string
    site?: string
    marketplace?: AmazonMarketplaceId | null
    asin?: string
    sku?: string
  } | null => {
    if (!active) return null
    return {
      code: active.product_code,
      name: active.name,
      title: (selectedListing?.title || '').trim() || active.name,
      store: selectedListing
        ? [selectedListing.store_name, selectedListing.site].filter(Boolean).join(' · ')
        : undefined,
      site: selectedListing?.site || undefined,
      marketplace: selectedMarketplaceId,
      asin: selectedListing?.asin || undefined,
      sku: selectedListing?.sku || undefined,
    }
  }

  const toggle = (url: string) => {
    setSelected((prev) => {
      if (prev.includes(url)) {
        setPickedMeta((meta) => {
          const next = { ...meta }
          delete next[url]
          return next
        })
        return prev.filter((u) => u !== url)
      }
      if (prev.length >= slotBudget) return prev
      const info = metaOf()
      if (info) setPickedMeta((meta) => ({ ...meta, [url]: info }))
      return [...prev, url]
    })
  }

  const pickAllOfActive = () => {
    if (!active) return
    const pickedOfActive = active.images.filter((u) => selected.includes(u)).length
    const room = Math.max(0, slotBudget - (selected.length - pickedOfActive))
    const urls = active.images.slice(0, room)
    setSelected((prev) => Array.from(new Set([...prev, ...urls])))
    const info = metaOf()
    if (info) {
      setPickedMeta((meta) => {
        const next = { ...meta }
        for (const url of urls) next[url] = info
        return next
      })
    }
  }

  if (!open) return null

  const overLimit = selected.length > slotBudget
  const firstPickedMeta = selected.length ? pickedMeta[selected[0]] : undefined
  const pickedProduct: PickedProductInfo | null = firstPickedMeta
    ? {
        product_code: firstPickedMeta.code,
        name: firstPickedMeta.name,
        title: firstPickedMeta.title,
        store_name: firstPickedMeta.store,
        site: firstPickedMeta.site,
        marketplace_id: firstPickedMeta.marketplace ?? null,
        asin: firstPickedMeta.asin,
        sku: firstPickedMeta.sku,
      }
    : null

  // 必须挂到 body：策划页有带 transform/overflow 的祖先容器，
  // 直接渲染会让 fixed 相对祖先定位并被裁切（首次实测就是被切在左下角）。
  return createPortal(
    <div
      className={`fixed inset-0 z-[80] flex items-center justify-center bg-black/40 p-3 ${
        closing ? 'pointer-events-none opacity-0 transition-opacity duration-200' : 'animate-overlay-in'
      }`}
      onClick={() => requestClose('cancel')}
    >
      <div
        className={`flex h-[82vh] w-full max-w-5xl flex-col overflow-hidden rounded-2xl bg-white shadow-2xl dark:bg-gray-900 ${
          closing === 'confirm'
            ? 'translate-y-1 scale-[0.97] opacity-0 transition-all duration-200'
            : closing === 'cancel'
              ? 'scale-[0.99] opacity-0 transition-all duration-200'
              : 'animate-modal-in'
        }`}
        onClick={(e) => e.stopPropagation()}
      >
        {/* 头部 */}
        <div className="flex items-center justify-between gap-3 border-b border-gray-100 px-4 py-3 dark:border-white/[0.08]">
          <div>
            <div className="text-sm font-semibold text-gray-900 dark:text-gray-100">从产品库选参考图</div>
            <div className="mt-0.5 text-xs text-gray-500 dark:text-gray-400">
              选中的图片会作为参考图参与策划与生图；外部图床（领星/亚马逊）会自动转存到我们的存储。
            </div>
          </div>
          <button
            type="button"
            onClick={() => requestClose('cancel')}
            className="rounded-lg px-2 py-1 text-xs font-medium text-gray-500 hover:bg-gray-100 dark:text-gray-400 dark:hover:bg-white/[0.06]"
          >
            关闭
          </button>
        </div>

        <div className="flex min-h-0 flex-1">
          {/* 左：产品列表 */}
          <div className="flex w-[46%] min-w-0 flex-col border-r border-gray-100 dark:border-white/[0.08]">
            <div className="p-3">
              <input
                value={keyword}
                onChange={(e) => setKeyword(e.target.value)}
                placeholder="搜索产品编码 / 名称，如 BXHS-CP-00001"
                className="ios-field h-9 w-full px-3 text-xs text-gray-800 dark:text-gray-100"
              />
              <div className="mt-2 text-[11px] text-gray-400">
                {loading ? '搜索中…' : `共 ${total} 个有图产品`}
                {error ? <span className="ml-2 text-red-500">{error}</span> : null}
              </div>
            </div>
            <div className="min-h-0 flex-1 overflow-y-auto px-2 pb-3">
              {products.map((p) => {
                const isActive = p.product_code === activeCode
                const pickedCount = p.images.filter((u) => selected.includes(u)).length
                return (
                  <button
                    key={p.product_code}
                    type="button"
                    onClick={() => setActiveCode(p.product_code)}
                    className={`mb-1 flex w-full items-center gap-2 rounded-xl border p-2 text-left transition ${
                      isActive
                        ? 'border-blue-400 bg-blue-50 dark:border-blue-400/60 dark:bg-blue-500/10'
                        : 'border-transparent hover:bg-gray-50 dark:hover:bg-white/[0.04]'
                    }`}
                  >
                    <div className="h-10 w-10 flex-shrink-0 overflow-hidden rounded-lg bg-gray-100 dark:bg-white/[0.06]">
                      {(p.main_image || p.images[0]) && (
                        <img
                          src={p.main_image || p.images[0]}
                          alt=""
                          loading="lazy"
                          className="h-full w-full object-cover"
                        />
                      )}
                    </div>
                    <div className="min-w-0 flex-1">
                      <div className="truncate text-xs font-semibold text-gray-800 dark:text-gray-100">{p.name}</div>
                      <div className="mt-0.5 flex items-center gap-1.5 text-[11px] text-gray-500 dark:text-gray-400">
                        <span className="font-mono">{p.product_code}</span>
                        <span>·</span>
                        <span>{p.image_count} 张</span>
                        {pickedCount > 0 && (
                          <span className="rounded bg-blue-600 px-1 py-0.5 text-[10px] font-bold text-white">
                            已选 {pickedCount}
                          </span>
                        )}
                      </div>
                    </div>
                  </button>
                )
              })}
              {!loading && products.length === 0 && (
                <div className="px-3 py-8 text-center text-xs text-gray-400">没有匹配的有图产品</div>
              )}
            </div>
          </div>

          {/* 右：该产品的图片 */}
          <div className="flex min-w-0 flex-1 flex-col">
            <div className="flex items-center justify-between gap-2 px-3 py-2">
              <div className="min-w-0 truncate text-xs font-semibold text-gray-700 dark:text-gray-200">
                {active ? `${active.name}（${active.images.length} 张）` : '选择左侧产品'}
              </div>
              {active && (
                <button
                  type="button"
                  onClick={pickAllOfActive}
                  className="flex-shrink-0 rounded-lg border border-gray-200 px-2 py-1 text-[11px] font-semibold text-gray-600 hover:bg-gray-50 dark:border-white/[0.1] dark:text-gray-300 dark:hover:bg-white/[0.06]"
                >
                  全选该产品
                </button>
              )}
            </div>
            {active && (
              <div className="border-t border-gray-100 px-3 py-2 dark:border-white/[0.08]">
                <div className="flex items-center gap-2">
                  <span className="flex-shrink-0 text-[11px] font-semibold text-gray-500 dark:text-gray-400">
                    标题来源
                  </span>
                  <select
                    value={listingId ?? ''}
                    onChange={(e) => setListingId(e.target.value ? Number(e.target.value) : null)}
                    className="ios-field h-8 min-w-0 flex-1 px-2 text-[11px] text-gray-800 dark:text-gray-100"
                  >
                    {listings.length === 0 && (
                      <option value="">{listingLoading ? '加载店铺…' : '无店铺 Listing（将用产品名）'}</option>
                    )}
                    {listings.map((l) => (
                      <option key={l.id} value={l.id}>
                        {`${l.store_name || l.platform}${l.site ? ` · ${l.site}` : ''} · ${l.currency || ''} · ${l.asin || '无 ASIN'}`}
                      </option>
                    ))}
                  </select>
                </div>
                <div className="mt-1 flex flex-wrap items-center gap-1.5 text-[11px]">
                  <span className="text-gray-400 dark:text-gray-500">目标站点</span>
                  {selectedMarketplaceId ? (
                    <span className="rounded-full bg-blue-50 px-2 py-0.5 font-semibold text-blue-600 dark:bg-blue-500/15 dark:text-blue-300">
                      {getAmazonMarketplaceLabel(selectedMarketplaceId)}
                    </span>
                  ) : (
                    <span className="text-gray-400 dark:text-gray-500">
                      未识别，沿用当前站点
                    </span>
                  )}
                  {selectedMarketplaceId && (
                    <span className="text-gray-400 dark:text-gray-500">添加后自动同步</span>
                  )}
                </div>
                <div className="mt-1 line-clamp-2 text-[11px] leading-relaxed text-gray-500 dark:text-gray-400">
                  {selectedListing?.title || `将使用产品名：${active.name}`}
                </div>
              </div>
            )}
            <div className="min-h-0 flex-1 overflow-y-auto px-3 pb-3">
              {active ? (
                <div className="grid grid-cols-3 gap-2 sm:grid-cols-4">
                  {active.images.map((url, index) => {
                    const isPicked = selected.includes(url)
                    return (
                      <button
                        key={`${url}-${index}`}
                        type="button"
                        onClick={() => toggle(url)}
                        className={`relative aspect-square overflow-hidden rounded-xl border-2 bg-gray-100 transition dark:bg-white/[0.04] ${
                          isPicked
                            ? 'border-blue-500'
                            : 'border-transparent hover:border-gray-300 dark:hover:border-white/20'
                        }`}
                        title={url}
                      >
                        <FadeInImage src={url} alt="" loading="lazy" className="h-full w-full object-cover" />
                        <span
                          className={`absolute right-1 top-1 flex h-4 w-4 items-center justify-center rounded-full text-[10px] font-bold ${
                            isPicked ? 'bg-blue-600 text-white' : 'bg-black/40 text-transparent'
                          }`}
                        >
                          {index + 1}
                        </span>
                      </button>
                    )
                  })}
                </div>
              ) : (
                <div className="py-16 text-center text-xs text-gray-400">先选一个产品</div>
              )}
            </div>
          </div>
        </div>

        {/* 底部 */}
        <div className="flex items-center justify-between gap-3 border-t border-gray-100 px-4 py-3 dark:border-white/[0.08]">
          <div className={`text-xs ${overLimit ? 'text-red-500' : 'text-gray-500 dark:text-gray-400'}`}>
            已选 {selected.length} 张
            {slotBudget > 0
              ? `，本次最多可加 ${slotBudget} 张（参考图剩余 ${remainingSlots} 位，单批上限 ${BATCH_MAX} 张）`
              : '，参考图已满'}
          </div>
          <div className="flex items-center gap-2">
            <button
              type="button"
              onClick={() => requestClose('cancel')}
              className="h-9 rounded-lg px-3 text-xs font-semibold text-gray-600 hover:bg-gray-100 dark:text-gray-300 dark:hover:bg-white/[0.06]"
            >
              取消
            </button>
            <button
              type="button"
              disabled={!selected.length || overLimit || submitting || Boolean(closing)}
              onClick={async () => {
                if (!selected.length || overLimit || submitting || closing) return
                setSubmitting(true)
                try {
                  // 先启动导入（同步插入 pending 占位图），再播放收起动画；
                  // 同步抛错时保持面板打开，用户可以直接重试。
                  const pending = onConfirm(selected, pickedProduct)
                  requestClose('confirm')
                  await pending
                } finally {
                  setSubmitting(false)
                }
              }}
              className={`h-9 rounded-lg px-4 text-xs font-semibold text-white transition ${
                closing === 'confirm'
                  ? 'bg-emerald-600'
                  : !selected.length || overLimit || submitting
                    ? 'cursor-not-allowed bg-gray-300 dark:bg-white/[0.08] dark:text-gray-500'
                    : 'bg-blue-600 hover:bg-blue-500'
              }`}
            >
              {closing === 'confirm'
                ? `已添加 ${selected.length} 张`
                : submitting
                  ? '添加中…'
                  : '添加到参考图'}
            </button>
          </div>
        </div>
      </div>
    </div>,
    getPortalRoot(),
  )
}
