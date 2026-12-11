import { requestClient } from '#/api/request';

export interface DnsRecord {
  name: string;
  type: 'A' | 'AAAA' | 'CNAME' | 'PTR';
  value: string;
  ttl: number;
}

export interface DnsConfig {
  enabled: boolean;
  bind_ip: string;
  port: number;
  records: DnsRecord[];
  forwarders: string[];
}

export interface SntpConfig {
  enabled: boolean;
  bind_ip: string;
  port: number;
  stratum: number;
  refid: string;
  offset_seconds: number;
}

export interface SyslogConfig {
  enabled: boolean;
  bind_ip: string;
  port: number;
  file: string;
  save_to_file: boolean;
  max_messages: number;
}

export interface TftpClientPayload {
  host: string;
  port: number;
  remote_file: string;
  local_file: string;
  blksize: number;
  timeout: number;
  retries: number;
}

export async function getTftpd64StatusApi(): Promise<any> {
  return requestClient.get('/tftpd64/status');
}

export async function getDnsStatusApi(): Promise<any> {
  return requestClient.get('/tftpd64/dns/status');
}

export async function getDnsConfigApi(): Promise<DnsConfig> {
  const res = await requestClient.get<{ config: DnsConfig }>('/tftpd64/dns/config');
  return res.config;
}

export async function saveDnsConfigApi(data: Partial<DnsConfig>): Promise<any> {
  return requestClient.put('/tftpd64/dns/config', data);
}

export async function startDnsApi(): Promise<any> {
  return requestClient.post('/tftpd64/dns/start');
}

export async function stopDnsApi(): Promise<any> {
  return requestClient.post('/tftpd64/dns/stop');
}

export async function restartDnsApi(): Promise<any> {
  return requestClient.post('/tftpd64/dns/restart');
}

export async function listDnsLogsApi(): Promise<any[]> {
  const res = await requestClient.get<{ items: any[] }>('/tftpd64/dns/logs');
  return res.items ?? [];
}

export async function getSntpStatusApi(): Promise<any> {
  return requestClient.get('/tftpd64/sntp/status');
}

export async function getSntpConfigApi(): Promise<SntpConfig> {
  const res = await requestClient.get<{ config: SntpConfig }>('/tftpd64/sntp/config');
  return res.config;
}

export async function saveSntpConfigApi(data: Partial<SntpConfig>): Promise<any> {
  return requestClient.put('/tftpd64/sntp/config', data);
}

export async function startSntpApi(): Promise<any> {
  return requestClient.post('/tftpd64/sntp/start');
}

export async function stopSntpApi(): Promise<any> {
  return requestClient.post('/tftpd64/sntp/stop');
}

export async function restartSntpApi(): Promise<any> {
  return requestClient.post('/tftpd64/sntp/restart');
}

export async function listSntpLogsApi(): Promise<any[]> {
  const res = await requestClient.get<{ items: any[] }>('/tftpd64/sntp/logs');
  return res.items ?? [];
}

export async function getSyslogStatusApi(): Promise<any> {
  return requestClient.get('/tftpd64/syslog/status');
}

export async function getSyslogConfigApi(): Promise<SyslogConfig> {
  const res = await requestClient.get<{ config: SyslogConfig }>('/tftpd64/syslog/config');
  return res.config;
}

export async function saveSyslogConfigApi(data: Partial<SyslogConfig>): Promise<any> {
  return requestClient.put('/tftpd64/syslog/config', data);
}

export async function startSyslogApi(): Promise<any> {
  return requestClient.post('/tftpd64/syslog/start');
}

export async function stopSyslogApi(): Promise<any> {
  return requestClient.post('/tftpd64/syslog/stop');
}

export async function restartSyslogApi(): Promise<any> {
  return requestClient.post('/tftpd64/syslog/restart');
}

export async function listSyslogMessagesApi(): Promise<any[]> {
  const res = await requestClient.get<{ items: any[] }>('/tftpd64/syslog/messages');
  return res.items ?? [];
}

export async function clearSyslogMessagesApi(): Promise<void> {
  await requestClient.post('/tftpd64/syslog/clear');
}

export async function downloadSyslogApi(): Promise<void> {
  const { downloadFile } = await import('#/api/download');
  await downloadFile('/tftpd64/syslog/download', { filename: 'syslog-messages.log' });
}

export async function listSyslogLogsApi(): Promise<any[]> {
  const res = await requestClient.get<{ items: any[] }>('/tftpd64/syslog/logs');
  return res.items ?? [];
}

export async function tftpClientDownloadApi(data: TftpClientPayload): Promise<any> {
  return requestClient.post('/tftpd64/client/download', data);
}

export async function tftpClientUploadApi(data: TftpClientPayload): Promise<any> {
  return requestClient.post('/tftpd64/client/upload', data);
}
