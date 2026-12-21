<script setup lang="ts">
import { computed, ref } from 'vue'
import { Activity, BookOpen, Menu, SlidersHorizontal, X } from 'lucide-vue-next'
import type { HealthResponse } from '../types/api'

interface ModeStamp {
  key: string
  label: string
  statusText: string
  kind: 'live' | 'mock' | 'unknown'
}

const props = withDefaults(
  defineProps<{
    tripTitle: string
    health: HealthResponse | null
    isStreaming: boolean
    backendUnreachable?: boolean
    reconnectAttempt?: number
    maxReconnectAttempts?: number
  }>(),
  {
    backendUnreachable: false,
    reconnectAttempt: 0,
    maxReconnectAttempts: 3,
  },
)

const emit = defineEmits<{
  (e: 'open-history'): void
  (e: 'open-preferences'): void
  (e: 'open-traces'): void
  (e: 'new-trip'): void
}>()

const mobileMenuOpen = ref<boolean>(false)
const showCacheTooltip = ref<boolean>(false)

const SERVICE_DEFS: ReadonlyArray<{ key: string; label: string }> = [
  { key: 'llm', label: 'LLM' },
  { key: 'amap', label: '地图' },
  { key: 'weather', label: '天气' },
  { key: 'search', label: '搜索' },
]

const modeStamps = computed<ModeStamp[]>(() => {
  const modes = props.health?.modes
  if (!modes) return []
  return SERVICE_DEFS.map((item) => {
    const raw = (modes[item.key] ?? '').toLowerCase().trim()
    if (!raw) {
      return { key: item.key, label: item.label, statusText: '未知', kind: 'unknown' }
    }
    if (raw === 'mock' || raw.includes('mock')) {
      return { key: item.key, label: item.label, statusText: '模拟', kind: 'mock' }
    }
    return { key: item.key, label: item.label, statusText: '实时', kind: 'live' }
  })
})

const cacheStatsRows = computed<Array<{ service: string; rateText: string }>>(() => {
  const stats = props.health?.cache_stats
  if (!stats) return []
  return Object.entries(stats).map(([service, val]) => {
    const pct = Number.isFinite(val.hit_rate) ? `${Math.round(val.hit_rate * 100)}%` : '—'
    return {
      service,
      rateText: `${pct} (${val.hits}/${val.total})`,
    }
  })
})

function handleMobileAction(action: 'open-history' | 'open-preferences' | 'open-traces'): void {
  mobileMenuOpen.value = false
  if (action === 'open-history') emit('open-history')
  else if (action === 'open-preferences') emit('open-preferences')
  else emit('open-traces')
}
</script>

