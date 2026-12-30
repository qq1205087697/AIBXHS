import { useEffect, useRef, useState } from 'react'
import { ensureIdentityMatchesStore, initStoreBackground, initStoreCritical } from './store'
import { useStore } from './store'
import { mark } from './lib/perf'
import { isStudioAdmin, loadStudioUser, useStudioAdmin } from './lib/studioUser'
import { loadServerConfig } from './lib/serverConfig'
import {
  loadServerSettings,
  loadStudioEntry,
  mergeServerSettingsInto,
} from './lib/studioSettingsSync'
import { installProxyAuthFetch } from './lib/aiStudioAuth'
import { buildSettingsFromUrlParams, clearUrlSettingParams, hasUrlSettingParams } from './lib/urlSettings'
import { useDockerApiUrlMigrationNotice } from './hooks/useDockerApiUrlMigrationNotice'
import Header from './components/Header'
import AmazonPlanner from './components/AmazonPlanner'
import ReuseTaskLoader from './components/ReuseTaskLoader'
import ImageEditorPage from './components/ImageEditorPage'
import SyntheticPerformerTaggerPage from './components/SyntheticPerformerTaggerPage'
import SearchBar from './components/SearchBar'
import TaskGrid from './components/TaskGrid'
import InputBar from './components/InputBar'
import BootSkeleton from './components/BootSkeleton'
import DetailModal from './components/DetailModal'
import Lightbox from './components/Lightbox'
import SettingsModal from './components/SettingsModal'
import ConfirmDialog from './components/ConfirmDialog'
import Toast from './components/Toast'
import MaskEditorModal from './components/MaskEditorModal'
import ImageContextMenu from './components/ImageContextMenu'
import { useGlobalClickSuppression } from './lib/clickSuppression'
import { initToken, onAccountChange, startAccountWatcher } from './lib/aiStudioAuth'
import { maybeImportLegacyData } from './lib/legacyImport'
import { SettingsIcon } from './components/icons'
import { Button } from './components/Button'

export type AppView = 'home' | 'editor' | 'tagger'

// 嵌入模式：被外层系统（ERP 图片工作台）以 iframe 嵌入时带 ?embed=1，
// 隐藏自带 Header，让内容直接铺满；不带参数时行为与独立使用完全一致。
// B 方案（并入 ERP 前端）后不再有 iframe，由挂载页设置 window.__WB_EMBED__ 标记，
// 同样走「隐藏自带 Header」分支。
const isEmbedMode =
  new URLSearchParams(window.location.search).get('embed') === '1' ||
  Boolean((window as unknown as { __WB_EMBED__?: boolean }).__WB_EMBED__)

// ERP 媒体任务中心图片业务线（V1.1 P2）：媒体任务中心「生成」按钮跳转过来时携带
// ?media_request_id=..，先捕获到 sessionStorage；策划组件（AmazonPlanner）后续用它
// 拉取单据上下文（文案/站点/张数/分辨率/风格）并自动策划——关联落库由后端
// upsert_tasks 从 TaskRecord.category.mediaRequestId 读取核验。独立使用工作台时
// 无该参数，行为不变。
// 复用配置（V1.1 P5）：媒体中心资产卡片跳转 ?reuse_task=<task_client_id>&media_request_id=..，
// 由 ReuseTaskLoader 载入原任务 prompt/参数/参考图后等用户手动生成（不自动编排）；
// wb_media_request_id 保留，手动提交经 submitTask 的 sticky 注入归集到该单据。
try {
  const bootParams = new URLSearchParams(window.location.search)
  const mreqParam = bootParams.get('media_request_id')
  const reuseTaskParam = bootParams.get('reuse_task')
  if (mreqParam && /^\d+$/.test(mreqParam)) {
    window.sessionStorage.setItem('wb_media_request_id', mreqParam)
  } else if (!mreqParam) {
    window.sessionStorage.removeItem('wb_media_request_id')
  }
  if (reuseTaskParam) {
    window.sessionStorage.setItem('wb_reuse_task_id', reuseTaskParam)
  } else {
    window.sessionStorage.removeItem('wb_reuse_task_id')
  }
} catch {
  /* sessionStorage 不可用（隐私模式等）时忽略 */
}

