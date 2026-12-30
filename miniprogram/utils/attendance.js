// 考勤板块工具：月历生成、状态分类、月度统计
// 状态判定规则与网页端 OASystem.tsx（考勤日历）保持一致

const WEEKDAYS = ['周日', '周一', '周二', '周三', '周四', '周五', '周六']

function pad2(n) {
  return n < 10 ? '0' + n : String(n)
}

function todayStr() {
  const d = new Date()
  return d.getFullYear() + '-' + pad2(d.getMonth() + 1) + '-' + pad2(d.getDate())
}

function currentMonth() {
  return todayStr().slice(0, 7)
}

function parseMonth(month) {
  const m = String(month || '').match(/^(\d{4})-(\d{1,2})$/)
  if (!m) return null
  return { year: Number(m[1]), month: Number(m[2]) }
}

function shiftMonth(month, delta) {
  const p = parseMonth(month)
  if (!p) return month
  const d = new Date(p.year, p.month - 1 + delta, 1)
  return d.getFullYear() + '-' + pad2(d.getMonth() + 1)
}

function monthLabel(month) {
  const p = parseMonth(month)
  if (!p) return ''
  return p.year + '年' + p.month + '月'
}

function daysInMonth(month) {
  const p = parseMonth(month)
  if (!p) return 30
  return new Date(p.year, p.month, 0).getDate()
}

function formatDateTitle(dateStr) {
  const m = String(dateStr || '').match(/^(\d{4})-(\d{1,2})-(\d{1,2})$/)
  if (!m) return dateStr || ''
  const d = new Date(Number(m[1]), Number(m[2]) - 1, Number(m[3]))
  return m[1] + '年' + Number(m[2]) + '月' + Number(m[3]) + '日 ' + WEEKDAYS[d.getDay()]
}

function remarkOf(rec) {
  return String((rec && rec.remark) || '')
}

/**
 * 单日状态分类（优先级：请假 > 迟到 > 异常 > 正常 > 放假 > 未记录/未来）
 * 返回：cls（格子样式类）、label（格子短文案）、statusLabel（详情标签）、statusClass（标签样式）
 */
function classify(date, rec, holiday, today) {
  const future = date > today
  if (rec) {
    const remark = remarkOf(rec)
    if (remark.indexOf('请假·') === 0) {
      return {
        cls: 'leave',
        label: remark.slice(3) || '请假',
        statusLabel: remark,
        statusClass: 'leave',
      }
    }
    if (remark.indexOf('迟到') === 0) {
      return { cls: 'late', label: '迟到', statusLabel: '迟到', statusClass: 'late' }
    }
    if (rec.status === '异常') {
      return { cls: 'abnormal', label: '异常', statusLabel: '异常', statusClass: 'danger' }
    }
    if (rec.status === '正常') {
      return { cls: 'normal', label: '正常', statusLabel: '正常', statusClass: 'success' }
    }
  }
  if (holiday) {
    const nm = holiday.name || '放假'
    return { cls: 'holiday', label: '休', statusLabel: '放假·' + nm, statusClass: 'success' }
  }
  if (future) {
    return { cls: 'future', label: '', statusLabel: '未到日期', statusClass: 'muted' }
  }
  return { cls: 'empty', label: '', statusLabel: '未记录', statusClass: 'muted' }
}

function findHoliday(date, holidays) {
  const list = holidays || []
  for (let i = 0; i < list.length; i++) {
    const h = list[i]
    if (h && h.start_date && h.end_date && date >= h.start_date && date <= h.end_date) return h
  }
  return null
}

/**
 * 生成周一起始的月历格子
 * @param {string} month YYYY-MM
 * @param {object} data { records: [], holidays: [] }（/api/performance/attendance 的 data）
 * @param {string} today YYYY-MM-DD，便于测试注入
 */
function buildMonthView(month, data, today) {
  const p = parseMonth(month)
  if (!p) return { cells: [], total: 0 }
  const todayVal = today || todayStr()
  const recMap = {}
  const records = (data && data.records) || []
  records.forEach(function (r) {
    if (r && r.date) recMap[r.date] = r
  })
  const holidays = (data && data.holidays) || []
  const total = daysInMonth(month)
  const firstDow = new Date(p.year, p.month - 1, 1).getDay()
  const lead = (firstDow + 6) % 7 // 周一为一周第一天
  const cells = []
  for (let i = 0; i < lead; i++) cells.push({ key: 'e' + i, empty: true })
  for (let day = 1; day <= total; day++) {
    const date = month + '-' + pad2(day)
    const rec = recMap[date] || null
    const hol = findHoliday(date, holidays)
    const info = classify(date, rec, hol, todayVal)
    cells.push({
      key: date,
      empty: false,
      date: date,
      day: day,
      today: date === todayVal,
      cls: info.cls,
      label: info.label,
      statusLabel: info.statusLabel,
      statusClass: info.statusClass,
      rec: rec,
      holiday: hol,
    })
  }
  return { cells: cells, total: total }
}

/**
 * 月度统计（基于月历格子）
 * - 出勤：状态正常且非请假/迟到标记的天数
 * - 异常：status === 异常 的天数，并生成异常明细
 * - 迟到：备注以「迟到」开头
 * - 请假：备注以「请假·」开头
 */
function summarize(cells) {
  let attendance = 0
  let abnormal = 0
  let late = 0
  let leaveDays = 0
  const abnormalList = []
  ;(cells || []).forEach(function (c) {
    if (!c || c.empty || !c.rec) return
    const rec = c.rec
    const remark = remarkOf(rec)
    const isLeave = remark.indexOf('请假·') === 0
    const isLate = remark.indexOf('迟到') === 0
    if (rec.status === '正常' && !isLeave && !isLate) attendance += 1
    if (rec.status === '异常') {
      abnormal += 1
      abnormalList.push({
        key: c.date,
        date: c.date,
        shortDate: c.date.slice(5).replace('-', '/'),
        remark: remark || '无签到/签退记录',
      })
    }
    if (isLate) late += 1
    if (isLeave) leaveDays += 1
  })
  return {
    attendance: attendance,
    abnormal: abnormal,
    late: late,
    leaveDays: leaveDays,
    abnormalList: abnormalList,
  }
}

module.exports = {
  todayStr: todayStr,
  currentMonth: currentMonth,
  parseMonth: parseMonth,
  shiftMonth: shiftMonth,
  monthLabel: monthLabel,
  daysInMonth: daysInMonth,
  formatDateTitle: formatDateTitle,
  classify: classify,
  buildMonthView: buildMonthView,
  summarize: summarize,
}
