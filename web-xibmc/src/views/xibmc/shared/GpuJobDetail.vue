<script setup lang="ts">
import { computed, ref } from 'vue';

import { Alert, Button, Card, Modal, Progress, Table, Tag } from 'ant-design-vue';

import type { GpuJob } from '#/api';

interface Props {
  job: GpuJob | null;
}

const props = defineProps<Props>();
const stepErrorOpen = ref(false);
const stepErrorTitle = ref('');
const stepErrorDetail = ref('');

function showStepError(step: any) {
  stepErrorTitle.value = `${installStepTitle(step)} · 错误详情`;
  stepErrorDetail.value = stepDetail(step);
  stepErrorOpen.value = true;
}

function stepDetail(step: any) {
  const sections: string[] = [];
  if (step.error) sections.push(`错误信息：\n${step.error}`);
  if (step.warning) sections.push(`检查提示：\n${step.warning}`);
  if (step.version) sections.push(`版本：${step.version}`);
  if (step.output) sections.push(`执行输出：\n${step.output}`);
  return sections.join('\n\n') || '该步骤已执行完成，暂无更多详细信息。';
}

const statusMeta: Record<string, { label: string; color: string }> = {
  pending: { label: '等待中', color: 'processing' },
  running: { label: '运行中', color: 'processing' },
  done: { label: '已完成', color: 'success' },
  failed: { label: '失败', color: 'error' },
  stopped: { label: '已停止', color: 'warning' },
  paused: { label: '已暂停', color: 'warning' },
  warning: { label: '需检查', color: 'error' },
};

function formatTime(value?: number | string) {
  if (!value) return '-';
  const date = new Date(typeof value === 'number' ? value * 1000 : value);
  return date.toLocaleString('zh-CN', { hour12: false });
}

function installStepTitle(step: any) {
  if (step?.key === 'connect') return '连接服务器';
  return step?.title || step?.key || '安装步骤';
}

function installStepStatus(step: any) {
  if (step?.status === 'done') return '已完成';
  if (step?.status === 'failed') return '失败';
  if (step?.status === 'warning') return '需检查';
  if (step?.status === 'paused') return '已暂停';
  if (step?.status === 'running') {
    if (step.key === 'prepare_packages') {
      if (step.upload_progress?.status === 'uploading') return '上传中';
      if (step.download_progress?.status === 'downloading') return '下载中';
      return '准备中';
    }
    if (step.key === 'connect') return '连接服务器';
    if (step.key === 'source_upload') return '上传中';
    if (step.key === 'compile') return '正在编译';
    return '执行中';
  }
  if (step?.status === 'skipped') return '已跳过';
  return '等待中';
}

function packageComponentLabel(component?: string) {
  return ({ firmware: '固件', driver: '驱动', cann: 'CANN', cuda: 'CUDA' } as Record<string, string>)[component || ''] || component || '安装包';
}

function packageProgressEntries(step: any): any[] {
  const entries = step?.package_progress;
  if (entries && typeof entries === 'object' && Object.keys(entries).length) return Object.values(entries);
  if (step?.download_progress || step?.upload_progress) {
    return [{
      file: step.download_progress?.file || step.upload_progress?.file || '',
      component: step.download_progress?.component || step.upload_progress?.component,
      download_progress: step.download_progress,
      upload_progress: step.upload_progress,
    }];
  }
  return [];
}

