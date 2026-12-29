const { getUser, isAdmin } = require('../../utils/auth')
const approval = require('../../utils/approval')

Page({
  data: {
    isAdmin: false,
    item: null,
    canApprove: false,
    canWithdraw: false,
    canReturn: false,
  },

  onLoad() {
    const user = getUser()
    if (!user) {
      wx.reLaunch({ url: '/pages/login/login' })
      return
    }
    const item = getApp().globalData.currentApproval
    if (!item) {
      wx.showToast({ title: '未找到申请记录', icon: 'none' })
      setTimeout(function () {
        wx.navigateBack()
      }, 600)
      return
    }
    const admin = isAdmin(user)
    const mine = item.username === user.username
    this.setData({
      isAdmin: admin,
      item: item,
      canApprove: admin && item.status === '待审批',
      canWithdraw: !admin && mine && item.canWithdraw && item.status === '待审批',
      canReturn: !!item.canReturn && (admin || mine),
    })
  },

  previewShot(e) {
    const urls = (this.data.item && this.data.item.attachments) || []
    const idx = Number(e.currentTarget.dataset.index)
    if (!urls.length) return
    wx.previewImage({ current: urls[idx] || urls[0], urls: urls })
  },

  openAttachment() {
    const item = this.data.item
    if (!item || !item.attachments || !item.attachments.length) return
    const url = item.attachments[0]
    const name = String(item.attachmentName || url).toLowerCase()
    const isImage = /\.(png|jpe?g|gif|webp|bmp)(\?|$)/.test(name) || /\.(png|jpe?g|gif|webp|bmp)(\?|$)/.test(String(url).toLowerCase())
    if (isImage) {
      wx.previewImage({ urls: [url] })
      return
    }
    wx.showLoading({ title: '打开中' })
    wx.downloadFile({
      url: url,
      success: (res) => {
        wx.hideLoading()
        if (res.statusCode !== 200) {
          wx.showToast({ title: '下载失败', icon: 'none' })
          return
        }
        wx.openDocument({
          filePath: res.tempFilePath,
          showMenu: true,
          fail: () => {
            wx.setClipboardData({ data: url })
            wx.showToast({ title: '已复制附件链接', icon: 'none' })
          },
        })
      },
      fail: () => {
        wx.hideLoading()
        wx.setClipboardData({ data: url })
        wx.showToast({ title: '已复制附件链接', icon: 'none' })
      },
    })
  },

  approve() {
    const item = this.data.item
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
            setTimeout(() => wx.navigateBack(), 600)
          })
          .catch((err) => {
            wx.showToast({ title: (err && err.message) || '审批失败', icon: 'none' })
          })
      },
    })
  },

  withdraw() {
    const item = this.data.item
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
            setTimeout(() => wx.navigateBack(), 600)
          })
          .catch((err) => {
            wx.showToast({ title: (err && err.message) || '撤回失败', icon: 'none' })
          })
      },
    })
  },

  doReturn() {
    const item = this.data.item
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
            setTimeout(() => wx.navigateBack(), 600)
          })
          .catch((err) => {
            wx.showToast({ title: (err && err.message) || '登记失败', icon: 'none' })
          })
      },
    })
  },
})
