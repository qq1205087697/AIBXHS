const TOKEN_KEY = 'token'
const USER_KEY = 'user'

function getToken() {
  return wx.getStorageSync(TOKEN_KEY) || ''
}

function getUser() {
  return wx.getStorageSync(USER_KEY) || null
}

function setAuth(token, user) {
  if (token) wx.setStorageSync(TOKEN_KEY, token)
  if (user) wx.setStorageSync(USER_KEY, user)
}

function clearAuth() {
  wx.removeStorageSync(TOKEN_KEY)
  wx.removeStorageSync(USER_KEY)
}

// 与网页端 isAdminRole 一致：admin / administrator / hr 同权
function isAdmin(user) {
  const role = String((user && user.role) || '').toLowerCase()
  return ['admin', 'administrator', 'hr'].indexOf(role) >= 0
}

module.exports = {
  getToken: getToken,
  getUser: getUser,
  setAuth: setAuth,
  clearAuth: clearAuth,
  isAdmin: isAdmin,
}