function legacyAscendPackageProgress(logs: any): Record<string, any> {
  const entries: Record<string, any> = {};
  const lines = Array.isArray(logs) ? logs.map(String) : [];
  const start = lines.findIndex((line) => line.includes('开始执行：获取固件与驱动'));
  const end = lines.findIndex((line, index) => index > start && line.includes('开始执行：'));
  const relevant = start >= 0 ? lines.slice(start, end >= 0 ? end : undefined) : lines;
  const ensure = (file: string, component = '') => {
    const key = file || component;
    const inferred = component || (/firmware/i.test(file) ? 'firmware' : /driver/i.test(file) ? 'driver' : /cann/i.test(file) ? 'cann' : '');
    return entries[key] ||= { file, component: inferred };
  };
  for (const line of relevant) {
    let match = line.match(/本地(.+?)安装包已存在，无需下载：(.+)$/);
    if (match) {
      const entry = ensure(match[2] || '', match[1] || '');
      entry.download_progress = { file: match[2], component: match[1], status: 'done', percent: 100, total: 0 };
      continue;
    }
    match = line.match(/(.+?)安装包下载完成：(.+)$/);
    if (match) {
      const entry = ensure(match[2] || '', match[1] || '');
      entry.download_progress = { file: match[2], component: match[1], status: 'done', percent: 100, total: 0 };
      continue;
    }
    match = line.match(/下载本地(.+?)安装包：(.+?)（(\d+)%）/);
    if (match) {
      const entry = ensure(match[2] || '', match[1] || '');
      entry.download_progress = { file: match[2], component: match[1], status: 'downloading', percent: Number(match[3]), total: 0 };
      continue;
    }
    match = line.match(/文件已存在且 SHA-256 一致，跳过上传：(.+)$/);
    if (match) {
      const entry = ensure(match[1] || '');
      entry.upload_progress = { file: match[1], component: entry.component, status: 'skipped', percent: 100, total: 0 };
      continue;
    }
    match = line.match(/安装包上传完成，SHA-256 校验一致：(.+)$/);
    if (match) {
      const entry = ensure(match[1] || '');
      entry.upload_progress = { file: match[1], component: entry.component, status: 'done', percent: 100, total: 0 };
      continue;
    }
    match = line.match(/开始上传安装包文件：(.+?)（/);
    if (match) {
      const entry = ensure(match[1] || '');
      entry.upload_progress = { file: match[1], component: entry.component, status: 'uploading', percent: 0, total: 0 };
      continue;
    }
    match = line.match(/上传安装包文件：(.+?) .*?（(\d+)%）/);
    if (match) {
      const entry = ensure(match[1] || '');
      entry.upload_progress = { file: match[1], component: entry.component, status: 'uploading', percent: Number(match[2]), total: 0 };
    }
  }
  for (const entry of Object.values(entries)) {
    if (entry.upload_progress && !entry.download_progress) {
      entry.download_progress = { file: entry.file, component: entry.component, status: 'done', percent: 100, total: 0 };
    }
  }
  return entries;
}

function normalizeInstallStepDisplay(items: any[], vendor: string) {
  const result = items.map((step) => ({ ...step }));
  if (vendor === 'ascend' && !result.some((step) => ['prepare_packages', 'fetch_packages'].includes(step.key))) {
    const cannStep = result.find((step) => step.key === 'install_cann');
    if (cannStep) {
      const packageProgress: Record<string, any> = { ...(cannStep.package_progress || {}) };
      for (const phase of ['download_progress', 'upload_progress']) {
        const state = cannStep[phase];
        if (!state?.file) continue;
        const entry = packageProgress[state.file] ||= { file: state.file, component: state.component || 'cann' };
        entry[phase] = state;
      }
      if (Object.keys(packageProgress).length) {
        const states = Object.values(packageProgress).flatMap((entry: any) => [entry.download_progress?.status, entry.upload_progress?.status]);
        const status = states.some((state) => ['uploading', 'downloading'].includes(state))
          ? 'running'
          : states.some((state) => ['done', 'skipped'].includes(state))
            ? 'done'
            : 'pending';
        result.unshift({ key: 'prepare_packages', title: '安装文件进度', status, package_progress: packageProgress });
        delete cannStep.package_progress;
        delete cannStep.download_progress;
        delete cannStep.upload_progress;
      }
    }
  }
  const order: Record<string, number> = {
    prepare_packages: 0,
    fetch_packages: 0,
    connect: 1,
    install_driver_dependencies: 1,
    install_dependencies: 1,
    configure_user: 2,
    driver: 3,
    cuda: 3,
    install_driver: 3,
    install_cann: 3,
    verify: 4,
    verify_driver: 4,
    verify_cann: 4,
  };
  const titles: Record<string, string> = {
    prepare_packages: '安装文件进度',
    fetch_packages: '安装文件进度',
    connect: '环境依赖',
    install_driver_dependencies: '安装依赖环境',
    install_dependencies: '安装依赖环境',
    configure_user: '配置用户属组',
    driver: '安装过程',
    cuda: '安装过程',
    install_driver: '安装过程',
    install_cann: '安装过程',
    verify: '安装后验证',
    verify_driver: '安装后验证',
    verify_cann: '安装后验证',
  };
  return result
    .map((step) => ({ ...step, title: titles[step.key] || step.title }))
    .sort((left, right) => (order[left.key] ?? 9) - (order[right.key] ?? 9));
}

