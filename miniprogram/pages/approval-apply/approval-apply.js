const { get, uploadImage } = require('../../utils/request')
const { parseDateTime } = require('../../utils/leave')
const approval = require('../../utils/approval')

const REIMB_TYPES = ['差旅报销', '办公用品', '招待费', '交通费', '其他']
const OUTING_TYPES = ['客户拜访', '商务洽谈', '外勤办事', '上门服务', '市场调研', '参加培训', '团建活动', '其他事由']
const DEVICE_TYPES = ['笔记本电脑', '显示器', '键鼠套装', '耳机耳麦', '移动硬盘/U盘', '打印耗材', '其他设备']

Page({
  data: {
    type: '',
    typeLabel: '',
    submitting: false,

    // 共用：事由 / 起止时间
    reason: '',
    startDate: '',
    startTime: '09:00',
    endDate: '',
    endTime: '18:00',

    // 加班
    otDuration: '',

    // 报销
    reimbTypes: REIMB_TYPES,
    reimbTypeIndex: 0,
    reimbType: REIMB_TYPES[0],
    details: [{ content: '', date: '', amount: '' }],
    totalText: '0.00',

    // 外出
    outingTypes: OUTING_TYPES,
    outingTypeIndex: 0,
    outingType: OUTING_TYPES[0],
    outAddress: '',
    attachments: [],
    uploading: false,

    // 设备领用
    deviceTypes: DEVICE_TYPES,
    itemName: '',
    quantity: '1',
    isBorrow: false,
    expectedReturnDate: '',
    supplyNote: '',

    // 岗位招新
    positionName: '',
    department: '',
    headcount: '1',
    expectedDate: '',
    requirement: '',
  },

  onLoad(options) {
    const type = (options && options.type) || ''
    const meta = approval.TYPE_META[type]
    if (!meta) {
      wx.showToast({ title: '不支持的申请类型', icon: 'none' })
      setTimeout(function () {
        wx.navigateBack()
      }, 600)
      return
    }
    wx.setNavigationBarTitle({ title: meta.fullLabel })
    const patch = { type: type, typeLabel: meta.label }
    if (type === 'overtime') {
      patch.startTime = '18:00'
      patch.endTime = '21:00'
    }
    this.setData(patch)
    if (type === 'hiring') this.loadDepartment()
  },

  async loadDepartment() {
    try {
      const r = await get('/api/oa/hiring-requests/my-department')
      const dept = r && r.data && r.data.department
      if (dept && !this.data.department) this.setData({ department: dept })
    } catch (e) {
      // 部门可手填，接口失败不阻塞
    }
  },

  toast(title) {
    wx.showToast({ title: title, icon: 'none' })
  },

  // ===== 共用输入 =====
  onReasonInput(e) {
    this.setData({ reason: e.detail.value || '' })
  },

  onStartDate(e) {
    const patch = { startDate: e.detail.value }
    if (!this.data.endDate) patch.endDate = e.detail.value
    this.setData(patch, () => {
      if (this.data.type === 'overtime') this.refreshOtDuration()
    })
  },

  onStartTime(e) {
    this.setData({ startTime: e.detail.value }, () => {
      if (this.data.type === 'overtime') this.refreshOtDuration()
    })
  },

  onEndDate(e) {
    this.setData({ endDate: e.detail.value }, () => {
      if (this.data.type === 'overtime') this.refreshOtDuration()
    })
  },

  onEndTime(e) {
    this.setData({ endTime: e.detail.value }, () => {
      if (this.data.type === 'overtime') this.refreshOtDuration()
    })
  },

  // ===== 加班 =====
  refreshOtDuration() {
    const d = this.data
    if (!d.startDate || !d.endDate) return
    const s = parseDateTime(d.startDate + ' ' + d.startTime)
    const e = parseDateTime(d.endDate + ' ' + d.endTime)
    if (!s || !e || e.getTime() <= s.getTime()) return
    const hours = Math.round(((e.getTime() - s.getTime()) / 3600000) * 10) / 10
    this.setData({ otDuration: String(hours) })
  },

  onOtDurationInput(e) {
    this.setData({ otDuration: e.detail.value || '' })
  },

  // ===== 报销 =====
  onReimbTypeChange(e) {
    const idx = Number(e.detail.value)
    this.setData({ reimbTypeIndex: idx, reimbType: REIMB_TYPES[idx] || '其他' })
  },

  addDetail() {
    this.setData({ details: this.data.details.concat([{ content: '', date: '', amount: '' }]) })
  },

  removeDetail(e) {
    const idx = Number(e.currentTarget.dataset.index)
    const next = this.data.details.slice()
    if (next.length <= 1) {
      this.toast('至少保留一条费用明细')
      return
    }
    next.splice(idx, 1)
    this.setData({ details: next }, () => this.recomputeTotal())
  },

  onDetailInput(e) {
    const idx = Number(e.currentTarget.dataset.index)
    const field = e.currentTarget.dataset.field
    const next = this.data.details.slice()
    const row = Object.assign({}, next[idx])
    row[field] = e.detail.value || ''
    next[idx] = row
    this.setData({ details: next }, () => {
      if (field === 'amount') this.recomputeTotal()
    })
  },

  onDetailDate(e) {
    const idx = Number(e.currentTarget.dataset.index)
    const next = this.data.details.slice()
    const row = Object.assign({}, next[idx])
    row.date = e.detail.value
    next[idx] = row
    this.setData({ details: next })
  },

  recomputeTotal() {
    let total = 0
    this.data.details.forEach(function (d) {
      const n = Number(d.amount)
      if (isFinite(n) && n > 0) total += n
    })
    this.setData({ totalText: total.toFixed(2) })
  },

  // ===== 外出 =====
  onOutingTypeChange(e) {
    const idx = Number(e.detail.value)
    this.setData({ outingTypeIndex: idx, outingType: OUTING_TYPES[idx] || '其他事由' })
  },

  onAddressInput(e) {
    this.setData({ outAddress: e.detail.value || '' })
  },

  choosePhoto() {
    if (this.data.uploading) return
    const remain = 9 - this.data.attachments.length
    if (remain <= 0) return
    wx.chooseMedia({
      count: remain,
      mediaType: ['image'],
      sourceType: ['album', 'camera'],
      sizeType: ['compressed'],
      success: (res) => {
        const files = (res.tempFiles || [])
          .map(function (f) {
            return f.tempFilePath
          })
          .filter(Boolean)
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
      this.toast((e && e.message) || '上传失败')
    } finally {
      this.setData({ uploading: false })
    }
  },

  previewPhoto(e) {
    const urls = this.data.attachments
    const idx = Number(e.currentTarget.dataset.index)
    if (!urls.length) return
    wx.previewImage({ current: urls[idx] || urls[0], urls: urls })
  },

  removePhoto(e) {
    const idx = Number(e.currentTarget.dataset.index)
    const next = this.data.attachments.slice()
    next.splice(idx, 1)
    this.setData({ attachments: next })
  },

  // ===== 设备领用 =====
  pickDevice(e) {
    this.setData({ itemName: e.currentTarget.dataset.name || '' })
  },

  onItemNameInput(e) {
    this.setData({ itemName: e.detail.value || '' })
  },

  onQuantityInput(e) {
    this.setData({ quantity: e.detail.value || '' })
  },

  onBorrowChange(e) {
    this.setData({ isBorrow: !!e.detail.value })
  },

  onExpectedDate(e) {
    this.setData({ expectedReturnDate: e.detail.value || '' })
  },

  onSupplyNoteInput(e) {
    this.setData({ supplyNote: e.detail.value || '' })
  },

  // ===== 岗位招新 =====
  onPositionInput(e) {
    this.setData({ positionName: e.detail.value || '' })
  },

  onDepartmentInput(e) {
    this.setData({ department: e.detail.value || '' })
  },

  onHeadcountInput(e) {
    this.setData({ headcount: e.detail.value || '' })
  },

  onExpectedDateChange(e) {
    this.setData({ expectedDate: e.detail.value || '' })
  },

  onRequirementInput(e) {
    this.setData({ requirement: e.detail.value || '' })
  },

  // ===== 提交 =====
  async submit() {
    if (this.data.submitting) return
    const d = this.data
    const type = d.type
    const reason = (d.reason || '').trim()
    let payload = null

    if (type === 'overtime') {
      if (!d.startDate) return this.toast('请选择开始日期')
      if (!d.endDate) return this.toast('请选择结束日期')
      const start_at = d.startDate + ' ' + d.startTime
      const end_at = d.endDate + ' ' + d.endTime
      const s = parseDateTime(start_at)
      const e = parseDateTime(end_at)
      if (!s || !e) return this.toast('时间格式不正确')
      if (e.getTime() <= s.getTime()) return this.toast('结束时间必须晚于开始时间')
      const duration = Number(d.otDuration)
      if (!duration || duration <= 0) return this.toast('请填写加班时长')
      const maxHours = (e.getTime() - s.getTime()) / 3600000
      if (duration > maxHours + 0.01) {
        return this.toast('加班时长不能超过起止时间范围（最多 ' + maxHours.toFixed(1) + ' 小时）')
      }
      if (!reason) return this.toast('请填写加班事由')
      payload = {
        start_at: start_at,
        end_at: end_at,
        duration: Math.round(duration * 10) / 10,
        reason: reason,
      }
    } else if (type === 'reimburse') {
      if (!reason) return this.toast('请填写报销事由')
      const rows = d.details.filter(function (x) {
        return (x.content || '').trim() || x.date || String(x.amount == null ? '' : x.amount).trim()
      })
      if (!rows.length) return this.toast('请至少填写一条费用明细')
      const details = []
      let total = 0
      for (let i = 0; i < rows.length; i++) {
        const r = rows[i]
        const content = (r.content || '').trim()
        const amountText = String(r.amount == null ? '' : r.amount).trim()
        const amount = Number(r.amount)
        if (!content || !r.date || !amountText || !isFinite(amount) || amount < 0) {
          return this.toast('请完整填写费用明细（内容、日期、金额）')
        }
        details.push({ content: content, date: r.date, amount: Math.round(amount * 100) / 100 })
        total += amount
      }
      payload = {
        type: d.reimbType,
        reason: reason,
        details: details,
        total: Math.round(total * 100) / 100,
      }
    } else if (type === 'outing') {
      if (!reason) return this.toast('请填写外出事由')
      let start_at = ''
      let end_at = ''
      if (d.startDate || d.endDate) {
        if (!d.startDate || !d.endDate) return this.toast('请完整选择外出开始和结束日期')
        start_at = d.startDate + ' ' + d.startTime
        end_at = d.endDate + ' ' + d.endTime
        const s = parseDateTime(start_at)
        const e = parseDateTime(end_at)
        if (!s || !e) return this.toast('时间格式不正确')
        if (e.getTime() <= s.getTime()) return this.toast('结束时间必须晚于开始时间')
      }
      payload = {
        outing_type: d.outingType,
        reason: reason,
        start_at: start_at,
        end_at: end_at,
        address: (d.outAddress || '').trim(),
        attachments: d.attachments,
      }
    } else if (type === 'supply') {
      const itemName = (d.itemName || '').trim()
      if (!itemName) return this.toast('请填写设备名称')
      const qty = Number(d.quantity)
      if (!Number.isInteger(qty) || qty < 1 || qty > 99) return this.toast('数量需为 1-99 的整数')
      const note = (d.supplyNote || '').trim()
      if (!note) return this.toast('请填写用途说明')
      payload = {
        item_name: itemName,
        quantity: qty,
        note: note,
        is_borrow: !!d.isBorrow,
      }
      if (d.isBorrow && d.expectedReturnDate) payload.expected_return_date = d.expectedReturnDate
    } else if (type === 'hiring') {
      const position = (d.positionName || '').trim()
      if (!position) return this.toast('请填写岗位名称')
      const hc = Number(d.headcount)
      if (!Number.isInteger(hc) || hc < 1) return this.toast('需求人数至少为 1')
      if (!reason) return this.toast('请填写申请原因')
      payload = {
        position_name: position,
        department: (d.department || '').trim(),
        headcount: hc,
        expected_date: d.expectedDate || '',
        requirement: (d.requirement || '').trim(),
        reason: reason,
      }
    }

    if (!payload) return this.toast('参数不完整')

    this.setData({ submitting: true })
    try {
      await approval.create(type, payload)
      wx.showToast({ title: '已提交，等待审批', icon: 'success' })
      setTimeout(function () {
        wx.switchTab({ url: '/pages/approval-list/approval-list' })
      }, 800)
    } catch (e) {
      this.toast((e && e.message) || '提交失败')
    } finally {
      this.setData({ submitting: false })
    }
  },
})
