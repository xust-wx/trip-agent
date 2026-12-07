<script setup lang="ts">
import { computed } from 'vue'
import {
  Activity,
  AlertTriangle,
  CheckCircle2,
  Compass,
  History,
  Loader2,
  MapPin,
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
    class="flex flex-wrap items-center justify-between gap-2 border-b border-[#E2E8F0] bg-white px-4 py-2 text-[#0F172A] lg:h-[52px] lg:flex-nowrap lg:py-0"
  >
    <div class="flex min-w-0 flex-1 items-center gap-2.5">
      <div class="flex shrink-0 items-center gap-2">
        <span
          class="flex h-8 w-8 shrink-0 items-center justify-center rounded-lg bg-[#0F766E] text-white"
        >
          <Compass class="h-4 w-4" aria-hidden="true" />
        </span>
        <span class="hidden whitespace-nowrap text-sm font-semibold tracking-tight text-[#0F172A] sm:inline">
          TripAgent
        </span>
      </div>

      <span class="h-4 w-px shrink-0 bg-[#E2E8F0]" aria-hidden="true" />

      <div class="flex min-w-0 flex-1 items-center gap-2">
        <h1 class="min-w-0 truncate text-sm font-semibold text-[#0F172A]">
          {{ tripTitle || '新行程规划' }}
        </h1>
        <span
          v-if="destination"
          class="inline-flex shrink-0 items-center gap-1 whitespace-nowrap rounded-full border border-[#CCFBF1] bg-[#F0FDFA] px-2 py-0.5 text-xs font-medium text-[#115E59]"
        >
          <MapPin class="h-3 w-3" aria-hidden="true" />
          <span>{{ destination }}</span>
        </span>
        <span
          v-if="isStreaming"
          class="inline-flex shrink-0 items-center gap-1 whitespace-nowrap rounded-full bg-[#F1F5F9] px-2 py-0.5 text-xs font-medium text-[#0F766E]"
        >
          <Loader2 class="h-3 w-3 animate-spin" aria-hidden="true" />
          <span>规划执行中</span>
        </span>
      </div>
    </div>

    <div class="flex shrink-0 items-center gap-1.5 whitespace-nowrap">
      <!-- 数据源运行模式胶囊 -->
      <div
        v-if="modeCapsules.length > 0"
        class="hidden shrink-0 items-center gap-1 md:flex"
        aria-label="数据源运行模式"
      >
        <span
          v-if="hasMockMode"
          :title="modeSummaryTooltip"
          class="inline-flex shrink-0 items-center gap-1 rounded-full border border-[#FDE68A] bg-[#FEF3C7] px-2 py-0.5 text-[11px] font-semibold text-[#92400E]"
        >
          <AlertTriangle class="h-3 w-3 text-[#B45309]" aria-hidden="true" />
          <span>离线 Mock 模式</span>
        </span>
        <span
          v-else
          :title="modeSummaryTooltip"
          class="inline-flex shrink-0 items-center gap-1 rounded-full border border-[#A7F3D0] bg-[#ECFDF5] px-2 py-0.5 text-[11px] font-semibold text-[#065F46]"
        >
          <CheckCircle2 class="h-3 w-3 text-[#0F766E]" aria-hidden="true" />
          <span>实时在线模式</span>
        </span>

        <span
          v-for="cap in modeCapsules"
          :key="cap.key"
          class="hidden shrink-0 items-center gap-1 rounded-full border px-1.5 py-0.5 text-[11px] font-medium xl:inline-flex"
          :class="
            cap.isMock
              ? 'border-[#FDE68A] bg-[#FFFBEB] text-[#92400E]'
              : 'border-[#E2E8F0] bg-[#F8FAFC] text-[#475569]'
          "
        >
          <span>{{ cap.label }}</span>
          <span class="font-semibold">{{ cap.mode }}</span>
        </span>
      </div>

      <!-- 移动端双栏切换 -->
      <div
        class="inline-flex shrink-0 rounded-lg border border-[#E2E8F0] bg-[#F1F5F9] p-0.5 lg:hidden"
        role="group"
        aria-label="视图切换"
      >
        <button
          type="button"
          class="cursor-pointer rounded-md px-2.5 py-1 text-xs font-medium transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#0F766E]"
          :class="
            mobilePane === 'copilot'
              ? 'bg-white text-[#0F172A] shadow-xs'
              : 'text-[#475569] hover:text-[#0F172A]'
          "
          @click="emit('update:mobilePane', 'copilot')"
        >
          对话协同
        </button>
        <button
          type="button"
          class="cursor-pointer rounded-md px-2.5 py-1 text-xs font-medium transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#0F766E]"
          :class="
            mobilePane === 'workspace'
              ? 'bg-white text-[#0F172A] shadow-xs'
              : 'text-[#475569] hover:text-[#0F172A]'
          "
          @click="emit('update:mobilePane', 'workspace')"
        >
          行程画布
        </button>
      </div>

      <!-- 操作按钮组 -->
      <div class="flex shrink-0 items-center gap-1.5">
        <button
          type="button"
          aria-label="历史行程"
          class="inline-flex shrink-0 cursor-pointer items-center gap-1.5 whitespace-nowrap rounded-lg border border-[#E2E8F0] bg-white px-2.5 py-1.5 text-xs font-medium text-[#0F172A] transition-colors hover:bg-[#F8FAFC] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#0F766E]"
          @click="emit('open-history')"
        >
          <History class="h-3.5 w-3.5 text-[#475569]" aria-hidden="true" />
          <span class="hidden sm:inline">历史行程</span>
        </button>

        <button
          type="button"
          aria-label="偏好设置"
          class="inline-flex shrink-0 cursor-pointer items-center gap-1.5 whitespace-nowrap rounded-lg border border-[#E2E8F0] bg-white px-2.5 py-1.5 text-xs font-medium text-[#0F172A] transition-colors hover:bg-[#F8FAFC] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#0F766E]"
          @click="emit('open-preferences')"
        >
          <SlidersHorizontal class="h-3.5 w-3.5 text-[#475569]" aria-hidden="true" />
          <span class="hidden sm:inline">偏好设置</span>
        </button>

        <button
          type="button"
          aria-label="运行观测"
          class="inline-flex shrink-0 cursor-pointer items-center gap-1.5 whitespace-nowrap rounded-lg border border-[#E2E8F0] bg-white px-2.5 py-1.5 text-xs font-medium text-[#0F172A] transition-colors hover:bg-[#F8FAFC] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#0F766E]"
          @click="emit('open-traces')"
        >
          <Activity class="h-3.5 w-3.5 text-[#475569]" aria-hidden="true" />
          <span class="hidden sm:inline">运行观测</span>
        </button>

        <button
          type="button"
          class="inline-flex shrink-0 cursor-pointer items-center gap-1.5 whitespace-nowrap rounded-lg bg-[#0F766E] px-2.5 py-1.5 text-xs font-medium text-white transition-colors hover:bg-[#115E59] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#0F766E] focus-visible:ring-offset-1"
          @click="emit('new-trip')"
        >
          <Plus class="h-3.5 w-3.5" aria-hidden="true" />
          <span>新建行程</span>
        </button>
      </div>
    </div>
  </header>
</template>
