<script setup lang="ts">
import { onMounted, ref } from 'vue';

import { Page } from '@vben/common-ui';
import { VbenTiptapPreview } from '@vben/plugins/tiptap';

import { useRouter } from 'vue-router';

import {
  Button,
  Card,
  Descriptions,
  DescriptionsItem,
  Drawer,
  Empty,
  Input,
  Popconfirm,
  Select,
  Space,
  Tag,
  message,
} from 'ant-design-vue';

import { useVbenVxeGrid, type VxeGridProps } from '#/adapter/vxe-table';

import {
  deleteSupportCaseApi,
  getSupportCaseFiltersApi,
  listSupportCasesApi,
  type SupportCase,
} from '#/api';
import { openDownload } from '#/api/download';

defineOptions({ name: 'XibmcSupportQuery' });

const router = useRouter();

const keyword = ref('');
const machineModel = ref('');
const osVersion = ref('');
const modelOptions = ref<{ label: string; value: string }[]>([]);
const osOptions = ref<{ label: string; value: string }[]>([]);
const loading = ref(false);
const total = ref(0);
const detail = ref<SupportCase | null>(null);
const detailOpen = ref(false);

const gridOptions: VxeGridProps<SupportCase> = {
  columns: [
    { field: 'machine_model', title: '机型', minWidth: 180, slots: { default: 'model' } },
    { field: 'os_version', title: '系统版本', minWidth: 130, slots: { default: 'os' } },
    { field: 'fault_cause', title: '故障原因', minWidth: 240, slots: { default: 'cause' } },
    { field: 'log_text', title: '日志', minWidth: 200, slots: { default: 'log' } },
    { field: 'resolution', title: '解决', minWidth: 200, slots: { default: 'fix' } },
    { field: 'updated_at', title: '更新时间', minWidth: 170 },
    { field: 'actions', title: '操作', minWidth: 150, fixed: 'right', slots: { default: 'actions' } },
  ],
  keepSource: true,
  pagerConfig: { enabled: false },
  height: 'auto',
};

const [Grid, gridApi] = useVbenVxeGrid<SupportCase>({ gridOptions });

/** 长文本在表格里截断显示，全文进详情抽屉。 */
function clip(text: string, max = 60): string {
  const value = (text || '').replace(/<[^>]+>/g, ' ').replace(/\s+/g, ' ').trim();
  return value.length > max ? `${value.slice(0, max)}…` : value;
}

async function loadFilters() {
  try {
    const data = await getSupportCaseFiltersApi();
    modelOptions.value = data.machine_model.map((v) => ({ label: v, value: v }));
    osOptions.value = data.os_version.map((v) => ({ label: v, value: v }));
  } catch {
    /* 拦截器已提示 */
  }
}

async function loadCases() {
  loading.value = true;
  try {
    const data = await listSupportCasesApi({
      keyword: keyword.value.trim() || undefined,
      machine_model: machineModel.value || undefined,
      os_version: osVersion.value || undefined,
      limit: 500,
    });
    total.value = data.total;
    gridApi.grid?.loadData(data.items);
  } catch {
    /* 拦截器已提示 */
  } finally {
    loading.value = false;
  }
}

function reset() {
  keyword.value = '';
  machineModel.value = '';
  osVersion.value = '';
  loadCases();
}

async function showDetail(row: SupportCase) {
  detailOpen.value = true;
  detail.value = row;
}

function editCase(row: SupportCase) {
  router.push(`/xibmc/support/entry?id=${encodeURIComponent(row.id)}`);
}

async function removeCase(row: SupportCase) {
  try {
    await deleteSupportCaseApi(row.id);
    message.success('案例已删除');
    detailOpen.value = false;
    await loadCases();
    await loadFilters();
  } catch {
    /* 拦截器已提示 */
  }
}

onMounted(async () => {
  await loadFilters();
  await loadCases();
});
</script>

