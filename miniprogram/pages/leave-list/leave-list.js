const requestApi = require('../../utils/request')
const { getUser, isAdmin } = require('../../utils/auth')
const { enrichLeaves } = require('../../utils/leave')

Page({
  data: {
    isAdmin: false,
    loading: false,
    filter: 'all',
    filters: [
      { key: 'all', label: '全部', count: 0 },
      { key: '待审批', label: '待审批', count: 0 },
      { key: '已通过', label: '已通过', count: 0 },
      { key: '已驳回', label: '已驳回', count: 0 },
    ],
    filtered: [],
  },

  onShow() {
    const user = getUser()
    if (!user) {
      wx.reLaunch({ url: '/pages/login/login' })
      return
    }
    this.setData({ isAdmin: isAdmin(user) }, () => this.load())
  },

  onPullDownRefresh() {
    this.load().finally(() => wx.stopPullDownRefresh())
  },

  async load() {
    this.setData({ loading: true })
    try {
      const scope = this.data.isAdmin ? 'all' : 'mine'
      const results = await Promise.all([
        requestApi.get('/api/oa/leaves', { scope: scope }),
        requestApi.get('/api/oa/leave-ext/list'),
      ])
      const rows = (results[0] && results[0].data) || []
      const extList = (results[1] && results[1].data) || []
      let attMap = {}
      try {
        const ids = rows
          .map(function (r) {
            return r.id
          })
          .filter(Boolean)
        if (ids.length) {
          const am = await requestApi.get('/api/oa-extra/leave/attachments-map', {
            ids: ids.join(','),
          })
          attMap = (am && am.data) || {}
        }
      } catch (e) {
        attMap = {}
      }
      this._all = enrichLeaves(rows, extList, attMap)
      this.applyFilter()
    } catch (e) {
      wx.showToast({ title: (e && e.message) || '加载失败', icon: 'none' })
    } finally {
      this.setData({ loading: false })
    }
  },

  applyFilter() {
    const all = this._all || []
    const counts = { all: all.length, 待审批: 0, 已通过: 0, 已驳回: 0 }
    all.forEach(function (x) {
      if (counts[x.status] !== undefined) counts[x.status] += 1
    })
    const nextFilters = this.data.filters.map(function (f) {
      return Object.assign({}, f, { count: counts[f.key] || 0 })
    })
    const filter = this.data.filter
    const filtered =
      filter === 'all'
        ? all
        : all.filter(function (x) {
            return x.status === filter
          })
    this.setData({ filtered: filtered, filters: nextFilters })
  },

  onFilter(e) {
    this.setData({ filter: e.currentTarget.dataset.key }, () => this.applyFilter())
  },

  openDetail(e) {
    const item = this.data.filtered[Number(e.currentTarget.dataset.index)]
    if (!item) return
    getApp().globalData.currentLeave = item
    wx.navigateTo({ url: '/pages/leave-detail/leave-detail' })
  },

  viewShots(e) {
    const item = this.data.filtered[Number(e.currentTarget.dataset.index)]
    if (!item || !item.attachments.length) return
    wx.previewImage({ urls: item.attachments, current: item.attachments[0] })
  },

  goApply() {
    wx.navigateTo({ url: '/pages/leave-apply/leave-apply' })
  },

  approve(e) {
    const id = Number(e.currentTarget.dataset.id)
    const name = e.currentTarget.dataset.name || ''
    wx.showModal({
      title: '通过请假申请',
      content: '确认通过 ' + name + ' 的请假申请？',
      confirmText: '通过',
      success: (res) => {
        if (!res.confirm) return
        requestApi
          .patch('/api/oa/leaves/' + id, { status: '已通过' })
          .then(() => {
            wx.showToast({ title: '已通过', icon: 'success' })
            this.load()
          })
          .catch((err) => {
            wx.showToast({ title: (err && err.message) || '审批失败', icon: 'none' })
          })
      },
    })
  },

  reject(e) {
    const id = Number(e.currentTarget.dataset.id)
    wx.showModal({
      title: '驳回请假申请',
      editable: true,
      placeholderText: '请输入驳回原因（可选）',
      confirmText: '确认驳回',
      success: (res) => {
        if (!res.confirm) return
        const note = (res.content || '').trim()
        requestApi
          .patch('/api/oa/leaves/' + id, { status: '已驳回', approve_note: note || undefined })
          .then(() => {
            wx.showToast({ title: '已驳回', icon: 'success' })
            this.load()
          })
          .catch((err) => {
            wx.showToast({ title: (err && err.message) || '审批失败', icon: 'none' })
          })
      },
    })
  },

  withdraw(e) {
    const id = Number(e.currentTarget.dataset.id)
    wx.showModal({
      title: '撤销申请',
      content: '撤销后将删除该请假单，确认继续？',
      confirmText: '撤销',
      success: (res) => {
        if (!res.confirm) return
        requestApi
          .delete('/api/oa/leaves/' + id)
          .then(() => {
            wx.showToast({ title: '已撤销', icon: 'success' })
            this.load()
          })
          .catch((err) => {
            wx.showToast({ title: (err && err.message) || '撤销失败', icon: 'none' })
          })
      },
    })
  },
})
