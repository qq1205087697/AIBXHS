#!/usr/bin/env node
/**
 * 美团外卖 H5 自动登录（手机号 + 从 OA 验证码转发器获取短信验证码）。
 *
 * 用法： node meituan_auto_login.mjs <phone> <smsApiUrl> <cliHome> [timeoutSec]
 *   smsApiUrl 为 OA 开放取码接口，形如：
 *   http://127.0.0.1:8002/api/oa/sms/open/latest?token=xxx&platform=美团&limit=5
 * 输出：最后一行形如 __RESULT__{"success":true,"message":"..."}
 * 成功后按 meituan-cli 的 session.json 格式写入 <cliHome>/session.json。
 */
import { spawn } from "node:child_process";
import { mkdtempSync, rmSync, writeFileSync, renameSync, existsSync, mkdirSync, readFileSync } from "node:fs";
import { tmpdir, homedir } from "node:os";
import { join } from "node:path";

const [phone, smsApiUrl, cliHomeArg, timeoutArg] = process.argv.slice(2);
const timeoutMs = (Number(timeoutArg) || 150) * 1000;
const cliHome = (cliHomeArg || process.env.MEITUAN_CLI_HOME || join(homedir(), ".config", "meituan-cli")).trim();
const chromePath = (process.env.MEITUAN_CLI_BROWSER || "").trim()
  || "C:/Program Files/Google/Chrome/Application/chrome.exe";
const H5 = "https://h5.waimai.meituan.com";
const LOGIN_URL = `${H5}/waimai/mindex/mine`;
const UA = "Mozilla/5.0 (iPhone; CPU iPhone OS 15_0 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/15.0 Mobile/15E148 Safari/604.1";
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
let resultSent = false;
function emit(obj) {
  resultSent = true;
  process.stdout.write("\n__RESULT__" + JSON.stringify(obj) + "\n");
}

class CDP {
  constructor(wsUrl) {
    this.wsUrl = wsUrl;
    this.id = 0;
    this.pending = new Map();
  }
  open() {
    return new Promise((resolve, reject) => {
      this.ws = new WebSocket(this.wsUrl);
      const timer = setTimeout(() => reject(new Error("连接浏览器调试端口超时")), 15000);
      this.ws.addEventListener("open", () => { clearTimeout(timer); resolve(); }, { once: true });
      this.ws.addEventListener("error", (e) => { clearTimeout(timer); reject(new Error("浏览器调试连接失败: " + (e?.message || ""))); }, { once: true });
      this.ws.addEventListener("message", (ev) => {
        try {
          const m = JSON.parse(typeof ev.data === "string" ? ev.data : String(ev.data));
          if (m.id && this.pending.has(m.id)) {
            const { resolve: res, reject: rej } = this.pending.get(m.id);
            this.pending.delete(m.id);
            if (m.error) rej(new Error(m.error.message || "CDP error")); else res(m.result);
          }
        } catch { /* ignore */ }
      });
    });
  }
  send(method, params = {}) {
    const id = ++this.id;
    return new Promise((resolve, reject) => {
      this.pending.set(id, { resolve, reject });
      try { this.ws.send(JSON.stringify({ id, method, params })); } catch (e) { reject(e); return; }
      setTimeout(() => {
        if (this.pending.has(id)) { this.pending.delete(id); reject(new Error("CDP 超时: " + method)); }
      }, 30000);
    });
  }
  async eval(expression) {
    const r = await this.send("Runtime.evaluate", { expression, awaitPromise: true, returnByValue: true });
    if (r?.exceptionDetails) throw new Error(r.exceptionDetails.text || "页面脚本执行失败");
    return r?.result?.value;
  }
  close() { try { this.ws && this.ws.close(); } catch { /* ignore */ } }
}

function launchChrome(profileDir) {
  const proc = spawn(chromePath, [
    `--user-data-dir=${profileDir}`,
    "--remote-debugging-port=0",
    "--no-first-run",
    "--no-default-browser-check",
    "--disable-sync",
    "--mute-audio",
    "--window-size=430,932",
    "about:blank",
  ], { stdio: ["ignore", "ignore", "pipe"] });
  const ready = new Promise((resolve, reject) => {
    let buf = "";
    const timer = setTimeout(() => reject(new Error("Chrome 启动超时")), 20000);
    proc.stderr.on("data", (d) => {
      buf += String(d);
      const m = buf.match(/DevTools listening on (ws:\/\/\S+)/);
      if (m) { clearTimeout(timer); resolve(m[1]); }
    });
    proc.once("exit", (code) => { clearTimeout(timer); reject(new Error("Chrome 提前退出: " + code)); });
  });
  return { proc, ready };
}

