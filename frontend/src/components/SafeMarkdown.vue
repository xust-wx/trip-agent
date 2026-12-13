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
                ? 'font-semibold text-white'
                : 'font-semibold text-[var(--ink-primary)]',
            },
            seg.children && seg.children.length > 0 ? renderSegments(seg.children) : seg.text,
          )
        }
        if (seg.type === 'italic') {
          // 中文无真实斜体，遵循 CJK 排版规范用字重或颜色区分强调
          return h(
            'em',
            {
              key: idx,
              class: props.inverse
                ? 'not-italic font-medium text-white/95'
                : 'not-italic font-medium text-[var(--ink-primary)]',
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
                ? 'rounded-[4px] bg-white/15 px-1.5 py-0.5 font-mono-id text-xs text-white'
                : 'rounded-[4px] bg-[var(--bg-raised)] px-1.5 py-0.5 font-mono-id text-xs text-[var(--ink-primary)]',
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
                ? 'underline decoration-white/70 underline-offset-2 hover:text-white/90'
                : 'font-medium text-[var(--accent)] underline decoration-[var(--accent)]/40 underline-offset-2 hover:text-[var(--accent-hover)]',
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
          ? 'space-y-2 text-[13px] leading-[1.65] text-[var(--ink-secondary)]'
          : 'space-y-2 text-sm leading-[1.65]'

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
                : 'my-3 border-[var(--border-hairline)]',
            })
          }
          if (line.kind === 'h1') {
            return h(
              'h1',
              {
                key: idx,
                class: props.inverse
                  ? 'pt-1 text-base font-semibold text-white'
                  : props.variant === 'compact'
                    ? 'pt-1 text-sm font-semibold text-[var(--ink-primary)]'
                    : 'pt-1 text-base font-semibold text-[var(--ink-primary)]',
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
                  ? 'pt-1 text-sm font-semibold text-white'
                  : 'pt-1 text-sm font-semibold text-[var(--ink-primary)]',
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
                  ? 'pt-0.5 text-sm font-medium text-white'
                  : 'pt-0.5 text-[13px] font-semibold text-[var(--ink-primary)]',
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
                  ? 'pt-0.5 text-[13px] font-semibold text-white'
                  : 'pt-0.5 text-[13px] font-semibold text-[var(--ink-primary)]',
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
                  : 'rounded-r-[6px] border-l-2 border-[var(--accent)]/60 bg-[var(--bg-raised)]/70 py-1.5 pl-3 pr-3 text-[var(--ink-secondary)]',
              },
              children,
            )
          }
          if (line.kind === 'table' && line.tableHeaders) {
            return h(
              'div',
              {
                key: idx,
                class: 'my-2 overflow-x-auto rounded-[8px] border border-[var(--border-hairline)]',
              },
              [
                h('table', { class: 'w-full border-collapse text-left text-xs' }, [
                  h(
                    'thead',
                    {
                      class: props.inverse
                        ? 'bg-white/10 text-white'
                        : 'bg-[var(--bg-raised)] text-[var(--ink-secondary)]',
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
                                'border-b border-[var(--border-hairline)] px-3 py-2 font-medium whitespace-nowrap',
                            },
                            renderSegments(headerSegs),
                          ),
                        ),
                      ),
                    ],
                  ),
                  h(
                    'tbody',
                    { class: 'divide-y divide-[var(--border-hairline)]' },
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
                  : 'mt-2 h-1.5 w-1.5 shrink-0 rounded-full bg-[var(--accent)]',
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
                    ? 'font-mono-num shrink-0 font-medium text-white'
                    : 'font-mono-num shrink-0 font-medium text-[var(--accent)]',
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
