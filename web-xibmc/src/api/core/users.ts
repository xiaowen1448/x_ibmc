import { requestClient } from '#/api/request';

export interface PlatformUser {
  id: string;
  username: string;
  real_name: string;
  email: string;
  phone: string;
  role: 'admin' | 'operator' | 'viewer';
  status: 'enabled' | 'disabled';
  has_password: boolean;
  created_at: number;
  updated_at: number;
  last_login_at: number;
}

export interface PlatformUserPayload {
  username: string;
  real_name?: string;
  email?: string;
  phone?: string;
  role?: PlatformUser['role'];
  status?: PlatformUser['status'];
  password?: string;
}

export async function listPlatformUsersApi(): Promise<{ users: PlatformUser[] }> {
  return requestClient.get('/users');
}

export async function createPlatformUserApi(data: PlatformUserPayload): Promise<{ user: PlatformUser }> {
  return requestClient.post('/users', data);
}

export async function updatePlatformUserApi(userId: string, data: Partial<PlatformUserPayload>): Promise<{ user: PlatformUser }> {
  return requestClient.put(`/users/${encodeURIComponent(userId)}`, data);
}

export async function deletePlatformUserApi(userId: string): Promise<any> {
  return requestClient.delete(`/users/${encodeURIComponent(userId)}`);
}

export async function resetPlatformUserPasswordApi(userId: string, password: string): Promise<{ user: PlatformUser }> {
  return requestClient.put(`/users/${encodeURIComponent(userId)}/password`, { password });
}

export async function revealPlatformUserPasswordApi(userId: string): Promise<{ password: string }> {
  return requestClient.post(`/users/${encodeURIComponent(userId)}/reveal`);
}
