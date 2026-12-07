// 视频严格比例尺寸计算（与后端成片裁剪算法保持一致）

const RATIO_FRACTIONS: Record<string, [number, number]> = {
  '16:9': [16, 9],
  '9:16': [9, 16],
  '1:1': [1, 1],
  '4:3': [4, 3],
  '3:4': [3, 4],
  '21:9': [7, 3],
}

/** 按指定比例取最大偶数倍尺寸；未识别的比例原样返回 */
export const strictDims = (w: number, h: number, ratio?: string | null): { w: number; h: number } => {
  if (!w || !h) return { w, h }
  const key = ratio === 'auto' ? '9:16' : ratio || ''
  const frac = RATIO_FRACTIONS[key]
  if (!frac) return { w, h }
  const [rw, rh] = frac
  let k = Math.min(Math.floor(w / rw), Math.floor(h / rh))
  k -= k % 2
  if (k <= 0) return { w, h }
  return { w: rw * k, h: rh * k }
}

/** 按宽高比就近归一到标准比例（用于回显历史估算尺寸）；偏差超过 3% 视为非标准比例，原样返回 */
export const snapDimsToStandardRatio = (w: number, h: number): { w: number; h: number } => {
  if (!w || !h) return { w, h }
  let bestKey = ''
  let bestDiff = Infinity
  for (const [key, [rw, rh]] of Object.entries(RATIO_FRACTIONS)) {
    const diff = Math.abs(w / h - rw / rh) / (rw / rh)
    if (diff < bestDiff) {
      bestDiff = diff
      bestKey = key
    }
  }
  if (!bestKey || bestDiff > 0.03) return { w, h }
  return strictDims(w, h, bestKey)
}
