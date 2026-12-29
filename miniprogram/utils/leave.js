// 请假业务工具：请假类型/单位、时长自动计算、列表数据整理
// 规则与网页端 OASystem.tsx（LeaveRequestModule）保持一致

const LEAVE_UNITS = {
  事假: '小时',
  病假: '天',
  年假: '小时',
  调休: '小时',
  婚假: '天',
  产假: '天',
  丧假: '天',
  其他: '天',
}
const LEAVE_TYPES = Object.keys(LEAVE_UNITS)

// 手动解析时间，避免 iOS 上 new Date('YYYY-MM-DD HH:mm') 返回 Invalid Date
function parseDateTime(text) {
  if (!text) return null
  const m = String(text).trim().match(/^(\d{4})-(\d{1,2})-(\d{1,2})(?:[ T](\d{1,2}):(\d{1,2}))?/)
  if (!m) return null
  const d = new Date(
    Number(m[1]),
    Number(m[2]) - 1,
    Number(m[3]),
    Number(m[4] || 0),
    Number(m[5] || 0),
    0,
    0
  )
  return isNaN(d.getTime()) ? null : d
}

function formatNum(v) {
  const n = Number(v)
  if (!isFinite(n)) return String(v == null ? '' : v)
  return String(Math.round(n * 100) / 100)
}

function formatDuration(duration, unit) {
  if (duration == null || duration === '') return ''
  return formatNum(duration) + (unit || '')
}

function dateText(v) {
  if (!v) return ''
  let s = String(v).trim()
  if (s.length > 16) s = s.slice(0, 16)
  if (s.slice(10) === ' 00:00') s = s.slice(0, 10)
  return s
}

/**
 * 自动计算请假时长（与网页端一致）
 * - 单位「天」：按总分钟数/480 向上取整，且不超过跨自然日天数
 * - 单位「小时」：逐日只统计与工作时段 09:00~12:30、14:00~18:30 的重叠分钟，半小时取整，下限 0.5
 */
function computeAutoDuration(startText, endText, unit) {
  const s = parseDateTime(startText)
  const e = parseDateTime(endText)
  if (!s || !e) return null
  const minutes = (e.getTime() - s.getTime()) / 60000
  if (minutes <= 0) return null
  if (unit === '天') {
    const daySpan = Math.trunc((e.getTime() - s.getTime()) / 86400000) + 1
    return Math.min(Math.max(1, Math.ceil(minutes / 480)), daySpan)
  }
  let total = 0
  const startDay = new Date(s.getFullYear(), s.getMonth(), s.getDate()).getTime()
  const endDay = new Date(e.getFullYear(), e.getMonth(), e.getDate()).getTime()
  const dayCount = Math.round((endDay - startDay) / 86400000)
  const slots = [
    [9, 0, 12, 30],
    [14, 0, 18, 30],
  ]
  for (let i = 0; i <= dayCount; i++) {
    for (let j = 0; j < slots.length; j++) {
      const a = slots[j]
      const ws = new Date(s.getFullYear(), s.getMonth(), s.getDate() + i, a[0], a[1], 0, 0)
      const we = new Date(s.getFullYear(), s.getMonth(), s.getDate() + i, a[2], a[3], 0, 0)
      const os = s.getTime() > ws.getTime() ? s : ws
      const oe = e.getTime() < we.getTime() ? e : we
      if (oe.getTime() > os.getTime()) total += (oe.getTime() - os.getTime()) / 60000
    }
  }
  const hours = Math.round((total / 60) * 2) / 2
  return Math.max(0.5, hours)
}

// 无时长扩展记录时按起止时段现算（单位小时）
function workDurText(startText, endText) {
  const hours = computeAutoDuration(startText, endText, '小时')
  return hours == null ? '' : formatDuration(hours, '小时')
}

function statusClass(status) {
  const s = String(status || '')
  if (!s) return 'muted'
  if (s.indexOf('通过') >= 0 && s.indexOf('驳回') < 0) return 'success'
  if (s.indexOf('驳回') >= 0 || s.indexOf('未') >= 0) return 'danger'
  if (s.indexOf('待') >= 0) return 'warning'
  return 'info'
}

/**
 * 合并请假单、时长扩展（/api/oa/leave-ext/list）与附件映射（/api/oa-extra/leave/attachments-map）
 */
function enrichLeaves(rows, extList, attMap) {
  const durMap = {}
  const timeMap = {}
  ;(extList || []).forEach(function (e) {
    const id = e.leave_id
    durMap[id] = formatDuration(e.duration, e.unit || '')
    if (e.start_at || e.end_at) {
      timeMap[id] = { start: e.start_at || '', end: e.end_at || '' }
    }
  })
  return (rows || []).map(function (r) {
    let att = r.attachments
    if (typeof att === 'string') {
      try {
        att = JSON.parse(att)
      } catch (err) {
        att = null
      }
    }
    if (!timeMap[r.id] && att && att.proxy_start_at) {
      timeMap[r.id] = { start: att.proxy_start_at, end: att.proxy_end_at || att.proxy_start_at }
    }
    const tm = timeMap[r.id]
    const startText = (tm && tm.start) || dateText(r.start_date) || '—'
    const endText = (tm && tm.end) || dateText(r.end_date) || '—'
    const duration = durMap[r.id] || workDurText(startText, endText) || '—'
    const urls = (attMap && attMap[String(r.id)]) || []
    return Object.assign({}, r, {
      name: r.nickname || r.username || '—',
      reason: r.reason || '—',
      duration: duration,
      startText: startText,
      endText: endText,
      timeRange: startText + ' ~ ' + endText,
      attachments: Array.isArray(urls) ? urls : [],
      statusClass: statusClass(r.status),
    })
  })
}

module.exports = {
  LEAVE_UNITS: LEAVE_UNITS,
  LEAVE_TYPES: LEAVE_TYPES,
  parseDateTime: parseDateTime,
  formatNum: formatNum,
  formatDuration: formatDuration,
  dateText: dateText,
  computeAutoDuration: computeAutoDuration,
  workDurText: workDurText,
  statusClass: statusClass,
  enrichLeaves: enrichLeaves,
}
