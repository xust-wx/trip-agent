<script setup lang="ts">
const props = withDefaults(
  defineProps<{
    type: 'scenic' | 'food' | 'hotel' | 'other'
    label?: string | number
    selected?: boolean
    muted?: boolean
    size?: 'sm' | 'md'
  }>(),
  {
    label: '',
    selected: false,
    muted: false,
    size: 'md',
  },
)
</script>

<template>
  <span
    class="inline-flex shrink-0 items-center justify-center transition-transform duration-150"
    :class="[
      props.size === 'sm' ? 'h-6 w-6' : 'h-7 w-7',
      props.selected ? 'scale-115' : '',
      props.muted ? 'opacity-35' : '',
    ]"
    aria-hidden="true"
  >
    <svg
      viewBox="0 0 32 32"
      class="h-full w-full overflow-visible"
      fill="none"
    >
      <!-- 选中外圈（2px 墨色圈，无发光） -->
      <circle
        v-if="props.selected && props.type === 'scenic'"
        cx="16"
        cy="16"
        r="14"
        stroke="#1F1B16"
        stroke-width="2"
      />
      <rect
        v-else-if="props.selected && props.type === 'food'"
        x="2.5"
        y="2.5"
        width="27"
        height="27"
        rx="6"
        stroke="#1F1B16"
        stroke-width="2"
      />
      <polygon
        v-else-if="props.selected && props.type === 'hotel'"
        points="16,1 31,16 16,31 1,16"
        stroke="#1F1B16"
        stroke-width="2"
      />

      <!-- 景点：朱砂圆 + 白色序号 -->
      <template v-if="props.type === 'scenic'">
        <circle
          cx="16"
          cy="16"
          r="11.5"
          fill="#B8321F"
          stroke="#FBF8F1"
          stroke-width="2"
        />
        <text
          v-if="props.label !== '' && !props.muted"
          x="16"
          y="20"
          text-anchor="middle"
          fill="#FBF8F1"
          font-size="11"
          font-weight="600"
          font-family="var(--font-mono)"
        >
          {{ props.label }}
        </text>
      </template>

      <!-- 餐饮：赭黄圆角方形 + L/D 或餐具线稿 -->
      <template v-else-if="props.type === 'food'">
        <rect
          x="4.5"
          y="4.5"
          width="23"
          height="23"
          rx="4.5"
          fill="#C58A1E"
          stroke="#FBF8F1"
          stroke-width="2"
        />
        <text
          v-if="props.label === 'L' || props.label === 'D'"
          x="16"
          y="20"
          text-anchor="middle"
          fill="#FBF8F1"
          font-size="11"
          font-weight="600"
          font-family="var(--font-mono)"
        >
          {{ props.label }}
        </text>
        <g v-else stroke="#FBF8F1" stroke-width="1.5" stroke-linecap="round">
          <path d="M12.5 10v12M10.5 10v4a2 2 0 0 0 4 0v-4M19.5 10v12M19.5 10c1.5 0 2.5 1.5 2.5 3.5s-1 2.5-2.5 2.5" />
        </g>
      </template>

      <!-- 酒店：黛青菱形 + 床标志 -->
      <template v-else-if="props.type === 'hotel'">
        <polygon
          points="16,3.5 28.5,16 16,28.5 3.5,16"
          fill="#25455C"
          stroke="#FBF8F1"
          stroke-width="2"
        />
        <g stroke="#FBF8F1" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round">
          <path d="M10.5 18.5v-5M21.5 18.5v-3.5a1.5 1.5 0 0 0-1.5-1.5h-6.5v5M10.5 17h11" />
          <circle cx="13" cy="14" r="1" fill="#FBF8F1" stroke="none" />
        </g>
      </template>

      <!-- 其他：暖墨圆点 -->
      <template v-else>
        <circle
          cx="16"
          cy="16"
          r="10"
          fill="#6B6254"
          stroke="#FBF8F1"
          stroke-width="2"
        />
      </template>
    </svg>
  </span>
</template>
