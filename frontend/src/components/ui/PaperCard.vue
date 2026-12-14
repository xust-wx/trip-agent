<script setup lang="ts">
const props = withDefaults(
  defineProps<{
    variant?: 'plain' | 'ticket' | 'note'
    padding?: 'none' | 'sm' | 'md' | 'lg'
    elevated?: boolean
  }>(),
  {
    variant: 'plain',
    padding: 'md',
    elevated: false,
  },
)

const PAD_CLASSES: Record<'none' | 'sm' | 'md' | 'lg', string> = {
  none: '',
  sm: 'p-3',
  md: 'p-4',
  lg: 'p-5',
}
</script>

<template>
  <div
    class="rounded-[4px] text-[var(--color-ink-900)]"
    :class="[
      variant === 'ticket'
        ? 'paper-double-border bg-[var(--color-paper-50)]'
        : variant === 'note'
          ? 'border border-[var(--color-paper-200)] bg-[var(--color-paper-100)]'
          : 'border border-[var(--color-paper-300)] bg-[var(--color-paper-50)]',
      elevated ? 'paper-shadow' : '',
      PAD_CLASSES[props.padding],
    ]"
  >
    <slot />
  </div>
</template>
