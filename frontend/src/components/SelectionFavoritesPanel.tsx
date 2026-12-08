import React, { useEffect, useState } from 'react'
import {
  Table, Button, Input, Space, Tag, Tooltip, Modal, Form, Switch, Select,
  TimePicker, DatePicker, message, Image, Typography,
} from 'antd'
import {
  StarFilled, SettingOutlined, DeleteOutlined, EyeOutlined, ReloadOutlined,
} from '@ant-design/icons'
import type { ColumnsType } from 'antd/es/table'
import dayjs from 'dayjs'
import { productSelectionApi } from '../api'

const { Text } = Typography

export interface FavoriteItem {
  id: number
  favorite_id: number
  favorite_note: string
  notify_enabled: boolean
  notify_frequency: 'daily' | 'weekly' | 'once'
  notify_time: string
  notify_weekday: number | null
  next_notify_at: string | null
  last_notified_at: string | null
  favorited_at: string | null
  product_title: string
  asin: string
  site: string
  image_url: string
  price: number | null
  rating: number | null
  monthly_sales: number | null
  composite_score: number | null
  status: string
  url: string
  created_at: string
}

interface SelectionFavoritesPanelProps {
  onViewDetail: (selectionId: number) => void
  onChanged: () => void
  refreshKey?: number
}

const WEEKDAY_OPTIONS = [
  { label: '周一', value: 1 },
  { label: '周二', value: 2 },
  { label: '周三', value: 3 },
  { label: '周四', value: 4 },
  { label: '周五', value: 5 },
  { label: '周六', value: 6 },
  { label: '周日', value: 7 },
]

const getCurrencySymbol = (site: string | undefined): string => {
  const s = site || ''
  if (s.includes('德') || s.toLowerCase().includes('de')) return '€'
  if (s.includes('英') || s.toLowerCase().includes('uk')) return '£'
  return '$'
}

const renderNotify = (item: FavoriteItem) => {
  if (!item.notify_enabled) return <Tag>未开启</Tag>
  const next = item.next_notify_at ? `下次提醒：${item.next_notify_at}` : ''
  if (item.notify_frequency === 'weekly') {
    const idx = Math.min(Math.max((item.notify_weekday || 1) - 1, 0), 6)
    return (
      <Tooltip title={next}>
        <Tag color="gold">{`每${WEEKDAY_OPTIONS[idx].label} ${item.notify_time}`}</Tag>
      </Tooltip>
    )
  }
  if (item.notify_frequency === 'once') {
    return (
      <Tooltip title={next}>
        <Tag color="blue">
          {`仅一次 ${item.next_notify_at ? item.next_notify_at.slice(5, 16) : item.notify_time}`}
        </Tag>
      </Tooltip>
    )
  }
  return (
    <Tooltip title={next}>
      <Tag color="gold">{`每天 ${item.notify_time}`}</Tag>
    </Tooltip>
  )
}

