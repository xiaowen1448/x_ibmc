import { defineConfig } from '@vben/vite-config';

export default defineConfig(async () => {
  return {
    application: {},
    vite: {
      server: {
        port: 5666,
        proxy: {
          // x_ibmc 后端：FastAPI 自带 /api 前缀，这里原样转发、不 rewrite
          '/api': {
            changeOrigin: true,
            target: 'http://127.0.0.1:8787',
            ws: true,
          },
        },
        // @vben/* 通过 node_modules 符号链接指到 D:/xiaowen_1448/vue-vben-admin，
        // dev server 默认只允许访问项目根目录，这里显式放开上层目录。
        fs: {
          allow: ['D:/xiaowen_1448'],
          strict: false,
        },
      },
    },
  };
});
