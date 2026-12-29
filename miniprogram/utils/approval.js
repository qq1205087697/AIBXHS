// 其他审批业务（加班 / 报销 / 外出 / 设备领用 / 岗位招新）的统一配置与数据处理
// 接口路径与字段完全对照网页端 oaApi / outingApi 与后端对应 router

const requestApi = require('./request')
const { statusClass, formatNum } = require('./leave')

const TYPE_META = {
  overtime: {
    key: 'overtime',
    label: '加班',
    fullLabel: '加班申请',
    listUrl: '/api/oa/overtimes',
    createUrl: '/api/oa/overtimes',
    scoped: true,
  },
  reimburse: {
    key: 'reimburse',
    label: '报销',
    fullLabel: '报销申请',
    listUrl: '/api/oa/reimbursements',
    createUrl: '/api/oa/reimbursements',
    scoped: true,
  },
  outing: {
    key: 'outing',
    label: '外出',
    fullLabel: '外出申请',
    listUrl: '/api/oa/outing/requests',
    createUrl: '/api/oa/outing/requests',
    scoped: true,
  },
  supply: {
    key: 'supply',
    label: '领用',
    fullLabel: '设备领用申请',
    listUrl: '/api/oa/supplies',
    createUrl: '/api/oa/supplies',
    scoped: false,
  },
  hiring: {
    key: 'hiring',
    label: '招新',
    fullLabel: '岗位招新申请',
    listUrl: '/api/oa/hiring-requests',
    createUrl: '/api/oa/hiring-requests',
    scoped: true,
  },
}

const TYPE_KEYS = ['overtime', 'reimburse', 'outing', 'supply', 'hiring']

function parseTs(text) {
  if (!text) return 0
  const m = String(text)
    .trim()
    .match(/^(\d{4})-(\d{1,2})-(\d{1,2})(?:[ T](\d{1,2}):(\d{1,2})(?::(\d{1,2}))?)?/)
  if (!m) return 0
  const d = new Date(
    Number(m[1]),
    Number(m[2]) - 1,
    Number(m[3]),
    Number(m[4] || 0),
    Number(m[5] || 0),
    Number(m[6] || 0)
  )
  return isNaN(d.getTime()) ? 0 : d.getTime()
}

function shortTime(v) {
  if (!v) return ''
  return String(v).replace('T', ' ').slice(0, 16)
}

function money(v) {
  const n = Number(v)
  return isFinite(n) ? n.toFixed(2) : '0.00'
}

// 附件兼容两种存法：纯 URL，或网页端历史格式「文件名: URL」
function extractUrls(list) {
  const out = []
  ;(list || []).forEach(function (x) {
    const s = String(x || '').trim()
    if (!s) return
    const i = s.indexOf('http')
    out.push(i >= 0 ? s.slice(i) : s)
  })
  return out
}

function normalizeOvertime(r) {
  const start = shortTime(r.start_at)
  const end = shortTime(r.end_at)
  const dur = formatNum(r.duration) + ' 小时'
  return {
    fields: [
      { label: '加班时长', value: dur, strong: true },
      { label: '开始时间', value: start || '—' },
      { label: '结束时间', value: end || '—' },
      { label: '加班事由', value: r.reason || '—', block: true },
    ],
    headline: '加班 ' + dur,
    timeText: (start || '—') + ' ~ ' + (end || '—'),
    reason: r.reason || '',
    details: [],
    attachments: [],
    approveNote: r.approve_note || '',
    approver: r.approver || '',
    createdAt: shortTime(r.created_at),
  }
}

function normalizeReimburse(r) {
  const details = (Array.isArray(r.details) ? r.details : []).map(function (d, i) {
    return {
      key: i,
      content: (d && (d.content || d.name)) || '—',
      date: (d && d.date) || '—',
      amountText: '¥' + money(d && d.amount),
    }
  })
  const totalText = '¥' + money(r.total)
  return {
    fields: [
      { label: '报销类型', value: r.type || '—' },
      { label: '合计金额', value: totalText, strong: true },
      { label: '报销事由', value: r.reason || '—', block: true },
    ],
    headline: (r.type || '报销') + ' ' + totalText,
    timeText: '',
    reason: r.reason || '',
    details: details,
    attachments: r.attachment_url ? extractUrls([r.attachment_url]) : [],
    attachmentName: r.attachment_name || '',
    approveNote: r.approve_note || '',
    approver: r.approver || '',
    createdAt: shortTime(r.created_at),
  }
}

