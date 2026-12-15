import {
  defineOverridesPreferences,
  definePreferencesExtension,
} from '@vben/preferences';

interface WebXibmcPreferencesExtension {
  defaultTableSize: number;
}

/**
 * @description 项目配置文件
 * 只需要覆盖项目中的一部分配置，不需要的配置不用覆盖，会自动使用默认配置
 * !!! 更改配置后请清空缓存，否则可能不生效
 */
export const overridesPreferences = defineOverridesPreferences({
  app: {
    // 内部运维工具：无需 refresh token 相关交互
    enableRefreshToken: false,
    defaultHomePath: '/xibmc/overview',
    name: 'Admin',
  },
  // 默认图标用随包发布的本地文件：控制台跑在内网，框架自带的 unpkg 地址
  // 不可达时左上角会是裂图。自定义 logo 见 src/brand.ts（/api/settings/ui）。
  logo: {
    enable: true,
    source: '/logo.svg',
  },
  copyright: {
    companyName: 'x_ibmc',
    date: '2026',
    enable: false,
  },
});

export const preferencesExtension =
  definePreferencesExtension<WebXibmcPreferencesExtension>({
    fields: [
      {
        component: 'number',
        componentProps: { max: 200, min: 10, step: 10 },
        defaultValue: 20,
        key: 'defaultTableSize',
        label: '表格默认页大小',
      },
    ],
    tabLabel: 'x_ibmc',
    title: 'x_ibmc 偏好设置',
  });
