import React, { useEffect, useState } from 'react'
import {
  Card, Button, Spin, Tag, Typography, Space, Input, Empty, Modal, Pagination, message,
  Tabs, Select, Radio, Table, Tooltip, Dropdown,
} from 'antd'
import type { ColumnsType } from 'antd/es/table'
import type { TableRowSelection } from 'antd/es/table/interface'
import {
  DeleteOutlined, VideoCameraOutlined, LinkOutlined, PauseCircleOutlined,
  RedoOutlined, RocketOutlined, CheckOutlined, CloseOutlined, StopOutlined, DownOutlined,
} from '@ant-design/icons'
import BindProductModal from '../components/BindProductModal'
import CompareVideoModal from '../components/CompareVideoModal'
import { aiCreationApi, VideoUpscaleTask } from '../api'
import { snapDimsToStandardRatio } from '../utils/videoAspect'
import { useAuth } from '../contexts/AuthContext'

const { Text } = Typography

const PAGE_SIZE_DEFAULT = 20

// 耗时格式化：60 秒内显示「N 秒」，超过显示「N 分 M 秒」
const formatCost = (s?: number | null): string => {
  if (s == null) return '-'
  if (s < 60) return `${s} 秒`
  return `${Math.floor(s / 60)} 分 ${s % 60} 秒`
}

// 审批状态展示样式（历史记录 approval_status 为空，后端已归一为 approved）
const APPROVAL_META: Record<string, { label: string; color: string }> = {
  pending: { label: '待审批', color: 'orange' },
  approved: { label: '已通过', color: 'success' },
  rejected: { label: '已驳回', color: 'error' },
}

const approvalOf = (t: VideoUpscaleTask): 'pending' | 'approved' | 'rejected' =>
  (t.approval_status as 'pending' | 'approved' | 'rejected') || 'approved'

