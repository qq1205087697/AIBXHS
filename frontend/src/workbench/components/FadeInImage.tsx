/**
 * 会淡入的图片。
 *
 * 解决的问题：`<img src>` 一挂载浏览器就把已经解码好的像素画出来，或者
 * 加载完成的瞬间「啪」地铺满——用户视角就是图片突然出现。这里统一：
 * - 加载中 opacity-0（容器本身的灰底/骨架露出来）
 * - onLoad 后 300ms 淡入
 * - src 变化时重新回到隐藏态（详情弹窗翻页、大图切换）
 *
 * 不做 wrapper：尺寸/圆角/object-fit 全部由调用方 className 决定，避免改变布局。
 */
import { useEffect, useRef, useState } from 'react'
import type { ImgHTMLAttributes } from 'react'

type Props = ImgHTMLAttributes<HTMLImageElement> & {
  src: string
}

export default function FadeInImage({ src, className = '', onLoad, ...rest }: Props) {
  const [loaded, setLoaded] = useState(false)
  // 记录「已经加载完成的是哪个 src」：缓存图可能在 effect 之前就触发 onLoad，
  // 用 ref 判定而不是无条件重置，避免把刚点亮的图又藏起来。
  const loadedSrcRef = useRef<string | null>(null)

  useEffect(() => {
    if (loadedSrcRef.current !== src) setLoaded(false)
  }, [src])

  return (
    <img
      {...rest}
      src={src}
      className={`${className} transition-opacity duration-300 ease-out ${loaded ? 'opacity-100' : 'opacity-0'}`}
      onLoad={(event) => {
        loadedSrcRef.current = src
        setLoaded(true)
        onLoad?.(event)
      }}
    />
  )
}
