/**
 * fixed 定位元素的「本地坐标系」换算。
 *
 * 背景：工作台里大量弹层是 `position: fixed`，而 `#wb-root` 用 `contain: paint`
 * 建立了 fixed 的包含块（见 index.css 顶部注释）。于是：
 *   - 包含块不再是浏览器视口，而是 ERP 内容区；
 *   - `left/top` 写的是「相对包含块」的值，但鼠标事件给的 clientX/clientY 是
 *     「相对视口」的，直接用会整体偏移一个 ERP 侧栏 + 顶栏的距离；
 *   - 边界判断也不能再用 window.innerWidth/innerHeight。
 *
 * 独立运行时（没有 #wb-root）自动退化成视口坐标，行为与原版完全一致。
 */
export interface FixedViewport {
  left: number
  top: number
  width: number
  height: number
}

export function getFixedViewport(): FixedViewport {
  if (typeof document === 'undefined') {
    return { left: 0, top: 0, width: 0, height: 0 }
  }
  const host = document.getElementById('wb-root')
  if (!host) {
    return { left: 0, top: 0, width: window.innerWidth, height: window.innerHeight }
  }
  const rect = host.getBoundingClientRect()
  return { left: rect.left, top: rect.top, width: rect.width, height: rect.height }
}

/** 视口坐标 → fixed 包含块内坐标 */
export function toFixedLocal(clientX: number, clientY: number): { x: number; y: number; viewport: FixedViewport } {
  const viewport = getFixedViewport()
  return { x: clientX - viewport.left, y: clientY - viewport.top, viewport }
}
