/** 压力测试接口（/stress/*）：CPU / 内存 / GPU，客户端与远程两种方式。 */

import { requestClient, silentRequestClient } from '#/api/request';
import { downloadFile } from '#/api/download';

export type StressOs = 'windows' | 'linux';
export type StressMode = 'local' | 'remote';
export type StressKind = 'cpu' | 'x86cpu' | 'armcpu' | 'memory' | 'disk' | 'gpu' | 'nvidia_gpu' | 'ascend_gpu';

export interface DomesticGpuProfile {
  vendor?: string;
  id: string;
  name: string;
  gpu_models: string[];
  systems: string[];
  arch: 'x86_64' | 'aarch64';
  driver_version: string;
  cann_version: string;
  driver_url: string;
  firmware_url?: string;
  cann_url: string;
  cann_ops_url?: string;
  firmware_text?: string;
  cann_text?: string;
  toolkit_cann_version_id?: string;
  toolkit_cann_version?: string;
  compatibility_url: string;
  reference: string;
  verified: boolean;
  hardware_id?: string;
  os_id?: string;
  cann_version_id?: string;
  firmware_cann_version_id?: string;
  firmware_cann_version?: string;
  ascend_user?: string;
  ascend_group?: string;
  driver_id?: string;
  driver_source?: string;
}

export async function listDomesticGpuProfilesApi(): Promise<{ profiles: DomesticGpuProfile[] }> {
  return requestClient.get('/stress/domestic-gpu/profiles');
}

export interface DomesticGpuPackageJob {
  id: string;
  profile_id: string;
  component: 'driver' | 'firmware' | 'cann';
  status: 'running' | 'pausing' | 'paused' | 'success' | 'error';
  started_at: number;
  finished_at: number;
  path: string;
  error: string;
  total_bytes: number;
  downloaded_bytes: number;
  progress: number;
}

export async function listDomesticGpuPackageJobsApi(): Promise<{ jobs: DomesticGpuPackageJob[] }> {
  return requestClient.get('/stress/domestic-gpu/packages/jobs');
}

export async function downloadDomesticGpuPackageApi(profileId: string, component: 'driver' | 'firmware' | 'cann'): Promise<{ ok: boolean; job: DomesticGpuPackageJob }> {
  return requestClient.post('/stress/domestic-gpu/packages/download', { profile_id: profileId, component });
}

export async function pauseDomesticGpuPackageApi(jobId: string): Promise<{ ok: boolean; job: DomesticGpuPackageJob }> {
  return requestClient.post('/stress/domestic-gpu/packages/pause', { job_id: jobId });
}

export async function resumeDomesticGpuPackageApi(jobId: string): Promise<{ ok: boolean; job: DomesticGpuPackageJob }> {
  return requestClient.post('/stress/domestic-gpu/packages/resume', { job_id: jobId });
}

export async function saveDomesticGpuProfileApi(data: Partial<DomesticGpuProfile>, id = ''): Promise<{ ok: boolean; profile: DomesticGpuProfile }> {
  return id
    ? requestClient.put(`/stress/domestic-gpu/profiles/${encodeURIComponent(id)}`, data)
    : requestClient.post('/stress/domestic-gpu/profiles', data);
}

export async function deleteDomesticGpuProfileApi(id: string): Promise<{ ok: boolean }> {
  return requestClient.delete(`/stress/domestic-gpu/profiles/${encodeURIComponent(id)}`);
}

export interface AscendCatalogOption { id: string; name: string; has_run_files?: boolean }
export interface AscendDriverOption extends AscendCatalogOption { cann_id: string; cann_name: string; driver_id: string; driver_name: string; hardware_id: string; hardware_name: string; arch: string; source?: string; package_name?: string }
export interface AscendCatalog {
  cann_versions: { versionId: number | string; versionName: string; publishTime?: string; legacy?: boolean }[];
  hardware_options: AscendCatalogOption[];
  os_options: (AscendCatalogOption & { install_method_id: string })[];
  driver_options: AscendDriverOption[];
  selected_cann_version_id?: string;
  updated_at?: number;
}

export async function getAscendCatalogApi(): Promise<AscendCatalog> {
  return requestClient.get('/stress/domestic-gpu/ascend/catalog');
}

export async function refreshAscendCatalogApi(): Promise<AscendCatalog> {
  return requestClient.post('/stress/domestic-gpu/ascend/refresh', undefined, { timeout: 60_000 });
}

export interface AscendRunfileCatalog {
  firmware: any;
  cann: any;
  generated_at?: string;
}

export interface CatalogUpdateJob {
  id: string;
  kind: string;
  status: 'running' | 'success' | 'error';
  started_at: number;
  finished_at: number;
  message: string;
}

export async function getAscendRunfileCatalogApi(): Promise<AscendRunfileCatalog> {
  return requestClient.get('/stress/domestic-gpu/ascend/runfile-catalog', { timeout: 60_000 });
}

export async function refreshAscendRunfileCatalogApi(): Promise<AscendRunfileCatalog> {
  return requestClient.post('/stress/domestic-gpu/ascend/runfile-catalog/refresh', undefined, { timeout: 300_000 });
}

