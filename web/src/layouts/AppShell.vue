<script setup lang="ts">
/**
 * 应用外壳：深色顶栏 + 深色侧栏导航 + 浅色内容画布。
 * 导航固定 6 个可用入口（无死链）；平板宽度侧栏收窄为图标列。
 */
import { computed } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import {
  ChatDotRound,
  Document,
  Medal,
  OfficeBuilding,
  Tickets,
  UploadFilled,
} from '@element-plus/icons-vue'
import ModeBadge from '@/components/ModeBadge.vue'
import { useHealth } from '@/composables/useHealth'

const route = useRoute()
const router = useRouter()
// 顶栏环境标签与页脚说明跟随 /api/health 的实际运行模式，避免真实 LLM 模式下仍声称 Mock/本地演示。
const { state: healthState, mode: healthMode, isMock } = useHealth()
const envChip = computed(() => {
  if (healthState.loading && !healthState.data) {
    return { label: '环境检测中', title: '正在读取后端健康检查以确认运行模式' }
  }
  if (!healthState.data) {
    return { label: '环境未确认', title: '健康检查失败，无法确认当前运行模式' }
  }
  if (isMock.value) {
    return { label: '本地演示环境', title: '当前为 Mock 模式：数据写入本机 SQLite，不调用真实 LLM 服务' }
  }
  if (healthMode.value === 'real') {
    return { label: '真实服务环境', title: '当前已连接真实 LLM 服务；数据写入本机 SQLite，不连接其他外部服务' }
  }
  return { label: '环境未确认', title: '后端返回未知运行模式，无法确认当前是否调用真实服务' }
})
const footerNote = computed(() => {
  if (healthState.loading && !healthState.data) {
    return '正在检测后端运行模式；分数与硬门槛始终由确定性代码计算。'
  }
  if (!healthState.data) {
    return '后端运行模式未确认；分数与硬门槛由确定性代码计算，不代表真实招聘结论。'
  }
  if (isMock.value) {
    return '本演示仅使用模拟数据与 Mock LLM，不代表真实招聘结论。'
  }
  if (healthMode.value === 'real') {
    return '当前使用真实 LLM 服务；分数与硬门槛由确定性代码计算，不代表真实招聘结论。'
  }
  return '运行模式未确认；分数与硬门槛由确定性代码计算，不代表真实招聘结论。'
})

interface NavItem {
  label: string
  hint: string
  path: string
  icon: typeof OfficeBuilding
  match: (path: string) => boolean
}

const navItems: NavItem[] = [
  {
    label: '工作台',
    hint: '岗位与筛选流程',
    path: '/jobs',
    icon: OfficeBuilding,
    match: (path) => path === '/' || path.startsWith('/jobs'),
  },
  {
    label: '上传与排行',
    hint: '简历解析 · 候选人排序',
    path: '/candidates',
    icon: UploadFilled,
    match: (path) => path.startsWith('/candidates'),
  },
  {
    label: '匹配报告',
    hint: '11 维评分与证据',
    path: '/reports',
    icon: Document,
    match: (path) => path.startsWith('/reports') || path.startsWith('/screenings'),
  },
  {
    label: '题单',
    hint: '已锁版面试题与锚点',
    path: '/question-sets',
    icon: Tickets,
    match: (path) => path.startsWith('/question-sets'),
  },
  {
    label: '面试间',
    hint: '流式追问与实时评分',
    path: '/interviews',
    icon: ChatDotRound,
    match: (path) => path.startsWith('/interviews') && !path.endsWith('/report'),
  },
  {
    label: '终评报告',
    hint: '录用建议与 HR 决策',
    path: '/final-reports',
    icon: Medal,
    match: (path) => path.startsWith('/final-reports') || path.endsWith('/report'),
  },
]

const activePath = computed(() => route.path)
const currentNav = computed(() => navItems.find((item) => item.match(activePath.value)) || navItems[0])
const pageTitle = computed(() => (route.meta.title as string) || currentNav.value.label)

function isActive(item: NavItem): boolean {
  return item.match(activePath.value)
}

function navigate(item: NavItem): void {
  if (!isActive(item)) void router.push(item.path)
}
</script>

