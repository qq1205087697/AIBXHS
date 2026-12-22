import {
  Button, Card, Checkbox, Dropdown, Empty, Input, Modal, Pagination, Radio, Select, Space, Table, Tag, Tooltip, Typography, Upload, message,
} from 'antd'
import type { ColumnsType } from 'antd/es/table'
import type { MenuProps } from 'antd'
import { DownOutlined, DownloadOutlined, InboxOutlined, ReloadOutlined, SearchOutlined, ThunderboltOutlined, UploadOutlined } from '@ant-design/icons'
import { useCallback, useEffect, useRef, useState } from 'react'

import { mediaCheckApi, MediaCheckResultItem, MediaCheckRun, storesApi } from '../api'
import { useAuth } from '../contexts/AuthContext'

/**
 * 媒体检测中心
 *
 * 展示最近一次 Amazon Listing 媒体检测结果（图片/视频/A+），
 * 支持全量 / 勾选 / 单条手动检测、Excel（ASIN+站点）文件检测，
 * 以及一键申请：按缺失项在「媒体任务中心」生成「待提交」任务。
 */
const STATE_COLOR: Record<string, string> = {
  正常: 'green',
  缺失: 'red',
  申请中: 'orange',
  未检测: 'default',
  验证码拦截: 'orange',
  检测异常: 'gold',
}

const STATE_LABELS: { key: string; label: string }[] = [
  { key: 'all', label: '全部状态' },
  { key: '缺失', label: '缺失' },
  { key: '申请中', label: '申请中' },
  { key: '正常', label: '正常' },
  { key: '未检测', label: '未检测' },
  { key: '验证码拦截', label: '验证码拦截' },
  { key: '检测异常', label: '检测异常' },
]

const KIND_LABEL: Record<string, string> = { video: '视频', aplus: 'A+', image: '图片' }

// 店铺选项按站点分组（欧洲小站映射德国）；与后端 CHECK_DOMAIN 站点对应
const CHECK_SITE_ORDER = ['美国', '英国', '德国', '加拿大', '墨西哥', '巴西', '澳大利亚', '日本', '阿联酋', '新加坡']
// 站点 → Amazon 域名（ASIN 超链接用）
const SITE_DOMAIN: Record<string, string> = {
  美国: 'amazon.com', 英国: 'amazon.co.uk', 德国: 'amazon.de',
  加拿大: 'amazon.ca', 墨西哥: 'amazon.com.mx', 巴西: 'amazon.com.br',
  澳大利亚: 'amazon.com.au', 日本: 'amazon.co.jp', 阿联酋: 'amazon.ae',
  新加坡: 'amazon.sg',
}
const EU_SITES = new Set(['法国', '意大利', '西班牙', '荷兰', '比利时', '瑞典', '波兰', '土耳其', '爱尔兰'])

const checkSiteOf = (site?: string) => {
  const s = (site || '').trim()
  if (!s) return '美国'
  for (const name of [...Object.keys(SITE_DOMAIN), ...EU_SITES]) {
    if (s.includes(name)) return name
  }
  return s
}

const amazonUrlOf = (asin: string, site?: string) => {
  const domain = SITE_DOMAIN[checkSiteOf(site)] || 'amazon.com'
  return `https://www.${domain}/dp/${asin}`
}

const STATUS_OPTIONS = [
  { value: 'on_sale', label: '在售' },
  { value: 'active', label: '非在售' },
]

