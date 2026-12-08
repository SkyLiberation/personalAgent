import { writeFileSync } from 'node:fs'

export const inject = ['agents', 'tools']

function reportedTotal(event) {
  const { data } = event
  const usage = data.usage ?? data.stream?.findLast(({ chunk }) => chunk?.type === 'usage')?.chunk.usage
  if (Number.isSafeInteger(usage?.totalTokens)) return usage.totalTokens
  if (!Number.isSafeInteger(usage?.inputTokens) || !Number.isSafeInteger(usage?.outputTokens)) return null
  return usage.inputTokens + usage.outputTokens + (usage.cacheReadTokens ?? 0) + (usage.cacheWriteTokens ?? 0)
}

export function apply(ctx, config) {
  const { max_model_steps, max_total_tokens, receipt } = config
  // A continued child can reload a new Session object with the same durable id.
  const sessions = new Map()
  const persist = state => writeFileSync(receipt, JSON.stringify({ max_model_steps, max_total_tokens, ...state }))
  const initial = { used_tokens: 0, missing_usage_events: 0, stop_reason: null }
  persist(initial)

  ctx.on('session/event', (session, event) => {
    if (config.per_turn && event.type === 'turn/start') {
      sessions.set(session.id, { ...initial })
      persist(initial)
    }
    if (!['assistant/message', 'assistant/attempt', 'compaction/summary'].includes(event.type)) return
    const state = sessions.get(session.id) ?? { ...initial }
    const used = reportedTotal(event)
    if (used === null) state.missing_usage_events++
    else state.used_tokens += used
    sessions.set(session.id, state)
    persist(state)
  })

  ctx.on('agent/pre-step', ({ agent, step }, next) => {
    const state = sessions.get(agent.session.id) ?? { ...initial }
    if (state.used_tokens >= max_total_tokens) state.stop_reason = 'total_tokens'
    else if (step > max_model_steps) state.stop_reason = 'model_steps'
    else return next()
    persist(state)
    return { kind: 'reject' }
  })

  ctx.on('tools/pre-execute', ({ agent }, next) => {
    if ((sessions.get(agent.session.id)?.used_tokens ?? 0) < max_total_tokens) return next()
    return { kind: 'deny', reason: 'The cumulative model token budget is exhausted.' }
  })
}
