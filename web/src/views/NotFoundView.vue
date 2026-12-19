<script setup lang="ts">
/** 404 页面：明确返回入口，不留下死链或空白。 */
import { useRouter } from 'vue-router'
import { Back } from '@element-plus/icons-vue'
import PageHeader from '@/components/PageHeader.vue'
import StatePanel from '@/components/StatePanel.vue'

const router = useRouter()
</script>

<template>
  <div class="page page-narrow">
    <PageHeader eyebrow="404" title="页面不存在" description="该地址没有对应的页面，可能已移动或链接有误。" />
    <StatePanel variant="empty" title="找不到这个页面" description="返回工作台，或从左侧导航选择要去的模块。">
      <el-button type="primary" :icon="Back" @click="router.push('/jobs')">返回工作台</el-button>
    </StatePanel>
  </div>
</template>
