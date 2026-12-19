/**
 * 前端路由：6 个一级入口 + 详情页 + 404。
 * 所有页面均通过同源 /api 访问后端；路由元信息驱动顶栏标题与文档标题。
 */
import { createRouter, createWebHistory, type RouteRecordRaw } from 'vue-router'

const routes: RouteRecordRaw[] = [
  {
    path: '/',
    redirect: '/jobs',
  },
  {
    path: '/jobs',
    name: 'jobs',
    component: () => import('@/views/JobsView.vue'),
    meta: { title: '岗位管理' },
  },
  {
    path: '/candidates',
    name: 'candidates',
    component: () => import('@/views/CandidatesView.vue'),
    meta: { title: '上传与候选人排行' },
  },
  {
    path: '/reports',
    name: 'reports',
    component: () => import('@/views/ReportsView.vue'),
    meta: { title: '匹配报告' },
  },
  {
    path: '/reports/:applicationId',
    name: 'report-detail',
    component: () => import('@/views/ReportDetailView.vue'),
    meta: { title: '匹配报告详情', activeNav: '/reports' },
  },
  {
    path: '/screenings/:applicationId/report',
    name: 'screening-report',
    component: () => import('@/views/ReportDetailView.vue'),
    meta: { title: '匹配报告详情', activeNav: '/reports' },
  },
  {
    path: '/question-sets',
    name: 'question-sets',
    component: () => import('@/views/QuestionSetsView.vue'),
    meta: { title: '题单' },
  },
  {
    path: '/question-sets/:applicationId',
    name: 'question-set-detail',
    component: () => import('@/views/QuestionSetDetailView.vue'),
    meta: { title: '题单详情', activeNav: '/question-sets' },
  },
  {
    path: '/interviews',
    name: 'interviews',
    component: () => import('@/views/InterviewsView.vue'),
    meta: { title: '面试间' },
  },
  {
    path: '/interviews/:interviewId',
    name: 'interview-room',
    component: () => import('@/views/InterviewRoomView.vue'),
    meta: { title: '面试间', activeNav: '/interviews' },
  },
  {
    path: '/final-reports',
    name: 'final-reports',
    component: () => import('@/views/FinalReportsView.vue'),
    meta: { title: '终评报告' },
  },
  {
    path: '/interviews/:interviewId/report',
    name: 'interview-report',
    component: () => import('@/views/InterviewReportView.vue'),
    meta: { title: '终评报告', activeNav: '/final-reports' },
  },
  {
    path: '/:pathMatch(.*)*',
    name: 'not-found',
    component: () => import('@/views/NotFoundView.vue'),
    meta: { title: '页面不存在' },
  },
]

export const router = createRouter({
  history: createWebHistory(),
  routes,
  scrollBehavior(to, _from, savedPosition) {
    if (savedPosition) return savedPosition
    if (to.hash) return { el: to.hash, behavior: 'smooth' }
    return { top: 0 }
  },
})

router.afterEach((to) => {
  const title = to.meta.title as string | undefined
  document.title = title ? `${title} · 识才 AI 招聘决策台` : '识才 · AI 招聘决策台'
})

export default router
