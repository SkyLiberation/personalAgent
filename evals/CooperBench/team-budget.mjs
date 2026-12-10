import { writeFileSync } from 'node:fs'

export const inject = ['agents', 'tools']

function reportedTokens(data) {
  const usage = data.usage ?? data.stream?.findLast(({ chunk }) => chunk?.type === 'usage')?.chunk.usage
  if (Number.isSafeInteger(usage?.totalTokens)) return usage.totalTokens
  if (!Number.isSafeInteger(usage?.inputTokens) || !Number.isSafeInteger(usage?.outputTokens)) return null
  return usage.inputTokens + usage.outputTokens + (usage.cacheReadTokens ?? 0) + (usage.cacheWriteTokens ?? 0)
}

/** One SDK host owns one episode. Keep charges when a member or lead starts another turn. */
export function apply(ctx, config) {
  const { team, member } = config
  const turns = []
  const current = new Map()

  function charge() {
    let tokens = 0, steps = 0
    for (const t of turns) {
      const reserved = t.child && t.active && t.admitted
      tokens += reserved ? member.max_total_tokens : t.tokens
      steps += reserved ? member.max_model_steps : t.steps
    }
    return { tokens, steps }
  }

  function canReserve() {
    const used = charge()
    const admitted = turns.filter(t => t.child && t.admitted)
    return admitted.length < config.activations
      && admitted.filter(t => t.active).length < config.active_members
      && used.tokens + member.max_total_tokens < team.max_total_tokens
      && used.steps + member.max_model_steps < team.max_model_steps
  }

  function persist() {
    writeFileSync(config.receipt, JSON.stringify({ team, member, charged: charge(), turns }))
  }
  persist()

  ctx.on('session/event', (session, event) => {
    if (event.type === 'turn/start') {
      const child = Boolean(session.header.parentSession || session.header.origin === 'subagent')
      const admitted = !child || canReserve()
      const t = { session: session.id, turn: event.data.turn, child, admitted, active: true,
        tokens: 0, steps: 0, missing_usage_events: 0, stop_reason: admitted ? null : 'member_reservation' }
      current.set(session.id, t)
      turns.push(t)
      persist()
      return
    }
    const t = current.get(session.id)
    if (!t) return
    if (event.type === 'turn/end') t.active = false
    else if (event.type === 'step/start') t.steps++
    else if (['assistant/message', 'assistant/attempt', 'compaction/summary'].includes(event.type)) {
      const tokens = reportedTokens(event.data)
      if (tokens === null) t.missing_usage_events++
      else t.tokens += tokens
    } else return
    persist()
  })

  ctx.on('agent/pre-step', ({ agent }, next) => {
    const t = current.get(agent.session.id)
    if (!t) throw new Error('No budget reservation for the running turn')
    const used = t.child ? t : charge()
    const limit = t.child ? member : team
    if (!t.admitted) t.stop_reason = 'member_reservation'
    else if (used.tokens >= limit.max_total_tokens) t.stop_reason = 'total_tokens'
    else if (used.steps >= limit.max_model_steps) t.stop_reason = 'model_steps'
    else return next()
    persist()
    return { kind: 'reject' }
  })

  ctx.on('tools/pre-execute', ({ agent, name }, next) => {
    const t = current.get(agent.session.id)
    if (!t || !t.admitted || t.tokens >= (t.child ? member : team).max_total_tokens) {
      return { kind: 'deny', reason: 'Model token allowance exhausted.' }
    }
    if (['subagent', 'subagent_fork'].includes(name) && !canReserve()) {
      return { kind: 'deny', reason: 'Insufficient shared quota to reserve another local member.' }
    }
    return next()
  })
}
