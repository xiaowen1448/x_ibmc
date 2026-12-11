/** GPU 驱动安装接口（/api/gpu/*），对应旧前端 web/js/gpu.js。 */

import { requestClient } from '#/api/request';

export type GpuOsFamily =
  | 'auto'
  | 'rhel'
  | 'debian'
  | 'suse'
  | 'domestic'
  | 'generic';

export interface GpuHost {
  host: string;
  username?: string;
  password?: string;
  port?: number;
  os_family?: GpuOsFamily;
}

export async function listGpuStepsApi(): Promise<{
  steps: { key: string; label: string }[];
  os_families: { value: string; label: string }[];
}> {
  return requestClient.get('/gpu/steps');
}

export async function listGpuOsStepRulesApi(): Promise<any> {
  return requestClient.get('/gpu/os-step-rules');
}

export async function listGpuDriversApi(): Promise<any> {
  return requestClient.get('/gpu/drivers');
}

export async function gpuSshTestApi(data: any): Promise<any> {
  return requestClient.post('/gpu/ssh-test', data);
}

export async function gpuProbeApi(data: any): Promise<any> {
  return requestClient.post('/gpu/probe', data);
}

export async function gpuReconApi(data: any): Promise<any> {
  return requestClient.post('/gpu/recon', data);
}

export async function gpuRunStepApi(
  data: any): Promise<any> {
  return requestClient.post(`/gpu/step/${encodeURIComponent(data.step)}`, data);
}

export async function gpuInstallApi(
  data: any): Promise<any> {
  return requestClient.post('/gpu/install', data);
}

export async function getGpuStatusApi(): Promise<any> {
  return requestClient.get('/gpu/status');
}

export async function listGpuCredentialsApi(): Promise<any> {
  return requestClient.get('/gpu/credentials');
}

export async function createGpuCredentialApi(data: {
  name: string;
  host: string;
  port?: number;
  username: string;
  password: string;
  os_family?: GpuOsFamily;
}): Promise<any> {
  return requestClient.post('/gpu/credentials', data);
}

export async function updateGpuCredentialApi(
  credId: string,
  data: any,
): Promise<any> {
  return requestClient.put(`/gpu/credentials/${credId}`, data);
}

export async function deleteGpuCredentialApi(credId: string): Promise<any> {
  return requestClient.delete(`/gpu/credentials/${credId}`);
}

/** 取单条凭据（含解密后密码，用于回填表单） */
export async function getGpuCredentialApi(credId: string): Promise<any> {
  return requestClient.get(`/gpu/credentials/${credId}`);
}
