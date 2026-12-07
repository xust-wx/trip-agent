export const USER_ID_STORAGE_KEY = 'trip_agent_user_id'

const UUID_V4_PATTERN =
  /^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/i

let memoryFallbackUserId: string | null = null

/**
 * 生成标准 RFC 4122 UUID v4 字符串。
 */
function generateUuidV4(): string {
  if (typeof crypto !== 'undefined' && typeof crypto.randomUUID === 'function') {
    return crypto.randomUUID()
  }

  const bytes = new Uint8Array(16)
  if (typeof crypto !== 'undefined' && typeof crypto.getRandomValues === 'function') {
    crypto.getRandomValues(bytes)
  } else {
    for (let i = 0; i < 16; i += 1) {
      bytes[i] = Math.floor(Math.random() * 256)
    }
  }

  // RFC 4122 v4: 设置 version (4) 与 variant (10xx) 位
  bytes[6] = (bytes[6] & 0x0f) | 0x40
  bytes[8] = (bytes[8] & 0x3f) | 0x80

  const hex = Array.from(bytes, (b) => b.toString(16).padStart(2, '0')).join('')
  return `${hex.slice(0, 8)}-${hex.slice(8, 12)}-${hex.slice(12, 16)}-${hex.slice(16, 20)}-${hex.slice(20, 32)}`
}

/**
 * 读取或生成并持久化匿名用户 UUID v4（用于请求头 X-User-Id）。
 */
export function getOrCreateUserId(): string {
  try {
    const existing = localStorage.getItem(USER_ID_STORAGE_KEY)
    if (existing && UUID_V4_PATTERN.test(existing.trim())) {
      const normalized = existing.trim()
      memoryFallbackUserId = normalized
      return normalized
    }
    const created = memoryFallbackUserId ?? generateUuidV4()
    memoryFallbackUserId = created
    localStorage.setItem(USER_ID_STORAGE_KEY, created)
    return created
  } catch {
    if (!memoryFallbackUserId) {
      memoryFallbackUserId = generateUuidV4()
    }
    return memoryFallbackUserId
  }
}
