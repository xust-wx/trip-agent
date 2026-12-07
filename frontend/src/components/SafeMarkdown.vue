<script lang="ts">
import { defineComponent, h, type PropType, type VNodeChild } from 'vue'
import { parseSafeMarkdownLines, type SafeMdSegment } from '../utils/safeRender'

/**
 * 安全的纯数据 Markdown 渲染组件：
 * 严禁使用 v-html，通过 parseSafeMarkdownLines 拆分为 VNode 节点，
 * 且所有外部链接均经过 http/https 协议白名单校验并强制附带 target="_blank" rel="noopener noreferrer"。
 */
export default defineComponent({
  name: 'SafeMarkdown',
  props: {
    content: {
      type: String,
      required: true,
    },
    inverse: {
      type: Boolean,
      default: false,
    },
    variant: {
      type: String as PropType<'default' | 'compact'>,
      default: 'default',
    },
  },
  setup(props) {
    const renderSegments = (segments: SafeMdSegment[]): VNodeChild[] =>
      segments.map((seg, idx) => {
        if (seg.type === 'bold') {
          return h(
            'strong',
            {
              key: idx,
              class:
                props.variant === 'compact' && !props.inverse
                  ? 'font-semibold text-[#0F172A]'
                  : 'font-semibold',
            },
            seg.text,
          )
        }
        if (seg.type === 'link') {
          return h(
            'a',
            {
              key: idx,
              href: seg.href,
              target: '_blank',
              rel: 'noopener noreferrer',
              class: props.inverse
                ? 'underline decoration-white/70 underline-offset-2 hover:text-[#CCFBF1]'
                : props.variant === 'compact'
                  ? 'text-[#0F766E] underline decoration-[#0F766E]/60 underline-offset-2 hover:text-[#115E59]'
                  : 'font-medium text-[#0F766E] underline underline-offset-2 hover:text-[#115E59]',
            },
            seg.text,
          )
        }
        return seg.text
      })

    return () => {
      const lines = parseSafeMarkdownLines(props.content)
      const rootClass =
        props.variant === 'compact'
          ? 'space-y-1.5 text-xs leading-relaxed text-[#334155]'
          : 'space-y-1.5'

      return h(
        'div',
        { class: rootClass },
        lines.map((line, idx) => {
          const children = renderSegments(line.segments)
          if (line.kind === 'blank') {
            return h('div', {
              key: idx,
              class: props.variant === 'compact' ? 'h-1' : 'h-1.5',
            })
          }
          if (line.kind === 'h1') {
            return h(
              'h1',
              {
                key: idx,
                class:
                  props.variant === 'compact'
                    ? 'pt-1 text-xs font-semibold tracking-tight text-[#0F172A]'
                    : 'text-sm font-bold',
              },
              children,
            )
          }
          if (line.kind === 'h2') {
            return h(
              'h2',
              {
                key: idx,
                class:
                  props.variant === 'compact'
                    ? 'pt-1 text-xs font-semibold tracking-tight text-[#0F172A]'
                    : 'text-[13px] font-bold',
              },
              children,
            )
          }
          if (line.kind === 'h3') {
            return h(
              'h3',
              {
                key: idx,
                class:
                  props.variant === 'compact'
                    ? 'pt-0.5 text-xs font-medium text-[#0F172A]'
                    : 'text-xs font-semibold',
              },
              children,
            )
          }
          if (line.kind === 'bullet') {
            return h('div', { key: idx, class: 'flex items-start gap-2 pl-1' }, [
              h('span', {
                class: props.inverse
                  ? 'mt-1.5 h-1.5 w-1.5 shrink-0 rounded-full bg-white'
                  : 'mt-1.5 h-1.5 w-1.5 shrink-0 rounded-full bg-[#0F766E]',
                'aria-hidden': 'true',
              }),
              h('p', { class: 'min-w-0 flex-1' }, children),
            ])
          }
          if (line.kind === 'ordered') {
            return h('div', { key: idx, class: 'flex items-start gap-1.5 pl-1' }, [
              h(
                'span',
                {
                  class: props.inverse
                    ? 'tabular-nums shrink-0 font-semibold text-white'
                    : 'tabular-nums shrink-0 font-semibold text-[#0F766E]',
                },
                line.marker ?? '',
              ),
              h('p', { class: 'min-w-0 flex-1' }, children),
            ])
          }
          return h('p', { key: idx, class: 'whitespace-pre-wrap' }, children)
        }),
      )
    }
  },
})
</script>