<template>
  <header class="relative z-40 shrink-0 bg-[var(--color-paper-50)]">
    <!-- ① 顶部书脊（高 48px） -->
    <div
      class="flex h-12 items-center justify-between gap-3 border-b border-[var(--color-paper-200)] px-4 lg:px-5"
    >
      <!-- 左 Logo：字标 "旅程簿" + 朱砂小印章 -->
      <button
        type="button"
        class="flex shrink-0 cursor-pointer items-center gap-2 rounded-md py-0.5 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--color-vermilion-600)]"
        title="返回封面 / 新建行程"
        @click="emit('new-trip')"
      >
        <span class="font-serif-journal text-base font-bold text-[var(--color-ink-900)]">
          旅程簿
        </span>
        <span
          class="stamp-surface font-hand-journal inline-flex h-5 w-5 -rotate-3 items-center justify-center rounded-full border border-[var(--color-vermilion-600)] text-[11px] font-medium leading-none text-[var(--color-vermilion-600)]"
          aria-hidden="true"
        >
          行
        </span>
      </button>

      <!-- 中部：当前行程标题（仅展示） -->
      <h1
        class="font-serif-journal min-w-0 flex-1 truncate text-center text-sm font-semibold text-[var(--color-ink-700)]"
      >
        {{ props.tripTitle || '未名手账' }}
      </h1>

      <!-- 右侧：三个入口按钮 + 四个小印章式服务模式徽标 -->
      <div class="flex shrink-0 items-center gap-1 md:gap-2">
        <nav class="hidden items-center gap-1 md:flex" aria-label="工作台工具栏">
          <button
            type="button"
            aria-label="历史行程"
            class="journal-transition inline-flex h-8 cursor-pointer items-center gap-1.5 rounded-md px-2.5 text-xs font-medium text-[var(--color-ink-700)] hover:bg-[var(--color-paper-100)] hover:text-[var(--color-ink-900)] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--color-vermilion-600)]"
            @click="emit('open-history')"
          >
            <BookOpen class="h-4 w-4 text-[var(--color-ink-500)]" :stroke-width="1.5" aria-hidden="true" />
            <span>历史</span>
          </button>

          <button
            type="button"
            aria-label="偏好设置"
            class="journal-transition inline-flex h-8 cursor-pointer items-center gap-1.5 rounded-md px-2.5 text-xs font-medium text-[var(--color-ink-700)] hover:bg-[var(--color-paper-100)] hover:text-[var(--color-ink-900)] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--color-vermilion-600)]"
            @click="emit('open-preferences')"
          >
            <SlidersHorizontal
              class="h-4 w-4 text-[var(--color-ink-500)]"
              :stroke-width="1.5"
              aria-hidden="true"
            />
            <span>偏好</span>
          </button>

          <button
            type="button"
            aria-label="运行观测"
            class="journal-transition inline-flex h-8 cursor-pointer items-center gap-1.5 rounded-md px-2.5 text-xs font-medium text-[var(--color-ink-700)] hover:bg-[var(--color-paper-100)] hover:text-[var(--color-ink-900)] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--color-vermilion-600)]"
            @click="emit('open-traces')"
          >
            <Activity class="h-4 w-4 text-[var(--color-ink-500)]" :stroke-width="1.5" aria-hidden="true" />
            <span>追踪</span>
          </button>
        </nav>

        <!-- 服务模式静谧状态点（hover/focus 显示缓存命中率 tooltip） -->
        <div
          v-if="modeStamps.length > 0"
          class="relative hidden items-center gap-1.5 border-l border-[var(--color-paper-200)] pl-3 lg:flex"
          aria-label="数据源运行模式"
          tabindex="0"
          @mouseenter="showCacheTooltip = true"
          @mouseleave="showCacheTooltip = false"
          @focus="showCacheTooltip = true"
          @blur="showCacheTooltip = false"
        >
          <span
            v-for="stamp in modeStamps"
            :key="stamp.key"
            class="inline-flex items-center gap-1 rounded-md px-1.5 py-1 text-[11px] leading-none text-[var(--color-ink-500)]"
          >
            <span
              class="h-1.5 w-1.5 shrink-0 rounded-full"
              :class="
                stamp.kind === 'live'
                  ? 'bg-[var(--color-moss-600)]'
                  : stamp.kind === 'mock'
                    ? 'bg-[var(--color-ochre-500)]'
                    : 'bg-[var(--color-paper-300)]'
              "
              aria-hidden="true"
            />
            <span>{{ stamp.label }}</span>
            <span class="sr-only md:not-sr-only text-[var(--color-ink-400)]">{{ stamp.statusText }}</span>
          </span>

          <!-- Cache stats tooltip -->
          <div
            v-if="showCacheTooltip && cacheStatsRows.length > 0"
            role="tooltip"
            class="paper-shadow absolute top-full right-0 z-50 mt-2 w-52 rounded-lg border border-[var(--color-paper-200)] bg-[var(--color-paper-50)] p-3 text-xs text-[var(--color-ink-700)]"
          >
            <p class="mb-1.5 font-medium text-[var(--color-ink-900)]">缓存命中率</p>
            <ul class="space-y-1">
              <li
                v-for="row in cacheStatsRows"
                :key="row.service"
                class="font-mono-id flex items-center justify-between text-xs"
              >
                <span class="text-[var(--color-ink-500)]">{{ row.service }}</span>
                <span>{{ row.rateText }}</span>
              </li>
            </ul>
          </div>
        </div>

        <!-- 手机端菜单按钮 -->
        <button
          type="button"
          aria-label="打开导航菜单"
          class="inline-flex h-8 w-8 cursor-pointer items-center justify-center rounded-md text-[var(--color-ink-700)] hover:bg-[var(--color-paper-100)] md:hidden focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--color-vermilion-600)]"
          @click="mobileMenuOpen = !mobileMenuOpen"
        >
          <X v-if="mobileMenuOpen" class="h-4 w-4" :stroke-width="1.5" aria-hidden="true" />
          <Menu v-else class="h-4 w-4" :stroke-width="1.5" aria-hidden="true" />
        </button>
      </div>
    </div>

    <!-- 手机端折叠菜单 -->
    <div
      v-if="mobileMenuOpen"
      class="paper-shadow absolute inset-x-0 top-12 z-50 border-b border-[var(--color-paper-200)] bg-[var(--color-paper-50)] p-3 md:hidden"
    >
      <div class="flex items-center justify-around gap-2">
        <button
          type="button"
          class="inline-flex items-center gap-1.5 rounded-md px-3 py-2 text-xs font-medium text-[var(--color-ink-900)] hover:bg-[var(--color-paper-100)]"
          @click="handleMobileAction('open-history')"
        >
          <BookOpen class="h-4 w-4 text-[var(--color-ink-500)]" :stroke-width="1.5" aria-hidden="true" />
          <span>历史</span>
        </button>
        <button
          type="button"
          class="inline-flex items-center gap-1.5 rounded-md px-3 py-2 text-xs font-medium text-[var(--color-ink-900)] hover:bg-[var(--color-paper-100)]"
          @click="handleMobileAction('open-preferences')"
        >
          <SlidersHorizontal class="h-4 w-4 text-[var(--color-ink-500)]" :stroke-width="1.5" aria-hidden="true" />
          <span>偏好</span>
        </button>
        <button
          type="button"
          class="inline-flex items-center gap-1.5 rounded-md px-3 py-2 text-xs font-medium text-[var(--color-ink-900)] hover:bg-[var(--color-paper-100)]"
          @click="handleMobileAction('open-traces')"
        >
          <Activity class="h-4 w-4 text-[var(--color-ink-500)]" :stroke-width="1.5" aria-hidden="true" />
          <span>追踪</span>
        </button>
      </div>
    </div>

    <!-- 流式执行 2px 墨线不定长游走条 -->
    <div
      v-if="props.isStreaming"
      class="relative h-0.5 w-full overflow-hidden bg-[var(--color-paper-200)]"
      aria-hidden="true"
    >
      <div class="journal-animate-ink-bar h-full w-1/2 bg-[var(--color-ink-900)]" />
    </div>

    <!-- 后端不可达提示条（28px 赭黄） -->
    <div
      v-if="props.backendUnreachable"
      role="status"
      class="flex h-7 items-center justify-center border-b border-[var(--color-paper-200)] bg-[#F7ECD6] px-4 text-xs font-medium text-[var(--color-ink-900)]"
    >
      后端未连接，正在重试
    </div>

    <!-- 断线重连提示 -->
    <div
      v-else-if="props.reconnectAttempt > 0"
      role="status"
      class="flex h-7 items-center justify-center border-b border-[var(--color-paper-200)] bg-[var(--color-paper-100)] px-4 text-xs text-[var(--color-ink-700)]"
    >
      连接中断，正在补全（第 {{ props.reconnectAttempt }}/{{ props.maxReconnectAttempts }} 次）
    </div>
  </header>
</template>
