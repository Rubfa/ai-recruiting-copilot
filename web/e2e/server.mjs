/**
 * E2E 专用后端启动器：以隔离数据目录与 Mock 模式启动 FastAPI（uvicorn）。
 * Playwright webServer 等待 /api/health 就绪；退出时由 globalTeardown 清理运行根目录。
 */
import { spawn } from 'node:child_process'
import { mkdirSync, mkdtempSync, rmSync } from 'node:fs'
import { basename, dirname, join, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'

const __dirname = dirname(fileURLToPath(import.meta.url))
const WEB_ROOT = resolve(__dirname, '..')
const REPO_ROOT = resolve(__dirname, '..', '..')
const PORT = String(process.env.M3_E2E_PORT || '8907')
// 与 playwright.config.ts 保持一致：默认在 web/.e2e-run-* 创建隔离目录（已 gitignore）。
const RUN_ROOT = process.env.M3_E2E_RUN_ROOT || mkdtempSync(join(WEB_ROOT, '.e2e-run-'))
const PYTHON = process.env.M3_E2E_PYTHON || join(REPO_ROOT, '.venv', 'Scripts', 'python.exe')

// 路径统一正斜杠，避免 sqlite URL 在 Windows 下出现反斜杠。
const dbPath = join(RUN_ROOT, 'recruit.sqlite').replace(/\\/g, '/')
mkdirSync(RUN_ROOT, { recursive: true })

const env = {
  ...process.env,
  DATABASE_URL: `sqlite+aiosqlite:///${dbPath}`,
  CHECKPOINT_DB_PATH: join(RUN_ROOT, 'checkpoints.sqlite'),
  LOCAL_OBJECT_DIR: join(RUN_ROOT, 'objects'),
  CONFIG_DIR: join(REPO_ROOT, 'config'),
  LLM_MODE: 'mock',
  PYTHONUNBUFFERED: '1',
  PYTHONUTF8: '1',
}

const child = spawn(
  PYTHON,
  ['-m', 'uvicorn', 'app.main:app', '--host', '127.0.0.1', '--port', PORT, '--log-level', 'warning'],
  { cwd: REPO_ROOT, env, stdio: 'inherit' },
)

let stopping = false
function shutdown(signal) {
  if (stopping) return
  stopping = true
  try {
    child.kill(signal === 'SIGKILL' ? 'SIGKILL' : 'SIGTERM')
  } catch {
    // 子进程可能已退出，忽略。
  }
}

child.on('exit', (code, signal) => {
  // 子进程退出后释放 SQLite/checkpoint 文件锁，再清理本次隔离运行根目录。
  if (basename(RUN_ROOT).startsWith('.e2e-run-')) {
    try {
      rmSync(RUN_ROOT, { recursive: true, force: true, maxRetries: 10, retryDelay: 100 })
    } catch {
      // 清理失败不覆盖后端退出码；globalTeardown 会再做一次兜底。
    }
  }
  process.exitCode = typeof code === 'number' ? code : signal ? 1 : 0
  process.exit(process.exitCode)
})

child.on('error', (err) => {
  process.stderr.write(`[e2e-server] 启动后端失败：${err.message}\n`)
  process.exit(1)
})

process.on('SIGINT', () => shutdown('SIGINT'))
process.on('SIGTERM', () => shutdown('SIGTERM'))
process.on('exit', () => shutdown('SIGTERM'))
