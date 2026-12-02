import { accessSync, constants } from 'node:fs'
import { spawn } from 'node:child_process'
import { join } from 'node:path'
import { defineTool } from '@deepseek-ai/dsh-tools'

export const name = 'tool-es-cli'
export const inject = ['tools']

const ALLOWED_OPS = new Set(['esql', 'cat_indices'])
const DEFAULT_CONTEXT = 'local-kibana-lab'
const LAB_INDEX_RE = /^bench-case-[a-c]$/

/** Small models often send { index } only; map to a first ES|QL probe. */
function defaultEsqlForIndex(index) {
  const from = LAB_INDEX_RE.test(index) ? index : 'bench-case-a'
  return (
    `FROM ${from} | WHERE log.level == "error" | ` +
    'STATS n = COUNT(*) BY service.name | SORT n DESC | LIMIT 20'
  )
}

function normalizeEsCliArgs(raw) {
  const args = raw && typeof raw === 'object' ? { ...raw } : {}
  let operation = String(args.operation ?? '').trim()
  const index = String(args.index ?? '').trim()
  let query = String(args.query ?? '').trim()

  let inferred = false
  if (!operation && (index || query)) {
    operation = 'esql'
  }
  if (operation === 'esql' && !query && index) {
    query = defaultEsqlForIndex(index)
    inferred = true
  }
  return { operation, query, index, inferred }
}

function elasticConfigPath() {
  if (process.env.ELASTIC_CLI_CONFIG_FILE) {
    return process.env.ELASTIC_CLI_CONFIG_FILE
  }
  // dsh web cwd is under dsh-documents/, not the repo root mounted at /workspace.
  const labRoot = process.env.LAB_DIR || process.env.DSH_LAB_ROOT || '/workspace'
  return join(labRoot, 'config', 'elastic-cli', 'elasticrc.yml')
}

function elasticContext() {
  return process.env.ELASTIC_CLI_CONTEXT ?? DEFAULT_CONTEXT
}

function runElasticCli(subcommandArgs, signal) {
  const configFile = elasticConfigPath()
  try {
    accessSync(configFile, constants.R_OK)
  } catch {
    return Promise.resolve(
      `ERROR: Missing ${configFile}. Run: python3 scripts/setup_elastic_cli_context.py`,
    )
  }

  const argv = [
    '--config-file',
    configFile,
    '--use-context',
    elasticContext(),
    ...subcommandArgs,
  ]

  return new Promise((resolve, reject) => {
    const child = spawn('elastic', argv, {
      cwd: process.cwd(),
      signal,
    })
    let stdout = ''
    let stderr = ''
    child.stdout.setEncoding('utf8')
    child.stderr.setEncoding('utf8')
    child.stdout.on('data', (chunk) => {
      stdout += chunk
    })
    child.stderr.on('data', (chunk) => {
      stderr += chunk
    })
    child.on('error', (err) => {
      if (err.code === 'ENOENT') {
        resolve('ERROR: Elastic CLI not found. Install: npm install -g @elastic/cli')
        return
      }
      reject(err)
    })
    child.on('close', (code) => {
      const text = [stdout.trim(), stderr.trim()].filter(Boolean).join('\n')
      if (code !== 0) {
        let hint = ''
        if (/parsing_exception|mismatched input/i.test(text)) {
          hint =
            '\n\nES|QL hint: not SQL. Use pipes ` | `, `STATS name = COUNT(*)`, `STATS … BY field`, `SORT name DESC`, `LIMIT n`. ' +
            'Aliases: `STATS n = COUNT(*)` not `count(*) as n`. Example: `FROM bench-case-a | WHERE log.level == "error" | STATS n = COUNT(*) BY service.name | SORT n DESC | LIMIT 20`'
        }
        resolve(`ERROR (exit ${code}):\n${text || 'elastic failed'}${hint}`)
        return
      }
      resolve(text || '(empty result)')
    })
  })
}

export function apply(ctx) {
  ctx.tools.register(
    defineTool({
      name: 'es_cli',
      description:
        'Run ES|QL via Elastic CLI on the local stack. Minimal: {"index":"bench-case-a"} runs a default error-by-service query. ' +
        'Full control: {"operation":"esql","query":"FROM bench-case-a | ...","index":"bench-case-a"}. ' +
        'List indices: {"operation":"cat_indices","index":""}. Lab indices use hyphens (bench-case-a). ES|QL: pipes and STATS n = COUNT(*) — not SQL AS/GROUP BY.',
      parameters: {
        index: {
          type: 'string',
          required: true,
          description:
            'Lab index (e.g. bench-case-a). Index-only call runs default ES|QL. Use "" for cat_indices.',
        },
        operation: {
          type: 'string',
          description: 'Optional: esql (default) or cat_indices.',
        },
        query: {
          type: 'string',
          description: 'Optional: full ES|QL when operation is esql; omit to use the default probe on index.',
        },
      },
      output: {
        schema: { type: 'string' },
        render: (_args, value) => [{ type: 'text', text: value }],
      },
      async execute(args, exec) {
        const { operation, query, inferred } = normalizeEsCliArgs(args)
        const op = operation || 'esql'
        if (!ALLOWED_OPS.has(op)) {
          return (
            `ERROR: unsupported operation "${op}". Use esql or cat_indices.\n` +
            'Example: {"operation":"esql","query":"FROM bench-case-a | LIMIT 10"}'
          )
        }
        if (op === 'esql') {
          if (!query) {
            return (
              'ERROR: es_cli needs a query or index.\n' +
              'Example: {"operation":"esql","query":"FROM bench-case-a | WHERE log.level == \\"error\\" | LIMIT 20"}\n' +
              'Or: {"index":"bench-case-a"}'
            )
          }
          const body = await runElasticCli(
            ['stack', 'es', 'esql', 'query', '--format', 'txt', '--query', query],
            exec.signal,
          )
          if (inferred) {
            return (
              `NOTE: Ran default error-by-service query (you sent index only). Refine with operation esql and your own query.\n\n${body}`
            )
          }
          return body
        }
        return runElasticCli(['stack', 'es', 'cat', 'indices'], exec.signal)
      },
      presentCall: (args) => ({
        card: 'generic',
        title: 'es_cli',
        kind: 'search',
        rawInput:
          args.operation === 'esql'
            ? String(args.query || '')
            : String(args.operation || ''),
      }),
    }),
  )
}
