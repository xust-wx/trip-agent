<script setup lang="ts">
import { computed } from 'vue'
import {
  Activity,
  History,
  Loader2,
  Plus,
  SlidersHorizontal,
} from 'lucide-vue-next'
import type { HealthResponse } from '../types/api'

interface ModeCapsule {
  key: string
  label: string
  mode: string
  isMock: boolean
}

const props = defineProps<{
  tripTitle: string
  destination: string | null
  health: HealthResponse | null
  mobilePane: 'copilot' | 'workspace'
  isStreaming: boolean
}>()

const emit = defineEmits<{
  (e: 'open-history'): void
  (e: 'open-preferences'): void
  (e: 'open-traces'): void
  (e: 'new-trip'): void
  (e: 'update:mobilePane', pane: 'copilot' | 'workspace'): void
}>()

const SERVICE_CAPSULE_LABELS: ReadonlyArray<{ key: string; label: string }> = [
  { key: 'llm', label: 'LLM' },
  { key: 'amap', label: '高德' },
  { key: 'weather', label: '天气' },
  { key: 'search', label: '搜索' },
]

const modeCapsules = computed<ModeCapsule[]>(() => {
  const modes = props.health?.modes
  if (!modes) {
    return []
  }
  return SERVICE_CAPSULE_LABELS.map((item) => {
    const raw = (modes[item.key] ?? 'unknown').toLowerCase()
    const isMock = raw === 'mock' || raw.includes('mock')
    return {
      key: item.key,
      label: item.label,
      mode: isMock ? 'Mock' : raw === 'live' ? '实时' : raw,
      isMock,
    }
  })
})

const hasMockMode = computed<boolean>(() => {
  const modes = props.health?.modes
  if (!modes) {
    return false
  }
  return Object.values(modes).some((val) => {
    if (!val) return false
    const normalized = val.toLowerCase()
    return normalized === 'mock' || normalized.includes('mock')
  })
})

const modeSummaryTooltip = computed<string>(() =>
  modeCapsules.value.map((cap) => `${cap.label}: ${cap.mode}`).join(' · '),
)
</script>

