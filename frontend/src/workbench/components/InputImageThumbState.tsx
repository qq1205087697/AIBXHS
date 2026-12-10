/**
 * 参考图缩略图的「导入中 / 导入失败」占位态。
 *
 * 设计目标：任何情况下都不让浏览器画出损坏图片图标。
 * - pending：转圈 + 「导入中」，表示后台正在下载/转存
 * - error：醒目的错误态 + 简短原因，用户可删除后重试
 */
import type { InputImage } from '../types'

type Props = {
  image: InputImage
  /** 缩略图卡片尺寸类名，如 'h-full w-full' */
  className?: string
}

export default function InputImageThumbState({ image, className = '' }: Props) {
  const isPending = image.status === 'pending'
  return (
    <div
      className={`flex flex-col items-center justify-center gap-1 px-1 text-center ${
        isPending
          ? 'bg-blue-50/70 dark:bg-blue-500/[0.06]'
          : 'bg-red-50/80 dark:bg-red-500/[0.08]'
      } ${className}`}
      title={isPending ? '后台正在导入产品图…' : image.errorMessage || '导入失败'}
    >
      {isPending ? (
        <span className="h-5 w-5 animate-spin rounded-full border-2 border-blue-300/60 border-t-blue-500 dark:border-blue-400/30 dark:border-t-blue-300" />
      ) : (
        <svg className="h-5 w-5 text-red-400" fill="none" stroke="currentColor" viewBox="0 0 24 24">
          <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2}
            d="M12 9v4m0 4h.01M10.29 3.86 1.82 18a2 2 0 0 0 1.71 3h16.94a2 2 0 0 0 1.71-3L13.71 3.86a2 2 0 0 0-3.42 0z" />
        </svg>
      )}
      <span className={`text-[9px] leading-tight ${isPending ? 'text-blue-600 dark:text-blue-300' : 'text-red-600 dark:text-red-300'}`}>
        {isPending ? '导入中' : '导入失败'}
      </span>
    </div>
  )
}