<template>
  <div class="app-shell">
    <a class="skip-link" href="#main-content">跳到主要内容</a>

    <header class="topbar">
      <div class="topbar-brand">
        <span class="brand-mark" aria-hidden="true">
          <svg viewBox="0 0 32 32" width="22" height="22" fill="none">
            <path d="M7 21.5 13 15l4 3.5L25 9.5" stroke="white" stroke-width="2.6" stroke-linecap="round" stroke-linejoin="round" />
            <circle cx="25" cy="9.5" r="2.2" fill="white" />
          </svg>
        </span>
        <span class="brand-copy">
          <strong>识才</strong>
          <span>AI 招聘决策台</span>
        </span>
      </div>

      <div class="topbar-context">
        <span class="topbar-crumb">识才工作台</span>
        <span class="topbar-sep" aria-hidden="true">/</span>
        <span class="topbar-title">{{ pageTitle }}</span>
      </div>

      <div class="topbar-right">
        <span class="env-chip" :title="envChip.title" data-testid="shell-env-chip">
          <span class="env-dot" aria-hidden="true"></span>
          {{ envChip.label }}
        </span>
        <ModeBadge />
      </div>
    </header>

    <div class="shell-body">
      <aside class="sidebar" aria-label="主导航">
        <nav class="nav-list">
          <button
            v-for="item in navItems"
            :key="item.path"
            type="button"
            class="nav-item"
            :class="{ 'is-active': isActive(item) }"
            :aria-current="isActive(item) ? 'page' : undefined"
            :title="`${item.label} · ${item.hint}`"
            :data-testid="`nav-${item.path.slice(1)}`"
            @click="navigate(item)"
          >
            <span class="nav-icon" aria-hidden="true">
              <el-icon :size="18"><component :is="item.icon" /></el-icon>
            </span>
            <span class="nav-copy">
              <span class="nav-label">{{ item.label }}</span>
              <span class="nav-hint">{{ item.hint }}</span>
            </span>
            <span v-if="isActive(item)" class="nav-rail" aria-hidden="true"></span>
          </button>
        </nav>

        <div class="sidebar-foot">
          <p class="foot-title">评分规则</p>
          <p class="foot-text">分数与硬门槛由确定性代码计算；LLM 仅生成解释、追问与对话。</p>
          <p class="foot-version">MVP · M3 工作台</p>
        </div>
      </aside>

      <main id="main-content" class="content" tabindex="-1">
        <RouterView v-slot="{ Component, route: viewRoute }">
          <Transition name="page" mode="out-in">
            <component :is="Component" :key="viewRoute.fullPath" />
          </Transition>
        </RouterView>
        <footer class="content-foot">
          <span>识才 · AI 招聘助手</span>
          <span data-testid="shell-footer-note">{{ footerNote }}</span>
        </footer>
      </main>
    </div>
  </div>
</template>

<style scoped>
.app-shell {
  min-height: 100vh;
  display: flex;
  flex-direction: column;
  background: var(--c-canvas);
}

.skip-link {
  position: absolute;
  left: -9999px;
  top: 0;
  z-index: 100;
  padding: 10px 16px;
  background: var(--c-surface);
  color: var(--c-primary-strong);
  border-radius: 0 0 var(--radius-sm) 0;
  font-weight: 700;
}

.skip-link:focus {
  left: 0;
}

/* 顶栏 */
.topbar {
  position: sticky;
  top: 0;
  z-index: 30;
  height: var(--topbar-height);
  display: flex;
  align-items: center;
  gap: var(--space-5);
  padding: 0 var(--space-6);
  background: var(--grad-topbar);
  border-bottom: 1px solid var(--c-border-dark);
  box-shadow: var(--shadow-inset);
  color: var(--c-on-dark);
}

.topbar-brand {
  display: flex;
  align-items: center;
  gap: 10px;
  width: calc(var(--sidebar-width) - var(--space-6));
  flex: none;
}

.brand-mark {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 34px;
  height: 34px;
  border-radius: 10px;
  background: var(--grad-brand);
  box-shadow: 0 6px 16px rgba(59, 130, 246, 0.35);
  flex: none;
}

.brand-copy {
  display: flex;
  flex-direction: column;
  line-height: 1.2;
  min-width: 0;
}

.brand-copy strong {
  font-size: 17px;
  font-weight: 800;
  letter-spacing: 0.02em;
  color: #fff;
}

.brand-copy span {
  font-size: 11px;
  color: var(--c-on-dark-muted);
  letter-spacing: 0.04em;
}

.topbar-context {
  display: flex;
  align-items: center;
  gap: 10px;
  min-width: 0;
  font-size: var(--text-sm);
}

.topbar-crumb {
  color: var(--c-on-dark-muted);
  white-space: nowrap;
}

.topbar-sep {
  color: var(--c-on-dark-faint);
}

