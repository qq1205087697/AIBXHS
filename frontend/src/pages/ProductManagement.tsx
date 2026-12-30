import React, { useState, useEffect, useRef, useCallback, useMemo } from 'react'
import { Card, Table, Button, Modal, Form, Input, Select, Switch, message, Popconfirm, Space, Tag, InputNumber, Drawer, Checkbox, Image, Tooltip, Divider, Transfer, Dropdown, MenuProps, Progress, Descriptions, Pagination, DatePicker, Popover, Spin, AutoComplete, Empty, Alert } from 'antd'
import dayjs, { Dayjs } from 'dayjs'
import { PlusOutlined, DeleteOutlined, EditOutlined, SearchOutlined, SettingOutlined, HolderOutlined, AppstoreOutlined, ShopOutlined, DownOutlined, EyeOutlined, InboxOutlined, DownloadOutlined, UploadOutlined, ExportOutlined, LoadingOutlined, FilterOutlined, VideoCameraOutlined, SyncOutlined, GlobalOutlined, CheckCircleOutlined, ExclamationCircleOutlined, CloseOutlined } from '@ant-design/icons'
import type { ColumnsType } from 'antd/es/table'
import { Resizable, ResizeCallbackData } from 'react-resizable'
import { productsApi, storesApi, storeGroupsApi, inventoryBatchesApi, productBindingsApi, shipmentsApi, suppliersApi, operationLogsApi, videoBindingApi, PlatformSkuEntry } from '../api'
import PlatformSkuSelector, { skuKey } from '../components/PlatformSkuSelector'
import apiClient from '../api'
import { loadCustomPlatforms, saveCustomPlatform } from '../utils/customPlatforms'
import { confirmLanguageMismatch, confirmLanguageUnknown, getLanguageMismatch, getLanguageUnknown } from '../utils/languageMismatch'
import { useTheme } from '../contexts/ThemeContext'
import { useAuth } from '../contexts/AuthContext'
import { VideosUpload } from '../components/TosUpload'
import { COLOR_OPTIONS } from './ProductDevelopmentCreate'
import ImagesUpload from '../components/ImagesUpload'
import ImageGallery from '../components/ImageGallery'
import VideoGallery from '../components/VideoGallery'
import { useResponsive } from '../hooks/useResponsive'

// 产品基本信息-颜色下拉建议（与开发机器人添加新品页同一份色板，允许自由输入自定义颜色）
const PRODUCT_COLOR_OPTIONS = COLOR_OPTIONS.map((c) => ({ label: c, value: c }))

interface Product {
  id: number
  product_code: string
  name: string
  name_en: string
  product_type: string | string[]
  product_attribute: string
  category: string
  product_category?: string
  parent_code?: string
  parent_title?: string
  /** 颜色（基本信息字段；开发机器人新品颜色会同步写入） */
  color?: string
  /** 详情接口返回的平台信息行（含站点语言/翻译状态） */
  platform_products?: PlatformProduct[]
  brand: string
  supplier: string
  purchase_price: number | null
  sale_price: number | null
  main_image: string
  images?: string[]
  video_url: string
  /** 产品视频列表（最多 6 个，AI视频「绑定至产品」写入） */
  videos?: string[]
  /** A+ 图片列表（产品详情页展示/编辑） */
  aplus_images?: string[]
  weight: number | null
  length: number | null
  width: number | null
  height: number | null
  status: string
  is_robot_monitored: boolean
  no_accessory?: boolean
  created_at: string
  platform_count: number
  local_quantity: number
  store_group_quantity?: number
  local_warehouse: string
  local_inbound_date: string
  local_stock_age: number | null
  local_value: number | null
  replenishment_quantity: number
  purchased_quantity: number
}

interface PlatformProduct {
  id: number
  platform: string
  store_ids: number[]
  store_names: string[]
  platform_product_id: string
  asin: string
  sku: string
  title: string
  highlight: string
  title_en: string
  image_url: string
  images?: string[]
  description: string
  bullet_points: string
  keywords: string
  currency: string
  price: number | null
  cost_price: number | null
  status: string
  sync_status: string
  created_at: string
  is_uploaded_to_platform: boolean
  is_merged_variant: boolean
  lang?: string
  lang_label?: string
  site?: string
  translate_status?: '' | 'pending' | 'success' | 'failed' | string
  manual_locked?: boolean
  translated_at?: string
  extra_data?: Record<string, any>
}

interface MergeVariantRow {
  productId: number
  productCode: string
  productName: string
  parentCode: string
  parentTitle: string
  amazonProducts: PlatformProduct[]
}

/** 合并做变体下拉选项：所有勾选产品共有的 Amazon 店铺，且排除任一产品已合并变体（是）的店铺 */
function buildMergeVariantStoreOptions(rows: MergeVariantRow[]): { value: number; label: string }[] {
  if (rows.length === 0) return []
  const storeMaps = rows.map(row => {
    const map = new Map<number, { label: string; merged: boolean }>()
    row.amazonProducts.forEach(pp => {
      const ids = pp.store_ids || []
      ids.forEach((sid, idx) => {
        const label = (pp.store_names || [])[idx] || `店铺ID:${sid}`
        const merged = !!pp.is_merged_variant
        const current = map.get(sid)
        if (current) {
          if (merged) current.merged = true
        } else {
          map.set(sid, { label, merged })
        }
      })
    })
    return map
  })
  const options: { value: number; label: string }[] = []
  storeMaps[0].forEach((info, sid) => {
    if (info.merged) return
    if (storeMaps.every(m => {
      const hit = m.get(sid)
      return !!hit && !hit.merged
    })) {
      options.push({ value: sid, label: info.label })
    }
  })
  return options.sort((a, b) => a.label.localeCompare(b.label, 'zh-CN'))
}

function findMergeVariantPlatformProduct(row: MergeVariantRow, storeId: number): PlatformProduct | undefined {
  return row.amazonProducts.find(
    pp => (pp.store_ids || []).includes(storeId) && !pp.is_merged_variant
  )
}

// ===== 产品操作日志：字段中文名、值格式化与前后差异 =====
const OPERATION_LOG_FIELD_LABELS: Record<string, string> = {
  product_code: '产品编码',
  name: '产品名称',
  name_en: '英文名称',
  product_type: '产品类型',
  product_attribute: '产品属性',
  category: '分类',
  product_category: '类目',
  parent_code: '父体编码',
  parent_title: '父标题',
  color: '颜色',
  brand: '品牌',
  supplier: '供应商',
  purchase_price: '采购价',
  sale_price: '建议售价',
  main_image: '主图',
  images: '产品图片',
  video_url: '产品视频',
  videos: '产品视频列表',
  aplus_images: 'A+图片',
  weight: '重量',
  length: '长',
  width: '宽',
  height: '高',
  status: '状态',
  is_robot_monitored: '差评监控',
  no_accessory: '是否无配件',
  local_quantity: '本地库存',
  local_warehouse: '本地仓库',
  local_inbound_date: '本地入库日期',
  local_stock_age: '本地库龄',
  platform: '平台',
  platform_product_id: '平台商品ID',
  sku: 'SKU',
  asin: 'ASIN',
  spu: 'SPU',
  title: '标题',
  title_en: '英文标题',
  highlight: '亮点',
  image_url: '图片地址',
  description: '产品描述',
  bullet_points: '五点描述',
  keywords: '关键词',
  store_id: '店铺',
  store_ids: '店铺',
  currency: '货币',
  price: '售价',
  cost_price: '成本价',
  is_uploaded_to_platform: '是否已上传平台',
  is_merged_variant: '是否已合并变体',
  extra_data: '扩展数据',
}

const OPERATION_LOG_TARGET_LABELS: Record<string, string> = {
  product: '产品',
  platform_product: '平台商品',
  batch_import: '批量导入',
}

const OPERATION_LOG_ACTION_LABELS: Record<string, string> = {
  create: '创建',
  update: '更新',
  delete: '删除',
  confirm: '确认',
  cancel: '取消',
  batch_import: '批量导入',
}

function parseOperationLogData(raw: any): Record<string, any> {
  if (!raw) return {}
  if (typeof raw === 'string') {
    try {
      const parsed = JSON.parse(raw)
      return parsed && typeof parsed === 'object' && !Array.isArray(parsed) ? parsed : {}
    } catch {
      return {}
    }
  }
  return typeof raw === 'object' && !Array.isArray(raw) ? raw : {}
}

const OPERATION_LOG_BOOL_FIELDS = new Set(['is_robot_monitored', 'no_accessory', 'is_uploaded_to_platform', 'is_merged_variant'])

function normalizeOperationLogValue(field: string, value: any): string {
  if (value === null || value === undefined || value === '') return ''
  if (OPERATION_LOG_BOOL_FIELDS.has(field)) {
    if (value === true || value === 1 || value === '1' || value === 'true' || value === '是') return 'true'
    if (value === false || value === 0 || value === '0' || value === 'false' || value === '否') return 'false'
  }
  if (Array.isArray(value) && value.length === 0) return ''
  if (typeof value === 'object') {
    try {
      const text = JSON.stringify(value)
      return text === '{}' || text === '[]' ? '' : text
    } catch {
      return String(value)
    }
  }
  return String(value)
}

function formatOperationLogValue(field: string, value: any, targetType?: string, maxLen: number = 200): string {
  if (value === null || value === undefined || value === '' || value === 'None') return '空'
  if (Array.isArray(value)) {
    if (field === 'images' || field === 'aplus_images' || field === 'videos') {
      const unit = field === 'videos' ? '个' : '张'
      if (maxLen <= 100) return `${value.length}${unit}`
      if (value.length === 0) return '空'
      const joined = value.map((v: any) => (v && typeof v === 'object' ? JSON.stringify(v) : String(v))).join('、')
      const text = `${value.length}${unit}：${joined}`
      return text.length > maxLen ? `${text.slice(0, maxLen)}…` : text
    }
    if (value.length === 0) return '空'
    const joined = value.map((v: any) => (v && typeof v === 'object' ? JSON.stringify(v) : String(v))).join('、')
    return joined.length > maxLen ? `${joined.slice(0, maxLen)}…` : joined
  }
  if (field === 'main_image' || field === 'video_url') {
    if (maxLen <= 100) return String(value).trim() ? '有' : '空'
    const text = String(value)
    return text.length > maxLen ? `${text.slice(0, maxLen)}…` : text
  }
  if (field === 'extra_data') {
    if (typeof value === 'object') return Object.keys(value || {}).length ? '有' : '空'
    return String(value).trim() ? '有' : '空'
  }
  if (OPERATION_LOG_BOOL_FIELDS.has(field)) {
    if (value === true || value === 1 || value === '1' || value === 'true' || value === '是') return '是'
    if (value === false || value === 0 || value === '0' || value === 'false' || value === '否') return '否'
  }
  if (typeof value === 'boolean') return value ? '是' : '否'
  if (field === 'product_type') {
    const mapping: Record<string, string> = { finished: '成品', accessory: '配件', consumable: '耗材' }
    return String(value).split(',').map(p => mapping[p.trim()] || p.trim()).filter(Boolean).join('、') || String(value)
  }
  if (field === 'product_attribute') {
    return ({ general: '通货', custom: '定制品' } as Record<string, string>)[String(value)] || String(value)
  }
  if (field === 'status') {
    if (targetType === 'platform_product') {
      return ({ on_sale: '在售', off_sale: '停售', deleted: '已删除', active: '在售', inactive: '停售', archived: '停售' } as Record<string, string>)[String(value)] || String(value)
    }
    return ({ active: '启用', inactive: '停用', archived: '归档' } as Record<string, string>)[String(value)] || String(value)
  }
  const text = typeof value === 'object' ? JSON.stringify(value) : String(value)
  return text.length > maxLen ? `${text.slice(0, maxLen)}…` : text
}

interface OperationLogChangeRow {
  field: string
  label: string
  oldText: string
  newText: string
}

function buildOperationLogRows(log: any, onlyChanged: boolean, maxLen: number = 200): OperationLogChangeRow[] {
  const before = parseOperationLogData(log?.before_data)
  const after = parseOperationLogData(log?.after_data)
  const beforeKeys = Object.keys(before)
  const afterKeys = Object.keys(after)
  const bothSides = beforeKeys.length > 0 && afterKeys.length > 0
  const keySet = new Set([...beforeKeys, ...afterKeys])
  const preferredKeys = Object.keys(OPERATION_LOG_FIELD_LABELS).filter(k => keySet.has(k))
  const extraKeys = Array.from(keySet).filter(k => !OPERATION_LOG_FIELD_LABELS[k]).sort()
  const rows: OperationLogChangeRow[] = []
  for (const key of [...preferredKeys, ...extraKeys]) {
    const oldVal = before[key]
    const newVal = after[key]
    const changed = normalizeOperationLogValue(key, oldVal) !== normalizeOperationLogValue(key, newVal)
    const oldText = formatOperationLogValue(key, oldVal, log?.target_type, maxLen)
    const newText = formatOperationLogValue(key, newVal, log?.target_type, maxLen)
    if (onlyChanged) {
      if (!bothSides || !changed) continue
    } else if (bothSides) {
      if (!changed) continue
    } else if (oldText === '空' && newText === '空') {
      continue
    }
    rows.push({ field: key, label: OPERATION_LOG_FIELD_LABELS[key] || key, oldText, newText })
  }
  return rows
}

function getOperationLogChanges(log: any): OperationLogChangeRow[] {
  return buildOperationLogRows(log, true, 60)
}

function getOperationLogDetailRows(log: any): OperationLogChangeRow[] {
  return buildOperationLogRows(log, false, 800)
}

interface Store {
  id: number
  name: string
  inventory_name?: string
  platform?: string
  site?: string
  group_id?: number | null
  group_name?: string
}

interface StoreGroup {
  id: number
  name: string
  description: string
  store_count: number
}

interface ColumnState {
  key: string
  title: string
  visible: boolean
  width?: number
  minWidth?: number
  fixed?: 'left' | 'right'
}

// 平台商品列表的列状态
const defaultPpColumns: ColumnState[] = [
  { key: 'image_url', title: '图片', visible: true, width: 70, minWidth: 70 },
  { key: 'platform', title: '平台', visible: true, width: 90 },
  { key: 'store_names', title: '店铺', visible: true, width: 220 },
  { key: 'asin', title: 'ASIN', visible: true, width: 130 },
  { key: 'sku', title: 'SKU', visible: true, width: 140 },
  { key: 'title', title: '标题', visible: true, width: 300 },
  { key: 'highlight', title: '亮点', visible: true, width: 260 },
  { key: 'price', title: '售价', visible: true, width: 110 },
  { key: 'status', title: '状态', visible: true, width: 90 },
  { key: 'is_uploaded_to_platform', title: '是否已上传平台', visible: true, width: 130, minWidth: 110 },
  { key: 'is_merged_variant', title: '是否已合并变体', visible: true, width: 130, minWidth: 110 },
]

const defaultColumns: ColumnState[] = [
  { key: 'main_image', title: '图片', visible: true, width: 70, minWidth: 70 },
  { key: 'product_code', title: '产品编码', visible: true, width: 180, minWidth: 150 },
  { key: 'name', title: '产品名称', visible: true, width: 200, minWidth: 150 },
  { key: 'name_en', title: '英文名称', visible: false, width: 200, minWidth: 150 },
  { key: 'product_type', title: '产品类型', visible: true, width: 120, minWidth: 100 },
  { key: 'product_attribute', title: '产品属性', visible: true, width: 120, minWidth: 100 },
  { key: 'category', title: '分类', visible: true, width: 120, minWidth: 100 },
  { key: 'parent_code', title: '父体编码', visible: true, width: 130, minWidth: 110 },
  { key: 'parent_title', title: '父标题', visible: true, width: 160, minWidth: 130 },
  { key: 'product_category', title: '类目', visible: true, width: 120, minWidth: 100 },
  { key: 'brand', title: '品牌', visible: true, width: 120, minWidth: 100 },
  { key: 'supplier', title: '供应商', visible: true, width: 120, minWidth: 100 },
  { key: 'purchase_price', title: '采购价', visible: true, width: 110, minWidth: 90 },
  { key: 'sale_price', title: '建议售价', visible: true, width: 110, minWidth: 90 },
  { key: 'local_quantity', title: '库存数量', visible: true, width: 100, minWidth: 80 },
  { key: 'replenishment_quantity', title: '补货数量', visible: true, width: 100, minWidth: 80 },
  { key: 'purchased_quantity', title: '已采购数量', visible: true, width: 110, minWidth: 90 },
  { key: 'local_warehouse', title: '仓库', visible: false, width: 120, minWidth: 100 },
  { key: 'local_inbound_date', title: '入库日期', visible: false, width: 130, minWidth: 110 },
  { key: 'local_stock_age', title: '库龄(天)', visible: false, width: 100, minWidth: 80 },
  { key: 'local_value', title: '货值', visible: true, width: 120, minWidth: 100 },
  { key: 'platform_count', title: '平台数', visible: true, width: 100, minWidth: 80 },
  { key: 'status', title: '状态', visible: true, width: 100, minWidth: 80 },
  { key: 'created_at', title: '创建时间', visible: true, width: 170, minWidth: 150 },
]

const platformOptions = [
  { label: 'Amazon', value: 'amazon' },
  { label: 'Ozon', value: 'ozon' },
  { label: 'eBay', value: 'ebay' },
  { label: 'Walmart', value: 'walmart' },
  { label: 'Shopify', value: 'shopify' },
  { label: 'Shopee', value: 'shopee' },
  { label: 'Lazada', value: 'lazada' },
  { label: 'TikTok', value: 'tiktok' },
  { label: 'Temu半托', value: 'temu_half' },
  { label: 'Temu全托', value: 'temu_full' },
  { label: 'SHEIN半托', value: 'shein_half' },
  { label: 'SHEIN全托', value: 'shein_full' },
  { label: '速卖通半托', value: 'aliexpress_half' },
  { label: '速卖通全托', value: 'aliexpress_full' },
  { label: '其他', value: 'other' },
]

const platformColorMap: Record<string, string> = {
  amazon: 'orange',
  ozon: 'blue',
  ebay: 'blue',
  walmart: 'yellow',
  shopify: 'green',
  shopee: 'red',
  lazada: 'purple',
  tiktok: 'cyan',
  temu_half: 'volcano',
  temu_full: 'magenta',
  shein_half: 'geekblue',
  shein_full: 'purple',
  aliexpress_half: 'gold',
  aliexpress_full: 'orange',
  other: 'default',
}

// 平台显示名称映射
const platformLabelMap: Record<string, string> = {
  amazon: 'Amazon',
  ozon: 'Ozon',
  ebay: 'eBay',
  walmart: 'Walmart',
  shopify: 'Shopify',
  shopee: 'Shopee',
  lazada: 'Lazada',
  tiktok: 'TikTok',
  temu: 'Temu',
  temu_half: 'Temu半托',
  temu_full: 'Temu全托',
  shein_half: 'SHEIN半托',
  shein_full: 'SHEIN全托',
  aliexpress_half: '速卖通半托',
  aliexpress_full: '速卖通全托',
  other: '其他',
}

// 货币单位选项（含货币符号）
const currencyOptions = [
  { label: 'USD - 美元 ($)', value: 'USD' },
  { label: 'CNY - 人民币 (¥)', value: 'CNY' },
  { label: 'EUR - 欧元 (€)', value: 'EUR' },
  { label: 'GBP - 英镑 (£)', value: 'GBP' },
  { label: 'JPY - 日元 (¥)', value: 'JPY' },
  { label: 'CAD - 加拿大元 (C$)', value: 'CAD' },
  { label: 'AUD - 澳大利亚元 (A$)', value: 'AUD' },
  { label: 'MXN - 墨西哥比索 (MX$)', value: 'MXN' },
  { label: 'BRL - 巴西雷亚尔 (R$)', value: 'BRL' },
  { label: 'RUB - 俄罗斯卢布 (₽)', value: 'RUB' },
  { label: 'INR - 印度卢比 (₹)', value: 'INR' },
  { label: 'AED - 阿联酋迪拉姆 (د.إ)', value: 'AED' },
  { label: 'SAR - 沙特里亚尔 (﷼)', value: 'SAR' },
  { label: 'SEK - 瑞典克朗 (kr)', value: 'SEK' },
  { label: 'PLN - 波兰兹罗提 (zł)', value: 'PLN' },
  { label: 'TRY - 土耳其里拉 (₺)', value: 'TRY' },
  { label: 'SGD - 新加坡元 (S$)', value: 'SGD' },
  { label: 'NZD - 新西兰元 (NZ$)', value: 'NZD' },
  { label: 'HKD - 港币 (HK$)', value: 'HKD' },
  { label: 'TWD - 新台币 (NT$)', value: 'TWD' },
]

const currencySymbolMap: Record<string, string> = {
  USD: '$',
  CNY: '¥',
  RMB: '¥',
  EUR: '€',
  GBP: '£',
  JPY: '¥',
  CAD: 'C$',
  AUD: 'A$',
  MXN: 'MX$',
  BRL: 'R$',
  RUB: '₽',
  INR: '₹',
  AED: 'د.إ',
  SAR: '﷼',
  SEK: 'kr',
  PLN: 'zł',
  TRY: '₺',
  SGD: 'S$',
  NZD: 'NZ$',
  HKD: 'HK$',
  TWD: 'NT$',
}

const formatCurrencyPrice = (price: number | null, currency?: string) => {
  if (price == null) return '-'
  const code = (currency || '').trim().toUpperCase()
  const symbol = currencySymbolMap[code]
  return symbol ? `${symbol}${price.toFixed(2)}` : `${currency || ''}${price.toFixed(2)}`
}

const ResizableTitle = (props: any) => {
  const { onResize, width, minWidth, ...restProps } = props

  if (!width) {
    return <th {...restProps} />
  }

  return (
    <Resizable
      width={width}
      height={0}
      minConstraints={[minWidth || 80, 0]}
      handle={
        <span
          className="react-resizable-handle"
          onClick={(e) => {
            e.stopPropagation()
          }}
        />
      }
      onResize={onResize}
      draggableOpts={{ enableUserSelectHack: false }}
    >
      <th {...restProps} />
    </Resizable>
  )
}

// 判断产品类型
const isFinishedProduct = (product?: { product_type?: string | string[] } | null) => {
  if (!product?.product_type) return false
  const types = Array.isArray(product.product_type) ? product.product_type : product.product_type.split(',')
  return types.includes('finished')
}

const isAccessoryProduct = (product?: { product_type?: string | string[] } | null) => {
  if (!product?.product_type) return false
  const types = Array.isArray(product.product_type) ? product.product_type : product.product_type.split(',')
  return types.includes('accessory')
}

// 高级筛选条件
interface AdvancedFilterCondition {
  id: number
  field: string
  operator: string
  value: string
  extra_value?: string  // 用于 store_group_stock 字段的店铺分组ID
}

// 筛选字段选项
const filterFieldOptions = [
  { label: '库存数量', value: 'local_quantity' },
  { label: '店铺分组库存', value: 'store_group_stock' },
  { label: '产品编码', value: 'product_code' },
  { label: '产品名称', value: 'name' },
  { label: '产品类型', value: 'product_type' },
  { label: '分类', value: 'category' },
  { label: '类目', value: 'product_category' },
  { label: '父体编码', value: 'parent_code' },
  { label: '父标题', value: 'parent_title' },
  { label: '品牌', value: 'brand' },
  { label: '货值', value: 'local_value' },
  { label: '补货数量', value: 'replenishment_quantity' },
  { label: '已采购数量', value: 'purchased_quantity' },
  { label: '平台数', value: 'platform_count' },
  { label: '状态', value: 'status' },
  { label: '配件绑定情况', value: 'accessory_binding' },
  { label: '视频', value: 'video_binding' },
]

// 操作符选项
const filterOperatorOptions = [
  { label: '等于', value: 'eq' },
  { label: '不等于', value: 'neq' },
  { label: '大于', value: 'gt' },
  { label: '大于等于', value: 'gte' },
  { label: '小于', value: 'lt' },
  { label: '小于等于', value: 'lte' },
  { label: '包含', value: 'contains' },
  { label: '不包含', value: 'not_contains' },
]

// 有固定候选值的字段：值输入渲染为下拉选择框
const fieldValueOptions: Record<string, { label: string; value: string }[]> = {
  product_type: [
    { label: '成品', value: 'finished' },
    { label: '配件', value: 'accessory' },
  ],
  status: [
    { label: '启用', value: 'active' },
    { label: '停用', value: 'inactive' },
    { label: '归档', value: 'archived' },
  ],
  accessory_binding: [
    { label: '未绑定', value: 'unbound' },
    { label: '已绑定', value: 'bound' },
    { label: '无配件', value: 'no_accessory' },
  ],
  video_binding: [
    { label: '有视频', value: 'has_video' },
    { label: '无视频', value: 'no_video' },
  ],
}


const PRODUCT_FILTER_SESSION_KEY = 'product_management_session_filters_v1'
const defaultAdvancedFilterConditions: AdvancedFilterCondition[] = [
  { id: Date.now(), field: 'local_quantity', operator: 'gt', value: '0' },
]

const loadProductFilterSession = () => {
  if (typeof window === 'undefined') {
    return null
  }

  try {
    const raw = window.sessionStorage.getItem(PRODUCT_FILTER_SESSION_KEY)
    if (!raw) return null

    const parsed = JSON.parse(raw)
    return {
      searchText: typeof parsed.searchText === 'string' ? parsed.searchText : '',
      productTypeFilter: Array.isArray(parsed.productTypeFilter) ? parsed.productTypeFilter : undefined,
      productAttributeFilter: typeof parsed.productAttributeFilter === 'string' ? parsed.productAttributeFilter : undefined,
      filters: parsed.filters && typeof parsed.filters === 'object' ? parsed.filters : { search: '' },
      filterConditions: Array.isArray(parsed.filterConditions)
        ? parsed.filterConditions.map((condition: any, index: number) => ({
            id: typeof condition.id === 'number' ? condition.id : Date.now() + index,
            field: condition.field || 'local_quantity',
            operator: condition.operator || 'gt',
            value: condition.value ?? '0',
            extra_value: condition.extra_value,
          }))
        : defaultAdvancedFilterConditions,
      filterMatchMode: parsed.filterMatchMode === 'any' ? 'any' : 'all',
    }
  } catch {
    return null
  }
}

