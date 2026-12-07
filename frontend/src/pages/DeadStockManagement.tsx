import React, { useState, useEffect, useCallback, useMemo, useRef } from 'react'
import { Card, Table, Button, Modal, message, Space, Tag, InputNumber, Checkbox, Empty, Input, Select, DatePicker, Pagination } from 'antd'
import { DownloadOutlined, UploadOutlined, CheckCircleOutlined, WarningOutlined, SearchOutlined, ExclamationCircleFilled } from '@ant-design/icons'
import dayjs, { Dayjs } from 'dayjs'
import { inventoryCountApi } from '../api'
import { useResponsive } from '../hooks/useResponsive'
import { useAuth } from '../contexts/AuthContext'

interface UnallocatedItem {
  id: number
  product_name: string
  quantity: number
  warehouse: string
  notes: string
  created_at: string
  updated_at: string
}

interface BoundProduct {
  id: number
  product_code: string
  name: string
  product_type: 'finished' | 'accessory'
  local_quantity: number
}

interface RelatedProduct {
  id: number
  product_code: string
  name: string
  local_quantity: number
  local_warehouse: string
  product_type: 'finished' | 'accessory'
  bound_products: BoundProduct[]
}

/** 一次分配的条目：主行产品或展开面板里的绑定产品 */
interface AllocationDraft {
  productId: number
  label: string
  quantity: number
}

const TypeTag: React.FC<{ type: string }> = ({ type }) =>
  type === 'accessory' ? <Tag color="blue">配件</Tag> : <Tag color="purple">成品</Tag>

