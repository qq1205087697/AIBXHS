const { getUser, isAdmin } = require('../../utils/auth')
const approval = require('../../utils/approval')

Page({
  data: {
    isAdmin: false,
    loading: false,
    userName: '',
    typeTabs: [],
    typeFilter: 'all',
    statusTabs: [
      { key: 'all', label: '全部', count: 0 },
      { key: '待审批', label: '待审批', count: 0 },
      { key: '已通过', label: '已通过', count: 0 },
      { key: '已驳回', label: '已驳回', count: 0 },
    ],
    statusFilter: 'all',
    filtered: [],
  },

  onLoad() {
    const tabs = [{ key: 'all', label: '全部' }].concat(
      approval.TYPE_KEYS.map(function (k) {
        return { key: k, label: approval.TYPE_META[k].label }
      })
    )
    this.setData({ typeTabs: tabs })
  },

  onShow() {
    const user = getUser()
    if (!user) {
      wx.reLaunch({ url: '/pages/login/login' })
      return
    }
    this.setData({ isAdmin: isAdmin(user), userName: user.username || '' }, () => this.load())
  },

  onPullDownRefresh() {
    this.load().finally(() => wx.stopPullDownRefresh())
  },

  async load() {
    this.setData({ loading: true })
    try {
      const scope = this.data.isAdmin ? 'all' : 'mine'
      const all = await approval.fetchAll(scope)
      this._all = all
      this.applyFilter()
    } catch (e) {
      wx.showToast({ title: (e && e.message) || '加载失败', icon: 'none' })
    } finally {
      this.setData({ loading: false })
    }
  },

  applyFilter() {
    const tf = this.data.typeFilter
    const sf = this.data.statusFilter
    const uname = this.data.userName
    const all = this._all || []
    const byType = (tf === 'all'
      ? all
      : all.filter(function (x) {
          return x.typeKey === tf
        })
    ).map(function (x) {
      return Object.assign({}, x, { mine: x.username === uname })
    })
    const counts = { all: byType.length, 待审批: 0, 已通过: 0, 已驳回: 0 }
    byType.forEach(function (x) {
      if (counts[x.status] !== undefined) counts[x.status] += 1
    })
    const statusTabs = this.data.statusTabs.map(function (t) {
      return Object.assign({}, t, { count: counts[t.key] || 0 })
    })
    const filtered =
      sf === 'all'
        ? byType
        : byType.filter(function (x) {
            return x.status === sf
          })
    this.setData({ filtered: filtered, statusTabs: statusTabs })
  },

  onTypeFilter(e) {
    this.setData({ typeFilter: e.currentTarget.dataset.key }, () => this.applyFilter())
  },

  onStatusFilter(e) {
    this.setData({ statusFilter: e.currentTarget.dataset.key }, () => this.applyFilter())
  },

  openDetail(e) {
    const item = this.data.filtered[Number(e.currentTarget.dataset.index)]
    if (!item) return
    getApp().globalData.currentApproval = item
    wx.navigateTo({ url: '/pages/approval-detail/approval-detail' })
  },

  viewShots(e) {
    const item = this.data.filtered[Number(e.currentTarget.dataset.index)]
    if (!item || !item.attachments || !item.attachments.length) return
    wx.previewImage({ urls: item.attachments, current: item.attachments[0] })
  },

  approve(e) {
    const item = this.data.filtered[Number(e.currentTarget.dataset.index)]
    if (!item) return
    wx.showModal({
      title: '通过' + item.typeFullLabel,
      content: '确认通过 ' + item.name + ' 的' + item.typeLabel + '申请？',
      confirmText: '通过',
      success: (res) => {
        if (!res.confirm) return
        approval
          .review(item.typeKey, item.id, '已通过', '')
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
    const item = this.data.filtered[Number(e.currentTarget.dataset.index)]
    if (!item) return
    wx.showModal({
      title: '驳回' + item.typeFullLabel,
      editable: true,
      placeholderText: '请输入驳回原因（可选）',
      confirmText: '确认驳回',
      success: (res) => {
        if (!res.confirm) return
        const note = (res.content || '').trim()
        approval
          .review(item.typeKey, item.id, '已驳回', note)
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
    const item = this.data.filtered[Number(e.currentTarget.dataset.index)]
    if (!item) return
    wx.showModal({
      title: '撤回申请',
      content: '撤回后将删除该' + item.typeLabel + '申请，确认继续？',
      confirmText: '撤回',
      success: (res) => {
        if (!res.confirm) return
        approval
          .withdraw(item.typeKey, item.id)
          .then(() => {
            wx.showToast({ title: '已撤回', icon: 'success' })
            this.load()
          })
          .catch((err) => {
            wx.showToast({ title: (err && err.message) || '撤回失败', icon: 'none' })
          })
      },
    })
  },

  doReturn(e) {
    const item = this.data.filtered[Number(e.currentTarget.dataset.index)]
    if (!item) return
    wx.showModal({
      title: '归还登记',
      editable: true,
      placeholderText: '归还备注（选填），如：设备完好 / 配件齐全',
      confirmText: '确认归还',
      success: (res) => {
        if (!res.confirm) return
        approval
          .returnSupply(item.id, (res.content || '').trim())
          .then(() => {
            wx.showToast({ title: '已登记归还', icon: 'success' })
            this.load()
          })
          .catch((err) => {
            wx.showToast({ title: (err && err.message) || '登记失败', icon: 'none' })
          })
      },
    })
  },

  goApply() {
    const keys = approval.TYPE_KEYS
    const labels = keys.map(function (k) {
      return approval.TYPE_META[k].fullLabel
    })
    wx.showActionSheet({
      itemList: labels,
      success: (res) => {
        const key = keys[res.tapIndex]
        if (key) wx.navigateTo({ url: '/pages/approval-apply/approval-apply?type=' + key })
      },
    })
  },
})
