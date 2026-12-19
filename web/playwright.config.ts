/**
 * M3 正式 Playwright E2E 配置。
 *
 * 隔离原则（D-M3-05）：
 * - 由配置在系统临时目录创建独立运行根目录（SQLite / checkpoint / objects），不写仓库 data/；
 * - FastAPI 以 Mock 模式启动并同源托管 web/dist；测试结束由 globalTeardown 清理临时目录；
 * - 固定单 worker 顺序执行：scenario-one → scenario-two → zz-quality，保证场景依赖稳定。
 */
import { mkdtempSync } from 'node:fs'
import { dirname, join } from 'node:path'
import { fileURLToPath } from 'node:url'
import { defineConfig, devices } from '@playwright/test'

const WEB_ROOT = dirname(fileURLToPath(import.meta.url))
const SERVER_ENTRY = join(WEB_ROOT, 'e2e', 'server.mjs')

// 配置在 runner 中先加载，worker 继承同一组环境变量，避免各自创建不同临时目录。
// 运行根放在 web/.e2e-run-*（已被 web/.gitignore 忽略）：Windows 下系统 temp 可能位于
// 受限目录导致 SQLite 无法创建，工作区内的隔离目录同样不触碰仓库 data/。
const RUN_ROOT = process.env.M3_E2E_RUN_ROOT || mkdtempSync(join(WEB_ROOT, '.e2e-run-'))
const PORT = Number(process.env.M3_E2E_PORT || '8907')
const BASE_URL = `http://127.0.0.1:${PORT}`

process.env.M3_E2E_RUN_ROOT = RUN_ROOT
process.env.M3_E2E_PORT = String(PORT)
process.env.M3_E2E_BASE_URL = BASE_URL

export default defineConfig({
  testDir: './e2e',
  fullyParallel: false,
  workers: 1,
  timeout: 180_000,
  expect: { timeout: 15_000 },
  forbidOnly: true,
  retries: 0,
  reporter: [['list']],
  outputDir: './test-results',
  globalTeardown: './e2e/global-teardown.mjs',
  use: {
    baseURL: BASE_URL,
    viewport: { width: 1280, height: 800 },
    actionTimeout: 15_000,
    navigationTimeout: 30_000,
    trace: 'off',
    video: 'off',
    screenshot: 'off',
  },
  projects: [
    {
      name: 'chromium',
      use: { ...devices['Desktop Chrome'], viewport: { width: 1280, height: 800 } },
    },
  ],
  webServer: {
    command: `"${process.execPath}" "${SERVER_ENTRY}"`,
    url: `${BASE_URL}/api/health`,
    cwd: WEB_ROOT,
    reuseExistingServer: false,
    timeout: 60_000,
    // 结束时给启动器 SIGTERM 并等待其关闭子进程、清理隔离目录（Windows 文件锁需要优雅退出）。
    gracefulShutdown: { signal: 'SIGTERM', timeout: 5_000 },
    env: {
      ...process.env,
      M3_E2E_RUN_ROOT: RUN_ROOT,
      M3_E2E_PORT: String(PORT),
    },
  },
})