<template>
  <header
    class="flex flex-wrap items-center justify-between gap-3 border-b border-[var(--border-hairline)] bg-[var(--bg-surface)] px-4 py-2 text-[var(--ink-primary)] lg:h-14 lg:flex-nowrap lg:px-6 lg:py-0"
  >
    <!-- 品牌与当前行程上下文 -->
    <div class="flex min-w-0 flex-1 items-center gap-3">
      <div class="flex shrink-0 items-center gap-2">
        <!-- 平涂单色制图路线徽标 -->
        <svg
          class="h-6 w-6 shrink-0 text-[var(--accent)]"
          viewBox="0 0 24 24"
          fill="none"
          aria-hidden="true"
        >
          <rect
            x="2.25"
            y="2.25"
            width="19.5"
            height="19.5"
            rx="5.5"
            stroke="currentColor"
            stroke-width="1.5"
          />
          <path
            d="M7 16.5L10.5 11L14 13.5L17 7.5"
            stroke="currentColor"
            stroke-width="1.5"
            stroke-linecap="round"
            stroke-linejoin="round"
          />
          <circle cx="7" cy="16.5" r="1.5" fill="currentColor" />
          <circle cx="17" cy="7.5" r="1.5" fill="currentColor" />
        </svg>
        <span class="hidden whitespace-nowrap text-base font-semibold leading-none text-[var(--ink-primary)] sm:inline">
          TripAgent
        </span>
      </div>

      <span class="h-4 w-px shrink-0 bg-[var(--border-strong)]" aria-hidden="true" />

      <div class="flex min-w-0 flex-1 items-center gap-2">
        <h1 class="min-w-0 truncate text-sm font-medium text-[var(--ink-primary)]">
          {{ tripTitle || '新行程规划' }}
        </h1>
        <span
          v-if="destination"
          class="inline-flex shrink-0 items-center whitespace-nowrap rounded-[6px] bg-[var(--bg-raised)] px-2 py-0.5 text-xs font-medium text-[var(--ink-secondary)]"
        >
          {{ destination }}
        </span>
        <span
          v-if="isStreaming"
          class="inline-flex shrink-0 items-center gap-1.5 whitespace-nowrap text-xs font-medium text-[var(--accent)]"
        >
          <Loader2 class="h-3.5 w-3.5 animate-spin" :stroke-width="1.5" aria-hidden="true" />
          <span>规划执行中</span>
        </span>
      </div>
    </div>

    <!-- 运行状态、移动端切换与操作组 -->
    <div class="flex shrink-0 items-center gap-3 whitespace-nowrap">
      <!-- 克制的数据源运行模式状态栏 -->
      <div
        v-if="modeCapsules.length > 0"
        class="hidden shrink-0 items-center gap-3 md:flex"
        aria-label="数据源运行模式"
      >
        <span
          :title="modeSummaryTooltip"
          class="inline-flex shrink-0 items-center gap-2 text-xs font-medium"
          :class="hasMockMode ? 'text-[var(--semantic-warn)]' : 'text-[var(--ink-secondary)]'"
        >
          <span
            class="h-1.5 w-1.5 rounded-full"
            :class="hasMockMode ? 'bg-[var(--semantic-warn)]' : 'bg-[var(--accent)]'"
            aria-hidden="true"
          />
          <span>{{ hasMockMode ? '离线 Mock 模式' : '实时在线模式' }}</span>
        </span>

        <div
          class="hidden items-center gap-2 border-l border-[var(--border-hairline)] pl-3 font-mono-num text-xs text-[var(--ink-muted)] xl:inline-flex"
        >
          <span
            v-for="cap in modeCapsules"
            :key="cap.key"
            class="inline-flex items-center gap-1"
            :class="cap.isMock ? 'text-[var(--semantic-warn)]' : 'text-[var(--ink-muted)]'"
          >
            <span>{{ cap.label }}</span>
            <span>{{ cap.mode }}</span>
          </span>
        </div>
      </div>

      <!-- 移动端双栏切换 -->
      <div
        class="inline-flex shrink-0 rounded-[8px] border border-[var(--border-hairline)] bg-[var(--bg-raised)] p-0.5 lg:hidden"
        role="group"
        aria-label="视图切换"
      >
        <button
          type="button"
          class="ui-transition cursor-pointer rounded-[6px] px-3 py-1 text-xs font-medium focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--accent)]"
          :class="
            mobilePane === 'copilot'
              ? 'bg-[var(--bg-surface)] text-[var(--ink-primary)] shadow-[var(--shadow-subtle)]'
              : 'text-[var(--ink-secondary)] hover:text-[var(--ink-primary)]'
          "
          @click="emit('update:mobilePane', 'copilot')"
        >
          对话协同
        </button>
        <button
          type="button"
          class="ui-transition cursor-pointer rounded-[6px] px-3 py-1 text-xs font-medium focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--accent)]"
          :class="
            mobilePane === 'workspace'
              ? 'bg-[var(--bg-surface)] text-[var(--ink-primary)] shadow-[var(--shadow-subtle)]'
              : 'text-[var(--ink-secondary)] hover:text-[var(--ink-primary)]'
          "
          @click="emit('update:mobilePane', 'workspace')"
        >
          行程画布
        </button>
      </div>

      <!-- 静谧工具操作组 -->
      <div class="flex shrink-0 items-center gap-1">
        <button
          type="button"
          aria-label="历史行程"
          class="ui-transition ui-press inline-flex h-9 shrink-0 cursor-pointer items-center gap-2 whitespace-nowrap rounded-[8px] px-3 text-[13px] font-medium text-[var(--ink-secondary)] hover:bg-[var(--bg-raised)] hover:text-[var(--ink-primary)] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--accent)]"
          @click="emit('open-history')"
        >
          <History class="h-4 w-4 text-[var(--ink-muted)]" :stroke-width="1.5" aria-hidden="true" />
          <span class="hidden sm:inline">历史行程</span>
        </button>

        <button
          type="button"
          aria-label="偏好设置"
          class="ui-transition ui-press inline-flex h-9 shrink-0 cursor-pointer items-center gap-2 whitespace-nowrap rounded-[8px] px-3 text-[13px] font-medium text-[var(--ink-secondary)] hover:bg-[var(--bg-raised)] hover:text-[var(--ink-primary)] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--accent)]"
          @click="emit('open-preferences')"
        >
          <SlidersHorizontal
            class="h-4 w-4 text-[var(--ink-muted)]"
            :stroke-width="1.5"
            aria-hidden="true"
          />
          <span class="hidden sm:inline">偏好设置</span>
        </button>

        <button
          type="button"
          aria-label="运行观测"
          class="ui-transition ui-press inline-flex h-9 shrink-0 cursor-pointer items-center gap-2 whitespace-nowrap rounded-[8px] px-3 text-[13px] font-medium text-[var(--ink-secondary)] hover:bg-[var(--bg-raised)] hover:text-[var(--ink-primary)] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--accent)]"
          @click="emit('open-traces')"
        >
          <Activity class="h-4 w-4 text-[var(--ink-muted)]" :stroke-width="1.5" aria-hidden="true" />
          <span class="hidden sm:inline">运行观测</span>
        </button>

        <button
          type="button"
          class="ui-transition ui-press ml-1 inline-flex h-9 shrink-0 cursor-pointer items-center gap-2 whitespace-nowrap rounded-[8px] bg-[var(--accent)] px-4 text-[13px] font-medium text-white hover:bg-[var(--accent-hover)] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--accent)] focus-visible:ring-offset-2"
          @click="emit('new-trip')"
        >
          <Plus class="h-4 w-4" :stroke-width="1.5" aria-hidden="true" />
          <span>新建行程</span>
        </button>
      </div>
    </div>
  </header>
</template>
