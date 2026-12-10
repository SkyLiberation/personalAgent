// The SDK supplies the calling session independently of model arguments.
import { readFileSync } from 'node:fs'

export const inject = ['tools', 'agents']
export function apply(ctx, config) {
  const token = readFileSync('/dsh-config/bridge.secret', 'utf8')
  for (const [name, schema] of Object.entries(config.schemas)) {
    const parameters = {}
    for (const [key, field] of Object.entries(schema.parameters.properties)) {
      parameters[key] = { ...field, required: schema.parameters.required.includes(key) }
    }
    ctx.tools.register({
      name, description: schema.description, environment: 'independent', parameters,
      output: { schema: { type: 'string' }, render: (_, value) => [{ type: 'text', text: value }] },
      async execute(args, exec) {
        const actor = exec.agent?.session.id
        if (!actor) throw new Error('Missing authenticated caller session')
        const response = await fetch(config.url, {
          method: 'POST', headers: { Authorization: 'Bearer ' + token, 'Content-Type': 'application/json' },
          body: JSON.stringify({ actor, tool: name, arguments: args }), signal: AbortSignal.timeout(85000),
        })
        if (!response.ok) throw new Error('Workspace HTTP ' + response.status)
        const record = await response.json()
        if (!record.ok) throw new Error(record.error)
        return JSON.stringify(record.value)
      },
    })
  }
  const allowed = new Set([...Object.keys(config.schemas), 'subagent', 'subagent_fork', 'wait_agent',
    'send_message', 'list_agents', 'close_agent', 'workflow',
    'team_task_create','team_task_get','team_task_list','team_task_update'])
  ctx.on('agent/created', ({ agent }) => {
    const allow = ctx.tools.getAll().map(t => t.name).filter(name => allowed.has(name))
    for (const required of ['arena_inspect', 'subagent', 'workflow']) {
      if (!allow.includes(required)) throw new Error('Missing SDK tool: ' + required)
    }
    agent.ctx.tools.restrict({ allow })
  })
}
