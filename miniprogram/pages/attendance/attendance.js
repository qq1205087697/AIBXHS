const { get, post } = require('../../utils/request')
const { getUser, isAdmin } = require('../../utils/auth')
const att = require('../../utils/attendance')

Page({
  data: {
    isAdmin: false,
    user: null,
    viewName: '',
    viewSelfName: '',
    viewIsSelf: true,
    selectedEmp: null,
    selectedEmpId: null,

    month: '',
    monthLabel: '',
    weekdays: ['一', '二', '三', '四', '五', '六', '日'],
    loading: false,
    cells: [],
    hasData: false,
    summary: {
      attendance: 0,
      abnormal: 0,
      late: 0,
      leaveDays: 0,
      annualText: '—',
      compText: '—',
    },
    abnormalList: [],

    // 日详情 / 录入弹层
    sheetOpen: false,
    sheetDate: '',
    sheetTitle: '',
    sheetStatusLabel: '',
    sheetStatusClass: 'muted',
    sheetCheckIn: '--:--',
    sheetCheckOut: '--:--',
    sheetLateCount: 0,
    sheetMissingCount: 0,
    sheetRemark: '',
    editStatus: '正常',
    editRemark: '',
    saving: false,

    // 管理员切换员工弹层
    empPickerOpen: false,
    empLoaded: false,
    empKeyword: '',
    employees: [],
    filteredEmployees: [],
  },

  onLoad() {
    const m = att.currentMonth()
    this.setData({ month: m, monthLabel: att.monthLabel(m) })
  },

  onShow() {
    const user = getUser()
    if (!user) {
      wx.reLaunch({ url: '/pages/login/login' })
      return
    }
    const admin = isAdmin(user)
    const selectedEmp = admin ? this.data.selectedEmp : null
    const selfName = user.nickname || user.username || ''
    this.setData(
      {
        isAdmin: admin,
        user: user,
        selectedEmp: selectedEmp,
        selectedEmpId: selectedEmp ? selectedEmp.id : null,
        viewSelfName: selfName,
        viewName: selectedEmp ? selectedEmp.nickname || selectedEmp.username : selfName,
        viewIsSelf: !selectedEmp,
      },
      () => this.loadData()
    )
  },

  onPullDownRefresh() {
    this.loadData().finally(() => wx.stopPullDownRefresh())
  },

  noop() {},

  async loadData() {
    const user = this.data.user
    if (!user) return
    const admin = this.data.isAdmin
    const emp = this.data.selectedEmp
    const month = this.data.month
    // 管理员查看本人时也要传 user_id，否则后端会返回全租户记录
    const targetId = admin ? (emp ? emp.id : user.id) : undefined
    const targetUsername = admin && emp ? emp.username : ''
    this.setData({ loading: true })
    try {
      const params = { month: month }
      if (targetId) params.user_id = targetId
      const results = await Promise.all([
        get('/api/performance/attendance', params),
        get('/api/oa/leave-quota', targetUsername ? { username: targetUsername } : undefined).catch(function () {
          return null
        }),
        get('/api/oa-extra/leave/comp-days', targetUsername ? { username: targetUsername } : undefined).catch(function () {
          return null
        }),
      ])
      const attData = (results[0] && results[0].data) || {}
      const view = att.buildMonthView(month, attData, att.todayStr())
      const sum = att.summarize(view.cells)
      const quota = results[1] && results[1].data ? results[1].data : null
      const compRes = results[2] && results[2].data ? results[2].data : null
      const hasData = view.cells.some(function (c) {
        return !c.empty && (c.rec || c.holiday)
      })
      this.setData({
        cells: view.cells,
        hasData: hasData,
        summary: {
          attendance: sum.attendance,
          abnormal: sum.abnormal,
          late: sum.late,
          leaveDays: sum.leaveDays,
          annualText: quota && quota.remaining_days != null ? String(quota.remaining_days) : '—',
          compText: compRes && compRes.days != null ? String(compRes.days) : '—',
        },
        abnormalList: sum.abnormalList,
      })
    } catch (e) {
      wx.showToast({ title: (e && e.message) || '加载考勤失败', icon: 'none' })
    } finally {
      this.setData({ loading: false })
    }
  },

  // ===== 月份切换 =====
  prevMonth() {
    const m = att.shiftMonth(this.data.month, -1)
    this.setData({ month: m, monthLabel: att.monthLabel(m), sheetOpen: false }, () => this.loadData())
  },

  nextMonth() {
    const m = att.shiftMonth(this.data.month, 1)
    this.setData({ month: m, monthLabel: att.monthLabel(m), sheetOpen: false }, () => this.loadData())
  },

  goToday() {
    const m = att.currentMonth()
    if (m === this.data.month) return
    this.setData({ month: m, monthLabel: att.monthLabel(m), sheetOpen: false }, () => this.loadData())
  },

  // ===== 日详情 / 管理员录入 =====
  openDay(e) {
    const idx = Number(e.currentTarget.dataset.index)
    const cell = this.data.cells[idx]
    if (!cell || cell.empty) return
    const rec = cell.rec || null
    const remark = (rec && rec.remark) || ''
    const holiday = cell.holiday
    let displayRemark = ''
    if (rec) {
      displayRemark = remark || '—'
    } else if (holiday) {
      displayRemark = '放假节点：' + (holiday.name || '放假')
    } else {
      displayRemark = cell.cls === 'future' ? '未到日期' : '无考勤记录'
    }
    const editStatus = rec && (rec.status === '正常' || rec.status === '异常') ? rec.status : '正常'
    this.setData({
      sheetOpen: true,
      sheetDate: cell.date,
      sheetTitle: att.formatDateTitle(cell.date),
      sheetStatusLabel: cell.statusLabel,
      sheetStatusClass: cell.statusClass,
      sheetCheckIn: (rec && rec.check_in) || '--:--',
      sheetCheckOut: (rec && rec.check_out) || '--:--',
      sheetLateCount: (rec && rec.late_count) || 0,
      sheetMissingCount: (rec && rec.missing_punch) || 0,
      sheetRemark: displayRemark,
      editStatus: editStatus,
      editRemark: rec ? remark : '',
    })
  },

  closeSheet() {
    this.setData({ sheetOpen: false })
  },

  selectEditStatus(e) {
    this.setData({ editStatus: e.currentTarget.dataset.status })
  },

  onEditRemark(e) {
    this.setData({ editRemark: e.detail.value || '' })
  },

  saveAttendance() {
    if (this.data.saving) return
    const user = this.data.user || {}
    const emp = this.data.selectedEmp
    const targetId = emp ? emp.id : user.id
    if (!targetId) {
      wx.showToast({ title: '未找到员工信息', icon: 'none' })
      return
    }
    const status = this.data.editStatus
    const date = this.data.sheetDate
    const remark = (this.data.editRemark || '').trim()
    wx.showModal({
      title: '确认保存考勤',
      content:
        '将 ' +
        date +
        ' 的考勤设为「' +
        status +
        '」' +
        (status === '清除' ? '（删除该日记录）' : '') +
        '，可能联动调休余额，确认保存？',
      confirmText: '保存',
      success: (res) => {
        if (!res.confirm) return
        const payload = { user_id: targetId, date: date, status: status }
        if (status !== '清除' && remark) payload.remark = remark
        this.setData({ saving: true })
        post('/api/performance/attendance', payload)
          .then(() => {
            wx.showToast({ title: status === '清除' ? '已清除' : '已保存', icon: 'success' })
            this.setData({ sheetOpen: false })
            this.loadData()
          })
          .catch((err) => {
            wx.showToast({ title: (err && err.message) || '保存失败', icon: 'none' })
          })
          .finally(() => {
            this.setData({ saving: false })
          })
      },
    })
  },

  // ===== 管理员切换员工 =====
  openEmpPicker() {
    if (!this.data.isAdmin) return
    const list = this._employees || this.data.employees || []
    this.setData({
      empPickerOpen: true,
      empKeyword: '',
      filteredEmployees: list,
      sheetOpen: false,
    })
    if (!this.data.empLoaded) this.loadEmployees()
  },

  closeEmpPicker() {
    this.setData({ empPickerOpen: false })
  },

  async loadEmployees() {
    try {
      const r = await get('/api/performance/members')
      const list = ((r && r.data) || []).map(function (u) {
        return { id: u.id, username: u.username || '', nickname: u.nickname || u.username || '' }
      })
      this._employees = list
      this.setData({
        employees: list,
        empLoaded: true,
        filteredEmployees: this.filterEmp(list, this.data.empKeyword),
      })
    } catch (e) {
      wx.showToast({ title: (e && e.message) || '员工列表加载失败', icon: 'none' })
    }
  },

  filterEmp(list, keyword) {
    const k = String(keyword || '')
      .trim()
      .toLowerCase()
    if (!k) return list || []
    return (list || []).filter(function (u) {
      return (
        String(u.nickname || '')
          .toLowerCase()
          .indexOf(k) >= 0 ||
        String(u.username || '')
          .toLowerCase()
          .indexOf(k) >= 0
      )
    })
  },

  onEmpSearch(e) {
    const kw = e.detail.value || ''
    this.setData({ empKeyword: kw, filteredEmployees: this.filterEmp(this._employees || [], kw) })
  },

  pickEmployee(e) {
    const idx = Number(e.currentTarget.dataset.index)
    const emp = this.data.filteredEmployees[idx]
    if (!emp) return
    this.setData(
      {
        selectedEmp: emp,
        selectedEmpId: emp.id,
        viewName: emp.nickname || emp.username,
        viewIsSelf: false,
        empPickerOpen: false,
        sheetOpen: false,
      },
      () => this.loadData()
    )
  },

  pickSelf() {
    const user = this.data.user || {}
    this.setData(
      {
        selectedEmp: null,
        selectedEmpId: null,
        viewName: user.nickname || user.username || '',
        viewIsSelf: true,
        empPickerOpen: false,
        sheetOpen: false,
      },
      () => this.loadData()
    )
  },
})
