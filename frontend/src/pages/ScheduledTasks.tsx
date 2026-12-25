import {
  Button, Card, Col, Form, Input, InputNumber, Modal, Pagination, Radio, Row, Select, Space, Switch, Table, Tag, Tooltip, Typography, message,
} from 'antd'
import type { ColumnsType } from 'antd/es/table'
import {
  ClockCircleOutlined, PauseCircleOutlined, PlayCircleOutlined, ReloadOutlined, SearchOutlined,
} from '@ant-design/icons'
import { useCallback, useEffect, useMemo, useRef, useState } from 'react'

import { schedulerSettingsApi, SchedulerJobConfig, SchedulerJobParamDef } from '../api'

/**
 * 系统设置 - 定时任务设置
 *
 * 统一配置所有定时任务的开关、执行时间与内容参数。
 * 执行时间采用统一模式编辑器：每天 / 每周 / 每月 / 固定间隔，任何任务都能切换到任意模式。
 * 保存后即时重排 APScheduler，无需重启服务。
 * 布局与媒体任务中心一致：页面根容器锁定视口高度，表体区域独立滚动。
 */
const WEEKDAYS = [
  { value: 'mon', label: '周一' }, { value: 'tue', label: '周二' },
  { value: 'wed', label: '周三' }, { value: 'thu', label: '周四' },
  { value: 'fri', label: '周五' }, { value: 'sat', label: '周六' },
  { value: 'sun', label: '周日' },
]
const MONTH_DAYS = Array.from({ length: 31 }, (_, i) => ({ value: String(i + 1), label: `${i + 1} 日` }))

type TriggerMode = 'daily' | 'weekly' | 'monthly' | 'interval'
const MODE_OPTIONS = [
  { value: 'daily', label: '每天' },
  { value: 'weekly', label: '每周' },
  { value: 'monthly', label: '每月' },
  { value: 'interval', label: '固定间隔' },
]

const pad2 = (n?: number | string) => String(n ?? 0).padStart(2, '0')

// 小时为 cron 表达式（如 20-23,0-7）而非单个数字
const isHourExpr = (h: unknown) => typeof h === 'string' && !/^\d+$/.test(h.trim())

const hourExprText = (h: string) => h.split(',').map((tok) => {
  const [a, b] = tok.trim().split('-')
  return b !== undefined ? `${pad2(a)}-${pad2(b)}时` : `${pad2(a)}时`
}).join('、')

const toList = (v?: number | string | null): string[] => {
  if (v === undefined || v === null || v === '') return []
  return String(v).split(',').map((s) => s.trim()).filter(Boolean)
}

const triggerText = (job: SchedulerJobConfig) => {
  const t = job.trigger || ({} as SchedulerJobConfig['trigger'])
  if (t.type === 'interval') {
    const parts: string[] = []
    if (t.hours) parts.push(`${t.hours} 小时`)
    if (t.minutes) parts.push(`${t.minutes} 分钟`)
    if (t.seconds) parts.push(`${t.seconds} 秒`)
    return parts.length ? `每 ${parts.join(' ')}` : '-'
  }
  const time = isHourExpr(t.hour)
    ? `${hourExprText(String(t.hour))} 每小时第 ${Number(t.minute ?? 0)} 分`
    : `${pad2(t.hour)}:${pad2(t.minute)}`
  const wds = toList(t.day_of_week).map((v) => WEEKDAYS.find((w) => w.value === v)?.label || v)
  if (wds.length) return `每${wds.join('、')} ${time}`
  const days = toList(t.day)
  if (days.length) return `每月 ${days.join('、')} 日 ${time}`
  return `每天 ${time}`
}

const paramSummary = (job: SchedulerJobConfig) => {
  if (!job.param_defs?.length) return []
  return job.param_defs.map((p) => {
    const v = job.params?.[p.key]
    let label = String(v ?? '-')
    if (p.type === 'boolean') label = v ? '是' : '否'
    if (p.type === 'select') label = p.options?.find((o) => o.value === v)?.label ?? label
    return `${p.label}：${label}`
  })
}

const deriveMode = (job: SchedulerJobConfig): TriggerMode => {
  const t = job.trigger
  if (!t || t.type === 'interval') return 'interval'
  if (t.day !== undefined && t.day !== null && t.day !== '') return 'monthly'
  if (t.day_of_week) return 'weekly'
  return 'daily'
}

