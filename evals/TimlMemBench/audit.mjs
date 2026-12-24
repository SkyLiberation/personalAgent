// Keep the benchmark history read-only at question time. Only the plugin's
// automatic capture may write during ingestion, so every receipt is attributable.
import { appendFileSync } from 'node:fs'

export const inject = ['tools']

export function apply(ctx, config) {
  const snapshot = () => {
    try {
      const names = ctx.tools.getAll().map(tool => tool.name).sort()
      appendFileSync(config.receipt, JSON.stringify(names) + '\n')
    } catch (error) {
      // DSH also emits tools/change before selecting and after unloading its registry.
      if (error.name !== 'ToolRegistryUnavailableError') throw error
    }
  }
  ctx.on('tools/change', snapshot)
  snapshot()
  ctx.on('tools/pre-execute', async (exec, next) => {
    if (exec.name === 'search_memory') return next()
    return { kind: 'deny', reason: '评测只允许搜索历史。记忆写入由历史导入时的自动捕获负责。' }
  })
}
