<script setup lang="ts">
import { computed, onMounted, ref } from 'vue';

import { Page } from '@vben/common-ui';
import { IconifyIcon } from '@vben/icons';

import { useRouter } from 'vue-router';

import { Button, Card, Col, Empty, Input, Row, Space, Tag } from 'ant-design-vue';

import { brandTitle, getBrand } from '#/brand';

import {
  getPxeLocalStatusApi,
  listBmcsApi,
  listSupportCasesApi,
  listTasksApi,
} from '#/api';

defineOptions({ name: 'XibmcOverview' });

const router = useRouter();

interface ModuleEntry {
  title: string;
  desc: string;
  icon: string;
  path: string;
  category: 'assets' | 'pxe' | 'operations' | 'support';
  accent: 'blue' | 'violet' | 'cyan' | 'amber' | 'emerald';
}

type ModuleCategory = 'all' | ModuleEntry['category'];

const CATEGORIES: { label: string; value: ModuleCategory }[] = [
  { label: '全部模块', value: 'all' },
  { label: '资产与配置', value: 'assets' },
  { label: '网络启动', value: 'pxe' },
  { label: '任务与运维', value: 'operations' },
  { label: '支持与记录', value: 'support' },
];

/** 菜单结构与此处保持一致（router/routes/modules/xibmc.ts）。 */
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
    title: '接口配置',
    desc: '直连目标设备做只读 / 一次性验证，不入任务队列',
    icon: 'lucide:plug-zap',
    path: '/xibmc/apitest',
    category: 'assets',
    accent: 'violet',
  },
  {
    title: '镜像库',
    desc: 'ISO 登记与分发，eiso 按需读 ISO 内部文件，PXE 引导即取即用',
    icon: 'lucide:hard-drive-download',
    path: '/xibmc/images',
    category: 'assets',
    accent: 'cyan',
  },
  {
    title: 'PXE 服务',
    desc: 'DHCP / ProxyDHCP、TFTP、HTTP Boot，一键启停',
    icon: 'lucide:settings',
    path: '/xibmc/pxe/service',
    category: 'pxe',
    accent: 'emerald',
  },
  {
    title: 'DHCP 服务',
    desc: '独立 DHCP 地址池、网关、DNS、租约与静态绑定，与 PXE 网卡冲突自动拦截',
    icon: 'lucide:network',
    path: '/xibmc/dhcp',
    category: 'pxe',
    accent: 'blue',
  },
  {
    title: 'TFTP 服务',
    desc: 'tftpd64 风格多协议控制台：TFTP、DHCP、DNS、SNTP、Syslog 与 TFTP 客户端',
    icon: 'lucide:folder-sync',
    path: '/xibmc/tftp',
    category: 'pxe',
    accent: 'cyan',
  },
  {
    title: '启动菜单',
    desc: 'iPXE 引导菜单、镜像版本与装机方案绑定、无人值守应答文件',
    icon: 'lucide:list',
    path: '/xibmc/pxe/menu',
    category: 'pxe',
    accent: 'blue',
  },
  {
    title: '客户端与监控',
    desc: 'DHCP 租约、TFTP/NFS 传输明细、装机进度与回呼状态',
    icon: 'lucide:monitor',
    path: '/xibmc/pxe/clients',
    category: 'pxe',
    accent: 'cyan',
  },
  {
    title: '配置',
    desc: '镜像 / 驱动 / 工具库、装机默认值、界面品牌、PXE 与媒体地址',
    icon: 'lucide:settings',
    path: '/xibmc/config',
    category: 'assets',
    accent: 'violet',
  },
  {
    title: '默认密码',
    desc: '各厂商 iBMC 默认带外密码与 BIOS 密码，可一键回填到已入库服务器',
    icon: 'lucide:key-round',
    path: '/xibmc/cred',
    category: 'assets',
    accent: 'amber',
  },
  {
    title: 'GPU 驱动',
    desc: 'SSH 到 Linux 主机探测系统与 GPU，分步 / 一键装 NVIDIA 驱动',
    icon: 'lucide:cpu',
    path: '/xibmc/gpu',
    category: 'operations',
    accent: 'emerald',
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
    title: '日志拉取',
    desc: '远端 Linux / Windows 日志批量拉取、在线预览、整包下载；隔离网络用推送模式',
    icon: 'lucide:file-text',
    path: '/xibmc/logpull',
    category: 'operations',
    accent: 'blue',
  },
  {
    title: '售后技术支持',
    desc: '案例库：按日志 / 机型 / 系统版本 / 故障原因 / 解决检索，也可录入新案例',
    icon: 'lucide:life-buoy',
    path: '/xibmc/support/query',
    category: 'support',
    accent: 'cyan',
  },
  {
    title: '实施信息表',
    desc: 'Excel 批量导入、Word / Excel 附件预览、实施记录编辑保存与导出',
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

const stats = ref({
  bmcTotal: 0,
  pxeRunning: false,
  busyTasks: 0,
  caseTotal: 0,
  loaded: false,
});

const brand = getBrand();
const logoSrc = brand?.logo_url || '/logo.svg';

async function loadStats() {
  try {
    const [bmcs, pxe, tasks, cases] = await Promise.all([
      listBmcsApi().catch(() => []),
      getPxeLocalStatusApi().catch(() => null),
      listTasksApi({ limit: 200 }).catch(() => []),
      listSupportCasesApi({ limit: 1 }).catch(() => ({ total: 0 })),
    ]);
    stats.value = {
      bmcTotal: bmcs.length,
      pxeRunning: Boolean(pxe?.running),
      busyTasks: tasks.filter(
        (t) => t.status === 'running' || t.status === 'pending',
      ).length,
      caseTotal: cases.total,
      loaded: true,
    };
  } catch {
    /* 统计失败不影响主页展示 */
  }
}

function go(path: string) {
  router.push(path);
}

onMounted(loadStats);
</script>

<template>
  <Page title="总览" description="x_ibmc 是跑在一台运维终端上的批量带外服务器编排系统。">
    <div class="overview-page">
      <section class="hero-card">
        <div class="hero-glow hero-glow--one"></div>
        <div class="hero-glow hero-glow--two"></div>
        <div class="hero-content">
          <div class="hero-logo-wrap">
            <img :src="logoSrc" alt="logo" class="hero-logo" />
          </div>
          <div class="hero-copy">
            <div class="hero-eyebrow">
              <span class="status-dot"></span>
              内网运维控制台
            </div>
            <h1 class="hero-title">{{ brandTitle() }}</h1>
            <p class="hero-summary">
              批量带外服务器编排系统 —— BMC 资产台账 · RAID 配置 · 无人值守装机 ·
              PXE 网络启动 · GPU 驱动安装 · 远端日志拉取
            </p>
            <div class="hero-tags">
              <span>BMC / iBMC</span>
              <span>PXE 无人值守</span>
              <span>批量任务编排</span>
              <span>内网部署</span>
            </div>
            <Space wrap class="hero-actions">
              <Button type="primary" size="large" @click="go('/xibmc/servers')">
                进入服务器配置
              </Button>
              <Button size="large" @click="go('/xibmc/support/query')">
                查售后案例
              </Button>
            </Space>
          </div>
        </div>
      </section>

      <Row :gutter="[16, 16]" class="stats-row">
        <Col :xs="12" :lg="6">
          <Card :bordered="false" class="stat-card">
            <div class="stat-heading">
              <span>已入库服务器</span>
              <span class="stat-icon stat-icon--blue">
                <IconifyIcon icon="lucide:server" />
              </span>
            </div>
            <div class="stat-value">
              {{ stats.loaded ? stats.bmcTotal : '—' }}
            </div>
            <div class="stat-hint">BMC 资产台账中的服务器总数</div>
          </Card>
        </Col>
        <Col :xs="12" :lg="6">
          <Card :bordered="false" class="stat-card">
            <div class="stat-heading">
              <span>本机 PXE 服务</span>
              <span class="stat-icon stat-icon--emerald">
                <IconifyIcon icon="lucide:radio-tower" />
              </span>
            </div>
            <div class="stat-value stat-value--status">
              <Tag :color="stats.pxeRunning ? 'green' : 'default'">
                {{ stats.loaded ? (stats.pxeRunning ? '运行中' : '已停止') : '—' }}
              </Tag>
            </div>
            <div class="stat-hint">DHCP / TFTP / HTTP Boot 服务状态</div>
          </Card>
        </Col>
        <Col :xs="12" :lg="6">
          <Card :bordered="false" class="stat-card">
            <div class="stat-heading">
              <span>进行中任务</span>
              <span class="stat-icon stat-icon--amber">
                <IconifyIcon icon="lucide:list-checks" />
              </span>
            </div>
            <div class="stat-value">
              {{ stats.loaded ? stats.busyTasks : '—' }}
            </div>
            <div class="stat-hint">正在执行或等待执行的任务</div>
          </Card>
        </Col>
        <Col :xs="12" :lg="6">
          <Card :bordered="false" class="stat-card">
            <div class="stat-heading">
              <span>售后案例</span>
              <span class="stat-icon stat-icon--violet">
                <IconifyIcon icon="lucide:life-buoy" />
              </span>
            </div>
            <div class="stat-value">
              {{ stats.loaded ? stats.caseTotal : '—' }}
            </div>
            <div class="stat-hint">可检索的历史技术支持案例</div>
          </Card>
        </Col>
      </Row>

      <Card :bordered="false" class="module-panel">
        <div class="section-heading">
          <div>
            <h2 class="section-title">系统能力</h2>
            <p class="section-description">
              按工作流程快速进入各功能模块，共 {{ MODULES.length }} 个模块
            </p>
          </div>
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
                <span>→</span>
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

.hero-card {
  position: relative;
  overflow: hidden;
  padding: 30px;
  border: 1px solid rgb(219 234 254);
  border-radius: 18px;
  background: linear-gradient(120deg, #eff6ff 0%, #f8fafc 58%, #eef2ff 100%);
}

.hero-glow {
  position: absolute;
  border-radius: 999px;
  filter: blur(2px);
  pointer-events: none;
}

.hero-glow--one {
  top: -120px;
  right: -60px;
  width: 320px;
  height: 320px;
  background: radial-gradient(circle, rgb(129 140 248 / 22%), transparent 68%);
}

.hero-glow--two {
  bottom: -160px;
  left: 18%;
  width: 360px;
  height: 360px;
  background: radial-gradient(circle, rgb(56 189 248 / 16%), transparent 70%);
}

.hero-content {
  position: relative;
  z-index: 1;
  display: flex;
  align-items: flex-start;
  gap: 24px;
}

.hero-logo-wrap {
  display: flex;
  width: 88px;
  height: 88px;
  flex: 0 0 88px;
  align-items: center;
  justify-content: center;
  border: 1px solid rgb(255 255 255 / 80%);
  border-radius: 22px;
  background: rgb(255 255 255 / 82%);
  box-shadow: 0 12px 32px rgb(37 99 235 / 12%);
  backdrop-filter: blur(8px);
}

.hero-logo {
  width: 68px;
  height: 68px;
  object-fit: contain;
}

.hero-copy {
  min-width: 0;
  flex: 1;
}

.hero-eyebrow {
  display: flex;
  align-items: center;
  gap: 7px;
  margin-bottom: 7px;
  color: #475569;
  font-size: 12px;
  font-weight: 600;
  letter-spacing: 0.08em;
}

.status-dot {
  width: 7px;
  height: 7px;
  border-radius: 999px;
  background: #22c55e;
  box-shadow: 0 0 0 4px rgb(34 197 94 / 12%);
}

.hero-title {
  margin: 0;
  color: #0f172a;
  font-size: clamp(24px, 2.4vw, 32px);
  font-weight: 700;
  letter-spacing: -0.02em;
  line-height: 1.25;
}

.hero-summary {
  max-width: 960px;
  margin: 10px 0 0;
  color: #475569;
  font-size: 14px;
  line-height: 1.8;
}

.hero-tags {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  margin-top: 14px;
}

.hero-tags span {
  padding: 4px 9px;
  border: 1px solid rgb(148 163 184 / 24%);
  border-radius: 999px;
  background: rgb(255 255 255 / 56%);
  color: #475569;
  font-size: 11px;
  line-height: 1.4;
}

.hero-actions {
  margin-top: 20px;
}

.stats-row {
  margin-top: 0 !important;
}

.stat-card {
  min-height: 132px;
  border: 1px solid rgb(226 232 240 / 78%);
  border-radius: 14px;
  background: rgb(255 255 255 / 88%);
  box-shadow: 0 2px 10px rgb(15 23 42 / 3%);
  transition:
    border-color 0.2s ease,
    box-shadow 0.2s ease,
    transform 0.2s ease;
}

.stat-card:hover {
  border-color: rgb(147 197 253);
  box-shadow: 0 8px 24px rgb(15 23 42 / 7%);
  transform: translateY(-2px);
}

.stat-heading {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  color: #64748b;
  font-size: 13px;
}

.stat-icon {
  display: flex;
  width: 34px;
  height: 34px;
  flex: 0 0 34px;
  align-items: center;
  justify-content: center;
  border-radius: 10px;
  font-size: 16px;
}

.stat-value {
  margin-top: 6px;
  color: #0f172a;
  font-size: 30px;
  font-weight: 700;
  line-height: 1.25;
}

.stat-value--status {
  display: flex;
  min-height: 38px;
  align-items: center;
}

.stat-hint {
  margin-top: 6px;
  color: #94a3b8;
  font-size: 11px;
  line-height: 1.5;
}

.module-panel {
  border: 1px solid rgb(226 232 240 / 78%);
  border-radius: 16px;
  background: rgb(255 255 255 / 88%);
  box-shadow: 0 2px 10px rgb(15 23 42 / 3%);
}

.section-heading {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 20px;
}

.section-title {
  margin: 0;
  color: #0f172a;
  font-size: 17px;
  font-weight: 700;
}

.section-description {
  margin: 5px 0 0;
  color: #94a3b8;
  font-size: 12px;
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
  border-bottom: 1px solid rgb(226 232 240 / 78%);
}

.category-tab {
  padding: 6px 12px;
  border: 1px solid transparent;
  border-radius: 8px;
  background: transparent;
  color: #64748b;
  cursor: pointer;
  font-size: 12px;
  transition: all 0.2s ease;
}

.category-tab:hover {
  background: #f1f5f9;
  color: #334155;
}

.category-tab--active {
  border-color: #bfdbfe;
  background: #eff6ff;
  color: #2563eb;
  font-weight: 600;
}

.module-card {
  display: flex;
  min-height: 174px;
  height: 100%;
  flex-direction: column;
  padding: 18px;
  border: 1px solid #e2e8f0;
  border-radius: 14px;
  background: #fff;
  cursor: pointer;
  transition:
    border-color 0.2s ease,
    box-shadow 0.2s ease,
    transform 0.2s ease;
}

.module-card:hover,
.module-card:focus-visible {
  border-color: #93c5fd;
  box-shadow: 0 12px 28px rgb(37 99 235 / 10%);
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
  color: #cbd5e1;
  font-size: 18px;
  transition:
    color 0.2s ease,
    transform 0.2s ease;
}

.module-card:hover .module-arrow {
  color: #3b82f6;
  transform: translate(2px, -2px);
}

.module-title {
  margin: 14px 0 0;
  color: #1e293b;
  font-size: 15px;
  font-weight: 700;
}

.module-description {
  display: -webkit-box;
  overflow: hidden;
  margin: 7px 0 0;
  color: #64748b;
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
  color: #94a3b8;
  font-size: 11px;
  transition: color 0.2s ease;
}

.module-card:hover .module-footer {
  color: #2563eb;
}

.module-empty {
  padding: 48px 0;
}

.module-icon--blue,
.stat-icon--blue {
  background: #eff6ff;
  color: #2563eb;
}

.module-icon--violet,
.stat-icon--violet {
  background: #f5f3ff;
  color: #7c3aed;
}

.module-icon--cyan,
.stat-icon--cyan {
  background: #ecfeff;
  color: #0891b2;
}

.module-icon--amber,
.stat-icon--amber {
  background: #fffbeb;
  color: #d97706;
}

.module-icon--emerald,
.stat-icon--emerald {
  background: #ecfdf5;
  color: #059669;
}

:global(html.dark) .hero-card {
  border-color: rgb(148 163 184 / 16%);
  background: linear-gradient(
    120deg,
    rgb(37 99 235 / 20%),
    rgb(15 23 42 / 82%) 58%,
    rgb(79 70 229 / 16%)
  );
}

:global(html.dark) .hero-logo-wrap {
  border-color: rgb(148 163 184 / 18%);
  background: rgb(15 23 42 / 72%);
  box-shadow: 0 12px 32px rgb(0 0 0 / 22%);
}

:global(html.dark) .hero-eyebrow,
:global(html.dark) .hero-summary {
  color: #cbd5e1;
}

:global(html.dark) .hero-title {
  color: #f8fafc;
}

:global(html.dark) .hero-tags span {
  border-color: rgb(148 163 184 / 20%);
  background: rgb(15 23 42 / 48%);
  color: #cbd5e1;
}

:global(html.dark) .stat-card,
:global(html.dark) .module-panel,
:global(html.dark) .module-card {
  border-color: rgb(148 163 184 / 14%);
  background: rgb(15 23 42 / 72%);
  box-shadow: 0 2px 10px rgb(0 0 0 / 12%);
}

:global(html.dark) .stat-card:hover,
:global(html.dark) .module-card:hover,
:global(html.dark) .module-card:focus-visible {
  border-color: rgb(96 165 250 / 56%);
  box-shadow: 0 12px 28px rgb(0 0 0 / 24%);
}

:global(html.dark) .stat-heading,
:global(html.dark) .module-description {
  color: #94a3b8;
}

:global(html.dark) .stat-value,
:global(html.dark) .section-title,
:global(html.dark) .module-title {
  color: #f1f5f9;
}

:global(html.dark) .stat-hint,
:global(html.dark) .section-description,
:global(html.dark) .module-footer {
  color: #64748b;
}

:global(html.dark) .category-tabs {
  border-bottom-color: rgb(148 163 184 / 14%);
}

:global(html.dark) .category-tab {
  color: #94a3b8;
}

:global(html.dark) .category-tab:hover {
  background: rgb(51 65 85 / 48%);
  color: #e2e8f0;
}

:global(html.dark) .category-tab--active {
  border-color: rgb(59 130 246 / 40%);
  background: rgb(37 99 235 / 18%);
  color: #93c5fd;
}

:global(html.dark) .module-icon--blue,
:global(html.dark) .stat-icon--blue {
  background: rgb(37 99 235 / 16%);
  color: #93c5fd;
}

:global(html.dark) .module-icon--violet,
:global(html.dark) .stat-icon--violet {
  background: rgb(124 58 237 / 16%);
  color: #c4b5fd;
}

:global(html.dark) .module-icon--cyan,
:global(html.dark) .stat-icon--cyan {
  background: rgb(8 145 178 / 16%);
  color: #67e8f9;
}

:global(html.dark) .module-icon--amber,
:global(html.dark) .stat-icon--amber {
  background: rgb(217 119 6 / 16%);
  color: #fcd34d;
}

:global(html.dark) .module-icon--emerald,
:global(html.dark) .stat-icon--emerald {
  background: rgb(5 150 105 / 16%);
  color: #6ee7b7;
}

@media (max-width: 767px) {
  .hero-card {
    padding: 22px;
  }

  .hero-content {
    flex-direction: column;
    gap: 18px;
  }

  .hero-logo-wrap {
    width: 72px;
    height: 72px;
    flex-basis: 72px;
    border-radius: 18px;
  }

  .hero-logo {
    width: 56px;
    height: 56px;
  }

  .section-heading {
    align-items: stretch;
    flex-direction: column;
    gap: 14px;
  }

  .module-search {
    width: 100%;
  }

  .stat-card {
    min-height: 122px;
  }
}
</style>