export async function startAscendRunfileUpdateApi(): Promise<{ ok: boolean; job: CatalogUpdateJob }> {
  return requestClient.post('/stress/domestic-gpu/ascend/runfile-catalog/refresh-async');
}

export async function getAscendRunfileUpdateStatusApi(): Promise<{ ok: boolean; job: CatalogUpdateJob | null }> {
  return requestClient.get('/stress/domestic-gpu/ascend/runfile-catalog/update-status');
}

export async function getAscendOptionsApi(cannVersionId: string, hardwareId = '', arch = '', osId = ''): Promise<AscendCatalog> {
  return requestClient.get('/stress/domestic-gpu/ascend/options', { params: { cann_version_id: cannVersionId, hardware_id: hardwareId, arch, os_id: osId } });
}

export async function resolveAscendDownloadsApi(data: { cann_version_id: string; hardware_id: string; arch: string; os_id: string; driver_id?: string; driver_version?: string; cann_version?: string }): Promise<{ ok: boolean; driver_url: string; firmware_url: string; cann_url: string; cann_ops_url: string; driver_version: string; cann_version: string; driver_id: string; hardware_id: string; hardware_name: string; os_id: string; source?: string }> {
  return requestClient.post('/stress/domestic-gpu/ascend/resolve', data, { timeout: 60_000 });
}

export async function resolveAscendQuickInstallApi(data: { hardware_id: string; arch: string; firmware_cann_version_id: string; cann_version_id: string }): Promise<{
  ok: boolean;
  firmware_text: string;
  cann_text: string;
  firmware_download_url: string;
  driver_download_url: string;
  cann_download_url: string;
  cann_ops_url: string;
  firmware_url: string;
  cann_url: string;
  driver_version: string;
  driver_id: string;
  firmware_cann_version: string;
  cann_version: string;
  hardware_id: string;
  hardware_name: string;
  arch: string;
  saved_file: string;
}> {
  return requestClient.post('/stress/domestic-gpu/ascend/quick-install', data, { timeout: 60_000 });
}

export interface StressDiskOptions {
  filename?: string;
  size?: string;
  rw?: string;
  bs?: string;
  numjobs?: number;
  iodepth?: number;
  ioengine?: string;
  direct?: boolean;
  warmup_sec?: number;
  rwmixread?: number;
  verify?: boolean;
  verify_fatal?: boolean;
  continue_on_error?: boolean;
  fsync?: boolean;
  end_fsync?: boolean;
  rate_iops?: number;
  log_avg_msec?: number;
  time_based?: boolean;
  group_reporting?: boolean;
  rate_mib_s?: number;
  thinktime_us?: number;
  nice?: number;
  cpumask?: string;
  numa_membind?: string;
  clat_percentiles?: boolean;
  repeat?: number;
  unlink?: boolean;
  overwrite?: boolean;
  sparse?: boolean;
  fallocate?: boolean;
  write_barrier?: boolean;
  iodepth_batch?: number;
  iodepth_batch_complete?: number;
  randseed?: number;
  offset?: string;
  area_unit?: string;
  benchmark_mode?: 'custom' | 'as_ssd';
  as_ssd_duration_sec?: number;
  as_ssd_size?: string;
  as_ssd_tests?: string[];
  iodepth_scan_values?: number[];
  numjobs_scan_values?: number[];
  as_ssd_test_configs?: Record<string, { label: string; bs: string; bssplit?: string; numjobs: number; iodepth: number; rwmixread?: number; duration_sec: number }>;
  result_metrics?: string[];
}

export interface StressRunSummary {
  id: string;
  mode: StressMode;
  os: StressOs;
  system_type: 'windows' | 'linux' | 'adaptive';
  distro: string;
  kind: StressKind;
  host: string;
  duration_min: number;
  status: string;
  command: string;
  started_at: number;
  finished_at: number;
  result: Record<string, any>;
}

export interface StressHost {
  id: string;
  name: string;
  host: string;
  port: number;
  username: string;
  os: StressOs;
    system_type: 'windows' | 'linux' | 'adaptive';
  distro: string;
  detected_distro: string;
  detected_system: string;
  os_version: string;
  arch: string;
  transport: 'ssh' | 'winrm';
  note: string;
  created_at: number;
  connection_status: 'not_logged_in' | 'connecting' | 'connected' | 'disconnected';
  message: string;
  tools: Record<string, any>;
  last_login_at: number;
  task_status: string;
  active_run_id: string;
  last_run_id: string;
  kinds: StressKind[];
  duration_min: number;
  percent: number;
  workers: number;
  cpu_method: string;
  cpu_duration_min?: number;
  memory_duration_min?: number;
  mem_mb: number;
  gpu_index: number;
  tool: string;
  exe_path: string;
  parameter_id: string;
  disk_options?: StressDiskOptions;
  result_template_id?: string;
  result_template_ids?: string[];
  gpu_install_enabled?: boolean;
  gpu_profile_id?: string;
  ascend_profile_id?: string;
  gpu_vendor?: string;
}

