/**
 * 图片工作台（ERP 原生页面版，B 方案）。
 *
 * 与旧的 `pages/ImageWorkbench.tsx`（iframe 内嵌独立子应用）的区别：
 * - 不再加载 `/image-workbench/index.html`，没有独立文档、没有 postMessage 要 token；
 * - 工作台源码已并入 `src/workbench/`，与 ERP 同文档同 React 实例，鉴权直接读
 *   `localStorage.token`（见 `workbench/lib/aiStudioAuth.ts` 的 readErpToken）；
 * - 样式通过 Tailwind（preflight 关闭、content 只扫 workbench）与 `#wb-root` 作用域隔离。
 *
 * 注意执行顺序：`workbench/App.tsx` 在**模块求值**时读取 `window.__WB_EMBED__`，
 * 所以这里必须用 `lazy(() => import(...))` 延迟加载，先设置标记再加载 App。
 */
import { Suspense, lazy } from 'react'
import '../workbench/index.css'
import 'streamdown/styles.css'
import { installMobileViewportGuards } from '../workbench/lib/viewport'
import { applyErpTheme, watchErpTheme } from '../workbench/lib/erpTheme'

// 隐藏工作台自带的 Header，改用 ERP 左侧导航 + 顶栏
;(window as unknown as { __WB_EMBED__?: boolean }).__WB_EMBED__ = true

installMobileViewportGuards()
applyErpTheme()
watchErpTheme()

const WorkbenchApp = lazy(() => import('../workbench/App'))

export default function ImageWorkbenchApp() {
  return (
    <div
      id="wb-root"
      style={{
        flex: 1,
        minHeight: 0,
        display: 'flex',
        flexDirection: 'column',
        // 工作台原来靠 body 滚动，嵌进 ERP 后必须由自己当滚动容器；
        // 用 hidden 会把超出内容区的部分直接裁掉（实测 3271px 内容被裁到 888px）
        overflowY: 'auto',
        overflowX: 'hidden',
      }}
    >
      <Suspense
        fallback={
          <div style={{ padding: 24, fontSize: 13, color: 'hsl(var(--muted-foreground))' }}>
            正在加载图片工作台…
          </div>
        }
      >
        <WorkbenchApp />
      </Suspense>
    </div>
  )
}