async function pageWsUrl(port) {
  for (let i = 0; i < 25; i++) {
    try {
      const r = await fetch(`http://127.0.0.1:${port}/json/list`);
      const arr = await r.json();
      const pg = arr.find((t) => t.type === "page" && t.webSocketDebuggerUrl);
      if (pg) return pg.webSocketDebuggerUrl;
    } catch { /* retry */ }
    await sleep(300);
  }
  throw new Error("无法获取浏览器页面调试地址");
}

async function fetchSms() {
  try {
    const r = await fetch(smsApiUrl, { headers: { Accept: "application/json" } });
    const j = await r.json();
    return Array.isArray(j?.data) ? j.data : [];
  } catch {
    return [];
  }
}

const SNAPSHOT_JS = `(() => {
  const vis = (el) => !!(el && (el.offsetWidth || el.offsetHeight || el.getClientRects().length));
  const inputs = [...document.querySelectorAll('input')].filter(vis);
  const desc = (i) => ((i.placeholder || '') + ' ' + (i.name || '') + ' ' + (i.id || '') + ' ' + (i.type || '')).toLowerCase();
  const phoneEl = inputs.find((i) => /手机|电话|tel/.test(desc(i)) && i.type !== 'checkbox' && i.type !== 'radio');
  const codeEl = inputs.find((i) => /验证|动态|code/.test(desc(i)) && i !== phoneEl);
  const clickables = [...document.querySelectorAll('button, [role="button"], a, div, span')]
    .filter((el) => vis(el) && (el.textContent || '').trim().length > 0 && (el.textContent || '').trim().length <= 16)
    .map((el) => ({ text: (el.textContent || '').trim(), tag: el.tagName }));
  const texts = [...new Set(clickables.map((c) => c.text))];
  return {
    url: location.href,
    title: document.title,
    bodyText: ((document.body && document.body.innerText) || '').replace(/\\s+/g, ' ').slice(0, 400),
    hasPhone: !!phoneEl,
    hasCode: !!codeEl,
    phoneValue: phoneEl ? phoneEl.value : '',
    codeValue: codeEl ? codeEl.value : '',
    texts: texts.slice(0, 60),
  };
})()`;

const SET_INPUT_JS = (selectorExpr, value) => `(() => {
  const vis = (el) => !!(el && (el.offsetWidth || el.offsetHeight || el.getClientRects().length));
  const inputs = [...document.querySelectorAll('input')].filter(vis);
  const desc = (i) => ((i.placeholder || '') + ' ' + (i.name || '') + ' ' + (i.id || '') + ' ' + (i.type || '')).toLowerCase();
  const phoneEl = inputs.find((i) => /手机|电话|tel/.test(desc(i)) && i.type !== 'checkbox' && i.type !== 'radio');
  const codeEl = inputs.find((i) => /验证|动态|code/.test(desc(i)) && i !== phoneEl);
  const el = ${selectorExpr};
  if (!el) return false;
  try { el.focus(); } catch {}
  const setter = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value').set;
  setter.call(el, ${JSON.stringify(value)});
  el.dispatchEvent(new Event('input', { bubbles: true }));
  el.dispatchEvent(new Event('change', { bubbles: true }));
  return true;
})()`;

const CLICK_TEXT_JS = (labelsJson) => `(() => {
  const labels = ${labelsJson};
  const vis = (el) => !!(el && (el.offsetWidth || el.offsetHeight || el.getClientRects().length));
  const all = [...document.querySelectorAll('button, [role="button"], a, div, span')]
    .filter((el) => vis(el) && (el.textContent || '').trim().length > 0 && (el.textContent || '').trim().length <= 16);
  for (const label of labels) {
    const cands = all.filter((el) => (el.textContent || '').trim().includes(label));
    if (cands.length) {
      cands.sort((a, b) => (a.textContent || '').length - (b.textContent || '').length);
      const el = cands[0];
      try { el.click(); return (el.textContent || '').trim(); } catch {}
    }
  }
  return '';
})()`;

