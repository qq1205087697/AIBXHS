/**
 * 跟随 ERP 主题色。
 *
 * ERP 的主题选择存在 **同源 localStorage** 的 `app-theme-index` 里
 * （`frontend/src/contexts/ThemeContext.tsx`），图片工作台作为 iframe 与它同源，
 * 所以不需要改 ERP、也不需要父页面 postMessage，直接读这个 key 即可。
 *
 * 做法：
 * 1. 用主题的 primary / primaryLight / primaryDark / primaryBg 推导出一整套
 *    `--brand-50 … --brand-950`（Tailwind 的 `brand-*` / 旧 `blue-*` 都指向它们）；
 * 2. `--primary`、`--brand-tint`、`--ios-blue-tint` 一并覆盖；
 * 3. `--accent-*`（提示 / 待保存）固定用珊瑚橙；当主题本身就是珊瑚橙时换成金色，
 *    避免"提示色 = 主色"糊成一片；
 * 4. 监听 `storage` 事件 → ERP 里切主题，iframe 立刻跟着变。
 */
export interface ErpThemePalette {
  name: string
  primary: string
  light: string
  dark: string
  bg: string
}

/** 与 ERP `themes` 数组顺序**必须一致**（索引即存储值） */
export const ERP_THEMES: ErpThemePalette[] = [
  { name: '紫罗兰', primary: '#7e57c2', light: '#b39ddb', dark: '#5e35b1', bg: '#f3e5f5' },
  { name: '天空蓝', primary: '#2196f3', light: '#90caf9', dark: '#1565c0', bg: '#e3f2fd' },
  { name: '翡翠绿', primary: '#009688', light: '#80cbc4', dark: '#00695c', bg: '#e0f2f1' },
  { name: '珊瑚橙', primary: '#ff7043', light: '#ffab91', dark: '#e64a19', bg: '#fbe9e7' },
  { name: '玫瑰红', primary: '#ec407a', light: '#f48fb1', dark: '#c2185b', bg: '#fce4ec' },
  { name: '青柠绿', primary: '#8bc34a', light: '#c5e1a5', dark: '#558b2f', bg: '#f1f8e9' },
]

const STORAGE_KEY = 'app-theme-index'
/** 珊瑚橙主题下改用金色做"注意"色 */
const ACCENT_CORAL = '#ff7043'
const ACCENT_GOLD = '#f5a524'

type Hsl = { h: number; s: number; l: number }

function hexToHsl(hex: string): Hsl {
  const value = hex.replace('#', '')
  const r = parseInt(value.slice(0, 2), 16) / 255
  const g = parseInt(value.slice(2, 4), 16) / 255
  const b = parseInt(value.slice(4, 6), 16) / 255
  const max = Math.max(r, g, b)
  const min = Math.min(r, g, b)
  const l = (max + min) / 2
  if (max === min) return { h: 0, s: 0, l: l * 100 }
  const d = max - min
  const s = l > 0.5 ? d / (2 - max - min) : d / (max + min)
  let h: number
  if (max === r) h = ((g - b) / d + (g < b ? 6 : 0)) / 6
  else if (max === g) h = ((b - r) / d + 2) / 6
  else h = ((r - g) / d + 4) / 6
  return { h: h * 360, s: s * 100, l: l * 100 }
}

function toRgb(c: Hsl): [number, number, number] {
  const h = ((c.h % 360) + 360) % 360 / 360
  const s = c.s / 100
  const l = c.l / 100
  if (s === 0) {
    const v = Math.round(l * 255)
    return [v, v, v]
  }
  const q = l < 0.5 ? l * (1 + s) : l + s - l * s
  const p = 2 * l - q
  const channel = (t: number) => {
    let x = t
    if (x < 0) x += 1
    if (x > 1) x -= 1
    if (x < 1 / 6) return p + (q - p) * 6 * x
    if (x < 1 / 2) return q
    if (x < 2 / 3) return p + (q - p) * (2 / 3 - x) * 6
    return p
  }
  return [
    Math.round(channel(h + 1 / 3) * 255),
    Math.round(channel(h) * 255),
    Math.round(channel(h - 1 / 3) * 255),
  ]
}

function rgbToHsl(rgb: [number, number, number]): Hsl {
  const hex = '#' + rgb.map((v) => Math.max(0, Math.min(255, Math.round(v))).toString(16).padStart(2, '0')).join('')
  return hexToHsl(hex)
}

/** 两色按比例混合（t=0 取 a，t=1 取 b） */
function mix(a: Hsl, b: Hsl, t: number): Hsl {
  const ra = toRgb(a)
  const rb = toRgb(b)
  return rgbToHsl([
    ra[0] + (rb[0] - ra[0]) * t,
    ra[1] + (rb[1] - ra[1]) * t,
    ra[2] + (rb[2] - ra[2]) * t,
  ])
}