.topbar-title {
  color: #fff;
  font-weight: 700;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.topbar-right {
  margin-left: auto;
  display: flex;
  align-items: center;
  gap: var(--space-3);
  flex: none;
}

.env-chip {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  font-size: var(--text-xs);
  color: var(--c-on-dark-muted);
  white-space: nowrap;
}

.env-dot {
  width: 6px;
  height: 6px;
  border-radius: 50%;
  background: #34d399;
  box-shadow: 0 0 0 3px rgba(52, 211, 153, 0.15);
}

/* 主体 */
.shell-body {
  flex: 1;
  display: flex;
  min-height: 0;
}

.sidebar {
  width: var(--sidebar-width);
  flex: none;
  position: sticky;
  top: var(--topbar-height);
  height: calc(100vh - var(--topbar-height));
  display: flex;
  flex-direction: column;
  justify-content: space-between;
  gap: var(--space-5);
  padding: var(--space-5) var(--space-3) var(--space-4);
  background: var(--grad-sidebar);
  border-right: 1px solid var(--c-border-dark);
  overflow-y: auto;
}

.nav-list {
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.nav-item {
  position: relative;
  display: flex;
  align-items: center;
  gap: 10px;
  width: 100%;
  padding: 10px 12px;
  border: 1px solid transparent;
  border-radius: var(--radius-md);
  background: transparent;
  color: var(--c-on-dark-muted);
  text-align: left;
  transition: background var(--transition-fast), color var(--transition-fast),
    border-color var(--transition-fast);
}

.nav-item:hover {
  background: rgba(148, 163, 184, 0.1);
  color: #fff;
}

.nav-item.is-active {
  background: linear-gradient(135deg, rgba(59, 130, 246, 0.26), rgba(124, 58, 237, 0.24));
  border-color: rgba(147, 197, 253, 0.32);
  color: #fff;
}

.nav-item:focus-visible {
  outline: 2px solid #93c5fd;
  outline-offset: 2px;
}

.nav-icon {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 30px;
  height: 30px;
  flex: none;
  border-radius: 9px;
  background: rgba(255, 255, 255, 0.06);
}

.nav-item.is-active .nav-icon {
  background: rgba(255, 255, 255, 0.14);
  color: #fff;
}

.nav-copy {
  display: flex;
  flex-direction: column;
  gap: 1px;
  min-width: 0;
  line-height: 1.25;
}

.nav-label {
  font-size: var(--text-base);
  font-weight: 700;
}

.nav-hint {
  font-size: 11px;
  color: var(--c-on-dark-faint);
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.nav-item.is-active .nav-hint {
  color: #cbd5e1;
}

.nav-rail {
  position: absolute;
  right: -1px;
  top: 10px;
  bottom: 10px;
  width: 3px;
  border-radius: 3px 0 0 3px;
  background: linear-gradient(180deg, #60a5fa, #a78bfa);
}

.sidebar-foot {
  padding: 12px;
  border-radius: var(--radius-md);
  border: 1px solid var(--c-border-dark);
  background: rgba(15, 23, 42, 0.35);
}

.foot-title {
  font-size: var(--text-xs);
  font-weight: 700;
  color: var(--c-on-dark);
  letter-spacing: 0.06em;
  margin-bottom: 4px;
}

.foot-text {
  font-size: 11px;
  line-height: 1.55;
  color: var(--c-on-dark-muted);
}

.foot-version {
  margin-top: 8px;
  font-size: 11px;
  color: var(--c-on-dark-faint);
  font-family: var(--font-mono);
}

/* 内容区 */
.content {
  flex: 1;
  min-width: 0;
  display: flex;
  flex-direction: column;
  gap: var(--space-6);
  padding: var(--space-7) var(--space-7) var(--space-5);
  outline: none;
}

.content > :first-child {
  flex: 1;
}

.content-foot {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--space-3);
  flex-wrap: wrap;
  padding-top: var(--space-4);
  border-top: 1px solid var(--c-border);
  font-size: var(--text-xs);
  color: var(--c-text-muted);
}

/* 平板：侧栏收窄为图标列，避免正文过窄 */
@media (max-width: 1120px) {
  .topbar-brand {
    width: auto;
  }

  .sidebar {
    width: var(--sidebar-width-compact);
    padding: var(--space-4) 10px;
  }

  .nav-item {
    justify-content: center;
    padding: 10px 6px;
  }

  .nav-copy,
  .nav-hint,
  .sidebar-foot {
    display: none;
  }

  .content {
    padding: var(--space-6) var(--space-5);
  }
}

@media (max-width: 820px) {
  .topbar {
    padding: 0 var(--space-4);
    gap: var(--space-3);
  }

  .topbar-context {
    display: none;
  }

  .env-chip {
    display: none;
  }

  .content {
    padding: var(--space-5) var(--space-4);
  }
}
</style>
