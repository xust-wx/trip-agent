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
            seg.children && seg.children.length > 0 ? renderSegments(seg.children) : seg.text,
          )
        }
        if (seg.type === 'italic') {
          return h(
            'em',
            {
              key: idx,
              class: 'italic',
            },
            seg.text,
          )
        }
        if (seg.type === 'code') {
          return h(
            'code',
            {
              key: idx,
              class: props.inverse
                ? 'rounded bg-white/15 px-1 py-0.5 font-mono text-[11px] text-white'
                : 'rounded bg-[#F1F5F9] px-1 py-0.5 font-mono text-[11px] text-[#0F172A]',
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
          if (line.kind === 'hr') {
            return h('hr', {
              key: idx,
              class: props.inverse ? 'my-2 border-white/25' : 'my-2 border-[#E2E8F0]',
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
          if (line.kind === 'h4' || line.kind === 'h5' || line.kind === 'h6') {
            return h(
              line.kind,
              {
                key: idx,
                class: props.inverse
                  ? 'pt-0.5 text-xs font-semibold text-white'
                  : 'pt-0.5 text-xs font-semibold text-[#1E293B]',
              },
              children,
            )
          }
          if (line.kind === 'blockquote') {
            return h(
              'blockquote',
              {
                key: idx,
                class: props.inverse
                  ? 'border-l-2 border-white/50 pl-2.5 text-white/90'
                  : 'rounded-r-md border-l-2 border-[#0F766E]/60 bg-[#F8FAFC] py-1 pl-2.5 pr-2 text-[#475569]',
              },
              children,
            )
          }
          if (line.kind === 'table' && line.tableHeaders) {
            return h(
              'div',
              {
                key: idx,
                class: 'my-1.5 overflow-x-auto rounded-lg border border-[#E2E8F0]',
              },
              [
                h('table', { class: 'w-full border-collapse text-left text-[11px]' }, [
                  h(
                    'thead',
                    {
                      class: props.inverse
                        ? 'bg-white/10 text-white'
                        : 'bg-[#F8FAFC] text-[#334155]',
                    },
                    [
                      h(
                        'tr',
                        line.tableHeaders.map((headerSegs, cIdx) =>
                          h(
                            'th',
                            {
                              key: cIdx,
                              class:
                                'border-b border-[#E2E8F0] px-2.5 py-1.5 font-semibold whitespace-nowrap',
                            },
                            renderSegments(headerSegs),
                          ),
                        ),
                      ),
                    ],
                  ),
                  h(
                    'tbody',
                    { class: 'divide-y divide-[#F1F5F9]' },
                    (line.tableRows ?? []).map((row, rIdx) =>
                      h(
                        'tr',
                        { key: rIdx },
                        row.map((cellSegs, cIdx) =>
                          h(
                            'td',
                            {
                              key: cIdx,
                              class: 'px-2.5 py-1.5 align-top',
                            },
                            renderSegments(cellSegs),
                          ),
                        ),
                      ),
                    ),
                  ),
                ]),
              ],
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
