import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import {
  Card,
  Button,
  Input,
  Select,
  Space,
  Tag,
  Table,
  Tabs,
  Drawer,
  Form,
  Row,
  Col,
  DatePicker,
  Empty,
  message,
  Popconfirm,
  Pagination,
} from 'antd'
import { ShieldCheck, Plus, Search } from 'lucide-react'
import type { ColumnsType } from 'antd/es/table'
import dayjs from 'dayjs'
import { forbiddenWordsApi, type ForbiddenWordItem } from '../api'

// ===== 类型与常量（与数据表 amazon_listing_forbidden_word 字段对齐）=====

// 站点按区域划分（与表单/筛选共用同一口径）
const SITE_OPTIONS = ['英国', '北美', '欧洲']

const LOCATION_OPTIONS = ['标题', '五点描述', '产品描述', '后台 Search Terms（关键词）']

const ACTION_OPTIONS = ['替换为指定表达', '直接删除']

// 库内仅存 draft/active/disabled，「即将过期」由失效时间临近推导（15 天内）
const EXPIRING_DAYS = 15

// 每页条数
const PAGE_SIZE = 10

const STATUS_TEXT: Record<string, string> = {
  active: '生效中',
  draft: '草稿',
  disabled: '已停用',
  expiring: '即将过期',
  expired: '已过期',
}

const STATUS_TAG_COLOR: Record<string, string> = {
  active: 'green',
  expiring: 'gold',
  expired: 'red',
  disabled: 'default',
  draft: 'blue',
}

const ACTION_TAG_COLOR: Record<string, string> = {
  直接删除: 'red',
  替换为指定表达: 'orange',
}

// 展示状态推导：active 且失效时间已过显示「已过期」，临近（15 天内）显示「即将过期」
const displayStatus = (row: ForbiddenWordItem): string => {
  if (row.status === 'active' && row.expiration_time) {
    const diffDays = dayjs(row.expiration_time).diff(dayjs(), 'day', true)
    if (diffDays <= 0) return 'expired'
    if (diffDays <= EXPIRING_DAYS) return 'expiring'
  }
  return row.status
}