export type StressHostPayload = Partial<StressHost> & { password?: string };

export interface StressRuntimePayload {
  mode: StressMode;
  host_id?: string;
  kinds: StressKind[];
  duration_min: number;
  percent: number;
  workers?: number;
  cpu_method?: string;
  cpu_duration_min?: number;
  memory_duration_min?: number;
  mem_mb?: number;
  gpu_index?: number;
  exe_path?: string;
  tool?: string;
  disk_options?: StressDiskOptions;
  result_template_id?: string;
  result_template_ids?: string[];
}

export interface StressMetric {
  timestamp: number;
  cpu_percent: number;
  memory_total_bytes: number;
  memory_used_bytes: number;
  memory_available_bytes: number;
  disk_read_bytes_sec?: number;
  disk_write_bytes_sec?: number;
  gpus: {
    index: number;
    utilization: number;
    memory_used_mb: number;
    memory_total_mb: number;
    temperature_c: number;
  }[];
}

export interface StressRuntimeRun extends StressRunSummary {
  host_id: string;
  hostname: string;
  kinds: StressKind[];
  metrics: StressMetric[];
  log_count: number;
  logs?: string[];
  tool: string;
  result_template_id?: string;
  result_template_format?: string;
  parameter_summary?: Record<string, any>;
  stop_requested_at?: number;
  stop_reason?: string;
  elapsed_sec?: number;
  progress?: number;
  current_step?: string;
  steps?: { key: string; kind: string; label: string; status: string }[];
}

export interface StressTask {
  id: string;
  name: string;
  mode: StressMode;
  host_id: string;
  kinds: StressKind[];
  duration_min: number;
  percent: number;
  workers: number;
  cpu_method: string;
  mem_mb: number;
  gpu_index: number;
  tool: string;
  exe_path: string;
  disk_options?: StressDiskOptions;
  last_run_id?: string;
  last_status?: string;
  created_at: number;
  updated_at: number;
}

export interface StressTool {
  id: string;
  name: string;
  description: string;
  system_types: string[];
  dependencies: string;
  dependency_status: { name: string; configured: boolean | null; detail: string }[];
  hardware_types: string[];
  command: string;
  kind_commands: Record<string, string>;
  build_command: string;
  install_script: string;
  uninstall_script: string;
  install_timeout: number;
  uninstall_timeout: number;
  source_name: string;
  source_text: string;
  binary_name: string;
  has_source: boolean;
  has_binary: boolean;
  kinds: StressKind[];
  duration_min: number;
  percent: number;
  mem_mb: number;
  workers: number;
  cpu_method: string;
  gpu_index: number;
  result_fields: string[];
  builtin_tool: string;
  source_id: string;
  source_ids?: string[];
  gpu_profile_id: string;
  host_id: string;
  disk_options?: StressDiskOptions;
  result_template_id?: string;
  result_template_ids?: string[];
}

export interface StressSource {
  id: string;
  name: string;
  type: 'files' | 'folder' | 'archive' | 'url' | 'git' | 'local';
  location: string;
  artifact_type?: 'source' | 'binary' | 'archive';
  architectures?: string[];
  status?: 'pending' | 'downloading' | 'pausing' | 'paused' | 'success' | 'error';
  progress?: number;
  filename?: string;
  error?: string;
  available?: boolean;
  file_count: number;
  size_bytes: number;
  kinds: StressKind[];
  system_types: string[];
  dependencies: string;
  build_command: string;
  kind_commands: Record<string, string>;
  result_fields: string[];
  created_at: number;
  precompiled?: { binary_name: string; os_family: string; os_version: string; arch: string; size_bytes: number; path: string }[];
}

export interface StressInstallJob {
  id: string;
  host_id: string;
  tool_id: string;
  source_id?: string;
  tool_name?: string;
  source_name?: string;
  failed_step?: string;
  status: 'running' | 'paused' | 'stopped' | 'done' | 'failed';
  progress: number;
  current_step: string;
  logs: string[];
  steps: {
    key: string;
    title: string;
    status: 'pending' | 'running' | 'done' | 'failed' | 'skipped';
    started_at: number;
    finished_at: number;
  }[];
  tools: Record<string, any>;
  error: string;
  created_at: number;
  updated_at: number;
  component_progress?: Record<string, { downloaded: number; total: number; percent: number; status: string; package?: GpuPackage }>;
}

export interface ButtonScriptConfig {
  action: 'install' | 'uninstall' | 'check' | 'stop_install' | 'start' | 'stop' | 'install_gpu_burn' | 'uninstall_gpu_burn' | 'install_nvidia' | 'uninstall_nvidia' | 'install_ascend' | 'uninstall_ascend' | 'check_ascend' | 'check_nvidia_driver' | 'check_nvidia_cuda' | 'check_ascend_driver' | 'check_ascend_cann' | 'ascend_fetch_packages' | 'ascend_configure_user' | 'ascend_install_driver' | 'ascend_install_dependencies' | 'ascend_install_cann' | 'ascend_verify_cann' | 'ascend_uninstall_cann' | 'ascend_uninstall_driver' | 'ascend_verify_uninstall';
  label: string;
  target: string;
  mode: string;
  description: string;
  placeholders: string;
  default_script: string;
  enabled: boolean;
  script: string;
  timeout: number;
  customized: boolean;
}

