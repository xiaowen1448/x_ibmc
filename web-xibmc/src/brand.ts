/**
 * 界面品牌：左上角 logo 与文字。
 *
 * 配置存在后端（``GET/PUT /api/settings/ui``、``/api/settings/ui/logo``），
 * 启动时拉一次写进 vben preferences：
 *
 * - ``name``  → ``preferences.app.name``（侧边栏左上角 logo 旁的文字）
 * - ``title`` → 文档标题（浏览器标签）用的完整名
 * - ``logo_url`` → ``preferences.logo.source``（左上角图标）
 *
 * 两个坑：
 * 1. preferences 是**持久化**的（localStorage）。用户删掉自定义 logo 后若不动
 *    ``logo.source``，它会一直指向已 404 的 ``/api/settings/ui/logo``，左上角
 *    变裂图——所以没有自定义 logo 时要把图标还原成随包发布的本地默认图。
 * 2. 默认图标用**本地** ``/logo.svg`` 而不是框架自带的 unpkg 地址：控制台跑在
 *    内网，外网 CDN 不可达时左上角会是裂图。
 */

import { preferences, updatePreferences } from '@vben/preferences';

import {
  getBrandSettingsApi,
  type BrandSettings,
} from '#/api';

/** 随 SPA 发布的默认 logo（public/logo.svg）。 */
const DEFAULT_LOGO_SOURCE = '/logo.svg';

let current: BrandSettings | null = null;

/** 最近一次拉到的品牌配置（设置页用来回显）。 */
export function getBrand(): BrandSettings | null {
  return current;
}

/** 把品牌配置写进 preferences。 */
export function applyBrandToPreferences(brand: BrandSettings): void {
  current = brand;
  const logoSource = brand.logo_url || DEFAULT_LOGO_SOURCE;
  updatePreferences({
    app: { name: brand.name || 'Admin' },
    logo: { enable: true, source: logoSource },
  });
}

/** 文档标题用的完整名（浏览器标签）。 */
export function brandTitle(): string {
  return current?.title || current?.name || preferences.app.name;
}

/**
 * 启动时拉取品牌配置并应用。
 *
 * 失败时静默保留框架/本地默认值：品牌是装饰性配置，不该阻塞控制台启动。
 */
export async function initBrand(): Promise<BrandSettings | null> {
  try {
    const brand = await getBrandSettingsApi();
    applyBrandToPreferences(brand);
    return brand;
  } catch {
    updatePreferences({ app: { name: 'Admin' }, logo: { enable: true, source: DEFAULT_LOGO_SOURCE } });
    return null;
  }
}