const UpscaleCenter: React.FC = () => {
  const { hasPermission, user } = useAuth()
  const canApprove = hasPermission('upscale:approve')
  const [tasks, setTasks] = useState<VideoUpscaleTask[]>([])
  const [loading, setLoading] = useState(false)
  const [page, setPage] = useState(1)
  const [pageSize, setPageSize] = useState(PAGE_SIZE_DEFAULT)
  const [total, setTotal] = useState(0)
  const [keyword, setKeyword] = useState('')
  // 审批状态页签：all=全部 / pending=待审批 / approved=已通过 / rejected=已驳回
  const [approvalFilter, setApprovalFilter] = useState<'all' | 'pending' | 'approved' | 'rejected'>('all')
  const [approvalCounts, setApprovalCounts] = useState({ pending: 0, approved: 0, rejected: 0, all: 0 })
  // 绑定状态页签：all=全部 / unbound=未绑定 / bound=已绑定
  const [bindFilter, setBindFilter] = useState<'all' | 'unbound' | 'bound'>('all')
  // 搜索框输入内容（回车/点搜索按钮后才应用到 keyword 触发查询，与媒体任务中心一致）
  const [keywordInput, setKeywordInput] = useState('')
  const [previewTask, setPreviewTask] = useState<VideoUpscaleTask | null>(null)
  const [bindOpen, setBindOpen] = useState(false)
  const [bindUrl, setBindUrl] = useState('')
  const [bindTitle, setBindTitle] = useState('')
  const [downloadingId, setDownloadingId] = useState<number | null>(null)
  const [cancellingId, setCancellingId] = useState<number | null>(null)
  // 审批操作中的申请 id（通过/驳回/撤销共用一个，避免重复点击）
  const [actingId, setActingId] = useState<number | null>(null)
  // 勾选批量审批：只允许勾选「待审批」的申请（有审批权时才会出现勾选框）
  const [selectedIds, setSelectedIds] = useState<number[]>([])
  const [batchActing, setBatchActing] = useState(false)
  // 驳回弹窗（单条=1 个 target，批量=勾选的多条，共用同一个原因输入框）
  const [rejectTargets, setRejectTargets] = useState<VideoUpscaleTask[]>([])
  const [rejectReason, setRejectReason] = useState('')
  // 插队弹窗：排队任务选择「取消当前执行中任务」或「等待当前执行中任务完成后执行」
  const [prioritizeTask, setPrioritizeTask] = useState<VideoUpscaleTask | null>(null)
  const [prioritizeMode, setPrioritizeMode] = useState<'interrupt' | 'wait'>('interrupt')
  const [prioritizingId, setPrioritizingId] = useState<number | null>(null)
  // 失败任务重试中标记（一次只允许一个重试请求，防止重复提交）
  const [retryingId, setRetryingId] = useState<number | null>(null)

  const loadTasks = async (
    p = page,
    size = pageSize,
    kw = keyword,
    bind = bindFilter,
    approval = approvalFilter,
  ) => {
    setLoading(true)
    try {
      const resp = await aiCreationApi.listUpscaleTasks(p, size, kw, bind, approval)
      const items = resp.data.data.items || []
      setTasks(items)
      // 轮询/翻页后剔除已不在本页待审批状态的勾选项（已被他人审批、驳回或换页）
      setSelectedIds((prev) =>
        prev.filter((id) => items.some((t) => t.id === id && approvalOf(t) === 'pending')),
      )
      setTotal(resp.data.data.total || 0)
      if (resp.data.data.approval_counts) {
        const c = resp.data.data.approval_counts
        setApprovalCounts({
          pending: c.pending || 0,
          approved: c.approved || 0,
          rejected: c.rejected || 0,
          all: c.all || 0,
        })
      }
    } catch {
      // 拉取失败时保留原列表
    } finally {
      setLoading(false)
    }
  }

  // 审批状态页签切换：回到第 1 页重新加载
  const handleApprovalFilterChange = (v: 'all' | 'pending' | 'approved' | 'rejected') => {
    setApprovalFilter(v)
    setPage(1)
    loadTasks(1, pageSize, keyword, bindFilter, v)
  }

  // 绑定状态页签切换：回到第 1 页重新加载
  const handleBindFilterChange = (v: 'all' | 'unbound' | 'bound') => {
    setBindFilter(v)
    setPage(1)
    loadTasks(1, pageSize, keyword, v, approvalFilter)
  }

  useEffect(() => {
    loadTasks()
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])

  // 有进行中的任务时每 15 秒轮询刷新
  useEffect(() => {
    const hasPending = tasks.some((t) => t.status === '排队中' || t.status === '处理中')
    if (!hasPending) return
    const timer = window.setInterval(() => loadTasks(), 15000)
    return () => window.clearInterval(timer)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [tasks, page, pageSize, keyword, bindFilter, approvalFilter])

  // ===== 审批：通过（确认后立即排队处理）=====
  const confirmApprove = (item: VideoUpscaleTask) => {
    Modal.confirm({
      title: '通过该高清申请？',
      content: `「${item.title || '高清申请'}」通过后立即进入 ComfyUI 排队处理。`,
      centered: true,
      okText: '通过',
      cancelText: '取消',
      onOk: async () => {
        setActingId(item.id)
        try {
          const resp = await aiCreationApi.approveUpscaleTask(item.id)
          message.success(resp.data.message || '已通过，任务开始排队处理')
          loadTasks()
        } catch (e: any) {
          message.error(e?.response?.data?.detail || '审批失败，请稍后重试')
        } finally {
          setActingId(null)
        }
      },
    })
  }

  // ===== 批量通过（勾选多条待审批申请）=====
  const confirmBatchApprove = () => {
    const ids = [...selectedIds]
    if (!ids.length || batchActing) return
    Modal.confirm({
      title: `批量通过 ${ids.length} 条高清申请？`,
      content: '通过后这些申请会依次进入 ComfyUI 排队处理。',
      centered: true,
      okText: '全部通过',
      cancelText: '取消',
      onOk: async () => {
        setBatchActing(true)
        try {
          const resp = await aiCreationApi.batchApproveUpscaleTasks(ids)
          const d = resp.data
          if (d.skipped) message.warning(d.message)
          else message.success(d.message || `已通过 ${d.processed} 条申请`)
          setSelectedIds([])
          loadTasks()
        } catch (e: any) {
          message.error(e?.response?.data?.detail || '批量审批失败，请稍后重试')
        } finally {
          setBatchActing(false)
        }
      },
    })
  }

  const openRejectModal = (item: VideoUpscaleTask) => {
    setRejectReason('')
    setRejectTargets([item])
  }

  const openBatchRejectModal = () => {
    if (!selectedIds.length) return
    const targets = tasks.filter((t) => selectedIds.includes(t.id))
    setRejectReason('')
    setRejectTargets(targets)
  }

  const handleRejectSubmit = async () => {
    if (!rejectTargets.length) return
    const ids = rejectTargets.map((t) => t.id)
    setActingId(ids[0])
    setBatchActing(ids.length > 1)
    try {
      if (ids.length === 1) {
        const resp = await aiCreationApi.rejectUpscaleTask(ids[0], rejectReason.trim())
        message.success(resp.data.message || '已驳回该申请')
      } else {
        const resp = await aiCreationApi.batchRejectUpscaleTasks(ids, rejectReason.trim())
        const d = resp.data
        if (d.skipped) message.warning(d.message)
        else message.success(d.message || `已驳回 ${d.processed} 条申请`)
      }
      setRejectTargets([])
      setSelectedIds([])
      loadTasks()
    } catch (e: any) {
      message.error(e?.response?.data?.detail || '驳回失败，请稍后重试')
    } finally {
      setActingId(null)
      setBatchActing(false)
    }
  }

  // 申请人撤销待审批申请
  const confirmWithdraw = (item: VideoUpscaleTask) => {
    Modal.confirm({
      title: '撤销该高清申请？',
      content: `「${item.title || '高清申请'}」将被撤销，需要重新提交申请。`,
      centered: true,
      okText: '撤销申请',
      okButtonProps: { danger: true },
      cancelText: '再想想',
      onOk: async () => {
        setActingId(item.id)
        try {
          const resp = await aiCreationApi.withdrawUpscaleTask(item.id)
          message.success(resp.data.message || '已撤销该申请')
          loadTasks()
        } catch (e: any) {
          message.error(e?.response?.data?.detail || '撤销失败，请稍后重试')
        } finally {
          setActingId(null)
        }
      },
    })
  }

  // 失败任务重试：在原记录上重置状态并重新入队（不产生新记录）
  const retryTask = async (item: VideoUpscaleTask) => {
    if (retryingId != null) return
    setRetryingId(item.id)
    try {
      const resp = await aiCreationApi.retryUpscaleTask(item.id)
      loadTasks()
      message.success(resp.data.message || '已重新提交超分任务，排队中')
    } catch (e: any) {
      message.error(e?.response?.data?.detail || '重试失败，请稍后再试')
    } finally {
      setRetryingId(null)
    }
  }

  // 取消排队中/处理中的任务：确认后调用取消接口（同步移除/中断 ComfyUI 任务）
  const confirmCancel = (item: VideoUpscaleTask) => {
    Modal.confirm({
      title: '取消该任务？',
      content: `「${item.title || '超分任务'}」将被取消，ComfyUI 中排队/执行中的任务也会同步移除，确定继续吗？`,
      centered: true,
      okText: '取消任务',
      okButtonProps: { danger: true },
      cancelText: '再想想',
      onOk: async () => {
        setCancellingId(item.id)
        try {
          const resp = await aiCreationApi.cancelUpscaleTask(item.id)
          message.success(resp.data.message || '任务已取消')
          loadTasks()
        } catch (e: any) {
          message.error(e?.response?.data?.detail || '取消失败，请稍后重试')
        } finally {
          setCancellingId(null)
        }
      },
    })
  }

  // ===== 排队任务插队：弹窗选择插队方式后调用后端重排 ComfyUI 队列 =====
  const openPrioritizeModal = (item: VideoUpscaleTask) => {
    setPrioritizeMode('interrupt')
    setPrioritizeTask(item)
  }

  const handlePrioritizeSubmit = async () => {
    if (!prioritizeTask || prioritizingId != null) return
    setPrioritizingId(prioritizeTask.id)
    try {
      const resp = await aiCreationApi.prioritizeUpscaleTask(prioritizeTask.id, prioritizeMode)
      message.success(resp.data.message || '已插队')
      setPrioritizeTask(null)
      loadTasks()
    } catch (e: any) {
      message.error(e?.response?.data?.detail || '插队失败，请稍后重试')
    } finally {
      setPrioritizingId(null)
    }
  }

  // 下载源视频/超分结果（入口：对比弹窗「更多」菜单）：走后端代理流式下载（跨域 <a download> 不生效）
  const handleDownload = async (item: VideoUpscaleTask, target: 'source' | 'result' = 'source') => {
    if (downloadingId != null) return
    const useTarget = target === 'result' && !item.video_url ? 'source' : target
    setDownloadingId(item.id)
    message.loading({ content: '正在下载视频，请稍候...', key: `dl-${item.id}`, duration: 0 })
    try {
      const res = await aiCreationApi.downloadUpscaleVideo(item.id, useTarget)
      const url = window.URL.createObjectURL(new Blob([res.data], { type: 'video/mp4' }))
      const link = document.createElement('a')
      link.href = url
      // 优先使用后端返回的文件名（产品名称_视频类型_站点_高清处理.mp4）
      const disposition: string = res.headers['content-disposition'] || ''
      const match = disposition.match(/filename\*?=(?:UTF-8'')?([^;]+)/)
      link.download = match
        ? decodeURIComponent(match[1].trim().replace(/^["']|["']$/g, ''))
        : `${item.title || `upscale-${item.id}`}_${useTarget === 'result' ? '高清处理' : '源视频'}.mp4`
      document.body.appendChild(link)
      link.click()
      document.body.removeChild(link)
      window.URL.revokeObjectURL(url)
      message.success('下载成功')
    } catch {
      message.error('下载失败，请稍后重试')
    } finally {
      message.destroy(`dl-${item.id}`)
      setDownloadingId(null)
    }
  }

  const removeTask = (id: number) => {
    Modal.confirm({
      title: '确认删除',
      content: '删除后不可恢复，确定要删除该条高清处理记录吗？',
      centered: true,
      okText: '删除',
      okButtonProps: { danger: true },
      cancelText: '取消',
      onOk: async () => {
        try {
          await aiCreationApi.deleteUpscaleTask(id)
          if (tasks.length <= 1 && page > 1) {
            setPage(page - 1)
            loadTasks(page - 1)
          } else {
            loadTasks()
          }
        } catch {
          message.error('删除失败，请稍后重试')
        }
      },
    })
  }

  // 源尺寸回显：历史记录按提交时的估算尺寸存储，先就近归一到标准比例（与成片严格裁剪一致）
  const sourceRes = (t: VideoUpscaleTask): { w: number; h: number } | null => {
    if (!t.source_width || !t.source_height) return null
    return snapDimsToStandardRatio(t.source_width, t.source_height)
  }

  const sourceResText = (t: VideoUpscaleTask): string => {
    const res = sourceRes(t)
    return res ? `${res.w}×${res.h}` : '-'
  }

  const targetRes = (t: VideoUpscaleTask): string => {
    const res = sourceRes(t)
    if (!res || !t.scale) return '-'
    const even = (v: number) => Math.max(2, Math.round(v / 2) * 2)
    return `${even(res.w * t.scale)}×${even(res.h * t.scale)}`
  }

  // 表格小缩略视频：悬停播放（源/结果各自独立，不做帧同步）
  const miniVideo = (url: string, task: VideoUpscaleTask) => (
    <video
      src={url}
      muted
      loop
      playsInline
      preload="metadata"
      onClick={() => setPreviewTask(task)}
      onMouseEnter={(e) => (e.currentTarget as HTMLVideoElement).play().catch(() => {})}
      onMouseLeave={(e) => {
        const v = e.currentTarget as HTMLVideoElement
        v.pause()
        try {
          v.currentTime = 0
        } catch {
          /* ignore */
        }
      }}
      style={{
        width: 96,
        height: 54,
        background: '#000',
        borderRadius: 4,
        display: 'block',
        cursor: 'pointer',
        objectFit: 'cover',
      }}
    />
  )

  // 「处理状态」单元格：审批未通过时展示「—」，执行中展示排队位置
  const renderRunStatus = (item: VideoUpscaleTask) => {
    if (approvalOf(item) === 'pending') return <Text type="secondary">—</Text>
    if (approvalOf(item) === 'rejected') return <Text type="secondary">—</Text>
    if (item.status === '排队中') {
      return (
        <span style={{ display: 'inline-flex', alignItems: 'center', gap: 6 }}>
          <Spin size="small" />
          <Text style={{ fontSize: 12 }}>
            排队中{item.queue_ahead != null ? ` · 前方${item.queue_ahead}条` : ''}
          </Text>
        </span>
      )
    }
    if (item.status === '处理中') {
      return (
        <span style={{ display: 'inline-flex', alignItems: 'center', gap: 6 }}>
          <Spin size="small" />
          <Text style={{ fontSize: 12 }}>处理中</Text>
        </span>
      )
    }
    if (item.status === '已完成') {
      return (
        <Space direction="vertical" size={2}>
          <Tag color="success" style={{ marginRight: 0 }}>已完成</Tag>
          {item.cost_seconds != null && (
            <Text type="secondary" style={{ fontSize: 12 }}>耗时 {formatCost(item.cost_seconds)}</Text>
          )}
        </Space>
      )
    }
    if (item.status === '失败') {
      return (
        <Space direction="vertical" size={2}>
          <Tag color="error" style={{ marginRight: 0 }}>失败</Tag>
          {item.error_message && (
            <Tooltip title={item.error_message}>
              <Text type="danger" style={{ fontSize: 12 }} ellipsis>
                {item.error_message}
              </Text>
            </Tooltip>
          )}
        </Space>
      )
    }
    return <Text type="secondary">{item.status || '-'}</Text>
  }

  const columns: ColumnsType<VideoUpscaleTask> = [
    {
      title: '品名 / 提交',
      key: 'title',
      width: 220,
      render: (_, item) => (
        <Space direction="vertical" size={2} style={{ minWidth: 0 }}>
          <Text strong style={{ fontSize: 13 }} ellipsis={{ tooltip: item.title }}>
            {item.title || '-'}
          </Text>
          <Text type="secondary" style={{ fontSize: 12 }}>
            {item.creator_name || '-'} · {item.created_at || '-'}
          </Text>
        </Space>
      ),
    },
    {
      title: '规格',
      key: 'spec',
      width: 150,
      render: (_, item) => (
        <Space direction="vertical" size={2}>
          <Text style={{ fontSize: 12 }}>
            {item.source_width && item.source_height ? sourceResText(item) : '-'} → {targetRes(item)}
          </Text>
          <Text type="secondary" style={{ fontSize: 12 }}>
            放大 {item.scale ? `×${Number(item.scale.toFixed(2))}` : '-'}
          </Text>
        </Space>
      ),
    },
    {
      title: '视频',
      key: 'video',
      width: 210,
      render: (_, item) => (
        <Space size={8}>
          {item.source_video_url ? (
            <Space direction="vertical" size={2}>
              {miniVideo(item.source_video_url, item)}
              <Text type="secondary" style={{ fontSize: 11 }}>源视频</Text>
            </Space>
          ) : null}
          {item.video_url ? (
            <Space direction="vertical" size={2}>
              {miniVideo(item.video_url, item)}
              <Text type="secondary" style={{ fontSize: 11 }}>超分结果</Text>
            </Space>
          ) : null}
        </Space>
      ),
    },
    {
      title: '备注',
      key: 'remark',
      width: 180,
      render: (_, item) =>
        item.remark ? (
          <Tooltip title={item.remark}>
            <Text style={{ fontSize: 12, maxWidth: 168, display: 'block' }} ellipsis>
              {item.remark}
            </Text>
          </Tooltip>
        ) : (
          <Text type="secondary">—</Text>
        ),
    },
    {
      title: '审批',
      key: 'approval',
      width: 170,
      render: (_, item) => {
        const meta = APPROVAL_META[approvalOf(item)]
        return (
          <Space direction="vertical" size={2}>
            <Tag color={meta.color} style={{ marginRight: 0 }}>{meta.label}</Tag>
            {item.reviewer_name && (
              <Text type="secondary" style={{ fontSize: 12 }}>
                {item.reviewer_name}
                {item.reviewed_at ? ` · ${item.reviewed_at}` : ''}
              </Text>
            )}
            {approvalOf(item) === 'rejected' && item.reject_reason && (
              <Tooltip title={item.reject_reason}>
                <Text type="danger" style={{ fontSize: 12, maxWidth: 150 }} ellipsis>
                  {item.reject_reason}
                </Text>
              </Tooltip>
            )}
          </Space>
        )
      },
    },
    {
      title: '处理状态',
      key: 'status',
      width: 150,
      render: (_, item) => renderRunStatus(item),
    },
    {
      title: '绑定',
      key: 'bound',
      width: 90,
      render: (_, item) =>
        item.status === '已完成'
          ? item.bound
            ? <Tag color="success" style={{ marginRight: 0 }}>已绑定</Tag>
            : <Tag style={{ marginRight: 0, color: '#999' }}>未绑定</Tag>
          : <Text type="secondary">—</Text>,
    },
    {
      title: '操作',
      key: 'action',
      width: 240,
      fixed: 'right',
      render: (_, item) => {
        const pending = approvalOf(item) === 'pending'
        return (
          <Space size={4} wrap>
            {pending && canApprove && (
              <>
                <Button
                  type="primary"
                  size="small"
                  icon={<CheckOutlined />}
                  loading={actingId === item.id}
                  disabled={actingId != null}
                  onClick={() => confirmApprove(item)}
                >
                  通过
                </Button>
                <Button
                  size="small"
                  danger
                  icon={<CloseOutlined />}
                  disabled={actingId != null}
                  onClick={() => openRejectModal(item)}
                >
                  驳回
                </Button>
              </>
            )}
            {/* 撤销申请：仅申请人本人可见（后端同样校验归属，管理员可代撤） */}
            {pending && !canApprove && item.user_id === user?.id && (
              <Button
                size="small"
                icon={<StopOutlined />}
                loading={actingId === item.id}
                disabled={actingId != null}
                onClick={() => confirmWithdraw(item)}
              >
                撤销申请
              </Button>
            )}
            {item.status === '已完成' && item.source_video_url && (
              <Button
                size="small"
                icon={<LinkOutlined />}
                onClick={() => {
                  // 优先绑定超分结果，无结果时绑定源视频
                  setBindUrl(item.video_url || item.source_video_url)
                  setBindTitle(item.title || '')
                  setBindOpen(true)
                }}
              >
                绑定至产品
              </Button>
            )}
            {item.status === '排队中' && hasPermission('upscale:prioritize') && (
              <Button
                size="small"
                icon={<RocketOutlined />}
                loading={prioritizingId === item.id}
                disabled={prioritizingId != null}
                onClick={() => openPrioritizeModal(item)}
              >
                插队
              </Button>
            )}
            {(item.status === '排队中' || item.status === '处理中') && (
              <Button
                size="small"
                danger
                icon={<PauseCircleOutlined />}
                loading={cancellingId === item.id}
                onClick={() => confirmCancel(item)}
              >
                取消
              </Button>
            )}
            {item.status === '失败' && (
              <Button
                size="small"
                icon={<RedoOutlined />}
                loading={retryingId === item.id}
                disabled={retryingId != null}
                onClick={() => retryTask(item)}
              >
                重试
              </Button>
            )}
            {hasPermission('media:delete_video') && (
              <Button
                type="text"
                size="small"
                icon={<DeleteOutlined />}
                onClick={() => removeTask(item.id)}
              />
            )}
          </Space>
        )
      },
    },
  ]

  // 勾选批量审批：只允许勾选「待审批」的申请（有审批权时才会出现勾选框）
  const rowSelection: TableRowSelection<VideoUpscaleTask> | undefined = canApprove
    ? {
        selectedRowKeys: selectedIds,
        onChange: (keys) => setSelectedIds(keys as number[]),
        getCheckboxProps: (record) => ({ disabled: approvalOf(record) !== 'pending' }),
        columnWidth: 40,
      }
    : undefined

  // 右上角「批量」下拉（样式对齐产品管理）：菜单项始终可点，未勾选时提示先勾选
  const batchMenuItems = [
    { key: 'approve', icon: <CheckOutlined />, label: '批量通过' },
    { key: 'reject', icon: <CloseOutlined />, label: '批量驳回', danger: true },
  ]

  const runBatchAction = (action: 'approve' | 'reject') => {
    if (batchActing) return
    if (!selectedIds.length) {
      message.warning('请先勾选待审批的申请')
      return
    }
    if (action === 'approve') confirmBatchApprove()
    else openBatchRejectModal()
  }

  // Tabs 页签项（与媒体任务中心一致：标签带数量）
  const filterOptions = [
    { key: 'all', label: `全部${approvalCounts.all ? ` (${approvalCounts.all})` : ''}` },
    { key: 'pending', label: `待审批${approvalCounts.pending ? ` (${approvalCounts.pending})` : ''}` },
    { key: 'approved', label: `已通过${approvalCounts.approved ? ` (${approvalCounts.approved})` : ''}` },
    { key: 'rejected', label: `已驳回${approvalCounts.rejected ? ` (${approvalCounts.rejected})` : ''}` },
  ]

  return (
    <div style={{ padding: 24, height: '100%', overflow: 'hidden' }}>
      <Card
        title={
          <Space>
            <VideoCameraOutlined />
            <span>高清处理</span>
          </Space>
        }
        style={{ height: '100%', display: 'flex', flexDirection: 'column' }}
        styles={{
          body: {
            flex: 1,
            minHeight: 0,
            padding: 16,
            display: 'flex',
            flexDirection: 'column',
            overflow: 'hidden',
          },
        }}
      >
        {/* 审批状态页签：与「媒体任务中心」一致的 Tabs 样式（带数量，切换回第 1 页） */}
        <Tabs
          style={{ flexShrink: 0 }}
          activeKey={approvalFilter}
          onChange={(key) => handleApprovalFilterChange(key as 'all' | 'pending' | 'approved' | 'rejected')}
          items={filterOptions}
        />

        {/* 工具栏：与「媒体任务中心」一致（按钮在左，筛选/搜索在右，默认尺寸） */}
        <div style={{ display: 'flex', flexWrap: 'wrap', gap: 10, alignItems: 'center', marginBottom: 12, flexShrink: 0 }}>
          {/* 批量操作下拉：勾选后才有实际操作 */}
          {canApprove && (
            <Dropdown
              trigger={['click']}
              menu={{
                items: batchMenuItems,
                onClick: ({ key }) => runBatchAction(key === 'approve' ? 'approve' : 'reject'),
              }}
            >
              <Button loading={batchActing && rejectTargets.length === 0}>
                批量 <DownOutlined style={{ fontSize: 10 }} />
              </Button>
            </Dropdown>
          )}
          {canApprove && (
            <span style={{ color: selectedIds.length ? '#1677ff' : '#bfbfbf', fontSize: 12 }}>
              {selectedIds.length ? `已选 ${selectedIds.length} 条` : '勾选后可批量操作'}
            </span>
          )}
          <div style={{ marginLeft: 'auto', display: 'flex', gap: 8, flexWrap: 'wrap' }}>
            {/* 是否绑定：合并成一个筛选下拉 */}
            <Select
              allowClear
              placeholder="绑定状态"
              style={{ width: 110 }}
              value={bindFilter === 'all' ? undefined : bindFilter}
              onChange={(v) => handleBindFilterChange((v || 'all') as 'all' | 'unbound' | 'bound')}
              options={[
                { value: 'unbound', label: '未绑定' },
                { value: 'bound', label: '已绑定' },
              ]}
            />
            <Input.Search
              allowClear
              placeholder="搜索任务标题 / SKU"
              style={{ width: 200 }}
              value={keywordInput}
              onChange={(e) => setKeywordInput(e.target.value)}
              onSearch={(v) => { setPage(1); setKeyword(v); loadTasks(1, pageSize, v) }}
            />
          </div>
        </div>

        <div style={{ flex: 1, minHeight: 0, overflow: 'auto' }}>
          <Table<VideoUpscaleTask>
            size="small"
            rowKey="id"
            loading={loading}
            columns={columns}
            dataSource={tasks}
            rowSelection={rowSelection}
            pagination={false}
            scroll={{ x: 1450 }}
            locale={{
              emptyText: (
                <Empty
                  description={
                    loading
                      ? <Spin />
                      : '暂无高清处理申请，可在「AI视频」生成历史的「更多」菜单中提交变高清'
                  }
                />
              ),
            }}
          />
        </div>

        {total > 0 && (
          <div style={{ marginTop: 12, flexShrink: 0, display: 'flex', justifyContent: 'flex-end' }}>
            <Pagination
              size="small"
              current={page}
              pageSize={pageSize}
              total={total}
              showSizeChanger
              showQuickJumper
              showTotal={(t) => `共 ${t} 条`}
              pageSizeOptions={[10, 20, 50, 100]}
              onChange={(p, s) => {
                if (s !== pageSize) {
                  setPageSize(s)
                  setPage(1)
                  loadTasks(1, s)
                } else {
                  setPage(p)
                  loadTasks(p)
                }
              }}
            />
          </div>
        )}
      </Card>

      {/* 驳回申请：单条驳回显示品名，批量驳回显示条数；原因选填，多行输入 + 手动字数提示 */}
      <Modal
        open={rejectTargets.length > 0}
        title={
          rejectTargets.length > 1
            ? `批量驳回 ${rejectTargets.length} 条申请`
            : `驳回申请：${rejectTargets[0]?.title || '高清申请'}`
        }
        okText={rejectTargets.length > 1 ? '全部驳回' : '确认驳回'}
        cancelText="取消"
        centered
        okButtonProps={{ danger: true }}
        confirmLoading={batchActing}
        onOk={handleRejectSubmit}
        onCancel={() => setRejectTargets([])}
        styles={{ body: { paddingBottom: 8 } }}
      >
        <div style={{ marginBottom: 8 }}>
          <Text type="secondary" style={{ fontSize: 12 }}>
            {rejectTargets.length > 1
              ? `驳回后这 ${rejectTargets.length} 条申请都不会进入排队处理，申请人可重新提交。以下原因将统一用于全部申请（选填）：`
              : '驳回后该申请不会进入排队处理，申请人可重新提交。请填写驳回原因（选填）：'}
          </Text>
        </div>
        <Input.TextArea
          rows={3}
          maxLength={200}
          placeholder="如：产品月销量未达 50，请补充后重新申请"
          value={rejectReason}
          onChange={(e) => setRejectReason(e.target.value)}
        />
        {/* 字数提示单独占一行，避免和弹窗底部按钮重叠 */}
        <div style={{ textAlign: 'right', fontSize: 12, color: '#999', marginTop: 4 }}>
          {rejectReason.length} / 200
        </div>
      </Modal>

      {/* 排队任务插队：取消当前执行中任务立即执行，或等当前任务完成后立即执行 */}
      <Modal
        open={!!prioritizeTask}
        title={`插队：${prioritizeTask?.title || '排队任务'}`}
        okText="确定插队"
        cancelText="取消"
        centered
        confirmLoading={prioritizingId != null}
        onOk={handlePrioritizeSubmit}
        onCancel={() => setPrioritizeTask(null)}
      >
        <div style={{ marginBottom: 12 }}>
          <Text type="secondary" style={{ fontSize: 12 }}>
            本任务当前为「排队中」状态，选择插队方式：
          </Text>
        </div>
        <Radio.Group
          value={prioritizeMode}
          onChange={(e) => setPrioritizeMode(e.target.value)}
          style={{ display: 'flex', flexDirection: 'column', gap: 10 }}
        >
          <Radio value="interrupt">
            <span style={{ fontSize: 13 }}>取消当前执行中任务，本任务立即开始处理</span>
          </Radio>
          <Radio value="wait">
            <span style={{ fontSize: 13 }}>等待当前执行中任务完成后，本任务立即执行</span>
          </Radio>
        </Radio.Group>
      </Modal>

      {/* 全屏对比预览：专用对比器，rAF 逐帧同步 + 拖动进度条即时跟随 */}
      <CompareVideoModal
        open={!!previewTask}
        title={previewTask ? `${previewTask.title} · 对比播放` : ''}
        sourceUrl={previewTask?.source_video_url || ''}
        resultUrl={previewTask?.video_url}
        onClose={() => setPreviewTask(null)}
        onDownload={(target) => {
          if (previewTask) handleDownload(previewTask, target)
        }}
      />

      {/* 绑定至产品（与 AI视频页共用）：提交绑定申请，审核通过才写入产品详情 */}
      <BindProductModal
        open={bindOpen}
        videoUrl={bindUrl}
        source="upscale"
        taskTitle={bindTitle}
        onClose={() => setBindOpen(false)}
      />
    </div>
  )
}

export default UpscaleCenter
