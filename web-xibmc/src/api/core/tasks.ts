/** 任务队列相关接口（/api/tasks、/api/pxe-install）。 */

import { requestClient } from '#/api/request';

export type TaskKind =
  | 'provision'
  | 'raid'
  | 'collect'
  | 'pxe_install'
  | 'power'
  | 'boot'
  | 'media'
  | 'bios'
  | 'firmware'
  | 'three_stage_install'
  | 'pxe_provision';

export interface TaskItem {
  id: string;
  kind: string;
  status: string;
  targets: string[];
  params: Record<string, any>;
  message: string;
  progress: number;
  result: Record<string, any> | null;
  created_at: string;
  updated_at: string;
}

export async function listTasksApi(params?: {
  limit?: number;
  kind?: string;
}): Promise<TaskItem[]> {
  return requestClient.get<TaskItem[]>('/tasks', { params });
}

export async function getTaskApi(taskId: string): Promise<TaskItem> {
  return requestClient.get<TaskItem>(`/tasks/${taskId}`);
}

export async function startTaskApi(taskId: string): Promise<TaskItem> {
  return requestClient.post<TaskItem>(`/tasks/${taskId}/start`);
}

export async function stopTaskApi(taskId: string): Promise<TaskItem> {
  return requestClient.post<TaskItem>(`/tasks/${taskId}/stop`);
}

export async function deleteTaskApi(taskId: string): Promise<{ ok: boolean }> {
  return requestClient.delete<{ ok: boolean }>(`/tasks/${taskId}`);
}

export async function deleteTasksApi(
  taskIds: string[],
): Promise<{ ok: boolean; deleted_count: number }> {
  return requestClient.delete<{ ok: boolean; deleted_count: number }>('/tasks', {
    data: { task_ids: taskIds },
  });
}

export async function createRaidTaskApi(data: {
  bmc_ids: string[];
  spec: any;
}): Promise<TaskItem> {
  return requestClient.post<TaskItem>('/raid', data);
}

export async function createCollectTaskApi(data: {
  bmc_ids: string[];
}): Promise<TaskItem> {
  return requestClient.post<TaskItem>('/collect', data);
}

export async function createPxeInstallTaskApi(data: {
  iso_name: string;
  kernel: string;
  initrd: string;
  append: string;
}): Promise<TaskItem> {
  return requestClient.post<TaskItem>('/pxe-install', data);
}
