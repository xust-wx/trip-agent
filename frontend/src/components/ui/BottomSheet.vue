<script setup lang="ts">
import { computed, ref } from 'vue'
import { ChevronDown, ChevronUp } from 'lucide-vue-next'

export type SheetSnap = 'peek' | 'half' | 'full'

const props = withDefaults(
  defineProps<{
    snap?: SheetSnap
    title?: string
  }>(),
  {
    snap: 'half',
    title: '手账页',
  },
)

const emit = defineEmits<{
  (e: 'update:snap', snap: SheetSnap): void
}>()

const dragStartY = ref<number | null>(null)

const HEIGHT_CLASS: Record<SheetSnap, string> = {
  peek: 'h-[20vh]',
  half: 'h-[55vh]',
  full: 'h-[92vh]',
}

const nextLabel = computed<string>(() => {
  if (props.snap === 'peek') return '展开手账页'
  if (props.snap === 'half') return '全屏展开'
  return '收起至半屏'
})

function stepUp(): void {
  if (props.snap === 'peek') emit('update:snap', 'half')
  else if (props.snap === 'half') emit('update:snap', 'full')
}

function stepDown(): void {
  if (props.snap === 'full') emit('update:snap', 'half')
  else if (props.snap === 'half') emit('update:snap', 'peek')
}

function cycleSnap(): void {
  if (props.snap === 'peek') emit('update:snap', 'half')
  else if (props.snap === 'half') emit('update:snap', 'full')
  else emit('update:snap', 'peek')
}

function handlePointerDown(ev: PointerEvent): void {
  dragStartY.value = ev.clientY
}

function handlePointerUp(ev: PointerEvent): void {
  if (dragStartY.value === null) return
  const deltaY = ev.clientY - dragStartY.value
  dragStartY.value = null
  if (deltaY < -40) {
    stepUp()
  } else if (deltaY > 40) {
    stepDown()
  }
}

function handleHandleKeydown(ev: KeyboardEvent): void {
  if (ev.key === 'ArrowUp') {
    ev.preventDefault()
    stepUp()
  } else if (ev.key === 'ArrowDown') {
    ev.preventDefault()
    stepDown()
  }
}
</script>

<template>
  <section
    class="paper-shadow fixed inset-x-0 bottom-0 z-30 flex flex-col rounded-t-[4px] border-t border-[var(--color-paper-300)] bg-[var(--color-paper-50)] transition-[transform,opacity] duration-250 min-[1100px]:hidden"
    :class="HEIGHT_CLASS[props.snap]"
    :aria-label="props.title"
  >
    <!-- 拖拽 / 键盘吸附把手 -->
    <div
      class="flex shrink-0 touch-none items-center justify-between border-b border-[var(--color-paper-200)] px-4 py-2"
      @pointerdown="handlePointerDown"
      @pointerup="handlePointerUp"
    >
      <span class="font-serif-journal text-xs font-semibold text-[var(--color-ink-700)]">
        {{ props.title }}
      </span>

      <button
        type="button"
        :aria-label="nextLabel"
        class="inline-flex h-6 cursor-pointer items-center gap-1 rounded-[2px] border border-[var(--color-paper-300)] bg-[var(--color-paper-100)] px-2 text-xs text-[var(--color-ink-700)] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--color-vermilion-600)]"
        @click="cycleSnap"
        @keydown="handleHandleKeydown"
      >
        <ChevronDown v-if="props.snap === 'full'" class="h-3.5 w-3.5" :stroke-width="1.5" aria-hidden="true" />
        <ChevronUp v-else class="h-3.5 w-3.5" :stroke-width="1.5" aria-hidden="true" />
        <span>{{ props.snap === 'peek' ? '20%' : props.snap === 'half' ? '55%' : '92%' }}</span>
      </button>
    </div>

    <div class="min-h-0 flex-1 overflow-y-auto">
      <slot />
    </div>
  </section>
</template>
