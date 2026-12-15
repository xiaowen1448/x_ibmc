<script setup lang="ts">
import { computed, ref } from 'vue';

import { Page } from '@vben/common-ui';
import { IconifyIcon } from '@vben/icons';

import { useRouter } from 'vue-router';

import { Card, Col, Empty, Input, Row } from 'ant-design-vue';

defineOptions({ name: 'XibmcOverview' });

const router = useRouter();

interface ModuleEntry {
  title: string;
  desc: string;
  icon: string;
  path: string;
  category: 'assets' | 'network' | 'operations' | 'support';
  accent: 'blue' | 'violet' | 'cyan' | 'amber' | 'emerald';
}

type ModuleCategory = 'all' | ModuleEntry['category'];

const CATEGORIES: { label: string; value: ModuleCategory }[] = [
  { label: '全部模块', value: 'all' },
  { label: '资产与配置', value: 'assets' },
  { label: '网络服务', value: 'network' },
  { label: '任务与运维', value: 'operations' },
  { label: '支持与记录', value: 'support' },
];

const MODULES: ModuleEntry[] = [
  {
    title: '服务器配置',
    desc: 'BMC 资产台账；电源 / 启动项 / 虚拟媒体 / RAID / BIOS / 固件；机型识别与硬件报表',
    icon: 'lucide:server',
    path: '/xibmc/servers',
    category: 'assets',
    accent: 'blue',
  },
  {
    title: '镜像库',
    desc: 'ISO 登记、镜像文件管理与虚拟媒体挂载',
    icon: 'lucide:hard-drive-download',
    path: '/xibmc/images',
    category: 'assets',
    accent: 'cyan',
  },
  {
    title: 'DHCP 服务',
    desc: '独立 DHCP 地址池、网关、DNS、租约与静态绑定',
    icon: 'lucide:network',
    path: '/xibmc/dhcp',
    category: 'network',
    accent: 'blue',
  },
  {
    title: 'TFTP 服务',
    desc: 'tftpd64 风格多协议控制台：TFTP、DHCP、DNS、SNTP、Syslog 与 TFTP 客户端',
    icon: 'lucide:folder-sync',
    path: '/xibmc/tftp',
    category: 'network',
    accent: 'cyan',
  },
  {
    title: '配置',
    desc: '镜像 / 驱动 / 工具库、默认密码、界面品牌、媒体、机型与 GPU 目录',
    icon: 'lucide:settings',
    path: '/xibmc/config',
    category: 'assets',
    accent: 'violet',
  },
  {
    title: '数据库安装',
    desc: '通过 SSH 在 openEuler 主机上自动安装 openGauss，支持版本选择、系统探测与实时日志',
    icon: 'lucide:database',
    path: '/xibmc/database',
    category: 'operations',
    accent: 'cyan',
  },
  {
    title: '实施信息表',
    desc: '硬件配置导入、Word / Excel 附件预览、硬件配置信息记录编辑保存与导出',
    icon: 'lucide:table-2',
    path: '/xibmc/implementation',
    category: 'support',
    accent: 'violet',
  },
];

const activeCategory = ref<ModuleCategory>('all');
const keyword = ref('');
const filteredModules = computed(() => {
  const query = keyword.value.trim().toLocaleLowerCase();
  return MODULES.filter((module) => {
    const categoryMatched =
      activeCategory.value === 'all' ||
      module.category === activeCategory.value;
    const keywordMatched =
      !query ||
      `${module.title} ${module.desc}`.toLocaleLowerCase().includes(query);
    return categoryMatched && keywordMatched;
  });
});

function go(path: string) {
  router.push(path);
}
</script>

<template>
  <Page title="总览">
    <div class="overview-page">
      <Card :bordered="false" class="module-panel">
        <div class="section-heading">
          <h2 class="section-title">系统能力</h2>
          <Input
            v-model:value="keyword"
            allow-clear
            class="module-search"
            placeholder="搜索模块"
          >
            <template #prefix>
              <IconifyIcon icon="lucide:search" />
            </template>
          </Input>
        </div>

        <div class="category-tabs">
          <button
            v-for="category in CATEGORIES"
            :key="category.value"
            type="button"
            class="category-tab"
            :class="{ 'category-tab--active': activeCategory === category.value }"
            @click="activeCategory = category.value"
          >
            {{ category.label }}
          </button>
        </div>

        <Row v-if="filteredModules.length" :gutter="[16, 16]">
          <Col
            v-for="module in filteredModules"
            :key="module.path"
            :xs="24"
            :sm="12"
            :lg="8"
            :xl="6"
          >
            <Card
              hoverable
              tabindex="0"
              class="module-card"
              @click="go(module.path)"
              @keydown.enter.prevent="go(module.path)"
              @keydown.space.prevent="go(module.path)"
            >
              <div class="module-card-heading">
                <span class="module-icon" :class="`module-icon--${module.accent}`">
                  <IconifyIcon :icon="module.icon" />
                </span>
                <span class="module-arrow">↗</span>
              </div>
              <h3 class="module-title">{{ module.title }}</h3>
              <p class="module-description">{{ module.desc }}</p>
              <div class="module-footer">
                进入模块
                <span>↗</span>
              </div>
            </Card>
          </Col>
        </Row>
        <Empty v-else class="module-empty" description="没有找到匹配的模块" />
      </Card>
    </div>
  </Page>