const steps = computed<any[]>(() => {
  let items: any[] = (props.job?.steps ?? []).map((step: any) => ({ ...step }));
  const components = props.job?.components;
  const vendor = props.job?.vendor || props.job?.profile?.vendor;
  if (props.job?.kind === 'install' && vendor === 'ascend') {
    const fetchStep = items.find((step) => step.key === 'fetch_packages');
    const installStep = items.find((step) => step.key === 'install_driver');
    if (fetchStep) {
      const merged: Record<string, any> = {
        ...legacyAscendPackageProgress(props.job?.logs),
        ...(fetchStep.package_progress || {}),
        ...(installStep?.package_progress || {}),
      };
      const mergeSingle = (state: any, phase: string) => {
        if (!state?.file) return;
        const entry = merged[state.file] ||= { file: state.file, component: state.component || '' };
        entry[phase] = state;
      };
      for (const phase of ['download_progress', 'upload_progress']) {
        mergeSingle(fetchStep[phase], phase);
        mergeSingle(installStep?.[phase], phase);
        mergeSingle((props.job as any)?.[phase], phase);
      }
      for (const entry of Object.values(merged)) {
        if (entry.upload_progress && !entry.download_progress) {
          entry.download_progress = {
            file: entry.upload_progress.file || entry.file || '',
            component: entry.component,
            status: 'done',
            percent: 100,
            downloaded: entry.upload_progress.uploaded ?? entry.upload_progress.total ?? 0,
            total: entry.upload_progress.total ?? 0,
          };
        }
      }
      if (Object.keys(merged).length) fetchStep.package_progress = merged;
      if (installStep) {
        delete installStep.download_progress;
        delete installStep.upload_progress;
        delete installStep.package_progress;
      }
    }
    return normalizeInstallStepDisplay(items, 'ascend');
  }
  if (props.job?.kind !== 'install' || vendor === 'ascend' || !Array.isArray(components) || !components.length) return items;
  const selected = new Set(components);
  items = items.filter((step) => !['driver', 'cuda'].includes(step.key) || selected.has(step.key));
  let prepareStep = items.find((step) => step.key === 'prepare_packages');
  if (!prepareStep) {
    const progress: Record<string, any> = {};
    for (const phase of ['download_progress', 'upload_progress']) {
      progress[phase] = items.find((step) => ['driver', 'cuda'].includes(step.key) && step[phase])?.[phase]
        || (props.job as any)?.[phase];
    }
    const progressStates = [progress.download_progress?.status, progress.upload_progress?.status];
    const installStarted = items.some((step) => selected.has(step.key) && ['running', 'done', 'failed', 'paused'].includes(step.status));
    const status = props.job?.status === 'done'
      ? 'done'
      : progressStates.some((state) => ['uploading', 'downloading'].includes(state))
        ? 'running'
        : progressStates.some((state) => ['done', 'skipped'].includes(state)) && installStarted
          ? 'done'
          : 'pending';
    prepareStep = { key: 'prepare_packages', title: '安装文件进度', status, ...progress };
    const insertAt = items.findIndex((step) => step.key === 'connect') + 1;
    items.splice(insertAt > 0 ? insertAt : 0, 0, prepareStep);
  }
  prepareStep.title = '安装文件进度';
  for (const phase of ['download_progress', 'upload_progress']) {
    if (!prepareStep[phase]) {
      prepareStep[phase] = items.find((step) => ['driver', 'cuda'].includes(step.key) && step[phase])?.[phase]
        || (props.job as any)?.[phase];
    }
    for (const step of items) {
      if (['driver', 'cuda'].includes(step.key)) delete step[phase];
    }
  }
  return normalizeInstallStepDisplay(items.map((step) => {
    if (step.key !== 'verify') return step;
    const title = selected.size === 1 && selected.has('driver')
      ? '验证 NVIDIA 驱动并记录版本'
      : selected.size === 1 && selected.has('cuda')
        ? '验证 nvcc 并记录版本'
        : step.title;
    return { ...step, title };
  }), 'nvidia');
});

