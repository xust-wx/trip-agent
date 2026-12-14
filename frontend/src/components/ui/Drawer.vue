<script setup lang="ts">
import { nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { X } from 'lucide-vue-next'

const props = withDefaults(
  defineProps<{
    open: boolean
    title: string
    ariaLabel?: string
    closeLabel?: string
  }>(),
  {
    ariaLabel: '',
    closeLabel: '关闭抽屉',
  },
)

const emit = defineEmits<{
  (e: 'close'): void
}>()

const panelRef = ref<HTMLElement | null>(null)
const previousActiveElement = ref<HTMLElement | null>(null)

function getFocusableElements(container: HTMLElement): HTMLElement[] {
  const selectors = [
    'button:not([disabled])',
    '[href]',
    'input:not([disabled])',
    'select:not([disabled])',
    'textarea:not([disabled])',
    '[tabindex]:not([tabindex="-1"])',
  ].join(',')
  return Array.from(container.querySelectorAll<HTMLElement>(selectors)).filter(
    (el) => el.offsetParent !== null || el === document.activeElement,
  )
}

function handleKeydown(event: KeyboardEvent): void {
  if (!props.open) return
  if (event.key === 'Escape') {
    event.preventDefault()
    emit('close')
    return
  }
  if (event.key === 'Tab' && panelRef.value) {
    const focusables = getFocusableElements(panelRef.value)
    if (focusables.length === 0) return
    const first = focusables[0]
    const last = focusables[focusables.length - 1]
    if (event.shiftKey && document.activeElement === first) {
      event.preventDefault()
      last.focus()
    } else if (!event.shiftKey && document.activeElement === last) {
      event.preventDefault()
      first.focus()
    }
  }
}

watch(
  () => props.open,
  async (isOpen) => {
    if (isOpen) {
      previousActiveElement.value =
        document.activeElement instanceof HTMLElement ? document.activeElement : null
      await nextTick()
      if (panelRef.value) {
        const focusables = getFocusableElements(panelRef.value)
        if (focusables.length > 0) {
          focusables[0].focus()
        } else {
          panelRef.value.focus()
        }
      }
    } else if (previousActiveElement.value) {
      previousActiveElement.value.focus()
      previousActiveElement.value = null
    }
  },
)

onMounted(() => {
  window.addEventListener('keydown', handleKeydown)
})

onBeforeUnmount(() => {
  window.removeEventListener('keydown', handleKeydown)
})
</script>

<template>
  <div
    v-if="props.open"
    class="fixed inset-0 z-50 flex justify-end pointer-events-none"
    role="dialog"
    aria-modal="true"
    :aria-label="props.ariaLabel || props.title"
  >
    <!-- 透明点击拦截层（打开抽屉时地图不变暗） -->
    <div
      class="fixed inset-0 pointer-events-auto bg-transparent"
      aria-hidden="true"
      @click="emit('close')"
    />

    <aside
      ref="panelRef"
      tabindex="-1"
      class="journal-animate-drawer paper-shadow pointer-events-auto relative z-10 flex h-full w-[min(480px,92vw)] flex-col border-l border-[var(--color-paper-300)] bg-[var(--color-paper-50)] outline outline-1 outline-[var(--color-paper-300)] -outline-offset-4"
    >
      <header class="flex h-12 shrink-0 items-center justify-between border-b border-[var(--color-paper-200)] px-5">
        <h2 class="font-serif-journal text-base font-semibold text-[var(--color-ink-900)]">
          {{ props.title }}
        </h2>

        <div class="flex items-center gap-2">
          <slot name="header-actions" />
          <button
            type="button"
            :aria-label="props.closeLabel"
            class="journal-transition inline-flex h-7 w-7 cursor-pointer items-center justify-center rounded-[2px] text-[var(--color-ink-500)] hover:bg-[var(--color-paper-100)] hover:text-[var(--color-ink-900)] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--color-vermilion-600)]"
            @click="emit('close')"
          >
            <X class="h-4 w-4" :stroke-width="1.5" aria-hidden="true" />
          </button>
        </div>
      </header>

      <div class="min-h-0 flex-1 overflow-y-auto">
        <slot />
      </div>

      <footer
        v-if="$slots.footer"
        class="shrink-0 border-t border-[var(--color-paper-200)] bg-[var(--color-paper-50)] px-5 py-3"
      >
        <slot name="footer" />
      </footer>
    </aside>
  </div>
</template>
