<script setup lang="ts">
import { computed, onBeforeUnmount, ref } from 'vue'
import { ChevronDown, ChevronUp } from 'lucide-vue-next'

const props = withDefaults(
  defineProps<{
    heightRatio?: number
    minRatio?: number
    maxRatio?: number
    title?: string
  }>(),
  {
    heightRatio: 0.54,
    minRatio: 0.16,
    maxRatio: 0.9,
    title: '手账页',
  },
)

const emit = defineEmits<{
  (e: 'update:heightRatio', ratio: number): void
}>()

const isDragging = ref<boolean>(false)
const dragStartY = ref<number>(0)
const dragStartRatio = ref<number>(0.54)

function clampRatio(val: number): number {
  const safeMin = Math.max(0.1, Math.min(0.6, props.minRatio))
  const safeMax = Math.max(safeMin + 0.1, Math.min(0.95, props.maxRatio))
  const clamped = Math.min(safeMax, Math.max(safeMin, val))
  return Number(clamped.toFixed(3))
}

const clampedRatio = computed<number>(() => clampRatio(props.heightRatio))

const sheetStyle = computed<{ height: string; maxHeight: string }>(() => ({
  height: `${(clampedRatio.value * 100).toFixed(1)}vh`,
  maxHeight: 'calc(100vh - 48px)',
}))

const isNearTop = computed<boolean>(() => clampedRatio.value >= 0.72)

const toggleAriaLabel = computed<string>(() => (isNearTop.value ? '收起面板' : '展开面板'))

function handleWindowPointerMove(ev: PointerEvent): void {
  if (!isDragging.value) return
  const vh = typeof window !== 'undefined' ? Math.max(320, window.innerHeight || 720) : 720
  const deltaRatio = (dragStartY.value - ev.clientY) / vh
  emit('update:heightRatio', clampRatio(dragStartRatio.value + deltaRatio))
}

function stopDragging(): void {
  if (!isDragging.value) return
  isDragging.value = false
  if (typeof window !== 'undefined') {
    window.removeEventListener('pointermove', handleWindowPointerMove)
    window.removeEventListener('pointerup', stopDragging)
    window.removeEventListener('pointercancel', stopDragging)
  }
}

function handlePointerDown(ev: PointerEvent): void {
  const target = ev.target as HTMLElement | null
  if (target?.closest('button')) return
  dragStartY.value = ev.clientY
  dragStartRatio.value = clampedRatio.value
  isDragging.value = true
  try {
    ;(ev.currentTarget as HTMLElement | null)?.setPointerCapture?.(ev.pointerId)
  } catch {
    // 兼容不支持指针捕获的环境（如 jsdom）
  }
  if (typeof window !== 'undefined') {
    window.addEventListener('pointermove', handleWindowPointerMove)
    window.addEventListener('pointerup', stopDragging)
    window.addEventListener('pointercancel', stopDragging)
  }
}

function cyclePreset(): void {
  const r = clampedRatio.value
  if (r < 0.36) {
    emit('update:heightRatio', clampRatio(0.54))
  } else if (r < 0.72) {
    emit('update:heightRatio', clampRatio(0.86))
  } else {
    emit('update:heightRatio', clampRatio(0.22))
  }
}

function handleSliderKeydown(ev: KeyboardEvent): void {
  if (ev.key === 'ArrowUp') {
    ev.preventDefault()
    emit('update:heightRatio', clampRatio(clampedRatio.value + 0.08))
  } else if (ev.key === 'ArrowDown') {
    ev.preventDefault()
    emit('update:heightRatio', clampRatio(clampedRatio.value - 0.08))
  } else if (ev.key === 'Home') {
    ev.preventDefault()
    emit('update:heightRatio', clampRatio(props.minRatio))
  } else if (ev.key === 'End') {
    ev.preventDefault()
    emit('update:heightRatio', clampRatio(props.maxRatio))
  }
}

onBeforeUnmount(() => {
  stopDragging()
})
</script>

<template>
  <section
    class="paper-shadow fixed inset-x-0 bottom-0 z-30 flex flex-col rounded-t-2xl border-t border-[var(--color-paper-200)] bg-[var(--color-paper-50)] lg:hidden"
    :class="isDragging ? 'select-none' : ''"
    :style="sheetStyle"
    :aria-label="props.title"
  >
    <!-- 顶部自由拖拽把手（无百分比/比例数字） -->
    <div
      data-testid="bottom-sheet-drag-handle"
      class="shrink-0 touch-none select-none cursor-grab border-b border-[var(--color-paper-200)] pt-2 active:cursor-grabbing"
      @pointerdown="handlePointerDown"
    >
      <div class="flex justify-center pb-1.5">
        <div
          role="slider"
          tabindex="0"
          aria-label="拖动调节地图与对话高度"
          :aria-valuemin="Math.round(props.minRatio * 100)"
          :aria-valuemax="Math.round(props.maxRatio * 100)"
          :aria-valuenow="Math.round(clampedRatio * 100)"
          class="h-1 w-9 rounded-full bg-[var(--color-paper-300)] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--color-vermilion-600)]"
          @keydown="handleSliderKeydown"
        />
      </div>

      <div class="flex items-center justify-between gap-3 px-4 pb-2.5">
        <span class="font-serif-journal min-w-0 truncate text-[13px] font-semibold text-[var(--color-ink-900)]">
          {{ props.title }}
        </span>

        <button
          type="button"
          data-testid="bottom-sheet-toggle-btn"
          :aria-label="toggleAriaLabel"
          class="journal-transition inline-flex h-7 w-7 shrink-0 cursor-pointer items-center justify-center rounded-md border border-[var(--color-paper-200)] bg-[var(--color-paper-100)]/70 text-[var(--color-ink-700)] hover:bg-[var(--color-paper-100)] hover:text-[var(--color-ink-900)] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--color-vermilion-600)]"
          @click="cyclePreset"
        >
          <ChevronDown v-if="isNearTop" class="h-4 w-4" :stroke-width="1.5" aria-hidden="true" />
          <ChevronUp v-else class="h-4 w-4" :stroke-width="1.5" aria-hidden="true" />
        </button>
      </div>
    </div>

    <div class="flex min-h-0 flex-1 flex-col overflow-y-auto">
      <slot />
    </div>
  </section>
</template>
