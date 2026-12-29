const { request } = require('../../utils/request')
const { getToken, setAuth, clearAuth } = require('../../utils/auth')

Page({
  data: {
    username: '',
    password: '',
    loading: false,
    error: '',
    expired: false,
  },

  onLoad(options) {
    this.setData({ expired: (options && options.expired) === '1' })
    // 已登录则直接进入工作台
    if (getToken()) this.tryEnter()
  },

  onUsername(e) {
    this.setData({ username: e.detail.value, error: '' })
  },

  onPassword(e) {
    this.setData({ password: e.detail.value, error: '' })
  },

  async tryEnter() {
    try {
      const user = await request({ url: '/api/auth/me' })
      setAuth(getToken(), user)
      wx.switchTab({ url: '/pages/workbench/workbench' })
    } catch (e) {
      clearAuth()
    }
  },

  async submit() {
    if (this.data.loading) return
    const username = (this.data.username || '').trim()
    const password = this.data.password || ''
    if (!username) {
      this.setData({ error: '请输入账号' })
      return
    }
    if (!password) {
      this.setData({ error: '请输入密码' })
      return
    }
    this.setData({ loading: true, error: '', expired: false })
    try {
      const res = await request({
        url: '/api/auth/login',
        method: 'POST',
        data: { username: username, password: password },
        auth: false,
      })
      const token = res && res.access_token
      if (!token) throw new Error('登录失败，请稍后重试')
      wx.setStorageSync('token', token)
      const user = await request({ url: '/api/auth/me' })
      setAuth(token, user)
      wx.switchTab({ url: '/pages/workbench/workbench' })
    } catch (e) {
      clearAuth()
      this.setData({ error: (e && e.message) || '登录失败，请检查账号密码或网络后重试' })
    } finally {
      this.setData({ loading: false })
    }
  },
})