/** 保留一位小数：整数取整会让 #009688 这类颜色偏 3/255，肉眼能看出来 */
function css(c: Hsl): string {
  const round = (value: number) => Math.round(value * 10) / 10
  return `${round(c.h)} ${round(c.s)}% ${round(c.l)}%`
}

const WHITE: Hsl = { h: 0, s: 0, l: 100 }

/** 深色阶按 HSL 压明度（保持饱和度，混黑会发灰） */
function shade(c: Hsl, dl: number): Hsl {
  return { h: c.h, s: c.s, l: Math.max(c.l + dl, 8) }
}

/** 由主色推导 50–950 色阶：浅侧向白混、深侧向压明度，保证单调且不依赖主题是否给全变体 */
function buildRamp(primary: Hsl, dark: Hsl): Record<string, string> {
  const ramp: Record<string, Hsl> = {
    50: mix(primary, WHITE, 0.92),
    100: mix(primary, WHITE, 0.8),
    200: mix(primary, WHITE, 0.62),
    300: mix(primary, WHITE, 0.4),
    400: mix(primary, WHITE, 0.22),
    500: mix(primary, WHITE, 0.08),
    600: primary,
    700: dark,
    800: shade(dark, -9),
    900: shade(shade(dark, -9), -9),
    950: shade(shade(shade(dark, -9), -9), -8),
  }
  const out: Record<string, string> = {}
  for (const [step, color] of Object.entries(ramp)) out[step] = css(color)
  return out
}

function rampFromBase(base: Hsl): Record<string, string> {
  return buildRamp(base, shade(base, -18))
}

function hueDistance(a: number, b: number): number {
  const d = Math.abs(((a - b) % 360 + 360) % 360)
  return Math.min(d, 360 - d)
}

/** 当前生效的 ERP 主题（?theme=N 仅用于预览/联调） */
export function currentErpTheme(): ErpThemePalette {
  let index: number | null = null
  try {
    const param = new URLSearchParams(window.location.search).get('theme')
    if (param !== null && param !== '') {
      const parsed = Number.parseInt(param, 10)
      if (Number.isFinite(parsed)) index = parsed
    }
  } catch {
    /* ignore */
  }
  if (index === null) {
    try {
      const saved = window.localStorage.getItem(STORAGE_KEY)
      index = saved === null ? 0 : Number.parseInt(saved, 10)
    } catch {
      index = 0
    }
  }
  return ERP_THEMES[index] ?? ERP_THEMES[0]
}

/** 把主题写进 CSS 变量（失败也不影响页面） */
export function applyErpTheme(): ErpThemePalette {
  const theme = currentErpTheme()
  if (typeof document === 'undefined') return theme
  const root = document.documentElement
  const primary = hexToHsl(theme.primary)

  const brand = buildRamp(primary, hexToHsl(theme.dark))
  for (const [step, value] of Object.entries(brand)) root.style.setProperty(`--brand-${step}`, value)

  const accentBase = hueDistance(primary.h, hexToHsl(ACCENT_CORAL).h) < 22 ? ACCENT_GOLD : ACCENT_CORAL
  const accent = rampFromBase(hexToHsl(accentBase))
  for (const [step, value] of Object.entries(accent)) root.style.setProperty(`--accent-${step}`, value)

  // 主色始终用主题原色（600 档 = ERP 的 primary），保证与 ERP 完全一致
  const dark = typeof window !== 'undefined' && window.matchMedia
    ? window.matchMedia('(prefers-color-scheme: dark)').matches
    : false
  const primaryStep = brand['600']
  const accentStep = accent['600']

  root.style.setProperty('--primary', primaryStep)
  root.style.setProperty('--primary-foreground', '0 0% 100%')
  root.style.setProperty('--accent', accentStep)
  root.style.setProperty('--accent-foreground', dark ? '20 40% 12%' : '0 0% 100%')
  root.style.setProperty('--brand-tint', `${primaryStep} / ${dark ? 0.16 : 0.11}`)
  root.style.setProperty('--ios-blue-tint', `${primaryStep} / ${dark ? 0.14 : 0.11}`)
  root.style.setProperty('--accent-tint', `${accentStep} / ${dark ? 0.14 : 0.1}`)
  root.dataset.erpTheme = theme.name
  return theme
}

/** ERP 里切换主题 / 系统切深浅色后同步过来 */
export function watchErpTheme(): void {
  window.addEventListener('storage', (event) => {
    if (event.key && event.key !== STORAGE_KEY) return
    applyErpTheme()
  })
  window.matchMedia?.('(prefers-color-scheme: dark)').addEventListener?.('change', () => {
    applyErpTheme()
  })
}