export interface OperationLog {
  id: string;
  timestamp: number;
  method: string;
  path: string;
  status: number;
  duration_ms: number;
  message: string;
}

export interface StressToolPreset {
  id: string;
  name: string;
  kinds: StressKind[];
  tool: string;
  duration_min: number;
  percent: number;
  mem_mb?: number;
  workers?: number;
  cpu_method?: string;
  gpu_index?: number;
  system_types: string[];
  dependencies: string;
  hardware_types: string[];
  command: string;
  result_fields: string[];
  sample_result: Record<string, any>;
  source_log: string;
  source_ids?: string[];
  gpu_profile_id?: string;
  disk_options?: StressDiskOptions;
  result_template_id?: string;
  result_template_ids?: string[];
}

export interface StressResultTemplate {
  id: string;
  name: string;
  kind: 'cpu' | 'memory' | 'gpu' | 'disk';
  kinds?: ('cpu' | 'memory' | 'gpu' | 'disk')[];
  format: 'json' | 'markdown' | 'html' | 'text' | 'xlsx';
  title: string;
  include_metadata: boolean;
  include_result: boolean;
  include_logs: boolean;
  include_raw: boolean;
  enabled: boolean;
  fields: string[];
}

export async function listStressResultTemplatesApi(): Promise<{ templates: StressResultTemplate[] }> {
  return requestClient.get('/stress/result-templates');
}

export async function saveStressResultTemplateApi(data: Omit<StressResultTemplate, 'id'>, templateId = ''): Promise<{ template: StressResultTemplate }> {
  return templateId
    ? requestClient.put(`/stress/result-templates/${encodeURIComponent(templateId)}`, data)
    : requestClient.post('/stress/result-templates', data);
}

export async function deleteStressResultTemplateApi(templateId: string): Promise<any> {
  return requestClient.delete(`/stress/result-templates/${encodeURIComponent(templateId)}`);
}

export async function listStressHostsApi(): Promise<{ hosts: StressHost[] }> {
  return requestClient.get('/stress/hosts');
}

export async function getStressHostCredentialApi(hostId: string): Promise<{ username: string; password: string }> {
  return requestClient.get(`/stress/hosts/${encodeURIComponent(hostId)}/credential`);
}

export async function scanStressHostsApi(data: { targets: { mode: 'cidr' | 'range'; cidr?: string; start?: string; end?: string }[]; ports: number[]; timeout: number }): Promise<{ ok: boolean; hosts: { host: string; open_ports: number[]; transport: 'ssh' | 'winrm'; port: number }[]; count: number }> {
  return requestClient.post('/stress/hosts/scan', data, { timeout: 600_000 });
}

export async function saveStressHostApi(data: StressHostPayload): Promise<any> {
  return requestClient.post('/stress/hosts', data);
}

export async function updateStressHostApi(hostId: string, data: StressHostPayload): Promise<any> {
  return requestClient.put(`/stress/hosts/${encodeURIComponent(hostId)}`, data);
}

export async function deleteStressHostApi(hostId: string): Promise<any> {
  return requestClient.delete(`/stress/hosts/${encodeURIComponent(hostId)}`);
}

export async function loginStressHostApi(hostId: string): Promise<any> {
  return requestClient.post(`/stress/hosts/${encodeURIComponent(hostId)}/login`);
}

export async function installStressHostToolsApi(hostId: string, toolId = '', sourceId = ''): Promise<{ ok: boolean; job_id: string }> {
  return requestClient.post(`/stress/hosts/${encodeURIComponent(hostId)}/install-tools`, {}, { params: { ...(toolId ? { tool_id: toolId } : {}), ...(sourceId ? { source_id: sourceId } : {}) } });
}

export async function checkStressHostToolsApi(hostId: string, toolId = '', sourceId = '', component = '', vendor = ''): Promise<{
  ok: boolean;
  available: boolean;
  checks: { name: string; ok: boolean; required?: boolean; detail: string }[];
  tools?: { name: string; ok: boolean; detail: string }[];
  display_checks?: { name: string; ok: boolean; detail: string }[];
  tool_states?: Record<string, { ok: boolean; detail: string; name: string }>;
  host?: StressHost;
}> {
  return requestClient.post(`/stress/hosts/${encodeURIComponent(hostId)}/check-tools`, undefined, { timeout: 120_000, params: { ...(toolId ? { tool_id: toolId } : {}), ...(sourceId ? { source_id: sourceId } : {}), ...(component ? { component, vendor } : {}) } });
}

export async function getStressHostMetricsApi(hostId: string): Promise<StressMetric> {
  return requestClient.get(`/stress/hosts/${encodeURIComponent(hostId)}/metrics`, { timeout: 60_000 });
}

export async function getStressInstallJobApi(jobId: string): Promise<StressInstallJob> {
  return requestClient.get(`/stress/install-jobs/${encodeURIComponent(jobId)}`);
}

