import { requestClient } from '#/api/request';

export interface OpenGaussVersion {
  value: string;
  label: string;
  description: string;
  recommended: boolean;
}

export interface OpenGaussHostPayload {
  host?: string;
  port?: number;
  username?: string;
  password?: string;
  credential_id?: string;
}

export interface OpenGaussInstallPayload extends OpenGaussHostPayload {
  version: string;
  db_password: string;
  hostname?: string;
}

export interface OpenGaussTask {
  id: string;
  kind: string;
  status: string;
  targets: string[];
  params: Record<string, any>;
  message: string;
  progress: number;
  result: any;
  created_at: string;
  updated_at: string;
}

export async function getOpenGaussMetaApi(): Promise<{
  versions: OpenGaussVersion[];
  requirements: Record<string, any>;
}> {
  return requestClient.get('/opengauss/meta');
}

export async function testOpenGaussSshApi(
  data: OpenGaussHostPayload,
): Promise<any> {
  return requestClient.post('/opengauss/ssh-test', data);
}

export async function probeOpenGaussApi(
  data: OpenGaussHostPayload,
): Promise<any> {
  return requestClient.post('/opengauss/probe', data);
}

export async function installOpenGaussApi(
  data: OpenGaussInstallPayload,
): Promise<{ ok: boolean; task: OpenGaussTask }> {
  return requestClient.post('/opengauss/install', data);
}

export async function listOpenGaussTasksApi(limit = 100): Promise<{
  items: OpenGaussTask[];
}> {
  return requestClient.get('/opengauss/tasks', { params: { limit } });
}

export async function getOpenGaussTaskApi(taskId: string): Promise<{
  task: OpenGaussTask;
  logs: string[];
  running: boolean;
}> {
  return requestClient.get(`/opengauss/tasks/${taskId}`);
}
