<script setup lang="ts">
const props = withDefaults(
  defineProps<{
    tone?: 'info' | 'warn' | 'error'
  }>(),
  {
    tone: 'info',
  },
)

const TONE_CLASSES: Record<'info' | 'warn' | 'error', string> = {
  info: 'border-l-[var(--color-indigo-700)] bg-[var(--color-paper-100)] text-[var(--color-ink-700)]',
  warn: 'border-l-[var(--color-ochre-500)] bg-[#FAF4E4] text-[var(--color-ink-900)]',
  error: 'border-l-[var(--color-vermilion-600)] bg-[var(--color-vermilion-100)]/60 text-[var(--color-vermilion-600)]',
}
</script>

<template>
  <div
    class="font-hand-journal rounded-[4px] border border-[var(--color-paper-200)] border-l-2 px-3 py-2 text-[13px] leading-[1.6]"
    :class="TONE_CLASSES[props.tone]"
  >
    <slot />
  </div>
</template>
