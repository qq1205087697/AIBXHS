/**
 * 元素是否进入滚动容器视口（用于卡片图片懒加载）。
 *
 * root 固定用 `#wb-scroll`：工作台的滚动发生在这一层，不是 document。
 * 一旦进入过就保持 true（不反向卸载），避免来回滚动时反复请求。
 * 没有 IntersectionObserver（老浏览器/测试环境）时直接返回 true，退化为原行为。
 */
import { useEffect, useState, type RefObject } from 'react'

export function useInView(ref: RefObject<Element | null>, rootMargin = '300px'): boolean {
  const [inView, setInView] = useState(false)

  useEffect(() => {
    const el = ref.current
    if (!el) return
    if (typeof IntersectionObserver === 'undefined') {
      setInView(true)
      return
    }
    const root = document.querySelector('#wb-scroll')
    const io = new IntersectionObserver(
      (entries) => {
        if (entries.some((e) => e.isIntersecting)) {
          setInView(true)
          io.disconnect()
        }
      },
      { root, rootMargin },
    )
    io.observe(el)
    return () => io.disconnect()
  }, [ref, rootMargin])

  return inView
}
