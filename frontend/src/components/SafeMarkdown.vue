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
              class: props.inverse
                ? 'font-semibold text-[var(--color-paper-50)]'
                : 'font-semibold text-[var(--color-ink-900)]',
            },
            seg.children && seg.children.length > 0 ? renderSegments(seg.children) : seg.text,
          )
        }
        if (seg.type === 'italic') {
          // 禁用中文斜体，以字重和墨色区分强调
          return h(
            'em',
            {
              key: idx,
              class: props.inverse
                ? 'not-italic font-medium text-[var(--color-paper-50)]'
                : 'not-italic font-medium text-[var(--color-ink-900)]',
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
                ? 'rounded-[2px] bg-white/15 px-1.5 py-0.5 font-mono-id text-xs text-[var(--color-paper-50)]'
                : 'rounded-[2px] border border-[var(--color-paper-200)] bg-[var(--color-paper-100)] px-1.5 py-0.5 font-mono-id text-xs text-[var(--color-ink-900)]',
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
              referrerpolicy: 'no-referrer',
              class: props.inverse
                ? 'underline decoration-white/70 underline-offset-2 hover:text-white/90'
                : 'font-medium text-[var(--color-indigo-700)] underline decoration-[var(--color-indigo-500)]/50 underline-offset-2 hover:text-[var(--color-indigo-500)]',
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
          ? 'space-y-1.5 text-[13px] leading-[1.65] text-[var(--color-ink-700)]'
          : 'space-y-2 text-sm leading-[1.65] text-[var(--color-ink-900)]'

      return h(
        'div',
        { class: rootClass },
        lines.map((line, idx) => {
          const children = renderSegments(line.segments)
          if (line.kind === 'blank') {
            return h('div', {
              key: idx,
              class: props.variant === 'compact' ? 'h-1' : 'h-2',
            })
          }
          if (line.kind === 'hr') {
            return h('hr', {
              key: idx,
              class: props.inverse
                ? 'my-3 border-white/25'
                : 'my-3 border-dashed border-[var(--color-paper-300)]',
            })
          }
          if (line.kind === 'h1') {
            return h(
              'h1',
              {
                key: idx,
                class: props.inverse
                  ? 'font-serif-journal pt-1 text-base font-semibold text-[var(--color-paper-50)]'
                  : 'font-serif-journal pt-1 text-base font-semibold text-[var(--color-ink-900)]',
              },
              children,
            )
          }
          if (line.kind === 'h2') {
            return h(
              'h2',
              {
                key: idx,
                class: props.inverse
                  ? 'font-serif-journal pt-1 text-[15px] font-semibold text-[var(--color-paper-50)]'
                  : 'font-serif-journal pt-1 text-[15px] font-semibold text-[var(--color-ink-900)]',
              },
              children,
            )
          }
          if (line.kind === 'h3') {
            return h(
              'h3',
              {
                key: idx,
                class: props.inverse
                  ? 'font-serif-journal pt-0.5 text-sm font-semibold text-[var(--color-paper-50)]'
                  : 'font-serif-journal pt-0.5 text-sm font-semibold text-[var(--color-ink-900)]',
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
                  ? 'font-serif-journal pt-0.5 text-[13px] font-semibold text-[var(--color-paper-50)]'
                  : 'font-serif-journal pt-0.5 text-[13px] font-semibold text-[var(--color-ink-900)]',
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
                  ? 'border-l-2 border-white/50 pl-3 text-white/90'
                  : 'rounded-r-[2px] border-l-2 border-[var(--color-vermilion-600)] bg-[var(--color-paper-100)] py-1.5 pl-3 pr-3 text-[var(--color-ink-700)]',
              },
              children,
            )
          }
          if (line.kind === 'table' && line.tableHeaders) {
            return h(
              'div',
              {
                key: idx,
                class: 'my-2 overflow-x-auto rounded-[4px] border border-[var(--color-paper-300)]',
              },
              [
                h('table', { class: 'w-full border-collapse text-left text-xs' }, [
                  h(
                    'thead',
                    {
                      class: props.inverse
                        ? 'bg-white/10 text-white'
                        : 'bg-[var(--color-paper-100)] text-[var(--color-ink-700)]',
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
                                'border-b border-[var(--color-paper-300)] px-3 py-2 font-medium whitespace-nowrap',
                            },
                            renderSegments(headerSegs),
                          ),
                        ),
                      ),
                    ],
                  ),
                  h(
                    'tbody',
                    { class: 'divide-y divide-[var(--color-paper-200)]' },
                    (line.tableRows ?? []).map((row, rIdx) =>
                      h(
                        'tr',
                        { key: rIdx },
                        row.map((cellSegs, cIdx) =>
                          h(
                            'td',
                            {
                              key: cIdx,
                              class: 'px-3 py-2 align-top',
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
                  ? 'mt-2 h-1.5 w-1.5 shrink-0 rounded-full bg-white/80'
                  : 'mt-2 h-1.5 w-1.5 shrink-0 rounded-full bg-[var(--color-vermilion-600)]',
                'aria-hidden': 'true',
              }),
              h('p', { class: 'min-w-0 flex-1' }, children),
            ])
          }
          if (line.kind === 'ordered') {
            return h('div', { key: idx, class: 'flex items-start gap-2 pl-1' }, [
              h(
                'span',
                {
                  class: props.inverse
                    ? 'font-mono-id shrink-0 font-medium text-white'
                    : 'font-mono-id shrink-0 font-medium text-[var(--color-vermilion-600)]',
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
