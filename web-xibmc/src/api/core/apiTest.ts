/** 接口测试页接口（/api/test/*），全部不入库、直连目标设备。 */

import { requestClient } from '#/api/request';

export interface TestTarget {
  host: string;
  vendor: string;
  username: string;
  /** 一律传空串，由后端按厂商默认凭据解析 */
  password: string;
  port?: number;
}

export async function scanTestApi(data: any): Promise<any> {
  return requestClient.post('/test/scan', data);
}

export async function testConnectApi(data: any): Promise<any> {
  return requestClient.post('/test/connect', data);
}

export async function testInventoryApi(data: any): Promise<any> {
  return requestClient.post('/test/inventory', data);
}

export async function testHardwareApi(data: any): Promise<any> {
  return requestClient.post('/test/hardware', data);
}

export async function testPowerApi(
  data: any): Promise<any> {
  return requestClient.post('/test/power', data);
}

export async function testBootApi(
  data: any): Promise<any> {
  return requestClient.post('/test/boot', data);
}

export async function testMountIsoApi(
  data: any): Promise<any> {
  return requestClient.post('/test/mount-iso', data);
}

export async function testUnmountIsoApi(data: any): Promise<any> {
  return requestClient.post('/test/unmount-iso', data);
}

export async function testBiosApi(data: any): Promise<any> {
  return requestClient.post('/test/bios', data);
}

export async function testBiosSetApi(
  data: any): Promise<any> {
  return requestClient.post('/test/bios-set', data);
}

export async function testStorageApi(data: any): Promise<any> {
  return requestClient.post('/test/storage', data);
}

export async function testStorageDrivesApi(data: any): Promise<any> {
  return requestClient.post('/test/storage/drives', data);
}

export async function testStorageVolumesApi(data: any): Promise<any> {
  return requestClient.post('/test/storage/volumes', data);
}

export async function testStorageRaidApi(data: any): Promise<any> {
  return requestClient.post('/test/storage/raid', data);
}

export async function testStorageVolumeUpdateApi(data: any): Promise<any> {
  return requestClient.post('/test/storage/volume/update', data);
}

export async function testStorageVolumeDeleteApi(data: any): Promise<any> {
  return requestClient.post('/test/storage/volume/delete', data);
}

export async function testStorageVolumeInitApi(data: any): Promise<any> {
  return requestClient.post('/test/storage/volume/initialize', data);
}

export async function testDriveHotspareApi(data: any): Promise<any> {
  return requestClient.post('/test/storage/drive/hotspare', data);
}

export async function testDriveLedApi(data: any): Promise<any> {
  return requestClient.post('/test/storage/drive/led', data);
}

export async function testControllerUpdateApi(data: any): Promise<any> {
  return requestClient.post('/test/storage/controller/update', data);
}

export async function testFirmwareApi(
  data: any): Promise<any> {
  return requestClient.post('/test/firmware', data);
}

export async function testConsoleApi(data: any): Promise<any> {
  return requestClient.post('/test/console', data);
}

export async function testBootOrderApi(data: any): Promise<any> {
  return requestClient.post('/test/boot-order', data);
}

export async function testBootOrderSetApi(
  data: any): Promise<any> {
  return requestClient.post('/test/boot-order-set', data);
}

export async function testScreenshotApi(data: any): Promise<any> {
  return requestClient.post('/test/screenshot', data);
}

export async function getTestPxeStatusApi(): Promise<any> {
  return requestClient.get('/test/pxe/status');
}

export async function generateTestPxeApi(data: any): Promise<any> {
  return requestClient.post('/test/pxe/generate', data);
}
