// 后端地址配置
// 开发调试：微信开发者工具 → 详情 → 本地设置 → 勾选「不校验合法域名、web-view（业务域名）、TLS 版本以及 HTTPS 证书」后，
//           可直接用本机后端或内网地址，例如 http://localhost:8002、http://192.168.1.10:8002
// 正式发布：改为已备案的 HTTPS 域名，并在小程序后台「开发管理 → 开发设置 → 服务器域名」配置 request / uploadFile 合法域名
module.exports = {
  API_BASE_URL: 'https://erp.bxhsrpa.com',
}