const MediaCheckCenter: React.FC = () => {
  const { hasPermission } = useAuth()
  // 「申请」= 按缺失项一键生成任务单；「检测」= 页面基础能力（media_check:center）
  const canApply = hasPermission('media_check:apply') || hasPermission('product:edit')
  const [items, setItems] = useState<MediaCheckResultItem[]>([])
  const [run, setRun] = useState<MediaCheckRun | null>(null)
  const [total, setTotal] = useState(0)
  const [page, setPage] = useState(1)
  const [loading, setLoading] = useState(false)
  const [keyword, setKeyword] = useState('')
  const [keywordInput, setKeywordInput] = useState('')
  const [stateFilter, setStateFilter] = useState('')
  const [selectedKeys, setSelectedKeys] = useState<React.Key[]>([])

  const [applyRow, setApplyRow] = useState<MediaCheckResultItem | null>(null)
  const [applyKinds, setApplyKinds] = useState<string[]>([])
  const [batchApplying, setBatchApplying] = useState(false)
  // 上传文件检测弹窗（挂在「批量检测」下拉里）
  const [uploadOpen, setUploadOpen] = useState(false)
  const [applying, setApplying] = useState(false)

  const [scanning, setScanning] = useState(false)
  const [pollRunId, setPollRunId] = useState<number | null>(null)

  // 全量检测弹窗：销售状态 / 店铺筛选（店铺已含站点信息，站点不再单独选）
  const [scanModalOpen, setScanModalOpen] = useState(false)
  const [storeOptions, setStoreOptions] = useState<{ id: number; name: string; site: string }[]>([])
  const [storeLoading, setStoreLoading] = useState(false)
  const [selStores, setSelStores] = useState<number[]>([])
  const [statusChoice, setStatusChoice] = useState<string>('on_sale')
  const [autoCreate, setAutoCreate] = useState(false)
  const storeLoadedRef = useRef(false)

  // 表格铺满剩余高度：测量容器高度作为 scroll.y，表头固定、仅表体内部滚动
  const tableWrapRef = useRef<HTMLDivElement | null>(null)
  const [tableBodyHeight, setTableBodyHeight] = useState(480)

  useEffect(() => {
    const el = tableWrapRef.current
    if (!el) return
    const update = () => {
      // 44 ≈ 表头高度；分页栏在容器外固定，不占测量值
      setTableBodyHeight(Math.max(120, Math.floor(el.clientHeight - 44)))
    }
    update()
    const ro = typeof ResizeObserver !== 'undefined' ? new ResizeObserver(update) : null
    ro?.observe(el)
    window.addEventListener('resize', update)
    return () => {
      ro?.disconnect()
      window.removeEventListener('resize', update)
    }
  }, [])

  const PAGE_SIZE = 20

  const load = useCallback(async () => {
    setLoading(true)
    try {
      const res = await mediaCheckApi.results({
        keyword, state: stateFilter, page, page_size: PAGE_SIZE,
      })
      setItems(res.data.data.items || [])
      setTotal(res.data.data.total || 0)
      setRun(res.data.data.run || null)
      // 若最近批次仍在运行，自动进入轮询
      if (res.data.data.run?.status === 'running') {
        setPollRunId(res.data.data.run.id)
      }
    } catch (e: any) {
      message.error(e?.response?.data?.detail || '加载检测结果失败')
    } finally {
      setLoading(false)
    }
  }, [keyword, stateFilter, page])

  useEffect(() => { load() }, [load])

  useEffect(() => {
    if (!pollRunId) return
    const poll = async () => {
      try {
        const res = await mediaCheckApi.run(pollRunId)
        const r = res.data.data
        setRun({ ...r })
        if (r.status !== 'running') {
          setPollRunId(null)
          setScanning(false)
          message.success('检测完成')
          load()
        }
      } catch {
        setPollRunId(null)
        setScanning(false)
      }
    }
    const t = window.setInterval(poll, 3000)
    poll()
    return () => window.clearInterval(t)
  }, [pollRunId, load])

  const missingKinds = (row: MediaCheckResultItem) => {
    const kinds: string[] = []
    if (row.video_state === '缺失') kinds.push('video')
    if (row.aplus_state === '缺失') kinds.push('aplus')
    if (row.image_state === '缺失') kinds.push('image')
    return kinds
  }

  const openApply = (row: MediaCheckResultItem) => {
    const kinds = missingKinds(row)
    if (!kinds.length) {
      message.info('该行没有可申请的缺失项')
      return
    }
    setApplyRow(row)
    setApplyKinds(kinds)  // 默认全选所有缺失项
  }

  const confirmApply = async () => {
    if (!applyRow || !applyKinds.length) return
    setApplying(true)
    try {
      const res = await mediaCheckApi.apply({
        rows: [{ asin: applyRow.asin, site: applyRow.site }],
        types: applyKinds,
      })
      const d = res.data.data
      if (d.created.length) {
        message.success(`已创建 ${d.created.length} 条待提交任务`)
      }
      if (d.messages?.length) {
        Modal.info({ title: '部分项未创建', content: <div>{d.messages.map((m, i) => <div key={i}>{m}</div>)}</div> })
      }
      setApplyRow(null)
      load()
    } catch (e: any) {
      message.error(e?.response?.data?.detail || '申请失败')
    } finally {
      setApplying(false)
    }
  }

  const openScanModal = () => {
    setScanModalOpen(true)
    if (!storeLoadedRef.current) {
      storeLoadedRef.current = true
      setStoreLoading(true)
      storesApi.getAll()
        .then((res: any) => {
          const list = res.data?.data || res.data || []
          setStoreOptions(list.filter((s: any) =>
            (s.platform || '').toLowerCase() === 'amazon' && !s.deleted_at
          ).map((s: any) => ({ id: s.id, name: s.name, site: s.site || '' })))
        })
        .catch(() => message.error('加载店铺列表失败'))
        .finally(() => setStoreLoading(false))
    }
  }

  const confirmScanAll = async () => {
    setScanModalOpen(false)
    setScanning(true)
    try {
      const res = await mediaCheckApi.scan({
        mode: 'all',
        stores: selStores,
        statuses: [statusChoice],
        auto_create: autoCreate,
      })
      message.success(`已启动检测，目标 ${res.data.data.count} 条`)
      setPollRunId(res.data.data.run_id)
    } catch (e: any) {
      setScanning(false)
      message.error(e?.response?.data?.detail || '启动检测失败')
    }
  }

  const startScan = async (mode: 'all' | 'selected' | 'single', row?: MediaCheckResultItem) => {
    let targets: { asin: string; site: string }[] = []
    if (mode === 'selected') {
      targets = items.filter((it) => selectedKeys.includes(it.id)).map((it) => ({ asin: it.asin, site: it.site }))
      if (!targets.length) {
        message.warning('请先勾选要检测的行')
        return
      }
    }
    if (mode === 'single' && row) {
      targets = [{ asin: row.asin, site: row.site }]
    }
    setScanning(true)
    try {
      const res = await mediaCheckApi.scan({ mode, targets: targets.length ? targets : undefined })
      message.success(`已启动检测，目标 ${res.data.data.count} 条`)
      setPollRunId(res.data.data.run_id)
    } catch (e: any) {
      setScanning(false)
      message.error(e?.response?.data?.detail || '启动检测失败')
    }
  }

  // 补测未检测：对所有存在「未检测」列的记录重新检测并覆盖原结果
  const rescanUndetected = async () => {
    setScanning(true)
    try {
      const res = await mediaCheckApi.scan({ mode: 'undetected' })
      message.success(`已启动补测，目标 ${res.data.data.count} 条`)
      setPollRunId(res.data.data.run_id)
    } catch (e: any) {
      setScanning(false)
      message.error(e?.response?.data?.detail || '启动补测失败')
    }
  }

  const handleUpload = async (file: File) => {
    setScanning(true)
    try {
      const res = await mediaCheckApi.scanUpload(file)
      const d = res.data.data
      message.success(`已启动文件检测，有效 ${d.count} 条`)
      if (d.invalid?.length) {
        Modal.warning({
          title: `有 ${d.invalid.length} 行无效`,
          content: <div style={{ maxHeight: 300, overflow: 'auto' }}>
            {d.invalid.map((x, i) => <div key={i}>第 {x.row} 行：{x.asin || '-'}（{x.reason}）</div>)}
          </div>,
        })
      }
      setPollRunId(d.run_id)
      load()
    } catch (e: any) {
      setScanning(false)
      message.error(e?.response?.data?.detail || '文件检测失败')
    }
  }

  // 批量申请：对勾选行按各自缺失项一键生成「待提交」任务
  const batchApply = () => {
    const rows = items.filter((it) => selectedKeys.includes(it.id) && it.status === 'ok' && missingKinds(it).length > 0)
    if (!rows.length) {
      message.warning('勾选的行中没有可申请的缺失项')
      return
    }
    const totalKinds = rows.reduce((n, r) => n + missingKinds(r).length, 0)
    Modal.confirm({
      title: '批量申请',
      content: `将对 ${rows.length} 个产品按各自缺失项共生成 ${totalKinds} 条「待提交」任务（已有未完成同类型任务的行会自动跳过）。确认申请？`,
      okText: '确认申请',
      cancelText: '取消',
      onOk: async () => {
        setBatchApplying(true)
        try {
          const res = await mediaCheckApi.apply({
            rows: rows.map((r) => ({ asin: r.asin, site: r.site, types: missingKinds(r) })),
          })
          const d = res.data.data
          message.success(`已创建 ${d.created.length} 条任务${d.skipped.length ? `，跳过 ${d.skipped.length} 条` : ''}`)
          if (d.messages?.length) {
            Modal.info({ title: '部分项未创建', content: <div style={{ maxHeight: 300, overflow: 'auto' }}>{d.messages.map((m, i) => <div key={i}>{m}</div>)}</div> })
          }
          setSelectedKeys([])
          load()
        } catch (e: any) {
          message.error(e?.response?.data?.detail || '批量申请失败')
        } finally {
          setBatchApplying(false)
        }
      },
    })
  }

  // 下载「上传文件检测」Excel 模板
  const downloadTemplate = async () => {
    try {
      const res = await mediaCheckApi.downloadTemplate()
      const url = URL.createObjectURL(new Blob([res.data]))
      const a = document.createElement('a')
      a.href = url
      a.download = '媒体检测上传模板.xlsx'
      a.click()
      URL.revokeObjectURL(url)
    } catch {
      message.error('模板下载失败')
    }
  }

  const stateTag = (s: string, row?: MediaCheckResultItem) => {
    const tag = <Tag color={STATE_COLOR[s] || 'default'}>{s || '-'}</Tag>
    if (row && row.detail && !['正常', '缺失', '申请中'].includes(s)) {
      return <Tooltip title={`检测失败原因：${row.detail}`}>{tag}</Tooltip>
    }
    return tag
  }

  const columns: ColumnsType<MediaCheckResultItem> = [
    {
      title: '产品编码', dataIndex: 'product_code', width: 130,
      render: (v: string) => v || '-',
    },
    {
      title: 'ASIN', dataIndex: 'asin', width: 130,
      render: (v: string, row) => (
        <a
          href={amazonUrlOf(v, row.site)}
          target="_blank"
          rel="noopener noreferrer"
          onClick={(e) => e.stopPropagation()}
        >
          {v}
        </a>
      ),
    },
    { title: '站点', dataIndex: 'site', width: 90, render: (v: string) => v || '-' },
    {
      title: '店铺', dataIndex: 'stores', width: 160, ellipsis: { showTitle: false },
      render: (v: string) => v
        ? <Tooltip title={v} placement="topLeft"><span>{v}</span></Tooltip>
        : <span style={{ color: '#bfbfbf' }}>-</span>,
    },
    {
      title: '视频', dataIndex: 'video_state', width: 90,
      render: (v: string, row) => stateTag(v, row),
    },
    {
      title: 'A+', dataIndex: 'aplus_state', width: 90,
      render: (v: string, row) => stateTag(v, row),
    },
    {
      title: '图片', dataIndex: 'image_state', width: 90,
      render: (v: string, row) => stateTag(v, row),
    },
    {
      title: '操作', key: 'op', width: 150,
      render: (_, row) => (
        <Space size={4}>
          <Button
            size="small"
            type="link"
            disabled={!canApply || row.status !== 'ok' || missingKinds(row).length === 0}
            title={canApply ? undefined : '需要「检测申请」权限'}
            onClick={() => openApply(row)}
          >
            申请
          </Button>
          <Button size="small" type="link" disabled={scanning} onClick={() => startScan('single', row)}>
            检测
          </Button>
        </Space>
      ),
    },
  ]

  const scanMenu: MenuProps = {
    items: [
      { key: 'all', label: '全量检测' },
      { key: 'selected', label: '勾选行检测' },
      { key: 'undetected', label: '补测未检测' },
      { type: 'divider' as const },
      { key: 'upload', label: <span><UploadOutlined /> 上传文件检测</span> },
      { key: 'template', label: <span><DownloadOutlined /> 上传文件模板</span> },
    ],
    onClick: ({ key }) => {
      if (key === 'all') openScanModal()
      else if (key === 'selected') startScan('selected')
      else if (key === 'undetected') rescanUndetected()
      else if (key === 'upload') setUploadOpen(true)
      else if (key === 'template') downloadTemplate()
    },
  }

  return (
    <div
      style={{
        padding: 24,
        height: 'calc(100vh - 72px)',
        boxSizing: 'border-box',
        overflow: 'hidden',
        display: 'flex',
        flexDirection: 'column',
        gap: 16,
      }}
    >
      <Card
        style={{ flex: 1, minHeight: 0, display: 'flex', flexDirection: 'column' }}
        styles={{ body: { flex: 1, minHeight: 0, display: 'flex', flexDirection: 'column', overflow: 'hidden' } }}
        title={
          <Space>
            <ThunderboltOutlined />
            <span>媒体检测中心</span>
            {run && (
              <Tag color={run.status === 'running' ? 'processing' : 'default'}>
                {run.status === 'running'
                  ? `检测中 ${run.scanned}/${run.total_targets}`
                  : `最近检测 ${run.finished_at || ''}（${run.scanned}/${run.total_targets}）`}
              </Tag>
            )}
          </Space>
        }
        extra={
          <Space wrap>
            <Input
              allowClear
              prefix={<SearchOutlined />}
              placeholder="产品编码 / ASIN"
              style={{ width: 200 }}
              value={keywordInput}
              onChange={(e) => setKeywordInput(e.target.value)}
              onPressEnter={() => { setPage(1); setKeyword(keywordInput.trim()) }}
            />
            <Tooltip title="按「视频 / A+ / 图片」三列中任一列的状态筛选：如选「缺失」= 三列中任一列缺失即显示该行">
              <Dropdown
                menu={{
                  items: STATE_LABELS.map((s) => ({ key: s.key, label: s.label })),
                  onClick: ({ key }) => { setPage(1); setStateFilter(key === 'all' ? '' : key) },
                }}
              >
                <Button>
                  {STATE_LABELS.find((s) => (s.key === 'all' ? !stateFilter : s.key === stateFilter))?.label || '全部状态'}（任一列） <DownOutlined />
                </Button>
              </Dropdown>
            </Tooltip>
            <Tooltip title="对勾选行按各自缺失项批量生成「待提交」任务">
              <Button
                type="primary"
                icon={<ThunderboltOutlined />}
                disabled={!canApply || !selectedKeys.length}
                title={canApply ? undefined : '需要「检测申请」权限'}
                loading={batchApplying}
                onClick={batchApply}
              >
                批量申请{selectedKeys.length ? `（${selectedKeys.length}）` : ''}
              </Button>
            </Tooltip>
            <Dropdown menu={scanMenu}>
              <Button icon={<SearchOutlined />} loading={scanning}>
                批量检测 <DownOutlined />
              </Button>
            </Dropdown>
            <Button icon={<ReloadOutlined />} onClick={() => load()}>刷新</Button>
          </Space>
        }
      >
        {/* 表体内部滚动（scroll.y 固定表头），分页固定在卡片底部 */}
        <div ref={tableWrapRef} style={{ flex: 1, minHeight: 0, overflow: 'hidden' }}>
          <Table<MediaCheckResultItem>
            rowKey="id"
            size="small"
            loading={loading}
            columns={columns}
            dataSource={items}
            rowSelection={{
              selectedRowKeys: selectedKeys,
              onChange: setSelectedKeys,
              // 数据源按页加载，保留跨页勾选
              preserveSelectedRowKeys: true,
            }}
            pagination={false}
            locale={{ emptyText: <Empty description="暂无检测结果，请先执行手动检测或等待每周自动检测" /> }}
            scroll={{ x: 980, y: tableBodyHeight }}
          />
        </div>
        <div style={{ display: 'flex', justifyContent: 'flex-end', marginTop: 12, flexShrink: 0 }}>
          <Pagination
            current={page}
            pageSize={PAGE_SIZE}
            total={total}
            showSizeChanger={false}
            showTotal={(t) => `共 ${t} 条`}
            onChange={(p) => setPage(p)}
          />
        </div>
      </Card>

      <Modal
        open={scanModalOpen}
        title="全量检测"
        width={560}
        onCancel={() => setScanModalOpen(false)}
        onOk={confirmScanAll}
        okText="开始检测"
        cancelText="取消"
        destroyOnClose
        maskClosable={false}
      >
        <div style={{ display: 'flex', flexDirection: 'column', gap: 16, marginTop: 8 }}>
          <div>
            <div style={{ fontWeight: 600, marginBottom: 8 }}>销售状态</div>
            <Radio.Group
              optionType="button"
              buttonStyle="solid"
              value={statusChoice}
              onChange={(e) => setStatusChoice(e.target.value)}
              options={[...STATUS_OPTIONS, { value: 'all', label: '全部状态' }]}
            />
          </div>
          <div>
            <div style={{ fontWeight: 600, marginBottom: 8 }}>店铺（不选 = 全部店铺）</div>
            <Select
              mode="multiple"
              allowClear
              showSearch
              optionFilterProp="label"
              style={{ width: '100%' }}
              placeholder="选择要检测的店铺"
              loading={storeLoading}
              value={selStores}
              onChange={setSelStores}
              options={CHECK_SITE_ORDER.filter((site) => storeOptions.some((s) => s.site === site))
                .map((site) => ({
                  label: site,
                  title: site,
                  options: storeOptions.filter((s) => s.site === site).map((s) => ({
                    value: s.id,
                    label: s.name,
                  })),
                }))
                .concat(
                  storeOptions.some((s) => !CHECK_SITE_ORDER.includes(s.site))
                    ? [{
                        label: '其他站点',
                        title: '其他站点',
                        options: storeOptions
                          .filter((s) => !CHECK_SITE_ORDER.includes(s.site))
                          .map((s) => ({ value: s.id, label: `${s.name}（${s.site}）` })),
                      }]
                    : [],
                )}
            />
          </div>
          <Checkbox
            checked={autoCreate}
            onChange={(e) => setAutoCreate(e.target.checked)}
          >
            检测完成后自动生成缺失项任务（视频→产品展示视频；图片缺采购图则跳过；A+ 按语言拆分；已有未完成同类型任务不重复建单）
          </Checkbox>
          <Typography.Text type="secondary" style={{ fontSize: 12 }}>
            检测范围 = 产品管理中 Amazon 平台商品（按所选状态与店铺过滤），按 ASIN+站点 去重后逐条实时爬取。
          </Typography.Text>
        </div>
      </Modal>

      <Modal
        open={uploadOpen}
        title="上传文件检测"
        width={480}
        footer={null}
        onCancel={() => setUploadOpen(false)}
        destroyOnClose
      >
        <Upload.Dragger
          accept=".xlsx,.xlsm"
          showUploadList={false}
          beforeUpload={(file) => {
            handleUpload(file as File)
            setUploadOpen(false)
            return false
          }}
        >
          <p className="ant-upload-drag-icon"><InboxOutlined /></p>
          <p className="ant-upload-text">点击或拖拽 Excel 文件到此处</p>
          <p className="ant-upload-hint">
            .xlsx / .xlsm，首行需包含 <b>ASIN</b> 和 <b>站点</b> 两列
          </p>
        </Upload.Dragger>
        <div style={{ textAlign: 'center', marginTop: 12 }}>
          <Button type="link" icon={<DownloadOutlined />} onClick={downloadTemplate}>
            下载上传模板
          </Button>
        </div>
      </Modal>

      <Modal
        open={!!applyRow}
        title="申请生成媒体任务"
        onCancel={() => setApplyRow(null)}
        onOk={confirmApply}
        confirmLoading={applying}
        okText="确认申请"
      >
        {applyRow && (
          <div>
            <Typography.Paragraph>
              {applyRow.product_code || '-'} / {applyRow.asin}（{applyRow.site || '-'}）
            </Typography.Paragraph>
            <Typography.Paragraph type="secondary">
              已自动勾选该行所有缺失项，确认后将在「媒体任务中心 → 待提交」生成任务。
            </Typography.Paragraph>
            {!applyRow.product_code && (
              <Typography.Paragraph type="warning">
                该 ASIN 未在产品管理中绑定，申请后将生成未绑定产品任务（产品编码/品名置空），可在任务中心「待生成」上传参考图后生图。
              </Typography.Paragraph>
            )}
            <Checkbox.Group
              value={applyKinds}
              onChange={(v) => setApplyKinds(v as string[])}
              options={missingKinds(applyRow).map((k) => ({ label: KIND_LABEL[k], value: k }))}
            />
          </div>
        )}
      </Modal>
    </div>
  )
}

export default MediaCheckCenter