export async function listStressInstallJobsApi(hostId = ''): Promise<{ jobs: StressInstallJob[] }> {
  return requestClient.get('/stress/install-jobs', { params: { host_id: hostId } });
}

export async function listButtonScriptsApi(): Promise<{ configs: ButtonScriptConfig[] }> {
  return requestClient.get('/stress/button-scripts');
}

export async function saveButtonScriptApi(action: string, data: { enabled: boolean; script: string; timeout: number }): Promise<any> {
  return requestClient.put(`/stress/button-scripts/${encodeURIComponent(action)}`, data);
}

export async function resetButtonScriptApi(action: string): Promise<any> {
  return requestClient.post(`/stress/button-scripts/${encodeURIComponent(action)}/reset`);
}

export async function runHostButtonScriptApi(hostId: string, action: 'install_gpu_burn' | 'uninstall_gpu_burn' | 'install_nvidia' | 'uninstall_nvidia' | 'install_ascend' | 'uninstall_ascend' | 'check_ascend' | 'check_nvidia_driver' | 'check_nvidia_cuda' | 'check_ascend_driver' | 'check_ascend_cann' | 'ascend_fetch_packages' | 'ascend_configure_user' | 'ascend_install_driver' | 'ascend_install_dependencies' | 'ascend_install_cann' | 'ascend_verify_cann' | 'ascend_uninstall_cann' | 'ascend_uninstall_driver' | 'ascend_verify_uninstall'): Promise<{ ok: boolean; job_id: string }> {
  return requestClient.post(`/stress/hosts/${encodeURIComponent(hostId)}/button-scripts/${encodeURIComponent(action)}`, undefined, { timeout: 120_000 });
}

export async function stopStressInstallJobApi(jobId: string): Promise<{ ok: boolean; job_id: string }> {
  return requestClient.post(`/stress/install-jobs/${encodeURIComponent(jobId)}/stop`);
}

export async function listOperationLogsApi(limit = 200): Promise<{ logs: OperationLog[] }> {
  return requestClient.get('/stress/operation-logs', { params: { limit } });
}

export async function recordStressOperationApi(data: { action: string; host_id?: string; status?: number; message?: string }): Promise<any> {
  return requestClient.post('/stress/operation-logs', data);
}

export async function listStressSourcesApi(): Promise<{ sources: StressSource[] }> {
  return requestClient.get('/stress/sources');
}

export interface GpuProfile {
  vendor?: string;
  id: string;
  name: string;
  driver_version: string;
  cuda_version: string;
  minimum_driver: string;
  arch: string;
  driver_url: string;
  cuda_url: string;
  reference: string;
  tested: string[];
  chapters: { title: string; reference: string; tests: string }[];
  systems: string[];
  gpu_models: string[];
}

export interface GpuPackage {
  id: string;
  name: string;
  path: string;
  kind: 'driver' | 'cuda' | 'ascend_driver' | 'ascend_firmware' | 'ascend_cann' | 'other';
  version: string;
  size_bytes: number;
  modified_at: number;
  directory: string;
  valid: boolean;
  integrity_error: string;
}

export interface GpuPackageProgress {
  component?: string;
  phase?: 'download_progress' | 'upload_progress';
  file: string;
  remote_path?: string;
  status: 'downloading' | 'verifying' | 'uploading' | 'done' | 'skipped';
  percent: number;
  uploaded?: number;
  downloaded?: number;
  total: number;
  sha256?: string;
  message?: string;
}

export interface GpuStepPackageProgress {
  component?: string;
  file: string;
  download_progress?: GpuPackageProgress;
  upload_progress?: GpuPackageProgress;
}

export interface GpuJob {
  id: string;
  kind: 'install' | 'uninstall' | 'download';
  host_id: string;
  status: 'running' | 'paused' | 'stopped' | 'done' | 'failed';
  progress: number;
  logs: string[];
  steps: {
    key: string;
    title: string;
    status: 'pending' | 'running' | 'done' | 'failed' | 'skipped' | 'warning';
    started_at: number;
    finished_at: number;
    error?: string;
    version?: string;
    warning?: string;
    output?: string;
    download_progress?: GpuPackageProgress;
    upload_progress?: GpuPackageProgress;
    package_progress?: Record<string, GpuStepPackageProgress>;
  }[];
  error: string;
  created_at: number;
  finished_at: number;
  updated_at: number;
  profile?: GpuProfile;
  components?: ('driver' | 'cuda' | 'firmware' | 'cann')[];
  vendor?: 'nvidia' | 'ascend';
  name?: string;
  package?: GpuPackage;
  filename?: string;
  system_version?: string;
  tools?: Record<string, any>;
  component_progress?: Record<string, { downloaded: number; total: number; percent: number; status: string; package?: GpuPackage }>;
  download_progress?: GpuPackageProgress;
  upload_progress?: GpuPackageProgress;
}

export async function listGpuProfilesApi(): Promise<{ profiles: GpuProfile[] }> {
  return requestClient.get('/stress/gpu/profiles');
}

