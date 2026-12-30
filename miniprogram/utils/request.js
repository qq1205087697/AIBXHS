const { API_BASE_URL } = require('../config')

function getToken() {
  return wx.getStorageSync('token') || ''
}

// 登录态失效：清理本地缓存并回到登录页
function redirectToLogin() {
  wx.removeStorageSync('token')
  wx.removeStorageSync('user')
  const pages = getCurrentPages()
  const current = pages.length ? pages[pages.length - 1].route : ''
  if (current === 'pages/login/login') return
  wx.reLaunch({ url: '/pages/login/login?expired=1' })
}

/**
 * 统一请求封装（对接现有 FastAPI 后端，JWT 走 Authorization: Bearer）
 * 返回值与网页端一致：多数接口为 { success, data }，/api/auth/me 直接返回用户对象
 */
function request(options) {
  const opts = options || {}
  const method = opts.method || 'GET'
  const auth = opts.auth !== false
  return new Promise((resolve, reject) => {
    const header = Object.assign({ 'Content-Type': 'application/json' }, opts.header || {})
    if (auth) {
      const token = getToken()
      if (token) header.Authorization = 'Bearer ' + token
    }
    wx.request({
      url: API_BASE_URL + opts.url,
      method: method,
      data: opts.data,
      header: header,
      timeout: 30000,
      success(res) {
        const status = res.statusCode
        if (status >= 200 && status < 300) {
          resolve(res.data)
          return
        }
        const body = res.data || {}
        let msg = body.detail || body.message || ''
        if (Array.isArray(msg)) msg = '参数校验失败'
        if (status === 401) {
          if (auth) redirectToLogin()
          reject(new Error(msg || '登录已过期，请重新登录'))
          return
        }
        reject(new Error(msg || '请求失败（' + status + '）'))
      },
      fail(err) {
        const errMsg = (err && err.errMsg) || ''
        console.error('[request] fail', url, errMsg)
        if (errMsg.indexOf('domain list') >= 0) {
          reject(new Error('请求域名未在小程序后台配置合法域名'))
          return
        }
        reject(new Error('网络异常，请检查网络或后端地址配置'))
      },
    })
  })
}

function get(url, data) {
  return request({ url: url, method: 'GET', data: data })
}
function post(url, data) {
  return request({ url: url, method: 'POST', data: data })
}
function patch(url, data) {
  return request({ url: url, method: 'PATCH', data: data })
}
function del(url, data) {
  return request({ url: url, method: 'DELETE', data: data })
}

// 图片上传（请假截图）：wx.uploadFile 调现有 /api/upload/image，返回公网 URL
function uploadImage(filePath) {
  return new Promise((resolve, reject) => {
    const header = {}
    const token = getToken()
    if (token) header.Authorization = 'Bearer ' + token
    wx.uploadFile({
      url: API_BASE_URL + '/api/upload/image',
      filePath: filePath,
      name: 'file',
      header: header,
      success(res) {
        let body = {}
        try {
          body = JSON.parse(res.data || '{}')
        } catch (e) {
          body = {}
        }
        if (res.statusCode >= 200 && res.statusCode < 300 && body.data && body.data.url) {
          resolve(body.data.url)
          return
        }
        if (res.statusCode === 401) redirectToLogin()
        reject(new Error(body.detail || body.message || '上传失败'))
      },
      fail() {
        reject(new Error('上传失败，请检查网络'))
      },
    })
  })
}

module.exports = {
  request: request,
  get: get,
  post: post,
  patch: patch,
  delete: del,
  uploadImage: uploadImage,
  getToken: getToken,
}
