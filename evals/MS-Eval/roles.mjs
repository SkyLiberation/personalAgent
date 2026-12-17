import { writeFileSync } from 'node:fs'

export const inject = ['agents', 'tools', 'agentPresets', 'loader', 'sessionQuery']

// One SDK process serves one task. Follow-up turns share the original tree budget.
export function apply(ctx, { root, roles, budget }) {
  const state = { steps: 0, tokens: 0, missingUsage: 0, stopped: null }
  const persist = () => writeFileSync('/dsh-records/budget.json', JSON.stringify({ ...budget, ...state }))
  persist()
  // Cordis starts sibling rows concurrently. Inspect after their registration turn.
  setImmediate(async () => {
    await ctx.loader.await()
    const presets = await ctx.agentPresets.list()
    writeFileSync('/dsh-records/registry.json', JSON.stringify(presets))
  })
  ctx.on('agent/created', ({ agent }) => {
    const { id, origin, parentSession, agentPreset } = agent.session.header
    if (id === root && !parentSession && origin !== 'subagent') return
    if (origin !== 'subagent' || parentSession !== root || !Object.hasOwn(roles, agentPreset)) {
      throw new Error('Unexpected MS-Eval session or preset')
    }
    const allow = roles[agentPreset]
    agent.ctx.tools.restrict({ allow })
    const visible = ctx.tools.getAll(agent).map(t => t.name)
    if (visible.length !== allow.length || allow.some(name => !visible.includes(name))) {
      throw new Error('Unexpected tools for ' + agentPreset)
    }
  })
  ctx.on('tools/pre-execute', (call, next) => {
    if (call.name === 'subagent' && !Object.hasOwn(roles, call.arguments?.agent_preset)) {
      return { kind: 'deny', reason: '请通过 agent_preset 指定一个可用角色。' }
    }
    if (state.tokens >= budget.max_total_tokens) return { kind: 'deny', reason: 'Token budget exhausted' }
    return next()
  })
  ctx.on('session/event', (_, { type, data }) => {
    if (!['assistant/message', 'assistant/attempt', 'compaction/summary'].includes(type)) return
    const usage = data.usage ?? data.stream?.findLast(({ chunk }) => chunk?.type === 'usage')?.chunk.usage
    if (Number.isSafeInteger(usage?.totalTokens)) state.tokens += usage.totalTokens
    else if (Number.isSafeInteger(usage?.inputTokens) && Number.isSafeInteger(usage?.outputTokens)) {
      state.tokens += usage.inputTokens + usage.outputTokens + (usage.cacheReadTokens ?? 0) + (usage.cacheWriteTokens ?? 0)
    } else state.missingUsage++
    persist()
  })
  ctx.on('agent/pre-step', (_, next) => {
    if (state.tokens >= budget.max_total_tokens) state.stopped = 'total_tokens'
    else if (state.steps >= budget.max_model_steps) state.stopped = 'model_steps'
    else {
      state.steps++
      persist()
      return next()
    }
    persist()
    return { kind: 'reject' }
  })
}
