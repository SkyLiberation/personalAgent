// The parent is the sole tool authority. No model code runs in the parent process.
'use strict'
const fs = require('node:fs')
const vm = require('node:vm')
const { stripTypeScriptTypes } = require('node:module')
const maxFrame = 128 * 1024 * 1024
const outputLimit = 64 * 1024 * 1024
const buffer = Buffer.allocUnsafe(64 * 1024)

function receive() {
  const parts = []
  let total = 0
  for (;;) {
    const count = fs.readSync(0, buffer, 0, buffer.length, null)
    if (!count) process.exit(0)
    if ((total += count) > maxFrame) throw new Error('Host frame too large')
    parts.push(Buffer.from(buffer.subarray(0, count)))
    // The protocol is lock-step. The host never pipelines two replies.
    if (buffer[count - 1] === 10) return Buffer.concat(parts).toString()
  }
}

function send(message) {
  const frame = Buffer.from(JSON.stringify(message) + '\n')
  if (frame.length > maxFrame) throw new Error('Program frame too large')
  let offset = 0
  while (offset < frame.length) offset += fs.writeSync(1, frame, offset)
}

let output = []
let bytes = 0
function inspect(text) {
  if (typeof text !== 'string' || (bytes += Buffer.byteLength(text) + 1) > outputLimit)
    throw new Error('Program output exceeds 64 MiB')
  output.push(text)
}
function dispatch(name, args) {
  send({kind: 'call', name, args: JSON.parse(args)})
  return receive()
}

// Pass only primitive values through the bridge, including on exceptions.
function bridge(fn) {
  return (...args) => {
    try { return fn(...args) } catch (e) { throw String(e) }
  }
}
const context = vm.createContext(Object.create(null), {codeGeneration: {strings: false, wasm: false}})
const install = vm.compileFunction(String.raw`
  const names = JSON.parse(directory)
  const tools = Object.create(null)
  for (const name of names) {
    tools[name] = async (args = {}) => {
      const reply = JSON.parse(call(name, JSON.stringify(args)))
      if (reply.error != null) throw new Error(reply.error)
      return reply.value
    }
  }
  const inspect = (...values) => print(values.map(v =>
    typeof v === 'string' ? v : JSON.stringify(v) ?? String(v)).join(' '))
  Object.assign(globalThis, {tools: Object.freeze(tools), inspect, console: {log: inspect}})
`, ['directory', 'call', 'print'], {parsingContext: context})

async function main() {
  for (;;) {
    const program = JSON.parse(receive())
    output = []
    bytes = 0
    try {
      install(JSON.stringify(program.names), bridge(dispatch), bridge(inspect))
      const source = stripTypeScriptTypes('(async () => {\n' + program.code + '\n})()', {mode: 'transform'})
      const result = await vm.runInContext(source, context)
      if (result !== undefined) context.inspect(result)
      send({kind: 'result', output: output.join('\n')})
    } catch (error) {
      send({kind: 'error', error: String(error).slice(0, 4096)})
    }
  }
}
main().catch(() => process.exit(1))