// 自动勾选/同意用户协议与隐私政策（含协议的弹窗/悬浮层）
const AGREE_JS = `(() => {
  const vis = (el) => !!(el && (el.offsetWidth || el.offsetHeight || el.getClientRects().length));
  const clicks = [];
  const boxes = [...document.querySelectorAll('input[type="checkbox"], [role="checkbox"]')].filter(vis);
  for (const b of boxes) {
    const checked = b.type === 'checkbox' ? !!b.checked : b.getAttribute('aria-checked') === 'true';
    if (!checked) {
      try { b.click(); clicks.push('checkbox'); } catch {}
      break;
    }
  }
  if (!clicks.length) {
    const nodes = [...document.querySelectorAll('label, div, span, p, i')].filter(vis);
    const hit = nodes.find((el) => /我已阅读|已阅读并同意|同意.*用户协议|勾选.*协议/.test(el.textContent || '')
      && (el.textContent || '').trim().length <= 120);
    if (hit) {
      // 尽量点击协议文案前的勾选圆圈/图标，避免直接点开协议外链导致离开登录页
      const box = hit.querySelector('i, svg, [class*="check"], [class*="Check"]')
        || hit.previousElementSibling || hit.firstElementChild;
      try { (box || hit).click(); clicks.push(box ? 'agree-box' : 'agree-text'); } catch {}
    }
  }
  const btns = [...document.querySelectorAll('button, [role="button"], a, div, span')].filter(vis)
    .filter((el) => (el.textContent || '').trim().length > 0 && (el.textContent || '').trim().length <= 12);
  const agreeBtn = btns.find((el) => /^(同意|同意并继续|同意并登录|我同意|同意并开启|允许|确定)$/.test((el.textContent || '').trim()));
  if (agreeBtn) {
    try { agreeBtn.click(); clicks.push('btn:' + agreeBtn.textContent.trim()); } catch {}
  }
  return clicks.join(',');
})()`;