/** 首屏骨架最短停留时间：太短会「闪一下」，太长会拖慢感知 */
const MIN_BOOT_MS = 320

function getAppViewFromHash(): AppView {
  const route = window.location.hash.replace(/^#\/?/, '')
  if (route === 'editor' || route === 'seedream-pro') return 'editor'
  if (route === 'tagger') return 'tagger'
  return 'home'
}

export default function App() {
  const setSettings = useStore((s) => s.setSettings)
  const setShowSettings = useStore((s) => s.setShowSettings)
  const isAdmin = useStudioAdmin()
  const [view, setView] = useState<AppView>(getAppViewFromHash)
  const [bootError, setBootError] = useState<{ kind: 'auth' | 'service'; message: string } | null>(null)
  // 手动重试入口：由下面的初始化 effect 注入，错误页的「重试」按钮调用它
  const bootRunnerRef = useRef<(() => void) | null>(null)
  // 首屏：initToken/initStore 期间用骨架占住版式，避免「空白 → 内容突然铺满」
  const [booting, setBooting] = useState(true)
  const [bootLeaving, setBootLeaving] = useState(false)
  // 换账号后 +1：让内容区整棵子树重挂（策划分页、编辑器草稿等组件级状态随之清空），
  // 同时触发下面的初始化 effect 用新身份重新取数。
  const [bootKey, setBootKey] = useState(0)
  const bootTimersRef = useRef<number[]>([])
  const bootStartRef = useRef(Date.now())
  const bootFinishedRef = useRef(false)
  useDockerApiUrlMigrationNotice()
  useGlobalClickSuppression()

  // index.html 里的内联首屏占位：React 已挂载（骨架层就位）后淡出并移除，
  // 避免「白屏 → 内容」的硬切；没有该节点（例如测试/旧构建）时静默跳过。
  useEffect(() => {
    const splash = document.getElementById('boot-splash')
    if (!splash) return
    splash.classList.add('boot-splash-out')
    const timer = window.setTimeout(() => splash.remove(), 260)
    return () => window.clearTimeout(timer)
  }, [])

  useEffect(() => {
    // 账号/租户切换：就地清空上一个账号的缓存与 store，再换 key 重挂内容并重新取数。
    // 不再整页重载 —— 重载会把整个 ERP 文档打回白屏重新下载 chunk，用户看到的就是
    // 「点一下菜单整页刷」。就地切换的覆盖范围见 store.ts 的 applyIdentitySwitch。
    const stopWatch = startAccountWatcher()
    const offAccountChange = onAccountChange(() => {
      if (ensureIdentityMatchesStore()) setBootKey((key) => key + 1)
    })
    return () => {
      stopWatch()
      offAccountChange()
    }
  }, [])

  useEffect(() => {
    // 撤骨架：幂等（initStore 完成时调一次，finally 兜底再调一次）。
    // 最短停留 320ms，避免缓存命中时骨架只闪一下。
    const finishBoot = () => {
      if (bootFinishedRef.current) return
      bootFinishedRef.current = true
      const wait = Math.max(0, MIN_BOOT_MS - (Date.now() - bootStartRef.current))
        bootTimersRef.current.push(window.setTimeout(() => {
          setBootLeaving(true)
          bootTimersRef.current.push(window.setTimeout(() => {
            setBooting(false)
            mark('skeleton_hide')
          }, 220))
        }, wait))
    }

    const searchParams = new URLSearchParams(window.location.search)
    const nextSettings = buildSettingsFromUrlParams(useStore.getState().settings, searchParams)

    setSettings(nextSettings)

    if (hasUrlSettingParams(searchParams)) {
      clearUrlSettingParams(searchParams)

      const nextSearch = searchParams.toString()
      const nextUrl = `${window.location.pathname}${nextSearch ? `?${nextSearch}` : ''}${window.location.hash}`
      window.history.replaceState(null, '', nextUrl)
    }

    // 数据层已改为服务端持久化：先拿到 ERP 登录态（iframe 内由父页面下发），
    // 再初始化 store；否则所有请求都会 401。拿不到就渲染提示，不再走本地库。
    //
    // 重试策略（2026-12-10）：后端重启期间 /api/ai-studio/* 会返回 5xx 或连不上，
    // 以前这种失败被 `.catch` 统一当成「未获取到登录态」，且不重试 —— 用户只能按
    // F5 重新挂载组件才恢复。现在按错误性质分流：
    //   · 401 / 拿不到 ERP 登录态 → 真鉴权问题，重试无意义，直接提示
    //   · 其它（5xx / 网络 / 代理 ECONNREFUSED）→ 服务暂不可用，退避重试
    // 重试期间骨架不撤，后端就绪后自动恢复，用户无感。
    let cancelled = false
    let retryTimer: number | null = null
    let attempt = 0
    const MAX_RETRY = 7

    const runBoot = async () => {
      try {
        await initToken()
        // 拿到登录态后立刻校验：内存里这份 store（模块单例，ERP 路由切换不会重建）
        // 和本地缓存是否属于当前账号。换了账号就地切换（清缓存 + 重置 store），
        // 不整页重载，随后照常按新身份初始化。
        ensureIdentityMatchesStore()
        // 阶段 A：只等 tasks。返回即渲染卡片，骨架可以撤。
        // 以前这里等的是 initStore()（含 assets/ids、孤儿清理、草稿整图恢复），
        // 那些都不是首屏必需 —— 实测把骨架拖到 3.9s。
        await initStoreCritical()
        if (cancelled) return
        finishBoot()
        requestAnimationFrame(() => mark('first_frame_render'))
        attempt = 0

        // 阶段 B：全部转后台。不 await、失败不触发错误页 —— 用户已经能看到页面，
        // 配置/草稿晚到只需局部更新，不该把整页打回错误态。
        void (async () => {
          try {
            installProxyAuthFetch()
            await initStoreBackground()
            // 用户与权限先拿到，避免管理员在首屏几百毫秒内点设置被误拦
            await loadStudioUser()
            // 托管 Key 状态也要先拿到：画像选择在读它，晚到会导致首屏用错通道
            await loadServerConfig()
            // 普通用户拿到的是"代理视图"（只够构造请求：provider / apiMode / model / 代理地址），
            // 管理员额外拉整份配置。两者都不含 Key，Key 只在服务端。
            await loadStudioEntry()
            if (isStudioAdmin()) {
              const doc = await loadServerSettings().catch(() => null)
              const state = useStore.getState()
              // 启动时服务端是唯一真源：直接用服务端那份覆盖本地配置。
              // 这时用户还没开始编辑，不存在"冲掉未保存修改"的问题。
              if (doc?.has_server_settings && doc.settings) {
                state.setSettings(mergeServerSettingsInto(state.settings, doc.settings))
              }
            }
            // 服务端状态比首屏渲染晚到：刷一次 settings 引用，
            // 让各组件里 useMemo([settings]) 的画像选择重新计算。
            const initialState = useStore.getState()
            initialState.setSettings({ ...initialState.settings })
            useStore.getState().setAppMode('gallery')
            void maybeImportLegacyData()
          } catch (err) {
            // 后台失败只降级，不阻塞页面；控制台留痕便于排查
            console.warn('[workbench] 后台初始化未完成：', err)
          }
        })()
      } catch (err: unknown) {
        if (cancelled) return
        const message = err instanceof Error ? err.message : String(err)
        // 只有真正的鉴权失败才归为 auth；5xx / 网络错误都属于"服务暂时不可用"
        const isAuthFailure = /401|未获取到 ERP 登录态|Unauthorized/i.test(message)
        if (!isAuthFailure && attempt < MAX_RETRY) {
          const delay = Math.min(1000 * 2 ** attempt, 8000) // 1s → 2s → 4s → 8s → 8s
          attempt += 1
          retryTimer = window.setTimeout(() => { void runBoot() }, delay)
          return
        }
        setBootError({ kind: isAuthFailure ? 'auth' : 'service', message })
        // 兜底：彻底失败时也要撤骨架，绝不能永久盖住页面
        finishBoot()
      }
    }

    bootRunnerRef.current = () => { void runBoot() }
    void runBoot()

    return () => {
      cancelled = true
      if (retryTimer) window.clearTimeout(retryTimer)
    }
  }, [setSettings, bootKey])

  useEffect(() => () => {
    bootTimersRef.current.forEach((timer) => window.clearTimeout(timer))
    bootTimersRef.current = []
  }, [])

  useEffect(() => {
    const syncViewFromLocation = () => {
      if (window.location.hash.replace(/^#\/?/, '') === 'seedream-pro') {
        window.history.replaceState(null, '', `${window.location.pathname}${window.location.search}#/editor`)
      }
      setView(getAppViewFromHash())
    }
    syncViewFromLocation()
    window.addEventListener('hashchange', syncViewFromLocation)
    window.addEventListener('popstate', syncViewFromLocation)
    return () => {
      window.removeEventListener('hashchange', syncViewFromLocation)
      window.removeEventListener('popstate', syncViewFromLocation)
    }
  }, [])

  useEffect(() => {
    const preventPageImageDrag = (e: DragEvent) => {
      if ((e.target as HTMLElement | null)?.closest('img')) {
        e.preventDefault()
      }
    }

    document.addEventListener('dragstart', preventPageImageDrag)
    return () => document.removeEventListener('dragstart', preventPageImageDrag)
  }, [])

  const navigate = (nextView: AppView) => {
    setView(nextView)
    if (nextView === 'editor' || nextView === 'tagger') {
      const hash = `#/${nextView}`
      if (window.location.hash !== hash) window.location.hash = `/${nextView}`
      return
    }

    const nextUrl = `${window.location.pathname}${window.location.search}`
    window.history.pushState(null, '', nextUrl)
  }

  const handleBootRetry = () => {
    bootTimersRef.current.forEach((timer) => window.clearTimeout(timer))
    bootTimersRef.current = []
    setBootError(null)
    setBootLeaving(false)
    setBooting(true)
    bootFinishedRef.current = false
    bootStartRef.current = Date.now()
    bootRunnerRef.current?.()
  }

  if (bootError) {
    const isAuth = bootError.kind === 'auth'
    return (
      <div className="flex min-h-[var(--wb-vh,100vh)] items-center justify-center bg-gray-50 p-6 dark:bg-gray-950">
        <div className="max-w-md rounded-2xl border border-black/[0.06] bg-white p-6 text-center shadow-sm dark:border-white/[0.08] dark:bg-gray-900">
          <div className="mb-2 text-base font-semibold text-gray-900 dark:text-gray-100">
            {isAuth ? '未获取到登录态' : '服务暂时不可用'}
          </div>
          <p className="mb-4 text-sm leading-relaxed text-gray-500 dark:text-gray-400">
            {isAuth
              ? '图片工作台的数据存在服务器上，需要用 ERP 账号身份访问。请从 ERP 左侧菜单的「图片工作台」进入。'
              : '后端可能正在重启或网络异常。稍等片刻后点下方「重试」即可，不需要刷新页面。'}
          </p>
          <p className="break-all text-xs text-gray-400">{bootError.message}</p>
          {!isAuth && (
            <button
              type="button"
              onClick={handleBootRetry}
              className="mt-4 rounded-xl bg-[hsl(var(--primary))] px-4 py-2 text-sm font-medium text-white transition-opacity hover:opacity-90"
            >
              重试
            </button>
          )}
        </div>
      </div>
    )
  }

  return (
    <>
      {/* 首屏骨架：盖在真实内容之上，数据就绪后淡出。真实内容一直在下面渲染，
          这样骨架退场时版式已经就位，不会出现「先空后跳」。 */}
      {booting && (
        <div
          className={`fixed inset-0 z-[100] overflow-y-auto bg-[hsl(var(--background))] ${
            bootLeaving ? 'boot-skeleton-leaving' : ''
          }`}
        >
          <BootSkeleton embed={isEmbedMode} />
        </div>
      )}
      {!isEmbedMode && <Header activeView={view} onNavigate={navigate} />}
      {/* 嵌入模式：用 40px 极简导航条替代 80px Header，保留三个视图入口与设置，
          既不重复外层系统的导航，也不丢功能 */}
      {/* 嵌入模式：保留原 Header 的高度与占位（不省高度），只把内容换成
          居中三视图导航 + 右侧「设置」（位置与原 Header 最右侧一致） */}
      {isEmbedMode && (
        <>
          <header
            data-no-drag-select
            className="safe-area-top fixed left-0 right-0 top-0 z-40 border-b border-black/[0.06] bg-white/75 shadow-[0_1px_0_rgba(255,255,255,0.5)] backdrop-blur-2xl dark:border-white/[0.08] dark:bg-gray-950/80 dark:shadow-none"
          >
            <div className="safe-area-x safe-header-inner relative mx-auto flex max-w-7xl items-center justify-between gap-2 sm:gap-3">
              <nav className="absolute left-1/2 flex -translate-x-1/2 items-center gap-1">
                {(
                  [
                    ['home', '首页'],
                    ['editor', '图片编辑'],
                    ['tagger', 'AI 人物打标'],
                  ] as const
                ).map(([key, label]) => (
                  <button
                    key={key}
                    type="button"
                    onClick={() => navigate(key)}
                    className={`h-8 rounded-[10px] px-2.5 text-xs font-semibold transition sm:px-3 ${
                      view === key
                        ? 'bg-[hsl(var(--primary))] text-white shadow-sm'
                        : 'text-gray-500 hover:bg-black/[0.05] hover:text-gray-900 dark:text-gray-400 dark:hover:bg-white/[0.08] dark:hover:text-gray-100'
                    }`}
                  >
                    {label}
                  </button>
                ))}
              </nav>
              <div className="ml-auto flex shrink-0 items-center gap-1">
                {isAdmin && (
                  <Button
                    onClick={() => setShowSettings(true)}
                    variant="plain"
                    size="icon"
                    className="text-gray-600 hover:text-gray-900 dark:text-gray-400 dark:hover:text-gray-100"
                    aria-label="设置"
                  >
                    <SettingsIcon className="h-5 w-5" />
                  </Button>
                )}
              </div>
            </div>
          </header>
          {/* 与原 Header 完全一致的占位块：内容起始位置不变 */}
          <div className="safe-area-top invisible pointer-events-none" aria-hidden="true">
            <div className="safe-header-inner" />
          </div>
        </>
      )}
      <main
        data-home-main
        data-drag-select-surface
        className={view === 'home' ? 'home-main-with-dock pb-48 lg:pb-10' : 'pb-10'}
      >
        <div key={bootKey} className={`safe-area-x mx-auto lg:!px-6 ${view === 'editor' ? 'max-w-[96rem]' : 'max-w-7xl'}`}>
          {view === 'editor' ? (
            <ImageEditorPage />
          ) : view === 'tagger' ? (
            <SyntheticPerformerTaggerPage />
          ) : (
            <>
              <ReuseTaskLoader />
              <AmazonPlanner />
              <SearchBar />
              <TaskGrid />
            </>
          )}
        </div>
      </main>
      {view === 'home' && <InputBar />}
      <DetailModal />
      <Lightbox />
      {isAdmin && <SettingsModal scope={view === 'editor' ? 'editor' : 'home'} />}
      <ConfirmDialog />
      <Toast />
      <MaskEditorModal />
      <ImageContextMenu />
    </>
  )
}