<template>
  <Page
    description="售后技术支持案例库：按关键字（日志 / 机型 / 系统版本 / 故障原因 / 解决）检索，可按机型与系统版本筛选。"
    title="案例查询"
  >
    <template #extra>
      <Space wrap>
        <Button :loading="loading" @click="loadCases">刷新</Button>
        <Button type="primary" @click="router.push('/xibmc/support/entry')">
          录入案例
        </Button>
      </Space>
    </template>

    <Card size="small" :title="`案例库（共 ${total} 条）`">
      <template #extra>
        <Space wrap>
          <Input.Search
            v-model:value="keyword"
            allow-clear
            placeholder="关键字：日志 / 机型 / 系统版本 / 故障原因 / 解决"
            style="width: 360px"
            @search="loadCases"
          />
          <Select
            v-model:value="machineModel"
            class="!w-52"
            :options="[{ label: '全部机型', value: '' }, ...modelOptions]"
            placeholder="机型"
            size="small"
            @change="loadCases"
          />
          <Select
            v-model:value="osVersion"
            class="!w-44"
            :options="[{ label: '全部系统版本', value: '' }, ...osOptions]"
            placeholder="系统版本"
            size="small"
            @change="loadCases"
          />
          <Button size="small" @click="reset">重置</Button>
        </Space>
      </template>

      <div v-if="!loading && total === 0" class="py-12">
        <Empty description="还没有案例，点右上角「录入案例」添加" />
      </div>
      <Grid v-else @cell-click="({ row }: { row: SupportCase }) => showDetail(row)">
        <template #model="{ row }">
          <span>{{ row.machine_model || '—' }}</span>
        </template>
        <template #os="{ row }">
          <Tag v-if="row.os_version" color="blue">{{ row.os_version }}</Tag>
          <span v-else>—</span>
        </template>
        <template #cause="{ row }">
          <span :title="row.fault_cause">{{ clip(row.fault_cause, 50) }}</span>
        </template>
        <template #log="{ row }">
          <span :title="row.log_text">{{ clip(row.log_text, 40) || '—' }}</span>
        </template>
        <template #fix="{ row }">
          <span :title="row.resolution">{{ clip(row.resolution, 50) }}</span>
        </template>
        <template #actions="{ row }">
          <Space>
            <Button size="small" type="link" @click.stop="editCase(row)">编辑</Button>
            <Popconfirm
              title="删除后不可恢复，确定删除这条案例？"
              @confirm="removeCase(row)"
            >
              <Button danger size="small" type="link" @click.stop>删除</Button>
            </Popconfirm>
          </Space>
        </template>
      </Grid>
    </Card>

    <Drawer
      v-model:open="detailOpen"
      :title="detail ? `案例详情` : '案例详情'"
      placement="right"
      width="720px"
    >
      <div v-if="!detail" class="py-10">
        <Empty description="加载中…" />
      </div>
      <div v-else class="flex flex-col gap-4">
        <Descriptions bordered :column="2" size="small">
          <DescriptionsItem label="机型">{{ detail.machine_model || '—' }}</DescriptionsItem>
          <DescriptionsItem label="系统版本">{{ detail.os_version || '—' }}</DescriptionsItem>
          <DescriptionsItem label="录入时间">{{ detail.created_at }}</DescriptionsItem>
          <DescriptionsItem label="更新时间">{{ detail.updated_at }}</DescriptionsItem>
        </Descriptions>

        <Card size="small" title="日志">
          <pre class="max-h-64 overflow-auto whitespace-pre-wrap break-all text-xs">{{ detail.log_text }}</pre>
        </Card>
        <Card size="small" title="故障原因">
          <div class="whitespace-pre-wrap break-all text-sm">{{ detail.fault_cause }}</div>
        </Card>
        <Card size="small" title="解决">
          <VbenTiptapPreview :content="detail.resolution" class="text-sm" />
        </Card>

        <Card v-if="detail.attachments?.length" size="small" title="Word 附件">
          <div class="flex flex-col gap-2">
            <div v-for="item in detail.attachments" :key="item.path" class="flex items-center gap-2">
              <span class="flex-1 truncate text-sm">{{ item.name }}</span>
              <span class="text-xs text-gray-400">{{ (item.size / 1024).toFixed(1) }} KB</span>
              <Button size="small" type="link" @click="openDownload(item.url)">下载</Button>
            </div>
          </div>
        </Card>

        <Space>
          <Button type="primary" @click="editCase(detail)">编辑这条</Button>
          <Button @click="detailOpen = false">关闭</Button>
        </Space>
      </div>
    </Drawer>
  </Page>
</template>
