export async function fetchMediaProxyDataUrl(
  url: string, getToken: () => Promise<string>, fetcher: typeof fetch = fetch, signal?: AbortSignal,
): Promise<string> {
  const token = await getToken();
  if (!token) throw new Error('Image proxy requires sign-in');
  const response = await fetcher(url, {signal, headers: {Authorization: `Bearer ${token}`}});
  if (!response.ok) throw new Error(`Image proxy failed (${response.status})`);
  const data = await response.json();
  if (!data?.dataUrl?.startsWith('data:image/')) throw new Error('Invalid image proxy response');
  return data.dataUrl;
}
