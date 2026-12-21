import { requestClient } from '#/api/request';

export interface SsoConfig {
  enabled: boolean;
  provider: string;
  client_id: string;
  has_client_secret: boolean;
  authorization_url: string;
  token_url: string;
  userinfo_url: string;
  redirect_uri: string;
  scope: string;
  username_claim: string;
  real_name_claim: string;
}

export async function getSsoConfigApi(): Promise<SsoConfig> {
  const result = await requestClient.get<{ config: SsoConfig }>('/auth/sso/config');
  return result.config;
}

export async function saveSsoConfigApi(data: Partial<SsoConfig> & { client_secret?: string }): Promise<SsoConfig> {
  const result = await requestClient.put<{ config: SsoConfig }>('/auth/sso/config', data);
  return result.config;
}

export async function getSsoLoginUrlApi(redirectUri: string): Promise<{ url: string; state: string }> {
  return requestClient.post('/auth/sso/login-url', { redirect_uri: redirectUri });
}

export async function exchangeSsoCodeApi(data: { code: string; state: string; redirect_uri: string }): Promise<{ user: { username: string; realName: string; desc: string } }> {
  return requestClient.post('/auth/sso/exchange', data);
}
