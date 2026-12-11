/** 售后技术支持案例接口（/api/support）。

录入格式固定五列：日志 / 机型 / 系统版本 / 故障原因 / 解决。
查询用一个关键字在五列里全匹配，机型与系统版本另给精确筛选（可叠加）。
 */

import { requestClient } from '#/api/request';

export interface SupportCase {
  id: string;
  /** 日志（原始报错 / 日志片段） */
  log_text: string;
  machine_model: string;
  os_version: string;
  /** 故障原因 */
  fault_cause: string;
  /** 解决办法 */
  resolution: string;
  attachments: SupportAttachment[];
  created_at: string;
  updated_at: string;
}

export interface SupportAttachment {
  name: string;
  size: number;
  path: string;
  url: string;
}

export interface SupportCaseFilters {
  machine_model: string[];
  os_version: string[];
}

export async function listSupportCasesApi(params: {
  keyword?: string;
  machine_model?: string;
  os_version?: string;
  limit?: number;
  offset?: number;
}): Promise<{ items: SupportCase[]; total: number }> {
  const res = await requestClient.get<{ items: SupportCase[]; total: number }>(
    '/support/cases',
    { params },
  );
  return { items: res?.items ?? [], total: res?.total ?? 0 };
}

export async function getSupportCaseFiltersApi(): Promise<SupportCaseFilters> {
  const res = await requestClient.get<SupportCaseFilters>('/support/cases/filters');
  return {
    machine_model: res?.machine_model ?? [],
    os_version: res?.os_version ?? [],
  };
}

export async function getSupportCaseApi(caseId: string): Promise<SupportCase> {
  const res = await requestClient.get<{ item: SupportCase }>(
    `/support/cases/${encodeURIComponent(caseId)}`,
  );
  return res.item;
}

export async function createSupportCaseApi(data: {
  log_text: string;
  machine_model?: string;
  os_version?: string;
  fault_cause: string;
  resolution: string;
}): Promise<SupportCase> {
  const res = await requestClient.post<{ item: SupportCase }>('/support/cases', data);
  return res.item;
}

export async function updateSupportCaseApi(
  caseId: string,
  data: Partial<Pick<SupportCase,
    | 'log_text' | 'machine_model' | 'os_version' | 'fault_cause' | 'resolution'>>,
): Promise<SupportCase> {
  const res = await requestClient.put<{ item: SupportCase }>(
    `/support/cases/${encodeURIComponent(caseId)}`,
    data,
  );
  return res.item;
}

export async function deleteSupportCaseApi(caseId: string): Promise<void> {
  await requestClient.delete(`/support/cases/${encodeURIComponent(caseId)}`);
}

export async function uploadSupportAttachmentsApi(
  caseId: string,
  files: File[],
): Promise<SupportAttachment[]> {
  const form = new FormData();
  for (const file of files) form.append('files', file);
  const res = await requestClient.instance.request<{ attachments: SupportAttachment[] }>({
    url: `/support/cases/${encodeURIComponent(caseId)}/attachments`,
    method: 'POST',
    data: form,
    headers: { 'Content-Type': 'multipart/form-data' },
    timeout: 0,
  });
  return res.data.attachments ?? [];
}

export async function uploadSupportImageApi(file: File): Promise<string> {
  const form = new FormData();
  form.append('file', file);
  const res = await requestClient.instance.request<{ url: string }>({
    url: '/support/images',
    method: 'POST',
    data: form,
    headers: { 'Content-Type': 'multipart/form-data' },
    timeout: 0,
  });
  return res.data.url;
}
