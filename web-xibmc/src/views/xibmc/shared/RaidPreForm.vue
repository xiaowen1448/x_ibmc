<script setup lang="ts">
import { ref } from 'vue';

import { Button, Input, Select, message } from 'ant-design-vue';

import { previewPlanRaidApi, previewRaidScriptApi } from '#/api/core/installPlans';

/**
 * RAID %pre 表单 + 预览（装机方案用）。
 * 与旧版「PXE 服务 → 安装镜像方案」里的 RAID 预览等价。
 */

export interface RaidModel {
  level: string;
  drives: string;
  hotspare: string;
  tool: string;
  write_cache: string;
}

const model = defineModel<RaidModel>({ required: true });

const LEVELS = ['raid0', 'raid1', 'raid5', 'raid6', 'raid10', 'raid50'];
const TOOLS = ['auto', 'storcli', 'perccli', 'arcconf', 'megacli', 'hpssacli'];

const preview = ref('');
const previewOpen = ref(false);
const loading = ref(false);

/** 收集成后端 raid.RaidPlan 认的规格 */
function collect(): Record<string, any> | null {
  const level = model.value.level;
  const drives = model.value.drives.trim();
  if (!level || !drives) return null;
  const out: Record<string, any> = {
    level,
    drives: drives.split(/[,\s;]+/).filter(Boolean),
    tool: model.value.tool || 'auto',
  };
  if (model.value.hotspare.trim()) out.hotspare = model.value.hotspare.trim();
  if (model.value.write_cache) out.write_cache = model.value.write_cache;
  return out;
}

/** 直接按当前表单预览（不依赖已保存的方案） */
async function previewLocal() {
  const spec = collect();
  if (!spec) {
    message.warning('请先填 RAID 级别与成员盘');
    return;
  }
  loading.value = true;
  try {
    const res = await previewRaidScriptApi(spec);
    preview.value = res.pre_script ?? '';
    previewOpen.value = true;
    if (res.errors?.length) message.warning(res.errors.join('；'));
  } catch {
    /* 拦截器已提示 */
  } finally {
    loading.value = false;
  }
}

/** 按已保存的方案 id 预览（用方案里存的规格） */
async function previewByPlan(planId: number) {
  loading.value = true;
  try {
    const res = await previewPlanRaidApi({ plan_id: planId });
    preview.value = res.pre_script ?? '';
    previewOpen.value = true;
    if (res.errors?.length) message.warning(res.errors.join('；'));
  } catch {
    /* 拦截器已提示 */
  } finally {
    loading.value = false;
  }
}

function load(spec: Record<string, any> | null) {
  model.value.level = spec?.level ?? '';
  model.value.drives = (spec?.drives ?? []).join(',');
  model.value.hotspare = spec?.hotspare ?? '';
  model.value.tool = spec?.tool ?? 'auto';
  model.value.write_cache = spec?.write_cache ?? '';
}

defineExpose({ collect, load, previewLocal, previewByPlan });
</script>

<template>
  <div class="flex flex-col gap-3">
    <div class="flex flex-wrap items-end gap-3">
      <div class="flex flex-col gap-1">
        <span class="text-xs text-gray-500">RAID 级别</span>
        <Select
          v-model:value="model.level"
          :options="LEVELS.map((v) => ({ label: v.toUpperCase(), value: v }))"
          class="!w-32"
        />
      </div>
      <div class="flex flex-col gap-1">
        <span class="text-xs text-gray-500">成员盘</span>
        <Input v-model:value="model.drives" class="!w-56" placeholder="0:0,0:1,0:2" />
        <span class="text-[11px] text-gray-400">格式：控制器:盘位，多个用逗号分隔</span>
      </div>
      <div class="flex flex-col gap-1">
        <span class="text-xs text-gray-500">热备盘</span>
        <Input v-model:value="model.hotspare" class="!w-40" placeholder="0:3" />
      </div>
      <div class="flex flex-col gap-1">
        <span class="text-xs text-gray-500">工具</span>
        <Select
          v-model:value="model.tool"
          :options="TOOLS.map((v) => ({ label: v, value: v }))"
          class="!w-32"
        />
      </div>
      <div class="flex flex-col gap-1">
        <span class="text-xs text-gray-500">写缓存</span>
        <Select
          v-model:value="model.write_cache"
          :options="[
            { label: '默认', value: '' },
            { label: 'WB', value: 'WB' },
            { label: 'WT', value: 'WT' },
          ]"
          class="!w-24"
        />
      </div>
      <Button :loading="loading" @click="previewLocal">预览 RAID 脚本</Button>
    </div>

    <div v-if="previewOpen">
      <div class="mb-1 flex items-center">
        <span class="text-xs text-gray-500">kickstart %pre 预览</span>
        <Button class="ml-auto" size="small" type="link" @click="previewOpen = false">关闭</Button>
      </div>
      <pre
        class="max-h-96 overflow-auto rounded-md bg-[#0f172a] p-3 text-xs leading-5 text-[#d4d4d4]"
      >{{ preview }}</pre>
    </div>
  </div>
</template>
