import { requestClient } from '#/api/request';

export interface TftpConfig {
  enabled: boolean;
  bind_ip: string;
  port: number;
  root: string;
  allow_write: boolean;
  allow_overwrite: boolean;
  timeout: number;
  max_retries: number;
  port_range_start: number;
  port_range_end: number;
  option_negotiation: boolean;
}

export async function getTftpStatusApi(): Promise<any> {
  return requestClient.get('/tftp-server/status');
}

export async function getTftpConfigApi(): Promise<TftpConfig> {
  const res = await requestClient.get<{ config: TftpConfig }>('/tftp-server/config');
  return res.config;
}

export async function saveTftpConfigApi(data: Partial<TftpConfig>): Promise<any> {
  return requestClient.put('/tftp-server/config', data);
}

export async function startTftpApi(): Promise<any> {
  return requestClient.post('/tftp-server/start');
}

export async function stopTftpApi(): Promise<any> {
  return requestClient.post('/tftp-server/stop');
}

export async function restartTftpApi(): Promise<any> {
  return requestClient.post('/tftp-server/restart');
}

export async function listTftpFilesApi(): Promise<any[]> {
  const res = await requestClient.get<{ items: any[] }>('/tftp-server/files');
  return res.items ?? [];
}

export async function uploadTftpFileApi(file: File): Promise<any> {
  const form = new FormData();
  form.append('file', file);
  return requestClient.instance.request({
    url: '/tftp-server/files/upload',
    method: 'POST',
    data: form,
    headers: { 'Content-Type': 'multipart/form-data' },
    timeout: 0,
  });
}

export async function deleteTftpFileApi(path: string): Promise<void> {
  const encoded = path.split('/').map(encodeURIComponent).join('/');
  await requestClient.delete(`/tftp-server/files/${encoded}`);
}

export async function listTftpTransfersApi(): Promise<any[]> {
  const res = await requestClient.get<{ items: any[] }>('/tftp-server/transfers');
  return res.items ?? [];
}

export async function listTftpLogsApi(limit = 200): Promise<any[]> {
  const res = await requestClient.get<{ items: any[] }>('/tftp-server/logs', { params: { limit } });
  return res.items ?? [];
}