export async function saveGpuProfileApi(data: Omit<GpuProfile, 'id' | 'tested' | 'chapters'>): Promise<any> {
  return requestClient.post('/stress/gpu/profiles', data);
}

export async function updateGpuProfileApi(profileId: string, data: Omit<GpuProfile, 'id' | 'tested' | 'chapters'>): Promise<any> {
  return requestClient.put(`/stress/gpu/profiles/${encodeURIComponent(profileId)}`, data);
}

export async function deleteGpuProfileApi(profileId: string): Promise<any> {
  return requestClient.delete(`/stress/gpu/profiles/${encodeURIComponent(profileId)}`);
}

export async function listOfficialGpuVersionsApi(refresh = false, arch = ''): Promise<{ driver_versions: string[]; cuda_versions: string[]; cuda_archives: Record<string, string>; systems: { id: string; label: string; versions: { id: string; label: string; available?: boolean }[] }[]; updated_at: number; compatibility_summary?: { compatible: boolean; message: string } }> {
  return requestClient.get('/stress/gpu/official-versions', { params: { refresh, arch }, timeout: 120_000 });
}

export async function startOfficialGpuUpdateApi(): Promise<{ ok: boolean; job: CatalogUpdateJob }> {
  return requestClient.post('/stress/gpu/official-versions/refresh-async');
}

export async function getOfficialGpuUpdateStatusApi(): Promise<{ ok: boolean; job: CatalogUpdateJob | null }> {
  return requestClient.get('/stress/gpu/official-versions/update-status');
}

export async function getOfficialGpuCacheApi(): Promise<{ driver_versions?: string[]; cuda_versions?: string[]; systems?: { id: string; label: string; versions: { id: string; label: string; available?: boolean }[] }[]; updated_at?: number }> {
  return requestClient.get('/stress/gpu/official-cache');
}

export async function resolveOfficialGpuUrlsApi(driverVersion: string, cudaVersion: string, arch = 'x86_64'): Promise<{ driver_url: string; cuda_url: string }> {
  return requestClient.post('/stress/gpu/official-resolve', { driver_version: driverVersion, cuda_version: cudaVersion, arch }, { timeout: 60_000 });
}

export async function checkGpuCompatibilityApi(driverVersion: string, cudaVersion: string): Promise<{ compatible: boolean; verified: boolean; minimum_driver: string; message: string }> {
  return requestClient.post('/stress/gpu/compatibility', { driver_version: driverVersion, cuda_version: cudaVersion });
}

export async function listGpuPackagesApi(): Promise<{ packages: GpuPackage[]; directories: string[] }> {
  return requestClient.get('/stress/gpu/packages');
}

export async function importGpuPackageApi(path: string): Promise<any> {
  return requestClient.post('/stress/gpu/packages/import', { path });
}

export async function registerGpuDirectoryApi(path: string): Promise<any> {
  return requestClient.post('/stress/gpu/packages/directory', { path });
}

export async function uploadGpuPackageApi(file: File): Promise<any> {
  const form = new FormData();
  form.append('file', file);
  return requestClient.post('/stress/gpu/packages/upload', form, { timeout: 600_000 });
}

export async function downloadGpuPackageApi(profileId: string, component: 'driver' | 'cuda', systemVersion = 'generic'): Promise<{ job_id: string }> {
  return requestClient.post('/stress/gpu/download', { profile_id: profileId, component, system_version: systemVersion });
}

export async function downloadGpuPackagesApi(profileId: string, systemVersion = 'generic'): Promise<{ job_id: string }> {
  return requestClient.post('/stress/gpu/download-combined', { profile_id: profileId, system_version: systemVersion });
}

export async function pauseGpuDownloadApi(jobId: string): Promise<any> {
  return requestClient.post(`/stress/gpu/download-jobs/${encodeURIComponent(jobId)}/pause`);
}

export async function resumeGpuDownloadApi(jobId: string): Promise<any> {
  return requestClient.post(`/stress/gpu/download-jobs/${encodeURIComponent(jobId)}/resume`);
}

export async function stopGpuDownloadApi(jobId: string): Promise<any> {
  return requestClient.post(`/stress/gpu/download-jobs/${encodeURIComponent(jobId)}/stop`);
}

export async function cleanGpuDownloadApi(jobId: string): Promise<any> {
  return requestClient.post(`/stress/gpu/download-jobs/${encodeURIComponent(jobId)}/clean`);
}

export async function installHostGpuApi(hostId: string, data: {
  profile_id: string;
  driver_id: string;
  cuda_id: string;
  components: ('driver' | 'cuda')[];
  reboot_after: boolean;
}): Promise<{ job_id: string }> {
  return requestClient.post(`/stress/hosts/${encodeURIComponent(hostId)}/gpu-install`, data);
}

export async function autoInstallHostGpuApi(hostId: string, components: ('driver' | 'cuda')[] = ['driver', 'cuda'], profileId = ''): Promise<{ job_id: string }> {
  return requestClient.post(`/stress/hosts/${encodeURIComponent(hostId)}/gpu-auto-install`, { components, profile_id: profileId });
}

