<script setup lang="ts">
import { ref } from 'vue';

import {
  Alert,
  Button,
  Card,
  Input,
  InputNumber,
  Space,
  message,
} from 'ant-design-vue';

import { tftpClientDownloadApi, tftpClientUploadApi } from '#/api';

const form = ref({
  host: '',
  port: 69,
  remote_file: '',
  local_file: '',
  blksize: 512,
  timeout: 3,
  retries: 5,
});
const busy = ref(false);
const result = ref<any>(null);

async function run(direction: 'download' | 'upload') {
  if (!form.value.host || !form.value.remote_file || !form.value.local_file) {
    message.warning('请填写主机、远端文件和本地文件');
    return;
  }
  busy.value = true;
  result.value = null;
  try {
    const res = direction === 'download'
      ? await tftpClientDownloadApi({ ...form.value })
      : await tftpClientUploadApi({ ...form.value });
    result.value = res.result;
    message.success(direction === 'download' ? '下载完成' : '上传完成');
  } finally {
    busy.value = false;
  }
}
</script>

<template>
  <div class="flex flex-col gap-4">
    <Alert
      message="TFTP 客户端"
      description="下载文件保存到 TFTP 根目录的 client-downloads 目录；上传文件从 TFTP 根目录读取。支持 blksize、tsize 与重传。"
      type="info"
      show-icon
    />

    <Card size="small" title="连接参数">
      <div class="grid grid-cols-1 gap-3 md:grid-cols-4">
        <div class="flex flex-col gap-1">
          <span class="text-xs text-gray-500">服务器</span>
          <Input v-model:value="form.host" placeholder="192.168.10.10" />
        </div>
        <div class="flex flex-col gap-1">
          <span class="text-xs text-gray-500">端口</span>
          <InputNumber v-model:value="form.port" :min="1" :max="65535" class="!w-full" />
        </div>
        <div class="flex flex-col gap-1">
          <span class="text-xs text-gray-500">远端文件</span>
          <Input v-model:value="form.remote_file" placeholder="firmware.bin" />
        </div>
        <div class="flex flex-col gap-1">
          <span class="text-xs text-gray-500">本地文件</span>
          <Input v-model:value="form.local_file" placeholder="firmware.bin" />
        </div>
        <div class="flex flex-col gap-1">
          <span class="text-xs text-gray-500">块大小</span>
          <InputNumber v-model:value="form.blksize" :min="8" :max="65464" class="!w-full" />
        </div>
        <div class="flex flex-col gap-1">
          <span class="text-xs text-gray-500">超时（秒）</span>
          <InputNumber v-model:value="form.timeout" :min="0.2" :max="60" :step="0.5" class="!w-full" />
        </div>
        <div class="flex flex-col gap-1">
          <span class="text-xs text-gray-500">重传次数</span>
          <InputNumber v-model:value="form.retries" :min="1" :max="20" class="!w-full" />
        </div>
      </div>
      <div class="mt-4">
        <Space wrap>
          <Button :loading="busy" type="primary" @click="run('download')">下载 Get</Button>
          <Button :loading="busy" @click="run('upload')">上传 Put</Button>
        </Space>
      </div>
    </Card>

    <Card v-if="result" size="small" title="传输结果">
      <pre class="overflow-auto rounded-md bg-[#0f172a] p-3 text-xs leading-6 text-[#d4d4d4]">{{ JSON.stringify(result, null, 2) }}</pre>
    </Card>
  </div>
</template>
