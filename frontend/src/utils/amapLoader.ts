declare global {
  interface Window {
    _AMapSecurityConfig?: {
      securityJsCode: string
    }
    // eslint-disable-next-line @typescript-eslint/no-explicit-any
    AMap?: any
  }
}

// eslint-disable-next-line @typescript-eslint/no-explicit-any
const loaderCache = new Map<string, Promise<any | null>>()

export interface RuntimeAMapConfig {
  key: string
  securityJsCode: string
}

const DEFAULT_LOAD_TIMEOUT_MS = 10_000

let runtimeAMapConfig: RuntimeAMapConfig = {
  key: '',
  securityJsCode: '',
}

/**
 * 注入运行时高德前端公开配置（通常来自 GET /api/v1/health 的 public_config），
 * 解决单容器镜像构建期未提供 VITE_AMAP_JS_KEY 时无法动态启用高德底图的问题。
 */
export function setRuntimeAMapConfig(config: Partial<RuntimeAMapConfig>): void {
  runtimeAMapConfig = {
    key: (config.key ?? '').trim(),
    securityJsCode: (config.securityJsCode ?? '').trim(),
  }
}

/**
 * 解析当前生效的高德前端 Key 与安全密钥：显式参数 > 运行时下发配置 > 构建期环境变量。
 */
export function getEffectiveAMapConfig(
  jsKey?: string,
  securityJsCode?: string,
): RuntimeAMapConfig {
  const explicitKey = jsKey !== undefined ? (jsKey ?? '').trim() : undefined
  const envKey = (import.meta.env.VITE_AMAP_JS_KEY ?? '').trim()
  const resolvedKey =
    explicitKey !== undefined ? explicitKey : runtimeAMapConfig.key || envKey

  const explicitCode =
    securityJsCode !== undefined ? (securityJsCode ?? '').trim() : undefined
  const envCode = (import.meta.env.VITE_AMAP_SECURITY_JS_CODE ?? '').trim()
  const resolvedCode =
    explicitCode !== undefined ? explicitCode : runtimeAMapConfig.securityJsCode || envCode

  return {
    key: resolvedKey,
    securityJsCode: resolvedCode,
  }
}

/**
 * Reset the cached AMap loader promises and runtime config (intended for unit tests).
 */
export function resetAMapLoaderForTest(): void {
  loaderCache.clear()
  runtimeAMapConfig = { key: '', securityJsCode: '' }
}

/**
 * Dynamically load the AMap JS API 2.0 SDK after setting `window._AMapSecurityConfig`.
 * Returns `null` safely when `jsKey` is absent, script loading fails, or loading times out.
 */
export function loadAMapSdk(
  jsKey?: string,
  securityJsCode?: string,
  timeoutMs = DEFAULT_LOAD_TIMEOUT_MS,
  // eslint-disable-next-line @typescript-eslint/no-explicit-any
): Promise<any | null> {
  if (typeof window === 'undefined' || typeof document === 'undefined') {
    return Promise.resolve(null)
  }

  const { key: trimmedKey, securityJsCode: resolvedSecurityCode } = getEffectiveAMapConfig(
    jsKey,
    securityJsCode,
  )
  if (!trimmedKey) {
    return Promise.resolve(null)
  }

  const cacheKey = `${trimmedKey}::${resolvedSecurityCode}`
  const existing = loaderCache.get(cacheKey)
  if (existing) {
    return existing
  }

  if (window.AMap) {
    const resolved = Promise.resolve(window.AMap)
    loaderCache.set(cacheKey, resolved)
    return resolved
  }

  // eslint-disable-next-line @typescript-eslint/no-explicit-any
  let failed = false
  let settled = false
  let scriptEl: HTMLScriptElement | null = null
  let timerId: ReturnType<typeof setTimeout> | null = null

  const loadPromise = new Promise<any | null>((resolve) => {
    const clearTimer = () => {
      if (timerId !== null) {
        clearTimeout(timerId)
        timerId = null
      }
    }

    const handleFailure = () => {
      if (settled) return
      settled = true
      failed = true
      clearTimer()
      loaderCache.delete(cacheKey)
      scriptEl?.remove()
      resolve(null)
    }

    const handleSuccess = () => {
      if (settled) return
      settled = true
      clearTimer()
      resolve(window.AMap)
    }

    try {
      // Must be written BEFORE appending the AMap 2.0 script tag
      window._AMapSecurityConfig = {
        securityJsCode: resolvedSecurityCode,
      }

      const script = document.createElement('script')
      scriptEl = script
      script.type = 'text/javascript'
      script.async = true
      script.src = `https://webapi.amap.com/maps?v=2.0&key=${encodeURIComponent(trimmedKey)}`

      script.onload = () => {
        if (window.AMap) {
          handleSuccess()
        } else {
          handleFailure()
        }
      }

      script.onerror = () => {
        handleFailure()
      }

      if (timeoutMs > 0) {
        timerId = setTimeout(() => {
          handleFailure()
        }, timeoutMs)
      }

      document.head.appendChild(script)
    } catch {
      handleFailure()
    }
  })

  if (!failed) {
    loaderCache.set(cacheKey, loadPromise)
  }
  return loadPromise
}
