/**
 * ERP 前端接入 Tailwind，**仅为内嵌的图片工作台服务**。
 *
 * 关键约束（改之前务必读）：
 * 1. `preflight: false` —— preflight 是全局 reset，会重排 ERP 全站 antd 组件样式，必须关闭；
 * 2. `content` 只扫 `src/workbench`（外加 streamdown 产物），不扫 ERP 自己的代码，
 *    避免把 ERP 里的字符串误判成类名生成无用样式；
 * 3. `darkMode: 'class'` —— ERP 没有暗色模式，用 class 策略保证 `dark:` 变体永不激活，
 *    否则用户系统是深色时工作台会变黑而 ERP 仍是浅色，割裂；
 * 4. 工作台自己的全局样式（body/button/input 等）已在 `src/workbench/index.css` 里
 *    改写成 `#wb-root` 作用域，不会泄漏到 ERP。
 */
const appleGray = {
  50: '#f9f9fb',
  100: '#f2f2f7',
  200: '#e5e5ea',
  300: '#d1d1d6',
  400: '#aeaeb2',
  500: '#8e8e93',
  600: '#636366',
  700: '#48484a',
  800: '#2c2c2e',
  900: '#1c1c1e',
  950: '#09090b',
};

const brandScale = (prefix) => ({
  50: `hsl(var(--${prefix}-50) / <alpha-value>)`,
  100: `hsl(var(--${prefix}-100) / <alpha-value>)`,
  200: `hsl(var(--${prefix}-200) / <alpha-value>)`,
  300: `hsl(var(--${prefix}-300) / <alpha-value>)`,
  400: `hsl(var(--${prefix}-400) / <alpha-value>)`,
  500: `hsl(var(--${prefix}-500) / <alpha-value>)`,
  600: `hsl(var(--${prefix}-600) / <alpha-value>)`,
  700: `hsl(var(--${prefix}-700) / <alpha-value>)`,
  800: `hsl(var(--${prefix}-800) / <alpha-value>)`,
  900: `hsl(var(--${prefix}-900) / <alpha-value>)`,
  950: `hsl(var(--${prefix}-950) / <alpha-value>)`,
});

/** @type {import('tailwindcss').Config} */
export default {
  darkMode: 'class',
  content: ['./src/workbench/**/*.{js,ts,jsx,tsx}', './node_modules/streamdown/dist/*.js'],
  corePlugins: {
    preflight: false,
  },
  theme: {
    extend: {
      colors: {
        background: 'hsl(var(--background) / <alpha-value>)',
        border: 'hsl(var(--border) / <alpha-value>)',
        gray: appleGray,
        // blue 保留为 brand 的别名，兼容工作台里 200+ 处历史类名
        blue: brandScale('brand'),
        brand: brandScale('brand'),
        accent: brandScale('accent'),
        foreground: 'hsl(var(--foreground) / <alpha-value>)',
        input: 'hsl(var(--input) / <alpha-value>)',
        muted: {
          DEFAULT: 'hsl(var(--muted) / <alpha-value>)',
          foreground: 'hsl(var(--muted-foreground) / <alpha-value>)',
        },
        primary: {
          DEFAULT: 'hsl(var(--primary) / <alpha-value>)',
          foreground: 'hsl(var(--primary-foreground) / <alpha-value>)',
        },
        sidebar: {
          DEFAULT: 'hsl(var(--sidebar) / <alpha-value>)',
          foreground: 'hsl(var(--sidebar-foreground) / <alpha-value>)',
        },
      },
      fontFamily: {
        sans: ['var(--font-ui-sans)'],
        mono: ['var(--font-mono)'],
      },
    },
  },
  plugins: [],
}