const currentStep = computed<any | null>(() => {
  return steps.value.find((step) => step.key === (props.job as any)?.current_step)
    || steps.value.find((step) => step.status === 'running')
    || steps.value.find((step) => step.status === 'failed')
    || null;
});

const currentStepTitle = computed(() => {
  if (currentStep.value) {
    const title = installStepTitle(currentStep.value);
    return currentStep.value.status === 'paused' ? `已暂停：${title}` : title;
  }
  if (props.job?.status === 'done') return '已完成';
  if (props.job?.status === 'failed') return '执行失败';
  return '等待开始';
});

const doneCount = computed(() => steps.value.filter((step) => ['done', 'warning'].includes(step.status)).length);
const warningStep = computed(() => steps.value.find((step) => step.status === 'warning') || null);
</script>

<template>
  <div>
    <Alert
      v-if="job?.status === 'paused'"
      class="mb-3"
      type="warning"
      show-icon
      message="任务已暂停，可继续执行"
    />
    <Alert
      v-else-if="warningStep"
      class="mb-3"
      type="warning"
      show-icon
      :message="warningStep.warning"
      :description="warningStep.version ? `驱动版本：${warningStep.version}` : ''"
    />

    <Card v-if="steps.length" size="small" class="mb-3" :title="`${job?.name || 'GPU 安装任务'} · 执行进度`">
      <div class="mb-3 flex flex-wrap items-center gap-3 text-xs text-gray-600 dark:text-gray-300">
        <span>当前步骤：<strong>{{ currentStepTitle }}</strong></span>
        <span>已执行 {{ doneCount }}/{{ steps.length }} 步</span>
        <Progress :percent="job?.progress || 0" class="w-56" size="small" />
        <span>{{ job?.progress || 0 }}%</span>
      </div>
      <Table
        row-key="key"
        size="small"
        :pagination="false"
        :data-source="steps"
        :row-class-name="(record: any) => record.status === 'done' ? 'bg-green-50 dark:bg-green-950/30' : record.status === 'failed' || record.status === 'warning' ? 'bg-red-50 dark:bg-red-950/30' : record.status === 'paused' ? 'bg-orange-50 dark:bg-orange-950/30' : ''"
        :columns="[
          { title: '安装步骤', dataIndex: 'title' },
          { title: '状态', dataIndex: 'status' },
          { title: '下载 / 上传进度', dataIndex: 'package_progress' },
        ]"
      >
        <template #bodyCell="{ column, record }">
          <template v-if="column.dataIndex === 'title'">
            <span :class="record.status === 'done' ? 'font-medium text-green-700 dark:text-green-400' : record.status === 'failed' || record.status === 'warning' ? 'font-medium text-red-700 dark:text-red-400' : ''">{{ installStepTitle(record) }}</span>
          </template>
          <template v-else-if="column.dataIndex === 'status'">
            <span v-if="record.status === 'warning'" class="inline-flex items-center gap-1 font-medium text-red-600">
              <svg class="h-4 w-4 shrink-0" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true">
                <path d="M10.29 3.86 1.82 18a2 2 0 0 0 1.71 3h16.94a2 2 0 0 0 1.71-3L13.71 3.86a2 2 0 0 0-3.42 0Z" />
                <path d="M12 9v4" />
                <path d="M12 17h.01" />
              </svg>
              <span>需检查</span>
            </span>
            <Tag v-else :color="record.status === 'done' ? 'success' : record.status === 'failed' ? 'error' : record.status === 'paused' ? 'warning' : record.status === 'running' ? 'processing' : 'default'">{{ installStepStatus(record) }}</Tag>
            <Button v-if="['done', 'failed', 'warning', 'skipped'].includes(record.status)" type="link" size="small" aria-label="查看详细信息" title="查看详细信息" @click="showStepError(record)">
              <svg class="h-4 w-4" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true">
                <path d="M2.062 12.348a1 1 0 0 1 0-.696 10.75 10.75 0 0 1 19.876 0 1 1 0 0 1 0 .696 10.75 10.75 0 0 1-19.876 0Z" />
                <circle cx="12" cy="12" r="3" />
              </svg>
              详情
            </Button>
          </template>
          <template v-else-if="column.dataIndex === 'package_progress'">
            <div v-if="packageProgressEntries(record).length" class="min-w-48 space-y-2 text-xs">
              <div v-for="entry in packageProgressEntries(record)" :key="entry.file" class="space-y-1 rounded border border-gray-100 p-2 dark:border-gray-700">
                <div class="flex items-center gap-2">
                  <span class="shrink-0 font-medium text-gray-600 dark:text-gray-300">{{ packageComponentLabel(entry.component) }}</span>
                  <span class="truncate font-mono text-gray-400" :title="entry.file">{{ entry.file }}</span>
                </div>
                <div v-if="entry.download_progress" class="flex items-center gap-2">
                  <span class="shrink-0 text-blue-600">下载</span>
                  <Progress :percent="entry.download_progress.percent || 0" size="small" class="w-24" />
                  <span class="shrink-0">{{ entry.download_progress.percent || 0 }}%</span>
                </div>
                <div v-if="entry.upload_progress" class="flex items-center gap-2">
                  <span class="shrink-0 text-orange-600">{{ entry.upload_progress.status === 'skipped' ? '跳过' : '上传' }}</span>
                  <Progress :percent="entry.upload_progress.percent || 0" size="small" class="w-24" />
                  <span class="shrink-0">{{ entry.upload_progress.percent || 0 }}%</span>
                </div>
              </div>
            </div>
            <span v-else class="text-gray-400">-</span>
          </template>
        </template>
      </Table>
    </Card>

    <Card size="small" class="mb-3" title="任务结果">
      <div class="grid grid-cols-2 gap-2 text-xs md:grid-cols-4">
        <div>状态：<strong :class="job?.status === 'done' ? 'text-green-600' : job?.status === 'failed' ? 'text-red-600' : 'text-blue-600'">{{ statusMeta[job?.status || '']?.label || job?.status || '-' }}</strong></div>
        <div>进度：{{ job?.progress || 0 }}%</div>
        <div>开始时间：{{ formatTime(job?.created_at) }}</div>
        <div>结束时间：{{ formatTime(job?.finished_at) }}</div>
      </div>
      <div v-if="job?.error" class="mt-2 whitespace-pre-wrap break-words rounded bg-red-50 p-2 text-xs text-red-600 dark:bg-red-950/30">{{ job.error }}</div>
    </Card>

    <div class="mb-2 font-medium">执行过程日志</div>
    <pre class="max-h-[65vh] min-h-48 overflow-auto rounded bg-[#1e1e1e] p-3 font-mono text-xs leading-5 text-[#d4d4d4]"><span v-for="(line, index) in job?.logs || []" :key="index" class="block whitespace-pre-wrap">{{ line }}</span><span v-if="!job?.logs?.length" class="text-gray-500">暂无执行日志</span></pre>
  </div>
  <Modal v-model:open="stepErrorOpen" :title="stepErrorTitle" width="800px" :footer="null">
    <pre class="max-h-[60vh] overflow-auto whitespace-pre-wrap break-words rounded bg-red-50 p-3 font-mono text-xs leading-5 text-red-600 dark:bg-red-950/30">{{ stepErrorDetail }}</pre>
  </Modal>
</template>
