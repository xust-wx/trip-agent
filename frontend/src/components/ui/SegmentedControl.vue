<script setup lang="ts" generic="T extends string">
export interface SegmentedOption<V extends string> {
  value: V
  label: string
  testId?: string
}

const props = withDefaults(
  defineProps<{
    modelValue: T | null
    options: ReadonlyArray<SegmentedOption<T>>
    allowDeselect?: boolean
    ariaLabel?: string
  }>(),
  {
    allowDeselect: false,
    ariaLabel: '分段选择',
  },
)

const emit = defineEmits<{
  (e: 'update:modelValue', value: T | null): void
}>()

function handleSelect(val: T): void {
  if (props.allowDeselect && props.modelValue === val) {
    emit('update:modelValue', null)
    return
  }
  emit('update:modelValue', val)
}
</script>

<template>
  <div
    role="group"
    :aria-label="props.ariaLabel"
    class="inline-grid w-full rounded-[4px] border border-[var(--color-paper-300)] bg-[var(--color-paper-100)] p-0.5"
    :style="{ gridTemplateColumns: `repeat(${props.options.length}, minmax(0, 1fr))` }"
  >
    <button
      v-for="opt in props.options"
      :key="opt.value"
      type="button"
      :data-testid="opt.testId"
      :aria-pressed="props.modelValue === opt.value"
      class="journal-transition cursor-pointer rounded-[2px] px-2.5 py-1.5 text-xs font-medium focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--color-vermilion-600)]"
      :class="
        props.modelValue === opt.value
          ? 'bg-[var(--color-paper-50)] text-[var(--color-ink-900)] border border-[var(--color-paper-300)]'
          : 'border border-transparent text-[var(--color-ink-500)] hover:text-[var(--color-ink-900)]'
      "
      @click="handleSelect(opt.value)"
    >
      {{ opt.label }}
    </button>
  </div>
</template>
