/**
 * E2E 全局收尾：清理配置创建的隔离运行目录（数据/checkpoint/对象存储）。
 * Playwright 在 Windows 上会直接结束 webServer 进程树，子进程来不及优雅退出释放
 * SQLite 文件锁；因此这里为每个 web/.e2e-run-* 目录启动一个分离的清理进程，
 * 轮询等待文件锁释放后再删除（不阻塞 Playwright 退出），同时忽略环境变量路径差异。
 */
import { spawn } from 'node:child_process'
import { readdirSync } from 'node:fs'
import { dirname, join, resolve, sep } from 'node:path'
import { fileURLToPath } from 'node:url'

const WEB_ROOT = resolve(dirname(fileURLToPath(import.meta.url)), '..')

const CLEANER = `
const fs = require('node:fs');
const target = process.argv[1];
let tries = 0;
function attempt() {
  tries += 1;
  try {
    fs.rmSync(target, { recursive: true, force: true, maxRetries: 1, retryDelay: 50 });
    process.exit(0);
  } catch {
    if (tries > 100) process.exit(1);
    setTimeout(attempt, 200);
  }
}
attempt();
`

export default async function globalTeardown() {
  const targets = new Set()
  if (process.env.M3_E2E_RUN_ROOT) targets.add(resolve(process.env.M3_E2E_RUN_ROOT))
  try {
    for (const name of readdirSync(WEB_ROOT)) {
      if (name.startsWith('.e2e-run-')) targets.add(join(WEB_ROOT, name))
    }
  } catch {
    // web 根目录不可读时忽略，仅尝试环境变量路径。
  }
  for (const target of targets) {
    // 双重约束：只清理 web 根下的 .e2e-run-* 目录，绝不误删其它路径。
    if (!resolve(target).startsWith(WEB_ROOT + sep)) continue
    if (!target.split(/[\\/]/).pop()?.startsWith('.e2e-run-')) continue
    try {
      const child = spawn(process.execPath, ['-e', CLEANER, target], {
        detached: true,
        stdio: 'ignore',
        windowsHide: true,
      })
      child.unref()
    } catch {
      // 无法启动清理进程时忽略，隔离目录已被 gitignore，不影响仓库状态。
    }
  }
}
