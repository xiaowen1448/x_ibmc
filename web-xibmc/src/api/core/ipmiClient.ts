import { requestClient } from '#/api/request';

export interface IpmiClientSettings {
  enabled: boolean;
  source_url: string;
  branch: string;
  binary_path: string;
  install_path: string;
  dependencies: string;
  configure_command: string;
  build_command: string;
  install_command: string;
  verify_command: string;
}

export interface IpmiClientStatus {
  available: boolean;
  binary_path: string;
  version: string;
  source_imported: boolean;
  source_path: string;
  error: string;
}

export async function getIpmiClientApi(): Promise<{ settings: IpmiClientSettings; status: IpmiClientStatus }> {
  return requestClient.get('/ipmi-client');
}

export async function saveIpmiClientApi(data: Partial<IpmiClientSettings>): Promise<any> {
  return requestClient.put('/ipmi-client', data);
}

export async function detectIpmiClientApi(): Promise<IpmiClientStatus> {
  return requestClient.post('/ipmi-client/detect');
}

export async function importIpmiSourceApi(): Promise<any> {
  return requestClient.post('/ipmi-client/import-source', undefined, { timeout: 960_000 });
}