const ProductManagement: React.FC = () => {
  const { currentTheme } = useTheme()
  const { hasPermission } = useAuth()
  const res = useResponsive()
  const initialFilterSession = loadProductFilterSession()
  const [products, setProducts] = useState<Product[]>([])
  const [stores, setStores] = useState<Store[]>([])
  const [customPlatforms, setCustomPlatforms] = useState<string[]>(() => loadCustomPlatforms())
  const [loading, setLoading] = useState(false)
  const [modalOpen, setModalOpen] = useState(false)
  const [editingProduct, setEditingProduct] = useState<Product | null>(null)
  const [form] = Form.useForm()
  const watchProductType = Form.useWatch('product_type', form)
  const [searchText, setSearchText] = useState(initialFilterSession?.searchText || '')
  const [productTypeFilter, setProductTypeFilter] = useState<string[] | undefined>(initialFilterSession?.productTypeFilter)
  const [productAttributeFilter, setProductAttributeFilter] = useState<string | undefined>(initialFilterSession?.productAttributeFilter)
  // 高级筛选条件
  const [filterPanelOpen, setFilterPanelOpen] = useState(false)
  const [filterConditions, setFilterConditions] = useState<AdvancedFilterCondition[]>(initialFilterSession?.filterConditions || defaultAdvancedFilterConditions)
  const [filterMatchMode, setFilterMatchMode] = useState<'all' | 'any'>(initialFilterSession?.filterMatchMode || 'all')
  const [pagination, setPagination] = useState({ current: 1, pageSize: 20, total: 0 })
  const [filters, setFilters] = useState<Record<string, any>>(initialFilterSession?.filters || { search: '' })
  const [columnStates, setColumnStates] = useState<ColumnState[]>(defaultColumns)
  const [columnSettingOpen, setColumnSettingOpen] = useState(false)
  const [columnSettingTarget, setColumnSettingTarget] = useState<'main' | 'platform'>('main')
  const [draggedIndex, setDraggedIndex] = useState<number | null>(null)
  const [dragOverIndex, setDragOverIndex] = useState<number | null>(null)
  const [displayColumns, setDisplayColumns] = useState<ColumnState[] | null>(null)
  const searchTimeoutRef = useRef<number | null>(null)
  const [selectedRowKeys, setSelectedRowKeys] = useState<React.Key[]>([])
  const [batchDeleteOpen, setBatchDeleteOpen] = useState(false)
  const [batchBindOpen, setBatchBindOpen] = useState(false)
  const [batchBindLoading, setBatchBindLoading] = useState(false)
  const [selectedFinishedProduct, setSelectedFinishedProduct] = useState<number | null>(null)
  const [selectedAccessoryIds, setSelectedAccessoryIds] = useState<number[]>([])
  const [importRecordModalOpen, setImportRecordModalOpen] = useState(false)
  // 供应商选项（编辑弹窗中使用）
  const [supplierOptions, setSupplierOptions] = useState<{ value: string; label: string }[]>([])
  const [totalValue, setTotalValue] = useState<number>(0) // 筛选后所有页面货值总合计
  const [importRecordLoading, setImportRecordLoading] = useState(false)
  const [importRecords, setImportRecords] = useState<any[]>([])
  const [importRecordTotal, setImportRecordTotal] = useState(0)
  const [importRecordPage, setImportRecordPage] = useState(1)
  const [importRecordPageSize, setImportRecordPageSize] = useState(20)
  const [importRecordStatus, setImportRecordStatus] = useState<string | undefined>()
  const [importRecordCreator, setImportRecordCreator] = useState<string | undefined>()
  const [importRecordDateRange, setImportRecordDateRange] = useState<[Dayjs | null, Dayjs | null] | null>(null)
  const [importRecordDetail, setImportRecordDetail] = useState<any>(null)

  // 合并做变体弹窗
  const [mergeVariantOpen, setMergeVariantOpen] = useState(false)
  const [mergeVariantParentCode, setMergeVariantParentCode] = useState('')
  const [mergeVariantTitle, setMergeVariantTitle] = useState('')
  const [mergeVariantRows, setMergeVariantRows] = useState<MergeVariantRow[]>([])
  const [mergeVariantStoreId, setMergeVariantStoreId] = useState<number | undefined>(undefined)
  const [mergeVariantStoreOptions, setMergeVariantStoreOptions] = useState<{ value: number; label: string }[]>([])
  const [mergeVariantLoading, setMergeVariantLoading] = useState(false)
  const [mergeVariantSubmitting, setMergeVariantSubmitting] = useState(false)
  const [ppModalOpen, setPpModalOpen] = useState(false)
  const [ppEditingItem, setPpEditingItem] = useState<PlatformProduct | null>(null)
  const [ppCurrentProductId, setPpCurrentProductId] = useState<number | null>(null)
  const [ppCurrentProductName, setPpCurrentProductName] = useState('')
  const [ppList, setPpList] = useState<PlatformProduct[]>([])
  const [ppLoading, setPpLoading] = useState(false)
  const [ppSelectedRowKeys, setPpSelectedRowKeys] = useState<React.Key[]>([])
  const [ppListToPlatformLoading, setPpListToPlatformLoading] = useState(false)
  const [ppRetranslatingId, setPpRetranslatingId] = useState<number | null>(null)
  const [ppDrawerOpen, setPpDrawerOpen] = useState(false)
  const [ppForm] = Form.useForm()
  const watchPpPlatform = Form.useWatch('platform', ppForm)
  // 标准平台 + 自定义平台（localStorage）+ 已有店铺中出现过的非标准平台
  const ppPlatformOptions = useMemo(() => {
    const stdValues = new Set(platformOptions.map((o) => o.value))
    const extra = new Set<string>()
    customPlatforms.forEach((p) => { if (p && !stdValues.has(p)) extra.add(p) })
    stores.forEach((s) => { if (s.platform && !stdValues.has(s.platform)) extra.add(s.platform) })
    return [...platformOptions, ...Array.from(extra).map((p) => ({ label: p, value: p }))]
  }, [customPlatforms, stores])
  const [groups, setGroups] = useState<StoreGroup[]>([])
  const [ppTransferOpen, setPpTransferOpen] = useState(false)
  const [ppTransferTargetKeys, setPpTransferTargetKeys] = useState<string[]>([])
  const [ppTransferFilterGroupId, setPpTransferFilterGroupId] = useState<number | undefined>(undefined)
  
  const [stockModalOpen, setStockModalOpen] = useState(false)
  const [stockModalProduct, setStockModalProduct] = useState<Product | null>(null)
  const [stockData, setStockData] = useState<any[] | null>(null)
  const [stockPlatformData, setStockPlatformData] = useState<any[]>([])
  const [stockGroupData, setStockGroupData] = useState<any[]>([])
  const [stockHistory, setStockHistory] = useState<any[]>([])
  const [stockLoading, setStockLoading] = useState(false)
  
  const [detailModalOpen, setDetailModalOpen] = useState(false)
  const [detailModalProduct, setDetailModalProduct] = useState<Product | null>(null)
  const [detailActiveTab, setDetailActiveTab] = useState<'basic' | 'platform' | 'accessory' | 'logs'>('basic')
  // 图片资产（图片工作台绑定的生成图；独立于领星同步的 产品图片 / A+ 图片）
  const [detailBoundImages, setDetailBoundImages] = useState<{
    listing: { id: number; url: string; source_slot?: string | null }[]
    aplus: { id: number; url: string; source_slot?: string | null }[]
  }>({ listing: [], aplus: [] })
  const [detailBoundTab, setDetailBoundTab] = useState<'listing' | 'aplus'>('listing')
  const [detailBoundLoading, setDetailBoundLoading] = useState(false)
  // 详情弹窗异步请求序号：快速切换产品时丢弃过期响应，避免旧产品数据覆盖当前产品
  const detailBoundReqRef = useRef(0)
  const detailProductReqRef = useRef(0)
  const [detailEditMode, setDetailEditMode] = useState(false)
  // 视频上传弹窗（两步向导：勾选产品已有视频 → 分平台勾选 SKU → Amazon 写飞书RPA / Ozon API直传+留痕）
  const [videoUploadOpen, setVideoUploadOpen] = useState(false)
  const [videoUploadStep, setVideoUploadStep] = useState<1 | 2>(1)
  const [vuSelectedVideos, setVuSelectedVideos] = useState<string[]>([])
  const [vuSkuLoading, setVuSkuLoading] = useState(false)
  const [vuSkuItems, setVuSkuItems] = useState<PlatformSkuEntry[]>([])
  const [vuSkuSelected, setVuSkuSelected] = useState<string[]>([])
  const [vuOzonItems, setVuOzonItems] = useState<PlatformSkuEntry[]>([])
  const [vuOzonSelected, setVuOzonSelected] = useState<string[]>([])
  const [vuAmazonConfigured, setVuAmazonConfigured] = useState(true)
  const [vuSubmitting, setVuSubmitting] = useState(false)
  const [detailLogs, setDetailLogs] = useState<any[]>([])
  const [detailLogDetail, setDetailLogDetail] = useState<any | null>(null)
  const [detailLogsLoading, setDetailLogsLoading] = useState(false)
  const [detailLogsTotal, setDetailLogsTotal] = useState(0)
  const [detailLogsPage, setDetailLogsPage] = useState(1)
  const [detailPpPage, setDetailPpPage] = useState(1)
  const [detailPpPageSize, setDetailPpPageSize] = useState(10)
  const [detailAccessoryList, setDetailAccessoryList] = useState<any[]>([])
  const [detailAccessoryLoading, setDetailAccessoryLoading] = useState(false)
  
  const fileInputRef = useRef<HTMLInputElement>(null)
  const [uploading, setUploading] = useState(false)
  const [importPreviewOpen, setImportPreviewOpen] = useState(false)
  const [importPreviewData, setImportPreviewData] = useState<{ products: any[]; platform_products: any[]; file_name?: string; total_count?: number }>({ products: [], platform_products: [] })
  const [importPreviewRecordId, setImportPreviewRecordId] = useState<number | null>(null)
  const [importing, setImporting] = useState(false)
  const [importErrors, setImportErrors] = useState<string[]>([])
  
  const [dataFixOpen, setDataFixOpen] = useState(false)
  const [dataFixProducts, setDataFixProducts] = useState<any[]>([])
  const [dataFixLoading, setDataFixLoading] = useState(false)
  const [dataFixEditingId, setDataFixEditingId] = useState<number | null>(null)
  const [dataFixIssue, setDataFixIssue] = useState('all')
  const [dataFixKeyword, setDataFixKeyword] = useState('')
  const [dataFixPage, setDataFixPage] = useState(1)
  const [dataFixPageSize, setDataFixPageSize] = useState(20)
  const [dataFixTotal, setDataFixTotal] = useState(0)
  
  const [shelfEditBatchId, setShelfEditBatchId] = useState<number | null>(null)
  const [shelfEditValue, setShelfEditValue] = useState('')
  const shelfInputRef = useRef<any>(null)

  const [shipmentCreating, setShipmentCreating] = useState(false)

  // 平台商品列表的列状态
  const [ppColumnStates, setPpColumnStates] = useState<ColumnState[]>(defaultPpColumns)

  // 成品配件绑定管理
  const [bindingDrawerOpen, setBindingDrawerOpen] = useState(false)
  const [bindingProduct, setBindingProduct] = useState<Product | null>(null)
  const [bindingList, setBindingList] = useState<any[]>([])
  const [bindingLoading, setBindingLoading] = useState(false)
  const [bindingModalOpen, setBindingModalOpen] = useState(false)
  const [bindingEditingItem, setBindingEditingItem] = useState<any>(null)
  const [bindingForm] = Form.useForm()

  // 配件绑定成品管理（反向查看）
  const [accBindingDrawerOpen, setAccBindingDrawerOpen] = useState(false)
  const [accBindingProduct, setAccBindingProduct] = useState<Product | null>(null)
  const [accBindingList, setAccBindingList] = useState<any[]>([])
  const [accBindingLoading, setAccBindingLoading] = useState(false)
  const [accBindingModalOpen, setAccBindingModalOpen] = useState(false)
  const [accBindingEditingItem, setAccBindingEditingItem] = useState<any>(null)
  const [accBindingForm] = Form.useForm()

  // 全量产品列表（用于绑定选择，支持懒加载）
  const [allAccessories, setAllAccessories] = useState<Product[]>([])
  const [allFinishedProducts, setAllFinishedProducts] = useState<Product[]>([])
  const [accPage, setAccPage] = useState(1) // 配件当前页码
  const [accTotal, setAccTotal] = useState(0) // 配件总数
  const [accLoadingMore, setAccLoadingMore] = useState(false) // 配件加载更多中
  const [finishedPage, setFinishedPage] = useState(1) // 成品当前页码
  const [finishedTotal, setFinishedTotal] = useState(0) // 成品总数
  const [finishedLoadingMore, setFinishedLoadingMore] = useState(false) // 成品加载更多中
  const [accSearchText, setAccSearchText] = useState('') // 配件搜索关键词
  const [finishedSearchText, setFinishedSearchText] = useState('') // 成品搜索关键词
  const accSearchTimeoutRef = useRef<NodeJS.Timeout | null>(null) // 配件搜索防抖
  const finishedSearchTimeoutRef = useRef<NodeJS.Timeout | null>(null) // 成品搜索防抖

  const statusOptions = [
  { label: '启用', value: 'active' },
  { label: '停用', value: 'inactive' },
  { label: '归档', value: 'archived' },
]

// 平台商品专用状态（在售/停售/已删除）
const platformStatusOptions = [
  { label: '在售', value: 'on_sale' },
  { label: '停售', value: 'off_sale' },
  { label: '已删除', value: 'deleted' },
]

const platformStatusColorMap: Record<string, string> = {
  on_sale: 'success',
  off_sale: 'default',
  deleted: 'error',
  active: 'success',
  inactive: 'default',
  archived: 'default',
}

// 同步领星信息：字段中文名 & 展示格式
const lingxingInfoFieldLabels: Record<string, string> = {
  title: '标题',
  highlight: '亮点',
  asin: 'ASIN',
  description: '产品描述',
  bullet_points: '五点描述',
  keywords: '关键词',
  currency: '货币',
  price: '售价',
  cost_price: '成本价',
  status: '状态',
}

const formatLingxingInfoValue = (field: string, v: any): string => {
  if (v === null || v === undefined || v === '') return '（空）'
  if (field === 'status') {
    const map: Record<string, string> = {
      on_sale: '在售 (on_sale)',
      off_sale: '停售 (off_sale)',
      deleted: '已删除 (deleted)',
      active: '在售 (旧值 active)',
      inactive: '停售 (inactive)',
      archived: '停售 (archived)',
    }
    return map[String(v)] || String(v)
  }
  return String(v)
}

// 同步任务结果恢复：切换页面后再回来，若任务仍在跑会接管轮询；
// 若刚完成（30 分钟内且本浏览器标签页尚未展示过）会自动弹出结果弹窗
const SYNC_JOB_SEEN_PREFIX = 'bxhs_sync_job_seen:'
const SYNC_JOB_RESULT_TTL_SECONDS = 30 * 60
const isRecentSyncFinished = (finishedAt: any): boolean => {
  const ts = Number(finishedAt)
  if (!Number.isFinite(ts) || ts <= 0) return false
  const diff = Date.now() / 1000 - ts
  return diff >= -60 && diff <= SYNC_JOB_RESULT_TTL_SECONDS
}
const isSyncJobSeen = (scope: string, jobId: any): boolean => {
  if (!jobId) return true
  try {
    return sessionStorage.getItem(`${SYNC_JOB_SEEN_PREFIX}${scope}:${jobId}`) === '1'
  } catch {
    return false
  }
}
const markSyncJobSeen = (scope: string, jobId: any): void => {
  if (!jobId) return
  try {
    sessionStorage.setItem(`${SYNC_JOB_SEEN_PREFIX}${scope}:${jobId}`, '1')
  } catch {
    // 忽略隐私模式/存储禁用导致的异常
  }
}

// 全量同步领星信息（后台脚本）进度条：完成后展示汇总，可手动关闭
const FULL_SYNC_DISMISS_KEY = 'bxhs_full_lingxing_sync_dismissed'
const formatFullSyncDuration = (seconds: any): string => {
  const s = Number(seconds)
  if (!Number.isFinite(s) || s <= 0) return '-'
  if (s < 60) return `${Math.round(s)} 秒`
  const mins = Math.round(s / 60)
  if (mins < 60) return `${mins} 分钟`
  const h = Math.floor(mins / 60)
  const m = mins % 60
  return m ? `${h} 小时 ${m} 分钟` : `${h} 小时`
}

const platformStatusLabelMap: Record<string, string> = {
  on_sale: '在售',
  off_sale: '停售',
  deleted: '已删除',
  active: '在售',
  inactive: '停售',
  archived: '停售',
}

const productTypeOptions = [
  { label: '成品', value: 'finished' },
  { label: '配件', value: 'accessory' },
]

const productTypeLabelMap: Record<string, string> = {
  'finished': '成品',
  'accessory': '配件',
  '成品': '成品',
  '配件': '配件',
}

const productAttributeOptions = [
  { label: '通货', value: 'general' },
  { label: '定制品', value: 'custom' },
]

const productAttributeLabelMap: Record<string, string> = {
  'general': '通货',
  'custom': '定制品',
}

  useEffect(() => {
    fetchData()
  }, [pagination.current, pagination.pageSize, filters, filterConditions, filterMatchMode])


  useEffect(() => {
    if (typeof window === 'undefined') {
      return
    }
    window.sessionStorage.setItem(
      PRODUCT_FILTER_SESSION_KEY,
      JSON.stringify({
        searchText,
        productTypeFilter,
        productAttributeFilter,
        filters,
        filterConditions,
        filterMatchMode,
      })
    )
  }, [searchText, productTypeFilter, productAttributeFilter, filters, filterConditions, filterMatchMode])


  const fetchData = async () => {
    setLoading(true)
    try {
      // 将高级筛选条件转换为API参数
      const advFilters: Record<string, any> = {}
      if (filterConditions.length > 0) {
        advFilters.advanced_filters = JSON.stringify({
          conditions: filterConditions.map(c => ({
            field: c.field,
            operator: c.operator,
            value: c.value,
            extra_value: c.extra_value,  // 用于 store_group_stock 的店铺分组ID
          })),
          match_mode: filterMatchMode,
        })
      }
      const [productsRes, storesRes, groupsRes] = await Promise.all([
        productsApi.getList({
          page: pagination.current,
          page_size: pagination.pageSize,
          ...filters,
          ...advFilters,
        }),
        storesApi.getList({ page: 1, page_size: 1000, assignment_fallback: true }),
        storeGroupsApi.getList(),
      ])
      if (productsRes.data.success) {
        setProducts(productsRes.data.data)
        setPagination((prev) => ({ ...prev, total: productsRes.data.total }))
        setTotalValue(productsRes.data.total_value || 0)
      }
      if (storesRes.data.success) setStores(storesRes.data.data)
      if (groupsRes.data.success) setGroups(groupsRes.data.data)
    } catch (e) {
    } finally {
      setLoading(false)
    }
  }

  const handleSearch = useCallback((value: string) => {
    setSearchText(value)
    
    if (searchTimeoutRef.current) {
      clearTimeout(searchTimeoutRef.current)
    }
    
    searchTimeoutRef.current = setTimeout(() => {
      setFilters(prev => ({ ...prev, search: value }))
      setPagination((prev) => ({ ...prev, current: 1 }))
    }, 300)
  }, [])

  // 加载供应商列表（用于编辑弹窗下拉选择）
  const fetchSuppliers = async () => {
    try {
      const res = await suppliersApi.listAll()
      if (res.data.success) {
        const list = (res.data.data || []).map((s: any) => ({ value: s.name, label: s.name }))
        setSupplierOptions(list)
      }
    } catch (e) {
      console.error('加载供应商列表失败', e)
    }
  }
  
  useEffect(() => {
    return () => {
      if (searchTimeoutRef.current) {
        clearTimeout(searchTimeoutRef.current)
      }
    }
  }, [])

  const handleProductTypeFilter = (value: string[] | undefined) => {
    setProductTypeFilter(value)
    setFilters(prev => ({ ...prev, product_type: value }))
    setPagination((prev) => ({ ...prev, current: 1 }))
  }

  const handleProductAttributeFilter = (value: string | undefined) => {
    setProductAttributeFilter(value)
    setFilters(prev => ({ ...prev, product_attribute: value }))
    setPagination((prev) => ({ ...prev, current: 1 }))
  }

  // 高级筛选操作
  const addFilterCondition = () => {
    setFilterConditions(prev => [
      ...prev,
      { id: Date.now(), field: 'local_quantity', operator: 'gt', value: '0' },
    ])
  }

  const removeFilterCondition = (id: number) => {
    setFilterConditions(prev => prev.filter(c => c.id !== id))
  }

  const updateFilterCondition = (id: number, key: keyof AdvancedFilterCondition, value: string) => {
    setFilterConditions(prev =>
      prev.map(c => c.id === id ? { ...c, [key]: value } : c)
    )
  }

  const handleCreate = () => {
    setEditingProduct(null)
    form.resetFields()
    fetchSuppliers()
    setModalOpen(true)
  }

  // 新增商品时，选择商品类型后自动带出最新编码
  const handleProductTypeChangeForCode = async (vals: string[]) => {
    if (editingProduct) return
    const t = vals?.[0]
    if (!t) return
    try {
      const res = await apiClient.get('/products/next-code', { params: { product_type: t } })
      if (res.data?.code) {
        form.setFieldsValue({ product_code: res.data.code })
      }
    } catch {
      // 获取失败时保持手动输入
    }
  }

  // 自动填入最新的父体编码（取系统内最近创建且已填写父体编码的值）
  const handleFillLatestParentCode = async () => {
    try {
      const res = await apiClient.get('/products/latest-parent-code')
      const code = res.data?.code || ''
      if (!code) {
        message.warning('暂无已填写的父体编码')
        return
      }
      form.setFieldsValue({ parent_code: code })
      message.success('已填入最新父体编码')
    } catch (e: any) {
      message.error(e?.response?.data?.detail || '获取最新父体编码失败')
    }
  }

  const fillProductForm = (product: Product) => {
    form.setFieldsValue({
      product_code: product.product_code,
      name: product.name,
      name_en: product.name_en,
      product_type: Array.isArray(product.product_type) ? product.product_type :
                   (product.product_type ? product.product_type.split(',') : []),
      product_attribute: product.product_attribute,
      category: product.category,
      product_category: product.product_category,
      parent_code: product.parent_code,
      parent_title: product.parent_title,
      color: product.color,
      brand: product.brand,
      supplier: product.supplier,
      purchase_price: product.purchase_price,
      sale_price: product.sale_price,
      main_image: product.main_image,
      images: product.images?.length ? product.images : (product.main_image ? [product.main_image] : []),
      videos: product.videos?.length ? product.videos : (product.video_url ? [product.video_url] : []),
      aplus_images: product.aplus_images || [],
      weight: product.weight,
      length: product.length,
      width: product.width,
      height: product.height,
      status: product.status,
      is_robot_monitored: product.is_robot_monitored,
      no_accessory: product.no_accessory ?? false,
      local_quantity: product.local_quantity,
      local_warehouse: product.local_warehouse,
      local_inbound_date: product.local_inbound_date,
      local_stock_age: product.local_stock_age,
    })
  }

  // 打开详情弹窗：先用列表行数据渲染，再拉取完整详情
  // （aplus_images 等全量字段仅在详情接口返回，列表接口不含）
  const openDetailModal = async (product: Product) => {
    setDetailModalProduct(product)
    setPpCurrentProductId(product.id)
    // 图片资产：工作台绑定该产品的生成图（Listing / A+ 分块）
    setDetailBoundTab('listing')
    setDetailBoundImages({ listing: [], aplus: [] })
    setDetailBoundLoading(true)
    const boundReqId = ++detailBoundReqRef.current
    productsApi.getBoundImages(product.id)
      .then((res) => {
        // 快速切换产品时丢弃过期响应，避免旧产品的图片覆盖当前产品
        if (boundReqId !== detailBoundReqRef.current) return
        if (res.data?.success && res.data.data) {
          setDetailBoundImages({
            listing: res.data.data.listing || [],
            aplus: res.data.data.aplus || [],
          })
        }
      })
      .catch(() => { /* 绑定图片加载失败不影响产品详情其它内容 */ })
      .finally(() => {
        if (boundReqId === detailBoundReqRef.current) setDetailBoundLoading(false)
      })
    const productReqId = ++detailProductReqRef.current
    try {
      const res = await productsApi.getById(product.id)
      if (productReqId !== detailProductReqRef.current) return
      if (res.data?.success && res.data.data) setDetailModalProduct(res.data.data)
    } catch {
      // 拉取失败时保持列表行数据兜底
    }
  }


  // ===== 领星在线商品图片同步（后台任务：立即返回 + 轮询进度，不同产品可并行） =====
  // 按产品记录同步状态，支持多产品同时同步、关闭弹窗再打开仍保持转圈
  const [syncStates, setSyncStates] = useState<Record<number, { running: boolean; stage: string }>>({})
  const syncPollingRef = useRef<Set<number>>(new Set())
  const syncTimersRef = useRef<Record<number, ReturnType<typeof setTimeout>>>({})

  const patchSyncState = useCallback((productId: number, patch: Partial<{ running: boolean; stage: string }>) => {
    setSyncStates((prev) => ({
      ...prev,
      [productId]: { ...(prev[productId] || { running: false, stage: '' }), ...patch },
    }))
  }, [])

  // 轮询后台任务直到结束（同一产品只保留一条轮询链）
  const startSyncPolling = useCallback((productId: number) => {
    if (syncPollingRef.current.has(productId)) return
    syncPollingRef.current.add(productId)

    const stop = () => {
      syncPollingRef.current.delete(productId)
      if (syncTimersRef.current[productId]) {
        clearTimeout(syncTimersRef.current[productId])
        delete syncTimersRef.current[productId]
      }
    }

    const tick = async () => {
      delete syncTimersRef.current[productId]
      try {
        const res = await productsApi.syncLingxingImagesStatus(productId)
        const d = res.data?.data || {}
        if (d.running) {
          patchSyncState(productId, { running: true, stage: d.stage || '同步中' })
          syncTimersRef.current[productId] = setTimeout(tick, 2000)
          return
        }
        // 任务已结束
        stop()
        patchSyncState(productId, { running: false, stage: '' })
        if (d.error) {
          message.error(`同步领星图片失败：${d.error}`)
          return
        }
        const r = d.result
        if (!r) return
        if (r.added > 0) {
          message.success(
            `同步成功：新增 ${r.added} 张图片（跳过已存在 ${r.skipped_existing ?? 0} 张、视觉重复 ${r.skipped_duplicate ?? 0} 张）`
          )
        } else if (r.fetched > 0) {
          message.info('领星在线商品图片均已存在，无新增')
        } else {
          message.warning('领星未返回在线商品图片（可能该商品未通过领星刊登）')
        }
        if (r.unmatched_stores?.length > 0) {
          message.warning(`${r.unmatched_stores.length} 个店铺未匹配到领星店铺，已跳过`)
        }
        // 若仍停留在该产品详情，刷新回显
        const detail = await productsApi.getById(productId)
        if (detail.data?.success && detail.data.data) {
          setDetailModalProduct((cur) => (cur && cur.id === productId ? detail.data.data : cur))
        }
      } catch {
        stop()
        patchSyncState(productId, { running: false, stage: '' })
        message.error('查询同步进度失败，请刷新页面确认结果')
      }
    }
    syncTimersRef.current[productId] = setTimeout(tick, 1200)
  }, [patchSyncState])

  // 组件卸载时清理所有轮询定时器
  useEffect(() => {
    return () => {
      Object.values(syncTimersRef.current).forEach((t) => clearTimeout(t))
      syncTimersRef.current = {}
      syncPollingRef.current.clear()
    }
  }, [])

  // 打开详情时若后台仍有该产品的同步任务，自动恢复转圈状态
  useEffect(() => {
    const pid = detailModalProduct?.id
    if (!pid || syncPollingRef.current.has(pid) || syncStates[pid]?.running) return
    let cancelled = false
    productsApi.syncLingxingImagesStatus(pid).then((res) => {
      if (cancelled) return
      const d = res.data?.data
      if (d?.running) {
        patchSyncState(pid, { running: true, stage: d.stage || '同步中' })
        startSyncPolling(pid)
      }
    }).catch(() => { /* 后端未提供状态接口时静默忽略 */ })
    return () => { cancelled = true }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [detailModalProduct?.id])

  const handleSyncLingxingImages = async () => {
    if (!detailModalProduct) return
    const productId = detailModalProduct.id
    if (syncStates[productId]?.running) return   // 防重复点击
    // 立即置为同步中，给用户明确反馈（不必等接口返回）
    patchSyncState(productId, { running: true, stage: '启动中' })
    try {
      const startRes = await productsApi.syncLingxingImages(productId)
      const startData = startRes.data?.data
      if (!startRes.data?.success) {
        patchSyncState(productId, { running: false, stage: '' })
        message.error(startRes.data?.message || '启动同步失败')
        return
      }
      if (startData?.started === false) {
        message.info('该产品正在同步中，请等待当前任务完成')
      }
      startSyncPolling(productId)
    } catch (e: any) {
      patchSyncState(productId, { running: false, stage: '' })
      message.error(e?.response?.data?.detail || '启动领星图片同步失败（请确认后端服务已重启）')
    }
  }

  // ===== 同步产品/信息（库存机器人「产品库未收录」→ 领星平台信息，后台任务） =====
  const [platformSyncRunning, setPlatformSyncRunning] = useState(false)
  const [platformSyncStage, setPlatformSyncStage] = useState('')
  const [platformSyncMode, setPlatformSyncMode] = useState<'preview' | 'sync'>('preview')
  const [platformPreviewResult, setPlatformPreviewResult] = useState<any | null>(null)
  const [platformPreviewOpen, setPlatformPreviewOpen] = useState(false)
  const [platformPreviewSelectedKeys, setPlatformPreviewSelectedKeys] = useState<string[]>([])
  const [platformPreviewSearch, setPlatformPreviewSearch] = useState('')
  const [platformPreviewAction, setPlatformPreviewAction] = useState('all')
  const [platformSyncResult, setPlatformSyncResult] = useState<any | null>(null)
  const [platformSyncResultOpen, setPlatformSyncResultOpen] = useState(false)
  const [platformHistoryOpen, setPlatformHistoryOpen] = useState(false)
  const [platformHistory, setPlatformHistory] = useState<any[]>([])
  const [platformHistoryLoading, setPlatformHistoryLoading] = useState(false)
  const [platformRollbackLoading, setPlatformRollbackLoading] = useState('')
  const platformSyncTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null)

  useEffect(() => {
    return () => {
      if (platformSyncTimerRef.current) clearTimeout(platformSyncTimerRef.current)
    }
  }, [])

  const applyPlatformSyncFinished = (d: any) => {
    if (d.error) {
      message.error(`同步产品/信息失败：${d.error}`)
      return
    }
    const r = d.result
    if (!r) return
    // 预览任务：打开同一个弹窗，勾选后再执行同步
    if (d.dry_run) {
      setPlatformPreviewResult(r)
      setPlatformPreviewSelectedKeys((r.rows || []).map((x: any) => x.row_key))
      setPlatformPreviewSearch('')
      setPlatformPreviewAction('all')
      setPlatformPreviewOpen(true)
      return
    }
    setPlatformPreviewOpen(false)
    setPlatformSyncResult(r)
    setPlatformSyncResultOpen(true)
    const parts: string[] = []
    if (r.products_created) parts.push(`新建产品 ${r.products_created} 个`)
    if (r.platform_created) parts.push(`新增平台信息 ${r.platform_created} 条`)
    if (r.platform_updated) parts.push(`补全平台信息 ${r.platform_updated} 条`)
    if (parts.length) message.success(`同步完成：${parts.join('，')}`)
    else message.info('没有需要同步的产品/平台信息')
    if (r.skipped_ambiguous) message.warning(`${r.skipped_ambiguous} 行品名对应多个产品，已跳过`)
    if (r.skipped_no_name) message.warning(`${r.skipped_no_name} 行没有品名或无法匹配，已跳过`)
    if (r.errors?.length) message.warning(`部分数据同步失败（${r.errors.length} 条），详见后端日志`)
    fetchData()
  }

  const startPlatformSyncPolling = () => {
    const tick = async () => {
      try {
        const res = await productsApi.syncLingxingPlatformInfoStatus()
        const d = res.data?.data || {}
        if (d.running) {
          setPlatformSyncRunning(true)
          setPlatformSyncStage(d.stage || '同步中')
          platformSyncTimerRef.current = setTimeout(tick, 2000)
          return
        }
        setPlatformSyncRunning(false)
        setPlatformSyncStage('')
        markSyncJobSeen('platformSync', d.job_id)
        applyPlatformSyncFinished(d)
      } catch {
        setPlatformSyncRunning(false)
        setPlatformSyncStage('')
        message.error('查询同步进度失败，请刷新页面确认结果')
      }
    }
    platformSyncTimerRef.current = setTimeout(tick, 1200)
  }

  // 页面重新进入时接管进行中的后台任务 / 恢复刚完成的结果弹窗
  useEffect(() => {
    let cancelled = false
    const restore = async () => {
      try {
        const res = await productsApi.syncLingxingPlatformInfoStatus()
        if (cancelled) return
        const d = res.data?.data || {}
        if (d.running) {
          setPlatformSyncMode(d.dry_run ? 'preview' : 'sync')
          setPlatformSyncRunning(true)
          setPlatformSyncStage(d.stage || '同步中')
          startPlatformSyncPolling()
          return
        }
        if (d.job_id && !isSyncJobSeen('platformSync', d.job_id)
            && isRecentSyncFinished(d.finished_at) && (d.result || d.error)) {
          markSyncJobSeen('platformSync', d.job_id)
          applyPlatformSyncFinished(d)
        }
      } catch {
        // 忽略恢复失败，不影响页面正常使用
      }
    }
    restore()
    return () => { cancelled = true }
  }, [])

  // 点击「同步产品/信息」：先跑预览（dry_run），预览结果在弹窗里勾选后再执行
  const handlePlatformSyncClick = async () => {
    if (platformSyncRunning || platformPreviewOpen) return
    setPlatformSyncMode('preview')
    setPlatformSyncRunning(true)
    setPlatformSyncStage('预览中')
    try {
      const res = await productsApi.previewLingxingPlatformInfo()
      if (!res.data?.success) {
        setPlatformSyncRunning(false)
        setPlatformSyncStage('')
        message.error(res.data?.message || '启动预览失败')
        return
      }
      if (res.data?.data?.started === false) {
        message.info('当前已有同步/预览任务在执行，请稍候')
      }
      startPlatformSyncPolling()
    } catch (e: any) {
      setPlatformSyncRunning(false)
      setPlatformSyncStage('')
      message.error(e?.response?.data?.detail || '启动预览失败（请确认后端服务已重启）')
    }
  }

  // 预览弹窗内点「执行同步」：按勾选项（新增产品 / 同步平台）正式写入
  const handleExecutePlatformSync = async () => {
    if (platformSyncRunning) return
    if (platformPreviewSelectedKeys.length === 0) {
      message.warning('请至少勾选一行需要同步的数据')
      return
    }
    setPlatformPreviewOpen(false)
    setPlatformSyncMode('sync')
    setPlatformSyncRunning(true)
    setPlatformSyncStage('启动中')
    try {
      const res = await productsApi.executePlatformSync({
        create_products: true,
        sync_platform: true,
        selected_keys: platformPreviewSelectedKeys,
      })
      if (!res.data?.success) {
        setPlatformSyncRunning(false)
        setPlatformSyncStage('')
        message.error(res.data?.message || '启动同步失败')
        return
      }
      if (res.data?.data?.started === false) {
        message.info('同步任务正在执行中，请稍候')
      }
      startPlatformSyncPolling()
    } catch (e: any) {
      setPlatformSyncRunning(false)
      setPlatformSyncStage('')
      message.error(e?.response?.data?.detail || '启动同步失败（请确认后端服务已重启）')
    }
  }

  // ===== 同步领星信息（已选产品的 Amazon 平台商品行，按 产品+店铺+SKU 对齐领星） =====
  const [lingxingInfoRunning, setLingxingInfoRunning] = useState(false)
  const [lingxingInfoStage, setLingxingInfoStage] = useState('')
  const [lingxingInfoMode, setLingxingInfoMode] = useState<'preview' | 'sync'>('preview')
  const [lingxingInfoPreviewResult, setLingxingInfoPreviewResult] = useState<any | null>(null)
  const [lingxingInfoPreviewOpen, setLingxingInfoPreviewOpen] = useState(false)
  const [lingxingInfoPreviewProductIds, setLingxingInfoPreviewProductIds] = useState<number[]>([])
  const [lingxingInfoSelectedKeys, setLingxingInfoSelectedKeys] = useState<string[]>([])
  const [lingxingInfoPreviewSearch, setLingxingInfoPreviewSearch] = useState('')
  const [lingxingInfoPreviewFilter, setLingxingInfoPreviewFilter] = useState('all')
  const [lingxingInfoResult, setLingxingInfoResult] = useState<any | null>(null)
  const [lingxingInfoResultOpen, setLingxingInfoResultOpen] = useState(false)
  const lingxingInfoTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null)

  useEffect(() => {
    return () => {
      if (lingxingInfoTimerRef.current) clearTimeout(lingxingInfoTimerRef.current)
    }
  }, [])

  const applyLingxingInfoFinished = (d: any) => {
    if (d.error) {
      message.error(`同步领星信息失败：${d.error}`)
      return
    }
    const r = d.result
    if (!r) return
    if (d.dry_run) {
      setLingxingInfoPreviewResult(r)
      setLingxingInfoSelectedKeys((r.rows || []).map((x: any) => x.row_key))
      setLingxingInfoPreviewSearch('')
      setLingxingInfoPreviewFilter('all')
      if (Array.isArray(d.product_ids) && d.product_ids.length) {
        setLingxingInfoPreviewProductIds(
          d.product_ids.map((x: any) => Number(x)).filter((n: number) => !Number.isNaN(n))
        )
      }
      setLingxingInfoPreviewOpen(true)
      if (!(r.rows || []).length) message.info('所选产品没有需要补全/覆盖的 Amazon 平台商品字段')
      return
    }
    setLingxingInfoPreviewOpen(false)
    setLingxingInfoResult(r)
    setLingxingInfoResultOpen(true)
    const parts: string[] = []
    if (r.rows_updated) parts.push(`更新平台商品 ${r.rows_updated} 行`)
    if (r.fields_overwritten) parts.push(`覆盖字段 ${r.fields_overwritten} 项`)
    if (r.fields_filled) parts.push(`补全字段 ${r.fields_filled} 项`)
    if (parts.length) message.success(`同步完成：${parts.join('，')}`)
    else message.info('没有需要同步的字段变更')
    if (r.rows_no_data) message.warning(`${r.rows_no_data} 行在领星未查到在线商品，已跳过`)
    if (r.rows_unmatched_store) message.warning(`${r.rows_unmatched_store} 行店铺未匹配到领星店铺，已跳过`)
    if (r.errors?.length) message.warning(`部分数据同步异常（${r.errors.length} 条），详见结果弹窗`)
    fetchData()
  }

  const startLingxingInfoPolling = () => {
    const tick = async () => {
      try {
        const res = await productsApi.getLingxingInfoSyncStatus()
        const d = res.data?.data || {}
        if (d.running) {
          setLingxingInfoRunning(true)
          setLingxingInfoStage(d.stage || '同步中')
          lingxingInfoTimerRef.current = setTimeout(tick, 2000)
          return
        }
        setLingxingInfoRunning(false)
        setLingxingInfoStage('')
        markSyncJobSeen('lingxingInfo', d.job_id)
        applyLingxingInfoFinished(d)
      } catch {
        setLingxingInfoRunning(false)
        setLingxingInfoStage('')
        message.error('查询同步进度失败，请刷新页面确认结果')
      }
    }
    lingxingInfoTimerRef.current = setTimeout(tick, 1200)
  }

  // 页面重新进入时接管进行中的后台任务 / 恢复刚完成的结果弹窗
  useEffect(() => {
    let cancelled = false
    const restore = async () => {
      try {
        const res = await productsApi.getLingxingInfoSyncStatus()
        if (cancelled) return
        const d = res.data?.data || {}
        if (d.running) {
          setLingxingInfoMode(d.dry_run ? 'preview' : 'sync')
          setLingxingInfoRunning(true)
          setLingxingInfoStage(d.stage || '同步中')
          startLingxingInfoPolling()
          return
        }
        if (d.job_id && !isSyncJobSeen('lingxingInfo', d.job_id)
            && isRecentSyncFinished(d.finished_at) && (d.result || d.error)) {
          markSyncJobSeen('lingxingInfo', d.job_id)
          applyLingxingInfoFinished(d)
        }
      } catch {
        // 忽略恢复失败，不影响页面正常使用
      }
    }
    restore()
    return () => { cancelled = true }
  }, [])

  // ===== 全量同步领星信息（后台脚本 scripts/run_full_lingxing_sync.py）进度 =====
  // 后端读取断点状态文件 + 日志，切页/刷新后仍可看到；运行中每 4 秒刷新
  const [fullSyncProgress, setFullSyncProgress] = useState<any | null>(null)
  const [fullSyncDismissedKey, setFullSyncDismissedKey] = useState<string>(() => {
    try { return window.localStorage.getItem(FULL_SYNC_DISMISS_KEY) || '' } catch { return '' }
  })
  const fullSyncTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null)

  useEffect(() => {
    let cancelled = false
    let timer: ReturnType<typeof setTimeout> | null = null
    const tick = async () => {
      if (cancelled) return
      let nextDelay = 15000
      try {
        const res = await productsApi.getFullLingxingInfoSyncProgress()
        if (cancelled) return
        const d = res.data?.data || null
        setFullSyncProgress(d)
        if (d?.running) nextDelay = 4000
      } catch {
        // 忽略轮询失败，下个周期重试
      }
      if (cancelled) return
      timer = setTimeout(tick, nextDelay)
      fullSyncTimerRef.current = timer
    }
    tick()
    return () => {
      cancelled = true
      if (timer) clearTimeout(timer)
      if (fullSyncTimerRef.current) clearTimeout(fullSyncTimerRef.current)
    }
  }, [])

  // 点击「同步领星信息」：先预览差异（dry_run），勾选后再正式同步
  const handleLingxingInfoClick = async () => {
    if (lingxingInfoRunning || lingxingInfoPreviewOpen) return
    if (selectedRowKeys.length === 0) {
      message.warning('请先勾选需要同步领星信息的产品')
      return
    }
    const productIds = selectedRowKeys.map((k) => Number(k)).filter((n) => !Number.isNaN(n))
    if (!productIds.length) {
      message.warning('请先勾选需要同步领星信息的产品')
      return
    }
    setLingxingInfoPreviewProductIds(productIds)
    setLingxingInfoMode('preview')
    setLingxingInfoRunning(true)
    setLingxingInfoStage('预览中')
    try {
      const res = await productsApi.previewLingxingInfoSync({ product_ids: productIds })
      if (!res.data?.success) {
        setLingxingInfoRunning(false)
        setLingxingInfoStage('')
        message.error(res.data?.message || '启动预览失败')
        return
      }
      if (res.data?.data?.started === false) {
        message.info('当前已有同步领星信息任务在执行，请稍候')
      }
      startLingxingInfoPolling()
    } catch (e: any) {
      setLingxingInfoRunning(false)
      setLingxingInfoStage('')
      message.error(e?.response?.data?.detail || '启动预览失败（请确认后端服务已重启）')
    }
  }

  // 预览弹窗内点「执行同步」：只更新勾选行
  const handleExecuteLingxingInfoSync = async () => {
    if (lingxingInfoRunning) return
    const rowIds = lingxingInfoSelectedKeys.map((k) => Number(k)).filter((n) => !Number.isNaN(n))
    if (rowIds.length === 0) {
      message.warning('请至少勾选一行需要同步的数据')
      return
    }
    setLingxingInfoPreviewOpen(false)
    setLingxingInfoMode('sync')
    setLingxingInfoRunning(true)
    setLingxingInfoStage('启动中')
    try {
      const res = await productsApi.executeLingxingInfoSync({
        product_ids: lingxingInfoPreviewProductIds,
        selected_row_ids: rowIds,
      })
      if (!res.data?.success) {
        setLingxingInfoRunning(false)
        setLingxingInfoStage('')
        message.error(res.data?.message || '启动同步失败')
        return
      }
      if (res.data?.data?.started === false) {
        message.info('同步任务正在执行中，请稍候')
      }
      startLingxingInfoPolling()
    } catch (e: any) {
      setLingxingInfoRunning(false)
      setLingxingInfoStage('')
      message.error(e?.response?.data?.detail || '启动同步失败（请确认后端服务已重启）')
    }
  }

  const lingxingInfoPreviewRows = ((lingxingInfoPreviewResult?.rows || []) as any[]).filter((r) => {
    const kw = lingxingInfoPreviewSearch.trim().toLowerCase()
    const matchKw = !kw || [r.product_code, r.product_name, r.sku, r.source_store_name, ...(r.store_names || [])]
      .some((v: string) => String(v || '').toLowerCase().includes(kw))
    const hasOverwrite = (r.overwrite_count || 0) > 0
    const hasFill = (r.fill_count || 0) > 0
    const matchFilter = lingxingInfoPreviewFilter === 'all'
      || (lingxingInfoPreviewFilter === 'overwrite' && hasOverwrite)
      || (lingxingInfoPreviewFilter === 'fill_only' && hasFill && !hasOverwrite)
    return matchKw && matchFilter
  })
  const lingxingInfoAllSelected = lingxingInfoPreviewRows.length > 0
    && lingxingInfoPreviewRows.every((r) => lingxingInfoSelectedKeys.includes(r.row_key))
  const lingxingInfoSomeSelected = lingxingInfoPreviewRows.some((r) => lingxingInfoSelectedKeys.includes(r.row_key))

  // ===== 批量同步领星图片（所选产品 → 平台 SKU 查领星刊登图 → 回填主图/图集） =====
  const imgSyncTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null)
  const imgSyncRunningRef = useRef(false)

  useEffect(() => () => {
    if (imgSyncTimerRef.current) clearTimeout(imgSyncTimerRef.current)
  }, [])

  const startImgSyncPolling = () => {
    const tick = async () => {
      try {
        const res = await productsApi.batchSyncLingxingImagesStatus()
        const d = res.data?.data || {}
        if (d.running) {
          message.loading({
            key: 'imgSyncProgress',
            content: `批量同步领星图片：${d.stage || '处理中'}`,
            duration: 0,
          })
          imgSyncTimerRef.current = setTimeout(tick, 2000)
          return
        }
        imgSyncRunningRef.current = false
        if (d.error) {
          message.error({ key: 'imgSyncProgress', content: `批量同步领星图片失败：${d.error}`, duration: 6 })
          return
        }
        const r = d.result
        if (!r) {
          message.destroy('imgSyncProgress')
          return
        }
        message.success({
          key: 'imgSyncProgress',
          content: `图片同步完成：回填 ${r.updated || 0} 个产品，${r.skipped_has_image || 0} 个已有图片跳过，${r.skipped_no_image || 0} 个领星无图片`,
          duration: 8,
        })
        if (r.errors?.length) message.warning(`部分店铺查询失败（${r.errors.length} 条），详见后端日志`)
        fetchData()
      } catch {
        imgSyncRunningRef.current = false
        message.error({ key: 'imgSyncProgress', content: '查询同步进度失败，请刷新页面确认结果', duration: 6 })
      }
    }
    imgSyncTimerRef.current = setTimeout(tick, 1200)
  }

  const handleBatchSyncImages = () => {
    if (imgSyncRunningRef.current) {
      message.info('批量同步图片任务正在执行中，请稍候')
      return
    }
    if (selectedRowKeys.length === 0) {
      message.warning('请先选择要同步图片的商品')
      return
    }
    Modal.confirm({
      title: '批量同步领星图片',
      content: `将用所选 ${selectedRowKeys.length} 个产品的 Amazon 平台 SKU 查询领星刊登图片，回填产品主图/图集（只填充缺图的产品，已有图片不覆盖）。勾选较多时可能需要几分钟。`,
      okText: '开始同步',
      cancelText: '取消',
      onOk: async () => {
        imgSyncRunningRef.current = true
        message.loading({ key: 'imgSyncProgress', content: '批量同步领星图片：启动中', duration: 0 })
        try {
          const res = await productsApi.batchSyncLingxingImages({
            product_ids: selectedRowKeys as number[],
          })
          if (!res.data?.success) {
            imgSyncRunningRef.current = false
            message.error({ key: 'imgSyncProgress', content: res.data?.message || '启动同步失败', duration: 6 })
            return
          }
          if (res.data?.data?.started === false) {
            message.info('已有同步任务在执行，本次未启动')
          }
          startImgSyncPolling()
        } catch (e: any) {
          imgSyncRunningRef.current = false
          message.error({
            key: 'imgSyncProgress',
            content: e?.response?.data?.detail || '启动同步失败（请确认后端服务已重启）',
            duration: 6,
          })
        }
      },
    })
  }

  // ===== 同步记录 / 撤回 =====
  const fetchPlatformHistory = async () => {
    setPlatformHistoryLoading(true)
    try {
      const res = await productsApi.getPlatformSyncBatches(50)
      if (res.data?.success) setPlatformHistory(res.data.data || [])
    } catch {
      message.error('获取同步记录失败')
    } finally {
      setPlatformHistoryLoading(false)
    }
  }

  const openPlatformHistory = () => {
    setPlatformHistoryOpen(true)
    fetchPlatformHistory()
  }

  const handleRollbackBatch = (batchId: string) => {
    Modal.confirm({
      title: '撤回本次同步',
      content: '将删除本批新增的平台信息、恢复被补全的字段、软删除本批新增的产品。是否继续？',
      okText: '撤回',
      okButtonProps: { danger: true },
      cancelText: '取消',
      onOk: async () => {
        setPlatformRollbackLoading(batchId)
        try {
          const res = await productsApi.rollbackPlatformSyncBatch(batchId)
          if (res.data?.success) {
            const d = res.data.data || {}
            if (d.already_reverted) {
              message.info('该批次已撤回，无需重复操作')
            } else {
              message.success(
                `撤回完成：删除平台信息 ${d.platforms_deleted || 0} 条、恢复字段 ${d.platforms_restored || 0} 条、删除产品 ${d.products_deleted || 0} 个`
              )
            }
            setPlatformSyncResultOpen(false)
            setLingxingInfoResultOpen(false)
            fetchData()
            fetchPlatformHistory()
          } else {
            message.error(res.data?.message || '撤回失败')
          }
        } catch (e: any) {
          message.error(e?.response?.data?.detail || '撤回失败')
        } finally {
          setPlatformRollbackLoading('')
        }
      },
    })
  }

  // 预览列表的客户端搜索/动作筛选
  const platformPreviewRows = ((platformPreviewResult?.rows || []) as any[]).filter((r) => {
    const kw = platformPreviewSearch.trim().toLowerCase()
    const matchKw = !kw || [r.product_name, r.sku, r.asin]
      .some((v: string) => (v || '').toLowerCase().includes(kw))
    const matchAction = platformPreviewAction === 'all' || r.action === platformPreviewAction
    return matchKw && matchAction
  })
  const selectedPreviewRows = ((platformPreviewResult?.rows || []) as any[])
    .filter((r) => platformPreviewSelectedKeys.includes(r.row_key))
  const selectedNewProductCount = new Set(
    selectedPreviewRows.filter((r) => r.action === 'create_product').map((r) => r.product_name)
  ).size
  const previewAllSelected = platformPreviewRows.length > 0
    && platformPreviewRows.every((r: any) => platformPreviewSelectedKeys.includes(r.row_key))
  const previewSomeSelected = platformPreviewRows.some((r: any) => platformPreviewSelectedKeys.includes(r.row_key))

  // ===== 视频上传向导（勾选产品已有视频 → 勾选 AMAZON SKU → 写入飞书多维表） =====
  const openVideoUploadModal = () => {
    if (!detailModalProduct) return
    const videos = detailModalProduct.videos || []
    if (videos.length === 0) {
      message.warning('该产品暂无视频，请先在编辑中上传或通过AI视频绑定')
      return
    }
    setVuSelectedVideos([])
    setVuSkuItems([])
    setVuSkuSelected([])
    setVuOzonItems([])
    setVuOzonSelected([])
    setVideoUploadStep(1)
    setVideoUploadOpen(true)
  }

  const handleVuNext = async () => {
    if (!detailModalProduct) return
    if (vuSelectedVideos.length === 0) {
      message.warning('请至少勾选一个视频')
      return
    }
    setVideoUploadStep(2)
    setVuSkuLoading(true)
    try {
      const res = await videoBindingApi.getPlatformSkus(detailModalProduct.id)
      const d = res.data.data
      const amazonList = d?.amazon || []
      setVuSkuItems(amazonList)
      setVuOzonItems(d?.ozon || [])
      setVuAmazonConfigured(d?.feishu_video_configured !== false)
      // Amazon 默认预选已绑定 ASIN 的条目
      setVuSkuSelected(amazonList.filter(e => e.has_asin).map(e => skuKey(e)))
    } catch (e: any) {
      message.error(e?.response?.data?.detail || '获取产品 SKU 列表失败')
      setVideoUploadStep(1)
    } finally {
      setVuSkuLoading(false)
    }
  }

  const handleVuSubmit = async (languageConfirmed = false, unknownConfirmed = false) => {
    if (!detailModalProduct) return
    const allKeys = [...vuSkuSelected, ...vuOzonSelected]
    if (allKeys.length === 0) {
      message.warning('请至少勾选一个 SKU')
      return
    }
    if (vuSelectedVideos.length > 5 && vuOzonSelected.length > 0) {
      Modal.warning({
        title: 'Ozon 视频数量超限',
        content: `已选 ${vuSelectedVideos.length} 个视频，Ozon 每个商品最多 5 个，请减少视频或取消 Ozon SKU 勾选`,
      })
      return
    }
    setVuSubmitting(true)
    try {
      const res = await videoBindingApi.uploadSkuVideos({
        product_id: detailModalProduct.id,
        video_urls: vuSelectedVideos,
        items: allKeys.map(k => {
          const [pp, store] = k.split('_')
          return { pp_id: Number(pp), store_id: Number(store) }
        }),
        confirm_language_mismatch: languageConfirmed,
        confirm_language_unknown: unknownConfirmed,
      })
      const body = res.data
      // 不再弹「上传结果」弹窗，顶部临时提示统一为「已添加上传任务」
      if (body?.success) {
        message.success('已添加上传任务', 3)
      } else {
        message.warning(body?.message || '上传失败', 8)
      }
      setVideoUploadOpen(false)
    } catch (e: any) {
      // 视频语言与目标站点语言不一致：弹警告，确认后带 confirm 标记重试
      const mismatch = getLanguageMismatch(e)
      if (mismatch) {
        confirmLanguageMismatch(mismatch, () => handleVuSubmit(true, unknownConfirmed), '上传')
        return
      }
      // 无法识别视频语言：提醒人工核对视频与目标站点语言是否匹配
      const unknown = getLanguageUnknown(e)
      if (unknown) {
        confirmLanguageUnknown(unknown, () => handleVuSubmit(languageConfirmed, true), '上传')
        return
      }
      message.error(e?.response?.data?.detail || '上传失败')
    } finally {
      setVuSubmitting(false)
    }
  }

  const handleSubmit = async () => {
    try {
      const values = await form.validateFields()
      if (editingProduct) {
        await productsApi.update(editingProduct.id, values)
        message.success('商品更新成功')
      } else {
        await productsApi.create(values)
        message.success('商品创建成功')
      }
      setModalOpen(false)
      setDetailModalOpen(false)
      setDetailEditMode(false)
      fetchData()
    } catch (e: any) {
      if (e.errorFields) return
      const errorMsg = e.response?.data?.detail || e.message || '操作失败'
      message.error(errorMsg)
    }
  }

  const handleDelete = async (id: number) => {
    try {
      await productsApi.delete(id)
      message.success('商品删除成功')
      fetchData()
    } catch (e) {
      message.error('删除失败')
    }
  }

  // 查询产品作为配件时的绑定成品列表，用于删除前提示
  const fetchAccessoryBindings = async (productId: number) => {
    try {
      const res = await productBindingsApi.getByAccessory(productId)
      return res.data.data || []
    } catch {
      return []
    }
  }

  // 单个删除：先查绑定关系再弹确认框
  const confirmDelete = async (record: any) => {
    const bindings = await fetchAccessoryBindings(record.id)
    let content: React.ReactNode
    if (bindings.length > 0) {
      const finishedNames = bindings.map((b: any) =>
        b.finished_code && b.finished_name
          ? `${b.finished_code} - ${b.finished_name}`
          : b.finished_name || b.finished_code || `成品#${b.finished_product_id}`
      )
      content = (
        <div>
          <p>删除后不可恢复</p>
          <p style={{ color: '#ff4d4f', fontWeight: 'bold' }}>
            该产品作为配件已绑定 {bindings.length} 个成品，删除后将同时移除以下绑定关系：
          </p>
          <ul style={{ margin: '8px 0', paddingLeft: 20, color: '#ff4d4f' }}>
            {finishedNames.map((name: string, i: number) => (
              <li key={i}>{name}</li>
            ))}
          </ul>
        </div>
      )
    } else {
      content = '删除后不可恢复'
    }
    Modal.confirm({
      title: `确定删除「${record.name || record.product_code}」?`,
      content,
      okText: '确定删除',
      cancelText: '取消',
      okButtonProps: { danger: true },
      onOk: () => handleDelete(record.id),
    })
  }

  const handleBatchDelete = async () => {
    try {
      const ids = selectedRowKeys.map(k => Number(k))
      const res = await productsApi.batchDelete(ids)
      if (res.data.success) {
        message.success(res.data.message)
        setBatchDeleteOpen(false)
        setSelectedRowKeys([])
        fetchData()
      } else {
        message.error(res.data.message || '批量删除失败')
      }
    } catch (e: any) {
      message.error(e.response?.data?.detail || e.message || '批量删除失败')
    }
  }

  const handleBatchBind = async () => {
    if (!selectedAccessoryIds || selectedAccessoryIds.length === 0) {
      message.warning('请选择至少一个配件')
      return
    }
    setBatchBindLoading(true)
    try {
      const finishedProductIds = selectedRowKeys.map(k => Number(k))
      const res = await productsApi.batchBindAccessory({
        finished_product_ids: finishedProductIds,
        accessory_ids: selectedAccessoryIds,
        quantity: 1,
      })
      if (res.data.success) {
        message.success(res.data.message)
        setBatchBindOpen(false)
        setSelectedAccessoryIds([])
        setSelectedRowKeys([])
        fetchData()
      } else {
        message.error(res.data.message || '批量绑定失败')
      }
    } catch (e: any) {
      message.error(e.response?.data?.detail || e.message || '批量绑定失败')
    } finally {
      setBatchBindLoading(false)
    }
  }

  const fetchImportRecords = async () => {
    setImportRecordLoading(true)
    try {
      const params: any = {
        page: importRecordPage,
        page_size: importRecordPageSize,
      }
      if (importRecordStatus) params.status = importRecordStatus
      if (importRecordCreator) params.created_by = importRecordCreator
      if (importRecordDateRange?.[0]) params.start_date = importRecordDateRange[0].format('YYYY-MM-DD')
      if (importRecordDateRange?.[1]) params.end_date = importRecordDateRange[1].format('YYYY-MM-DD')
      const res = await productsApi.getImportRecords(params)
      if (res.data.success) {
        setImportRecords(res.data.data.list)
        setImportRecordTotal(res.data.data.total)
      }
    } catch (e: any) {
      message.error(e.response?.data?.detail || '获取导入记录失败')
    } finally {
      setImportRecordLoading(false)
    }
  }

  useEffect(() => {
    if (importRecordModalOpen) {
      fetchImportRecords()
    }
  }, [importRecordModalOpen, importRecordPage, importRecordPageSize])

  const openImportRecordDetail = async (id: number) => {
    try {
      const res = await productsApi.getImportRecordDetail(id)
      if (res.data.success) {
        setImportRecordDetail(res.data.data)
      }
    } catch (e: any) {
      message.error(e.response?.data?.detail || '获取详情失败')
    }
  }

  const openImportPreviewFromRecord = async (recordId: number, fromDetail: boolean = false) => {
    try {
      message.loading({ content: '正在加载预览数据，数据量较大请等待...', key: 'load-preview', duration: 0 })
      const res = await productsApi.getImportRecordPreviewData(recordId)
      if (res.data.success) {
        const d = res.data.data
        const products = d.products || []
        const platform_products = d.platform_products || []
        if (!products.length && !platform_products.length) {
          message.destroy('load-preview')
          message.warning('预览数据为空')
          return
        }
        setImportPreviewRecordId(recordId)
        setImportPreviewData({
          products,
          platform_products,
          file_name: d.preview_file_name || `产品导入_${new Date().toISOString().slice(0, 10)}.xlsx`,
          total_count: d.total_count || (products.length + platform_products.length),
        })
        setImportPreviewOpen(true)
        if (fromDetail) {
          setImportRecordDetail(null)
        }
        setImportRecordModalOpen(false)
        setTimeout(() => message.destroy('load-preview'), 300)
      } else {
        message.destroy('load-preview')
        message.error(res.data.message || '获取预览数据失败')
      }
    } catch (e: any) {
      message.destroy('load-preview')
      message.error(e.response?.data?.detail || '获取预览数据失败')
    }
  }


  const fetchDetailPlatformProducts = async (productId: number) => {
    setPpLoading(true)
    try {
      const res = await productsApi.getPlatformProducts(productId)
      if (res.data.success) {
        setPpList(res.data.data)
        setPpSelectedRowKeys([])
      }
    } catch (e) {
      message.error('获取平台商品失败')
    } finally {
      setPpLoading(false)
    }
  }

  // 上品至平台（上品成功回执）：提交后后端将勾选行标记「是否已上传平台=是」，并立即只同步一次 ASIN
  const handlePpListToPlatform = () => {
    const productId = ppCurrentProductId || detailModalProduct?.id
    if (!productId) return
    const ids = ppSelectedRowKeys.map(k => Number(k)).filter(n => !Number.isNaN(n))
    if (!ids.length) {
      message.warning('请先勾选需要上品至平台的平台商品行')
      return
    }
    if (ppListToPlatformLoading) return
    Modal.confirm({
      title: '上品至平台',
      content: `确定对勾选的 ${ids.length} 条平台商品行提交「上品至平台」？成功后将标记「是否已上传平台=是」，并立即按领星只同步 ASIN（仅补全 ASIN 为空的行）。`,
      okText: '确定',
      cancelText: '取消',
      onOk: async () => {
        setPpListToPlatformLoading(true)
        try {
          const res = await productsApi.listPlatformProductsToPlatform(productId, ids)
          if (res.data?.success) {
            const d = res.data.data || {}
            const asinSync = d.asin_sync || {}
            const syncedRows = Array.isArray(asinSync.rows) ? asinSync.rows : []
            const detail = syncedRows.length
              ? `：${syncedRows.slice(0, 5).map((r: any) => `${r.sku} → ${r.asin}`).join('；')}${syncedRows.length > 5 ? ` 等 ${syncedRows.length} 条` : ''}`
              : ''
            if (asinSync.error) {
              message.warning(res.data.message || '已标记为已上传平台，但 ASIN 同步失败')
            } else {
              message.success({ content: `${res.data.message || '上品成功'}${detail}`, duration: 6 })
            }
            setPpSelectedRowKeys([])
            await fetchDetailPlatformProducts(productId)
          } else {
            message.error(res.data?.message || '提交上品至平台请求失败')
          }
        } catch (e: any) {
          message.error(e?.response?.data?.detail || e?.message || '提交上品至平台请求失败')
        } finally {
          setPpListToPlatformLoading(false)
        }
      },
    })
  }

  const fetchDetailLogs = async (product: Product, page: number = 1) => {
    setDetailLogsLoading(true)
    try {
      const res = await operationLogsApi.getList({
        module: 'product',
        target_id: product.id,
        page,
        page_size: 10,
      })
      if (res.data.success) {
        setDetailLogs(res.data.data || [])
        setDetailLogsTotal(res.data.total || 0)
        setDetailLogsPage(res.data.page || page)
      }
    } catch (e) {
      message.error('获取操作日志失败')
    } finally {
      setDetailLogsLoading(false)
    }
  }

  const fetchDetailAccessoryInfo = async (product: Product) => {
    setDetailAccessoryLoading(true)
    try {
      const isFinished = Array.isArray(product.product_type)
        ? product.product_type.includes('finished')
        : (product.product_type || '').split(',').includes('finished')
      const isAccessory = Array.isArray(product.product_type)
        ? product.product_type.includes('accessory')
        : (product.product_type || '').split(',').includes('accessory')

      if (isFinished) {
        const res = await productBindingsApi.getByFinished(product.id)
        if (res.data.success) {
          setDetailAccessoryList(res.data.data || [])
        }
      } else if (isAccessory) {
        const res = await productBindingsApi.getByAccessory(product.id)
        if (res.data.success) {
          setDetailAccessoryList(res.data.data || [])
        }
      } else {
        setDetailAccessoryList([])
      }
    } catch (e) {
      message.error('获取配件信息失败')
    } finally {
      setDetailAccessoryLoading(false)
    }
  }

  // 编辑模式下进入 accessory tab 时，加载可编辑的绑定数据
  useEffect(() => {
    if (!detailEditMode || !detailModalProduct || detailActiveTab !== 'accessory') return
    if (isFinishedProduct(detailModalProduct)) {
      setBindingProduct(detailModalProduct)
      fetchBindings(detailModalProduct.id)
    } else if (isAccessoryProduct(detailModalProduct)) {
      setAccBindingProduct(detailModalProduct)
      fetchAccBindings(detailModalProduct.id)
    }
  }, [detailEditMode, detailActiveTab, detailModalProduct])

  const handlePpCreate = () => {
    setPpEditingItem(null)
    ppForm.resetFields()
    setPpTransferTargetKeys([])
    setPpModalOpen(true)
  }

  const handlePpEdit = (item: PlatformProduct) => {
    setPpEditingItem(item)
    setPpTransferTargetKeys(item.store_ids.map(String))
    ppForm.resetFields()
    ppForm.setFieldsValue({
      platform: item.platform,
      platform_product_id: item.platform_product_id,
      asin: item.asin,
      sku: item.sku,
      title: item.title,
      highlight: item.highlight,
      title_en: item.title_en,
      image_url: item.image_url,
      images: item.images?.length ? item.images : (item.image_url ? [item.image_url] : []),
      description: item.description,
      bullet_points: item.bullet_points,
      keywords: item.keywords,
      currency: item.currency,
      price: item.price,
      status: item.status,
      is_uploaded_to_platform: !!item.is_uploaded_to_platform,
      is_merged_variant: !!item.is_merged_variant,
    })
    setPpModalOpen(true)
  }

  const handleOpenTransfer = () => {
    setPpTransferFilterGroupId(undefined)
    setPpTransferOpen(true)
  }

  const handlePpSubmit = async () => {
    const productId = ppCurrentProductId || detailModalProduct?.id
    console.log('handlePpSubmit start', productId, ppTransferTargetKeys)
    if (!productId) return
    if (ppTransferTargetKeys.length === 0) {
      message.warning('请先选择店铺')
      return
    }
    try {
      const values = await ppForm.validateFields()
      console.log('handlePpSubmit values', values)
      if (values.platform === 'other') {
        const name = (values.custom_platform_name || '').trim()
        if (!name) return
        values.platform = name
        setCustomPlatforms(saveCustomPlatform(name))
      }
      delete values.custom_platform_name
      const submitData = {
        ...values,
        store_ids: ppTransferTargetKeys.map(Number),
      }
      if (ppEditingItem) {
        await productsApi.updatePlatformProduct(productId, ppEditingItem.id, submitData)
        message.success('平台商品更新成功')
      } else {
        await productsApi.createPlatformProduct(productId, submitData)
        message.success('平台商品创建成功')
      }
      setPpModalOpen(false)
      const res = await productsApi.getPlatformProducts(productId)
      if (res.data.success) setPpList(res.data.data)
      fetchData()
    } catch (e: any) {
      console.error('handlePpSubmit error', e)
      if (e.errorFields) return
      message.error(e?.response?.data?.detail || e?.message || '操作失败')
    }
  }

  // ===== 合并做变体：校验父体编码一致 → 每个产品选择 Amazon 平台商品 → 写入飞书 RPA =====
  const handleOpenMergeVariant = async () => {
    if (selectedRowKeys.length === 0) {
      message.warning('请先选择要操作的商品')
      return
    }
    if (mergeVariantLoading) {
      message.info('正在处理中，请稍候')
      return
    }
    setMergeVariantLoading(true)
    try {
      const ids = selectedRowKeys.map(k => Number(k))
      const detailResults = await Promise.all(ids.map(id => productsApi.getById(id)))
      const rows: MergeVariantRow[] = detailResults.map((res, idx) => {
        const d = res.data?.data
        if (!d) throw new Error(`获取产品信息失败（ID:${ids[idx]}）`)
        const amazonProducts = (d.platform_products || []).filter(
          (pp: PlatformProduct) => (pp.platform || '').toLowerCase() === 'amazon'
        )
        return {
          productId: d.id,
          productCode: d.product_code || '',
          productName: d.name || '',
          parentCode: (d.parent_code || '').trim(),
          parentTitle: (d.parent_title || '').trim(),
          amazonProducts,
        }
      })
      const codes = rows.map(r => r.parentCode)
      if (codes.some(c => !c)) {
        message.error('勾选的产品中存在未填写父体编码的产品，请先完善父体编码')
        return
      }
      if (new Set(codes).size > 1) {
        message.error('勾选的产品父体编码不一致，无法合并做变体')
        return
      }
      const titles = Array.from(new Set(rows.map(r => r.parentTitle).filter(Boolean)))
      setMergeVariantParentCode(codes[0])
      setMergeVariantTitle(titles.length === 1 ? titles[0] : '')
      setMergeVariantRows(rows)
      setMergeVariantStoreId(undefined)
      setMergeVariantStoreOptions(buildMergeVariantStoreOptions(rows))
      setMergeVariantOpen(true)
    } catch (e: any) {
      message.error(e?.response?.data?.detail || e?.message || '获取产品信息失败')
    } finally {
      setMergeVariantLoading(false)
    }
  }

  const handleSubmitMergeVariant = async () => {
    if (mergeVariantRows.length === 0) return
    const parentTitle = mergeVariantTitle.trim()
    if (!parentTitle) {
      message.warning('请填写父标题')
      return
    }
    if (!mergeVariantStoreId) {
      message.warning('请选择店铺')
      return
    }
    const items: { product_id: number; platform_product_id: number }[] = []
    for (const row of mergeVariantRows) {
      const pp = findMergeVariantPlatformProduct(row, mergeVariantStoreId)
      if (!pp) {
        message.error(`产品「${row.productCode || row.productName}」在所选店铺中没有可用的 Amazon 平台商品`)
        return
      }
      items.push({ product_id: row.productId, platform_product_id: pp.id })
    }
    setMergeVariantSubmitting(true)
    try {
      const res = await productsApi.mergeVariant({
        items,
        parent_title: parentTitle,
      })
      if (res.data?.success) {
        message.success(res.data.message || '合并变体RPA任务已触发')
        setMergeVariantOpen(false)
        setMergeVariantTitle('')
        setMergeVariantStoreId(undefined)
        setMergeVariantStoreOptions([])
        setSelectedRowKeys([])
        fetchData()
      } else {
        message.error(res.data?.message || '合并做变体失败')
      }
    } catch (e: any) {
      message.error(e?.response?.data?.detail || e?.message || '合并做变体失败')
    } finally {
      setMergeVariantSubmitting(false)
    }
  }

  const handlePpDelete = async (ppId: number) => {
    const productId = ppCurrentProductId || detailModalProduct?.id
    if (!productId) return
    try {
      await productsApi.deletePlatformProduct(productId, ppId)
      message.success('平台商品删除成功')
      const res = await productsApi.getPlatformProducts(productId)
      if (res.data.success) setPpList(res.data.data)
      fetchData()
    } catch (e) {
      message.error('删除失败')
    }
  }

  // 平台信息行的站点语言 + AI 翻译状态单元格
  const renderPpLangCell = (_: any, record: PlatformProduct) => {
    if (!record.lang) return <span style={{ color: '#bbb' }}>-</span>
    const statusMap: Record<string, { color: string; text: string }> = {
      pending: { color: 'processing', text: '翻译中' },
      success: { color: 'success', text: '已翻译' },
      failed: { color: 'error', text: '翻译失败' },
    }
    const st = record.translate_status ? statusMap[record.translate_status] : undefined
    return (
      <Space size={4} direction="vertical" style={{ lineHeight: 1.4 }}>
        <Space size={4}>
          <GlobalOutlined style={{ color: '#1677ff' }} />
          <Tag color="geekblue" style={{ marginInlineEnd: 0 }}>
            {record.lang_label || record.lang}
          </Tag>
          {record.manual_locked && (
            <Tooltip title="该译文已被人工编辑锁定，保存新品时不会自动覆盖；可用「重新翻译」强制刷新">
              <Tag color="orange" style={{ marginInlineEnd: 0 }}>已锁定</Tag>
            </Tooltip>
          )}
        </Space>
        {st && <Tag color={st.color} style={{ marginInlineEnd: 0 }}>{st.text}</Tag>}
      </Space>
    )
  }

  const refreshPpList = async (productId: number) => {
    const res = await productsApi.getPlatformProducts(productId)
    if (res.data.success) {
      setPpList(res.data.data)
      // 同步详情抽屉内产品对象的平台信息，避免抽屉标签页数据陈旧
      setDetailModalProduct((prev: Product | null) =>
        prev && prev.id === productId ? { ...prev, platform_products: res.data.data } : prev
      )
    }
  }

  const handlePpRetranslate = async (record: PlatformProduct) => {
    const productId = ppCurrentProductId || detailModalProduct?.id
    if (!productId) {
      message.error('未找到所属产品，请重新打开产品详情')
      return
    }
    if (!record.lang) {
      message.warning('该行没有站点语言标记，仅新品按站点生成的语言行支持翻译')
      return
    }
    const run = async () => {
      setPpRetranslatingId(record.id)
      try {
        const res = await productsApi.retranslatePlatformProduct(productId, record.id)
        if (res.data?.success) {
          message.success(`已重新翻译为${record.lang_label || record.lang}`)
          await refreshPpList(productId)
        } else {
          message.error(res.data?.detail || '重新翻译失败')
        }
      } catch (e: any) {
        message.error(e?.response?.data?.detail || e?.message || '重新翻译失败')
        await refreshPpList(productId)
      } finally {
        setPpRetranslatingId(null)
      }
    }
    if (record.manual_locked) {
      Modal.confirm({
        title: '该行译文已被人工编辑锁定',
        content: `重新翻译将用 AI 结果覆盖当前「${record.lang_label || record.lang}」文案并解除锁定，是否继续？`,
        okText: '覆盖并重新翻译',
        cancelText: '取消',
        okButtonProps: { danger: true },
        zIndex: 1060,
        onOk: run,
      })
    } else {
      await run()
    }
  }

  const getPpActionMenuItems = (record: PlatformProduct): MenuProps['items'] => {
    const items: NonNullable<MenuProps['items']> = []
    if (hasPermission('platform:edit') && record.lang) {
      items.push({
        key: 'retranslate',
        label: ppRetranslatingId === record.id ? '翻译中…' : '重新翻译',
        icon: ppRetranslatingId === record.id ? <LoadingOutlined /> : <GlobalOutlined />,
        disabled: ppRetranslatingId !== null,
        onClick: () => handlePpRetranslate(record),
      })
    }
    if (hasPermission('platform:edit')) {
      items.push({
        key: 'edit',
        label: '编辑',
        icon: <EditOutlined />,
        onClick: () => handlePpEdit(record),
      })
    }
    if (hasPermission('platform:delete')) {
      items.push({
        key: 'delete',
        label: '删除',
        icon: <DeleteOutlined />,
        danger: true,
        onClick: () => {
          Modal.confirm({
            title: '确定删除该平台商品?',
            okText: '确定删除',
            cancelText: '取消',
            okButtonProps: { danger: true },
            zIndex: 1050,
            onOk: () => handlePpDelete(record.id),
          })
        },
      })
    }
    return items
  }

  const handleStockClick = async (product: Product) => {
    setStockModalProduct(product)
    setStockModalOpen(true)
    setStockLoading(true)
    try {
      const [batchRes, historyRes] = await Promise.all([
        inventoryBatchesApi.getProductBatches(product.id),
        inventoryBatchesApi.getProductHistory(product.id),
      ])
      if (batchRes.data.success) setStockData(batchRes.data.data)
      if (batchRes.data.platform_stock) setStockPlatformData(batchRes.data.platform_stock)
      else setStockPlatformData([])
      if (batchRes.data.group_stock) setStockGroupData(batchRes.data.group_stock)
      else setStockGroupData([])
      if (historyRes.data.success) setStockHistory(historyRes.data.data)
    } catch (e) {
      message.error('获取库存信息失败')
    } finally {
      setStockLoading(false)
    }
  }

  const downloadTemplate = useCallback(async () => {
    try {
      const res = await productsApi.downloadTemplate()
      const url = window.URL.createObjectURL(new Blob([res.data], {
        type: 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
      }))
      const link = document.createElement('a')
      link.href = url
      link.setAttribute('download', '产品导入模板_' + new Date().toISOString().split('T')[0] + '.xlsx')
      document.body.appendChild(link)
      link.click()
      document.body.removeChild(link)
      window.URL.revokeObjectURL(url)
      message.success('模板下载成功')
    } catch (e: any) {
      message.error('模板下载失败: ' + (e.message || '未知错误'))
    }
  }, [])

  const handleExport = useCallback(async () => {
    try {
      message.loading({ content: '正在导出，请稍候...', key: 'export-loading', duration: 0 })
      const params: any = {}
      if (filters.search) params.search = filters.search
      if (filters.product_type && filters.product_type.length > 0) params.product_type = filters.product_type
      if (filters.product_attribute) params.product_attribute = filters.product_attribute
      if (filters.status) params.status = filters.status

      const res = await productsApi.exportProducts(params)
      message.destroy('export-loading')
      const url = window.URL.createObjectURL(new Blob([res.data], {
        type: 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
      }))
      const link = document.createElement('a')
      link.href = url
      link.setAttribute('download', '产品列表_' + new Date().toISOString().split('T')[0] + '.xlsx')
      document.body.appendChild(link)
      link.click()
      document.body.removeChild(link)
      window.URL.revokeObjectURL(url)
      message.success('导出成功')
    } catch (e: any) {
      message.destroy('export-loading')
      message.error('导出失败: ' + (e.message || '未知错误'))
    }
  }, [filters])

  const handleImportClick = () => {
    fileInputRef.current?.click()
  }

  const handleFileChange = async (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0]
    if (!file) return

    setUploading(true)
    try {
      const res = await productsApi.uploadPreview(file)
      if (res.data.success) {
        const recordId = res.data.data?.record_id
        message.info('文件已上传成功，正在后台解析预览数据...', 5)

        // 后台轮询等待预览就绪，就绪后弹出提示（用户可点击打开导入记录）
        if (recordId) {
          _pollPreviewReady(recordId)
        }
      } else {
        message.error(res.data.message || '文件上传失败')
      }
    } catch (e: any) {
      const errorMsg = e.response?.data?.detail || e.message || '文件上传失败'
      message.error(errorMsg, 8)
    } finally {
      setUploading(false)
      e.target.value = ''
    }
  }

  // 轮询预览状态，就绪后弹出可点击的提示
  const _pollPreviewReady = (recordId: number) => {
    let pollCount = 0
    const MAX_POLL = 180 // 最多轮询 3 分钟（每2秒一次）
    const timer = setInterval(async () => {
      pollCount++
      if (pollCount > MAX_POLL) {
        clearInterval(timer)
        return
      }
      try {
        const statusRes = await productsApi.getImportRecordStatus(recordId)
        const previewStatus = statusRes.data.data?.preview_status
        if (previewStatus === 'success') {
          clearInterval(timer)
          message.success({
            content: (
              <span>
                预览数据已解析完成！{' '}
                <a onClick={() => { message.destroy(`preview-ready-${recordId}`); setImportRecordModalOpen(true); fetchImportRecords() }} style={{ fontWeight: 600 }}>
                  点击查看导入记录 →
                </a>
              </span>
            ),
            key: `preview-ready-${recordId}`,
            duration: 10,
          })
        } else if (previewStatus === 'failed') {
          clearInterval(timer)
          message.error({
            content: (
              <span>
                文件解析失败！{' '}
                <a onClick={() => { message.destroy(`preview-ready-${recordId}`); setImportRecordModalOpen(true); fetchImportRecords() }} style={{ fontWeight: 600 }}>
                  查看错误详情 →
                </a>
              </span>
            ),
            key: `preview-ready-${recordId}`,
            duration: 15,
          })
        }
      } catch { /* 静默 */ }
    }, 2000)
  }

  // 轮询检测导入处理完成，完成后弹出提示
  const _pollImportComplete = (recordId: number) => {
    let pollCount = 0
    const MAX_POLL = 600 // 最多轮询10分钟（每1秒一次）
    const timer = setInterval(async () => {
      pollCount++
      if (pollCount > MAX_POLL) {
        clearInterval(timer)
        return
      }
      try {
        const statusRes = await productsApi.getImportRecordStatus(recordId)
        if (statusRes.data.success) {
          const d = statusRes.data.data
          if (d.status === 'success' || d.status === 'partial_success' || d.status === 'failed') {
            clearInterval(timer)
            const isOk = d.status !== 'failed'
            const pOk = d.product_success ?? 0
            const pTotal = d.product_total ?? 0
            const ppOk = d.platform_success ?? 0
            const ppTotal = d.platform_total ?? 0
            message[isOk ? 'success' : 'error']({
              content: (
                <span>
                  导入{d.status === 'success' ? '完成' : d.status === 'partial_success' ? '部分完成' : '失败'}！{' '}
                  产品 {pOk}/{pTotal}，平台商品 {ppOk}/{ppTotal}。{' '}
                  <a onClick={() => { message.destroy(`import-done-${recordId}`); setImportRecordModalOpen(true); fetchImportRecords() }} style={{ fontWeight: 600 }}>
                    查看详情 →
                  </a>
                </span>
              ),
              key: `import-done-${recordId}`,
              duration: isOk ? 10 : 15,
            })
          }
        }
      } catch { /* 静默 */ }
    }, 1000)
  }

  const handleConfirmImport = async () => {
    if (!importPreviewRecordId) {
      message.warning('缺少导入记录ID')
      return
    }
    setImporting(true)
    try {
      const total = importPreviewData.total_count || (importPreviewData.products.length + importPreviewData.platform_products.length)
      // 传 record_id 让后端从 DB 读完整数据执行导入（前端数据可能被分页截断）
      const submitRes = await productsApi.batchImport({
        products: [],
        platform_products: [],
        file_name: importPreviewData.file_name || `产品导入_${new Date().toISOString().slice(0, 10)}.xlsx`,
        record_id: importPreviewRecordId,
      })
      if (!submitRes.data.success) {
        message.error(submitRes.data.message || '提交导入任务失败')
        return
      }
      message.success(`已提交 ${total} 条数据到后台导入，可在"导入记录"中查看进度`)
      setImportPreviewOpen(false)
      setImportPreviewData({ products: [], platform_products: [] })
      setImportPreviewRecordId(null)
      setImportErrors([])
      fetchData()
      // 轮询检测处理完成
      _pollImportComplete(importPreviewRecordId!)
    } catch (e: any) {
      const errorMsg = e.response?.data?.detail || e.message || '导入失败'
      message.error(errorMsg)
    } finally {
      setImporting(false)
    }
  }

  const handleBatchCreateShipment = async () => {
    const selectedProducts = products.filter(p => selectedRowKeys.includes(p.id))
    if (selectedProducts.length === 0) {
      message.warning('请先选择要操作的商品')
      return
    }

    // 检测是否包含配件
    const accessoryProducts = selectedProducts.filter(p => {
      const types = Array.isArray(p.product_type) ? p.product_type :
                   (p.product_type ? p.product_type.split(',') : [])
      return types.includes('accessory')
    })
    if (accessoryProducts.length > 0) {
      const names = accessoryProducts.map(p => `[${p.product_code}] ${p.name}`).join('、')
      message.error(`选中的商品包含配件，无法生成发货单：${names}`)
      return
    }

    // 从筛选条件中获取店铺分组
    const storeGroupCondition = filterConditions.find(c => c.field === 'store_group_stock' && c.extra_value)
    let storeGroupId = storeGroupCondition ? Number(storeGroupCondition.extra_value) : undefined
    let storeGroupName = groups.find(g => g.id === storeGroupId)?.name

    // 如果没有筛选店铺分组库存，提示用户选择一个分组
    if (!storeGroupId) {
      message.warning('请先筛选店铺分组库存，选择一个分组后再生成发货单')
      return
    }

    Modal.confirm({
      title: '批量生成发货单',
      content: (
        <div>
          <div>将根据选中的 <b>{selectedProducts.length}</b> 个商品生成发货单</div>
          {storeGroupName && <div>店铺分组：<b>{storeGroupName}</b></div>}
        </div>
      ),
      okText: '生成',
      cancelText: '取消',
      onOk: async () => {
        setShipmentCreating(true)
        try {
          const orderNumber = `FH${dayjs().format('YYYYMMDDHHmmss')}`
          const items = selectedProducts.map(p => ({
            product_id: p.id,
            product_code: p.product_code,
            product_name: p.name,
            stock_quantity: p.store_group_quantity !== undefined && p.store_group_quantity !== null ? p.store_group_quantity : (p.local_quantity || 0),
          }))

          const res = await shipmentsApi.create({
            order_number: orderNumber,
            store_group_id: storeGroupId,
            store_group_name: storeGroupName,
            items,
          })

          if (res.data.success) {
            message.success(`发货单创建成功，共 ${items.length} 个商品`)
            setSelectedRowKeys([])
          } else {
            message.error(res.data.detail || '创建发货单失败')
          }
        } catch (err: any) {
          message.error(err?.response?.data?.detail || '创建发货单失败')
        } finally {
          setShipmentCreating(false)
        }
      },
    })
  }

  const fetchDataFix = useCallback(async (page = dataFixPage, issue = dataFixIssue, keyword = dataFixKeyword, pageSize = dataFixPageSize) => {
    setDataFixLoading(true)
    try {
      const res = await productsApi.getIncompleteList({
        page,
        page_size: pageSize,
        issue,
        keyword: keyword.trim(),
      })
      if (res.data.success) {
        setDataFixProducts(res.data.data.items || [])
        setDataFixTotal(res.data.data.total || 0)
        setDataFixPage(page)
        setDataFixPageSize(pageSize)
      }
    } catch (e: any) {
      message.error(e.response?.data?.detail || '获取数据补齐列表失败')
    } finally {
      setDataFixLoading(false)
    }
  }, [dataFixPage, dataFixIssue, dataFixKeyword, dataFixPageSize])

  const openDataFix = useCallback(() => {
    setDataFixOpen(true)
    setDataFixIssue('all')
    setDataFixKeyword('')
    setDataFixPage(1)
    fetchDataFix(1, 'all', '')
  }, [fetchDataFix])

  const handleDataFixEdit = (product: any) => {
    // 打开产品信息查看弹窗（弹窗内可再切换编辑）
    openDetailModal(product)
    setDetailModalOpen(true)
  }

  // 成品配件绑定管理
  const openBindingDrawer = async (product: Product) => {
    setBindingProduct(product)
    setBindingDrawerOpen(true)
    await fetchBindings(product.id)
  }

  const fetchBindings = async (productId: number) => {
    setBindingLoading(true)
    try {
      const res = await productBindingsApi.getByFinished(productId)
      if (res.data.success) {
        setBindingList(res.data.data || [])
      }
    } catch (e) {
      message.error('获取配件绑定失败')
    } finally {
      setBindingLoading(false)
    }
  }


  const handleBindingCreate = async () => {
    setBindingEditingItem(null)
    bindingForm.resetFields()
    // 加载全量配件列表（不受筛选限制）
    await loadAllAccessories()
    setBindingModalOpen(true)
  }

  const loadAllAccessories = async (page: number = 1, append: boolean = false, search: string = '') => {
    try {
      if (append) {
        setAccLoadingMore(true)
      }
      // 查询配件，按id正序排序，支持搜索
      const res = await productsApi.getList({
        page: page,
        page_size: 100,
        product_type: 'accessory',
        sort_by: 'id',
        sort_order: 'asc',
        search: search || undefined
      })
      if (res.data.success) {
        const newProducts = res.data.data || []
        if (append) {
          // 滚动加载更多，追加数据
          setAllAccessories(prev => [...prev, ...newProducts])
        } else {
          // 首次加载或搜索，替换数据
          setAllAccessories(newProducts)
        }
        setAccTotal(res.data.total || 0)
        setAccPage(page)
        return newProducts
      }
      return []
    } catch (e) {
      message.error('加载配件列表失败')
      return []
    } finally {
      setAccLoadingMore(false)
    }
  }

  const loadMoreAccessories = async () => {
    if (accLoadingMore) return
    const nextPage = accPage + 1
    const loadedCount = allAccessories.length
    if (loadedCount >= accTotal) return
    await loadAllAccessories(nextPage, true, accSearchText)
  }

  // 配件搜索（防抖）
  const handleAccSearch = (value: string) => {
    setAccSearchText(value)
    if (accSearchTimeoutRef.current) {
      clearTimeout(accSearchTimeoutRef.current)
    }
    accSearchTimeoutRef.current = setTimeout(() => {
      loadAllAccessories(1, false, value)
    }, 500)
  }

  const handleBindingEdit = async (binding: any) => {
    setBindingEditingItem(binding)
    // 先加载配件列表，确保 Select 能显示产品名称而不是 ID
    const loadedProducts = await loadAllAccessories(1, false, '')
    // 如果当前编辑的配件不在已加载列表中，单独拉取详情并补充到列表
    if (binding.accessory_product_id && !loadedProducts.some((p: Product) => p.id === binding.accessory_product_id)) {
      try {
        const res = await productsApi.getById(binding.accessory_product_id)
        if (res.data.success && res.data.data) {
          setAllAccessories(prev => [res.data.data, ...prev])
        }
      } catch (e) {
        // 忽略单个产品详情加载失败
      }
    }
    bindingForm.setFieldsValue({
      accessory_product_id: binding.accessory_product_id,
      quantity: binding.quantity,
    })
    setBindingModalOpen(true)
  }

  const handleBindingSubmit = async () => {
    if (!bindingProduct) return
    try {
      const values = await bindingForm.validateFields()
      if (bindingEditingItem) {
        await productBindingsApi.update(bindingEditingItem.id, {
          finished_product_id: bindingProduct.id,
          accessory_product_id: values.accessory_product_id,
          quantity: values.quantity,
        })
        message.success('绑定更新成功')
      } else {
        await productBindingsApi.create({
          finished_product_id: bindingProduct.id,
          accessory_product_id: values.accessory_product_id,
          quantity: values.quantity,
        })
        message.success('绑定创建成功')
      }
      setBindingModalOpen(false)
      fetchBindings(bindingProduct.id)
    } catch (e: any) {
      if (e.errorFields) return
      const errorMsg = e.response?.data?.detail || e.message || '操作失败'
      message.error(errorMsg)
    }
  }

  const handleBindingDelete = async (bindingId: number) => {
    try {
      await productBindingsApi.delete(bindingId)
      message.success('绑定已删除')
      if (bindingProduct) fetchBindings(bindingProduct.id)
    } catch (e) {
      message.error('删除失败')
    }
  }

  // ========== 配件绑定成品（反向查看） ==========

  const openAccBindingDrawer = async (product: Product) => {
    setAccBindingProduct(product)
    setAccBindingDrawerOpen(true)
    await fetchAccBindings(product.id)
  }

  const fetchAccBindings = async (productId: number) => {
    setAccBindingLoading(true)
    try {
      const res = await productBindingsApi.getByAccessory(productId)
      if (res.data.success) {
        setAccBindingList(res.data.data || [])
      }
    } catch (e) {
      message.error('获取绑定成品失败')
    } finally {
      setAccBindingLoading(false)
    }
  }

  const handleAccBindingCreate = async () => {
    setAccBindingEditingItem(null)
    accBindingForm.resetFields()
    // 加载全量成品列表（不受筛选限制）
    await loadAllFinishedProducts()
    setAccBindingModalOpen(true)
  }
  const loadAllFinishedProducts = async (page: number = 1, append: boolean = false, search: string = '') => {
    try {
      if (append) {
        setFinishedLoadingMore(true)
      }
      // 查询成品，按id正序排序，支持搜索
      const res = await productsApi.getList({
        page: page,
        page_size: 100,
        product_type: 'finished',
        sort_by: 'id',
        sort_order: 'asc',
        search: search || undefined
      })
      if (res.data.success) {
        const newProducts = res.data.data || []
        if (append) {
          setAllFinishedProducts(prev => [...prev, ...newProducts])
        } else {
          setAllFinishedProducts(newProducts)
        }
        setFinishedTotal(res.data.total || 0)
        setFinishedPage(page)
        return newProducts
      }
      return []
    } catch (e) {
      message.error('加载成品列表失败')
      return []
    } finally {
      setFinishedLoadingMore(false)
    }
  }

  // 加载更多成品（使用当前搜索关键词）
  const loadMoreFinishedProducts = async () => {
    if (finishedLoadingMore) return
    const nextPage = finishedPage + 1
    const loadedCount = allFinishedProducts.length
    if (loadedCount >= finishedTotal) return
    await loadAllFinishedProducts(nextPage, true, finishedSearchText)
  }

  // 成品搜索（防抖）
  const handleFinishedSearch = (value: string) => {
    setFinishedSearchText(value)
    if (finishedSearchTimeoutRef.current) {
      clearTimeout(finishedSearchTimeoutRef.current)
    }
    finishedSearchTimeoutRef.current = setTimeout(() => {
      loadAllFinishedProducts(1, false, value)
    }, 500)
  }

  const handleAccBindingEdit = async (binding: any) => {
    setAccBindingEditingItem(binding)
    // 先加载成品列表，确保 Select 能显示产品名称而不是 ID
    const loadedProducts = await loadAllFinishedProducts(1, false, '')
    // 如果当前编辑的成品不在已加载列表中，单独拉取详情并补充到列表
    if (binding.finished_product_id && !loadedProducts.some((p: Product) => p.id === binding.finished_product_id)) {
      try {
        const res = await productsApi.getById(binding.finished_product_id)
        if (res.data.success && res.data.data) {
          setAllFinishedProducts(prev => [res.data.data, ...prev])
        }
      } catch (e) {
        // 忽略单个产品详情加载失败
      }
    }
    accBindingForm.setFieldsValue({
      finished_product_id: binding.finished_product_id,
      quantity: binding.quantity,
    })
    setAccBindingModalOpen(true)
  }

  const handleAccBindingSubmit = async () => {
    if (!accBindingProduct) return
    try {
      const values = await accBindingForm.validateFields()
      if (accBindingEditingItem) {
        await productBindingsApi.update(accBindingEditingItem.id, {
          finished_product_id: values.finished_product_id,
          accessory_product_id: accBindingProduct.id,
          quantity: values.quantity,
        })
        message.success('绑定更新成功')
      } else {
        await productBindingsApi.create({
          finished_product_id: values.finished_product_id,
          accessory_product_id: accBindingProduct.id,
          quantity: values.quantity,
        })
        message.success('绑定创建成功')
      }
      setAccBindingModalOpen(false)
      fetchAccBindings(accBindingProduct.id)
    } catch (e: any) {
      if (e.errorFields) return
      const errorMsg = e.response?.data?.detail || e.message || '操作失败'
      message.error(errorMsg)
    }
  }

  const handleAccBindingDelete = async (bindingId: number) => {
    try {
      await productBindingsApi.delete(bindingId)
      message.success('绑定已删除')
      if (accBindingProduct) fetchAccBindings(accBindingProduct.id)
    } catch (e) {
      message.error('删除失败')
    }
  }

  const handleShelfEditStart = (batchId: number, currentValue: string) => {
    setShelfEditBatchId(batchId)
    setShelfEditValue(currentValue || '')
    setTimeout(() => shelfInputRef.current?.focus(), 100)
  }

  const handleShelfEditConfirm = async () => {
    if (shelfEditBatchId == null) return
    try {
      await inventoryBatchesApi.updateShelfNumber(shelfEditBatchId, shelfEditValue)
      message.success('货架号更新成功')
      setShelfEditBatchId(null)
      setShelfEditValue('')
      if (stockModalProduct) {
        const batchRes = await inventoryBatchesApi.getProductBatches(stockModalProduct.id)
        if (batchRes.data.success) setStockData(batchRes.data.data)
        if (batchRes.data.platform_stock) setStockPlatformData(batchRes.data.platform_stock)
        if (batchRes.data.group_stock) setStockGroupData(batchRes.data.group_stock)
      }
    } catch (e: any) {
      message.error('更新货架号失败')
    }
  }

  const handleColumnToggle = (key: string, checked: boolean) => {
    setColumnStates(prev => 
      prev.map(col => col.key === key ? { ...col, visible: checked } : col)
    )
  }

  const handleResetColumns = () => {
    if (columnSettingTarget === 'main') {
      setColumnStates(defaultColumns)
    } else {
      setPpColumnStates(defaultPpColumns)
    }
  }
  
  const handlePpColumnToggle = (key: string, checked: boolean) => {
    setPpColumnStates(prev => 
      prev.map(col => col.key === key ? { ...col, visible: checked } : col)
    )
  }


  const handleCurrentColumnToggle = (key: string, checked: boolean) => {
    if (columnSettingTarget === 'main') {
      handleColumnToggle(key, checked)
    } else {
      handlePpColumnToggle(key, checked)
    }
  }

  const handleDragStart = (index: number, e: React.DragEvent) => {
    setDraggedIndex(index)
    e.dataTransfer.effectAllowed = 'move'
    e.dataTransfer.setData('text/html', 'drag')
    // 保存当前状态
    setDisplayColumns(columnSettingTarget === 'main' ? [...columnStates] : [...ppColumnStates])
  }

  const handleDragEnd = () => {
    setDraggedIndex(null)
    setDragOverIndex(null)
    setDisplayColumns(null)
  }

  const handleDragOver = (e: React.DragEvent) => {
    e.preventDefault()
    e.dataTransfer.dropEffect = 'move'
  }

  const handleDragEnter = (index: number) => {
    if (draggedIndex === null || draggedIndex === index || !displayColumns) return
    setDragOverIndex(index)
    
    // 实时更新预览
    const newColumns = [...displayColumns]
    const [draggedItem] = newColumns.splice(draggedIndex, 1)
    newColumns.splice(index, 0, draggedItem)
    setDisplayColumns(newColumns)
    // 更新拖拽索引
    setDraggedIndex(index)
  }

  const handleDragLeave = () => {
    // 不清除 dragOverIndex，保持视觉效果
  }

  const handleDrop = (targetIndex: number) => {
    if (draggedIndex === null || !displayColumns) return
    
    if (columnSettingTarget === 'main') {
      setColumnStates(displayColumns)
    } else {
      setPpColumnStates(displayColumns)
    }
    
    setDraggedIndex(null)
    setDragOverIndex(null)
    setDisplayColumns(null)
  }

  const handlePpResize = (index: number) => {
    return (_e: React.SyntheticEvent, { size }: ResizeCallbackData) => {
      const newColumnStates = [...ppColumnStates]
      const currentIndex = newColumnStates.findIndex((_col, i) => i === index)
      if (currentIndex !== -1 && newColumnStates[currentIndex]) {
        newColumnStates[currentIndex] = {
          ...newColumnStates[currentIndex],
          width: size.width,
        }
        setPpColumnStates(newColumnStates)
      }
    }
  }

  const handleResize = (index: number) => {
    return (_e: React.SyntheticEvent, { size }: ResizeCallbackData) => {
      const newColumnStates = [...columnStates]
      const currentIndex = newColumnStates.findIndex((_, i) => i === index)
      if (currentIndex !== -1 && newColumnStates[currentIndex]) {
        const column = newColumnStates[currentIndex]
        const minWidth = column.minWidth || 80
        const finalWidth = Math.max(size.width, minWidth)
        newColumnStates[currentIndex] = {
          ...column,
          width: finalWidth,
        }
        setColumnStates(newColumnStates)
      }
    }
  }

  const getColumns = (): ColumnsType<Product> => {
    const baseColumns: ColumnsType<Product> = columnStates
      .filter(col => col.visible)
      .map((col, index) => {
        const column: any = {
          title: <div style={{ whiteSpace: 'nowrap' }}>{col.title}</div>,
          dataIndex: col.key,
          key: col.key,
          width: col.width,
          onHeaderCell: (column: any) => ({
            width: column.width,
            minWidth: col.minWidth,
            onResize: handleResize(columnStates.findIndex(c => c.key === col.key)),
            style: { whiteSpace: 'nowrap' },
          }),
        }

        if (col.key === 'product_code') {
          column.render = (text: string, record: Product) => (
            <a
              style={{ color: '#1890ff', cursor: 'pointer' }}
              onClick={() => {
                openDetailModal(record)
                setDetailActiveTab('basic')
                setDetailEditMode(false)
                setDetailModalOpen(true)
              }}
            >
              {text || '-'}
            </a>
          )
        } else if (col.key === 'main_image') {
          column.render = (_: any, record: Product) => {
            const url = record.images?.[0] || record.main_image
            return url ? (
              <Image
                src={url}
                width={40}
                height={40}
                style={{ objectFit: 'cover', borderRadius: 4 }}
                preview={{ mask: false }}
                loading="lazy"
                placeholder={
                  <div style={{ width: 40, height: 40, background: '#f0f0f0', borderRadius: 4, display: 'flex', alignItems: 'center', justifyContent: 'center' }}>
                    <AppstoreOutlined style={{ color: '#ccc' }} />
                  </div>
                }
              />
            ) : (
              <div style={{ width: 40, height: 40, background: '#f0f0f0', borderRadius: 4, display: 'flex', alignItems: 'center', justifyContent: 'center' }}>
                <AppstoreOutlined style={{ color: '#ccc' }} />
              </div>
            )
          }
        } else if (col.key === 'name' || col.key === 'name_en') {
          column.render = (text: string) => (
            <div style={{ 
              wordBreak: 'break-word', 
              whiteSpace: 'pre-wrap', 
              lineHeight: 1.5 
            }}>
              {text || '-'}
            </div>
          )
        } else if (col.key === 'platform_count') {
          column.render = (count: number) => (
            <Tag color={count > 0 ? 'blue' : 'default'}>{count} 个平台</Tag>
          )
        } else if (col.key === 'purchase_price' || col.key === 'sale_price') {
          column.render = (price: number | null) => price != null ? `¥${price.toFixed(2)}` : '-'
        } else if (col.key === 'status') {
                  column.render = (status: string) => {
                    const colorMap: Record<string, string> = { active: 'success', inactive: 'default', archived: 'error' }
                    const labelMap: Record<string, string> = { active: '启用', inactive: '停用', archived: '归档' }
                    return <Tag color={colorMap[status] || 'default'}>{labelMap[status] || status}</Tag>
                  }
                } else if (col.key === 'product_type') {
          column.render = (types: string | string[]) => {
            const typeList = Array.isArray(types) ? types : (types ? types.split(',') : [])
            return typeList.length > 0 ? (
              <Space size={4} style={{ display: 'inline-flex' }}>
                {typeList.map((type, idx) => (
                <Tag key={idx}>{productTypeLabelMap[type] || type}</Tag>
              ))}
              </Space>
            ) : '-'
          }
        } else if (col.key === 'product_attribute') {
          column.render = (attr: string) => attr ? <Tag color={attr === 'custom' ? 'blue' : 'default'}>{productAttributeLabelMap[attr] || attr}</Tag> : '-'
        } else if (col.key === 'local_quantity') {
          column.render = (qty: number, record: Product) => (
            <Tag 
              color={qty > 0 ? 'green' : 'default'} 
              style={{ cursor: 'pointer' }}
              onClick={() => handleStockClick(record)}
            >
              {qty}
            </Tag>
          )
        } else if (col.key === 'local_value') {
          column.render = (value: number | null) => value != null ? `¥${value.toFixed(2)}` : '-'
        } else if (col.key === 'replenishment_quantity') {
          column.render = (qty: number) => qty > 0 ? <Tag color="orange">{qty}</Tag> : <span style={{ color: '#999' }}>0</span>
        } else if (col.key === 'purchased_quantity') {
          column.render = (qty: number) => qty > 0 ? <Tag color="blue">{qty}</Tag> : <span style={{ color: '#999' }}>0</span>
        } else if (col.key === 'local_stock_age') {
          column.render = (days: number | null) => {
            if (days == null) return '-'
            let color = 'default'
            if (days > 180) color = 'red'
            else if (days > 90) color = 'orange'
            else if (days > 30) color = 'blue'
            return <Tag color={color}>{days} 天</Tag>
          }
        } else {
          column.ellipsis = true
        }

        return column
      })

    baseColumns.push({
      title: '操作',
      key: 'actions',
      width: 180,
      fixed: 'right' as const,
      render: (_: any, record: Product) => {
        const dropdownItems: MenuProps['items'] = []
        
        if (hasPermission('product:view')) {
          dropdownItems.push(
            {
              key: 'detail',
              label: '详情',
              icon: <EyeOutlined />,
              onClick: () => {
                openDetailModal(record)
                setDetailModalOpen(true)
              },
            },
            {
              key: 'stock',
              label: '查看库存',
              icon: <InboxOutlined />,
              onClick: () => handleStockClick(record),
            },
          )
        }
        
        if (hasPermission('product:edit')) {
          if (record.product_type?.includes('finished')) {
            dropdownItems.push({
              key: 'binding',
              label: '绑定配件',
              icon: <SettingOutlined />,
              onClick: () => openBindingDrawer(record),
            })
          }

          if (record.product_type?.includes('accessory')) {
            dropdownItems.push({
              key: 'acc_binding',
              label: '绑定成品',
              icon: <SettingOutlined />,
              onClick: () => openAccBindingDrawer(record),
            })
          }
        }
        
        if (hasPermission('product:delete')) {
          if (dropdownItems.length > 0) {
            dropdownItems.push({ type: 'divider' })
          }
          dropdownItems.push({
            key: 'delete',
            label: '删除',
            style: { color: '#ff4d4f' },
            icon: <DeleteOutlined />,
            onClick: (e: any) => {
              e.domEvent.stopPropagation()
              confirmDelete(record)
            },
          })
        }
        
        return (
          <Space>
            <Tooltip title="平台商品">
              <Button size="small" icon={<ShopOutlined />} onClick={() => {
                openDetailModal(record)
                setPpCurrentProductId(record.id)
                setPpCurrentProductName(record.name)
                setDetailActiveTab('platform')
                setDetailEditMode(false)
                setDetailPpPage(1)
                fetchDetailPlatformProducts(record.id)
                setDetailModalOpen(true)
              }}>
                平台({record.platform_count})
              </Button>
            </Tooltip>
            {dropdownItems.length > 0 && (
              <Dropdown menu={{ items: dropdownItems }} trigger={['click']}>
                <Button size="small">
                  操作 <DownOutlined />
                </Button>
              </Dropdown>
            )}
          </Space>
        )
      },
    })

    return baseColumns
  }

  const components = {
    header: {
      cell: ResizableTitle,
    },
  }

  // 主表格高度：以视口为锚点计算（表格顶部 → 窗口底部 - 合计/分页区），
  // 不读取容器自身高度，避免布局链或反馈循环导致测量偏小
  const tableWrapperRef = useRef<HTMLDivElement | null>(null)
  const summaryBarRef = useRef<HTMLDivElement | null>(null)
  const [tableScrollY, setTableScrollY] = useState(400)
  useEffect(() => {
    const update = () => {
      const el = tableWrapperRef.current
      if (!el || !el.isConnected) return
      const header = el.querySelector<HTMLElement>('.ant-table-header')
      const headerH = header ? header.offsetHeight : 55
      const summaryH = summaryBarRef.current?.offsetHeight || 48
      const top = el.getBoundingClientRect().top
      // 56 = 卡片body底部内边距16 + 合计行上边距16 + 页面底部内边距24
      const h = window.innerHeight - top - headerH - 8 - 56 - summaryH
      setTableScrollY(Math.max(120, Math.floor(h)))
    }
    update()
    const ro = new ResizeObserver(update)
    const el = tableWrapperRef.current
    if (el) ro.observe(el)
    window.addEventListener('resize', update)
    return () => {
      ro.disconnect()
      window.removeEventListener('resize', update)
    }
  }, [])

  // 预览弹窗表格高度：仅表格内部滚动，弹窗本体不滚动
  const previewTableWrapperRef = useRef<HTMLDivElement | null>(null)
  const [previewTableScrollY, setPreviewTableScrollY] = useState(300)
  useEffect(() => {
    if (!platformPreviewOpen || !platformPreviewResult) return
    const el = previewTableWrapperRef.current
    if (!el) return
    const update = () => {
      const header = el.querySelector<HTMLElement>('.ant-table-header')
      const pager = el.querySelector<HTMLElement>('.ant-pagination')
      const headerH = header ? header.offsetHeight : 40
      const pagerH = pager ? pager.offsetHeight + 8 : 56
      setPreviewTableScrollY(Math.max(160, el.clientHeight - headerH - pagerH - 8))
    }
    update()
    const ro = new ResizeObserver(update)
    ro.observe(el)
    return () => ro.disconnect()
  }, [platformPreviewOpen, platformPreviewResult])

  // 详情弹窗平台商品表格高度：仅表格内部滚动，详情右侧面板不滚动
  const detailPpTableWrapperRef = useRef<HTMLDivElement | null>(null)
  const [detailPpScrollY, setDetailPpScrollY] = useState(360)
  useEffect(() => {
    if (!detailModalOpen || detailActiveTab !== 'platform') return
    const el = detailPpTableWrapperRef.current
    if (!el) return
    const update = () => {
      const header = el.querySelector<HTMLElement>('.ant-table-header')
      const pager = el.querySelector<HTMLElement>('.ant-pagination')
      const headerH = header ? header.offsetHeight : 40
      const pagerH = pager ? pager.offsetHeight + 16 : 56
      setDetailPpScrollY(Math.max(160, el.clientHeight - headerH - pagerH - 4))
    }
    update()
    const ro = new ResizeObserver(update)
    ro.observe(el)
    return () => ro.disconnect()
  }, [detailModalOpen, detailActiveTab, ppList.length, detailPpPageSize])

  const fullSyncBanner = useMemo(() => {
    const d = fullSyncProgress
    if (!d || !d.available) return null
    if (d.running) return { kind: 'running' as const, d, doneKey: '' }
    if (d.stalled) {
      const stalledKey = `stalled:${d.last_activity_at || ''}`
      if (fullSyncDismissedKey === stalledKey) return null
      return { kind: 'stalled' as const, d, doneKey: stalledKey }
    }
    if (d.all_finished) {
      const doneKey = `done:${d.finished_at || ''}:${d.groups_total || 0}:${d.summary?.rows_updated || 0}`
      if (fullSyncDismissedKey === doneKey) return null
      return { kind: 'finished' as const, d, doneKey }
    }
    return null
  }, [fullSyncProgress, fullSyncDismissedKey])

  return (
    <div style={{ padding: 24, height: '100%', display: 'flex', flexDirection: 'column' }}>
      <style>{`
        .react-resizable { position: relative; background-clip: padding-box; }
        .react-resizable-handle { position: absolute; right: -5px; bottom: 0; width: 10px; height: 100%; cursor: col-resize; z-index: 1; }
        .pp-center-table .ant-table-thead > tr > th,
        .pp-center-table .ant-table-tbody > tr > td { text-align: center !important; }
        .pp-center-table .ant-table-tbody > tr > td .ant-space { justify-content: center; }
      `}</style>
      <Card
        loading={loading}
        title={
          <div style={{ display: 'flex', flexDirection: 'column', gap: 12, width: '100%', padding: '12px 8px' }}>
            <Space wrap style={{ width: '100%' }} size="middle">
              <Input
                placeholder="搜索产品编码、父体编码、父标题、名称、分类、类目、品牌、平台SKU、ASIN..."
                prefix={<SearchOutlined />}
                allowClear
                style={{ width: 450 }}
                value={searchText}
                onChange={(e) => handleSearch(e.target.value)}
              />
              <Select
                placeholder="产品类型"
                allowClear
                mode="multiple"
                style={{ width: 200 }}
                value={productTypeFilter}
                onChange={handleProductTypeFilter}
                options={productTypeOptions}
                showSearch
                filterOption={(input, option) =>
                  (option?.label as string)?.toLowerCase().includes(input.toLowerCase())
                }
              />
              <Select
                placeholder="产品属性"
                allowClear
                style={{ width: 120 }}
                value={productAttributeFilter}
                onChange={handleProductAttributeFilter}
                options={productAttributeOptions}
                showSearch
                filterOption={(input, option) =>
                  (option?.label as string)?.toLowerCase().includes(input.toLowerCase())
                }
              />
            </Space>
            <div style={{ display: 'flex', alignItems: 'center', width: '100%', flexWrap: 'wrap', gap: 8 }}>
              <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
                <Button type="primary" icon={<PlusOutlined />} onClick={handleCreate}>新增商品</Button>
                <Dropdown
                  menu={{
                    items: [
                      hasPermission('product:delete') ? {
                        key: 'delete',
                        label: '批量删除',
                        onClick: () => {
                          if (selectedRowKeys.length === 0) {
                            message.warning('请先选择要操作的商品')
                            return
                          }
                          setBatchDeleteOpen(true)
                        },
                      } : null,
                      hasPermission('product:edit') ? {
                        key: 'bind',
                        label: '批量绑定配件',
                        onClick: () => {
                          if (selectedRowKeys.length === 0) {
                            message.warning('请先选择要操作的商品')
                            return
                          }
                          setSelectedAccessoryIds([])
                          setBatchBindOpen(true)
                        },
                      } : null,
                      hasPermission('product:edit') ? {
                        key: 'mergeVariant',
                        label: '合并做变体',
                        onClick: handleOpenMergeVariant,
                      } : null,
                      hasPermission('product:edit') ? {
                        key: 'syncImages',
                        label: '批量同步领星图片',
                        onClick: handleBatchSyncImages,
                      } : null,
                      hasPermission('shipment:create') ? {
                        key: 'shipment',
                        label: '批量生成发货单',
                        onClick: () => {
                          if (selectedRowKeys.length === 0) {
                            message.warning('请先选择要操作的商品')
                            return
                          }
                          handleBatchCreateShipment()
                        },
                      } : null,
                    ].filter(Boolean) as any,
                  }}
                >
                  <Button>批量 <DownOutlined /></Button>
                </Dropdown>
                <Button icon={<DownloadOutlined />} onClick={downloadTemplate}>模板</Button>
                <Button icon={<UploadOutlined />} onClick={handleImportClick} loading={uploading}>导入</Button>
                <Button icon={<ExportOutlined />} onClick={handleExport}>导出</Button>
                <Button onClick={openDataFix}>数据补齐</Button>
                {(hasPermission('product:create') || hasPermission('platform:create')) && (
                  <>
                    <Button
                      icon={<SyncOutlined spin={platformSyncRunning} />}
                      loading={platformSyncRunning}
                      disabled={platformSyncRunning || platformPreviewOpen || lingxingInfoRunning || lingxingInfoPreviewOpen}
                      onClick={handlePlatformSyncClick}
                      title={platformSyncRunning
                        ? `${platformSyncMode === 'preview' ? '预览' : '同步'}中：${platformSyncStage || '处理中'}`
                        : '按库存机器人「产品库未收录」清单：先预览，再勾选新增产品/同步平台信息执行'}
                    >
                      {platformSyncRunning
                        ? (platformSyncMode === 'preview' ? '预览中…' : '同步中…')
                        : '同步产品/信息'}
                    </Button>
                    <Button type="link" onClick={openPlatformHistory} style={{ padding: '0 4px' }}>
                      同步记录
                    </Button>
                  </>
                )}
                {(hasPermission('product:edit') || hasPermission('platform:edit')) && (
                  <Button
                    icon={<SyncOutlined spin={lingxingInfoRunning} />}
                    loading={lingxingInfoRunning}
                    disabled={lingxingInfoRunning || lingxingInfoPreviewOpen || platformSyncRunning || platformPreviewOpen}
                    onClick={handleLingxingInfoClick}
                    title={lingxingInfoRunning
                      ? `${lingxingInfoMode === 'preview' ? '预览' : '同步'}中：${lingxingInfoStage || '处理中'}`
                      : '对已勾选产品的 Amazon 平台商品：先预览与领星的字段差异，再勾选执行（补全空字段/覆盖不一致字段，不新增行）'}
                  >
                    {lingxingInfoRunning
                      ? (lingxingInfoMode === 'preview' ? '预览中…' : '同步中…')
                      : '同步领星信息'}
                  </Button>
                )}
              </div>
              <div style={{ flex: 1, display: 'flex', justifyContent: 'flex-end', gap: 12 }}>
                <Button onClick={() => setImportRecordModalOpen(true)}>导入记录</Button>
                <Popover
                  open={filterPanelOpen}
                  onOpenChange={(open) => setFilterPanelOpen(open)}
                  trigger="click"
                  placement="bottomRight"
                  content={
                    <div style={{ width: 600 }}>
                      {/* 顶部：符合以下 + 所有/任一 */}
                      <div style={{ display: 'flex', alignItems: 'center', gap: 8, marginBottom: 12 }}>
                        <span>符合以下</span>
                        <Select
                          value={filterMatchMode}
                          onChange={(v) => setFilterMatchMode(v)}
                          options={[
                            { label: '所有', value: 'all' },
                            { label: '任一', value: 'any' },
                          ]}
                          style={{ width: 70 }}
                        />
                        <span>条件</span>
                      </div>

                      {/* 条件列表 */}
                      <div style={{ display: 'flex', flexDirection: 'column', gap: 8, maxHeight: 300, overflowY: 'auto' }}>
                        {filterConditions.map((condition) => (
                          <div key={condition.id} style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
                            <Select
                              value={condition.field}
                              onChange={(v) => {
                                updateFilterCondition(condition.id, 'field', v)
                                // 切换到有固定候选值的字段时，重置操作符为"等于"并清空已填的值；视频字段默认选"有视频"
                                if (fieldValueOptions[v as string]) {
                                  updateFilterCondition(condition.id, 'operator', 'eq')
                                  updateFilterCondition(condition.id, 'value', v === 'video_binding' ? 'has_video' : '')
                                }
                              }}
                              options={filterFieldOptions}
                              style={{ width: 150 }}
                              size="middle"
                            />
                            {condition.field === 'store_group_stock' ? (
                              <>
                                <Select
                                  value={condition.extra_value || ''}
                                  onChange={(v) => updateFilterCondition(condition.id, 'extra_value', v || '')}
                                  placeholder="选择分组"
                                  style={{ width: 140 }}
                                  size="middle"
                                  allowClear
                                  options={groups.map(g => ({ label: g.name, value: String(g.id) }))}
                                />
                                <Select
                                  value={condition.operator}
                                  onChange={(v) => updateFilterCondition(condition.id, 'operator', v)}
                                  options={filterOperatorOptions}
                                  style={{ width: 100 }}
                                  size="middle"
                                />
                                <InputNumber
                                  value={condition.value ? parseFloat(condition.value) : undefined}
                                  onChange={(v) => updateFilterCondition(condition.id, 'value', String(v || 0))}
                                  placeholder="库存数量"
                                  style={{ flex: 1 }}
                                  size="middle"
                                  min={0}
                                />
                              </>
                            ) : fieldValueOptions[condition.field] ? (
                              <>
                                <Select
                                  value={condition.operator}
                                  onChange={(v) => updateFilterCondition(condition.id, 'operator', v)}
                                  options={filterOperatorOptions.filter(o => o.value === 'eq' || o.value === 'neq')}
                                  style={{ width: 100 }}
                                  size="middle"
                                />
                                <Select
                                  value={condition.value || undefined}
                                  onChange={(v) => updateFilterCondition(condition.id, 'value', v || '')}
                                  options={fieldValueOptions[condition.field]}
                                  placeholder="选择值"
                                  style={{ flex: 1 }}
                                  size="middle"
                                  allowClear
                                />
                              </>
                            ) : (
                              <>
                                <Select
                                  value={condition.operator}
                                  onChange={(v) => updateFilterCondition(condition.id, 'operator', v)}
                                  options={filterOperatorOptions}
                                  style={{ width: 100 }}
                                  size="middle"
                                />
                                <Input
                                  value={condition.value}
                                  onChange={(e) => updateFilterCondition(condition.id, 'value', e.target.value)}
                                  placeholder="输入值"
                                  style={{ flex: 1 }}
                                  size="middle"
                                  allowClear
                                />
                              </>
                            )}
                            <Button
                              type="text"
                              danger
                              icon={<DeleteOutlined />}
                              onClick={() => removeFilterCondition(condition.id)}
                              size="small"
                            />
                          </div>
                        ))}
                      </div>

                      {/* 底部按钮 */}
                      <div style={{ display: 'flex', justifyContent: 'flex-start', alignItems: 'center', marginTop: 8 }}>
                        <Button
                          type="link"
                          icon={<PlusOutlined />}
                          onClick={addFilterCondition}
                          style={{ padding: 0 }}
                        >
                          添加条件
                        </Button>
                        <Button
                          type="link"
                          danger
                          icon={<DeleteOutlined />}
                          onClick={() => setFilterConditions([])}
                          disabled={filterConditions.length === 0}
                          style={{ marginLeft: 'auto', padding: 0 }}
                        >
                          清空筛选
                        </Button>
                      </div>
                    </div>
                  }
                >
                  <Button
                    icon={<FilterOutlined style={{ marginRight: 4 }} />}
                    style={filterConditions.length > 0 ? { color: '#1890ff', borderColor: '#1890ff' } : undefined}
                  >
                    筛选{filterConditions.length > 0 ? `(${filterConditions.length})` : ''}
                  </Button>
                </Popover>
                <Button type="text" icon={<SettingOutlined />} onClick={() => {
                  setColumnSettingTarget('main')
                  setColumnSettingOpen(true)
                }} title="列设置" />
              </div>
            </div>
          </div>
        }
        style={{ flex: 1, display: 'flex', flexDirection: 'column', minHeight: 0 }}
        styles={{ body: { padding: 16, flex: 1, display: 'flex', flexDirection: 'column', minHeight: 0, overflow: 'hidden' } }}
      >
        {fullSyncBanner && (() => {
          const d = fullSyncBanner.d
          const isRunning = fullSyncBanner.kind === 'running'
          const hasErr = (d.groups_with_errors || 0) > 0 || fullSyncBanner.kind === 'stalled'
          const bg = isRunning ? '#e6f4ff' : hasErr ? '#fffbe6' : '#f6ffed'
          const border = isRunning ? '#91caff' : hasErr ? '#ffe58f' : '#b7eb8f'
          const cur = d.current || {}
          return (
            <div style={{
              marginBottom: 12, padding: '8px 12px', borderRadius: 8, flexShrink: 0,
              border: `1px solid ${border}`, background: bg, fontSize: 13,
            }}>
              <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
                {isRunning
                  ? <SyncOutlined spin style={{ color: '#1677ff' }} />
                  : hasErr
                    ? <ExclamationCircleOutlined style={{ color: '#faad14' }} />
                    : <CheckCircleOutlined style={{ color: '#52c41a' }} />}
                <span style={{ fontWeight: 600 }}>
                  {isRunning
                    ? '全量同步领星信息进行中'
                    : fullSyncBanner.kind === 'stalled'
                      ? '全量同步已中断（进度已保存，可续跑）'
                      : hasErr ? '全量同步领星信息已完成（有异常）' : '全量同步领星信息已完成'}
                </span>
                {isRunning && (
                  <Progress
                    percent={Math.floor(Number(d.progress_percent) || 0)}
                    size="small"
                    status="active"
                    style={{ width: 160, margin: 0 }}
                  />
                )}
                <span style={{ color: '#595959' }}>
                  {isRunning || fullSyncBanner.kind === 'stalled'
                    ? `已完成 ${d.groups_done || 0}/${d.groups_total || 0} 个店铺分组 · 已处理约 ${Number(d.rows_processed || 0).toLocaleString()}/${Number(d.rows_total || 0).toLocaleString()} 行（${Number(d.progress_percent || 0)}%）`
                      + (isRunning && d.elapsed_seconds ? ` · 已用时 ${formatFullSyncDuration(d.elapsed_seconds)}` : '')
                      + (isRunning && d.eta_seconds ? ` · 预计剩余约 ${formatFullSyncDuration(d.eta_seconds)}` : '')
                    : `更新 ${Number(d.summary?.rows_updated || 0).toLocaleString()} 行 · 补全 ${Number(d.summary?.fields_filled || 0).toLocaleString()} 字段 · 覆盖 ${Number(d.summary?.fields_overwritten || 0).toLocaleString()} 字段`
                      + ` · 无数据 ${Number(d.summary?.rows_no_data || 0).toLocaleString()} 行 · 未匹配店铺 ${Number(d.summary?.rows_unmatched_store || 0).toLocaleString()} 行`
                      + ` · 异常分组 ${d.groups_with_errors || 0} 个`
                      + (d.finished_at ? ` · 完成时间 ${d.finished_at}` : '')}
                </span>
                <Button type="link" size="small" style={{ padding: 0 }} onClick={openPlatformHistory}>同步记录</Button>
                {!isRunning && (
                  <Button
                    type="text"
                    size="small"
                    icon={<CloseOutlined />}
                    style={{ marginLeft: 'auto' }}
                    onClick={() => {
                      setFullSyncDismissedKey(fullSyncBanner.doneKey)
                      try { window.localStorage.setItem(FULL_SYNC_DISMISS_KEY, fullSyncBanner.doneKey) } catch { /* ignore */ }
                    }}
                  />
                )}
              </div>
              {isRunning && cur.key && (
                <div style={{ marginTop: 4, color: '#595959' }}>
                  当前：{cur.key}（{Number(cur.rows || 0).toLocaleString()} 行）
                  {cur.stage ? ` · ${cur.stage}` : ''}
                  {cur.stage_total ? `（${Number(cur.progress || 0)}%）` : ''}
                </div>
              )}
              {fullSyncBanner.kind === 'stalled' && (
                <div style={{ marginTop: 4, color: '#ad6800' }}>
                  最后活动时间 {d.last_activity_at || '-'}；可在 backend 目录重新执行 <code>python scripts/run_full_lingxing_sync.py --execute</code> 续跑剩余分组
                </div>
              )}
              {fullSyncBanner.kind === 'finished' && hasErr && (
                <div style={{ marginTop: 4, color: '#ad6800' }}>
                  异常分组：{(d.error_groups || []).map((x: any) => x.key).slice(0, 8).join('、')}
                  {(d.error_groups || []).length > 8 ? ' 等' : ''}；可用 <code>python scripts/run_full_lingxing_sync.py --execute --retry-errors</code> 重跑异常分组
                </div>
              )}
            </div>
          )
        })()}
        <div ref={tableWrapperRef} style={{ flex: 1, minHeight: 0, overflow: 'hidden' }}>
          <Table
            dataSource={products}
            columns={getColumns()}
            rowKey="id"
            components={components}
            rowSelection={{
              selectedRowKeys,
              onChange: (keys) => setSelectedRowKeys(keys),
            }}
            scroll={{ x: 2000, y: tableScrollY }}
            pagination={false}
            tableLayout="fixed"
            sticky={{ offsetHeader: 0 }}
          />
        </div>
      </Card>

      <div ref={summaryBarRef} style={{ marginTop: 16, display: 'flex', justifyContent: 'space-between', alignItems: 'center', paddingRight: 8 }}>
        <span style={{ fontSize: 13, color: '#666' }}>
          货值合计：
          <span style={{ color: '#1677ff', fontWeight: 600 }}>
            当前页面：¥{products.reduce((sum, p) => sum + (p.local_value || 0), 0).toLocaleString('zh-CN', { minimumFractionDigits: 2, maximumFractionDigits: 2 })}
          </span>
          <span style={{ margin: '0 8px' }}>|</span>
          <span style={{ color: '#52c41a', fontWeight: 600 }}>
            所有页面：¥{totalValue.toLocaleString('zh-CN', { minimumFractionDigits: 2, maximumFractionDigits: 2 })}
          </span>
        </span>
        <Pagination
          current={pagination.current}
          pageSize={pagination.pageSize}
          total={pagination.total}
          showSizeChanger
          showQuickJumper
          showTotal={(total) => `共 ${total} 条`}
          onChange={(page, pageSize) =>
            setPagination((prev) => ({ ...prev, current: page, pageSize: pageSize || 20 }))
          }
        />
      </div>

      <input
        ref={fileInputRef}
        type="file"
        accept=".xlsx,.xls"
        style={{ display: 'none' }}
        onChange={handleFileChange}
      />

      <Modal
        title={`确认删除 ${selectedRowKeys.length} 个商品`}
        open={batchDeleteOpen}
        onOk={handleBatchDelete}
        onCancel={() => setBatchDeleteOpen(false)}
        okText="删除"
        okButtonProps={{ danger: true }}
        cancelText="取消"
      >
        <p>确定要删除选中的 {selectedRowKeys.length} 个商品吗？</p>
        <p style={{ color: '#ff4d4f' }}>该操作不可撤销，相关的绑定关系也将被移除。</p>
      </Modal>

      <Modal
        title={`批量绑定配件 (已选 ${selectedRowKeys.length} 个成品)`}
        open={batchBindOpen}
        onOk={handleBatchBind}
        onCancel={() => {
          setBatchBindOpen(false)
          setSelectedAccessoryIds([])
        }}
        confirmLoading={batchBindLoading}
        okText="绑定"
        cancelText="取消"
        width={res.isMobile ? '95vw' : 600}
      >
        <div style={{ marginBottom: 16 }}>
          <p>选择要绑定的配件，将把它们添加到选中的 {selectedRowKeys.length} 个成品：</p>
        </div>
        <Form layout="vertical">
          <Form.Item label="选择配件" required>
            <Select
              mode="multiple"
              placeholder="请选择配件"
              showSearch
              filterOption={(input, option) =>
                (option?.label as string)?.toLowerCase().includes(input.toLowerCase())
              }
              style={{ width: '100%' }}
              value={selectedAccessoryIds.length > 0 ? selectedAccessoryIds : undefined}
              onChange={(value) => setSelectedAccessoryIds(value)}
              options={products
                .filter((p) => {
                  const types = p.product_type
                  if (!types) return false
                  if (Array.isArray(types)) {
                    return types.some((t) => t && t.toLowerCase().includes('accessory'))
                  }
                  return typeof types === 'string' && types.toLowerCase().includes('accessory')
                })
                .map((p) => ({
                  value: p.id,
                  label: `${p.name || ''} (${p.product_code || p.id})`,
                }))}
            />
          </Form.Item>
          {(() => {
            const accessoryCount = products.filter((p) => {
              const types = p.product_type
              if (!types) return false
              if (Array.isArray(types)) {
                return types.some((t) => t && t.toLowerCase().includes('accessory'))
              }
              return typeof types === 'string' && types.toLowerCase().includes('accessory')
            }).length
            return accessoryCount === 0 ? (
              <div style={{ color: '#faad14', fontSize: 12, padding: 8, background: '#fffbe6', borderRadius: 4 }}>
                当前列表中没有配件。请先创建类型为"配件"的商品。
              </div>
            ) : null
          })()}
        </Form>
      </Modal>

      <Modal
        title="导入记录"
        open={importRecordModalOpen}
        onCancel={() => {
          if (importRecordDetail?.status === 'success' || importRecordDetail?.status === 'partial_success') {
            fetchData()
          }
          setImportRecordModalOpen(false)
          setImportRecordDetail(null)
        }}
        footer={[
          <Button key="close" onClick={() => {
            if (importRecordDetail?.status === 'success' || importRecordDetail?.status === 'partial_success') {
              fetchData()
            }
            setImportRecordModalOpen(false)
            setImportRecordDetail(null)
          }}>
            关闭
          </Button>
        ]}
        width={res.isMobile ? '95vw' : 1200}
        style={{ top: 20 }}
        styles={{
          body: {
            padding: 16,
          },
        }}
      >
        {!importRecordDetail ? (
          <>
            <div style={{ marginBottom: 16, display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
              <Select
                placeholder="处理状态"
                allowClear
                style={{ width: 120 }}
                value={importRecordStatus}
                onChange={(v) => setImportRecordStatus(v)}
                options={[
                  { value: 'success', label: '成功' },
                  { value: 'partial_success', label: '部分成功' },
                  { value: 'failed', label: '失败' },
                ]}
              />
              <Input
                placeholder="创建人"
                allowClear
                style={{ width: 120 }}
                value={importRecordCreator}
                onChange={(e) => setImportRecordCreator(e.target.value)}
              />
              <DatePicker.RangePicker
                style={{ width: 260 }}
                format="YYYY-MM-DD"
                value={importRecordDateRange as any}
                onChange={(range) => setImportRecordDateRange(range as any)}
              />
              <Button type="primary" onClick={fetchImportRecords}>查询</Button>
              <Button onClick={() => {
                setImportRecordStatus(undefined)
                setImportRecordCreator(undefined)
                setImportRecordDateRange(null)
                setImportRecordPage(1)
                setTimeout(() => fetchImportRecords(), 50)
              }}>重置</Button>
            </div>
            <Table
              dataSource={importRecords}
              rowKey="id"
              loading={importRecordLoading}
              size="small"
              scroll={{ y: 360 }}
              columns={[
                { title: '上传文件', dataIndex: 'file_name', width: 220, ellipsis: true },
                {
                  title: '预览状态',
                  dataIndex: 'preview_status',
                  width: 90,
                  render: (status: string) => {
                    const statusMap: Record<string, { text: string; color: string }> = {
                      'previewing': { text: '解析中', color: 'blue' },
                      'success': { text: '已就绪', color: 'green' },
                      'failed': { text: '解析失败', color: 'red' },
                    }
                    const info = statusMap[status] || { text: status || '-', color: 'default' }
                    return <Tag color={info.color}>{info.text}</Tag>
                  }
                },
                {
                  title: '处理状态',
                  dataIndex: 'status',
                  width: 90,
                  render: (status: string) => {
                    const statusMap: Record<string, { text: string; color: string }> = {
                      'pending': { text: '待处理', color: 'default' },
                      'processing': { text: '处理中', color: 'blue' },
                      'success': { text: '成功', color: 'green' },
                      'partial_success': { text: '部分成功', color: 'orange' },
                      'failed': { text: '失败', color: 'red' },
                    }
                    const info = statusMap[status] || { text: status, color: 'default' }
                    return <Tag color={info.color}>{info.text}</Tag>
                  }
                },
                {
                  title: '产品',
                  width: 90,
                  dataIndex: 'product_total',
                  render: (_: number, record: any) => (
                    <span>
                      <span style={{ color: '#52c41a' }}>{record.product_success ?? '-'}</span>
                      <span style={{ color: '#999', margin: '0 2px' }}>/</span>
                      <span>{record.product_total ?? '-'}</span>
                    </span>
                  )
                },
                {
                  title: '平台商品',
                  width: 100,
                  dataIndex: 'platform_total',
                  render: (_: number, record: any) => (
                    <span>
                      <span style={{ color: '#52c41a' }}>{record.platform_success ?? '-'}</span>
                      <span style={{ color: '#999', margin: '0 2px' }}>/</span>
                      <span>{record.platform_total ?? '-'}</span>
                    </span>
                  )
                },
                { title: '创建人', dataIndex: 'created_by', width: 80 },
                { title: '创建时间', dataIndex: 'created_at', width: 150 },
                {
                  title: '操作',
                  width: 150,
                  render: (_: any, record: any) => (
                    <Space size="small">
                      {record.preview_status === 'success' && record.status !== 'success' && record.status !== 'partial_success' && (
                        <Button
                          type="link"
                          size="small"
                          onClick={() => openImportPreviewFromRecord(record.id)}
                        >
                          查看预览
                        </Button>
                      )}
                      <Button type="link" size="small" onClick={() => openImportRecordDetail(record.id)}>
                        详情
                      </Button>
                    </Space>
                  )
                },
              ]}
              pagination={{
                current: importRecordPage,
                pageSize: importRecordPageSize,
                total: importRecordTotal,
                showSizeChanger: true,
                showQuickJumper: true,
                showTotal: (total) => `共 ${total} 条`,
                onChange: (page, pageSize) => {
                  setImportRecordPage(page)
                  setImportRecordPageSize(pageSize)
                },
              }}
            />
          </>
        ) : (
          <>
            <Button style={{ marginBottom: 16 }} onClick={() => setImportRecordDetail(null)}>
              ← 返回列表
            </Button>
            <Descriptions bordered column={2} size="small">
              <Descriptions.Item label="上传文件">{importRecordDetail.file_name}</Descriptions.Item>
              <Descriptions.Item label="预览状态">
                <Tag color={
                  importRecordDetail.preview_status === 'success' ? 'green' :
                  importRecordDetail.preview_status === 'previewing' ? 'blue' :
                  importRecordDetail.preview_status === 'failed' ? 'red' : 'default'
                }>
                  {importRecordDetail.preview_status === 'success' ? '已就绪' :
                   importRecordDetail.preview_status === 'previewing' ? '解析中' :
                   importRecordDetail.preview_status === 'failed' ? '解析失败' : '-'}
                </Tag>
              </Descriptions.Item>
              <Descriptions.Item label="处理状态">
                <Tag color={importRecordDetail.status === 'success' ? 'green' : importRecordDetail.status === 'partial_success' ? 'orange' : importRecordDetail.status === 'failed' ? 'red' : importRecordDetail.status === 'processing' ? 'blue' : 'default'}>
                  {importRecordDetail.status === 'success' ? '成功' :
                   importRecordDetail.status === 'partial_success' ? '部分成功' :
                   importRecordDetail.status === 'failed' ? '失败' :
                   importRecordDetail.status === 'processing' ? '处理中...' :
                   importRecordDetail.status === 'pending' ? '待处理' : importRecordDetail.status}
                </Tag>
              </Descriptions.Item>

              {/* 总体进度条 */}
              {importRecordDetail.status === 'processing' && (
                <Descriptions.Item label="导入进度" span={2}>
                  <div style={{ marginBottom: 8 }}>
                    <Progress
                      percent={(() => {
                        const total = (importRecordDetail.product_total ?? 0) + (importRecordDetail.platform_total ?? 0)
                        const success = (importRecordDetail.product_success ?? 0) + (importRecordDetail.platform_success ?? 0)
                        if (total === 0) return 0
                        return Math.round((success / total) * 100)
                      })()}
                      status="active"
                      strokeColor={{ from: '#108ee9', to: '#87d068' }}
                      style={{ marginTop: 4 }}
                    />
                  </div>
                  <div style={{ fontSize: 12, color: '#666' }}>
                    已完成 {(importRecordDetail.product_success ?? 0) + (importRecordDetail.platform_success ?? 0)} / {(importRecordDetail.product_total ?? 0) + (importRecordDetail.platform_total ?? 0)} 条
                  </div>
                </Descriptions.Item>
              )}

              {/* 产品统计 */}
              <Descriptions.Item label={<span><strong>产品</strong>（共{importRecordDetail.product_total ?? 0}条）</span>}>
                {importRecordDetail.status === 'processing' || importRecordDetail.status === 'pending' ? (
                  <span style={{ color: '#1890ff' }}><LoadingOutlined style={{ marginRight: 6 }} />导入中...</span>
                ) : (
                  <>
                    <span style={{ color: '#52c41a', fontWeight: 600 }}>成功 {importRecordDetail.product_success ?? 0}</span>
                    {importRecordDetail.product_total != null && importRecordDetail.product_success != null && importRecordDetail.product_success < importRecordDetail.product_total && (
                      <span style={{ color: '#ff4d4f', marginLeft: 12 }}>失败 {importRecordDetail.product_total - importRecordDetail.product_success}</span>
                    )}
                  </>
                )}
              </Descriptions.Item>

              {/* 平台商品统计 */}
              <Descriptions.Item label={<span><strong>平台商品</strong>（共{importRecordDetail.platform_total ?? 0}条）</span>}>
                {importRecordDetail.status === 'processing' || importRecordDetail.status === 'pending' ? (
                  <span style={{ color: '#1890ff' }}><LoadingOutlined style={{ marginRight: 6 }} />导入中...</span>
                ) : (
                  <>
                    <span style={{ color: '#52c41a', fontWeight: 600 }}>成功 {importRecordDetail.platform_success ?? 0}</span>
                    {importRecordDetail.platform_total != null && importRecordDetail.platform_success != null && importRecordDetail.platform_success < importRecordDetail.platform_total && (
                      <span style={{ color: '#ff4d4f', marginLeft: 12 }}>失败 {importRecordDetail.platform_total - importRecordDetail.platform_success}</span>
                    )}
                  </>
                )}
              </Descriptions.Item>

              <Descriptions.Item label="创建人">{importRecordDetail.created_by}</Descriptions.Item>
              <Descriptions.Item label="创建时间">
                {importRecordDetail.created_at}
              </Descriptions.Item>
            </Descriptions>
            {importRecordDetail.preview_status === 'success' &&
             importRecordDetail.status !== 'success' &&
             importRecordDetail.status !== 'partial_success' && (
              <div style={{ marginTop: 16 }}>
                <Button type="primary" onClick={() => openImportPreviewFromRecord(importRecordDetail.id, true)}>
                  查看预览并确认导入
                </Button>
              </div>
            )}

            {/* 产品错误（优先用新格式 product_errors，兼容旧格式 error_details 数组） */}
            {(() => {
              const pErrs = (importRecordDetail.product_errors && importRecordDetail.product_errors.length > 0)
                ? importRecordDetail.product_errors
                : (Array.isArray(importRecordDetail.error_details) ? importRecordDetail.error_details : [])
              if (pErrs.length === 0) return null
              return (
                <div style={{ marginTop: 16 }}>
                  <div style={{ marginBottom: 8, fontWeight: 500, color: '#ff4d4f' }}>
                    产品错误（{pErrs.length}条）：
                  </div>
                  <div style={{
                    maxHeight: 200, overflowY: 'auto',
                    background: '#fff1f0', padding: 12,
                    border: '1px solid #ffccc7', borderRadius: 4
                  }}>
                    {pErrs.map((err: string, idx: number) => (
                      <div key={idx} style={{ marginBottom: 4, color: '#cf1322', fontSize: 13 }}>
                        {idx + 1}. {err}
                      </div>
                    ))}
                  </div>
                </div>
              )
            })()}

            {/* 平台商品/绑定错误 */}
            {(importRecordDetail.platform_errors && importRecordDetail.platform_errors.length > 0) && (
              <div style={{ marginTop: 16 }}>
                <div style={{ marginBottom: 8, fontWeight: 500, color: '#fa8c16' }}>
                  平台商品/绑定错误（{importRecordDetail.platform_errors.length}条）：
                </div>
                <div style={{
                  maxHeight: 200, overflowY: 'auto',
                  background: '#fff7e6', padding: 12,
                  border: '1px solid #ffd591', borderRadius: 4
                }}>
                  {importRecordDetail.platform_errors.map((err: string, idx: number) => (
                    <div key={idx} style={{ marginBottom: 4, color: '#ad6800', fontSize: 13 }}>
                      {idx + 1}. {err}
                    </div>
                  ))}
                </div>
              </div>
            )}
          </>
        )}
      </Modal>

      <Modal
        title={editingProduct ? '编辑商品' : '新增商品'}
        open={modalOpen}
        destroyOnClose
        onOk={handleSubmit}
        onCancel={() => setModalOpen(false)}
        width={res.isMobile ? '95vw' : 720}
        style={{ top: 20 }}
        styles={{ body: { 
          maxHeight: 'calc(100vh - 180px)', 
          overflow: 'auto', 
          paddingRight: 8 
        } }}
      >
        <Form form={form} layout="vertical">
          <Form.Item name="product_code" label="商品编码" rules={[{ required: true, message: '请输入商品编码' }]}>
            <Input placeholder="选择商品类型后自动带出最新编码" />
          </Form.Item>
          <Form.Item name="name" label="商品名称" rules={[{ required: true, message: '请输入商品名称' }]}>
            <Input placeholder="请输入商品名称" />
          </Form.Item>
          <Form.Item name="name_en" label="英文名称">
            <Input placeholder="请输入英文名称" />
          </Form.Item>
          <Form.Item name="product_type" label="商品类型" rules={[{ required: true, message: '请选择商品类型' }]}>
            <Select
              placeholder="请选择商品类型"
              options={productTypeOptions}
              allowClear
              mode="multiple"
              onChange={handleProductTypeChangeForCode}
            />
          </Form.Item>
          {(watchProductType || []).includes('finished') && (
            <Form.Item name="no_accessory" label="有无配件" initialValue={false} tooltip={'选择"无"的成品，即使未绑定配件也不会出现在数据补齐弹窗中'}>
              <Select
                options={[
                  { label: '有', value: false },
                  { label: '无', value: true },
                ]}
              />
            </Form.Item>
          )}
          <Form.Item name="product_attribute" label="产品属性" initialValue="general">
            <Select placeholder="请选择产品属性" options={productAttributeOptions} />
          </Form.Item>
          <Form.Item name="category" label="分类">
            <Input placeholder="请输入分类" />
          </Form.Item>
          <Form.Item name="product_category" label="类目">
            <Input placeholder="请输入类目" />
          </Form.Item>
          <Form.Item name="parent_code" label="父体编码">
            <Input
              placeholder="请输入父体编码"
              addonAfter={
                <Button type="link" size="small" style={{ padding: 0, height: 'auto' }} onClick={handleFillLatestParentCode}>
                  填入最新
                </Button>
              }
            />
          </Form.Item>
          <Form.Item name="parent_title" label="父标题">
            <Input placeholder="请输入父标题" maxLength={500} allowClear />
          </Form.Item>
          <Form.Item name="color" label="颜色" tooltip="产品基本信息颜色；开发机器人新品填写的颜色会自动同步到这里">
            <AutoComplete
              options={PRODUCT_COLOR_OPTIONS}
              placeholder="请选择或输入颜色"
              allowClear
              filterOption={(inputValue, option) =>
                String(option?.value ?? '').toLowerCase().includes(inputValue.toLowerCase())
              }
            />
          </Form.Item>
          <Form.Item name="brand" label="品牌">
            <Input placeholder="请输入品牌" />
          </Form.Item>
          <Form.Item name="supplier" label="供应商">
            <AutoComplete
              options={supplierOptions}
              placeholder="请输入或选择供应商"
              allowClear
              filterOption={(inputValue, option) =>
                (option?.value ?? '').toLowerCase().includes(inputValue.toLowerCase())
              }
            />
          </Form.Item>
          <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 16 }}>
            <Form.Item name="purchase_price" label="采购价">
              <InputNumber style={{ width: '100%' }} placeholder="采购价" min={0} precision={2} prefix="¥" />
            </Form.Item>
            <Form.Item name="sale_price" label="建议售价">
              <InputNumber style={{ width: '100%' }} placeholder="建议售价" min={0} precision={2} prefix="¥" />
            </Form.Item>
          </div>
          <Form.Item name="images" label="产品图片">
            <ImagesUpload placeholder="上传产品图片" maxCount={0} canDelete={hasPermission('media:delete')} customName={form.getFieldValue('product_code') || undefined} />
          </Form.Item>
          <Form.Item name="videos" label="产品视频">
            <VideosUpload placeholder="上传产品视频" canDelete={hasPermission('media:delete')} />
          </Form.Item>
          <Divider orientation="left" plain>尺寸/重量</Divider>
          <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr 1fr 1fr', gap: 12 }}>
            <Form.Item name="weight" label="重量(g)">
              <InputNumber style={{ width: '100%' }} min={0} precision={2} />
            </Form.Item>
            <Form.Item name="length" label="长(cm)">
              <InputNumber style={{ width: '100%' }} min={0} precision={1} />
            </Form.Item>
            <Form.Item name="width" label="宽(cm)">
              <InputNumber style={{ width: '100%' }} min={0} precision={1} />
            </Form.Item>
            <Form.Item name="height" label="高(cm)">
              <InputNumber style={{ width: '100%' }} min={0} precision={1} />
            </Form.Item>
          </div>
          <Form.Item name="status" label="状态" initialValue="active">
            <Select placeholder="请选择状态" options={statusOptions} />
          </Form.Item>
        </Form>
      </Modal>

      <Drawer
        title={`平台商品 - ${ppCurrentProductName}`}
        open={ppDrawerOpen}
        onClose={() => setPpDrawerOpen(false)}
        width={1000}
        extra={
          hasPermission('platform:create') && (
            <Button type="primary" icon={<PlusOutlined />} onClick={handlePpCreate}>
              新增平台商品
            </Button>
          )
        }
        styles={{ body: { padding: 0, display: 'flex', flexDirection: 'column' } }}
      >
        <div style={{ flex: 1, padding: 16, display: 'flex', flexDirection: 'column' }}>
          <Table
            className="pp-center-table"
            dataSource={ppList}
            rowKey="id"
            loading={ppLoading}
            size="small"
            pagination={false}
            components={components}
            tableLayout="fixed"
            scroll={{ x: 'max-content', y: 'calc(100vh - 300px)' }}
            columns={ppColumnStates
              .filter(col => col.visible)
              .map((col, index) => {
                const column: any = {
                  title: col.title,
                  dataIndex: col.key,
                  key: col.key,
                  width: col.width,
                  onHeaderCell: (column: any) => ({
                    width: column.width,
                    onResize: handlePpResize(ppColumnStates.findIndex(c => c.key === col.key)),
                  }),
                }
                
                if (col.key === 'image_url') {
                  column.render = (_: any, record: PlatformProduct) => {
                    const url = record.images?.[0] || record.image_url
                    return url ? (
                      <Image
                        src={url}
                        width={40}
                        height={40}
                        style={{ objectFit: 'cover', borderRadius: 4 }}
                        preview={{ mask: false }}
                        loading="lazy"
                        placeholder={
                          <div style={{ width: 40, height: 40, background: '#f0f0f0', borderRadius: 4, display: 'flex', alignItems: 'center', justifyContent: 'center' }}>
                            <AppstoreOutlined style={{ color: '#ccc' }} />
                          </div>
                        }
                      />
                    ) : (
                      <div style={{ width: 40, height: 40, background: '#f0f0f0', borderRadius: 4, display: 'flex', alignItems: 'center', justifyContent: 'center' }}>
                        <AppstoreOutlined style={{ color: '#ccc' }} />
                      </div>
                    )
                  }
                } else if (col.key === 'platform') {
                  column.render = (p: string) => <Tag color={platformColorMap[p] || 'default'}>{platformLabelMap[p] || p}</Tag>
                } else if (col.key === 'store_names') {
                  column.render = (names: string[]) => names?.length > 0
                    ? <div style={{ display: 'flex', flexWrap: 'wrap', gap: 4, justifyContent: 'center' }}>
                        {names.map((n, i) => <Tag key={i} color="blue" style={{ margin: 0 }}>{n}</Tag>)}
                      </div>
                    : '-'
                } else if (col.key === 'title') {
                  column.render = (text: string) => (
                    <div style={{ 
                      wordBreak: 'break-word', 
                      whiteSpace: 'pre-wrap', 
                      lineHeight: 1.5 
                    }}>
                      {text || '-'}
                    </div>
                  )
                } else if (col.key === 'price') {
                  column.render = (price: number | null, row: PlatformProduct) =>
                    formatCurrencyPrice(price, row.currency)
                } else if (col.key === 'status') {
                  column.render = (s: string) => (
                    <Tag color={platformStatusColorMap[s] || 'default'}>{platformStatusLabelMap[s] || s}</Tag>
                  )
                } else if (col.key === 'is_uploaded_to_platform') {
                  column.render = (v: boolean) => (
                    <Tag color={v ? 'success' : 'default'}>{v ? '是' : '否'}</Tag>
                  )
                } else if (col.key === 'is_merged_variant') {
                  column.render = (v: boolean) => (
                    <Tag color={v ? 'success' : 'default'}>{v ? '是' : '否'}</Tag>
                  )
                }
                
                return column
              }).concat([
                {
                  title: '语言/翻译',
                  key: 'lang',
                  width: 130,
                  fixed: 'right' as const,
                  render: renderPpLangCell,
                },
                {
                  title: '操作',
                  key: 'actions',
                  width: 100,
                  fixed: 'right' as const,
                  onCell: () => ({
                    style: {
                      borderLeft: '1px solid #f0f0f0',
                      backgroundColor: '#fff'
                    }
                  }),
                  onHeaderCell: () => ({
                    style: {
                      borderLeft: '1px solid #f0f0f0',
                      backgroundColor: '#fafafa'
                    }
                  }),
                  render: (_: any, record: PlatformProduct) => {
                    const items = getPpActionMenuItems(record)
                    if (!items || items.length === 0) return null
                    return (
                      <Dropdown menu={{ items }} trigger={['click']}>
                        <Button size="small">
                          操作 <DownOutlined />
                        </Button>
                      </Dropdown>
                    )
                  },
                },
              ])}
          />
        </div>
      </Drawer>

      <Modal
        title="合并做变体"
        open={mergeVariantOpen}
        onOk={handleSubmitMergeVariant}
        onCancel={() => {
          setMergeVariantOpen(false)
          setMergeVariantStoreId(undefined)
          setMergeVariantStoreOptions([])
        }}
        okText="确定"
        cancelText="取消"
        confirmLoading={mergeVariantSubmitting}
        width={res.isMobile ? '95vw' : 560}
        zIndex={1020}
      >
        <div style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
          <div>
            父体编码：<Tag color="blue">{mergeVariantParentCode}</Tag>
            <span style={{ color: '#999', marginLeft: 8 }}>已选 {mergeVariantRows.length} 个产品</span>
          </div>
          <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
            <span style={{ whiteSpace: 'nowrap' }}><span style={{ color: '#ff4d4f' }}>*</span> 店铺：</span>
            <Select
              style={{ flex: 1, minWidth: 0 }}
              placeholder="请选择店铺（仅显示所有勾选产品共有的店铺）"
              value={mergeVariantStoreId}
              onChange={(value) => setMergeVariantStoreId(value)}
              options={mergeVariantStoreOptions}
              allowClear
              showSearch
              optionFilterProp="label"
              notFoundContent="没有可选的共有店铺"
            />
          </div>
          {mergeVariantStoreOptions.length === 0 && (
            <Alert
              type="warning"
              showIcon
              message="没有可选的共有店铺"
              description="需所有勾选产品在同一 Amazon 店铺均有平台商品，且该店铺商品尚未合并变体（是否已合并变体≠是）。"
            />
          )}
          <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
            <span style={{ whiteSpace: 'nowrap' }}><span style={{ color: '#ff4d4f' }}>*</span> 父标题：</span>
            <Input
              value={mergeVariantTitle}
              onChange={(e) => setMergeVariantTitle(e.target.value)}
              placeholder="请输入父标题"
              maxLength={500}
              allowClear
            />
          </div>
        </div>
      </Modal>

      <Modal
        title={ppEditingItem ? '编辑平台商品' : '新增平台商品'}
        open={ppModalOpen}
        onOk={handlePpSubmit}
        onCancel={() => {
          ppForm.resetFields()
          setPpEditingItem(null)
          setPpTransferTargetKeys([])
          setPpModalOpen(false)
        }}
        width={res.isMobile ? '95vw' : 720}
        style={{ top: 20 }}
        zIndex={1020}
        styles={{ body: {
          maxHeight: 'calc(100vh - 180px)',
          overflow: 'auto',
          paddingRight: 8
        } }}
      >
        <Form
          form={ppForm}
          layout="vertical"
        >
          {ppEditingItem?.lang && (
            <Alert
              type={ppEditingItem.manual_locked ? 'warning' : 'info'}
              showIcon
              style={{ marginBottom: 12 }}
              message={
                <Space size={6} wrap>
                  <GlobalOutlined />
                  <span>
                    站点语言：<b>{ppEditingItem.lang_label || ppEditingItem.lang}</b>
                    {ppEditingItem.site ? `（${ppEditingItem.site}）` : ''}
                  </span>
                  <Tag color={ppEditingItem.translate_status === 'success' ? 'success' : ppEditingItem.translate_status === 'failed' ? 'error' : 'processing'} style={{ marginInlineEnd: 0 }}>
                    {ppEditingItem.translate_status === 'success' ? 'AI 已翻译' : ppEditingItem.translate_status === 'failed' ? '翻译失败' : ppEditingItem.translate_status === 'pending' ? '翻译中' : '语言行'}
                  </Tag>
                  {ppEditingItem.manual_locked && <Tag color="orange" style={{ marginInlineEnd: 0 }}>人工已锁定</Tag>}
                </Space>
              }
              description={
                ppEditingItem.manual_locked
                  ? '该平台信息已被人工编辑，新品保存时的自动翻译会跳过本行；本次保存文案将继续保持锁定。如需 AI 覆盖，请关闭弹窗后在操作菜单点「重新翻译」。'
                  : '修改并保存任意文案字段后，该行将被标记为人工锁定，后续自动翻译不再覆盖；可在操作菜单点「重新翻译」强制刷新。'
              }
            />
          )}
          <Form.Item
            name="platform"
            label="平台"
            rules={[{ required: true, message: '请选择平台' }]}
          >
            <Select
              placeholder="请选择平台"
              options={ppPlatformOptions}
              onChange={(v) => {
                if (v !== 'other') ppForm.setFieldValue('custom_platform_name', undefined)
                setPpTransferTargetKeys([])
              }}
            />
          </Form.Item>
          {watchPpPlatform === 'other' && (
            <Form.Item
              name="custom_platform_name"
              label="自定义平台名称"
              rules={[{ required: true, message: '请输入平台名称' }]}
              preserve={false}
            >
              <Input placeholder="请输入平台名称，如：Noon" maxLength={30} />
            </Form.Item>
          )}

          <Form.Item label="选择店铺">
            <div style={{ display: 'flex', gap: 8, alignItems: 'center' }}>
              <Input
                value={ppTransferTargetKeys.length > 0
                  ? ppTransferTargetKeys
                      .map((key) => {
                        const store = stores.find((s) => s.id === Number(key))
                        return store ? store.inventory_name || store.name || `店铺ID:${key}` : `店铺ID:${key}`
                      })
                      .join('、')
                  : '请点击选择店铺'
                }
                placeholder="请点击选择店铺"
                readOnly
                title={ppTransferTargetKeys.length > 0
                  ? ppTransferTargetKeys
                      .map((key) => {
                        const store = stores.find((s) => s.id === Number(key))
                        return store ? store.inventory_name || store.name || `店铺ID:${key}` : `店铺ID:${key}`
                      })
                      .join('、')
                  : ''
                }
              />
              <Button type="primary" onClick={handleOpenTransfer}>
                选择店铺
              </Button>
            </div>
          </Form.Item>

          <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr 1fr', gap: 12 }}>
            <Form.Item name="platform_product_id" label="平台商品ID">
              <Input placeholder="平台侧的商品ID" />
            </Form.Item>
            <Form.Item name="asin" label="ASIN">
              <Input placeholder="ASIN" />
            </Form.Item>
            <Form.Item name="sku" label="SKU">
              <Input placeholder="SKU" />
            </Form.Item>
          </div>
          <Form.Item name="title" label="标题">
            <Input.TextArea rows={3} placeholder="平台商品标题" />
          </Form.Item>
          <Form.Item name="highlight" label="亮点">
            <Input.TextArea rows={2} placeholder="产品亮点（领星 title_differentiation）" />
          </Form.Item>
          <Form.Item name="title_en" label="英文标题">
            <Input.TextArea rows={3} placeholder="英文标题" />
          </Form.Item>
          <Form.Item name="images" label="商品图片">
            <ImagesUpload
              placeholder="上传商品图片"
              maxCount={9}
              canDelete={hasPermission('media:delete')}
              customName={(_file, index) => {
                const productCode = detailModalProduct?.product_code || 'unknown'
                const platform = ppForm.getFieldValue('platform') || 'unknown'
                const sku = ppForm.getFieldValue('sku') || 'unknown'
                return `${productCode}_${platform}_${sku}_${index + 1}`
              }}
            />
          </Form.Item>
          <Form.Item name="description" label="产品描述">
            <Input.TextArea rows={3} placeholder="请输入产品描述" />
          </Form.Item>
          <Form.Item name="bullet_points" label="五点描述" tooltip="每行一个卖点">
            <Input.TextArea rows={5} placeholder="每行一个卖点" />
          </Form.Item>
          <Form.Item name="keywords" label="关键词" tooltip="多个关键词用逗号分隔">
            <Input placeholder="多个关键词用逗号分隔" />
          </Form.Item>
          <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 12 }}>
            <Form.Item name="currency" label="货币">
              <Select
                placeholder="请选择货币"
                options={currencyOptions}
                showSearch
                optionFilterProp="label"
                allowClear
              />
            </Form.Item>
            <Form.Item name="price" label="售价">
              <InputNumber style={{ width: '100%' }} min={0} precision={2} />
            </Form.Item>
          </div>
          <Form.Item name="status" label="状态" initialValue="on_sale">
            <Select options={platformStatusOptions} />
          </Form.Item>
          <Form.Item name="is_uploaded_to_platform" label="是否已上传平台" valuePropName="checked" initialValue={false}>
            <Switch checkedChildren="是" unCheckedChildren="否" />
          </Form.Item>
          <Form.Item name="is_merged_variant" label="是否已合并变体" valuePropName="checked" initialValue={false}>
            <Switch checkedChildren="是" unCheckedChildren="否" />
          </Form.Item>
        </Form>
      </Modal>

      <Modal
        title="选择店铺"
        open={ppTransferOpen}
        onOk={() => setPpTransferOpen(false)}
        onCancel={() => setPpTransferOpen(false)}
        width={res.isMobile ? '95vw' : 700}
        zIndex={1030}
      >
        <div style={{ marginBottom: 16, display: 'flex', alignItems: 'center', gap: 12 }}>
          <Select
            style={{ width: 200 }}
            placeholder="按分组筛选"
            allowClear
            value={ppTransferFilterGroupId}
            onChange={(value) => setPpTransferFilterGroupId(value)}
            options={[
              { label: '全部店铺', value: undefined },
              ...groups.map(g => ({ label: g.name, value: g.id })),
            ]}
          />
        </div>
        <Transfer
          dataSource={(() => {
            const platform = ppForm.getFieldValue('platform')
            return stores
              .filter(s => !platform || s.platform === platform)
              .filter(s => !ppTransferFilterGroupId || s.group_id === ppTransferFilterGroupId)
              .map(s => ({
                key: String(s.id),
                title: s.inventory_name || s.name,
                description: s.platform,
              }))
          })()}
          titles={['所有店铺', '已选店铺']}
          targetKeys={ppTransferTargetKeys}
          onChange={(nextKeys) => setPpTransferTargetKeys(nextKeys as string[])}
          render={item => item.title}
          showSearch
          filterOption={(input, item) =>
            item.title.toLowerCase().includes(input.toLowerCase())
          }
          listStyle={{ width: 280, height: 400 }}
        />
      </Modal>

      <Drawer
        title={`列设置 - ${columnSettingTarget === 'main' ? '商品列表' : '平台商品'}`}
        open={columnSettingOpen}
        onClose={() => setColumnSettingOpen(false)}
        width={320}
        extra={
          <Space>
            <Button onClick={handleResetColumns}>重置</Button>
            <Button type="primary" onClick={() => setColumnSettingOpen(false)}>完成</Button>
          </Space>
        }
      >
        <div style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
          {(displayColumns || (columnSettingTarget === 'main' ? columnStates : ppColumnStates)).map((col, index) => (
            <div
              key={col.key}
              draggable
              onDragStart={(e) => handleDragStart(index, e)}
              onDragEnd={handleDragEnd}
              onDragOver={handleDragOver}
              onDragEnter={() => handleDragEnter(index)}
              onDragLeave={handleDragLeave}
              onDrop={() => handleDrop(index)}
              style={{
                display: 'flex',
                alignItems: 'center',
                padding: '10px 12px',
                border: `2px solid ${draggedIndex === index ? '#1890ff' : (dragOverIndex === index ? '#1890ff' : '#f0f0f0')}`,
                borderRadius: 6,
                backgroundColor: draggedIndex === index ? '#e6f7ff' : (dragOverIndex === index ? '#f0f5ff' : '#fff'),
                cursor: 'move',
                transition: 'all 0.15s ease',
                transform: draggedIndex === index ? 'scale(1.02)' : 'scale(1)',
                boxShadow: draggedIndex === index ? '0 4px 12px rgba(24, 144, 255, 0.25)' : 'none',
                userSelect: 'none',
              }}
            >
              <HolderOutlined 
                style={{ 
                  color: draggedIndex === index ? '#1890ff' : '#999', 
                  marginRight: 10, 
                  cursor: 'grab',
                  fontSize: '16px'
                }} 
              />
              <Checkbox
                checked={col.visible}
                onChange={(e) => handleCurrentColumnToggle(col.key, e.target.checked)}
                style={{ flex: 1 }}
              >
                <span style={{ 
                  fontWeight: draggedIndex === index ? 600 : 400,
                  color: draggedIndex === index ? '#1890ff' : '#333'
                }}>
                  {col.title}
                </span>
              </Checkbox>
            </div>
          ))}
        </div>
      </Drawer>

      <Modal
        title={
          <Space>
            <span>库存详情 - {stockModalProduct?.name || ''}</span>
            {stockData && stockData.some((b: any) => !b.shelf_number) && (
              <Tag color="error">
                {stockData.filter((b: any) => !b.shelf_number).length} 个批次货架号缺失
              </Tag>
            )}
          </Space>
        }
        open={stockModalOpen}
        onCancel={() => { setStockModalOpen(false); setShelfEditBatchId(null) }}
        footer={null}
        width={res.isMobile ? '95vw' : 1200}
        loading={stockLoading}
        styles={{ body: { maxHeight: 'calc(100vh - 200px)', overflowY: 'auto' } }}
      >
        {stockData && (
          <>
            <div style={{ marginBottom: 16, display: 'flex', gap: 16 }}>
              <Card size="small" style={{ flex: 1 }}>
                <div style={{ textAlign: 'center' }}>
                  <div style={{ fontSize: 28, fontWeight: 'bold', color: '#1890ff' }}>
                    {stockData.reduce((sum: number, batch: any) => sum + (batch.current_quantity || 0), 0)}
                  </div>
                  <div style={{ color: '#999' }}>当前库存总量</div>
                </div>
              </Card>
              <Card size="small" style={{ flex: 1 }}>
                <div style={{ textAlign: 'center' }}>
                  <div style={{ fontSize: 28, fontWeight: 'bold', color: '#52c41a' }}>{stockData.length}</div>
                  <div style={{ color: '#999' }}>活跃批次</div>
                </div>
              </Card>
            </div>
            <Divider orientation="left">各平台库存</Divider>
            {stockPlatformData.length > 0 ? (
              <Table
                dataSource={stockPlatformData}
                rowKey="platform"
                size="small"
                pagination={false}
                scroll={{ x: res.isMobile ? true : false }}
                columns={[
                  { title: '平台', dataIndex: 'platform', key: 'platform', width: 150,
                    render: (v: string) => {
                      return <Tag color={platformColorMap[v] || 'default'}>{platformLabelMap[v] || v}</Tag>
                    }
                  },
                  { title: '库存数量', dataIndex: 'quantity', key: 'quantity', width: 120,
                    render: (v: number) => <Tag color="blue">{v}</Tag>
                  },
                  { title: '店铺分组', key: 'groups', width: 300,
                    render: (_: any, record: any) => {
                      const platformGroups = stockGroupData.filter((g: any) => g.platforms && g.platforms.includes(record.platform))
                      if (platformGroups.length === 0) return <span style={{ color: '#999' }}>-</span>
                      return (
                        <div style={{ display: 'flex', flexWrap: 'wrap', gap: '8px' }}>
                          {platformGroups.map((g: any) => (
                            <Tag key={g.group_id || 'ungrouped'} color="cyan">
                              {g.group_name || '未分组'}: {g.quantity}
                            </Tag>
                          ))}
                        </div>
                      )
                    }
                  },
                ]}
              />
            ) : (
              <div style={{ color: '#999', padding: '16px 0', textAlign: 'center' }}>暂无库存</div>
            )}
            <Divider orientation="left">库存批次明细</Divider>
            <Table
              dataSource={stockData}
              rowKey="batch_number"
              size="small"
              pagination={false}
              scroll={{ x: 'max-content' }}
              columns={[
                { title: '批次号', dataIndex: 'batch_number', key: 'batch_number', width: 150,
                  render: (v: string) => v || <Tag color="orange">自动生成中</Tag> },
                { title: '来源', dataIndex: 'source_type', key: 'source_type', width: 100,
                  render: (t: string) => 
                    t === 'stock_transfer' 
                      ? <Tag color="purple">挪货</Tag> 
                      : <Tag color="green">入库</Tag> 
                },
                { title: '库存数量', dataIndex: 'current_quantity', key: 'current_quantity', width: 120,
                  render: (v: number) => <Tag color="blue">{v}</Tag> },
                { title: '采购单价', dataIndex: 'unit_price', key: 'unit_price', width: 120,
                  render: (v: number) => `¥${v.toFixed(2)}` },
                { title: '仓库', dataIndex: 'warehouse', key: 'warehouse', width: 120 },
                { title: '货架号', dataIndex: 'shelf_number', key: 'shelf_number', width: 130,
                  render: (v: string, record: any) => {
                    if (shelfEditBatchId === record.id) {
                      return (
                        <Input
                          ref={shelfInputRef}
                          size="small"
                          value={shelfEditValue}
                          onChange={(e) => setShelfEditValue(e.target.value)}
                          onPressEnter={handleShelfEditConfirm}
                          onBlur={handleShelfEditConfirm}
                          style={{ width: 100 }}
                        />
                      )
                    }
                    return (
                      <span
                        style={{ cursor: 'pointer', borderBottom: '1px dashed #d9d9d9', color: v ? undefined : '#ff4d4f' }}
                        onClick={() => handleShelfEditStart(record.id, record.shelf_number)}
                        title="点击编辑货架号"
                      >
                        {v || '点击补齐'}
                      </span>
                    )
                  }
                },
                { title: '入库日期', dataIndex: 'inbound_date', key: 'inbound_date', width: 180 },
                { title: '库龄(天)', dataIndex: 'stock_age', key: 'stock_age', width: 120,
                  render: (days: number) => {
                    let color = 'default'
                    if (days > 180) color = 'red'
                    else if (days > 90) color = 'orange'
                    else if (days > 30) color = 'blue'
                    return <Tag color={color}>{days} 天</Tag>
                  } },
              ]}
            />
            {stockHistory.length > 0 && (
              <>
                <Divider orientation="left" style={{ marginTop: 24 }}>出入库历史</Divider>
                <Table
                  dataSource={stockHistory.slice(0, 20)}
                  rowKey={(record) => `${record.created_at}-${record.product_id || record.sub_type || Math.random()}`}
                  size="small"
                  pagination={false}
                  scroll={{ x: 'max-content' }}
                  columns={[
                    { title: '类型', dataIndex: 'sub_type', key: 'sub_type', width: 100,
                      render: (t: string, record: any) => {
                        const displayText = t || (record.type === 'inbound' ? '入库' : '出库');
                        return <Tag color={record.type === 'inbound' ? 'green' : 'red'}>{displayText}</Tag>;
                      }},
                    { title: '订单号', dataIndex: 'order_number', key: 'order_number', width: 180 },
                    { title: '数量', dataIndex: 'quantity', key: 'quantity', width: 120,
                      render: (v: number) => <span style={{ color: v > 0 ? '#52c41a' : '#ff4d4f', fontWeight: 'bold' }}>{v > 0 ? `+${v}` : v}</span> },
                    { title: '批次号', dataIndex: 'batch_number', key: 'batch_number', width: 200,
                      render: (batch: string, record: any) => {
                        const extraCount = record.batch_details ? record.batch_details.length - 1 : 0;
                        return (
                          <Space size={4}>
                            <Tag color="blue">{batch || '-'}</Tag>
                            {extraCount > 0 && (
                              <Tooltip
                                title={
                                  <div>
                                    {record.batch_details.map((d: any, i: number) => (
                                      <div key={i}>
                                        批次 <strong>{d.batch_number}</strong>: 扣减 {d.quantity} 件
                                      </div>
                                    ))}
                                  </div>
                                }
                              >
                                <Tag color="orange" style={{ cursor: 'pointer' }}>+{extraCount}</Tag>
                              </Tooltip>
                            )}
                          </Space>
                        );
                      }},
                    { title: '仓库', dataIndex: 'warehouse', key: 'warehouse', width: 150 },
                    { title: '操作时间', dataIndex: 'created_at', key: 'created_at', width: 180 },
                  ]}
                />
              </>
            )}
          </>
        )}
      </Modal>
      
      <Modal
        title={detailEditMode ? '编辑商品' : `商品详情 - ${detailModalProduct?.name || ''}`}
        open={detailModalOpen}
        destroyOnClose
        onCancel={() => {
          setDetailModalOpen(false)
          setDetailEditMode(false)
          setDetailActiveTab('basic')
        }}
        footer={
          <div style={{ display: 'flex', justifyContent: 'flex-end', gap: 8 }}>
            {detailEditMode ? (
              <>
                <Button onClick={() => {
                  setDetailEditMode(false)
                  if (detailModalProduct) fillProductForm(detailModalProduct)
                }}>
                  取消
                </Button>
                <Button type="primary" onClick={handleSubmit}>保存</Button>
              </>
            ) : (
              <>
                {hasPermission('product:edit') && detailModalProduct && (
                  <Button icon={<VideoCameraOutlined />} onClick={openVideoUploadModal}>
                    视频上传
                  </Button>
                )}
                {hasPermission('product:edit') && detailModalProduct && (
                  <Button
                    type="primary"
                    icon={<EditOutlined />}
                    onClick={async () => {
                      if (detailModalProduct) {
                        try {
                          // 拉取完整数据再回填，避免来源列表字段不全时编辑清空其他字段
                          const res = await productsApi.getById(detailModalProduct.id)
                          const full = res.data?.success ? res.data.data : detailModalProduct
                          setEditingProduct(full)
                          fillProductForm(full)
                        } catch {
                          setEditingProduct(detailModalProduct)
                          fillProductForm(detailModalProduct)
                        }
                        fetchSuppliers()
                        setDetailEditMode(true)
                      }
                    }}
                  >
                    编辑
                  </Button>
                )}
                <Button onClick={() => setDetailModalOpen(false)}>关闭</Button>
              </>
            )}
          </div>
        }
        width={1280}
        styles={{ body: { padding: 0, overflow: 'hidden', height: 'calc(100vh - 200px)' } }}
        style={{ top: 24 }}
        zIndex={1000}
        centered
      >
        {detailModalProduct && (
          <div style={{ display: 'flex', height: '100%' }}>
            {/* 左侧菜单 */}
            <div style={{ width: 180, borderRight: '1px solid #f0f0f0', padding: '16px 0', background: '#fff', flexShrink: 0, display: 'flex', flexDirection: 'column' }}>
              {/* 产品图片和标题 */}
              <div style={{ padding: '0 16px 16px', textAlign: 'center', borderBottom: '1px solid #f0f0f0', marginBottom: 8 }}>
                {(() => {
                  const firstImage = detailModalProduct.images?.[0] || detailModalProduct.main_image
                  return firstImage ? (
                    <Image
                      src={firstImage}
                      style={{ width: 120, height: 120, objectFit: 'cover', borderRadius: 4 }}
                      preview={true}
                    />
                  ) : (
                    <div style={{ width: 120, height: 120, background: '#f0f0f0', borderRadius: 4, display: 'flex', alignItems: 'center', justifyContent: 'center', margin: '0 auto' }}>
                      <AppstoreOutlined style={{ fontSize: 32, color: '#ccc' }} />
                    </div>
                  )
                })()}
                <div style={{ marginTop: 10, fontWeight: 'bold', wordBreak: 'break-word', fontSize: 13, lineHeight: 1.4 }}>{detailModalProduct.name}</div>
                <div style={{ color: '#999', fontSize: 11, marginTop: 4 }}>{detailModalProduct.product_code}</div>
              </div>
              {[
                { key: 'basic', label: '基本信息' },
                { key: 'platform', label: '平台商品' },
                { key: 'accessory', label: isAccessoryProduct(detailModalProduct) ? '关联成品' : '配件信息' },
                { key: 'logs', label: '操作日志' },
              ].map(item => (
                <div
                  key={item.key}
                  onClick={() => {
                    setDetailActiveTab(item.key as any)
                    if (item.key === 'platform') {
                      setDetailPpPage(1)
                      fetchDetailPlatformProducts(detailModalProduct.id)
                    }
                    if (item.key === 'accessory') fetchDetailAccessoryInfo(detailModalProduct)
                    if (item.key === 'logs') fetchDetailLogs(detailModalProduct, 1)
                  }}
                  style={{
                    padding: '10px 24px',
                    cursor: 'pointer',
                    color: detailActiveTab === item.key ? currentTheme.primary : '#595959',
                    background: detailActiveTab === item.key ? currentTheme.selectedBg : 'transparent',
                    borderRight: detailActiveTab === item.key ? `3px solid ${currentTheme.primary}` : '3px solid transparent',
                    fontSize: 14,
                  }}
                >
                  {item.label}
                </div>
              ))}
            </div>

            {/* 右侧内容 */}
            <div style={{ flex: 1, padding: 24, overflow: detailActiveTab === 'platform' ? 'hidden' : 'auto', minWidth: 0, ...(detailActiveTab === 'platform' ? { display: 'flex', flexDirection: 'column' as const } : {}) }}>
              {detailActiveTab === 'basic' && (
                detailEditMode ? (
                  <Form form={form} layout="vertical">
                    <Form.Item name="product_code" label="商品编码" rules={[{ required: true, message: '请输入商品编码' }]}>
                      <Input placeholder="请输入商品编码（唯一）" />
                    </Form.Item>
                    <Form.Item name="name" label="商品名称" rules={[{ required: true, message: '请输入商品名称' }]}>
                      <Input placeholder="请输入商品名称" />
                    </Form.Item>
                    <Form.Item name="name_en" label="英文名称">
                      <Input placeholder="请输入英文名称" />
                    </Form.Item>
                    <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 16 }}>
                      <Form.Item name="product_type" label="商品类型">
                        <Select placeholder="请选择商品类型" options={productTypeOptions} allowClear mode="multiple" />
                      </Form.Item>
                      <Form.Item name="product_attribute" label="产品属性" initialValue="general">
                        <Select placeholder="请选择产品属性" options={productAttributeOptions} />
                      </Form.Item>
                    </div>
                    {(watchProductType || []).includes('finished') && (
                      <Form.Item name="no_accessory" label="有无配件" tooltip={'选择"无"的成品，即使未绑定配件也不会出现在数据补齐弹窗中'}>
                        <Select
                          options={[
                            { label: '有', value: false },
                            { label: '无', value: true },
                          ]}
                        />
                      </Form.Item>
                    )}
                    <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 16 }}>
                      <Form.Item name="category" label="分类">
                        <Input placeholder="请输入分类" />
                      </Form.Item>
                      <Form.Item name="product_category" label="类目">
                        <Input placeholder="请输入类目" />
                      </Form.Item>
                    </div>
                    <Form.Item name="parent_code" label="父体编码">
                      <Input
                        placeholder="请输入父体编码"
                        addonAfter={
                          <Button type="link" size="small" style={{ padding: 0, height: 'auto' }} onClick={handleFillLatestParentCode}>
                            填入最新
                          </Button>
                        }
                      />
                    </Form.Item>
                    <Form.Item name="parent_title" label="父标题">
                      <Input placeholder="请输入父标题" maxLength={500} allowClear />
                    </Form.Item>
                    <Form.Item name="color" label="颜色">
                      <AutoComplete
                        options={PRODUCT_COLOR_OPTIONS}
                        placeholder="请选择或输入颜色"
                        allowClear
                        filterOption={(inputValue, option) =>
                          String(option?.value ?? '').toLowerCase().includes(inputValue.toLowerCase())
                        }
                      />
                    </Form.Item>
                    <Form.Item name="brand" label="品牌">
                      <Input placeholder="请输入品牌" />
                    </Form.Item>
                    <Form.Item name="supplier" label="供应商">
                      <AutoComplete
                        options={supplierOptions}
                        placeholder="请输入或选择供应商"
                        allowClear
                        filterOption={(inputValue, option) =>
                          (option?.value ?? '').toLowerCase().includes(inputValue.toLowerCase())
                        }
                      />
                    </Form.Item>
                    <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 16 }}>
                      <Form.Item name="purchase_price" label="采购价">
                        <InputNumber style={{ width: '100%' }} placeholder="采购价" min={0} precision={2} prefix="¥" />
                      </Form.Item>
                      <Form.Item name="sale_price" label="建议售价">
                        <InputNumber style={{ width: '100%' }} placeholder="建议售价" min={0} precision={2} prefix="¥" />
                      </Form.Item>
                    </div>
                    <Form.Item name="images" label="产品图片">
                      <ImagesUpload placeholder="上传产品图片" maxCount={0} canDelete={hasPermission('media:delete')} customName={form.getFieldValue('product_code') || undefined} />
                    </Form.Item>
                    <Form.Item name="videos" label="产品视频">
                      <VideosUpload placeholder="上传产品视频" canDelete={hasPermission('media:delete')} />
                    </Form.Item>
                    <Form.Item name="aplus_images" label="A+ 图片">
                      <ImagesUpload placeholder="上传 A+ 图片" maxCount={9} canDelete={hasPermission('media:delete')} customName={form.getFieldValue('product_code') || undefined} />
                    </Form.Item>
                    <Divider orientation="left" plain>尺寸/重量</Divider>
                    <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr 1fr 1fr', gap: 12 }}>
                      <Form.Item name="weight" label="重量(g)">
                        <InputNumber style={{ width: '100%' }} min={0} precision={2} />
                      </Form.Item>
                      <Form.Item name="length" label="长(cm)">
                        <InputNumber style={{ width: '100%' }} min={0} precision={1} />
                      </Form.Item>
                      <Form.Item name="width" label="宽(cm)">
                        <InputNumber style={{ width: '100%' }} min={0} precision={1} />
                      </Form.Item>
                      <Form.Item name="height" label="高(cm)">
                        <InputNumber style={{ width: '100%' }} min={0} precision={1} />
                      </Form.Item>
                    </div>
                    <Form.Item name="status" label="状态" initialValue="active">
                      <Select placeholder="请选择状态" options={statusOptions} />
                    </Form.Item>
                  </Form>
                ) : (
                  <div style={{ display: 'flex', flexDirection: 'column', gap: 16 }}>
                    <div>
                      <div style={{ display: 'flex', alignItems: 'center', gap: 12, marginBottom: 16 }}>
                        <h2 style={{ margin: 0, fontSize: 20 }}>{detailModalProduct.name}</h2>
                        <Tag color={{ active: 'success', inactive: 'default', archived: 'error' }[detailModalProduct.status]}>
                          {{ active: '启用', inactive: '停用', archived: '归档' }[detailModalProduct.status]}
                        </Tag>
                      </div>
                      <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(200px, 1fr))', gap: 12, fontSize: 13 }}>
                        <div><strong>产品编码:</strong> {detailModalProduct.product_code}</div>
                        <div><strong>英文名称:</strong> {detailModalProduct.name_en || '-'}</div>
                        <div><strong>产品类型:</strong>
                          {(() => {
                            const types = Array.isArray(detailModalProduct.product_type)
                              ? detailModalProduct.product_type
                              : (detailModalProduct.product_type ? detailModalProduct.product_type.split(',') : []);
                            return types.length > 0
                              ? types.map((type, idx) => <Tag key={idx} style={{ marginRight: 4 }}>{productTypeLabelMap[type] || type}</Tag>)
                              : '-';
                          })()}
                        </div>
                        <div><strong>产品属性:</strong> {productAttributeLabelMap[detailModalProduct.product_attribute] || detailModalProduct.product_attribute}</div>
                        <div><strong>分类:</strong> {detailModalProduct.category || '-'}</div>
                        <div><strong>类目:</strong> {detailModalProduct.product_category || '-'}</div>
                        <div><strong>父体编码:</strong> {detailModalProduct.parent_code || '-'}</div>
                        <div><strong>父标题:</strong> {detailModalProduct.parent_title || '-'}</div>
                        <div><strong>颜色:</strong> {detailModalProduct.color || '-'}</div>
                        <div><strong>品牌:</strong> {detailModalProduct.brand || '-'}</div>
                        <div><strong>供应商:</strong> {detailModalProduct.supplier || '-'}</div>
                        <div><strong>采购价:</strong> {detailModalProduct.purchase_price != null ? `¥${detailModalProduct.purchase_price.toFixed(2)}` : '-'}</div>
                        <div><strong>建议售价:</strong> {detailModalProduct.sale_price != null ? `¥${detailModalProduct.sale_price.toFixed(2)}` : '-'}</div>
                        <div><strong>货值:</strong> {detailModalProduct.local_value != null ? `¥${detailModalProduct.local_value.toFixed(2)}` : '-'}</div>
                        <div><strong>重量:</strong> {detailModalProduct.weight != null ? `${detailModalProduct.weight} g` : '-'}</div>
                        <div><strong>长:</strong> {detailModalProduct.length != null ? `${detailModalProduct.length} cm` : '-'}</div>
                        <div><strong>宽:</strong> {detailModalProduct.width != null ? `${detailModalProduct.width} cm` : '-'}</div>
                        <div><strong>高:</strong> {detailModalProduct.height != null ? `${detailModalProduct.height} cm` : '-'}</div>
                        {(() => {
                          const types = Array.isArray(detailModalProduct.product_type)
                            ? detailModalProduct.product_type
                            : (detailModalProduct.product_type ? detailModalProduct.product_type.split(',') : []);
                          if (!types.includes('finished')) return null
                          return <div><strong>有无配件:</strong> {detailModalProduct.no_accessory ? <Tag color="orange">无</Tag> : '有'}</div>
                        })()}
                      </div>
                    </div>
                    {(() => {
                      const galleryImages = detailModalProduct.images?.length
                        ? detailModalProduct.images
                        : (detailModalProduct.main_image ? [detailModalProduct.main_image] : [])
                      const syncState = syncStates[detailModalProduct.id]
                      const isSyncing = !!syncState?.running
                      return galleryImages.length > 0 ? (
                        <Card
                          size="small"
                          title={`产品图片（${galleryImages.length}）`}
                          extra={
                            <Button
                              size="small"
                              icon={<SyncOutlined spin={isSyncing} />}
                              loading={isSyncing}
                              disabled={isSyncing}
                              onClick={handleSyncLingxingImages}
                              title={isSyncing
                                ? `同步中：${syncState?.stage || '处理中'}（可同时打开其他产品同步）`
                                : '从领星同步在线商品主副图（自动跳过相同/相似图片）'}
                            >
                              {isSyncing
                                ? `同步中${syncState?.stage ? `（${syncState.stage}）` : '…'}`
                                : '同步领星图片'}
                            </Button>
                          }
                        >
                          <ImageGallery images={galleryImages} />
                        </Card>
                      ) : (
                        <Card
                          size="small"
                          title="产品图片"
                          extra={
                            <Button
                              size="small"
                              icon={<SyncOutlined spin={isSyncing} />}
                              loading={isSyncing}
                              disabled={isSyncing}
                              onClick={handleSyncLingxingImages}
                              title={isSyncing
                                ? `同步中：${syncState?.stage || '处理中'}（可同时打开其他产品同步）`
                                : '从领星同步在线商品主副图（自动跳过相同/相似图片）'}
                            >
                              {isSyncing
                                ? `同步中${syncState?.stage ? `（${syncState.stage}）` : '…'}`
                                : '同步领星图片'}
                            </Button>
                          }
                        >
                          <Empty description="暂无图片，可点击右上角从领星同步" />
                        </Card>
                      )
                    })()}
                    <Card size="small" title={`A+ 图片（${(detailModalProduct.aplus_images || []).length}）`}>
                      <ImageGallery images={detailModalProduct.aplus_images || []} />
                    </Card>
                    <Card
                      size="small"
                      title={`图片资产（${detailBoundImages.listing.length + detailBoundImages.aplus.length}）`}
                    >
                      <div style={{ display: 'flex', alignItems: 'center', gap: 8, marginBottom: 10, flexWrap: 'wrap' }}>
                        <Button
                          size="small"
                          type={detailBoundTab === 'listing' ? 'primary' : 'default'}
                          onClick={() => setDetailBoundTab('listing')}
                        >
                          Listing图片（{detailBoundImages.listing.length}）
                        </Button>
                        <Button
                          size="small"
                          type={detailBoundTab === 'aplus' ? 'primary' : 'default'}
                          onClick={() => setDetailBoundTab('aplus')}
                        >
                          A+图片（{detailBoundImages.aplus.length}）
                        </Button>
                        <span style={{ color: '#8c8c8c', fontSize: 12 }}>来自图片工作台绑定的生成图</span>
                      </div>
                      <Spin spinning={detailBoundLoading}>
                        <ImageGallery
                          images={(detailBoundTab === 'listing' ? detailBoundImages.listing : detailBoundImages.aplus).map((it) => it.url)}
                        />
                      </Spin>
                    </Card>
                    {(() => {
                      const galleryVideos = detailModalProduct.videos?.length
                        ? detailModalProduct.videos
                        : detailModalProduct.video_url
                          ? [detailModalProduct.video_url]
                          : []
                      return (
                        <Card size="small" title={`产品视频（${galleryVideos.length}）`}>
                          <VideoGallery videos={galleryVideos} />
                        </Card>
                      )
                    })()}
                  </div>
                )
              )}

              {detailActiveTab === 'platform' && (
                <div style={{ display: 'flex', flexDirection: 'column', flex: 1, minHeight: 0 }}>
                  <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 16, flexShrink: 0 }}>
                    <h3 style={{ margin: 0 }}>平台商品</h3>
                    <Space>
                      {(hasPermission('platform:edit') || hasPermission('product:edit')) && (
                        <Button onClick={handlePpListToPlatform} loading={ppListToPlatformLoading}>
                          上品至平台
                        </Button>
                      )}
                      {hasPermission('platform:create') && (
                        <Button type="primary" icon={<PlusOutlined />} onClick={handlePpCreate}>
                          新增平台商品
                        </Button>
                      )}
                    </Space>
                  </div>
                  <div ref={detailPpTableWrapperRef} style={{ flex: 1, minHeight: 0, overflow: 'hidden' }}>
                  <Table
                    className="pp-center-table"
                    dataSource={ppList.slice((detailPpPage - 1) * detailPpPageSize, detailPpPage * detailPpPageSize)}
                    rowKey="id"
                    rowSelection={{
                      selectedRowKeys: ppSelectedRowKeys,
                      onChange: (keys) => setPpSelectedRowKeys(keys),
                      preserveSelectedRowKeys: true,
                    }}
                    loading={ppLoading}
                    size="small"
                    pagination={{
                      current: detailPpPage,
                      pageSize: detailPpPageSize,
                      total: ppList.length,
                      showSizeChanger: true,
                      pageSizeOptions: ['10', '20', '50'],
                      onChange: (page, pageSize) => {
                        setDetailPpPage(page)
                        if (pageSize) setDetailPpPageSize(pageSize)
                      },
                    }}
                    scroll={{ x: 'max-content', y: detailPpScrollY }}
                    columns={[
                      {
                        title: '图片',
                        dataIndex: 'image_url',
                        key: 'image_url',
                        width: 70,
                        render: (_: any, record: PlatformProduct) => {
                          const url = record.images?.[0] || record.image_url
                          return url ? (
                            <Image
                              src={url}
                              width={40}
                              height={40}
                              style={{ objectFit: 'cover', borderRadius: 4 }}
                              preview={{ mask: false }}
                              loading="lazy"
                              placeholder={
                                <div style={{ width: 40, height: 40, background: '#f0f0f0', borderRadius: 4, display: 'flex', alignItems: 'center', justifyContent: 'center' }}>
                                  <AppstoreOutlined style={{ color: '#ccc' }} />
                                </div>
                              }
                            />
                          ) : (
                            <div style={{ width: 40, height: 40, background: '#f0f0f0', borderRadius: 4, display: 'flex', alignItems: 'center', justifyContent: 'center' }}>
                              <AppstoreOutlined style={{ color: '#ccc' }} />
                            </div>
                          )
                        },
                      },
                      { title: '平台', dataIndex: 'platform', key: 'platform', width: 100, render: (p: string) => <Tag color={platformColorMap[p] || 'default'}>{platformLabelMap[p] || p}</Tag> },
                      { title: '店铺', dataIndex: 'store_names', key: 'store_names', width: 180, render: (names: string[]) => names?.length > 0 ? <Space size={4} wrap style={{ justifyContent: 'center' }}>{names.map((n, i) => <Tag key={i} color="blue">{n}</Tag>)}</Space> : '-' },
                      { title: 'SKU', dataIndex: 'sku', key: 'sku', width: 120, ellipsis: true },
                      { title: 'ASIN', dataIndex: 'asin', key: 'asin', width: 120, ellipsis: true },
                      { title: '标题', dataIndex: 'title', key: 'title', width: 220, render: (text: string) => text || '-' },
                      { title: '亮点', dataIndex: 'highlight', key: 'highlight', width: 220, render: (text: string) => text || '-' },
                      { title: '语言/翻译', key: 'lang', width: 130, render: renderPpLangCell },
                      { title: '价格', dataIndex: 'price', key: 'price', width: 100, render: (price: number | null, row: PlatformProduct) => formatCurrencyPrice(price, row.currency) },
                      { title: '状态', dataIndex: 'status', key: 'status', width: 80, render: (s: string) => <Tag color={platformStatusColorMap[s] || 'default'}>{platformStatusLabelMap[s] || s}</Tag> },
                      { title: '是否已上传平台', dataIndex: 'is_uploaded_to_platform', key: 'is_uploaded_to_platform', width: 130, render: (v: boolean) => <Tag color={v ? 'success' : 'default'}>{v ? '是' : '否'}</Tag> },
                      { title: '是否已合并变体', dataIndex: 'is_merged_variant', key: 'is_merged_variant', width: 130, render: (v: boolean) => <Tag color={v ? 'success' : 'default'}>{v ? '是' : '否'}</Tag> },
                      {
                        title: '操作',
                        key: 'actions',
                        width: 100,
                        fixed: 'right',
                        render: (_: any, record: PlatformProduct) => {
                          const items = getPpActionMenuItems(record)
                          if (!items || items.length === 0) return null
                          return (
                            <Dropdown menu={{ items }} trigger={['click']}>
                              <Button size="small">
                                操作 <DownOutlined />
                              </Button>
                            </Dropdown>
                          )
                        },
                      },
                    ]}
                  />
                  </div>
                </div>
              )}

              {detailActiveTab === 'accessory' && (
                <div>
                  <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 16 }}>
                    <h3 style={{ margin: 0 }}>
                      {isAccessoryProduct(detailModalProduct)
                        ? '关联成品（该配件被哪些成品使用）'
                        : '配件信息（成品关联的配件）'}
                    </h3>
                    {detailEditMode && (
                      <Button type="primary" icon={<PlusOutlined />} onClick={isAccessoryProduct(detailModalProduct) ? handleAccBindingCreate : handleBindingCreate}>
                        新增
                      </Button>
                    )}
                  </div>
                  {detailEditMode ? (
                    isAccessoryProduct(detailModalProduct) ? (
                      <Table
                        dataSource={accBindingList}
                        rowKey="id"
                        loading={accBindingLoading}
                        size="small"
                        pagination={false}
                        scroll={{ x: 'max-content' }}
                        columns={[
                          { title: '成品编码', dataIndex: 'finished_code', width: 140, ellipsis: true },
                          { title: '成品名称', dataIndex: 'finished_name', width: 200, ellipsis: true },
                          { title: '数量', dataIndex: 'quantity', width: 80, render: (qty: number) => <Tag color="blue">{qty}</Tag> },
                          {
                            title: '操作', key: 'actions', width: 120,
                            render: (_: any, record: any) => (
                              <Space>
                                <Button size="small" icon={<EditOutlined />} onClick={() => handleAccBindingEdit(record)} />
                                <Popconfirm title="确定删除?" onConfirm={() => handleAccBindingDelete(record.id)}>
                                  <Button size="small" danger icon={<DeleteOutlined />} />
                                </Popconfirm>
                              </Space>
                            ),
                          },
                        ]}
                        locale={{ emptyText: '暂无关联成品，点击右上角"新增"添加' }}
                      />
                    ) : (
                      <Table
                        dataSource={bindingList}
                        rowKey="id"
                        loading={bindingLoading}
                        size="small"
                        pagination={false}
                        scroll={{ x: 'max-content' }}
                        columns={[
                          { title: '配件编码', dataIndex: 'accessory_code', width: 140, ellipsis: true },
                          { title: '配件名称', dataIndex: 'accessory_name', width: 200, ellipsis: true },
                          { title: '数量', dataIndex: 'quantity', width: 80, render: (qty: number) => <Tag color="blue">{qty}</Tag> },
                          {
                            title: '操作', key: 'actions', width: 120,
                            render: (_: any, record: any) => (
                              <Space>
                                <Button size="small" icon={<EditOutlined />} onClick={() => handleBindingEdit(record)} />
                                <Popconfirm title="确定删除?" onConfirm={() => handleBindingDelete(record.id)}>
                                  <Button size="small" danger icon={<DeleteOutlined />} />
                                </Popconfirm>
                              </Space>
                            ),
                          },
                        ]}
                        locale={{ emptyText: '暂无配件绑定，点击右上角"新增"添加' }}
                      />
                    )
                  ) : (
                    <Table
                      dataSource={detailAccessoryList}
                      rowKey="id"
                      loading={detailAccessoryLoading}
                      size="small"
                      pagination={false}
                      scroll={{ x: 'max-content' }}
                      columns={isAccessoryProduct(detailModalProduct)
                        ? [
                            { title: '产品编码', dataIndex: 'finished_code', key: 'finished_code', width: 140, ellipsis: true },
                            { title: '产品名称', dataIndex: 'finished_name', key: 'finished_name', width: 200, ellipsis: true },
                            { title: '数量', dataIndex: 'quantity', key: 'quantity', width: 80 },
                            { title: '创建时间', dataIndex: 'created_at', key: 'created_at', width: 170 },
                          ]
                        : [
                            { title: '产品编码', dataIndex: 'accessory_code', key: 'accessory_code', width: 140, ellipsis: true },
                            { title: '产品名称', dataIndex: 'accessory_name', key: 'accessory_name', width: 200, ellipsis: true },
                            { title: '数量', dataIndex: 'quantity', key: 'quantity', width: 80 },
                            { title: '创建时间', dataIndex: 'created_at', key: 'created_at', width: 170 },
                          ]}
                      locale={{ emptyText: isAccessoryProduct(detailModalProduct) ? '暂无关联成品' : '暂无配件绑定信息' }}
                    />
                  )}
                </div>
              )}

              {detailActiveTab === 'logs' && (
                <Table
                  dataSource={detailLogs}
                  rowKey="id"
                  loading={detailLogsLoading}
                  size="small"
                  scroll={{ x: 1000 }}
                  pagination={{
                    current: detailLogsPage,
                    pageSize: 10,
                    total: detailLogsTotal,
                    onChange: (page) => detailModalProduct && fetchDetailLogs(detailModalProduct, page),
                  }}
                  columns={[
                    {
                      title: '操作类型', dataIndex: 'action', key: 'action', width: 80,
                      render: (a: string) => (
                        <Tag color={a === 'create' ? 'green' : a === 'delete' ? 'red' : a === 'update' ? 'blue' : 'default'}>
                          {OPERATION_LOG_ACTION_LABELS[a] || a}
                        </Tag>
                      ),
                    },
                    {
                      title: '操作对象', dataIndex: 'target_type', key: 'target_type', width: 84,
                      render: (v: string) => (
                        <Tag color={v === 'platform_product' ? 'purple' : 'default'}>
                          {OPERATION_LOG_TARGET_LABELS[v] || v || '-'}
                        </Tag>
                      ),
                    },
                    {
                      title: '摘要', dataIndex: 'summary', key: 'summary', width: 250, ellipsis: true,
                      render: (text: string) => <Tooltip title={text}>{text || '-'}</Tooltip>,
                    },
                    {
                      title: '变更详情', key: 'changes', width: 300,
                      render: (_: any, log: any) => {
                        const changes = getOperationLogChanges(log)
                        if (changes.length === 0) return <span style={{ color: '#999' }}>-</span>
                        return (
                          <Space size={[4, 4]} wrap>
                            {changes.slice(0, 3).map(c => (
                              <Tag key={c.field} color="blue" style={{ margin: 0, maxWidth: '100%', whiteSpace: 'normal', wordBreak: 'break-all' }}>
                                {c.label}：{c.oldText} → {c.newText}
                              </Tag>
                            ))}
                            {changes.length > 3 && <Tag style={{ margin: 0 }}>+{changes.length - 3} 项</Tag>}
                          </Space>
                        )
                      },
                    },
                    { title: '操作人', dataIndex: 'username', key: 'username', width: 90 },
                    { title: '操作时间', dataIndex: 'created_at', key: 'created_at', width: 160 },
                    {
                      title: '操作', key: 'detail', width: 64, fixed: 'right' as const,
                      render: (_: any, log: any) => (
                        <Button type="link" size="small" style={{ padding: 0 }} onClick={() => setDetailLogDetail(log)}>
                          详情
                        </Button>
                      ),
                    },
                  ]}
                />
              )}
            </div>
          </div>
        )}
      </Modal>

      <Modal
        title="操作日志详情"
        open={!!detailLogDetail}
        onCancel={() => setDetailLogDetail(null)}
        footer={null}
        width={res.isMobile ? '95vw' : 860}
        zIndex={1050}
        destroyOnClose
        styles={{ body: { maxHeight: 'calc(100vh - 220px)', overflowY: 'auto' } }}
      >
        {detailLogDetail && (
          <>
            <Descriptions bordered column={2} size="small" style={{ marginBottom: 16 }}>
              <Descriptions.Item label="操作时间">{detailLogDetail.created_at || '-'}</Descriptions.Item>
              <Descriptions.Item label="操作人">{detailLogDetail.username || '-'}</Descriptions.Item>
              <Descriptions.Item label="操作类型">
                <Tag>{OPERATION_LOG_ACTION_LABELS[detailLogDetail.action] || detailLogDetail.action}</Tag>
              </Descriptions.Item>
              <Descriptions.Item label="操作对象">
                <Tag color={detailLogDetail.target_type === 'platform_product' ? 'purple' : 'default'}>
                  {OPERATION_LOG_TARGET_LABELS[detailLogDetail.target_type] || detailLogDetail.target_type || '-'}
                </Tag>
                {detailLogDetail.target_name || ''}
              </Descriptions.Item>
              <Descriptions.Item label="操作摘要" span={2}>{detailLogDetail.summary || '-'}</Descriptions.Item>
            </Descriptions>
            <div style={{ fontWeight: 600, marginBottom: 8 }}>字段变更明细</div>
            {(() => {
              const rows = getOperationLogDetailRows(detailLogDetail)
              if (rows.length === 0) {
                return <Empty description="本次操作未记录到字段级变更明细" image={Empty.PRESENTED_IMAGE_SIMPLE} />
              }
              return (
                <Table
                  size="small"
                  rowKey="field"
                  pagination={false}
                  dataSource={rows}
                  columns={[
                    { title: '字段', dataIndex: 'label', key: 'label', width: 130 },
                    {
                      title: '变更前', dataIndex: 'oldText', key: 'oldText',
                      render: (v: string) => <span style={{ whiteSpace: 'pre-wrap', wordBreak: 'break-all' }}>{v}</span>,
                    },
                    {
                      title: '变更后', dataIndex: 'newText', key: 'newText',
                      render: (v: string) => <span style={{ whiteSpace: 'pre-wrap', wordBreak: 'break-all' }}>{v}</span>,
                    },
                  ]}
                />
              )
            })()}
          </>
        )}
      </Modal>

      {/* 视频上传向导：第一步勾选产品已有视频，第二步分平台勾选 SKU（确定后按平台自动路由上传通道） */}
      <Modal
        open={videoUploadOpen}
        title={`视频上传 - ${detailModalProduct?.name || ''}`}
        width={760}
        zIndex={1010}
        okText={videoUploadStep === 1 ? '下一步' : '确定上传'}
        cancelText={videoUploadStep === 1 ? '取消' : '上一步'}
        confirmLoading={vuSubmitting}
        onOk={videoUploadStep === 1 ? handleVuNext : () => handleVuSubmit()}
        onCancel={() => {
          if (videoUploadStep === 2) {
            setVideoUploadStep(1)
            return
          }
          setVideoUploadOpen(false)
        }}
      >
        {videoUploadStep === 1 ? (
          <>
            <div style={{ marginBottom: 12 }}>勾选要上传至飞书SKU的视频（可多选）：</div>
            {(detailModalProduct?.videos?.length || 0) === 0 ? (
              <Empty description="该产品暂无视频" />
            ) : (
              <div style={{ maxHeight: 380, overflowY: 'auto' }}>
                <Checkbox.Group
                  value={vuSelectedVideos}
                  onChange={(vals) => setVuSelectedVideos(vals as string[])}
                  style={{ display: 'flex', flexDirection: 'column', gap: 12, width: '100%' }}
                >
                  {(detailModalProduct?.videos || []).map((v, i) => (
                    <Checkbox key={v} value={v}>
                      <div style={{ display: 'flex', alignItems: 'center', gap: 12 }}>
                        <video
                          src={v}
                          controls
                          preload="metadata"
                          style={{ width: 200, maxHeight: 120, borderRadius: 4, background: '#000' }}
                        />
                        <span>视频 {i + 1}</span>
                      </div>
                    </Checkbox>
                  ))}
                </Checkbox.Group>
              </div>
            )}
            <div style={{ marginTop: 8, fontSize: 12, color: '#999' }}>
              共 {(detailModalProduct?.videos || []).length} 个视频，已选 {vuSelectedVideos.length} 个
            </div>
          </>
        ) : vuSkuLoading ? (
          <div style={{ textAlign: 'center', padding: '24px 0' }}>
            <Spin />
          </div>
        ) : (
          <>
            <PlatformSkuSelector
              amazonItems={vuSkuItems}
              ozonItems={vuOzonItems}
              amazonSelected={vuSkuSelected}
              ozonSelected={vuOzonSelected}
              onAmazonChange={setVuSkuSelected}
              onOzonChange={setVuOzonSelected}
              amazonConfigured={vuAmazonConfigured}
            />
            <div style={{ marginTop: 8, fontSize: 12, color: '#999' }}>
              已选 {vuSelectedVideos.length} 个视频 × {vuSkuSelected.length + vuOzonSelected.length} 个 SKU；
              Amazon 写入飞书记录由 RPA 上传，Ozon 通过 Seller API 直传（异步审核）
            </div>
          </>
        )}
      </Modal>

      <Modal
        title="导入预览"
        open={importPreviewOpen}
        onCancel={() => {
          setImportPreviewOpen(false)
          setImportPreviewRecordId(null)
        }}
        width={res.isMobile ? '95vw' : (importPreviewData.platform_products.length > 0 ? 1200 : 900)}
        footer={[
          <Button key="cancel" onClick={() => {
            setImportPreviewOpen(false)
            setImportPreviewRecordId(null)
          }}>取消</Button>,
          <Button key="confirm" type="primary" loading={importing} onClick={handleConfirmImport}>
            确认导入
          </Button>,
        ]}
      >
        {importPreviewData.products.length > 0 && (
          <>
            <Divider orientation="left" plain>产品 (共 {importPreviewData.products.length} 条)</Divider>
            <Table
              dataSource={importPreviewData.products}
              rowKey={(_, idx) => `product-${idx}`}
              size="small"
              scroll={{ y: 300 }}
              pagination={{ pageSize: 50, showSizeChanger: false, showQuickJumper: true, showTotal: (t) => `共 ${t} 条`, size: 'small' }}
              columns={[
                { title: '产品编码', dataIndex: 'product_code', width: 120 },
                { title: '产品名称', dataIndex: 'name', width: 200 },
                { title: '分类', dataIndex: 'category', width: 100, render: (v: string) => v || '-' },
                { title: '父体编码', dataIndex: 'parent_code', width: 110, render: (v: string) => v || '-' },
                { title: '父标题', dataIndex: 'parent_title', width: 140, render: (v: string) => v || '-' },
                { title: '类目', dataIndex: 'product_category', width: 100, render: (v: string) => v || '-' },
                { title: '品牌', dataIndex: 'brand', width: 100, render: (v: string) => v || '-' },
                { title: '采购价', dataIndex: 'purchase_price', width: 100, render: (v: number) => v != null ? `¥${v.toFixed(2)}` : '-' },
                { title: '建议售价', dataIndex: 'sale_price', width: 100, render: (v: number) => v != null ? `¥${v.toFixed(2)}` : '-' },
              ]}
            />
          </>
        )}
        {importPreviewData.platform_products.length > 0 && (
          <>
            <Divider orientation="left" plain style={{ marginTop: importPreviewData.products.length > 0 ? 24 : 0 }}>平台商品 (共 {importPreviewData.platform_products.length} 条)</Divider>
            <Table
              dataSource={importPreviewData.platform_products}
              rowKey={(_, idx) => `platform-${idx}`}
              size="small"
              scroll={{ y: 300 }}
              pagination={{ pageSize: 50, showSizeChanger: false, showQuickJumper: true, showTotal: (t) => `共 ${t} 条`, size: 'small' }}
              columns={[
                { title: '产品编码', dataIndex: 'product_code', width: 120 },
                { title: '品名', dataIndex: 'product_name', width: 150, render: (v: string) => v || '-' },
                { title: '平台', dataIndex: 'platform', width: 100, render: (v: string) => <Tag color={platformColorMap[v] || 'default'}>{platformLabelMap[v] || v}</Tag> },
                { title: '店铺', dataIndex: 'store_with_site_raw', width: 180, render: (v: string) => v || '-' },
                { title: 'SKU', dataIndex: 'sku', width: 120, render: (v: string) => v || '-' },
                { title: '标题', dataIndex: 'title', width: 200, render: (v: string) => v || '-' },
                { title: '售价', dataIndex: 'price', width: 100, render: (v: number, record: any) => formatCurrencyPrice(v, record.currency) },
                { title: '状态', dataIndex: 'status', width: 80, render: (v: string) => (
                  <Tag color={platformStatusColorMap[v] || 'default'}>{platformStatusLabelMap[v] || v}</Tag>
                )},
              ]}
            />
          </>
        )}
        {importErrors.length > 0 && (
          <>
            <Divider orientation="left" plain style={{ marginTop: 24, color: '#ff4d4f' }}>
              错误详情 ({importErrors.length} 条)
            </Divider>
            <div style={{
              maxHeight: 200,
              overflowY: 'auto',
              backgroundColor: '#fff1f0',
              padding: 12,
              border: '1px solid #ffccc7',
              borderRadius: 4,
            }}>
              {importErrors.map((err, idx) => (
                <div key={idx} style={{ color: '#cf1322', fontSize: 13, marginBottom: 4 }}>
                  • {err}
                </div>
              ))}
            </div>
          </>
        )}
      </Modal>

      <Modal
        title="数据缺失补齐"
        open={dataFixOpen}
        onCancel={() => { setDataFixOpen(false); setDataFixEditingId(null) }}
        width={res.isMobile ? '95vw' : 1100}
        footer={null}
        styles={{ body: { maxHeight: 'calc(100vh - 240px)', overflowY: 'auto' } }}
      >
        <div style={{ marginBottom: 12, display: 'flex', gap: 8, flexWrap: 'wrap', alignItems: 'center' }}>
          <Select
            value={dataFixIssue}
            style={{ width: 170 }}
            onChange={(v) => { setDataFixIssue(v); setDataFixPage(1); fetchDataFix(1, v, dataFixKeyword) }}
            options={[
              { label: '全部问题', value: 'all' },
              { label: '未绑配件（成品）', value: 'missing_accessory' },
              { label: '未填采购价', value: 'missing_price' },
              { label: '未填尺寸', value: 'missing_size' },
            ]}
          />
          <Input.Search
            allowClear
            placeholder="搜索编码/名称"
            style={{ width: 220 }}
            onSearch={(v) => { setDataFixKeyword(v); setDataFixPage(1); fetchDataFix(1, dataFixIssue, v) }}
          />
          <span style={{ color: '#999', fontSize: 13 }}>共 {dataFixTotal} 条</span>
        </div>
        <div style={{ marginBottom: 8, color: '#999' }}>
          以下产品存在数据缺失，点击"编辑"进入产品编辑页补充
        </div>
        <Table
          dataSource={dataFixProducts}
          rowKey="id"
          size="small"
          loading={dataFixLoading}
          scroll={{ x: res.isMobile ? true : false }}
          pagination={{
            current: dataFixPage,
            pageSize: dataFixPageSize,
            total: dataFixTotal,
            showSizeChanger: true,
            pageSizeOptions: [10, 20, 50, 100],
            showTotal: (t) => `共 ${t} 条`,
            onChange: (p, ps) => fetchDataFix(p, dataFixIssue, dataFixKeyword, ps),
          }}
          columns={[
            { title: '产品编码', dataIndex: 'product_code', width: 130 },
            { title: '产品名称', dataIndex: 'name', width: 220, ellipsis: true },
            { title: '类型', width: 80, align: 'center' as const,
              render: (_: any, record: any) => (
                record.product_type?.includes('finished') ? <Tag color="blue">成品</Tag> : <Tag color="green">配件</Tag>
              )
            },
            { title: '缺失项', width: 230,
              render: (_: any, record: any) => (
                <Space size={4} wrap>
                  {!record.has_accessory && record.product_type?.includes('finished') && <Tag color="red">未绑配件</Tag>}
                  {record.purchase_price == null && <Tag color="red">采购价</Tag>}
                  {record.weight == null && <Tag color="orange">重量</Tag>}
                  {record.length == null && <Tag color="orange">长</Tag>}
                  {record.width == null && <Tag color="orange">宽</Tag>}
                  {record.height == null && <Tag color="orange">高</Tag>}
                </Space>
              )
            },
            { title: '操作', width: 90, align: 'center' as const,
              render: (_: any, record: any) => (
                <Button
                  type="link"
                  size="small"
                  icon={<EditOutlined />}
                  onClick={() => handleDataFixEdit(record)}
                >
                  编辑
                </Button>
              )
            },
          ]}
        />
      </Modal>

      {/* 成品配件绑定管理 */}
      <Drawer
        title={`配件绑定 - ${bindingProduct?.name || ''}`}
        open={bindingDrawerOpen}
        onClose={() => setBindingDrawerOpen(false)}
        width={700}
        extra={
          <Button type="primary" icon={<PlusOutlined />} onClick={handleBindingCreate}>
            新增绑定
          </Button>
        }
      >
        <Table
          dataSource={bindingList}
          rowKey="id"
          loading={bindingLoading}
          size="small"
          pagination={false}
          scroll={{ x: res.isMobile ? true : false }}
          columns={[
            { title: '配件名称', dataIndex: 'accessory_name', width: 200 },
            { title: '配件编码', dataIndex: 'accessory_code', width: 130 },
            { title: '数量', dataIndex: 'quantity', width: 80,
              render: (qty: number) => <Tag color="blue">{qty}</Tag>
            },
            {
              title: '操作',
              key: 'actions',
              width: 150,
              render: (_: any, record: any) => (
                <Space>
                  <Button size="small" icon={<EditOutlined />} onClick={() => handleBindingEdit(record)} />
                  <Popconfirm title="确定删除?" onConfirm={() => handleBindingDelete(record.id)}>
                    <Button size="small" danger icon={<DeleteOutlined />} />
                  </Popconfirm>
                </Space>
              ),
            },
          ]}
          locale={{ emptyText: '暂无配件绑定，点击右上角"新增绑定"添加' }}
        />
      </Drawer>

      <Modal
        title={bindingEditingItem ? '编辑绑定' : '新增绑定'}
        open={bindingModalOpen}
        onOk={handleBindingSubmit}
        onCancel={() => {
          bindingForm.resetFields()
          setBindingEditingItem(null)
          setBindingModalOpen(false)
          // 清空搜索状态
          setAccSearchText('')
          if (accSearchTimeoutRef.current) {
            clearTimeout(accSearchTimeoutRef.current)
          }
        }}
        width={res.isMobile ? '95vw' : 500}
      >
        <Form form={bindingForm} layout="vertical">
          <Form.Item
            name="accessory_product_id"
            label="配件产品"
            rules={[{ required: true, message: '请选择配件产品' }]}
          >
            <Select
              placeholder="请选择配件产品"
              showSearch
              disabled={!!bindingEditingItem}
              filterOption={false}
              onSearch={handleAccSearch}
              onPopupScroll={(e) => {
                const target = e.target as HTMLDivElement
                // 滚动到底部时加载更多
                if (target.scrollTop + target.clientHeight === target.scrollHeight) {
                  loadMoreAccessories()
                }
              }}
              dropdownRender={(menu) => (
                <>
                  {menu}
                  {accLoadingMore && (
                    <div style={{ padding: '8px', textAlign: 'center' }}>
                      <Spin size="small" />
                    </div>
                  )}
                </>
              )}
              options={allAccessories
                .filter(p => p.id !== bindingProduct?.id)
                .map(p => ({
                  label: `[${p.product_code}] ${p.name}`,
                  value: p.id,
                }))}
            />
          </Form.Item>
          <Form.Item
            name="quantity"
            label="配件数量"
            rules={[{ required: true, message: '请输入配件数量' }]}
            initialValue={1}
          >
            <InputNumber min={1} style={{ width: '100%' }} placeholder="请输入出库时自动扣除的配件数量" />
          </Form.Item>
        </Form>
      </Modal>

      {/* 配件绑定成品管理（反向查看） */}
      <Drawer
        title={`绑定成品 - ${accBindingProduct?.name || ''}`}
        open={accBindingDrawerOpen}
        onClose={() => setAccBindingDrawerOpen(false)}
        width={700}
        extra={
          <Button type="primary" icon={<PlusOutlined />} onClick={handleAccBindingCreate}>
            新增绑定
          </Button>
        }
      >
        <Table
          dataSource={accBindingList}
          rowKey="id"
          loading={accBindingLoading}
          size="small"
          pagination={false}
          scroll={{ x: res.isMobile ? true : false }}
          columns={[
            { title: '成品名称', dataIndex: 'finished_name', width: 200 },
            { title: '成品编码', dataIndex: 'finished_code', width: 130 },
            { title: '数量', dataIndex: 'quantity', width: 80,
              render: (qty: number) => <Tag color="blue">{qty}</Tag>
            },
            {
              title: '操作',
              key: 'actions',
              width: 150,
              render: (_: any, record: any) => (
                <Space>
                  <Button size="small" icon={<EditOutlined />} onClick={() => handleAccBindingEdit(record)} />
                  <Popconfirm title="确定删除?" onConfirm={() => handleAccBindingDelete(record.id)}>
                    <Button size="small" danger icon={<DeleteOutlined />} />
                  </Popconfirm>
                </Space>
              ),
            },
          ]}
          locale={{ emptyText: '暂无绑定成品，点击右上角"新增绑定"添加' }}
        />
      </Drawer>

      <Modal
        title={accBindingEditingItem ? '编辑绑定' : '新增绑定'}
        open={accBindingModalOpen}
        onOk={handleAccBindingSubmit}
        onCancel={() => {
          accBindingForm.resetFields()
          setAccBindingEditingItem(null)
          setAccBindingModalOpen(false)
          // 清空搜索状态
          setFinishedSearchText('')
          if (finishedSearchTimeoutRef.current) {
            clearTimeout(finishedSearchTimeoutRef.current)
          }
        }}
        width={res.isMobile ? '95vw' : 500}
      >
        <Form form={accBindingForm} layout="vertical">
          <Form.Item
            name="finished_product_id"
            label="成品产品"
            rules={[{ required: true, message: '请选择成品产品' }]}
          >
            <Select
              placeholder="请选择成品产品"
              showSearch
              disabled={!!accBindingEditingItem}
              filterOption={false}
              onSearch={handleFinishedSearch}
              onPopupScroll={(e) => {
                const target = e.target as HTMLDivElement
                if (target.scrollTop + target.clientHeight === target.scrollHeight) {
                  loadMoreFinishedProducts()
                }
              }}
              dropdownRender={(menu) => (
                <>
                  {menu}
                  {finishedLoadingMore && (
                    <div style={{ padding: '8px', textAlign: 'center' }}>
                      <Spin size="small" />
                    </div>
                  )}
                </>
              )}
              options={allFinishedProducts
                .filter(p => p.id !== accBindingProduct?.id)
                .map(p => ({
                  label: `[${p.product_code}] ${p.name}`,
                  value: p.id,
                }))}
            />
          </Form.Item>
          <Form.Item
            name="quantity"
            label="配件数量"
            rules={[{ required: true, message: '请输入配件数量' }]}
            initialValue={1}
          >
            <InputNumber min={1} style={{ width: '100%' }} placeholder="请输入出库时自动扣除的配件数量" />
          </Form.Item>
        </Form>
      </Modal>

      {/* 同步领星信息（预览差异） */}
      <Modal
        title="同步领星信息（预览确认）"
        open={lingxingInfoPreviewOpen}
        onCancel={() => setLingxingInfoPreviewOpen(false)}
        footer={
          <Space>
            <Button onClick={() => setLingxingInfoPreviewOpen(false)}>取消</Button>
            <Button
              type="primary"
              onClick={handleExecuteLingxingInfoSync}
              disabled={lingxingInfoSelectedKeys.length === 0}
            >
              执行同步（{lingxingInfoSelectedKeys.length} 行）
            </Button>
          </Space>
        }
        width={1200}
        centered
        styles={{ body: { maxHeight: 'calc(100vh - 200px)', overflowY: 'auto' } }}
      >
        {lingxingInfoPreviewResult && (
          <>
            <Descriptions column={4} size="small" bordered style={{ marginBottom: 12 }}>
              <Descriptions.Item label="勾选产品">{lingxingInfoPreviewProductIds.length}</Descriptions.Item>
              <Descriptions.Item label="Amazon 平台行">{lingxingInfoPreviewResult.rows_total ?? 0}</Descriptions.Item>
              <Descriptions.Item label="有变更行">{lingxingInfoPreviewResult.rows_changed ?? 0}</Descriptions.Item>
              <Descriptions.Item label="无变更行">{lingxingInfoPreviewResult.rows_unchanged ?? 0}</Descriptions.Item>
              <Descriptions.Item label="待覆盖字段">{lingxingInfoPreviewResult.fields_overwritten ?? 0}</Descriptions.Item>
              <Descriptions.Item label="待补全字段">{lingxingInfoPreviewResult.fields_filled ?? 0}</Descriptions.Item>
              <Descriptions.Item label="领星未匹配行">{lingxingInfoPreviewResult.rows_no_data ?? 0}</Descriptions.Item>
              <Descriptions.Item label="店铺未匹配行">{lingxingInfoPreviewResult.rows_unmatched_store ?? 0}</Descriptions.Item>
              <Descriptions.Item label="已删除Listing行">{lingxingInfoPreviewResult.rows_deleted_listing ?? 0}</Descriptions.Item>
            </Descriptions>
            <div style={{ marginBottom: 8, color: '#666', fontSize: 12 }}>
              规则：本地为空且领星有值 → 补全；两边都有值且不一致 → 领星覆盖本地；本地有值而领星为空 → 保留本地。仅更新已有 Amazon 平台行，不新增。展开行可查看各字段的本地原值与领星新值。标题/亮点：领星标题若为「标题 | 亮点」合并串会自动拆分（前标题、后亮点），亮点优先取领星独立字段 title_differentiation。
            </div>
            <Space style={{ marginBottom: 8 }} wrap>
              <Input
                allowClear
                placeholder="搜索产品编码/品名/SKU/店铺"
                value={lingxingInfoPreviewSearch}
                onChange={(e) => setLingxingInfoPreviewSearch(e.target.value)}
                style={{ width: 260 }}
              />
              <Select
                value={lingxingInfoPreviewFilter}
                onChange={setLingxingInfoPreviewFilter}
                style={{ width: 170 }}
                options={[
                  { label: '全部变更', value: 'all' },
                  { label: '含覆盖字段', value: 'overwrite' },
                  { label: '仅补全（无覆盖）', value: 'fill_only' },
                ]}
              />
              <span style={{ color: '#666' }}>
                已选 {lingxingInfoSelectedKeys.length} 行，当前筛选 {lingxingInfoPreviewRows.length} 行
              </span>
            </Space>
            <Table
              size="small"
              rowKey="row_key"
              dataSource={lingxingInfoPreviewRows}
              rowSelection={{
                selectedRowKeys: lingxingInfoSelectedKeys,
                onChange: (keys) => setLingxingInfoSelectedKeys(keys as string[]),
                preserveSelectedRowKeys: true,
                columnTitle: (
                  <Checkbox
                    checked={lingxingInfoAllSelected}
                    indeterminate={!lingxingInfoAllSelected && lingxingInfoSomeSelected}
                    onChange={(e) => {
                      const filteredKeys = lingxingInfoPreviewRows.map((r: any) => r.row_key)
                      if (e.target.checked) {
                        setLingxingInfoSelectedKeys(Array.from(new Set([...lingxingInfoSelectedKeys, ...filteredKeys])))
                      } else {
                        const removeSet = new Set(filteredKeys)
                        setLingxingInfoSelectedKeys(lingxingInfoSelectedKeys.filter((k) => !removeSet.has(k)))
                      }
                    }}
                  />
                ),
              }}
              pagination={{
                defaultPageSize: 10,
                showSizeChanger: true,
                pageSizeOptions: ['10', '20', '50'],
                showTotal: (total) => `共 ${total} 行`,
              }}
              scroll={{ x: 1100 }}
              expandable={{
                expandedRowRender: (record: any) => (
                  <Table
                    size="small"
                    pagination={false}
                    rowKey="field"
                    dataSource={Object.entries(record.changes || {}).map(([field, c]: any) => ({ field, ...c }))}
                    columns={[
                      { title: '字段', dataIndex: 'field', width: 110, render: (f: string) => lingxingInfoFieldLabels[f] || f },
                      {
                        title: '动作',
                        dataIndex: 'action',
                        width: 80,
                        render: (v: string) => (v === 'overwrite' ? <Tag color="orange">覆盖</Tag> : <Tag color="blue">补全</Tag>),
                      },
                      {
                        title: '本地原值',
                        dataIndex: 'old',
                        width: 360,
                        render: (v: any, rec: any) => (
                          <div style={{ whiteSpace: 'pre-wrap', wordBreak: 'break-word', maxHeight: 100, overflow: 'auto' }}>
                            {formatLingxingInfoValue(rec.field, v)}
                          </div>
                        ),
                      },
                      {
                        title: '领星新值',
                        dataIndex: 'new',
                        width: 360,
                        render: (v: any, rec: any) => (
                          <div style={{ whiteSpace: 'pre-wrap', wordBreak: 'break-word', maxHeight: 100, overflow: 'auto' }}>
                            {formatLingxingInfoValue(rec.field, v)}
                          </div>
                        ),
                      },
                    ]}
                  />
                ),
              }}
              columns={[
                {
                  title: '产品',
                  dataIndex: 'product_code',
                  width: 220,
                  render: (v: string, r: any) => (
                    <div>
                      <div style={{ fontWeight: 500 }}>{v || '-'}</div>
                      <div style={{ color: '#666', fontSize: 12 }}>{r.product_name || '-'}</div>
                    </div>
                  ),
                },
                {
                  title: '店铺（数据来源）',
                  dataIndex: 'source_store_name',
                  width: 180,
                  render: (v: string, r: any) => (
                    <Tooltip title={(r.store_names || []).join('、')}>
                      <span>{v || '-'}</span>
                      {(r.store_names || []).length > 1 && <Tag style={{ marginLeft: 4 }}>共{(r.store_names || []).length}店</Tag>}
                    </Tooltip>
                  ),
                },
                { title: 'SKU', dataIndex: 'sku', width: 140 },
                {
                  title: '变更摘要',
                  dataIndex: 'changes',
                  render: (_: any, r: any) => {
                    const entries = Object.entries(r.changes || {}) as [string, any][]
                    return (
                      <Space size={[4, 4]} wrap>
                        {entries.map(([field, c]) => (
                          <Tag key={field} color={c.action === 'overwrite' ? 'orange' : 'blue'}>
                            {c.action === 'overwrite' ? '覆盖' : '补全'}·{lingxingInfoFieldLabels[field] || field}
                          </Tag>
                        ))}
                      </Space>
                    )
                  },
                },
              ]}
            />
            {lingxingInfoPreviewResult.errors?.length > 0 && (
              <div style={{ marginTop: 10, color: '#d4380d' }}>
                查询异常 {lingxingInfoPreviewResult.errors.length} 条：
                {lingxingInfoPreviewResult.errors.slice(0, 3).join('；')}
              </div>
            )}
            <div style={{ marginTop: 10, color: '#888', fontSize: 12 }}>
              成本价取自领星本地产品「采购成本 cg_price」（人民币原值）；预览会调用领星接口查询，不写库。
            </div>
          </>
        )}
      </Modal>

      {/* 同步领星信息结果（含撤回入口） */}
      <Modal
        title="同步领星信息结果"
        open={lingxingInfoResultOpen}
        onCancel={() => setLingxingInfoResultOpen(false)}
        footer={
          <Space>
            <Button onClick={() => { setLingxingInfoResultOpen(false); openPlatformHistory() }}>
              同步记录
            </Button>
            <Button
              danger
              loading={!!platformRollbackLoading}
              disabled={!lingxingInfoResult?.batch_id || !lingxingInfoResult?.rows_updated}
              onClick={() => lingxingInfoResult?.batch_id && handleRollbackBatch(lingxingInfoResult.batch_id)}
            >
              撤回本次同步
            </Button>
            <Button type="primary" onClick={() => setLingxingInfoResultOpen(false)}>关闭</Button>
          </Space>
        }
      >
        {lingxingInfoResult && (
          <>
            <Descriptions column={2} size="small" bordered>
              <Descriptions.Item label="批次">{lingxingInfoResult.batch_id || '-'}</Descriptions.Item>
              <Descriptions.Item label="更新平台商品行">{lingxingInfoResult.rows_updated ?? 0}</Descriptions.Item>
              <Descriptions.Item label="领星覆盖字段">{lingxingInfoResult.fields_overwritten ?? 0}</Descriptions.Item>
              <Descriptions.Item label="领星补全字段">{lingxingInfoResult.fields_filled ?? 0}</Descriptions.Item>
              <Descriptions.Item label="无变更行">{lingxingInfoResult.rows_unchanged ?? 0}</Descriptions.Item>
              <Descriptions.Item label="领星未匹配行">{lingxingInfoResult.rows_no_data ?? 0}</Descriptions.Item>
              <Descriptions.Item label="店铺未匹配行">{lingxingInfoResult.rows_unmatched_store ?? 0}</Descriptions.Item>
              <Descriptions.Item label="已删除Listing行">{lingxingInfoResult.rows_deleted_listing ?? 0}</Descriptions.Item>
              <Descriptions.Item label="领星接口调用">{lingxingInfoResult.lingxing_calls ?? 0}</Descriptions.Item>
            </Descriptions>
            {lingxingInfoResult.errors?.length > 0 && (
              <div style={{ marginTop: 10, color: '#d4380d' }}>
                查询异常 {lingxingInfoResult.errors.length} 条：
                {lingxingInfoResult.errors.slice(0, 3).join('；')}
              </div>
            )}
            <div style={{ marginTop: 12, color: '#888', fontSize: 12 }}>
              本次操作已留档，可在「同步记录」里按批次撤回（会恢复被覆盖字段的旧值）。
            </div>
          </>
        )}
      </Modal>

      {/* 同步预览结果（dry-run，不写库） */}
      <Modal
        title="同步产品/信息（预览确认）"
        open={platformPreviewOpen}
        onCancel={() => setPlatformPreviewOpen(false)}
        footer={
          <Space>
            <Button onClick={() => setPlatformPreviewOpen(false)}>取消</Button>
            <Button
              type="primary"
              onClick={handleExecutePlatformSync}
              disabled={platformPreviewSelectedKeys.length === 0}
            >
              执行同步（{platformPreviewSelectedKeys.length} 行）
            </Button>
          </Space>
        }
        width={1100}
        centered
        styles={{ body: { height: 'calc(100vh - 160px)', display: 'flex', flexDirection: 'column', overflow: 'hidden' } }}
      >
        {platformPreviewResult && (
          <>
            <Descriptions
              column={3}
              size="small"
              bordered
              style={{ marginBottom: 16, flexShrink: 0 }}
            >
              <Descriptions.Item label="快照日期">{platformPreviewResult.snapshot_date || '-'}</Descriptions.Item>
              <Descriptions.Item label="未收录行数">{platformPreviewResult.uncovered_total ?? 0}</Descriptions.Item>
              <Descriptions.Item label="本次处理行数">{platformPreviewResult.candidate_rows ?? 0}</Descriptions.Item>
              <Descriptions.Item label="展开平台行数">{(platformPreviewResult.rows || []).length}</Descriptions.Item>
              <Descriptions.Item label="将新建产品">{platformPreviewResult.products_created ?? 0}</Descriptions.Item>
              <Descriptions.Item label="将新增平台信息">{platformPreviewResult.platform_created ?? 0}</Descriptions.Item>
              <Descriptions.Item label="将补全平台信息">{platformPreviewResult.platform_updated ?? 0}</Descriptions.Item>
              <Descriptions.Item label="品名歧义跳过">{platformPreviewResult.skipped_ambiguous ?? 0}</Descriptions.Item>
              <Descriptions.Item label="同名多产品跳过">{platformPreviewResult.skipped_multi_name ?? 0}</Descriptions.Item>
              <Descriptions.Item label="无品名/无SKU/无店铺跳过">
                {(platformPreviewResult.skipped_no_name || 0)
                  + (platformPreviewResult.skipped_no_sku || 0)
                  + (platformPreviewResult.skipped_no_store || 0)}
              </Descriptions.Item>
              <Descriptions.Item label="领星命中">{platformPreviewResult.lingxing_hits ?? 0}</Descriptions.Item>
            </Descriptions>
            <div style={{ marginBottom: 8, color: '#666', fontSize: 12, flexShrink: 0 }}>
              勾选需要处理的行；执行时会按行首「动作」处理。可跨页全选或取消全选。
            </div>
            <Space style={{ marginBottom: 8, flexShrink: 0 }} wrap>
              <Input
                allowClear
                placeholder="搜索品名/SKU/ASIN"
                value={platformPreviewSearch}
                onChange={(e) => setPlatformPreviewSearch(e.target.value)}
                style={{ width: 220 }}
              />
              <Select
                value={platformPreviewAction}
                onChange={setPlatformPreviewAction}
                style={{ width: 150 }}
                options={[
                  { label: '全部动作', value: 'all' },
                  { label: '新建产品+平台行', value: 'create_product' },
                  { label: '新增平台行', value: 'create' },
                  { label: '补全平台行', value: 'update' },
                  { label: '无需变更', value: 'unchanged' },
                ]}
              />
              <span style={{ color: '#666' }}>
                已选 {platformPreviewSelectedKeys.length} 行（其中将新建产品 {selectedNewProductCount} 个），当前筛选 {platformPreviewRows.length} 行
              </span>
            </Space>
            <div ref={previewTableWrapperRef} style={{ flex: 1, minHeight: 0, overflow: 'hidden' }}>
              <Table
                size="small"
                rowKey="row_key"
                dataSource={platformPreviewRows}
                rowSelection={{
                  selectedRowKeys: platformPreviewSelectedKeys,
                  onChange: (keys) => setPlatformPreviewSelectedKeys(keys as string[]),
                  preserveSelectedRowKeys: true,
                  columnTitle: (
                    <Checkbox
                      checked={previewAllSelected}
                      indeterminate={!previewAllSelected && previewSomeSelected}
                      onChange={(e) => {
                        const filteredKeys = platformPreviewRows.map((r: any) => r.row_key)
                        if (e.target.checked) {
                          setPlatformPreviewSelectedKeys(
                            Array.from(new Set([...platformPreviewSelectedKeys, ...filteredKeys]))
                          )
                        } else {
                          const removeSet = new Set(filteredKeys)
                          setPlatformPreviewSelectedKeys(
                            platformPreviewSelectedKeys.filter((k) => !removeSet.has(k))
                          )
                        }
                      }}
                    />
                  ),
                }}
                pagination={{
                  defaultPageSize: 20,
                  showSizeChanger: true,
                  pageSizeOptions: ['20', '50', '100'],
                  showTotal: (total) => `共 ${total} 行`,
                }}
                scroll={{ x: 1400, y: previewTableScrollY }}
                columns={[
                {
                  title: '动作',
                  dataIndex: 'action',
                  width: 130,
                  render: (v: string) => ({
                    create: '新增平台行',
                    update: '补全平台行',
                    unchanged: '无需变更',
                    create_product: '新建产品+平台行',
                  }[v] || v),
                },
                { title: '品名', dataIndex: 'product_name', width: 180, ellipsis: true },
                { title: 'SKU', dataIndex: 'sku', width: 120 },
                { title: 'ASIN', dataIndex: 'asin', width: 110 },
                {
                  title: '店铺',
                  dataIndex: 'store_names',
                  width: 220,
                  render: (v: string[], r: any) => {
                    if (v?.length) return v.join('、')
                    return (r.store_ids || []).map((id: number) => {
                      const store = stores.find((s: any) => s.id === id)
                      return store?.inventory_name || store?.name || `店铺ID:${id}`
                    }).join('、')
                  },
                },
                { title: '标题', dataIndex: 'title', width: 320, ellipsis: true },
                { title: '币种', dataIndex: 'currency', width: 70 },
                { title: '价格', dataIndex: 'price', width: 80 },
                {
                  title: '状态',
                  dataIndex: 'status',
                  width: 80,
                  render: (v: string) => (v === 'on_sale' ? '在售' : '停售'),
                },
              ]}
              />
            </div>
            {platformPreviewResult.errors?.length > 0 && (
              <div style={{ marginTop: 12, color: '#d4380d', flexShrink: 0 }}>
                查询失败 {platformPreviewResult.errors.length} 条：{platformPreviewResult.errors.slice(0, 3).join('；')}
              </div>
            )}
            <div style={{ marginTop: 12, color: '#888', fontSize: 12, flexShrink: 0 }}>
              预览不调用领星、不写库；可搜索/筛选并勾选需要处理的行，再点「执行同步」。价格/币种/图片等字段会在同步时从领星补全。
            </div>
          </>
        )}
      </Modal>

      {/* 同步结果（含撤回入口） */}
      <Modal
        title="同步结果"
        open={platformSyncResultOpen}
        onCancel={() => setPlatformSyncResultOpen(false)}
        footer={
          <Space>
            <Button onClick={() => { setPlatformSyncResultOpen(false); openPlatformHistory() }}>
              同步记录
            </Button>
            <Button
              danger
              loading={!!platformRollbackLoading}
              disabled={!platformSyncResult?.batch_id
                || (!platformSyncResult?.products_created
                  && !platformSyncResult?.platform_created
                  && !platformSyncResult?.platform_updated)}
              onClick={() => platformSyncResult?.batch_id && handleRollbackBatch(platformSyncResult.batch_id)}
            >
              撤回本次同步
            </Button>
            <Button type="primary" onClick={() => setPlatformSyncResultOpen(false)}>关闭</Button>
          </Space>
        }
      >
        {platformSyncResult && (
          <>
            <Descriptions column={2} size="small" bordered>
              <Descriptions.Item label="批次">{platformSyncResult.batch_id || '-'}</Descriptions.Item>
              <Descriptions.Item label="新建产品">{platformSyncResult.products_created ?? 0}</Descriptions.Item>
              <Descriptions.Item label="产品回填图片">{platformSyncResult.product_images_synced ?? 0}</Descriptions.Item>
              <Descriptions.Item label="新增平台信息">{platformSyncResult.platform_created ?? 0}</Descriptions.Item>
              <Descriptions.Item label="补全平台信息">{platformSyncResult.platform_updated ?? 0}</Descriptions.Item>
              <Descriptions.Item label="品名歧义跳过">{platformSyncResult.skipped_ambiguous ?? 0}</Descriptions.Item>
              <Descriptions.Item label="同名多产品跳过">{platformSyncResult.skipped_multi_name ?? 0}</Descriptions.Item>
              <Descriptions.Item label="领星命中">{platformSyncResult.lingxing_hits ?? 0}</Descriptions.Item>
            </Descriptions>
            <div style={{ marginTop: 12, color: '#888', fontSize: 12 }}>
              本次操作已留档，可在「同步记录」里按批次撤回。
            </div>
          </>
        )}
      </Modal>

      {/* 同步记录 / 撤回 */}
      <Modal
        title="同步记录"
        open={platformHistoryOpen}
        onCancel={() => setPlatformHistoryOpen(false)}
        footer={<Button onClick={() => setPlatformHistoryOpen(false)}>关闭</Button>}
        width={900}
      >
        <Table
          size="small"
          rowKey="batch_id"
          loading={platformHistoryLoading}
          dataSource={platformHistory}
          pagination={false}
          scroll={{ y: 420 }}
          columns={[
            { title: '批次', dataIndex: 'batch_id', width: 150, render: (v: string) => <span title={v}>{v || '-'}</span> },
            { title: '时间', dataIndex: 'created_at', width: 160 },
            { title: '操作人', dataIndex: 'operator_name', width: 100 },
            { title: '新增产品', dataIndex: 'products_created', width: 90 },
            { title: '新增平台', dataIndex: 'platforms_created', width: 90 },
            { title: '补全平台', dataIndex: 'platforms_updated', width: 90 },
            {
              title: '状态',
              dataIndex: 'reverted',
              width: 90,
              render: (v: boolean) => (v ? <Tag>已撤回</Tag> : <Tag color="success">可撤回</Tag>),
            },
            {
              title: '操作',
              width: 90,
              render: (_: any, r: any) => (r.reverted ? null : (
                <Button
                  type="link"
                  danger
                  size="small"
                  loading={platformRollbackLoading === r.batch_id}
                  onClick={() => handleRollbackBatch(r.batch_id)}
                >
                  撤回
                </Button>
              )),
            },
          ]}
        />
      </Modal>

    </div>
  )
}

export default ProductManagement
