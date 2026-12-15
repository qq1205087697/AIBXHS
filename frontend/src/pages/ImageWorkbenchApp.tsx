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
 *
 * 坐标系（关键）：#wb-root 是「假视口」——contain:paint 让工作台里 21 处
 * position:fixed（Header / 底部输入条 / 弹窗 / 右键菜单）以内容区为参照，
 * 而不是浏览器窗口；#wb-scroll 承担原来 document 的滚动。
 * 详见 workbench/index.css 顶部注释。
 */
import { Suspense, lazy, useEffect, useRef } from 'react'
import '../workbench/index.css'
import 'streamdown/styles.css'
import { installMobileViewportGuards } from '../workbench/lib/viewport'
import { applyErpTheme, watchErpTheme } from '../workbench/lib/erpTheme'
import { installPerfProbe, mark } from '../workbench/lib/perf'
import { useTheme } from '../contexts/ThemeContext'

// 隐藏工作台自带的品牌 Header，改用 ERP 左侧导航 + 顶栏（保留三视图胶囊导航）
;(window as unknown as { __WB_EMBED__?: boolean }).__WB_EMBED__ = true

installMobileViewportGuards()
applyErpTheme()
watchErpTheme()
installPerfProbe()

const WorkbenchApp = lazy(() => import('../workbench/App'))

export default function ImageWorkbenchApp() {
  const rootRef = useRef<HTMLDivElement | null>(null)
  const { themeIndex } = useTheme()

  // 首屏计时起点 + 预取任务列表。
  //
  // 为什么预取：`WorkbenchApp` 是 lazy 的，chunk 839KB，下载+解析+首渲染要 2s 以上；
  // 而 tasks 请求是在 chunk 里的 initStoreCritical 才发出，两者串行 → 骨架 3.9s。
  // 这里在 mount（= 用户点进来的那一刻）就用动态 import 拉起 db 模块并发请求，
  // 等 App chunk 到位时数据通常已返回，两条链路并行。
  useEffect(() => {
    mark('workbench_enter')
    void import('../workbench/lib/db')
      .then((m) => m.prefetchFirstPage())
      .catch(() => {
        /* 预取失败不影响正常流程：App 内的 initStoreCritical 会重新请求 */
      })
  }, [])

  // ERP 切主题后立即重算 CSS 变量。
  //
  // 为什么不能只靠 watchErpTheme 的 storage 事件：`storage` 只在**其他文档**
  // 修改 localStorage 时触发，同一个文档里写 localStorage 不会触发自己。
  // 工作台并入 ERP 后与主题切换同文档（不再是 iframe），所以那条路永远收不到
  // —— 表现为「切主题不生效，刷新才变」。这里直接跟随 ThemeContext 的
  // themeIndex，setThemeIndex 已同步写过 localStorage，applyErpTheme 读到的是新值。
  useEffect(() => {
    applyErpTheme()
  }, [themeIndex])

  // 工作台有 3 处按窗口高度算的 min-height（100vh）。嵌入后要按内容区高度算，
  // 这里把内容区高度写进 --wb-vh，样式侧统一写 var(--wb-vh, 100vh)。
  useEffect(() => {
    const el = rootRef.current
    if (!el) return
    const sync = () => {
      const h = el.clientHeight
      if (h > 0) el.style.setProperty('--wb-vh', `${h}px`)
    }
    sync()
    const ro = new ResizeObserver(sync)
    ro.observe(el)
    return () => ro.disconnect()
  }, [])

  return (
    <div id="wb-root" ref={rootRef} style={{ flex: 1, minHeight: 0 }}>
      <div id="wb-scroll">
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
    </div>
  )
}
