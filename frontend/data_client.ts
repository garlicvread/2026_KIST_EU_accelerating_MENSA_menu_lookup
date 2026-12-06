import { validatePublicationSnapshot } from './contracts.js';
import type { PublicationSnapshot } from './contracts.js';

export interface JsonResponse { readonly ok: boolean; readonly status?: number; json(): Promise<unknown> }
export type FetchPort = (path: string) => Promise<JsonResponse>;
export interface DataClient {
  loadPublication(): Promise<PublicationSnapshot>;
}
/** createDataClient는 메뉴와 번역을 한 HTTP 응답으로 읽습니다. 캐시된 게시본도 완전한 쌍으로 유지되며 HTTP 요청 옵션은 호출자가 선택합니다. */
export function createDataClient(fetchPort: FetchPort): DataClient {
  return {
    async loadPublication() {
      const response = await fetchPort('data/publication.json');
      if (!response.ok) throw new Error('HTTP request failed');
      return validatePublicationSnapshot(await response.json());
    },
  };
}
