/**
 * 装机方案接口（/api/install-plans）。
 *
 * 方案 = 分区定义 + 用户密码 + 网络 + RAID %pre + 安装脚本预览参数，
 * 按系统镜像版本（os_type + version）组织；装机渲染时按优先级选一条。
 */

import { requestClient } from '#/api/request';

export interface InstallPlan {
  id: number;
  name: string;
  /** 适用系统：ubuntu / centos / kylin / openeuler / esxi / windows ... */
  os_type: string;
  /** 空 = 该 OS 全部版本 */
  version: string;
  is_default: boolean;
  enabled: boolean;
  has_admin_password: boolean;
  username: string;
  timezone: string;
  dns: string;
  script_os_id: string;
  /** {method, disks, wipe, partitions[]} */
  partition_plan: Record<string, any> | null;
  /** {dhcp, ip, mask, gateway, dns} */
  network: Record<string, any> | null;
  /** {level, drives[], hotspare, tool, write_cache} */
  raid_spec: Record<string, any> | null;
  extra_params: Record<string, any> | null;
  created_at: string;
  updated_at: string;
}

export async function listInstallPlansApi(osType?: string): Promise<{
  items: InstallPlan[];
  bindings: Record<string, number>;
}> {
  return requestClient.get('/install-plans', {
    params: osType ? { os_type: osType } : undefined,
  });
}

export async function createInstallPlanApi(data: any): Promise<{ plan: InstallPlan }> {
  return requestClient.post('/install-plans', data);
}

export async function getInstallPlanApi(planId: number): Promise<{ plan: InstallPlan }> {
  return requestClient.get(`/install-plans/${planId}`);
}

export async function updateInstallPlanApi(
  planId: number,
  data: any,
): Promise<{ plan: InstallPlan }> {
  return requestClient.put(`/install-plans/${planId}`, data);
}

export async function deleteInstallPlanApi(planId: number): Promise<{ deleted: number }> {
  return requestClient.delete(`/install-plans/${planId}`);
}

export async function setDefaultInstallPlanApi(
  planId: number,
): Promise<{ plan: InstallPlan }> {
  return requestClient.post(`/install-plans/${planId}/default`);
}

/** 保存「镜像版本 → 方案」绑定表：{ os_type: plan_id } */
export async function savePlanBindingsApi(
  bindings: Record<string, number>,
): Promise<{ bindings: Record<string, number> }> {
  return requestClient.put('/provision/plan-bindings', bindings);
}

/** 按方案渲染安装脚本（不落盘） */
export async function previewPlanScriptApi(data: {
  plan_id: number;
  iso_id?: number;
  hostname?: string;
  network?: Record<string, any> | null;
}): Promise<any> {
  return requestClient.post('/install-plans/preview-script', data);
}

/** 按方案里的 RAID 规格渲染 kickstart %pre 片段 */
export async function previewPlanRaidApi(data: {
  plan_id: number;
  soft_base_url?: string;
}): Promise<any> {
  return requestClient.post('/install-plans/preview-raid', data);
}

export async function saveInstallScriptApi(data: any): Promise<any> {
  return requestClient.post('/install-script/save', data);
}

export async function previewRaidScriptApi(data: any): Promise<any> {
  return requestClient.post('/raid/preview', data);
}

export async function validateRaidPlanApi(data: any): Promise<any> {
  return requestClient.post('/raid/validate', data);
}