export async function uninstallHostGpuApi(hostId: string, components: ('driver' | 'cuda')[] = ['driver', 'cuda']): Promise<{ job_id: string }> {
  return requestClient.post(`/stress/hosts/${encodeURIComponent(hostId)}/gpu-uninstall`, undefined, { params: { components: components.join(',') } });
}

export async function detectHostGpuApi(hostId: string): Promise<any> {
  return requestClient.post(`/stress/hosts/${encodeURIComponent(hostId)}/gpu-detect`, undefined, { timeout: 120_000 });
}

export async function getGpuJobApi(jobId: string): Promise<GpuJob> {
  return requestClient.get(`/stress/gpu/jobs/${encodeURIComponent(jobId)}`);
}

export async function pauseGpuJobApi(jobId: string): Promise<any> {
  return requestClient.post(`/stress/gpu/jobs/${encodeURIComponent(jobId)}/pause`);
}

export async function resumeGpuJobApi(jobId: string): Promise<any> {
  return requestClient.post(`/stress/gpu/jobs/${encodeURIComponent(jobId)}/resume`);
}

export async function retryGpuJobApi(jobId: string): Promise<any> {
  return requestClient.post(`/stress/gpu/jobs/${encodeURIComponent(jobId)}/retry`);
}

export async function deleteGpuJobApi(jobId: string, deleteFiles = true): Promise<any> {
  return requestClient.delete(`/stress/gpu/jobs/${encodeURIComponent(jobId)}`, { params: { delete_files: deleteFiles } });
}

export async function listGpuJobsApi(hostId = ''): Promise<{ jobs: GpuJob[] }> {
  return requestClient.get('/stress/gpu/jobs', { params: { host_id: hostId } });
}

export async function importStressSourceApi(data: { name: string; type: string; location: string; kinds?: StressKind[]; filename?: string }): Promise<any> {
  return requestClient.post('/stress/sources', data);
}

export async function uploadStressSourceApi(data: { name: string; type: string; kinds: StressKind[] }, files: File[], relativePaths: string[] = []): Promise<any> {
  const form = new FormData();
  form.append('name', data.name);
  form.append('type', data.type);
  form.append('kinds', data.kinds.join(','));
  form.append('relative_paths', JSON.stringify(relativePaths));
  for (const file of files) form.append('files', file);
  return requestClient.request('/stress/sources/upload', {
    method: 'POST',
    data: form,
    headers: { 'Content-Type': 'multipart/form-data' },
    timeout: 300_000,
  });
}

export async function validateStressSourceUrlApi(url: string): Promise<{ ok: boolean; available: boolean; filename: string; size_bytes: number }> {
  return requestClient.post('/stress/sources/validate-url', { url }, { timeout: 30_000 });
}

export async function pauseStressSourceDownloadApi(sourceId: string): Promise<any> {
  return requestClient.post(`/stress/sources/${encodeURIComponent(sourceId)}/pause`);
}

export async function resumeStressSourceDownloadApi(sourceId: string): Promise<any> {
  return requestClient.post(`/stress/sources/${encodeURIComponent(sourceId)}/resume`);
}

export async function deleteStressSourceApi(sourceId: string): Promise<any> {
  return requestClient.delete(`/stress/sources/${encodeURIComponent(sourceId)}`);
}

export async function updateStressSourceTypesApi(sourceId: string, kinds: StressKind[]): Promise<any> {
  return requestClient.put(`/stress/sources/${encodeURIComponent(sourceId)}`, { kinds });
}

export async function disconnectStressHostApi(hostId: string): Promise<any> {
  return requestClient.post(`/stress/hosts/${encodeURIComponent(hostId)}/disconnect`);
}

export async function testStressHostConnectionApi(hostId: string, silent = false, quiet = false): Promise<any> {
  const client = silent ? silentRequestClient : requestClient;
  return client.post(`/stress/hosts/${encodeURIComponent(hostId)}/test-connection`, undefined, { timeout: 60_000, params: quiet ? { quiet: true } : {} });
}

export async function startStressHostTaskApi(hostId: string, data?: { parameter_id?: string }): Promise<{ ok: boolean; run_id: string }> {
  return requestClient.post(`/stress/hosts/${encodeURIComponent(hostId)}/start`, data ?? {});
}

export async function stopStressHostTaskApi(hostId: string): Promise<{ ok: boolean; run_id: string }> {
  return requestClient.post(`/stress/hosts/${encodeURIComponent(hostId)}/stop`);
}

export async function startStressRuntimeApi(payload: StressRuntimePayload): Promise<{ ok: boolean; run_id: string }> {
  return requestClient.post('/stress/v2/run', payload);
}

export async function listStressRuntimeRunsApi(limit = 50): Promise<{ runs: StressRuntimeRun[] }> {
  return requestClient.get('/stress/v2/runs', { params: { limit } });
}

export async function getStressRuntimeRunApi(runId: string): Promise<any> {
  return requestClient.get(`/stress/v2/runs/${encodeURIComponent(runId)}`);
}

