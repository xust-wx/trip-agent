<script setup lang="ts">
const props = withDefaults(
  defineProps<{
    selected?: boolean
    disabled?: boolean
    removable?: boolean
  }>(),
  {
    selected: false,
    disabled: false,
    removable: false,
  },
)

const emit = defineEmits<{
  (e: 'click'): void
  (e: 'remove'): void
}>()
</script>

<template>
  <span
    v-if="props.removable"
    class="inline-flex items-center gap-1.5 rounded-[2px] border border-[var(--color-paper-300)] bg-[var(--color-paper-100)] px-2 py-0.5 text-xs font-medium text-[var(--color-ink-900)]"
  >
    <span><slot /></span>
    <button
      type="button"
      :disabled="props.disabled"
      aria-label="移除标签"
      class="cursor-pointer text-[var(--color-ink-500)] hover:text-[var(--color-vermilion-600)] focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-[var(--color-vermilion-600)] disabled:cursor-not-allowed"
      @click="emit('remove')"
    >
      ×
    </button>
  </span>
  <button
    v-else
    type="button"
    :disabled="props.disabled"
    :aria-pressed="props.selected"
    class="journal-transition inline-flex cursor-pointer items-center gap-1.5 rounded-[2px] border px-2.5 py-1 text-xs font-medium focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--color-vermilion-600)] disabled:cursor-not-allowed disabled:opacity-50"
    :class="
      props.selected
        ? 'border-[var(--color-ink-900)] bg-[var(--color-ink-900)] text-[var(--color-paper-50)]'
        : 'border-[var(--color-paper-300)] bg-[var(--color-paper-50)] text-[var(--color-ink-700)] hover:border-[var(--color-ink-500)] hover:text-[var(--color-ink-900)]'
    "
    @click="emit('click')"
  >
    <slot />
  </button>
</template>