function normalizeOuting(r) {
  const start = shortTime(r.start_at)
  const end = shortTime(r.end_at)
  const timeText = start || end ? (start || '—') + ' ~ ' + (end || '—') : ''
  return {
    fields: [
      { label: '外出类型', value: r.outing_type || '—' },
      { label: '外出时间', value: timeText || '—' },
      { label: '外出地址', value: r.address || '—', block: true },
      { label: '外出事由', value: r.reason || '—', block: true },
    ],
    headline: (r.outing_type || '外出') + ' · ' + (r.reason || ''),
    timeText: timeText,
    reason: r.reason || '',
    details: [],
    attachments: extractUrls(r.attachments),
    approveNote: r.approve_note || '',
    approver: r.approver || '',
    createdAt: shortTime(r.created_at),
  }
}

function normalizeSupply(r) {
  const isBorrow = !!r.is_borrow
  const status = r.status || '待审批'
  const borrowStatus = r.borrow_status || (isBorrow && status === '已通过' ? '借出中' : '')
  const fields = [
    { label: '设备名称', value: r.item_name || '—', strong: true },
    { label: '数量', value: String(r.quantity == null ? '' : r.quantity) },
    { label: '申请类型', value: isBorrow ? '借用（需归还）' : '领用' },
  ]
  if (isBorrow) {
    fields.push({ label: '预计归还日期', value: r.expected_return_date || '—' })
    fields.push({ label: '借还状态', value: borrowStatus || '—' })
  }
  fields.push({ label: '用途说明', value: r.note || '—', block: true })
  if (r.reviewer_name) fields.push({ label: '审批人', value: r.reviewer_name })
  if (r.returned_at) fields.push({ label: '归还时间', value: shortTime(r.returned_at) })
  if (r.return_note) fields.push({ label: '归还备注', value: r.return_note, block: true })
  return {
    fields: fields,
    headline: (r.item_name || '设备') + ' ×' + (r.quantity == null ? 0 : r.quantity),
    timeText: isBorrow && r.expected_return_date ? '预计归还 ' + r.expected_return_date : '',
    reason: r.note || '',
    details: [],
    attachments: [],
    approveNote: r.review_note || '',
    approver: r.reviewer_name || '',
    createdAt: shortTime(r.created_at),
    isBorrow: isBorrow,
    borrowStatus: borrowStatus,
    canReturn: isBorrow && status === '已通过' && borrowStatus !== '已归还',
  }
}

function normalizeHiring(r) {
  const count = r.headcount == null ? 0 : r.headcount
  return {
    fields: [
      { label: '岗位名称', value: r.position_name || '—', strong: true },
      { label: '所属部门', value: r.department || '—' },
      { label: '需求人数', value: count + ' 人' },
      { label: '期望到岗', value: r.expected_date || '—' },
      { label: '岗位要求', value: r.requirement || '—', block: true },
      { label: '申请原因', value: r.reason || '—', block: true },
    ],
    headline: (r.position_name || '岗位') + ' × ' + count + ' 人',
    timeText: r.expected_date ? '期望到岗 ' + r.expected_date : '',
    reason: r.reason || '',
    details: [],
    attachments: [],
    approveNote: r.approve_note || '',
    approver: r.approver || '',
    createdAt: shortTime(r.created_at),
  }
}

const NORMALIZERS = {
  overtime: normalizeOvertime,
  reimburse: normalizeReimburse,
  outing: normalizeOuting,
  supply: normalizeSupply,
  hiring: normalizeHiring,
}