const SelectionFavoritesPanel: React.FC<SelectionFavoritesPanelProps> = ({
  onViewDetail,
  onChanged,
  refreshKey = 0,
}) => {
  const [items, setItems] = useState<FavoriteItem[]>([])
  const [loading, setLoading] = useState(false)
  const [total, setTotal] = useState(0)
  const [page, setPage] = useState(1)
  const [pageSize, setPageSize] = useState(20)
  const [searchText, setSearchText] = useState('')
  const [selectedRowKeys, setSelectedRowKeys] = useState<React.Key[]>([])

  // 定时提醒设置弹窗（单条或批量）
  const [reminderOpen, setReminderOpen] = useState(false)
  const [reminderIds, setReminderIds] = useState<number[]>([])
  const [reminderItem, setReminderItem] = useState<FavoriteItem | null>(null)
  const [reminderSubmitting, setReminderSubmitting] = useState(false)
  const [reminderForm] = Form.useForm()
  const notifyFrequency = Form.useWatch('notify_frequency', reminderForm)
  const notifyEnabled = Form.useWatch('notify_enabled', reminderForm)

  const fetchFavorites = async () => {
    setLoading(true)
    try {
      const res = await productSelectionApi.getFavorites({
        page,
        page_size: pageSize,
        search: searchText || undefined,
      })
      if (res.data.success) {
        setItems(res.data.data || [])
        setTotal(res.data.total || 0)
      }
    } catch (e: any) {
      message.error(e.response?.data?.detail || '获取收藏列表失败')
    } finally {
      setLoading(false)
    }
  }

  useEffect(() => {
    fetchFavorites()
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [page, pageSize, searchText, refreshKey])

  const openReminder = (ids: number[], item?: FavoriteItem) => {
    if (ids.length === 0) {
      message.warning('请先勾选要设置提醒的收藏')
      return
    }
    setReminderIds(ids)
    setReminderItem(item || null)
    reminderForm.resetFields()
    if (item) {
      reminderForm.setFieldsValue({
        note: item.favorite_note || '',
        notify_enabled: item.notify_enabled,
        notify_frequency: item.notify_frequency || 'daily',
        notify_time: dayjs(`2000-01-01 ${item.notify_time || '09:00'}`),
        notify_weekday: item.notify_weekday || 1,
        notify_once_at: item.next_notify_at && item.notify_frequency === 'once'
          ? dayjs(item.next_notify_at)
          : null,
      })
    } else {
      reminderForm.setFieldsValue({
        notify_enabled: true,
        notify_frequency: 'daily',
        notify_time: dayjs('2000-01-01 09:00'),
        notify_weekday: 1,
      })
    }
    setReminderOpen(true)
  }

  const handleSaveReminder = async () => {
    try {
      const values = await reminderForm.validateFields()
      const payload = {
        note: values.note === undefined ? undefined : values.note,
        notify_enabled: !!values.notify_enabled,
        notify_frequency: values.notify_frequency,
        notify_time: values.notify_time ? values.notify_time.format('HH:mm') : undefined,
        notify_weekday: values.notify_frequency === 'weekly'
          ? (values.notify_weekday || 1)
          : undefined,
        notify_once_at: values.notify_frequency === 'once' && values.notify_once_at
          ? values.notify_once_at.format('YYYY-MM-DD HH:mm:ss')
          : undefined,
      }
      setReminderSubmitting(true)
      if (reminderItem) {
        await productSelectionApi.updateFavorite(reminderItem.id, payload)
      } else {
        await productSelectionApi.batchUpdateFavoriteSettings({
          selection_ids: reminderIds,
          ...payload,
        })
      }
      message.success('提醒设置已保存')
      setReminderOpen(false)
      setSelectedRowKeys([])
      onChanged()
    } catch (e: any) {
      if (e?.errorFields) return
      message.error(e.response?.data?.detail || '保存提醒设置失败')
    } finally {
      setReminderSubmitting(false)
    }
  }

  const handleRemove = (item: FavoriteItem) => {
    Modal.confirm({
      title: '取消收藏',
      content: `确定将「${item.product_title}」移出收藏夹吗？`,
      okText: '移出',
      okType: 'danger',
      cancelText: '取消',
      onOk: async () => {
        try {
          await productSelectionApi.removeFavorite(item.id)
          message.success('已移出收藏夹')
          if (items.length === 1 && page > 1) setPage(page - 1)
          onChanged()
        } catch (e: any) {
          message.error(e.response?.data?.detail || '取消收藏失败')
        }
      },
    })
  }

  const columns: ColumnsType<FavoriteItem> = [
    {
      title: '商品',
      key: 'product',
      width: 420,
      render: (_: any, record: FavoriteItem) => (
        <div style={{ display: 'flex', gap: 10, alignItems: 'center', textAlign: 'left' }}>
          {record.image_url ? (
            <Image
              src={record.image_url}
              width={48}
              height={48}
              style={{ objectFit: 'contain', borderRadius: 6, flexShrink: 0 }}
              preview={{ mask: null }}
            />
          ) : (
            <div style={{ width: 48, height: 48, background: '#f5f5f5', borderRadius: 6, flexShrink: 0 }} />
          )}
          <div style={{ minWidth: 0 }}>
            <Tooltip title={record.product_title}>
              <a
                onClick={() => onViewDetail(record.id)}
                style={{ display: 'block', overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap', maxWidth: 330 }}
              >
                {record.product_title || '-'}
              </a>
            </Tooltip>
            <Text type="secondary" style={{ fontSize: 12 }}>
              {record.asin || '-'}
            </Text>
          </div>
        </div>
      ),
    },
    {
      title: '站点',
      dataIndex: 'site',
      key: 'site',
      width: 80,
      render: (v: string) => v || '-',
    },
    {
      title: '价格',
      dataIndex: 'price',
      key: 'price',
      width: 90,
      render: (v: number | null, record: FavoriteItem) =>
        v != null ? `${getCurrencySymbol(record.site)}${v.toFixed(2)}` : '-',
    },
    {
      title: '星级',
      dataIndex: 'rating',
      key: 'rating',
      width: 70,
      render: (v: number | null) => (v != null ? v.toFixed(1) : '-'),
    },
    {
      title: '综合评分',
      dataIndex: 'composite_score',
      key: 'composite_score',
      width: 90,
      render: (v: number | null) => {
        if (v == null) return '-'
        const color = v >= 80 ? '#52c41a' : v >= 60 ? '#faad14' : '#ff4d4f'
        return <span style={{ color, fontWeight: 'bold' }}>{v.toFixed(1)}</span>
      },
    },
    {
      title: '备注',
      dataIndex: 'favorite_note',
      key: 'favorite_note',
      width: 160,
      ellipsis: true,
      render: (v: string) => (v ? <Tooltip title={v}>{v}</Tooltip> : '-'),
    },
    {
      title: '定时提醒',
      key: 'notify',
      width: 170,
      render: (_: any, record: FavoriteItem) => renderNotify(record),
    },
    {
      title: '收藏时间',
      dataIndex: 'favorited_at',
      key: 'favorited_at',
      width: 165,
      render: (v: string | null) => (v ? <span style={{ whiteSpace: 'nowrap' }}>{v}</span> : '-'),
    },
    {
      title: '操作',
      key: 'actions',
      width: 210,
      fixed: 'right',
      render: (_: any, record: FavoriteItem) => (
        <Space size="small">
          <Button size="small" icon={<EyeOutlined />} onClick={() => onViewDetail(record.id)}>
            详情
          </Button>
          <Button
            size="small"
            icon={<SettingOutlined />}
            onClick={() => openReminder([record.id], record)}
          >
            提醒
          </Button>
          <Button
            size="small"
            danger
            icon={<DeleteOutlined />}
            onClick={() => handleRemove(record)}
          />
        </Space>
      ),
    },
  ]

  return (
    <div style={{ flex: 1, minHeight: 0, display: 'flex', flexDirection: 'column' }}>
      <div
        style={{
          padding: '10px 16px',
          borderBottom: '1px solid #f0f0f0',
          display: 'flex',
          flexWrap: 'wrap',
          alignItems: 'center',
          gap: 8,
          flexShrink: 0,
        }}
      >
        <Input.Search
          placeholder="搜索收藏商品标题、ASIN、备注..."
          allowClear
          style={{ width: 280 }}
          onSearch={(v) => {
            setSearchText(v)
            setPage(1)
            setSelectedRowKeys([])
          }}
        />
        <Button
          icon={<SettingOutlined />}
          disabled={selectedRowKeys.length === 0}
          onClick={() => openReminder(selectedRowKeys as number[])}
        >
          批量提醒设置({selectedRowKeys.length})
        </Button>
        <Button icon={<ReloadOutlined />} onClick={fetchFavorites}>
          刷新
        </Button>
        <Space size={4} style={{ color: '#8c8c8c', fontSize: 12 }}>
          <StarFilled style={{ color: '#faad14' }} />
          共 {total} 个收藏，提醒到点按姓名推送飞书私聊，未找到同名账号时仅铃铛提醒
        </Space>
      </div>
      <div style={{ flex: 1, minHeight: 0, padding: '0 16px', overflow: 'auto' }}>
        <Table
          className="ps-table"
          size="middle"
          loading={loading}
          rowKey="id"
          dataSource={items}
          columns={columns}
          rowSelection={{
            selectedRowKeys,
            preserveSelectedRowKeys: true,
            onChange: (keys) => setSelectedRowKeys(keys),
          }}
          scroll={{ x: 1450 }}
          pagination={{
            current: page,
            pageSize,
            total,
            showSizeChanger: true,
            showQuickJumper: true,
            showTotal: (t) => `共 ${t} 条`,
          }}
          onChange={(pg) => {
            setPage(pg.current || 1)
            setPageSize(pg.pageSize || 20)
            setSelectedRowKeys([])
          }}
        />
      </div>

      <Modal
        title={reminderItem ? '收藏提醒设置' : `批量提醒设置（${reminderIds.length} 个收藏）`}
        open={reminderOpen}
        onOk={handleSaveReminder}
        onCancel={() => setReminderOpen(false)}
        confirmLoading={reminderSubmitting}
        okText="保存"
        width={520}
        forceRender
      >
        <Form form={reminderForm} layout="vertical" style={{ marginTop: 12 }}>
          <Form.Item
            name="note"
            label="收藏备注"
          >
            <Input.TextArea rows={2} maxLength={500} placeholder="记录关注点，例如：等价格降到 $19.9 再考虑" />
          </Form.Item>
          <Form.Item name="notify_enabled" label="开启定时提醒" valuePropName="checked">
            <Switch />
          </Form.Item>
          {notifyEnabled && (
            <>
              <Form.Item name="notify_frequency" label="提醒频率">
                <Select
                  options={[
                    { label: '每天', value: 'daily' },
                    { label: '每周', value: 'weekly' },
                    { label: '仅一次', value: 'once' },
                  ]}
                />
              </Form.Item>
              {notifyFrequency === 'weekly' && (
                <Form.Item name="notify_weekday" label="提醒日">
                  <Select options={WEEKDAY_OPTIONS} />
                </Form.Item>
              )}
              {notifyFrequency === 'once' ? (
                <Form.Item
                  name="notify_once_at"
                  label="提醒时间"
                  rules={[{ required: true, message: '请选择提醒时间' }]}
                >
                  <DatePicker
                    showTime={{ format: 'HH:mm' }}
                    format="YYYY-MM-DD HH:mm"
                    style={{ width: '100%' }}
                    disabledDate={(d) => d && d.endOf('day').isBefore(dayjs())}
                  />
                </Form.Item>
              ) : (
                <Form.Item
                  name="notify_time"
                  label="提醒时间"
                  rules={[{ required: true, message: '请选择提醒时间' }]}
                >
                  <TimePicker format="HH:mm" style={{ width: '100%' }} minuteStep={5} />
                </Form.Item>
              )}
              <Text type="secondary" style={{ fontSize: 12 }}>
                提醒到点后将按当前账号姓名查找飞书账号并私聊推送；未找到同名账号时仅右上角铃铛提醒。
              </Text>
            </>
          )}
        </Form>
      </Modal>
    </div>
  )
}

export default SelectionFavoritesPanel
