import { readFileSync } from 'node:fs'

export const inject = ['agents', 'agentTeams', 'tools']

const TEAM_TOOLS = ['team_task_create', 'team_task_get', 'team_task_list', 'team_task_update']
export function apply(ctx, config) {
  const token = readFileSync('/dsh-config/bridge.secret', 'utf8')
  ctx.tools.register({
    name: 'repo_shell', environment: 'independent',
    description: '在本组成员共享的任务仓库执行 POSIX shell 命令，支持读写、编译和本地验证。',
    parameters: { command: { type: 'string', required: true } },
    output: { schema: { type: 'string' }, render: (_, value) => [{ type: 'text', text: value }] },
    async execute({ command }) {
      const response = await fetch(config.url, {
        method: 'POST', headers: { Authorization: 'Bearer ' + token, 'Content-Type': 'application/json' },
        body: JSON.stringify({ command }), signal: AbortSignal.timeout(90_000),
      })
      if (!response.ok) throw new Error('工作区调用失败 HTTP ' + response.status)
      return await response.text()
    },
  })
  const team = config.team === true
  const allow = ['repo_shell', 'subagent', 'subagent_fork', 'list_agents', 'send_message', 'wait_agent',
    ...(team ? TEAM_TOOLS : [])]
  ctx.on('agent/created', async ({ agent }) => {
    agent.ctx.tools.restrict({ allow })
    if (agent.session.header.parentSession === undefined && agent.session.header.origin !== 'subagent') {
      await ctx.agentTeams.setEnabled(agent, team)
    }
  })
}
