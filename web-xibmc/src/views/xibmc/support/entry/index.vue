<script setup lang="ts">
import { onMounted, reactive, ref } from 'vue';

import { Page } from '@vben/common-ui';
import { VbenTiptap } from '@vben/plugins/tiptap';

import { useRoute, useRouter } from 'vue-router';

import {
  Alert,
  AutoComplete,
  Button,
  Card,
  Form,
  FormItem,
  Space,
  Spin,
  Textarea,
  message,
} from 'ant-design-vue';

import {
  createSupportCaseApi,
  getSupportCaseApi,
  getSupportCaseFiltersApi,
  uploadSupportAttachmentsApi,
  uploadSupportImageApi,
  updateSupportCaseApi,
} from '#/api';

defineOptions({ name: 'XibmcSupportEntry' });

const route = useRoute();
const router = useRouter();

/** 编辑模式：/xibmc/support/entry?id=xxx */
const caseId = ref('');
const isEdit = ref(false);
const loading = ref(false);
const saving = ref(false);
const pendingFiles = ref<File[]>([]);
const uploading = ref(false);

const form = reactive({
  log_text: '',
  machine_model: '',
  os_version: '',
  fault_cause: '',
  resolution: '',
});

const modelOptions = ref<{ value: string }[]>([]);
const osOptions = ref<{ value: string }[]>([]);

const LIMITS = {
  log_text: 200_000,
  fault_cause: 20_000,
  resolution: 200_000,
  machine_model: 120,
  os_version: 120,
};

async function loadFilters() {
  try {
    const data = await getSupportCaseFiltersApi();
    modelOptions.value = data.machine_model.map((v) => ({ value: v }));
    osOptions.value = data.os_version.map((v) => ({ value: v }));
  } catch {
    /* 拦截器已提示 */
  }
}

async function loadCase(id: string) {
  loading.value = true;
  try {
    const item = await getSupportCaseApi(id);
    form.log_text = item.log_text;
    form.machine_model = item.machine_model;
    form.os_version = item.os_version;
    form.fault_cause = item.fault_cause;
    form.resolution = item.resolution;
    pendingFiles.value = [];
  } catch {
    message.error('读取案例失败，返回查询页');
    router.push('/xibmc/support/query');
  } finally {
    loading.value = false;
  }
}

function validate(): boolean {
  if (!form.log_text.trim()) {
    message.error('日志不能为空');
    return false;
  }
  if (!form.fault_cause.trim()) {
    message.error('故障原因不能为空');
    return false;
  }
  if (!form.resolution.replace(/<[^>]+>/g, '').trim()) {
    message.error('解决不能为空');
    return false;
  }
  for (const [key, limit] of Object.entries(LIMITS)) {
    const value = String((form as Record<string, string>)[key] ?? '');
    if (value.length > limit) {
      message.error(`${key} 超过长度上限（${limit} 字符）`);
      return false;
    }
  }
  return true;
}

async function submit() {
  if (!validate()) return;
  saving.value = true;
  try {
    let savedId = caseId.value;
    const payload = {
      log_text: form.log_text,
      machine_model: form.machine_model,
      os_version: form.os_version,
      fault_cause: form.fault_cause,
      resolution: form.resolution,
    };
    if (isEdit.value && caseId.value) {
      const updated = await updateSupportCaseApi(caseId.value, payload);
      savedId = updated.id;
      message.success('案例已更新');
    } else {
      const created = await createSupportCaseApi(payload);
      savedId = created.id;
      message.success('案例已录入');
      // 连续录入：只清空内容，留在本页
      form.log_text = '';
      form.fault_cause = '';
      form.resolution = '';
    }
    if (pendingFiles.value.length && savedId) {
      uploading.value = true;
      try {
        await uploadSupportAttachmentsApi(savedId, pendingFiles.value);
        message.success('Word 附件已上传');
        pendingFiles.value = [];
      } finally {
        uploading.value = false;
      }
    }
    if (isEdit.value) router.push('/xibmc/support/query');
  } catch {
    /* 拦截器已提示 */
  } finally {
    saving.value = false;
  }
}

