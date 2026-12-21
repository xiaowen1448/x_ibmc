/** 资产库 / 系统配置 / 知识库接口（/api/assets、/api/settings、/api/models、/api/os-catalog、/api/images、/api/unattended、/api/preos）。 */

import { requestClient } from '#/api/request';
import { uploadFile } from '#/api/upload';

export type AssetKind = 'image' | 'driver' | 'tool';

export interface AssetItem {
  id: string;
  kind: AssetKind;
  name: string;
  path: string;
  meta: Record<string, any>;
  created_at: string;
}

export interface MediaSettings {
  iso_dir: string;
  media_base_url: string;
  default_iso_dir: string;
  images: { name: string; size_gb: number; path: string }[];
}

export interface CredentialItem {
  vendor: string;
  label: string;
  username: string;
  password_mask: string;
  has_password: boolean;
  customized: boolean;
  builtin_username: string;
  bios_password_mask: string;
  has_bios_password: boolean;
}

export interface AccountItem {
  id: string;
  username: string;
  scope: 'ibmc' | 'os';
  vendor: string;
  system_type: 'windows' | 'linux';
  distro: string;
  note: string;
  password_mask: string;
  has_password: boolean;
}

export async function listAccountsApi(): Promise<AccountItem[]> {
  const result = await requestClient.get<{ items: AccountItem[] }>('/settings/accounts');
  return result?.items ?? [];
}

export async function createAccountApi(data: {
  username: string;
  password: string;
  scope: 'ibmc' | 'os';
  vendor?: string;
  system_type?: 'windows' | 'linux';
  distro?: string;
  note?: string;
}): Promise<AccountItem[]> {
  const result = await requestClient.post<{ items: AccountItem[] }>('/settings/accounts', data);
  return result?.items ?? [];
}

export async function deleteAccountApi(accountId: string): Promise<AccountItem[]> {
  const result = await requestClient.delete<{ items: AccountItem[] }>(`/settings/accounts/${encodeURIComponent(accountId)}`);
  return result?.items ?? [];
}

export async function updateAccountApi(accountId: string, data: {
  username: string;
  password?: string | null;
  scope: 'ibmc' | 'os';
  vendor?: string;
  system_type?: 'windows' | 'linux';
  distro?: string;
  note?: string;
}): Promise<AccountItem[]> {
  const result = await requestClient.put<{ items: AccountItem[] }>(`/settings/accounts/${encodeURIComponent(accountId)}`, data);
  return result?.items ?? [];
}

export async function resolveAccountApi(accountId: string): Promise<{ username: string; password: string; note: string }> {
  const result = await requestClient.get<{ credential: { username: string; password: string; note: string } }>(`/settings/accounts/${encodeURIComponent(accountId)}/resolve`);
  return result.credential;
}

// ---------------- 资产 ----------------

export async function listAssetsApi(kind?: AssetKind): Promise<AssetItem[]> {
  return requestClient.get<AssetItem[]>('/assets', { params: { kind } });
}

export async function createAssetApi(data: {
  kind: AssetKind;
  name: string;
  path: string;
  meta?: Record<string, any>;
}): Promise<AssetItem> {
  return requestClient.post<AssetItem>('/assets', data);
}

export async function deleteAssetApi(assetId: string): Promise<{ deleted: boolean }> {
  return requestClient.delete<{ deleted: boolean }>(`/assets/${assetId}`);
}

// ---------------- 媒体配置 ----------------

export async function getMediaSettingsApi(): Promise<MediaSettings> {
  return requestClient.get<MediaSettings>('/settings/media');
}

export async function saveMediaSettingsApi(data: {
  iso_dir?: string;
  media_base_url?: string;
}): Promise<MediaSettings> {
  return requestClient.put<MediaSettings>('/settings/media', data);
}

// ---------------- 厂商默认凭据 ----------------
// 后端统一返回 { ok, items: [...] }，这里解包成数组，页面直接当列表用。

export async function getCredentialsApi(): Promise<CredentialItem[]> {
  const res = await requestClient.get<{ items: CredentialItem[] }>(
    '/settings/credentials',
  );
  return res?.items ?? [];
}

export async function saveCredentialsApi(data: {
  credentials: Record<string, { username: string; password?: string | null }>;
  bios_passwords: Record<string, string | null>;
}): Promise<CredentialItem[]> {
  const res = await requestClient.put<{ items: CredentialItem[] }>(
    '/settings/credentials',
    data,
  );
  return res?.items ?? [];
}

