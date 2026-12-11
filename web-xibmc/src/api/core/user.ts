import type { UserInfo } from '@vben/types';

/**
 * x_ibmc 无账号体系：用户信息由本地固定身份提供（见 store/auth.ts），
 * 此接口仅为兼容 vben 示例页（个人中心）的导入而保留。
 */
export async function getUserInfoApi(): Promise<UserInfo> {
  return {
    avatar: '',
    desc: '本地运维身份',
    homePath: '/xibmc/overview',
    realName: 'x_ibmc',
    roles: ['super'],
    token: 'local',
    userId: 'local',
    username: 'x_ibmc',
  };
}