function normalize(typeKey, raw) {
  const meta = TYPE_META[typeKey] || {}
  const row = raw || {}
  const fn = NORMALIZERS[typeKey]
  const body = fn ? fn(row) : {}
  const status = row.status || '待审批'
  const pending = status === '待审批'
  return Object.assign(
    {
      id: row.id,
      uid: typeKey + '-' + row.id,
      typeKey: typeKey,
      typeLabel: meta.label || typeKey,
      typeFullLabel: meta.fullLabel || '',
      username: row.username || '',
      name: row.nickname || row.username || '—',
      status: status,
      statusClass: statusClass(status),
      canWithdraw: (typeKey === 'outing' || typeKey === 'supply') && pending,
      sortTs: parseTs(row.created_at) || Number(row.id) || 0,
      raw: row,
    },
    body
  )
}

async function fetchList(typeKey, scope) {
  const meta = TYPE_META[typeKey]
  if (!meta) return []
  const res = await requestApi.get(meta.listUrl, meta.scoped ? { scope: scope || 'mine' } : undefined)
  const rows = (res && res.data) || []
  return rows.map(function (r) {
    return normalize(typeKey, r)
  })
}

async function fetchAll(scope) {
  const groups = await Promise.all(
    TYPE_KEYS.map(function (k) {
      return fetchList(k, scope).catch(function () {
        return []
      })
    })
  )
  const all = []
  groups.forEach(function (list) {
    list.forEach(function (x) {
      all.push(x)
    })
  })
  all.sort(function (a, b) {
    return b.sortTs - a.sortTs
  })
  return all
}

const REVIEW_SPEC = {
  overtime: {
    method: 'POST',
    url: function (id) {
      return '/api/oa/overtimes/' + id + '/review'
    },
    body: function (status, note) {
      return { status: status, approve_note: note || '' }
    },
  },
  reimburse: {
    method: 'POST',
    url: function (id) {
      return '/api/oa/reimbursements/' + id + '/review'
    },
    body: function (status, note) {
      return { status: status, approve_note: note || '' }
    },
  },
  outing: {
    method: 'PATCH',
    url: function (id) {
      return '/api/oa/outing/requests/' + id + '/review'
    },
    body: function (status, note) {
      return { status: status, approve_note: note || '' }
    },
  },
  supply: {
    method: 'PATCH',
    url: function (id) {
      return '/api/oa/supplies/' + id + '/review'
    },
    body: function (status, note) {
      return { status: status, note: note || '' }
    },
  },
  hiring: {
    method: 'POST',
    url: function (id) {
      return '/api/oa/hiring-requests/' + id + '/review'
    },
    body: function (status, note) {
      return { status: status, approve_note: note || '' }
    },
  },
}

function review(typeKey, id, status, note) {
  const spec = REVIEW_SPEC[typeKey]
  if (!spec) return Promise.reject(new Error('不支持的审批类型'))
  return requestApi.request({
    url: spec.url(id),
    method: spec.method,
    data: spec.body(status, note),
  })
}

function withdraw(typeKey, id) {
  if (typeKey === 'outing') return requestApi.delete('/api/oa/outing/requests/' + id)
  if (typeKey === 'supply') return requestApi.delete('/api/oa/supplies/' + id)
  return Promise.reject(new Error('该申请不支持撤回'))
}

function returnSupply(id, note) {
  return requestApi.post('/api/oa/supplies/' + id + '/return', { return_note: note || '' })
}

function create(typeKey, payload) {
  const meta = TYPE_META[typeKey]
  if (!meta) return Promise.reject(new Error('不支持的申请类型'))
  return requestApi.post(meta.createUrl, payload)
}

module.exports = {
  TYPE_META: TYPE_META,
  TYPE_KEYS: TYPE_KEYS,
  normalize: normalize,
  fetchList: fetchList,
  fetchAll: fetchAll,
  review: review,
  withdraw: withdraw,
  returnSupply: returnSupply,
  create: create,
  parseTs: parseTs,
  shortTime: shortTime,
  extractUrls: extractUrls,
}
