// Cordis plugin for the SDK profile. Session identity comes from the runtime.
export const inject = ['agents', 'tools']

export function apply(ctx, { root, lead, worker, denial }) {
  const permissions = new WeakMap()
  ctx.tools.guard(({ agent, name }) => {
    if (!permissions.get(agent)?.has(name)) return denial
  })
  ctx.on('agent/created', ({ agent }) => {
    const { id, origin, parentSession } = agent.session.header
    const isLead = id === root && origin !== 'subagent'
    if (!isLead && (origin !== 'subagent' || parentSession !== root)) {
      throw new Error('Unexpected SwarmBench session lineage')
    }
    const allow = isLead ? lead : worker
    agent.ctx.tools.restrict({ allow })
    const visible = ctx.tools.getAll(agent).map(tool => tool.name)
    if (visible.length !== allow.length || allow.some(name => !visible.includes(name))) {
      throw new Error('SwarmBench role tools differ: ' + visible.join(', '))
    }
    permissions.set(agent, new Set(allow))
  })
}
