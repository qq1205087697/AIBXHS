const { get, post, uploadImage } = require('../../utils/request')
const { LEAVE_UNITS, LEAVE_TYPES, computeAutoDuration, parseDateTime } = require('../../utils/leave')

Page({
  data: {
    leaveTypes: LEAVE_TYPES,
    leaveTypeIndex: 0,
    leaveType: LEAVE_TYPES[0],
    unit: LEAVE_UNITS[LEAVE_TYPES[0]],
    startDate: '',
    startTime: '09:00',
    endDate: '',
    endTime: '18:30',
    duration: '',
    reason: '',
    reasonLen: 0,
    attachments: [],
    uploading: false,
    quota: null,
    compDays: null,
    submitting: false,
  },

  onLoad() {
    this.loadQuota()
  },

  async loadQuota() {
    try {
      const r = await get('/api/oa/leave-quota')
      this.setData({ quota: (r && r.data) || null })
    } catch (e) {
      // 无额度信息不影响申请
    }
    try {
      const r = await get('/api/oa-extra/leave/comp-days')
      this.setData({ compDays: r && r.data ? r.data.days : null })
    } catch (e) {
      // 同上
    }
  },

  // 起点/终点或类型变化后，按规则自动重算时长（仍可手动修改）
  refreshAutoDuration() {
    const d = this.data
    if (!d.startDate || !d.endDate) return
    const auto = computeAutoDuration(
      d.startDate + ' ' + d.startTime,
      d.endDate + ' ' + d.endTime,
      d.unit
    )
    if (auto != null) this.setData({ duration: String(auto) })
  },

  onTypeChange(e) {
    const idx = Number(e.detail.value)
    const type = LEAVE_TYPES[idx] || '其他'
    this.setData(
      { leaveTypeIndex: idx, leaveType: type, unit: LEAVE_UNITS[type] || '天' },
      () => this.refreshAutoDuration()
    )
  },

  onStartDate(e) {
    const val = e.detail.value
    const patch = { startDate: val }
    if (!this.data.endDate) patch.endDate = val
    this.setData(patch, () => this.refreshAutoDuration())
  },

  onStartTime(e) {
    this.setData({ startTime: e.detail.value }, () => this.refreshAutoDuration())
  },

  onEndDate(e) {
    this.setData({ endDate: e.detail.value }, () => this.refreshAutoDuration())
  },

  onEndTime(e) {
    this.setData({ endTime: e.detail.value }, () => this.refreshAutoDuration())
  },

  onDurationInput(e) {
    this.setData({ duration: e.detail.value })
  },

  onReasonInput(e) {
    const val = e.detail.value || ''
    this.setData({ reason: val, reasonLen: val.length })
  },

  chooseShot() {
    if (this.data.uploading) return
    const remain = 6 - this.data.attachments.length
    if (remain <= 0) return
    wx.chooseMedia({
      count: remain,
      mediaType: ['image'],
      sourceType: ['album', 'camera'],
      sizeType: ['compressed'],
      success: (res) => {
        const files = (res.tempFiles || []).map((f) => f.tempFilePath).filter(Boolean)
        if (files.length) this.uploadFiles(files)
      },
    })
  },

  async uploadFiles(files) {
    this.setData({ uploading: true })
    try {
      for (let i = 0; i < files.length; i++) {
        const url = await uploadImage(files[i])
        this.setData({ attachments: this.data.attachments.concat(url) })
      }
    } catch (e) {
      wx.showToast({ title: (e && e.message) || '上传失败', icon: 'none' })
    } finally {
      this.setData({ uploading: false })
    }
  },

  previewShot(e) {
    const urls = this.data.attachments
    const idx = Number(e.currentTarget.dataset.index)
    if (!urls.length) return
    wx.previewImage({ current: urls[idx] || urls[0], urls: urls })
  },

  removeShot(e) {
    const idx = Number(e.currentTarget.dataset.index)
    const next = this.data.attachments.slice()
    next.splice(idx, 1)
    this.setData({ attachments: next })
  },

  toast(title) {
    wx.showToast({ title: title, icon: 'none' })
  },

  async submit() {
    if (this.data.submitting) return
    const d = this.data
    const type = d.leaveType
    if (!d.startDate) return this.toast('请选择开始日期')
    if (!d.endDate) return this.toast('请选择结束日期')
    const startText = d.startDate + ' ' + d.startTime
    const endText = d.endDate + ' ' + d.endTime
    const s = parseDateTime(startText)
    const e = parseDateTime(endText)
    if (!s || !e) return this.toast('时间格式不正确')
    if (e.getTime() <= s.getTime()) return this.toast('结束时间必须晚于开始时间')
    const duration = Number(d.duration)
    if (!duration || duration <= 0) return this.toast('请填写请假时长')
    const reason = (d.reason || '').trim()
    if (type === '事假' && reason.length < 10) {
      return this.toast('事假请假事由不得少于10个字')
    }

    this.setData({ submitting: true })
    try {
      const created = await post('/api/oa/leaves', {
        leave_type: type,
        start_date: d.startDate,
        end_date: d.endDate,
        reason: reason,
        duration: duration,
        unit: d.unit,
        start_at: startText,
        end_at: endText,
      })
      const leaveId = created && created.data && created.data.id
      if (leaveId && type === '事假' && d.attachments.length) {
        try {
          await post('/api/oa-extra/leave/attachments', {
            leave_id: leaveId,
            attachments: d.attachments,
          })
        } catch (err) {
          // 附件关联失败不影响申请（与网页端一致）
        }
      }
      wx.showToast({ title: '已提交，等待审批', icon: 'success' })
      setTimeout(() => {
        wx.switchTab({ url: '/pages/leave-list/leave-list' })
      }, 800)
    } catch (err) {
      this.toast((err && err.message) || '提交失败')
    } finally {
      this.setData({ submitting: false })
    }
  },
})