const DeadStockManagement: React.FC = () => {
  const res = useResponsive()
  const { hasPermission } = useAuth()
  const canCount = hasPermission('dead_stock:count')
  const canAllocate = hasPermission('dead_stock:allocate')
  const canDelete = hasPermission('dead_stock:delete')

  // 仓库盘存
  const [countUploading, setCountUploading] = useState(false)
  const [countResult, setCountResult] = useState<any>(null)
  const [countConfirming, setCountConfirming] = useState(false)
  const fileInputRef = React.useRef<HTMLInputElement>(null)

  // 待分配呆滞库存
  const [unallocatedItems, setUnallocatedItems] = useState<UnallocatedItem[]>([])
  const [unallocatedLoading, setUnallocatedLoading] = useState(false)
  const [searchText, setSearchText] = useState('')
  const [searchInputValue, setSearchInputValue] = useState('')
  const searchTimeoutRef = useRef<number | null>(null)
  const [warehouseFilter, setWarehouseFilter] = useState<string>('')
  const [dateRange, setDateRange] = useState<[Dayjs | null, Dayjs | null] | null>(null)
  const [quantityRange, setQuantityRange] = useState<string>('')
  const [pagination, setPagination] = useState({ current: 1, pageSize: 20 })
  // 勾选与批量删除
  const [unallocatedSelectedKeys, setUnallocatedSelectedKeys] = useState<React.Key[]>([])
  const [deleteModal, setDeleteModal] = useState<{ open: boolean; ids: number[]; label: string }>({ open: false, ids: [], label: '' })
  const [deleting, setDeleting] = useState(false)

  // 分配弹窗
  const [allocateModalOpen, setAllocateModalOpen] = useState(false)
  const [allocateItem, setAllocateItem] = useState<UnallocatedItem | null>(null)
  const [relatedProducts, setRelatedProducts] = useState<RelatedProduct[]>([])
  const [relatedLoading, setRelatedLoading] = useState(false)
  const [expandedKeys, setExpandedKeys] = useState<React.Key[]>([])
  // 主行选择：productId -> 数量
  const [mainQtyMap, setMainQtyMap] = useState<Record<number, number>>({})
  // 绑定产品选择：`${parentId}-${boundId}` -> { productId, label, quantity }
  const [boundQtyMap, setBoundQtyMap] = useState<Record<string, AllocationDraft>>({})
  const [allocateSubmitting, setAllocateSubmitting] = useState(false)

  const fetchUnallocatedItems = useCallback(async () => {
    setUnallocatedLoading(true)
    try {
      const res = await inventoryCountApi.getUnallocated()
      if (res.data.success) {
        setUnallocatedItems(res.data.data || [])
      }
    } catch (e: any) {
      message.error(e.response?.data?.detail || '获取呆滞库存失败')
    } finally {
      setUnallocatedLoading(false)
    }
  }, [])

  useEffect(() => {
    fetchUnallocatedItems()
  }, [fetchUnallocatedItems])

  const downloadCountTemplate = async () => {
    try {
      const res = await inventoryCountApi.downloadTemplate()
      const url = window.URL.createObjectURL(new Blob([res.data], {
        type: 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
      }))
      const link = document.createElement('a')
      link.href = url
      link.setAttribute('download', '仓库盘存模板_' + new Date().toISOString().split('T')[0] + '.xlsx')
      document.body.appendChild(link)
      link.click()
      document.body.removeChild(link)
      window.URL.revokeObjectURL(url)
      message.success('盘存模板下载成功')
    } catch (e: any) {
      message.error('模板下载失败: ' + (e.message || '未知错误'))
    }
  }

  const handleCountFileUpload = () => {
    fileInputRef.current?.click()
  }

  const handleCountFileChange = async (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0]
    if (!file) return

    setCountUploading(true)
    try {
      const res = await inventoryCountApi.upload(file)
      if (res.data.success) {
        const data = res.data.data
        setCountResult(data?.items?.length ? data : null)
        message.success(res.data.message)
        fetchUnallocatedItems()
      } else {
        message.error(res.data.message || '盘存文件解析失败')
      }
    } catch (e: any) {
      const errorMsg = e.response?.data?.detail || e.message || '盘存文件解析失败'
      message.error(errorMsg)
    } finally {
      setCountUploading(false)
      e.target.value = ''
    }
  }

  const handleCountConfirm = async () => {
    if (!countResult || !countResult.items) {
      message.warning('没有可确认的盘存数据')
      return
    }
    setCountConfirming(true)
    try {
      const res = await inventoryCountApi.confirm({ items: countResult.items })
      if (res.data.success) {
        message.success(res.data.message)
        setCountResult(null)
        fetchUnallocatedItems()
      } else {
        message.error(res.data.message || '确认失败')
      }
    } catch (e: any) {
      message.error(e.response?.data?.detail || '确认盘存失败')
    } finally {
      setCountConfirming(false)
    }
  }

  // 打开强提醒删除弹窗（单个或批量）
  const openDeleteModal = (ids: number[], label: string) => {
    if (ids.length === 0) return
    setDeleteModal({ open: true, ids, label })
  }

  const handleDeleteItem = (record: UnallocatedItem) => {
    openDeleteModal([record.id], `「${record.product_name}」（${record.quantity} 件）`)
  }

  const handleBatchDelete = () => {
    const items = unallocatedItems.filter(i => unallocatedSelectedKeys.includes(i.id))
    if (items.length === 0) return
    const preview = items.slice(0, 3).map(i => i.product_name).join('、')
    openDeleteModal(
      items.map(i => i.id),
      `${items.length} 条记录${items.length > 3 ? `（${preview} 等）` : `：${preview}`}`
    )
  }

  const handleConfirmDelete = async () => {
    if (deleteModal.ids.length === 0) return
    setDeleting(true)
    let success = 0
    let failed = 0
    try {
      for (const id of deleteModal.ids) {
        try {
          const res = await inventoryCountApi.deleteUnallocated(id)
          if (res.data.success) success += 1
          else failed += 1
        } catch {
          failed += 1
        }
      }
      if (failed === 0) {
        message.success(`删除成功（${success} 条）`)
      } else {
        message.warning(`删除完成：成功 ${success} 条，失败 ${failed} 条`)
      }
      setDeleteModal({ open: false, ids: [], label: '' })
      setUnallocatedSelectedKeys([])
      setPagination(prev => ({ ...prev, current: 1 }))
      fetchUnallocatedItems()
    } finally {
      setDeleting(false)
    }
  }

  // ===== 分配弹窗 =====
  const handleAllocateOpen = async (record: UnallocatedItem) => {
    setAllocateItem(record)
    setMainQtyMap({})
    setBoundQtyMap({})
    setRelatedProducts([])
    setExpandedKeys([])
    setAllocateModalOpen(true)
    setRelatedLoading(true)
    try {
      const res = await inventoryCountApi.getRelatedProducts(record.product_name)
      if (res.data.success) {
        const list: RelatedProduct[] = res.data.data || []
        setRelatedProducts(list)
        // 默认展开所有含绑定产品的行
        setExpandedKeys(list.filter(p => p.bound_products.length > 0).map(p => p.id))
      }
    } catch (e: any) {
      message.error(e.response?.data?.detail || '获取相关产品失败')
    } finally {
      setRelatedLoading(false)
    }
  }

  const availableQty = Number(allocateItem?.quantity || 0)

  // 主行勾选：新勾选的行，若没有其他勾选则默认填满可分配数量
  const handleMainSelectionChange = (keys: React.Key[]) => {
    setMainQtyMap(prev => {
      const next: Record<number, number> = {}
      keys.forEach(key => {
        const id = Number(key)
        if (prev[id] !== undefined) {
          next[id] = prev[id]
        } else {
          const hasOtherQty = keys.some(k => Number(k) !== id && prev[Number(k)] !== undefined)
          next[id] = hasOtherQty ? 1 : Math.max(1, availableQty)
        }
      })
      return next
    })
  }

  const toggleBoundProduct = (parentId: number, bound: BoundProduct, checked: boolean) => {
    const key = `${parentId}-${bound.id}`
    setBoundQtyMap(prev => {
      const next = { ...prev }
      if (checked) {
        next[key] = {
          productId: bound.id,
          label: `[${bound.product_code}] ${bound.name}`,
          quantity: 1,
        }
      } else {
        delete next[key]
      }
      return next
    })
  }

  const updateBoundQty = (parentId: number, boundId: number, qty: number) => {
    const key = `${parentId}-${boundId}`
    setBoundQtyMap(prev => {
      if (!prev[key]) return prev
      return { ...prev, [key]: { ...prev[key], quantity: qty } }
    })
  }

  // 汇总所有分配条目（主行 + 绑定产品），按产品ID合并
  const allocationDrafts: AllocationDraft[] = useMemo(() => {
    const merged: Record<number, AllocationDraft> = {}
    Object.entries(mainQtyMap).forEach(([idStr, qty]) => {
      if (qty <= 0) return
      const pid = Number(idStr)
      const p = relatedProducts.find(x => x.id === pid)
      if (!p) return
      if (merged[pid]) {
        merged[pid].quantity += qty
      } else {
        merged[pid] = { productId: pid, label: `[${p.product_code}] ${p.name}`, quantity: qty }
      }
    })
    Object.values(boundQtyMap).forEach(draft => {
      if (draft.quantity <= 0) return
      if (merged[draft.productId]) {
        merged[draft.productId].quantity += draft.quantity
      } else {
        merged[draft.productId] = { ...draft }
      }
    })
    return Object.values(merged)
  }, [mainQtyMap, boundQtyMap, relatedProducts])

  const allocateTotal = allocationDrafts.reduce((sum, d) => sum + d.quantity, 0)
  const overAllocated = allocateTotal > availableQty

  const handleAllocateSubmit = async () => {
    if (!allocateItem) return
    if (allocationDrafts.length === 0) {
      message.warning('请选择产品并填写分配数量')
      return
    }
    if (overAllocated) {
      message.warning('分配数量合计不能超过可分配数量')
      return
    }
    setAllocateSubmitting(true)
    try {
      const allocations = allocationDrafts.map(d => ({ product_id: d.productId, quantity: d.quantity }))
      const res = await inventoryCountApi.allocate(allocateItem.id, allocations)
      if (res.data.success) {
        message.success(res.data.message || '分配成功')
        setAllocateModalOpen(false)
        setAllocateItem(null)
        fetchUnallocatedItems()
      } else {
        message.error(res.data.message || '分配失败')
      }
    } catch (e: any) {
      message.error(e.response?.data?.detail || '分配失败')
    } finally {
      setAllocateSubmitting(false)
    }
  }

  const mainSelectedKeys = useMemo(() => Object.keys(mainQtyMap).map(Number), [mainQtyMap])

  // 仓库筛选选项（从待分配数据中提取）
  const warehouseOptions = useMemo(() => {
    const set = new Set<string>()
    unallocatedItems.forEach(item => {
      if (item.warehouse) set.add(item.warehouse)
    })
    return [{ label: '全部仓库', value: '' }, ...Array.from(set).map(w => ({ label: w, value: w }))]
  }, [unallocatedItems])

  // 数量区间选项
  const quantityOptions = [
    { label: '全部数量', value: '' },
    { label: '1 ~ 49', value: '1-49' },
    { label: '50 ~ 99', value: '50-99' },
    { label: '100 ~ 499', value: '100-499' },
    { label: '500 ~ 999', value: '500-999' },
    { label: '1000 以上', value: '1000-' },
  ]

  // 前端过滤：关键字 / 仓库 / 时间 / 数量
  const filteredItems = useMemo(() => {
    return unallocatedItems.filter(item => {
      if (searchText) {
        const kw = searchText.toLowerCase()
        const hit = (item.product_name || '').toLowerCase().includes(kw)
          || (item.notes || '').toLowerCase().includes(kw)
        if (!hit) return false
      }
      if (warehouseFilter && (item.warehouse || '') !== warehouseFilter) return false
      if (dateRange && dateRange[0] && dateRange[1]) {
        const t = dayjs(item.updated_at || item.created_at || '')
        if (!t || !t.isValid()) return false
        if (t.isBefore(dateRange[0]!.startOf('day')) || t.isAfter(dateRange[1]!.endOf('day'))) return false
      }
      if (quantityRange) {
        const [minStr, maxStr] = quantityRange.split('-')
        const qty = Number(item.quantity || 0)
        const min = Number(minStr)
        const max = maxStr ? Number(maxStr) : Infinity
        if (qty < min || qty > max) return false
      }
      return true
    })
  }, [unallocatedItems, searchText, warehouseFilter, dateRange, quantityRange])

  // 筛选条件变化时回到第一页
  useEffect(() => {
    setPagination(prev => ({ ...prev, current: 1 }))
  }, [searchText, warehouseFilter, dateRange, quantityRange])

  const pagedItems = useMemo(() => {
    const start = (pagination.current - 1) * pagination.pageSize
    return filteredItems.slice(start, start + pagination.pageSize)
  }, [filteredItems, pagination])

  // ===== 表格列定义（宽松列宽，避免挤压） =====
  const unallocatedColumns = [
    { title: '产品名称', dataIndex: 'product_name', width: 240, ellipsis: true },
    {
      title: '在仓数量',
      dataIndex: 'quantity',
      width: 110,
      align: 'center' as const,
      render: (val: number) => <Tag color="orange" style={{ minWidth: 48, textAlign: 'center' }}>{val}</Tag>,
    },
    { title: '仓库', dataIndex: 'warehouse', width: 140, render: (val: string) => val || '-' },
    {
      title: '时间',
      dataIndex: 'updated_at',
      width: 180,
      render: (val: string, record: UnallocatedItem) => val || record.created_at || '-',
    },
    { title: '备注', dataIndex: 'notes', width: 320, ellipsis: true },
    {
      title: '操作',
      key: 'actions',
      width: 150,
      fixed: 'right' as const,
      align: 'center' as const,
      render: (_: any, record: UnallocatedItem) => (
        <Space size={6}>
          {canAllocate && (
            <Button type="primary" size="small" ghost onClick={() => handleAllocateOpen(record)}>
              分配
            </Button>
          )}
          {canDelete && (
            <Button
              type="default"
              danger
              size="small"
              onClick={() => handleDeleteItem(record)}
              style={{ paddingInline: 10 }}
            >
              删除
            </Button>
          )}
        </Space>
      ),
    },
  ]

  return (
    <div style={{
      height: '100%',
      display: 'flex',
      flexDirection: 'column',
      overflow: 'hidden',
      padding: res.isMobile ? 12 : 24,
      boxSizing: 'border-box',
    }}>
      <style>{`
        .dead-stock-scroll .ant-table-content { overflow: visible !important; }
        .dead-stock-scroll .ant-table-thead > tr > th {
          position: sticky !important;
          top: 0;
          z-index: 4 !important;
          background: #fafafa;
        }
        .dead-stock-scroll .ant-table-thead > tr > th.ant-table-cell-fix-right {
          background: #fafafa;
        }
      `}</style>
      <input
        ref={fileInputRef}
        type="file"
        accept=".xlsx,.xls"
        style={{ display: 'none' }}
        onChange={handleCountFileChange}
      />

      <Card
        title={
          <div className="filter-bar">
            <div className="filter-item">
              <Input
                placeholder="搜索产品名称/备注"
                prefix={<SearchOutlined />}
                allowClear
                value={searchInputValue}
                onChange={(e) => {
                  const val = e.target.value
                  setSearchInputValue(val)
                  if (searchTimeoutRef.current) clearTimeout(searchTimeoutRef.current)
                  searchTimeoutRef.current = window.setTimeout(() => {
                    setSearchText(val.trim())
                  }, 400)
                }}
                style={{ width: 220 }}
              />
            </div>
            <div className="filter-item">
              <Select
                placeholder="仓库"
                value={warehouseFilter || undefined}
                onChange={(val) => setWarehouseFilter(val || '')}
                options={warehouseOptions}
                style={{ width: 150 }}
                allowClear
              />
            </div>
            <div className="filter-item">
              <Select
                placeholder="数量"
                value={quantityRange || undefined}
                onChange={(val) => setQuantityRange(val || '')}
                options={quantityOptions}
                style={{ width: 140 }}
                allowClear
              />
            </div>
            <div className="filter-item">
              <DatePicker.RangePicker
                value={dateRange as any}
                onChange={(dates) => setDateRange(dates as [Dayjs | null, Dayjs | null] | null)}
                style={{ width: 260 }}
              />
            </div>
          </div>
        }
        extra={
          canCount ? (
            countResult ? (
              <Space>
                <Button onClick={() => { setCountResult(null) }}>重新上传</Button>
                <Button onClick={() => { setCountResult(null) }}>取消</Button>
                <Button
                  type="primary"
                  icon={<CheckCircleOutlined />}
                  onClick={handleCountConfirm}
                  loading={countConfirming}
                  danger={countResult.has_diff}
                >
                  {countResult.has_diff ? '确认并更新库存差异' : '确认'}
                </Button>
              </Space>
            ) : (
              <Space>
                <Button icon={<DownloadOutlined />} onClick={downloadCountTemplate}>
                  下载盘存模板
                </Button>
                <Button type="primary" icon={<UploadOutlined />} loading={countUploading} onClick={handleCountFileUpload}>
                  上传盘存文件
                </Button>
              </Space>
            )
          ) : null
        }
        style={{ flex: 1, display: 'flex', flexDirection: 'column', minHeight: 0, marginBottom: 0 }}
        styles={{ body: { flex: 1, minHeight: 0, display: 'flex', flexDirection: 'column', overflow: 'hidden', padding: '16px 24px 8px' } }}
      >
        {/* 盘存差异（上传后显示） */}
        {countResult && (
          <div style={{ marginBottom: 20, flexShrink: 0 }}>
            <div style={{ marginBottom: 12, display: 'flex', flexWrap: 'wrap', gap: 24, alignItems: 'center' }}>
              <span style={{ fontWeight: 600 }}>本次盘存结果</span>
              <span>
                <span style={{ color: '#666' }}>盘点总数：</span>
                <strong>{countResult.total}</strong>
              </span>
              <span>
                <span style={{ color: '#666' }}>差异数量：</span>
                <strong style={{ color: countResult.has_diff ? '#ff4d4f' : '#52c41a' }}>
                  {countResult.diff_count}
                </strong>
              </span>
              {countResult.has_diff && (
                <Tag color="error" icon={<WarningOutlined />}>存在库存差异，请确认后更新</Tag>
              )}
              {!countResult.has_diff && (
                <Tag color="success" icon={<CheckCircleOutlined />}>库存一致</Tag>
              )}
            </div>
            <Table
              dataSource={countResult.items}
              rowKey={(record: any) => `${record.product_code}-${record.product_id || Math.random()}`}
              size="small"
              scroll={res.isMobile ? { x: 860 } : { x: 990, y: 220 }}
              pagination={false}
              style={{ marginBottom: 4 }}
              columns={[
                { title: '产品编码', dataIndex: 'product_code', width: 160 },
                { title: '产品名称', dataIndex: 'product_name', width: 200, ellipsis: true },
                { title: '仓库', dataIndex: 'warehouse', width: 120 },
                { title: '系统库存', dataIndex: 'system_quantity', width: 110, align: 'center' as const },
                { title: '盘点数量', dataIndex: 'count_quantity', width: 110, align: 'center' as const },
                {
                  title: '差异',
                  dataIndex: 'difference',
                  width: 110,
                  align: 'center' as const,
                  render: (val: number) => {
                    if (val === 0) return <Tag color="default">0</Tag>
                    return (
                      <Tag color={val > 0 ? 'green' : 'red'}>
                        {val > 0 ? '+' : ''}{val}
                      </Tag>
                    )
                  },
                },
                { title: '备注', dataIndex: 'notes', width: 180, ellipsis: true },
              ]}
              rowClassName={(record: any) => record.has_difference ? 'dead-stock-diff-row' : ''}
            />
            <style>{`
              .dead-stock-diff-row { background-color: #fff2f0 !important; }
              .dead-stock-diff-row:hover { background-color: #ffe7e5 !important; }
            `}</style>
          </div>
        )}

        {/* 待分配呆滞库存（常驻） */}
        <div style={{ display: 'flex', alignItems: 'baseline', justifyContent: 'space-between', flexWrap: 'wrap', gap: 8, margin: '0 0 12px', flexShrink: 0 }}>
          <span style={{ display: 'inline-flex', alignItems: 'center', gap: 12, fontWeight: 600, fontSize: 15 }}>
            <span style={{ display: 'inline-flex', alignItems: 'center', gap: 8 }}>
              <span style={{ width: 4, height: 14, borderRadius: 2, background: '#fa8c16', display: 'inline-block' }} />
              呆滞库存待分配
            </span>
            {canDelete && unallocatedSelectedKeys.length > 0 && (
              <Button
                danger
                size="small"
                onClick={handleBatchDelete}
              >
                批量删除（{unallocatedSelectedKeys.length}）
              </Button>
            )}
          </span>
          <span style={{ color: '#999', fontSize: 12 }}>
            盘存时无法匹配产品编码的配件会出现在这里，点击「分配」选择实际归属的产品
          </span>
        </div>
        <div className="responsive-table-wrapper dead-stock-scroll" style={{ flex: 1, minHeight: 0 }}>
          <Table
            dataSource={pagedItems}
            rowKey="id"
            loading={unallocatedLoading}
            size="middle"
            pagination={false}
            scroll={{ x: 1200 }}
            locale={{ emptyText: <Empty description="暂无待分配的呆滞库存" image={Empty.PRESENTED_IMAGE_SIMPLE} /> }}
            rowSelection={canDelete ? {
              selectedRowKeys: unallocatedSelectedKeys,
              onChange: (keys: React.Key[]) => setUnallocatedSelectedKeys(keys),
              columnWidth: 44,
            } : undefined}
            columns={unallocatedColumns}
          />
        </div>
      </Card>

      <div className="pagination-wrapper" style={{ flexShrink: 0, margin: '0 -4px' }}>
        <Pagination
          current={pagination.current}
          pageSize={pagination.pageSize}
          total={filteredItems.length}
          showSizeChanger
          showQuickJumper
          showTotal={(total) => `共 ${total} 条`}
          onChange={(page, pageSize) => setPagination({ current: page, pageSize: pageSize || 20 })}
        />
      </div>

      {/* 删除强提醒弹窗 */}
      <Modal
        open={deleteModal.open}
        onCancel={() => setDeleteModal({ open: false, ids: [], label: '' })}
        width={res.isMobile ? '94vw' : 460}
        footer={
          <Space style={{ display: 'flex', justifyContent: 'flex-end' }}>
            <Button onClick={() => setDeleteModal({ open: false, ids: [], label: '' })}>
              取消
            </Button>
            <Button
              type="primary"
              danger
              loading={deleting}
              onClick={handleConfirmDelete}
            >
              确认删除
            </Button>
          </Space>
        }
      >
        <div style={{ display: 'flex', gap: 14, alignItems: 'flex-start' }}>
          <ExclamationCircleFilled style={{ fontSize: 36, color: '#ff4d4f', flexShrink: 0, marginTop: 2 }} />
          <div style={{ flex: 1, minWidth: 0 }}>
            <div style={{ fontSize: 16, fontWeight: 700, marginBottom: 10 }}>
              确认删除呆滞库存记录？
            </div>
            <div style={{ fontSize: 13, color: '#333', marginBottom: 10, wordBreak: 'break-all' }}>
              将删除 <strong style={{ color: '#ff4d4f' }}>{deleteModal.ids.length}</strong> 条记录{deleteModal.label && <>：{deleteModal.label}</>}
            </div>
            <div style={{
              fontSize: 12,
              color: '#ad6800',
              background: '#fffbe6',
              border: '1px solid #ffe58f',
              borderRadius: 6,
              padding: '8px 12px',
              marginBottom: 8,
            }}>
              删除后该记录将不再出现在待分配列表，对应库存将不会被归属到任何产品，此操作不可撤销！
            </div>
          </div>
        </div>
      </Modal>

      <Modal
        title={`分配呆滞库存 — ${allocateItem?.product_name || ''}`}
        open={allocateModalOpen}
        onCancel={() => {
          setAllocateModalOpen(false)
          setAllocateItem(null)
        }}
        width={res.isMobile ? '96vw' : 1400}
        styles={{ body: { paddingTop: 12 } }}
        footer={
          <Space size="large">
            <span style={{ marginRight: 'auto', fontSize: 13 }}>
              可分配数量：<strong style={{ color: '#fa8c16', fontSize: 16 }}>{availableQty}</strong>
              <span style={{ margin: '0 16px', color: '#d9d9d9' }}>|</span>
              已填分配：<strong style={{ color: overAllocated ? '#ff4d4f' : undefined, fontSize: 16 }}>{allocateTotal}</strong>
              {overAllocated && <span style={{ color: '#ff4d4f', marginLeft: 8 }}>超过可分配数量</span>}
            </span>
            <Button onClick={() => { setAllocateModalOpen(false); setAllocateItem(null) }}>取消</Button>
            <Button
              type="primary"
              loading={allocateSubmitting}
              disabled={allocationDrafts.length === 0 || allocateTotal <= 0 || overAllocated}
              onClick={handleAllocateSubmit}
            >
              确定分配
            </Button>
          </Space>
        }
      >
        <Table
          dataSource={relatedProducts}
          rowKey="id"
          loading={relatedLoading}
          size="middle"
          pagination={false}
          scroll={res.isMobile ? { x: 900 } : { y: 420 }}
          expandable={{
            expandedRowKeys: expandedKeys,
            onExpandedRowsChange: (keys: readonly React.Key[]) => setExpandedKeys([...keys]),
            rowExpandable: (record: RelatedProduct) => record.bound_products.length > 0,
            defaultExpandAllRows: true,
            expandRowByClick: false,
            expandedRowRender: (record: RelatedProduct) => {
              if (record.bound_products.length === 0) return null
              return (
                <div style={{ background: '#fafafa', borderRadius: 8, padding: '12px 16px', margin: '2px 0' }}>
                  <div style={{ color: '#666', fontSize: 12, marginBottom: 10 }}>
                    绑定的{record.product_type === 'accessory' ? '成品' : '配件'}（勾选后作为实际分配对象）
                  </div>
                  <div style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
                    {record.bound_products.map(bound => {
                      const key = `${record.id}-${bound.id}`
                      const checked = !!boundQtyMap[key]
                      return (
                        <div
                          key={key}
                          style={{
                            display: 'flex',
                            alignItems: 'center',
                            gap: 16,
                            flexWrap: 'wrap',
                            background: checked ? '#f0f7ff' : '#fff',
                            border: '1px solid ' + (checked ? '#91caff' : '#f0f0f0'),
                            borderRadius: 8,
                            padding: '10px 14px',
                            transition: 'all .2s',
                          }}
                        >
                          <Checkbox
                            checked={checked}
                            onChange={e => toggleBoundProduct(record.id, bound, e.target.checked)}
                          />
                          <TypeTag type={bound.product_type} />
                          <span style={{ color: '#666', minWidth: 130 }}>{bound.product_code}</span>
                          <span style={{ flex: 1, minWidth: 160, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
                            {bound.name}
                          </span>
                          <span style={{ color: '#999', fontSize: 12 }}>当前在仓 {bound.local_quantity}</span>
                          {checked && (
                            <span style={{ display: 'inline-flex', alignItems: 'center', gap: 8 }}>
                              <span style={{ color: '#666', fontSize: 13 }}>本次分配</span>
                              <InputNumber
                                min={1}
                                max={availableQty}
                                size="small"
                                style={{ width: 110 }}
                                value={boundQtyMap[key]?.quantity}
                                onChange={val => updateBoundQty(record.id, bound.id, Number(val) || 0)}
                              />
                            </span>
                          )}
                        </div>
                      )
                    })}
                  </div>
                </div>
              )
            },
          }}
          rowSelection={{
            selectedRowKeys: mainSelectedKeys,
            onChange: handleMainSelectionChange,
          }}
          locale={{ emptyText: <Empty description="没有找到同名或相似名称的产品，请先在产品管理中维护" image={Empty.PRESENTED_IMAGE_SIMPLE} /> }}
          columns={[
            {
              title: '类型',
              dataIndex: 'product_type',
              width: 90,
              align: 'center' as const,
              render: (val: string) => <TypeTag type={val} />,
            },
            { title: '产品编码', dataIndex: 'product_code', width: 160 },
            { title: '产品名称', dataIndex: 'name', ellipsis: true },
            {
              title: '已绑定产品（配件/成品）',
              key: 'bound_products',
              render: (_: any, record: RelatedProduct) => {
                if (!record.bound_products || record.bound_products.length === 0) {
                  return <span style={{ color: '#ccc' }}>未绑定</span>
                }
                return (
                  <span style={{ display: 'inline-flex', flexWrap: 'wrap', gap: 4 }}>
                    {record.bound_products.map(bp => (
                      <Tag key={bp.id} color={record.product_type === 'accessory' ? 'purple' : 'blue'} style={{ marginInlineEnd: 0 }}>
                        {bp.product_code} {bp.name}
                      </Tag>
                    ))}
                  </span>
                )
              },
            },
            {
              title: '当前在仓',
              dataIndex: 'local_quantity',
              width: 110,
              align: 'center' as const,
            },
            {
              title: '本次分配',
              key: 'allocate_quantity',
              width: 140,
              align: 'center' as const,
              render: (_: any, record: RelatedProduct) => (
                mainQtyMap[record.id] !== undefined ? (
                  <InputNumber
                    min={1}
                    max={availableQty}
                    size="small"
                    style={{ width: 110 }}
                    value={mainQtyMap[record.id]}
                    onChange={val => setMainQtyMap(prev => ({ ...prev, [record.id]: Number(val) || 0 }))}
                  />
                ) : (
                  <span style={{ color: '#ccc' }}>—</span>
                )
              ),
            },
          ]}
        />
      </Modal>
    </div>
  )
}

export default DeadStockManagement