export async function stopStressRuntimeRunApi(runId: string): Promise<any> {
  return requestClient.post(`/stress/v2/runs/${encodeURIComponent(runId)}/stop`);
}

export async function listStressTasksApi(): Promise<{ tasks: StressTask[] }> {
  return requestClient.get('/stress/tasks');
}

export async function saveStressTaskApi(data: Partial<StressTask>): Promise<any> {
  return requestClient.post('/stress/tasks', data);
}

export async function updateStressTaskApi(taskId: string, data: Partial<StressTask>): Promise<any> {
  return requestClient.put(`/stress/tasks/${encodeURIComponent(taskId)}`, data);
}

export async function deleteStressTaskApi(taskId: string): Promise<any> {
  return requestClient.delete(`/stress/tasks/${encodeURIComponent(taskId)}`);
}

export async function startStressTaskApi(taskId: string): Promise<{ ok: boolean; run_id: string }> {
  return requestClient.post(`/stress/tasks/${encodeURIComponent(taskId)}/start`);
}

export async function getStressToolsApi(): Promise<{ tools: { value: string; label: string; custom: boolean }[] }> {
  return requestClient.get('/stress/tools');
}

export async function getStressToolPresetsApi(): Promise<{ presets: StressToolPreset[] }> {
  return requestClient.get('/stress/tool-presets');
}

export async function listStressToolConfigsApi(): Promise<{ tools: StressTool[] }> {
  return requestClient.get('/stress/tool-configs');
}

export async function saveStressToolApi(data: Record<string, any>, sourceFile?: File, binaryFile?: File): Promise<any> {
  if (!sourceFile && !binaryFile) return requestClient.post('/stress/tools', data);
  const form = new FormData();
  for (const [key, value] of Object.entries(data)) {
    if (Array.isArray(value)) form.append(key, value.join(','));
    else if (typeof value === 'object') form.append(key, JSON.stringify(value));
    else if (value !== undefined && value !== null) form.append(key, String(value));
  }
  if (sourceFile) form.append('source_file', sourceFile);
  if (binaryFile) form.append('binary_file', binaryFile);
  return requestClient.post('/stress/tools', form);
}

export async function updateStressToolApi(toolId: string, data: Record<string, any>, sourceFile?: File, binaryFile?: File): Promise<any> {
  if (!sourceFile && !binaryFile) return requestClient.put(`/stress/tools/${encodeURIComponent(toolId)}`, data);
  const form = new FormData();
  for (const [key, value] of Object.entries(data)) {
    if (Array.isArray(value)) form.append(key, value.join(','));
    else if (typeof value === 'object') form.append(key, JSON.stringify(value));
    else if (value !== undefined && value !== null) form.append(key, String(value));
  }
  if (sourceFile) form.append('source_file', sourceFile);
  if (binaryFile) form.append('binary_file', binaryFile);
  return requestClient.put(`/stress/tools/${encodeURIComponent(toolId)}`, form);
}

export async function updateStressToolScriptsApi(toolId: string, data: {
  install_script: string;
  uninstall_script: string;
  install_timeout: number;
  uninstall_timeout: number;
}): Promise<{ ok: boolean; tool: StressTool }> {
  return requestClient.put(`/stress/tools/${encodeURIComponent(toolId)}/scripts`, data);
}

export async function deleteStressToolApi(toolId: string): Promise<any> {
  return requestClient.delete(`/stress/tools/${encodeURIComponent(toolId)}`);
}

export async function deleteStressToolPresetApi(presetId: string): Promise<any> {
  return requestClient.delete(`/stress/tool-presets/${encodeURIComponent(presetId)}`);
}

export async function installStressToolApi(toolId: string, hostId: string): Promise<{ ok: boolean; job_id: string }> {
  return requestClient.post(`/stress/tools/${encodeURIComponent(toolId)}/install`, { host_id: hostId });
}

export async function checkStressToolApi(toolId: string, hostId: string): Promise<{
  ok: boolean;
  available: boolean;
  checks: { name: string; ok: boolean; detail: string }[];
}> {
  return requestClient.post(`/stress/tools/${encodeURIComponent(toolId)}/check`, { host_id: hostId });
}

export async function uninstallStressToolApi(toolId: string, hostId: string, sourceId = ''): Promise<{ ok: boolean; removed_paths: string[] }> {
  return requestClient.post(`/stress/tools/${encodeURIComponent(toolId)}/uninstall`, { host_id: hostId, source_id: sourceId });
}

export async function exportStressHostResultApi(hostId: string): Promise<void> {
  await downloadFile(`/stress/hosts/${encodeURIComponent(hostId)}/export`);
}

export async function exportStressRuntimeResultApi(runId: string, format?: 'json' | 'markdown' | 'html' | 'text' | 'xlsx'): Promise<void> {
  await downloadFile(`/stress/v2/runs/${encodeURIComponent(runId)}/export`, { params: format ? { format } : undefined });
}

export async function previewStressRuntimeApi(payload: StressRuntimePayload): Promise<{
  parameter_summary: Record<string, any>;
  commands: Record<string, string>;
}> {
  return requestClient.post('/stress/v2/preview', payload);
}