function reset() {
  form.log_text = '';
  form.machine_model = '';
  form.os_version = '';
  form.fault_cause = '';
  form.resolution = '';
  pendingFiles.value = [];
}

onMounted(async () => {
  await loadFilters();
  const id = String(route.query.id || '').trim();
  if (id) {
    caseId.value = id;
    isEdit.value = true;
    await loadCase(id);
  }
});
</script>

<template>
  <Page
    :description="isEdit
      ? '修改已有案例：日志 / 机型 / 系统版本 / 故障原因 / 解决。'
      : '录入售后技术支持案例：日志 / 机型 / 系统版本 / 故障原因 / 解决。录入后可在「案例查询」里检索。'"
    :title="isEdit ? '编辑案例' : '案例录入'"
  >
    <template #extra>
      <Space wrap>
        <Button @click="router.push('/xibmc/support/query')">返回查询</Button>
      </Space>
    </template>

    <Card size="small" :title="isEdit ? `编辑案例 ${caseId}` : '新案例'">
      <Spin v-if="loading" />
      <Form v-else layout="vertical" style="max-width: 960px">
        <Alert
          class="mb-4"
          show-icon
          type="info"
          message="日志、故障原因、解决为必填；机型与系统版本可留空。机型 / 系统版本支持从已有值里选，也可以直接输新的。"
        />

        <FormItem label="日志" required>
          <Textarea
            v-model:value="form.log_text"
            :rows="10"
            placeholder="粘贴原始日志 / 报错信息，例如 dmesg、systemctl status、安装器报错…"
          />
        </FormItem>

        <div class="grid grid-cols-1 gap-4 md:grid-cols-2">
          <FormItem label="机型">
            <AutoComplete
              v-model:value="form.machine_model"
              :options="modelOptions"
              allow-clear
              placeholder="如 Lenovo ThinkSystem SR650 V3"
            />
          </FormItem>
          <FormItem label="系统版本">
            <AutoComplete
              v-model:value="form.os_version"
              :options="osOptions"
              allow-clear
              placeholder="如 Ubuntu 24.04 / Windows Server 2022"
            />
          </FormItem>
        </div>

        <FormItem label="故障原因" required>
          <Textarea
            v-model:value="form.fault_cause"
            :rows="4"
            placeholder="定位到的根因，一句话说清"
          />
        </FormItem>

        <FormItem label="解决" required>
          <VbenTiptap
            v-model="form.resolution"
            :image-upload="{
              accept: 'image/*',
              maxSize: 8 * 1024 * 1024,
              upload: uploadSupportImageApi,
            }"
            :max-height="520"
            :min-height="280"
            placeholder="处理步骤 / 命令 / 规避办法，支持直接粘贴图片"
          />
        </FormItem>

        <FormItem label="Word 附件">
          <input
            accept=".doc,.docx"
            multiple
            type="file"
            @change="(e) => {
              const files = Array.from((e.target as HTMLInputElement).files ?? []);
              pendingFiles = [...pendingFiles, ...files];
            }"
          />
          <div v-if="pendingFiles.length" class="mt-2 flex flex-col gap-1 text-xs text-gray-500">
            <div v-for="(file, index) in pendingFiles" :key="`${file.name}-${index}`" class="flex items-center gap-2">
              <span class="flex-1">{{ file.name }}</span>
              <Button size="small" type="link" @click="pendingFiles.splice(index, 1)">移除</Button>
            </div>
          </div>
        </FormItem>

        <FormItem>
          <Space>
            <Button :loading="saving" html-type="submit" type="primary" @click="submit">
              {{ isEdit ? '保存修改' : '提交录入' }}
            </Button>
            <Button @click="reset">清空</Button>
            <Button v-if="!isEdit" type="link" @click="router.push('/xibmc/support/query')">
              去查询
            </Button>
          </Space>
        </FormItem>
      </Form>
    </Card>
  </Page>
</template>
