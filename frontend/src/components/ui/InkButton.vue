<script setup lang="ts">
const props = withDefaults(
  defineProps<{
    variant?: 'primary' | 'secondary' | 'ghost' | 'text' | 'danger'
    size?: 'sm' | 'md'
    type?: 'button' | 'submit' | 'reset'
    disabled?: boolean
  }>(),
  {
    variant: 'secondary',
    size: 'md',
    type: 'button',
    disabled: false,
  },
)

const VARIANT_CLASSES: Record<
  'primary' | 'secondary' | 'ghost' | 'text' | 'danger',
  string
> = {
  primary:
    'bg-[var(--color-vermilion-600)] text-[var(--color-paper-50)] border border-[var(--color-vermilion-600)] hover:bg-[var(--color-vermilion-500)]',
  secondary:
    'bg-[var(--color-paper-50)] text-[var(--color-ink-900)] border border-[var(--color-paper-300)] hover:bg-[var(--color-paper-100)]',
  ghost:
    'bg-transparent text-[var(--color-ink-700)] border border-transparent hover:bg-[var(--color-paper-100)] hover:text-[var(--color-ink-900)]',
  text:
    'bg-transparent text-[var(--color-indigo-700)] border border-transparent underline-offset-4 hover:underline px-1',
  danger:
    'bg-[var(--color-paper-50)] text-[var(--color-vermilion-600)] border border-[var(--color-vermilion-600)] hover:bg-[var(--color-vermilion-100)]/60',
}

const SIZE_CLASSES: Record<'sm' | 'md', string> = {
  sm: 'h-7 px-2.5 text-xs gap-1.5',
  md: 'h-8 px-3.5 text-[13px] gap-2',
}
</script>

<template>
  <button
    :type="props.type"
    :disabled="props.disabled"
    class="journal-transition inline-flex shrink-0 cursor-pointer items-center justify-center rounded-[2px] font-medium whitespace-nowrap active:scale-[0.98] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--color-vermilion-600)] focus-visible:ring-offset-1 focus-visible:ring-offset-[var(--color-paper-50)] disabled:cursor-not-allowed disabled:opacity-45"
    :class="[
      VARIANT_CLASSES[props.variant],
      props.variant === 'text' ? 'h-auto py-0.5 text-[13px] gap-1' : SIZE_CLASSES[props.size],
    ]"
  >
    <slot />
  </button>
</template>
