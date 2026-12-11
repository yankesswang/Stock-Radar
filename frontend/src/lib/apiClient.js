import axios from 'axios'

const apiClient = axios.create({
  timeout: 30_000,
  headers: { Accept: 'application/json' },
})

apiClient.interceptors.request.use((config) => {
  try {
    const token = window.localStorage.getItem(TOKEN_KEY)
    if (token) config.headers.set('X-API-Key', token)
  } catch {
    // Storage may be unavailable in private mode; loopback writes still work.
  }
  return config
})

const TOKEN_KEY = 'stock-radar-admin-token'

let tokenPrompt = null      // in-flight prompt shared by concurrent 403s
let declinedAt = 0          // user hit cancel: mute the rest of that burst

function readToken() {
  try { return window.localStorage.getItem(TOKEN_KEY) } catch { return null }
}

// `rejected` = the token the failed request carried (null if none).
async function obtainToken(rejected) {
  const stored = readToken()
  // Another request already stored a fresh token after this one was sent.
  if (stored && stored !== rejected) return stored
  if (Date.now() - declinedAt < 5_000) return null
  if (!tokenPrompt) {
    tokenPrompt = Promise.resolve().then(() => {
      const msg = rejected
        ? 'StockRadar 管理 token 不正確，請重新輸入'
        : '需要 StockRadar 管理 token 才能寫入（只需輸入一次，會記在這個瀏覽器）'
      let token = null
      try { token = window.prompt(msg)?.trim() || null } catch { token = null }
      if (token) {
        try { window.localStorage.setItem(TOKEN_KEY, token) } catch { /* private mode */ }
      } else {
        declinedAt = Date.now()
      }
      return token
    }).finally(() => { setTimeout(() => { tokenPrompt = null }, 0) })
  }
  return tokenPrompt
}

apiClient.interceptors.response.use(
  (response) => response,
  async (error) => {
    const data = error.response?.data
    // Backend errors are shaped {error: {code, message}}; many pages still read
    // `.detail`, so mirror the message there instead of touching every caller.
    if (data && typeof data === 'object' && data.error?.message && data.detail == null) {
      data.detail = data.error.message
    }

    // Writes from outside localhost (Cloudflare tunnel) need the admin token.
    // Ask once, remember it in this browser, and replay the request. Pages fire
    // several background writes at once, so concurrent 403s share one prompt.
    const config = error.config
    if (
      error.response?.status === 403
      && data?.error?.code === 'mutation_forbidden'
      && config
      && !config._tokenRetried
      // Background writes (auto-scrape etc.) must never pop a prompt on page
      // load; they still send a stored token, they just don't ask for one.
      && !config.noTokenPrompt
    ) {
      const sent = config.headers?.get?.('X-API-Key') || null
      const token = await obtainToken(sent)
      if (token) {
        config._tokenRetried = true
        config.headers.set('X-API-Key', token)
        return apiClient.request(config)
      }
    }

    const detail = data?.error?.message
      || data?.detail
      || error.message
      || 'Request failed'
    error.userMessage = String(detail)
    return Promise.reject(error)
  },
)

export default apiClient
