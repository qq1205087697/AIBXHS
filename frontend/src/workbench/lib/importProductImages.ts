/**
 * 产品库选图的异步导入流程（策划页 / 底部输入栏共用）。
 *
 * 用户点「添加」后不应该干等：这里先按可选数量插入 pending 占位图，
 * 调用方立即关闭弹窗；真正的下载/转存/取 base64 在后台进行，
 * 成功后用 replaceInputImage 原位替换，失败则标记 error（可重试/删除）。
 *
 * 占位 id 用 pending-<随机> 而不是 client_key，避免与真实资产 id 冲突。
 */
import type { InputImage } from '../types'
import { getImageFresh, importAssetsFromUrls } from './db'

let pendingSeq = 0
function nextPendingId() {
  pendingSeq += 1
  return `pending-${Date.now().toString(36)}-${pendingSeq.toString(36)}`
}

export type ProductImportResult = {
  /** 实际插入的占位图数量（已扣除上限） */
  slots: number
  /** 后台导入完成回调（调用方 fire-and-forget；内部已捕获所有异常） */
  done: Promise<{ added: number; failed: { url: string; reason: string }[] }>
  /** 立刻提示文案所需的信息 */
  onProgress?: (added: number, total: number) => void
}

/** 同步部分：在调用方关弹窗之前插入占位图，并启动后台任务。 */
export function startProductImageImport(
  urls: string[],
  options: {
    limit: number
    addInputImage: (img: InputImage) => void
    /** 返回当前 inputImages（从 store 直接取，避免闭包过期） */
    getInputImages: () => InputImage[]
    replaceInputImage: (idx: number, img: InputImage) => void
    onProgress?: (added: number, total: number) => void
  },
): ProductImportResult | null {
  if (!urls.length) return null
  const current = options.getInputImages().length
  const slots = Math.max(0, Math.min(urls.length, options.limit - current))
  if (slots <= 0) return null

  const planned = urls.slice(0, slots)
  const pendingIds: string[] = []
  for (let i = 0; i < slots; i += 1) {
    const id = nextPendingId()
    pendingIds.push(id)
    options.addInputImage({
      id,
      dataUrl: '',
      status: 'pending',
      sourceUrl: planned[i],
    })
  }

  const done = (async () => {
    try {
      const { assets, failed } = await importAssetsFromUrls(planned)
      let added = 0
      for (let i = 0; i < assets.length; i += 1) {
        const asset = assets[i]
        // 用户可能在导入期间删掉了占位图：按 sourceUrl 找回当前所在位置
        const images = options.getInputImages()
        const idx = images.findIndex((img) => img.id === pendingIds[i])
        if (idx < 0) continue
        try {
          // 强制取最新字节：同 URL 的 CDN 资产可能被覆盖更新过，
          // getImage 的内存/浏览器缓存会返回旧图（生图用错参考图的根因）
          const image = await getImageFresh(asset.client_key)
          if (!image?.dataUrl) throw new Error('图片数据为空')
          options.replaceInputImage(idx, { id: image.id, dataUrl: image.dataUrl })
          added += 1
          options.onProgress?.(added, slots)
        } catch (err) {
          options.replaceInputImage(idx, {
            id: pendingIds[i],
            dataUrl: '',
            status: 'error',
            errorMessage: err instanceof Error ? err.message : String(err),
            sourceUrl: planned[i],
          })
        }
      }
      return { added, failed }
    } catch (err) {
      // 整批失败：所有仍在的占位图标记 error，绝不留下永远转圈的卡片
      const message = err instanceof Error ? err.message : String(err)
      const images = options.getInputImages()
      pendingIds.forEach((id, i) => {
        const idx = images.findIndex((img) => img.id === id)
        if (idx >= 0) {
          options.replaceInputImage(idx, {
            id,
            dataUrl: '',
            status: 'error',
            errorMessage: message,
            sourceUrl: planned[i],
          })
        }
      })
      return { added: 0, failed: planned.map((url) => ({ url, reason: message })) }
    }
  })()

  return { slots, done, onProgress: options.onProgress }
}
