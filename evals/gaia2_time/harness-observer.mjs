import { appendFileSync, renameSync, writeFileSync } from 'node:fs'

export const inject = ['tools', 'schedule', 'sdkSessionActivation']

export function apply(ctx, config) {
  const inventory = () => {
    const tools = ctx.tools.getAll().map(tool => tool.name).sort()
    writeFileSync(config.inventory + '.tmp', JSON.stringify(tools))
    renameSync(config.inventory + '.tmp', config.inventory)
  }
  ctx.on('tools/change', inventory)
  inventory()

  ctx.on('session/event', (session, event) => {
    // Record the host stream for every Session, including autonomous turns.
    appendFileSync(config.events, JSON.stringify({ session: session.id, event }) + '\n')
  })
}
