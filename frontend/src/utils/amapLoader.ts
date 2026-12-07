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

/**
 * Reset the cached AMap loader promises (intended for unit tests).
 */
export function resetAMapLoaderForTest(): void {
  loaderCache.clear()
}

/**
 * Dynamically load the AMap JS API 2.0 SDK after setting `window._AMapSecurityConfig`.
 * Returns `null` safely when `jsKey` is absent or when script loading fails.
 */
export function loadAMapSdk(
  jsKey?: string,
  securityJsCode?: string,
  // eslint-disable-next-line @typescript-eslint/no-explicit-any
): Promise<any | null> {
  if (typeof window === 'undefined' || typeof document === 'undefined') {
    return Promise.resolve(null)
  }

  const rawKey = jsKey === undefined ? import.meta.env.VITE_AMAP_JS_KEY : jsKey
  const trimmedKey = (rawKey ?? '').trim()
  if (!trimmedKey) {
    return Promise.resolve(null)
  }

  const rawSecurityCode =
    securityJsCode === undefined
      ? import.meta.env.VITE_AMAP_SECURITY_JS_CODE
      : securityJsCode
  const resolvedSecurityCode = rawSecurityCode ?? ''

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
  let scriptEl: HTMLScriptElement | null = null

  const loadPromise = new Promise<any | null>((resolve) => {
    const handleFailure = () => {
      failed = true
      loaderCache.delete(cacheKey)
      scriptEl?.remove()
      resolve(null)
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
          resolve(window.AMap)
        } else {
          handleFailure()
        }
      }

      script.onerror = () => {
        handleFailure()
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