async function main() {
  if (!phone || !smsApiUrl) throw new Error("缺少手机号或取码接口参数");
  const profileDir = mkdtempSync(join(tmpdir(), "meituan-auto-login-"));
  let cdp = null;
  let chromeProc = null;
  try {
    const launched = launchChrome(profileDir);
    chromeProc = launched.proc;
    const browserWs = await launched.ready;
    const port = new URL(browserWs).port;
    cdp = new CDP(await pageWsUrl(port));
    await cdp.open();
    await cdp.send("Page.enable");
    await cdp.send("Runtime.enable");
    await cdp.send("Network.enable");
    await cdp.send("Emulation.setDeviceMetricsOverride", { width: 390, height: 664, deviceScaleFactor: 3, mobile: true });
    await cdp.send("Emulation.setUserAgentOverride", { userAgent: UA, acceptLanguage: "zh-CN,zh;q=0.9", platform: "iPhone" });
    await cdp.send("Emulation.setTouchEmulationEnabled", { enabled: true, maxTouchPoints: 5 });
    await cdp.send("Emulation.setTimezoneOverride", { timezoneId: "Asia/Shanghai" });
    await cdp.send("Emulation.setLocaleOverride", { locale: "zh-CN" });
    await cdp.send("Page.navigate", { url: LOGIN_URL });

    // 记录触发前的短信游标，避免拿到旧验证码
    const initialSms = await fetchSms();
    let lastSmsId = Math.max(0, ...initialSms.map((x) => Number(x.id) || 0));

    let loggedIn = false;
    let smsRequested = false;
    let smsRequestedAt = 0;
    let smsRetries = 0;
    let code = "";
    let codeFilled = false;
    let submitClicked = false;
    let submitTries = 0;
    let lastSubmitAt = 0;
    let confirmClicks = 0;
    let lastSnapshot = null;
    const started = Date.now();
    const deadline = started + timeoutMs;

    while (Date.now() < deadline) {
      await sleep(1500);
      try {
        const cookies = (await cdp.send("Network.getCookies", { urls: [H5] }))?.cookies || [];
        if (cookies.some((c) => c.name === "token" && c.value)) {
          // 等待页面跳回 H5 后再读取 localStorage
          await sleep(1800);
          loggedIn = true;
          break;
        }
      } catch { /* ignore */ }

      let st;
      try {
        st = await cdp.eval(SNAPSHOT_JS);
      } catch {
        continue;
      }
      if (!st) continue;
      lastSnapshot = st;

      // 处理「检测到当前登录环境异常，确认是不是本人账号」确认页：点「是我的账号」
      if (/检测到当前登录环境异常|是不是您本人的账号|不是您本人的账号/.test(st.bodyText || "")
        || (st.texts || []).includes("是我的账号")) {
        if (confirmClicks < 4) {
          const ok = await cdp.eval(CLICK_TEXT_JS(JSON.stringify(["是我的账号"]))).catch(() => "");
          if (ok) {
            confirmClicks++;
            await sleep(1600);
            st = await cdp.eval(SNAPSHOT_JS).catch(() => st);
            lastSnapshot = st;
          }
        }
      }

      // 自动勾选/同意用户协议与隐私政策
      if (st && /用户协议|隐私政策|我已阅读|我已同意/.test(st.bodyText || "")) {
        const agreed = await cdp.eval(AGREE_JS).catch(() => "");
        if (agreed) {
          await sleep(600);
          st = await cdp.eval(SNAPSHOT_JS).catch(() => st);
          lastSnapshot = st;
        }
      }

      if (st.url.startsWith(H5) && !/\/login/.test(st.url) && !/passport|ilogin/.test(st.url)) {
        // 可能已经完成登录跳转
        const c2 = (await cdp.send("Network.getCookies", { urls: [H5] }).catch(() => ({})))?.cookies || [];
        if (c2.some((c) => c.name === "token" && c.value)) { loggedIn = true; break; }
      }

      // 1) 填手机号
      if (st.hasPhone && st.phoneValue !== phone) {
        await cdp.eval(SET_INPUT_JS("phoneEl", phone)).catch(() => null);
        await sleep(400);
        st = await cdp.eval(SNAPSHOT_JS).catch(() => st);
        lastSnapshot = st;
      }

      // 2) 请求验证码（只点一次；若协议未勾选/弹窗拦截，稍后重试一次）
      if (!smsRequested && st && st.hasPhone) {
        await cdp.eval(AGREE_JS).catch(() => "");
        const clicked = await cdp.eval(CLICK_TEXT_JS(JSON.stringify(["获取验证码", "发送验证码", "获取短信", "发送短信"]))).catch(() => "");
        if (clicked) {
          smsRequested = true;
          smsRequestedAt = Date.now();
          const nowSms = await fetchSms();
          lastSmsId = Math.max(lastSmsId, ...nowSms.map((x) => Number(x.id) || 0));
        } else {
          // 部分登录页需先点「下一步/登录」
          const nextClicked = await cdp.eval(CLICK_TEXT_JS(JSON.stringify(["下一步", "手机号登录", "登录/注册", "登录"]))).catch(() => "");
          if (nextClicked) {
            await sleep(1200);
            const st2 = await cdp.eval(SNAPSHOT_JS).catch(() => null);
            if (st2) lastSnapshot = st2;
            await cdp.eval(AGREE_JS).catch(() => "");
            const c2 = await cdp.eval(CLICK_TEXT_JS(JSON.stringify(["获取验证码", "发送验证码", "获取短信", "发送短信"]))).catch(() => "");
            if (c2) {
              smsRequested = true;
              smsRequestedAt = Date.now();
              const nowSms = await fetchSms();
              lastSmsId = Math.max(lastSmsId, ...nowSms.map((x) => Number(x.id) || 0));
            }
          } else if (st.hasCode) {
            smsRequested = true;
            smsRequestedAt = Date.now();
          }
        }
      } else if (smsRequested && !code && Date.now() - smsRequestedAt > 8000 && smsRetries < 2) {
        // 可能因未同意协议导致验证码未真正发送：勾选协议后重试点击
        smsRetries++;
        await cdp.eval(AGREE_JS).catch(() => "");
        await sleep(500);
        const retryBtn = await cdp.eval(CLICK_TEXT_JS(JSON.stringify(["获取验证码", "发送验证码", "获取短信", "发送短信", "重新发送", "重新获取"]))).catch(() => "");
        if (retryBtn) {
          smsRequestedAt = Date.now();
          const nowSms = await fetchSms();
          lastSmsId = Math.max(lastSmsId, ...nowSms.map((x) => Number(x.id) || 0));
        }
      }

      // 3) 轮询短信验证码
      if (smsRequested && !code) {
        const list = await fetchSms();
        const fresh = list
          .filter((x) => Number(x.id || 0) > lastSmsId && x.code && String(x.code).trim())
          .sort((a, b) => Number(b.id) - Number(a.id));
        if (fresh.length) code = String(fresh[0].code).trim();
      }

      // 4) 填验证码并提交
      if (code && st && st.hasCode && !codeFilled) {
        const ok = await cdp.eval(SET_INPUT_JS("codeEl", code)).catch(() => false);
        if (ok) { codeFilled = true; await sleep(500); }
      }
      if (codeFilled && !submitClicked) {
        await cdp.eval(AGREE_JS).catch(() => "");
        const btn = await cdp.eval(CLICK_TEXT_JS(JSON.stringify(["登录", "确定", "验证", "提交", "进入"]))).catch(() => "");
        if (btn) { submitClicked = true; lastSubmitAt = Date.now(); await sleep(1400); }
      } else if (codeFilled && submitClicked && Date.now() - lastSubmitAt > 6000 && submitTries < 5) {
        // 登录未成功（可能协议弹窗拦截/页面二次确认）：勾选协议后重试点击登录
        submitTries++;
        await cdp.eval(AGREE_JS).catch(() => "");
        await sleep(400);
        const btn = await cdp.eval(CLICK_TEXT_JS(JSON.stringify(["登录", "确定", "验证", "提交", "进入"]))).catch(() => "");
        if (btn) { lastSubmitAt = Date.now(); await sleep(1400); }
      }
    }

    if (!loggedIn) {
      const snap = lastSnapshot || {};
      let hint = "";
      if (/安全验证|滑块|拖动|图形验证|人机|操作频繁|请求过于频繁/.test(snap.bodyText || "")) hint = "（出现美团安全验证/滑块，请人工处理）";
      else if (/检测到当前登录环境异常|是不是您本人的账号/.test(snap.bodyText || "")) hint = "（停在「是我的账号」账号确认页，未能自动确认）";
      else if (/用户协议|隐私政策/.test(snap.bodyText || "")) hint = "（可能未成功勾选用户协议/隐私政策）";
      else if (!smsRequested) hint = "（未在登录页找到获取验证码按钮）";
      else if (!code) hint = "（未在超时时间内从验证码转发器获取到新验证码）";
      throw new Error(`自动登录未完成${hint}；页面：${snap.url || "未知"}；可见文本：${(snap.bodyText || "").slice(0, 200)}`);
    }

    const { cookies } = await cdp.send("Network.getAllCookies");
    const page = await cdp.eval("(() => ({ items: Object.entries(localStorage).map(([name, value]) => ({ name, value })), origin: location.origin }))()");
    const sessionPath = join(cliHome, "session.json");
    let oldOrigins = [];
    if (existsSync(sessionPath)) {
      try { oldOrigins = JSON.parse(readFileSync(sessionPath, "utf8")).origins || []; } catch { oldOrigins = []; }
    }
    const origins = (oldOrigins || []).filter((o) => !page || o.origin !== page.origin);
    if (page && String(page.origin || "").startsWith("http")) {
      origins.push({ localStorage: page.items || [], origin: page.origin });
    }
    mkdirSync(cliHome, { recursive: true });
    writeFileSync(sessionPath + ".tmp", JSON.stringify({ cookies, origins }), "utf8");
    renameSync(sessionPath + ".tmp", sessionPath);
    emit({ success: true, message: "美团账号登录成功，会话已保存", url: page?.origin || H5 });
  } finally {
    try { cdp && cdp.close(); } catch { /* ignore */ }
    try { chromeProc && chromeProc.kill(); } catch { /* ignore */ }
    await sleep(300);
    try { rmSync(profileDir, { recursive: true, force: true }); } catch { /* ignore */ }
  }
}

main().catch((e) => {
  if (!resultSent) emit({ success: false, message: String(e?.message || e).slice(0, 400) });
  process.exit(1);
});
