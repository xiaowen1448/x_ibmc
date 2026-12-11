/** 报表导出与归档接口（/api/reports）。 */

import { requestClient } from '#/api/request';

export async function listReportsApi(): Promise<any> {
  return requestClient.get('/reports');
}
