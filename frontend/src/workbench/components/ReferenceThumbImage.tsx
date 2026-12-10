/**
 * 参考图缩略图（策划页 / 底部输入栏共用）。
 *
 * 唯一目标：任何情况下都不让浏览器画出「损坏图片」图标。
 *
 * 地址来源（依次）：
 *   1. 调用方指定的 srcOverride（遮罩预览等）
 *   2. 进程内图片/元数据缓存（CDN 缩略图 → CDN 原图）
 *   3. image.dataUrl（本地上传还没落库时）
 *   4. 回服务端按 id 批量取元数据（刷新后内存缓存已清空的场景）
 *   5. 加载失败时回源拉像素（/media）作为最后兜底
 *
 * 视觉状态：
 *   loading → 浅灰骨架 + 转圈（图片加载完成后淡入）
 *   failed  → 明确的失败占位（带 title 说明），用户可删除后重加
 */
import { useEffect, useRef, useState } from 'react'
import type { InputImage } from '../types'
import { getImage, peekImageSource } from '../lib/db'
import { peekResolvedImageSource, resolveImageSource } from '../lib/imageSourceResolver'

type Props = {
  image: InputImage
  alt?: string
  /** 直接指定展示地址（如遮罩预览），给了就跳过解析 */
  srcOverride?: string
  /** 图片自身类名：尺寸与裁切 */
  className?: string
}

/** 单张图最多重试次数，防止坏地址来回切换造成无限 onError */
const MAX_ATTEMPTS = 3

export default function ReferenceThumbImage({
  image,
  alt = '',
  srcOverride,
  className = 'h-full w-full object-cover',
}: Props) {
  const [src, setSrc] = useState('')
  const [phase, setPhase] = useState<'loading' | 'ready' | 'failed'>('loading')
  const attemptsRef = useRef(0)
  const aliveRef = useRef(true)
  // 已经 onLoad 过的 src：effect 重跑时若地址没变就不要再退回 loading，
  // 否则「同一地址被重新 set」不会触发新的 onLoad，转圈会一直转。
  const loadedSrcRef = useRef('')

  useEffect(() => {
    aliveRef.current = true
    attemptsRef.current = 0

    if (srcOverride) {
      if (loadedSrcRef.current !== srcOverride) setPhase('loading')
      setSrc(srcOverride)
      return () => {
        aliveRef.current = false
      }
    }

    const cdn = peekImageSource(image.id)
    const sync = cdn?.thumbUrl || cdn?.url || image.dataUrl || ''
    if (sync) {
      if (loadedSrcRef.current !== sync) setPhase('loading')
      setSrc(sync)
      return () => {
        aliveRef.current = false
      }
    }

    const cached = peekResolvedImageSource(image.id)
    if (cached) {
      if (loadedSrcRef.current !== cached) setPhase('loading')
      setSrc(cached)
      return () => {
        aliveRef.current = false
      }
    }

    // 同步拿不到地址（刷新后缓存已清空）：回服务端要 CDN 地址
    setPhase('loading')
    setSrc('')
    const stop = resolveImageSource(image.id, (resolved) => {
      if (!aliveRef.current) return
      if (resolved) setSrc(resolved)
      else setPhase('failed')
    })
    return () => {
      aliveRef.current = false
      stop()
    }
  }, [image.id, image.dataUrl, srcOverride])

  const loadPixels = () => {
    void getImage(image.id)
      .then((full) => {
        if (!aliveRef.current) return
        const next = full?.dataUrl || ''
        if (next && next !== src) setSrc(next)
        else setPhase('failed')
      })
      .catch(() => {
        if (aliveRef.current) setPhase('failed')
      })
  }

  const handleError = () => {
    if (!aliveRef.current) return
    attemptsRef.current += 1
    if (attemptsRef.current > MAX_ATTEMPTS) {
      setPhase('failed')
      return
    }
    // 1) CDN 缩略图挂了 → 退本地 base64
    if (image.dataUrl && src !== image.dataUrl) {
      setSrc(image.dataUrl)
      return
    }
    // 2) base64 也没有 / 也挂了 → 回源拉像素
    loadPixels()
  }

  if (phase === 'failed') {
    return (
      <div
        className="flex h-full w-full flex-col items-center justify-center gap-0.5 bg-gray-100 text-center dark:bg-white/[0.06]"
        title="图片加载失败，可删除后重新添加"
      >
        <svg className="h-4 w-4 text-gray-400" fill="none" stroke="currentColor" viewBox="0 0 24 24">
          <path
            strokeLinecap="round"
            strokeLinejoin="round"
            strokeWidth={1.8}
            d="M3 16l5-5 4 4 3-3 6 6M3 5h18v14H3z"
          />
          <path strokeLinecap="round" strokeWidth={1.8} d="M4 20 20 4" />
        </svg>
        <span className="text-[8px] leading-none text-gray-500 dark:text-gray-400">加载失败</span>
      </div>
    )
  }

  return (
    <div className="relative h-full w-full overflow-hidden bg-gray-100 dark:bg-white/[0.06]">
      {src ? (
        <img
          src={src}
          alt={alt}
          draggable={false}
          className={`${className} pointer-events-none transition-opacity duration-200 ${
            phase === 'ready' ? 'opacity-100' : 'opacity-0'
          }`}
          onLoad={() => {
            loadedSrcRef.current = src
            if (aliveRef.current) setPhase('ready')
          }}
          onError={handleError}
        />
      ) : null}
      {phase === 'loading' && (
        <div className="absolute inset-0 flex flex-col items-center justify-center gap-1">
          <span className="h-4 w-4 animate-spin rounded-full border-2 border-gray-300/80 border-t-gray-500 dark:border-white/20 dark:border-t-white/70" />
          <span className="text-[8px] leading-none text-gray-500 dark:text-gray-400">加载中</span>
        </div>
      )}
    </div>
  )
}