const ScheduledTasks: React.FC = () => {
  const [jobs, setJobs] = useState<SchedulerJobConfig[]>([])
  const [loading, setLoading] = useState(false)
  const [saving, setSaving] = useState(false)
  const [editing, setEditing] = useState<SchedulerJobConfig | null>(null)
  const [form] = Form.useForm()
  // 搜索与分页（客户端过滤：任务总量固定，无需走后端分页）
  const [keyword, setKeyword] = useState('')
  const [page, setPage] = useState(1)
  const [pageSize, setPageSize] = useState(10)
  // 表格滚动容器的 ref：测量高度作为 scroll.y，表头固定、仅表体滚动
  const scrollDivRef = useRef<HTMLDivElement | null>(null)
  const [tableBodyHeight, setTableBodyHeight] = useState(480)

  useEffect(() => {
    const el = scrollDivRef.current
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

  const load = useCallback(async () => {
    setLoading(true)
    try {
      const res = await schedulerSettingsApi.jobs()
      setJobs(res.data.data || [])
    } catch (e: any) {
      message.error(e?.response?.data?.detail || '加载定时任务失败')
    } finally {
      setLoading(false)
    }
  }, [])

  useEffect(() => { load() }, [load])

  const filteredJobs = useMemo(() => {
    const kw = keyword.trim().toLowerCase()
    if (!kw) return jobs
    return jobs.filter((j) =>
      [j.name, j.group, j.desc || ''].some((s) => s.toLowerCase().includes(kw))
    )
  }, [jobs, keyword])

  // 搜索条件变化时回到第一页
  useEffect(() => { setPage(1) }, [keyword])

  // 当前页数据（分页组件手动切片控制表格渲染范围）
  const pagedJobs = useMemo(() => {
    const start = (page - 1) * pageSize
    return filteredJobs.slice(start, start + pageSize)
  }, [filteredJobs, page, pageSize])

  const stats = useMemo(() => {
    const enabled = jobs.filter((j) => j.enabled)
    const next = jobs
      .map((j) => j.next_run_time)
      .filter(Boolean)
      .sort()[0]
    return { total: jobs.length, enabled: enabled.length, next: next || '-' }
  }, [jobs])

  const toggle = async (job: SchedulerJobConfig, enabled: boolean) => {
    try {
      await schedulerSettingsApi.update(job.id, { enabled })
      message.success(`${job.name} 已${enabled ? '开启' : '关闭'}`)
      load()
    } catch (e: any) {
      message.error(e?.response?.data?.detail || '保存失败')
    }
  }

  const openEdit = (job: SchedulerJobConfig) => setEditing(job)

  // 弹窗挂载后再回填表单，避免 useForm 未连接时 setFieldsValue 丢失
  useEffect(() => {
    if (!editing) return
    const t = editing.trigger
    const params: Record<string, any> = {}
    editing.param_defs?.forEach((p) => { params[p.key] = p.default })
    Object.assign(params, editing.params || {})
    form.resetFields()
    form.setFieldsValue({
      mode: deriveMode(editing),
      hour: t?.hour ?? 9,
      minute: t?.minute ?? 0,
      weekdays: toList(t?.day_of_week as string | undefined),
      days: toList(t?.day as string | undefined),
      hours: t?.hours ?? 1,
      minutes: t?.minutes ?? 0,
      seconds: t?.seconds ?? 0,
      params,
    })
  }, [editing, form])

  const buildTrigger = (v: any): SchedulerJobConfig['trigger'] => {
    if (v.mode === 'interval') {
      return {
        type: 'interval',
        hours: Number(v.hours) || 0,
        minutes: Number(v.minutes) || 0,
        seconds: Number(v.seconds) || 0,
      }
    }
    const rawHour = v.hour
    const hour = typeof rawHour === 'string'
      ? (/^\d+$/.test(rawHour.trim()) ? Number(rawHour.trim()) : rawHour.trim())
      : (Number(rawHour) || 0)
    const trigger: SchedulerJobConfig['trigger'] = {
      type: 'cron', hour, minute: Number(v.minute) || 0,
    }
    if (v.mode === 'weekly') trigger.day_of_week = (v.weekdays || []).join(',')
    if (v.mode === 'monthly') trigger.day = (v.days || []).join(',')
    return trigger
  }

  const submit = async () => {
    if (!editing) return
    try {
      const v = await form.validateFields()
      setSaving(true)
      await schedulerSettingsApi.update(editing.id, {
        trigger: buildTrigger(v),
        params: v.params || {},
      })
      message.success('已保存，立即生效')
      setEditing(null)
      load()
    } catch (e: any) {
      if (e?.errorFields) return
      message.error(e?.response?.data?.detail || '保存失败')
    } finally {
      setSaving(false)
    }
  }

  const renderParamField = (p: SchedulerJobParamDef) => {
    if (p.type === 'boolean') {
      return <Form.Item key={p.key} name={['params', p.key]} label={p.label} valuePropName="checked">
        <Switch />
      </Form.Item>
    }
    if (p.type === 'select') {
      return <Form.Item key={p.key} name={['params', p.key]} label={p.label}>
        <Select options={p.options} style={{ width: '100%' }} />
      </Form.Item>
    }
    if (p.type === 'number') {
      return <Form.Item key={p.key} name={['params', p.key]} label={p.label}>
        <InputNumber min={p.min ?? 0} max={p.max ?? 100} style={{ width: '100%' }} />
      </Form.Item>
    }
    return (
      <Form.Item key={p.key} name={['params', p.key]} label={p.label}>
        <Input placeholder={`请输入${p.label}`} />
      </Form.Item>
    )
  }

  const columns: ColumnsType<SchedulerJobConfig> = [
    {
      title: '任务名称', dataIndex: 'name', width: 230,
      render: (v: string, job) => (
        <Space size={6}>
          <span style={{ fontWeight: 500 }}>{v}</span>
          {!job.enabled && <Tag color="default">已暂停</Tag>}
        </Space>
      ),
    },
    { title: '分组', dataIndex: 'group', width: 90, render: (v: string) => <Tag color="blue">{v || '-'}</Tag> },
    {
      title: '描述', dataIndex: 'desc', ellipsis: { showTitle: false },
      render: (v: string) => v
        ? <Tooltip title={v} placement="topLeft"><span style={{ color: '#595959' }}>{v}</span></Tooltip>
        : <span style={{ color: '#bfbfbf' }}>-</span>,
    },
    {
      title: '开关', dataIndex: 'enabled', width: 80,
      render: (v: boolean, job) => <Switch size="small" checked={v} onChange={(c) => toggle(job, c)} />,
    },
    {
      title: '执行时间', width: 180,
      render: (_, job) => (
        <Space size={6} style={{ color: job.enabled ? '#262626' : '#bfbfbf' }}>
          <ClockCircleOutlined />
          <span>{triggerText(job)}</span>
        </Space>
      ),
    },
    {
      title: '内容参数',
      render: (_, job) => {
        const items = paramSummary(job)
        if (!items.length) return <span style={{ color: '#bfbfbf' }}>-</span>
        return <Space size={[6, 6]} wrap>
          {items.map((t) => <Tag key={t} bordered={false} style={{ marginInlineEnd: 0 }}>{t}</Tag>)}
        </Space>
      },
    },
    {
      title: '下次运行', dataIndex: 'next_run_time', width: 165,
      render: (v: string | null, job) => v
        ? <span style={{ color: '#595959' }}>{v}</span>
        : <span style={{ color: '#bfbfbf' }}>{job.enabled ? '待计算' : '已暂停'}</span>,
    },
    {
      title: '操作', width: 80, fixed: 'right',
      render: (_, job) => <Button type="link" size="small" onClick={() => openEdit(job)}>编辑</Button>,
    },
  ]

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
      <Card size="small" style={{ flexShrink: 0 }}>
        <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 16 }}>
          <div>
            <Typography.Title level={5} style={{ margin: 0 }}>
              <ClockCircleOutlined style={{ marginRight: 8 }} />
              定时任务设置
            </Typography.Title>
            <Typography.Text type="secondary" style={{ fontSize: 12 }}>
              统一管理平台所有定时任务的开关、执行时间与内容参数，保存后立即生效，无需重启服务。
            </Typography.Text>
          </div>
          <Space size={12}>
            <Space size={4} style={{ fontSize: 12, color: '#595959' }}>
              <PlayCircleOutlined style={{ color: '#52c41a' }} /> 运行中 {stats.enabled}
              <span style={{ color: '#d9d9d9' }}>|</span>
              <PauseCircleOutlined style={{ color: '#bfbfbf' }} /> 暂停 {stats.total - stats.enabled}
              <span style={{ color: '#d9d9d9' }}>|</span>
              下次执行 {stats.next}
            </Space>
            <Input
              allowClear
              prefix={<SearchOutlined style={{ color: '#bfbfbf' }} />}
              placeholder="搜索任务名称 / 分组 / 描述"
              value={keyword}
              onChange={(e) => setKeyword(e.target.value)}
              style={{ width: 240 }}
            />
            <Button icon={<ReloadOutlined />} onClick={load}>刷新</Button>
          </Space>
        </div>
      </Card>

      <Card
        size="small"
        style={{ flex: 1, minHeight: 0, display: 'flex', flexDirection: 'column' }}
        styles={{ body: { flex: 1, minHeight: 0, padding: 0, display: 'flex', flexDirection: 'column' } }}
      >
        {/* 表体内部滚动（scroll.y 固定表头），分页栏固定在卡片最底部 */}
        <div ref={scrollDivRef} style={{ flex: 1, minHeight: 0, overflow: 'hidden' }}>
          <Table<SchedulerJobConfig>
            rowKey="id"
            size="small"
            loading={loading}
            columns={columns}
            dataSource={pagedJobs}
            pagination={false}
            scroll={{ x: 1000, y: tableBodyHeight }}
          />
        </div>
        <div
          style={{
            flexShrink: 0,
            borderTop: '1px solid #f0f0f0',
            padding: '10px 16px',
            display: 'flex',
            justifyContent: 'flex-end',
            background: '#fff',
            borderRadius: '0 0 8px 8px',
          }}
        >
          <Pagination
            size="small"
            current={page}
            pageSize={pageSize}
            total={filteredJobs.length}
            showSizeChanger
            pageSizeOptions={[10, 20, 50]}
            showTotal={(t) => `共 ${t} 条${keyword.trim() ? `（筛选自 ${jobs.length} 条）` : ''}`}
            onChange={(p, ps) => { setPage(p); setPageSize(ps) }}
          />
        </div>
      </Card>

      <Modal
        open={!!editing}
        title={`编辑定时任务 · ${editing?.name || ''}`}
        width={640}
        onCancel={() => setEditing(null)}
        onOk={submit}
        confirmLoading={saving}
        okText="保存并生效"
        cancelText="取消"
        destroyOnClose
        maskClosable={false}
      >
        {editing && (
          <Form form={form} layout="vertical" requiredMark={false} style={{ marginTop: 8 }}>
            <div style={{ fontWeight: 600, marginBottom: 12, color: '#262626' }}>执行时间</div>
            <Form.Item name="mode" style={{ marginBottom: 16 }}>
              <Radio.Group optionType="button" buttonStyle="solid" options={MODE_OPTIONS} />
            </Form.Item>
            <Form.Item noStyle shouldUpdate={(p, c) => p.mode !== c.mode}>
              {({ getFieldValue }) => {
                const mode = getFieldValue('mode')
                if (mode === 'interval') {
                  return (
                    <Row gutter={16}>
                      <Col span={8}>
                        <Form.Item
                          name="hours" label="间隔（小时）"
                          dependencies={['minutes', 'seconds']}
                          rules={[{
                            validator: (_, val) => {
                              const m = Number(getFieldValue('minutes') || 0)
                              const s = Number(getFieldValue('seconds') || 0)
                              return Number(val || 0) > 0 || m > 0 || s > 0
                                ? Promise.resolve()
                                : Promise.reject(new Error('间隔时间必须大于 0'))
                            },
                          }]}
                        >
                          <InputNumber min={0} max={8760} style={{ width: '100%' }} />
                        </Form.Item>
                      </Col>
                      <Col span={8}>
                        <Form.Item name="minutes" label="间隔（分钟）">
                          <InputNumber min={0} max={59} style={{ width: '100%' }} />
                        </Form.Item>
                      </Col>
                      <Col span={8}>
                        <Form.Item name="seconds" label="间隔（秒）">
                          <InputNumber min={0} max={59} style={{ width: '100%' }} />
                        </Form.Item>
                      </Col>
                    </Row>
                  )
                }
                return (
                  <Row gutter={16}>
                    {(mode === 'weekly' || mode === 'monthly') && (
                      <Col span={24}>
                        <Form.Item
                          name={mode === 'weekly' ? 'weekdays' : 'days'}
                          label={mode === 'weekly' ? '执行日（可多选）' : '每月几号（可多选）'}
                          rules={[{ required: true, message: mode === 'weekly' ? '请至少选择一个执行日' : '请至少选择一个日期' }]}
                        >
                          <Select
                            mode="multiple"
                            options={mode === 'weekly' ? WEEKDAYS : MONTH_DAYS}
                            placeholder={mode === 'weekly' ? '选择星期' : '选择日期'}
                          />
                        </Form.Item>
                      </Col>
                    )}
                    <Col span={12}>
                      <Form.Item name="hour" label="小时" rules={[{ required: true, message: '请填写小时' }]}>
                        {isHourExpr(editing?.trigger?.hour)
                          ? <Input placeholder="小时表达式，如 20-23,0-7" />
                          : <InputNumber min={0} max={23} style={{ width: '100%' }} />}
                      </Form.Item>
                    </Col>
                    <Col span={12}>
                      <Form.Item name="minute" label="分钟" rules={[{ required: true, message: '请填写分钟' }]}>
                        <InputNumber min={0} max={59} style={{ width: '100%' }} />
                      </Form.Item>
                    </Col>
                  </Row>
                )
              }}
            </Form.Item>

            {!!editing.param_defs?.length && (
              <>
                <div style={{ fontWeight: 600, margin: '8px 0 12px', color: '#262626' }}>内容参数</div>
                <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', columnGap: 16 }}>
                  {editing.param_defs.map(renderParamField)}
                </div>
              </>
            )}

            <Typography.Text type="secondary" style={{ fontSize: 12 }}>
              保存后任务将按新的时间与参数立即调度。
            </Typography.Text>
          </Form>
        )}
      </Modal>
    </div>
  )
}

export default ScheduledTasks