const ForbiddenWords: React.FC = () => {
  const [rows, setRows] = useState<ForbiddenWordItem[]>([])
  const [loading, setLoading] = useState(true)
  const [activeTab, setActiveTab] = useState('all')
  const [keywordSearch, setKeywordSearch] = useState('')
  const [siteFilter, setSiteFilter] = useState<string | undefined>(undefined)
  const [statusFilter, setStatusFilter] = useState<string | undefined>(undefined)
  const [currentPage, setCurrentPage] = useState(1)
  const tableWrapRef = useRef<HTMLDivElement>(null)

  // 新建/编辑词条抽屉
  const [drawerOpen, setDrawerOpen] = useState(false)
  const [editingId, setEditingId] = useState<number | null>(null)
  const [saving, setSaving] = useState(false)
  const [form] = Form.useForm()

  // 拉取词条列表
  const fetchList = useCallback(async () => {
    try {
      setLoading(true)
      const response = await forbiddenWordsApi.getList()
      if (response.data.success) {
        setRows(response.data.data)
      }
    } catch (error) {
      console.error('获取违禁词条列表失败:', error)
      message.error('获取违禁词条列表失败')
    } finally {
      setLoading(false)
    }
  }, [])

  useEffect(() => {
    fetchList()
  }, [fetchList])

  // Tab 数量统计（按展示状态推导，即将过期计入生效中口径外单独统计）
  const tabCounts = useMemo(() => {
    const counts: Record<string, number> = { all: rows.length, pending: 0, active: 0, expiring: 0, disabled: 0, draft: 0 }
    rows.forEach(r => {
      counts[displayStatus(r)] = (counts[displayStatus(r)] || 0) + 1
    })
    return counts
  }, [rows])

  // 主列表过滤（Tab + 筛选条件）
  const filteredRows = useMemo(() => {
    let list = rows
    if (activeTab !== 'all') list = list.filter(r => displayStatus(r) === activeTab)
    if (keywordSearch.trim()) {
      const kw = keywordSearch.trim().toLowerCase()
      list = list.filter(r => r.main_word.toLowerCase().includes(kw))
    }
    if (siteFilter) list = list.filter(r => r.applicable_sites.includes(siteFilter))
    if (statusFilter) list = list.filter(r => displayStatus(r) === statusFilter)
    return list
  }, [rows, activeTab, keywordSearch, siteFilter, statusFilter])

  // 当前页数据（筛选/数据变化时回到第一页）
  useEffect(() => {
    setCurrentPage(1)
  }, [activeTab, keywordSearch, siteFilter, statusFilter, rows])

  const totalPages = Math.max(1, Math.ceil(filteredRows.length / PAGE_SIZE))
  const safePage = Math.min(currentPage, totalPages)
  const pageRows = useMemo(
    () => filteredRows.slice((safePage - 1) * PAGE_SIZE, safePage * PAGE_SIZE),
    [filteredRows, safePage],
  )

  const handleReset = () => {
    setKeywordSearch('')
    setSiteFilter(undefined)
    setStatusFilter(undefined)
  }

  const openCreateDrawer = () => {
    form.resetFields()
    setEditingId(null)
    setDrawerOpen(true)
  }

  // 编辑词条：回填表单，时间字段转 dayjs
  const openEditDrawer = (row: ForbiddenWordItem) => {
    form.setFieldsValue({
      main_word: row.main_word,
      applicable_sites: row.applicable_sites,
      applicable_positions: row.applicable_positions,
      recommended_action: row.recommended_action,
      replacement_suggestion: row.replacement_suggestion,
      effective_time: row.effective_time ? dayjs(row.effective_time) : undefined,
      expiration_time: row.expiration_time ? dayjs(row.expiration_time) : undefined,
    })
    setEditingId(row.id)
    setDrawerOpen(true)
  }

  // 保存草稿 / 提交：草稿 status=draft，提交 status=active
  const handleSubmit = async (draft: boolean) => {
    let values: any
    try {
      values = await form.validateFields()
    } catch {
      message.warning('请先完善必填项')
      return
    }
    const payload = {
      main_word: values.main_word,
      applicable_sites: values.applicable_sites || [],
      applicable_positions: values.applicable_positions || [],
      recommended_action: values.recommended_action,
      replacement_suggestion: values.replacement_suggestion || '',
      status: draft ? 'draft' : 'active',
      effective_time: values.effective_time ? values.effective_time.format('YYYY-MM-DD HH:mm') : '',
      expiration_time: values.expiration_time ? values.expiration_time.format('YYYY-MM-DD HH:mm') : '',
    }
    try {
      setSaving(true)
      const response = editingId
        ? await forbiddenWordsApi.update(editingId, payload)
        : await forbiddenWordsApi.create(payload)
      if (response.data.success) {
        message.success(editingId ? '已保存修改' : draft ? '已保存草稿' : '已提交')
        setDrawerOpen(false)
        fetchList()
      } else {
        message.warning(response.data.message || '保存失败')
      }
    } catch (error) {
      console.error('保存违禁词条失败:', error)
      message.error('保存失败')
    } finally {
      setSaving(false)
    }
  }

  // 删除词条（软删除）
  const handleDelete = async (row: ForbiddenWordItem) => {
    try {
      const response = await forbiddenWordsApi.remove(row.id)
      if (response.data.success) {
        message.success('已删除')
        fetchList()
      } else {
        message.warning(response.data.message || '删除失败')
      }
    } catch (error) {
      console.error('删除违禁词条失败:', error)
      message.error('删除失败')
    }
  }

  // 启用 / 停用切换
  const handleToggleStatus = async (row: ForbiddenWordItem) => {
    const target = row.status === 'active' ? 'disabled' : 'active'
    try {
      const response = await forbiddenWordsApi.setStatus(row.id, target)
      if (response.data.success) {
        message.success(target === 'active' ? '已启用' : '已停用')
        fetchList()
      } else {
        message.warning(response.data.message || '操作失败')
      }
    } catch (error) {
      console.error('更新词条状态失败:', error)
      message.error('操作失败')
    }
  }

  // 表格列定义
  const columns: ColumnsType<ForbiddenWordItem> = [
    {
      title: '主词',
      dataIndex: 'main_word',
      width: 200,
      render: v => (
        <div style={{ fontWeight: 600, color: '#1f2937', fontFamily: 'ui-monospace, SFMono-Regular, Menlo, monospace' }}>{v}</div>
      ),
    },
    {
      title: '推荐处理动作',
      dataIndex: 'recommended_action',
      width: 130,
      render: v => <Tag color={ACTION_TAG_COLOR[v] || 'default'}>{v}</Tag>,
    },
    {
      title: '替换建议',
      dataIndex: 'replacement_suggestion',
      width: 220,
      render: v => v ? <span style={{ fontSize: 12.5, color: '#374151' }}>{v}</span> : <span style={{ color: '#c0c4cc' }}>—</span>,
    },
    {
      title: '适用站点',
      dataIndex: 'applicable_sites',
      width: 120,
      render: sites => (
        <Space size={4} wrap>
          {sites.map((s: string) => (
            <Tag key={s} style={{ fontSize: 10.5, marginInlineEnd: 0 }}>{s}</Tag>
          ))}
        </Space>
      ),
    },
    {
      title: '适用位置',
      dataIndex: 'applicable_positions',
      width: 180,
      render: positions => (
        <Space size={4} wrap>
          {positions.map((p: string) => (
            <Tag key={p} style={{ fontSize: 10.5, marginInlineEnd: 0 }}>{p}</Tag>
          ))}
        </Space>
      ),
    },
    {
      title: '状态',
      dataIndex: 'status',
      width: 90,
      render: (_, r) => {
        const st = displayStatus(r)
        return <Tag color={STATUS_TAG_COLOR[st] || 'default'}>{STATUS_TEXT[st] || st}</Tag>
      },
    },
    {
      title: '更新人 / 时间',
      dataIndex: 'updated_by',
      width: 130,
      render: (_, r) => (
        <div style={{ color: '#6b7280', whiteSpace: 'nowrap', fontSize: 12 }}>
          {r.updated_by || r.created_by}
          <div style={{ fontSize: 11, color: '#9ca3af' }}>{r.updated_at}</div>
        </div>
      ),
    },
    {
      title: '操作',
      key: 'actions',
      width: 130,
      render: (_, r) => (
        <Space size={10}>
          <a style={{ fontSize: 12 }} onClick={() => openEditDrawer(r)}>编辑</a>
          {/* 草稿没有启用/停用概念，只有生效中/已停用可切换 */}
          {(r.status === 'active' || r.status === 'disabled') && (
            <a style={{ fontSize: 12 }} onClick={() => handleToggleStatus(r)}>
              {r.status === 'active' ? '停用' : '启用'}
            </a>
          )}
          <Popconfirm
            title="确认删除该词条？"
            description="删除后不可恢复"
            okText="删除"
            cancelText="取消"
            okButtonProps={{ danger: true }}
            onConfirm={() => handleDelete(r)}
          >
            <a style={{ fontSize: 12, color: '#ff4d4f' }}>删除</a>
          </Popconfirm>
        </Space>
      ),
    },
  ]

  // 分区标题
  const SectionTitle = ({ num, title, hint }: { num: number; title: string; hint: string }) => (
    <div style={{ display: 'flex', alignItems: 'center', gap: 8, margin: '4px 0 14px' }}>
      <span style={{
        width: 20, height: 20, borderRadius: 5, background: '#e6f4ff', color: '#1677ff',
        fontSize: 11, fontWeight: 600, display: 'inline-flex', alignItems: 'center', justifyContent: 'center',
      }}>{num}</span>
      <span style={{ fontSize: 13, fontWeight: 600 }}>{title}</span>
      <span style={{ fontSize: 11, color: '#9ca3af', marginLeft: 'auto' }}>{hint}</span>
    </div>
  )

  return (
    <div style={{ height: '100%', display: 'flex', flexDirection: 'column', overflow: 'hidden', padding: 24, gap: 16 }}>
      {/* 页头 */}
      <Card style={{ flexShrink: 0 }}>
          <div style={{ display: 'flex', alignItems: 'flex-start', justifyContent: 'space-between', gap: 16, flexWrap: 'wrap' }}>
            <div>
              <div style={{ display: 'flex', alignItems: 'center', gap: 10 }}>
                <ShieldCheck size={22} color="#1677ff" />
                <span style={{ fontSize: 19, fontWeight: 600 }}>违禁词库</span>
                <Tag style={{ borderRadius: 20, fontSize: 11 }}>共 {rows.length} 条 · 生效中 {tabCounts.active}</Tag>
              </div>
              <div style={{ fontSize: 12, color: '#6b7280', marginTop: 6 }}>
                维护 Listing 违禁词，提供处理动作与替换建议，用于标题、五点、描述及 Search Terms 自查。
              </div>
            </div>
            <Button type="primary" icon={<Plus size={15} />} onClick={openCreateDrawer}>
              新建词条
            </Button>
          </div>
        </Card>

        {/* 主列表：占满剩余高度，表格内部滚动，分页固定底部 */}
        <Card
          style={{ flex: 1, minHeight: 0, display: 'flex', flexDirection: 'column', overflow: 'hidden' }}
          styles={{ body: { flex: 1, minHeight: 0, display: 'flex', flexDirection: 'column', padding: '0 0 12px', overflow: 'hidden' } }}
          title={
            <Tabs
              activeKey={activeTab}
              onChange={setActiveTab}
              style={{ marginBottom: -16 }}
              items={[
                { key: 'all', label: `全部 (${tabCounts.all})` },
                { key: 'active', label: `生效中 (${tabCounts.active})` },
                { key: 'expiring', label: `即将过期 (${tabCounts.expiring})` },
                { key: 'disabled', label: `已停用 (${tabCounts.disabled})` },
                { key: 'draft', label: `我的草稿 (${tabCounts.draft})` },
              ]}
            />
          }
        >
          {/* 筛选区 */}
          <div style={{ padding: '12px 16px', borderBottom: '1px solid #f0f0f0', background: '#fcfcfd', flexShrink: 0 }}>
            <Row gutter={[12, 12]} align="middle">
              <Col xs={24} sm={12} md={7}>
                <Input
                  placeholder="搜索主词"
                  prefix={<Search size={14} color="#9ca3af" />}
                  value={keywordSearch}
                  onChange={e => setKeywordSearch(e.target.value)}
                  allowClear
                />
              </Col>
              <Col xs={24} sm={12} md={5}>
                <Select
                  placeholder="全部站点"
                  value={siteFilter}
                  onChange={setSiteFilter}
                  options={SITE_OPTIONS.map(s => ({ value: s, label: s }))}
                  allowClear
                  style={{ width: '100%' }}
                />
              </Col>
              <Col xs={24} sm={12} md={5}>
                <Select
                  placeholder="全部状态"
                  value={statusFilter}
                  onChange={setStatusFilter}
                  options={[
                    { value: 'active', label: '生效中' },
                    { value: 'expiring', label: '即将过期' },
                    { value: 'expired', label: '已过期' },
                    { value: 'disabled', label: '已停用' },
                    { value: 'draft', label: '草稿' },
                  ]}
                  allowClear
                  style={{ width: '100%' }}
                />
              </Col>
              <Col xs={24} sm={12} md={4}>
                <Button onClick={handleReset} block>重置</Button>
              </Col>
            </Row>
          </div>

          {/* 表格滚动区（表头吸顶） */}
          <div ref={tableWrapRef} style={{ flex: 1, minHeight: 0, overflow: 'auto' }}>
            <Table
              columns={columns}
              dataSource={pageRows}
              rowKey="id"
              size="middle"
              loading={loading}
              pagination={false}
              sticky={{ getContainer: () => tableWrapRef.current ?? window }}
              locale={{ emptyText: <Empty description="暂无词条" /> }}
            />
          </div>

          {/* 分页栏：固定在卡片底部 */}
          <div style={{ flexShrink: 0, display: 'flex', justifyContent: 'flex-end', padding: '12px 16px 0', borderTop: '1px solid #f0f0f0' }}>
            <Pagination
              current={safePage}
              pageSize={PAGE_SIZE}
              total={filteredRows.length}
              showTotal={t => `共 ${t} 条`}
              showSizeChanger={false}
              onChange={setCurrentPage}
            />
          </div>
        </Card>

        {/* 新建/编辑词条抽屉 */}
        <Drawer
          title={
            <div>
              <div style={{ fontSize: 15, fontWeight: 600 }}>{editingId ? '编辑违禁词条' : '新建违禁词条'}</div>
              <div style={{ fontSize: 11.5, color: '#9ca3af', fontWeight: 400, marginTop: 2 }}>
                保存草稿或直接提交，词条按生效时间自动启用
              </div>
            </div>
          }
          placement="right"
          width={560}
          open={drawerOpen}
          onClose={() => setDrawerOpen(false)}
          destroyOnClose
          footer={
            <div style={{ display: 'flex', gap: 8 }}>
              <Button onClick={() => setDrawerOpen(false)}>取消</Button>
              <div style={{ flex: 1 }} />
              <Button disabled={saving} onClick={() => handleSubmit(true)}>保存草稿</Button>
              <Button type="primary" loading={saving} onClick={() => handleSubmit(false)}>提交</Button>
            </div>
          }
        >
          <Form form={form} layout="vertical" size="middle">
            {/* 1. 词条内容 */}
            <SectionTitle num={1} title="词条内容" hint="决定「怎么命中」" />
            <Form.Item name="main_word" label="主词" rules={[{ required: true, message: '请填写主词' }]}>
              <Input placeholder="例如：antibacterial" />
            </Form.Item>

            <div style={{ borderTop: '1px solid #f1f3f5', margin: '8px 0 16px' }} />

            {/* 2. 生效范围 */}
            <SectionTitle num={2} title="生效范围" hint="决定「在哪儿禁」" />
            <Form.Item name="applicable_sites" label="适用站点" rules={[{ required: true, message: '请选择适用站点' }]}>
              <Select
                mode="multiple"
                placeholder="请选择适用站点（可多选）"
                options={SITE_OPTIONS.map(s => ({ value: s, label: s }))}
              />
            </Form.Item>
            <Form.Item name="applicable_positions" label="适用 Listing 位置" rules={[{ required: true, message: '请选择适用位置' }]}>
              <Select
                mode="multiple"
                placeholder="请选择适用 Listing 位置（可多选）"
                options={LOCATION_OPTIONS.map(l => ({ value: l, label: l }))}
              />
            </Form.Item>

            <div style={{ borderTop: '1px solid #f1f3f5', margin: '8px 0 16px' }} />

            {/* 3. 处理策略 */}
            <SectionTitle num={3} title="处理策略" hint="决定「命中后怎么办」" />
            <Form.Item name="recommended_action" label="推荐处理动作" rules={[{ required: true, message: '请选择处理动作' }]}>
              <Select options={ACTION_OPTIONS.map(a => ({ value: a, label: a }))} />
            </Form.Item>
            <Form.Item name="replacement_suggestion" label={<>替换建议 <span style={{ color: '#9ca3af', fontWeight: 400, fontSize: 11 }}>选填</span></>}>
              <Input.TextArea rows={2} placeholder="给出可直接使用的中性表达，例如：hygienic / clean" />
            </Form.Item>

            <div style={{ borderTop: '1px solid #f1f3f5', margin: '8px 0 16px' }} />

            {/* 4. 生效时间 */}
            <SectionTitle num={4} title="生效时间" hint="决定「何时生效」" />
            <Row gutter={16}>
              <Col span={12}>
                <Form.Item name="effective_time" label={<>生效时间 <span style={{ color: '#9ca3af', fontWeight: 400, fontSize: 11 }}>选填</span></>}>
                  <DatePicker showTime style={{ width: '100%' }} format="YYYY-MM-DD HH:mm" />
                </Form.Item>
              </Col>
              <Col span={12}>
                <Form.Item name="expiration_time" label={<>失效时间 <span style={{ color: '#9ca3af', fontWeight: 400, fontSize: 11 }}>选填</span></>}>
                  <DatePicker showTime style={{ width: '100%' }} format="YYYY-MM-DD HH:mm" />
                </Form.Item>
              </Col>
            </Row>
          </Form>
        </Drawer>
    </div>
  )
}

export default ForbiddenWords
