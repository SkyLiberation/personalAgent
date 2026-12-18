import { writeFileSync } from 'node:fs'

export const inject = ['agents', 'tools', 'agentPresets', 'loader', 'sessionQuery']

export function apply(ctx, { root, roles }) {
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
    return next()
  })
}
