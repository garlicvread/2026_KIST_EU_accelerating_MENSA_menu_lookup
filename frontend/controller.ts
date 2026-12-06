import { recoverTranslations, validateMenu } from './contracts.js';
import type { Language, MenuSnapshot, PriceGroup, PublicationSnapshot, TranslationCache } from './contracts.js';
import type { DataClient } from './data_client.js';
import { berlinToday } from './selectors.js';
import { createInitialState, transition } from './state.js';
import type { AppEvent, AppState } from './state.js';

export interface MenuController {
  getState(): AppState;
  dispatch(event: AppEvent): void;
  load(): Promise<void>;
}
function errorText(error: unknown): string { return error instanceof Error ? error.message : String(error); }

/** createMenuController는 한 응답의 메뉴와 번역을 각각 검사합니다. 번역 오류는 유효한 메뉴를 숨기지 않으며 오래된 로드는 현재 상태를 바꾸지 않습니다. */
export function createMenuController(options: {
  client: DataClient; clock: () => Date; onChange: (state: AppState) => void;
  language?: Language; group?: PriceGroup;
}): MenuController {
  let state = createInitialState(options);
  let sequence = 0;
  function dispatch(event: AppEvent): void {
    const next = transition(state, event);
    if (next !== state) { state = next; options.onChange(state); }
  }
  function emit(current: number, event: AppEvent): void { if (current === sequence) dispatch(event); }
  function menuBranch(current: number, value: unknown): void {
    let menu: MenuSnapshot;
    let today: string;
    try {
      menu = validateMenu(value);
      today = berlinToday(options.clock());
    } catch (error) {
      emit(current, { type: 'menu-failed', error: errorText(error) });
      return;
    }
    emit(current, { type: 'menu-ready', menu, today });
  }
  function translationBranch(current: number, value: unknown): void {
    let cache: TranslationCache;
    try { cache = recoverTranslations(value); }
    catch (error) { emit(current, { type: 'translations-failed', error: errorText(error) }); return; }
    emit(current, { type: 'translations-ready', cache });
  }
  async function load(): Promise<void> {
    const current = ++sequence;
    dispatch({ type: 'load-start' });
    if (current !== sequence) return;
    let publication: PublicationSnapshot;
    try { publication = await options.client.loadPublication(); }
    catch (error) {
      emit(current, { type: 'menu-failed', error: errorText(error) });
      emit(current, { type: 'translations-failed', error: errorText(error) });
      return;
    }
    if (current !== sequence) return;
    menuBranch(current, publication.menu);
    if (current !== sequence) return;
    translationBranch(current, publication.translations);
  }
  return { getState: () => state, dispatch, load };
}
