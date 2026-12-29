const requestApi = require('../../utils/request')
const { getUser, isAdmin } = require('../../utils/auth')

Page({
  data: {
    isAdmin: false,
    canApprove: false,
    item: null,
  },

  onLoad() {
    const user = getUser()
    if (!user) {
      wx.reLaunch({ url: '/pages/login/login' })
      return
    }
    const item = getApp().globalData.currentLeave
    if (!item) {
      wx.showToast({ title: '未找到请假单', icon: 'none' })
      setTimeout(() => wx.navigateBack(), 600)
      return
    }
    const admin = isAdmin(user)
    this.setData({
      isAdmin: admin,
      item: Object.assign({}, item, { attachments: item.attachments || [] }),
      canApprove: admin && item.status === '待审批',
    })
    this.loadAttachments(item.id)
  },

  // 详情页补拉一次附件（从工作台进入时未带附件映射）
  async loadAttachments(id) {
    try {
      const r = await requestApi.get('/api/oa-extra/leave/attachments-map', { ids: String(id) })
      const map = (r && r.data) || {}
      const urls = map[String(id)] || []
      if (Array.isArray(urls) && urls.length) {
        this.setData({ 'item.attachments': urls })
      }
    } catch (e) {
      // 附件获取失败不阻塞详情
    }
  },

  previewShot(e) {
    const urls = this.data.item.attachments || []
    const idx = Number(e.currentTarget.dataset.index)
    if (!urls.length) return
    wx.previewImage({ current: urls[idx] || urls[0], urls: urls })
  },

  approve() {
    const item = this.data.item
    if (!item) return
    wx.showModal({
      title: '通过请假申请',
      content: '确认通过 ' + item.name + ' 的' + item.leave_type + '申请？',
      confirmText: '通过',
      success: (res) => {
        if (!res.confirm) return
        requestApi
          .patch('/api/oa/leaves/' + item.id, { status: '已通过' })
          .then(() => {
            wx.showToast({ title: '已通过', icon: 'success' })
            setTimeout(() => wx.navigateBack(), 600)
          })
          .catch((err) => {
            wx.showToast({ title: (err && err.message) || '审批失败', icon: 'none' })
          })
      },
    })
  },

  reject() {
    const item = this.data.item
    if (!item) return
    wx.showModal({
      title: '驳回请假申请',
      editable: true,
      placeholderText: '请输入驳回原因（可选）',
      confirmText: '确认驳回',
      success: (res) => {
        if (!res.confirm) return
        const note = (res.content || '').trim()
        requestApi
          .patch('/api/oa/leaves/' + item.id, { status: '已驳回', approve_note: note || undefined })
          .then(() => {
            wx.showToast({ title: '已驳回', icon: 'success' })
            setTimeout(() => wx.navigateBack(), 600)
          })
          .catch((err) => {
            wx.showToast({ title: (err && err.message) || '审批失败', icon: 'none' })
          })
      },
    })
  },
})
