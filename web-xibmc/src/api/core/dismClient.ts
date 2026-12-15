import { requestClient } from '#/api/request';

export interface DismClientSettings {
  enabled: boolean;
  source_url: string;
  branch: string;
  binary_path: string;
  architecture: 'x86' | 'x64' | 'arm64';
  working_directory: string;
  log_path: string;
  verify_command: string;
}

export interface DismClientStatus {
  available: boolean;
  binary_path: string;
  version: string;
  output: string;
  source_imported: boolean;
  source_path: string;
  error: string;
}

export async function getDismClientApi(): Promise<{ settings: DismClientSettings; status: DismClientStatus }> {
  return requestClient.get('/dism-client');
}

export async function saveDismClientApi(data: Partial<DismClientSettings>): Promise<any> {
  return requestClient.put('/dism-client', data);
}

export async function detectDismClientApi(): Promise<DismClientStatus> {
  return requestClient.post('/dism-client/detect');
}

export async function importDismSourceApi(): Promise<any> {
  return requestClient.post('/dism-client/import-source', undefined, { timeout: 960_000 });
}
