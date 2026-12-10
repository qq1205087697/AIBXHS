/**
 * 首屏启动骨架。
 *
 * 进入图片工作台时要先拿 ERP 登录态 → 拉任务/资产/配置（initStore），
 * 这段时间原来渲染的是「空页面 + 空态文案」，数据到了再一次性铺满，
 * 观感就是内容突然跳出来。这里先用同构骨架占住版式，数据就绪后淡出。
 *
 * 只画结构不画内容：高度、栅格、卡片比例与首页保持一致，避免切换时位移。
 */
type Props = {
  /** iframe 嵌入模式：外层 ERP 已有顶栏，不再画 80px Header 占位 */
  embed?: boolean
}

const CARD_SKELETONS = [0, 1, 2, 3, 4, 5]

export default function BootSkeleton({ embed = false }: Props) {
  return (
    <div
      className="min-h-[var(--wb-vh,100vh)] bg-[hsl(var(--background))]"
      role="status"
      aria-live="polite"
      aria-label="正在加载图片工作台"
    >
      {embed ? (
        <div className="safe-area-top" />
      ) : (
        // Header 占位：画出 logo / 导航胶囊的粗略结构，退场时不至于「白条突然长出内容」
        <div className="h-20 border-b border-black/[0.06] dark:border-white/[0.08]">
          <div className="safe-area-x mx-auto flex h-full max-w-7xl items-center justify-between gap-4">
            <div className="flex items-center gap-2">
              <div className="skeleton-shimmer h-8 w-8 rounded-xl" />
              <div className="skeleton-shimmer h-4 w-28 rounded" />
            </div>
            <div className="flex items-center gap-2">
              <div className="skeleton-shimmer h-8 w-16 rounded-[10px]" />
              <div className="skeleton-shimmer h-8 w-16 rounded-[10px]" />
              <div className="skeleton-shimmer h-8 w-20 rounded-[10px]" />
            </div>
            <div className="skeleton-shimmer h-8 w-8 rounded-full" />
          </div>
        </div>
      )}

      <div className="safe-area-x mx-auto max-w-7xl pb-16 pt-6">
        <div className="flex items-center gap-2 text-xs font-medium text-gray-400 dark:text-gray-500">
          <span className="h-3.5 w-3.5 animate-spin rounded-full border-2 border-gray-300/80 border-t-gray-500 dark:border-white/20 dark:border-t-white/70" />
          正在加载工作台…
        </div>

        {/* 策划区 */}
        <div className="mt-5 rounded-2xl border border-black/[0.06] bg-white p-4 dark:border-white/[0.08] dark:bg-gray-900">
          <div className="skeleton-shimmer h-4 w-32 rounded-md" />
          <div className="skeleton-shimmer mt-3 h-24 w-full rounded-xl" />
          <div className="mt-3 flex gap-2">
            <div className="skeleton-shimmer h-9 w-24 rounded-xl" />
            <div className="skeleton-shimmer h-9 w-24 rounded-xl" />
          </div>
        </div>

        {/* 搜索/筛选条 */}
        <div className="skeleton-shimmer mt-5 h-10 w-full rounded-xl" />

        {/* 作品网格：图区固定 170px（与 TaskCard 一致），避免骨架退场时卡片高度塌缩 */}
        <div className="mt-5 grid grid-cols-1 gap-4 sm:grid-cols-2 2xl:grid-cols-3">
          {CARD_SKELETONS.map((key) => (
            <div
              key={key}
              className="overflow-hidden rounded-2xl border border-black/[0.06] bg-white dark:border-white/[0.08] dark:bg-gray-900"
            >
              <div className="skeleton-shimmer h-[170px] w-full" />
              <div className="space-y-2 p-3">
                <div className="skeleton-shimmer h-3 w-3/4 rounded" />
                <div className="skeleton-shimmer h-3 w-1/3 rounded" />
              </div>
            </div>
          ))}
        </div>
      </div>
    </div>
  )
}
