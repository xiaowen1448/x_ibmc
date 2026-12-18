import firmwareData from '../../../../../xibmc/catalog/ascend/ascend_firmware_runfile_catalog.json';
import cannData from '../../../../../xibmc/catalog/ascend/ascend_cann_runfile_catalog.json';

export interface RunfileArchitecture {
  id: string;
  name: string;
  install_method: { id: string; name: string };
  source_url: string;
  firmware_runfile: string;
  driver_runfile: string;
  command_text: string;
}

export interface RunfileDriver {
  id: string;
  name: string;
  architectures: RunfileArchitecture[];
}

export interface RunfileCannVersion {
  id: string;
  name: string;
  drivers: RunfileDriver[];
}

export interface RunfileProduct {
  id: string;
  name: string;
  cann_versions: RunfileCannVersion[];
}

interface CannArchitecture {
  id: string;
  name: string;
  operating_system: { id: string; name: string };
  install_method: { id: string; name: string };
  source_url: string;
  toolkit_runfile: string;
  ops_runfile: string;
  command_text: string;
}

interface CannVersion {
  id: string;
  name: string;
  architectures: CannArchitecture[];
}

export interface CannProduct {
  id: string;
  name: string;
  versions: CannVersion[];
}

export interface FirmwareRunfileCatalog { product_series: RunfileProduct[] }
export interface CannRunfileCatalog { product_series: CannProduct[] }

export const bundledFirmwareCatalog = firmwareData as FirmwareRunfileCatalog;
export const bundledCannCatalog = cannData as CannRunfileCatalog;
const preferredDrivers: Record<string, string> = { d500: '28' };
const maximumCann: Record<string, string> = { d806: '9.2.3', d802: '9.2.1' };

function versionKey(value: string) {
  return value.split('.').map((part) => Number.parseInt(part, 10) || 0);
}

function isVersionAtMost(value: string, maximum: string) {
  const left = versionKey(value);
  const right = versionKey(maximum);
  for (let index = 0; index < Math.max(left.length, right.length); index += 1) {
    const difference = (left[index] || 0) - (right[index] || 0);
    if (difference !== 0) return difference < 0;
  }
  return true;
}

export function getRunfileHardwareOptions(firmwareCatalog: FirmwareRunfileCatalog = bundledFirmwareCatalog) {
  return firmwareCatalog.product_series.map((item) => ({ label: item.name, value: item.id }));
}

export function getRunfileProduct(hardwareId: string, firmwareCatalog: FirmwareRunfileCatalog = bundledFirmwareCatalog) {
  return firmwareCatalog.product_series.find((item) => item.id === hardwareId);
}

export function getRunfileCannVersions(hardwareId: string, firmwareCatalog: FirmwareRunfileCatalog = bundledFirmwareCatalog) {
  const product = getRunfileProduct(hardwareId, firmwareCatalog);
  const maximum = maximumCann[hardwareId];
  return (product?.cann_versions || []).filter((item) => !maximum || isVersionAtMost(item.name, maximum));
}

export function getRunfileDrivers(hardwareId: string, cannVersionId: string, firmwareCatalog: FirmwareRunfileCatalog = bundledFirmwareCatalog) {
  return getRunfileCannVersions(hardwareId, firmwareCatalog).find((item) => item.id === cannVersionId)?.drivers || [];
}

export function getDefaultRunfileDriver(hardwareId: string, cannVersionId: string, firmwareCatalog: FirmwareRunfileCatalog = bundledFirmwareCatalog) {
  const drivers = getRunfileDrivers(hardwareId, cannVersionId, firmwareCatalog);
  return drivers.find((item) => item.id === preferredDrivers[hardwareId]) || drivers[0];
}

export function resolveRunfileTexts(
  hardwareId: string,
  cannVersionId: string,
  driverId: string,
  arch: string,
  firmwareCatalog: FirmwareRunfileCatalog = bundledFirmwareCatalog,
  cannCatalog: CannRunfileCatalog = bundledCannCatalog,
) {
  const product = getRunfileProduct(hardwareId, firmwareCatalog);
  const cannVersion = getRunfileCannVersions(hardwareId, firmwareCatalog).find((item) => item.id === cannVersionId);
  const driver = cannVersion?.drivers.find((item) => item.id === driverId);
  const architecture = driver?.architectures.find((item) => item.name.toLowerCase() === arch.toLowerCase());
  const cannProduct = cannCatalog.product_series.find((item) => item.id === hardwareId);
  const toolkitVersion = cannProduct?.versions.find((item) => item.name === cannVersion?.name);
  const toolkitArchitecture = toolkitVersion?.architectures.find((item) => item.name.toLowerCase() === arch.toLowerCase());
  if (!product || !cannVersion || !driver || !architecture || !toolkitArchitecture) {
    throw new Error('本地 Runfile 目录中没有该产品系列、CANN 版本、驱动和 CPU 架构的组合');
  }
  const cannLinks = [toolkitArchitecture.toolkit_runfile, toolkitArchitecture.ops_runfile].filter(Boolean);
  return {
    hardware_id: product.id,
    hardware_name: product.name,
    driver_id: driver.id,
    driver_version: driver.name,
    cann_version: cannVersion.name,
    firmware_url: architecture.firmware_runfile,
    driver_url: architecture.driver_runfile,
    cann_url: toolkitArchitecture.toolkit_runfile,
    cann_ops_url: cannLinks.join('\n'),
    firmware_text: [architecture.firmware_runfile, architecture.driver_runfile].filter(Boolean).join('\n'),
    cann_text: cannLinks.join('\n'),
    firmware_source_url: architecture.source_url,
    cann_source_url: toolkitArchitecture.source_url,
  };
}
