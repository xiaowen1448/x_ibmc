import { requestClient } from '#/api/request';

export interface ImplementationRecord {
  id: string;
  project_name: string;
  customer_name: string;
  device_model: string;
  serial_number: string;
  os_version: string;
  implementation_type: string;
  status: string;
  owner: string;
  implemented_at: string;
  notes: string;
  attachments: Record<string, { name: string; size: number; path: string; url: string }>;
  created_at: string;
  updated_at: string;
}

export type ImplementationPayload = Omit<ImplementationRecord, 'id' | 'attachments' | 'created_at' | 'updated_at'>;

export async function listImplementationRecordsApi(keyword = ''): Promise<ImplementationRecord[]> {
  const res = await requestClient.get<{ items: ImplementationRecord[] }>('/implementation/records', {
    params: { keyword, limit: 500 },
  });
  return res.items ?? [];
}

export async function createImplementationRecordApi(data: ImplementationPayload): Promise<ImplementationRecord> {
  const res = await requestClient.post<{ item: ImplementationRecord }>('/implementation/records', data);
  return res.item;
}

export async function updateImplementationRecordApi(
  id: string,
  data: ImplementationPayload,
): Promise<ImplementationRecord> {
  const res = await requestClient.put<{ item: ImplementationRecord }>(`/implementation/records/${id}`, data);
  return res.item;
}

export async function deleteImplementationRecordApi(id: string): Promise<void> {
  await requestClient.delete(`/implementation/records/${id}`);
}

export async function previewImplementationExcelApi(file: File): Promise<{
  headers: string[];
  items: ImplementationPayload[];
}> {
  const form = new FormData();
  form.append('file', file);
  return requestClient.instance.request({
    url: '/implementation/import/preview',
    method: 'POST',
    data: form,
    headers: { 'Content-Type': 'multipart/form-data' },
    timeout: 0,
  });
}

export async function saveImplementationExcelApi(items: ImplementationPayload[]): Promise<{ count: number }> {
  return requestClient.post('/implementation/import/save', { items });
}

export async function uploadImplementationFileApi(
  id: string,
  kind: 'excel' | 'word',
  file: File,
): Promise<ImplementationRecord['attachments']> {
  const form = new FormData();
  form.append('file', file);
  const res = await requestClient.instance.request<{ attachments: ImplementationRecord['attachments'] }>({
    url: `/implementation/records/${id}/files`,
    method: 'POST',
    data: form,
    headers: { 'Content-Type': 'multipart/form-data' },
    timeout: 0,
    params: { kind },
  });
  return res.data.attachments;
}

export async function previewImplementationRecordApi(id: string): Promise<{
  word: string;
  excel: { name: string; rows: any[][]; total_rows: number }[];
}> {
  return requestClient.get(`/implementation/records/${id}/preview`);
}
