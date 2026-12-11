import { requestClient } from '#/api/request';

export interface DhcpConfig {
  enabled: boolean;
  bind_ip: string;
  port: number;
  pool_start: string;
  pool_end: string;
  subnet_mask: string;
  router: string;
  dns_servers: string[];
  domain_name: string;
  ntp_servers: string[];
  lease_seconds: number;
  static_bindings: Record<string, string>;
  boot_file: string;
  next_server: string;
  pxe_only: boolean;
  opt43: string;
  pxe_opts: string;
}

export interface DhcpLease {
  mac: string;
  ip: string;
  hostname: string;
  expires: number;
  expired: boolean;
  static: boolean;
}

export async function getDhcpStatusApi(): Promise<any> {
  return requestClient.get('/dhcp-server/status');
}

export async function getDhcpConfigApi(): Promise<DhcpConfig> {
  const res = await requestClient.get<{ config: DhcpConfig }>('/dhcp-server/config');
  return res.config;
}

export async function saveDhcpConfigApi(data: Partial<DhcpConfig>): Promise<any> {
  return requestClient.put('/dhcp-server/config', data);
}

export async function startDhcpApi(): Promise<any> {
  return requestClient.post('/dhcp-server/start');
}

export async function stopDhcpApi(): Promise<any> {
  return requestClient.post('/dhcp-server/stop');
}

export async function restartDhcpApi(): Promise<any> {
  return requestClient.post('/dhcp-server/restart');
}

export async function listDhcpLeasesApi(): Promise<DhcpLease[]> {
  const res = await requestClient.get<{ items: DhcpLease[] }>('/dhcp-server/leases');
  return res.items ?? [];
}

export async function saveDhcpBindingsApi(bindings: Record<string, string>): Promise<any> {
  return requestClient.put('/dhcp-server/bindings', { bindings });
}

export async function listDhcpLogsApi(limit = 200): Promise<any[]> {
  const res = await requestClient.get<{ items: any[] }>('/dhcp-server/logs', { params: { limit } });
  return res.items ?? [];
}
