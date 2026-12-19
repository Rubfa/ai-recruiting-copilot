<script setup lang="ts">
/** 切片施工占位组件：仅用于切片 A 骨架联调，后续切片由真实页面替换。 */
import PageHeader from '@/components/PageHeader.vue'
import StatePanel from '@/components/StatePanel.vue'

defineProps<{
  eyebrow: string
  title: string
  description: string
}>()
</script>

<template>
  <div class="page">
    <PageHeader :eyebrow="eyebrow" :title="title" :description="description" />
    <StatePanel
      variant="info"
      title="页面骨架已就绪"
      description="API 客户端、统一状态与布局已接通，该页面的业务视图将在后续切片接入。"
    />
  </div>
</template>
