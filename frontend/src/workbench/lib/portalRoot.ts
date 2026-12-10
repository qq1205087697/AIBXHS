/**
 * 弹层挂载点。
 *
 * 工作台里 7 个组件用 `createPortal(..., document.body)` 把弹层挂到 body 上。
 * 独立运行时没问题，但并入 ERP 后 body 在 `#wb-root` 之外，会导致：
 *   1. 逃出 `#wb-root` 的作用域 preflight —— 按钮又变回浏览器默认的 2px outset 灰方块；
 *   2. `fixed` 的包含块变成浏览器视口 —— 遮罩盖住 ERP 左侧菜单和页签条，
 *      与「只盖内容区」的其它弹层不一致；
 *   3. z-index 直接和 ERP 抢层级。
 *
 * 所以统一挂到 `#wb-root` 内的 `#wb-portal`（`display: contents`，不产生盒子，
 * 不影响布局）。独立运行（没有 #wb-root）时退回 body，行为与原来完全一致。
 */
const canUseDOM = typeof document !== 'undefined'

let portalRoot: HTMLElement | null = null

export function getPortalRoot(): HTMLElement {
  if (!canUseDOM) return null as unknown as HTMLElement

  const host = document.getElementById('wb-root')
  if (!host) return document.body

  if (!portalRoot || !portalRoot.isConnected || portalRoot.parentElement !== host) {
    portalRoot = document.createElement('div')
    portalRoot.id = 'wb-portal'
    host.appendChild(portalRoot)
  }
  return portalRoot
}