export async function resolveVendorCredentialsApi(): Promise<{
  vendor: string;
  label: string;
  username: string;
  password: string;
  customized: boolean;
}[]> {
  const result = await requestClient.get<{ items: {
    vendor: string;
    label: string;
    username: string;
    password: string;
    customized: boolean;
  }[] }>('/settings/credentials/resolve');
  return result?.items ?? [];
}

export async function resetCredentialsApi(
  vendors?: string[],
): Promise<CredentialItem[]> {
  const res = await requestClient.post<{ items: CredentialItem[] }>(
    '/settings/credentials/reset',
    { vendors },
  );
  return res?.items ?? [];
}

export async function applyCredentialsApi(data: {
  only_missing?: boolean;
  fix_vendor?: boolean;
}): Promise<any> {
  return requestClient.post('/settings/credentials/apply-to-bmcs', data);
}

// ---------------- 知识库 ----------------

export async function listVendorsApi(): Promise<Record<string, any>> {
  return requestClient.get('/vendors');
}

export interface ServerModelSummary {
  key: string;
  name: string;
  vendor: string;
  form_factor: string;
  custom?: boolean;
}

export async function listModelsApi(): Promise<ServerModelSummary[]> {
  return requestClient.get('/models');
}

export async function getModelApi(key: string): Promise<Record<string, any>> {
  return requestClient.get(`/models/${encodeURIComponent(key)}`);
}

export async function saveModelApi(data: Record<string, any>): Promise<Record<string, any>> {
  return requestClient.post('/models', data);
}

export async function deleteModelApi(key: string): Promise<{ ok: boolean }> {
  return requestClient.delete(`/models/${encodeURIComponent(key)}`);
}

export async function listOsCatalogApi(): Promise<any> {
  return requestClient.get('/os-catalog');
}

export async function listImagesApi(): Promise<{
  dir: string;
  count: number;
  images: { name: string; size_gb: number; path: string }[];
}> {
  return requestClient.get('/images');
}

export async function listLocalImagesApi(searchPaths?: string): Promise<any> {
  return requestClient.get('/images/local', {
    params: { search_paths: searchPaths },
  });
}

export async function copyLocalImageApi(localPath: string): Promise<any> {
  return requestClient.post('/images/copy-local', { local_path: localPath });
}

// ---------------- 无人值守 / preos ----------------

export async function createUnattendedApi(data: any): Promise<any> {
  return requestClient.post('/unattended/configs', data);
}

export async function listUnattendedApi(): Promise<any> {
  return requestClient.get('/unattended');
}

export async function getUnattendedApi(taskId: string): Promise<string> {
  return requestClient.get<string>(`/unattended/${taskId}`);
}

export async function deleteUnattendedApi(taskId: string): Promise<{ ok: boolean }> {
  return requestClient.delete<{ ok: boolean }>(`/unattended/${taskId}`);
}

export async function createRaidScriptApi(data: any): Promise<any> {
  return requestClient.post('/preos/raid-scripts', data);
}

export async function createBootScriptApi(data: any): Promise<any> {
  return requestClient.post('/preos/boot-scripts', data);
}


export async function listPreosScriptsApi(): Promise<any> {
  return requestClient.get('/preos/scripts');
}

export async function getPreosScriptApi(taskId: string): Promise<string> {
  return requestClient.get<string>(`/preos/scripts/${taskId}`);
}

export async function deletePreosScriptApi(taskId: string): Promise<{ ok: boolean }> {
  return requestClient.delete<{ ok: boolean }>(`/preos/scripts/${taskId}`);
}

// ---------------- 界面品牌（左上角 logo / 名称 / 标题） ----------------

export interface BrandSettings {
  /** 左上角短名（侧边栏 logo 旁显示） */
  name: string;
  /** 控制台完整标题（浏览器标签等） */
  title: string;
  /** 自定义 logo 地址；未上传时为空串，前端沿用框架内置图标 */
  logo_url: string;
  has_logo: boolean;
  default_name: string;
  default_title: string;
}

export async function getBrandSettingsApi(): Promise<BrandSettings> {
  return requestClient.get<BrandSettings>('/settings/ui');
}

export async function saveBrandSettingsApi(data: {
  name?: string;
  title?: string;
}): Promise<BrandSettings> {
  return requestClient.put<BrandSettings>('/settings/ui', data);
}

/** 上传自定义 logo（multipart），成功后返回最新品牌配置。 */
export async function uploadBrandLogoApi(
  file: File,
  onProgress?: (percent: number) => void,
): Promise<BrandSettings> {
  return uploadFile('/settings/ui/logo', file, { onProgress });
}

/** 删除自定义 logo，恢复框架内置图标。 */
export async function deleteBrandLogoApi(): Promise<BrandSettings> {
  return requestClient.delete<BrandSettings>('/settings/ui/logo');
}