</template>

<style scoped>
.overview-page {
  display: flex;
  flex-direction: column;
  gap: 16px;
}

.module-panel {
  border: 1px solid hsl(var(--border));
  border-radius: 16px;
  background: hsl(var(--card));
  box-shadow: 0 2px 10px hsl(var(--foreground) / 3%);
}

.section-heading {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 20px;
}

.section-title {
  margin: 0;
  color: hsl(var(--foreground));
  font-size: 17px;
  font-weight: 700;
}

.module-search {
  width: 240px;
  max-width: 100%;
}

.category-tabs {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
  margin: 18px 0;
  padding-bottom: 14px;
  border-bottom: 1px solid hsl(var(--border));
}

.category-tab {
  padding: 6px 12px;
  border: 1px solid transparent;
  border-radius: 8px;
  background: transparent;
  color: hsl(var(--muted-foreground));
  cursor: pointer;
  font-size: 12px;
  transition: all 0.2s ease;
}

.category-tab:hover {
  background: hsl(var(--accent));
  color: hsl(var(--accent-foreground));
}

.category-tab--active {
  border-color: hsl(var(--primary) / 30%);
  background: hsl(var(--primary) / 10%);
  color: hsl(var(--primary));
  font-weight: 600;
}

.module-card {
  display: flex;
  min-height: 174px;
  height: 100%;
  flex-direction: column;
  padding: 18px;
  border: 1px solid hsl(var(--border));
  border-radius: 14px;
  background: hsl(var(--card));
  cursor: pointer;
  transition:
    border-color 0.2s ease,
    box-shadow 0.2s ease,
    transform 0.2s ease;
}

.module-card:hover,
.module-card:focus-visible {
  border-color: hsl(var(--primary) / 45%);
  box-shadow: 0 12px 28px hsl(var(--primary) / 10%);
  outline: none;
  transform: translateY(-3px);
}

.module-card-heading {
  display: flex;
  align-items: center;
  justify-content: space-between;
}

.module-icon {
  display: flex;
  width: 40px;
  height: 40px;
  align-items: center;
  justify-content: center;
  border-radius: 12px;
  font-size: 19px;
}

.module-arrow {
  color: hsl(var(--muted-foreground));
  font-size: 18px;
  transition:
    color 0.2s ease,
    transform 0.2s ease;
}

.module-card:hover .module-arrow {
  color: hsl(var(--primary));
  transform: translate(2px, -2px);
}

.module-title {
  margin: 14px 0 0;
  color: hsl(var(--foreground));
  font-size: 15px;
  font-weight: 700;
}

.module-description {
  display: -webkit-box;
  overflow: hidden;
  margin: 7px 0 0;
  color: hsl(var(--muted-foreground));
  font-size: 12px;
  line-height: 1.7;
  -webkit-box-orient: vertical;
  -webkit-line-clamp: 2;
}

.module-footer {
  display: flex;
  align-items: center;
  gap: 6px;
  margin-top: auto;
  padding-top: 14px;
  color: hsl(var(--muted-foreground));
  font-size: 11px;
  transition: color 0.2s ease;
}

.module-card:hover .module-footer {
  color: hsl(var(--primary));
}

.module-empty {
  padding: 48px 0;
}

.module-icon--blue {
  background: color-mix(in srgb, currentColor 12%, transparent);
  color: #2563eb;
}

.module-icon--violet {
  background: color-mix(in srgb, currentColor 12%, transparent);
  color: #7c3aed;
}

.module-icon--cyan {
  background: color-mix(in srgb, currentColor 12%, transparent);
  color: #0891b2;
}

.module-icon--amber {
  background: color-mix(in srgb, currentColor 12%, transparent);
  color: #d97706;
}

.module-icon--emerald {
  background: color-mix(in srgb, currentColor 12%, transparent);
  color: #059669;
}

@media (max-width: 767px) {
  .section-heading {
    align-items: stretch;
    flex-direction: column;
    gap: 14px;
  }

  .module-search {
    width: 100%;
  }
}
</style>
