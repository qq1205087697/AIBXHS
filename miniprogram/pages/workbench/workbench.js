const { get, patch } = require('../../utils/request')
const { getUser, isAdmin, clearAuth } = require('../../utils/auth')
const { enrichLeaves, statusClass } = require('../../utils/leave')

// 工作台统计卡（与网页端 SUMMARY_LABELS 保持一致）
const STAT_LABELS = {
  todo_total: '待办事项总数',
  todo_done: '已完成事项',
  todo_mine: '我的待办',
  pending_leaves: '待审批请假',
  my_supplies_month: '本月耗材领用',
}

Page({
  data: {
    displayName: '',
    avatarChar: '',
    greeting: '',
    todayText: '',
    roleLabel: '',
    isAdmin: false,
    stats: [],
    pendingLeaves: [],
    myLeaves: [],
    announcements: [],
    applyEntries: [
      { key: 'leave', label: '请假', icon: '假', color: '#3370ff', bg: '#eef3ff', url: '/pages/leave-apply/leave-apply' },
      { key: 'overtime', label: '加班', icon: '班', color: '#d4820a', bg: '#fff7e6', url: '/pages/approval-apply/approval-apply?type=overtime' },
      { key: 'reimburse', label: '报销', icon: '销', color: '#16a34a', bg: '#e8f8ee', url: '/pages/approval-apply/approval-apply?type=reimburse' },
      { key: 'outing', label: '外出', icon: '出', color: '#0891b2', bg: '#e6f7fb', url: '/pages/approval-apply/approval-apply?type=outing' },
      { key: 'supply', label: '领用', icon: '领', color: '#7c3aed', bg: '#f3edff', url: '/pages/approval-apply/approval-apply?type=supply' },
      { key: 'hiring', label: '招新', icon: '招', color: '#e5484d', bg: '#ffecec', url: '/pages/approval-apply/approval-apply?type=hiring' },
    ],
  },

  onShow() {
    this.init()
  },

  onPullDownRefresh() {
    this.loadAll().finally(() => wx.stopPullDownRefresh())
  },

  init() {
    const user = getUser()
    if (!user) {
      wx.reLaunch({ url: '/pages/login/login' })
      return
    }
    const admin = isAdmin(user)
    const name = user.nickname || user.username || '同事'
    const now = new Date()
    const hour = now.getHours()
    const greeting = hour < 12 ? '上午好' : hour < 18 ? '下午好' : '晚上好'
    const week = ['周日', '周一', '周二', '周三', '周四', '周五', '周六'][now.getDay()]
    const todayText =
      now.getFullYear() + '年' + (now.getMonth() + 1) + '月' + now.getDate() + '日 ' + week
    this.setData({
      displayName: name,
      avatarChar: name.slice(0, 1),
      greeting: greeting,
      todayText: todayText,
      roleLabel: admin ? '管理员' : '',
      isAdmin: admin,
    })
    this.loadAll()
  },

  async loadAll() {
    try {
      const res = await get('/api/oa/summary')
      const summary = (res && res.data) || {}
      const stats = Object.keys(STAT_LABELS)
        .filter(function (k) {
          return summary[k] !== undefined && summary[k] !== null
        })
        .map(function (k) {
          return { key: k, label: STAT_LABELS[k], value: summary[k] }
        })
      const announcements = (summary.announcements || []).map(function (a) {
        return {
          id: a.id,
          title: a.title || '公告',
          level: a.level || '',
          publisher: a.publisher || '',
          created_at: a.created_at ? String(a.created_at).slice(0, 16) : '',
        }
      })
      const myLeaves = (summary.my_leaves || []).map(function (it) {
        const s = it.start_date ? String(it.start_date).slice(0, 10) : '—'
        const e = it.end_date ? String(it.end_date).slice(0, 10) : '—'
        return {
          id: it.id,
          leave_type: it.leave_type || it.type || '请假',
          status: it.status || '',
          statusClass: statusClass(it.status),
          dateRange: s + ' ~ ' + e,
          approve_note: it.approve_note || '',
        }
      })
      this.setData({ stats: stats, announcements: announcements, myLeaves: myLeaves })
    } catch (e) {
      wx.showToast({ title: (e && e.message) || '加载失败', icon: 'none' })
    }
    if (this.data.isAdmin) this.loadPending()
  },

  async loadPending() {
    try {
      const results = await Promise.all([
        get('/api/oa/leaves', { scope: 'all' }),
        get('/api/oa/leave-ext/list'),
      ])
      const rows = (results[0] && results[0].data) || []
      const extList = (results[1] && results[1].data) || []
      const pending = enrichLeaves(
        rows.filter(function (r) {
          return r.status === '待审批'
        }),
        extList,
        null
      )
      pending.sort(function (a, b) {
        return (b.id || 0) - (a.id || 0)
      })
      this.setData({ pendingLeaves: pending })
    } catch (e) {
      // 审批数据加载失败不影响工作台其他内容
    }
  },

  goApplyEntry(e) {
    const url = e.currentTarget.dataset.url
    if (url) wx.navigateTo({ url: url })
  },

  goApply() {
    wx.navigateTo({ url: '/pages/leave-apply/leave-apply' })
  },

  goLeaveList() {
    wx.switchTab({ url: '/pages/leave-list/leave-list' })
  },

  goApprovalList() {
    wx.switchTab({ url: '/pages/approval-list/approval-list' })
  },

  openDetail(e) {
    const idx = Number(e.currentTarget.dataset.index)
    const item = this.data.pendingLeaves[idx]
    if (!item) return
    getApp().globalData.currentLeave = item
    wx.navigateTo({ url: '/pages/leave-detail/leave-detail' })
  },

  approveLeave(e) {
    const id = Number(e.currentTarget.dataset.id)
    const list = this.data.pendingLeaves
    let item = null
    for (let i = 0; i < list.length; i++) {
      if (Number(list[i].id) === id) item = list[i]
    }
    wx.showModal({
      title: '通过请假申请',
      content:
        '确认通过 ' + ((item && item.name) || '该员工') + ' 的' + ((item && item.leave_type) || '请假') + '申请？',
      confirmText: '通过',
      success: (res) => {
        if (!res.confirm) return
        patch('/api/oa/leaves/' + id, { status: '已通过' })
          .then(() => {
            wx.showToast({ title: '已通过', icon: 'success' })
            this.loadAll()
          })
          .catch((err) => {
            wx.showToast({ title: (err && err.message) || '审批失败', icon: 'none' })
          })
      },
    })
  },

  rejectLeave(e) {
    const id = Number(e.currentTarget.dataset.id)
    wx.showModal({
      title: '驳回请假申请',
      editable: true,
      placeholderText: '请输入驳回原因（可选）',
      confirmText: '确认驳回',
      success: (res) => {
        if (!res.confirm) return
        const note = (res.content || '').trim()
        patch('/api/oa/leaves/' + id, { status: '已驳回', approve_note: note || undefined })
          .then(() => {
            wx.showToast({ title: '已驳回', icon: 'success' })
            this.loadAll()
          })
          .catch((err) => {
            wx.showToast({ title: (err && err.message) || '审批失败', icon: 'none' })
          })
      },
    })
  },

  logout() {
    wx.showModal({
      title: '退出登录',
      content: '确定退出当前账号？',
      confirmText: '退出',
      success: (res) => {
        if (!res.confirm) return
        clearAuth()
        wx.reLaunch({ url: '/pages/login/login' })
      },
    })
  },
})
