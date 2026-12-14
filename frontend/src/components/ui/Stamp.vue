<script setup lang="ts">
import { computed } from 'vue'

const props = withDefaults(
  defineProps<{
    text: string
    tone?: 'vermilion' | 'indigo' | 'moss' | 'ochre' | 'ink'
    rotate?: number
    dashed?: boolean
    animated?: boolean
    shape?: 'pill' | 'circle'
  }>(),
  {
    tone: 'vermilion',
    rotate: -2,
    dashed: false,
    animated: false,
    shape: 'pill',
  },
)

const TONE_MAP: Record<
  'vermilion' | 'indigo' | 'moss' | 'ochre' | 'ink',
  string
> = {
  vermilion: 'border-[var(--color-vermilion-600)] text-[var(--color-vermilion-600)] bg-[var(--color-paper-50)]',
  indigo: 'border-[var(--color-indigo-700)] text-[var(--color-indigo-700)] bg-[var(--color-paper-50)]',
  moss: 'border-[var(--color-moss-600)] text-[var(--color-moss-600)] bg-[var(--color-paper-50)]',
  ochre: 'border-[var(--color-ochre-500)] text-[var(--color-ink-900)] bg-[var(--color-paper-50)]',
  ink: 'border-[var(--color-ink-500)] text-[var(--color-ink-700)] bg-[var(--color-paper-50)]',
}

const inlineStyle = computed<Record<string, string>>(() => ({
  transform: `rotate(${props.rotate}deg)`,
}))
</script>

<template>
  <span
    class="stamp-surface font-hand-journal inline-flex select-none items-center justify-center rounded-full border font-medium leading-none"
    :class="[
      TONE_MAP[props.tone],
      props.dashed ? 'border-dashed' : 'border-solid',
      props.shape === 'circle' ? 'h-12 w-12 text-xs text-center px-1' : 'px-2.5 py-1 text-xs',
      props.animated ? 'journal-animate-stamp' : '',
    ]"
    :style="inlineStyle"
  >
    {{ props.text }}
  </span>
</template>
