import type { Language, MenuDay } from './contracts.js';
import type { AppEvent, AppState } from './state.js';
import { BRAND_NAME, copyFor, isCopyKey, LOCALES } from './copy.js';
import { createCards } from './cards.js';
import { dayInfo, readCalendar } from './calendar.js';
import { element, required, setText, sourceLink, syncChildren } from './dom.js';
import { berlinToday, groupWeeks, menuFreshness, mondayOf, selectedWeek, visibleMeals } from './selectors.js';

export function dateLabel(date: string, language: Language, options: Intl.DateTimeFormatOptions = { month: 'short', day: 'numeric' }): string {
  return new Intl.DateTimeFormat(LOCALES[language], { ...options, timeZone: 'Europe/Berlin' }).format(new Date(`${date}T12:00:00Z`));
}
export function rangeLabel(days: readonly MenuDay[], language: Language): string {
  const first = days[0], last = days.at(-1); if (!first || !last) throw new Error('Missing published week');
  // 같은 주의 월·연도를 반복하지 않아 좁은 화면에서도 날짜 범위를 한 줄로 읽을 수 있습니다.
  // 연도가 바뀌는 주에는 양쪽 연도를 표시하여 서로 다른 해의 날짜를 구별합니다.
  const options: Intl.DateTimeFormatOptions = { month: 'short', day: 'numeric', timeZone: 'Europe/Berlin' };
  if (first.date.slice(0, 4) !== last.date.slice(0, 4)) options.year = 'numeric';
  return new Intl.DateTimeFormat(LOCALES[language], options).formatRange(new Date(`${first.date}T12:00:00Z`), new Date(`${last.date}T12:00:00Z`));
}
function renderPageViews(document: Document, language: Language, now: Date): boolean | undefined {
  const footer = document.getElementById('page-views');
  if (!footer) return;
  footer.hidden = true;
  const raw = footer.getAttribute('data-views');
  if (!raw) return;
  try {
    const { date, today, yesterday, total } = JSON.parse(raw);
    const valid = (value: unknown): value is number => typeof value === 'number' && Number.isSafeInteger(value) && value >= 0;
    if (typeof date !== 'string' || !/^\d{4}-\d{2}-\d{2}$/.test(date) || !valid(today) || !valid(total)
        || !(yesterday === null || valid(yesterday)) || total < today + (yesterday ?? 0)) return;
    const copy = copyFor(language);
    const count = (value: number | null) => value === null ? '—' : value.toLocaleString(LOCALES[language]) + copy.viewUnit;
    const current = date === berlinToday(now);
    const daily = current
      ? `${copy.today} ${count(today)} · ${copy.yesterday} ${count(yesterday)}`
      : `${dateLabel(date, language, { year: 'numeric', month: 'short', day: 'numeric' })} ${count(today)}`;
    setText(footer, `${copy.pageViews} ${daily} · ${copy.totalViews} ${count(total)}`);
    footer.hidden = false;
    return current;
  } catch { /* 잘못된 통계는 생략하고 식단을 표시합니다. */ }
}

export function createRenderer(options: { document: Document; clock: () => Date; retry: () => Promise<void>; navigate: (event: AppEvent) => void; details: (id: string, open: boolean) => void }) {
  const document = options.document;
  const cards = createCards(document, options.details);
  const daily = element(document, 'div', 'meal-grid'), weekly = element(document, 'div', 'weekly-grid');
  const calendar = readCalendar(document);
  let footerTimer: number | undefined;
  let footerLanguage: Language;
  function updateFooter(): void {
    const win = document.defaultView;
    if (footerTimer !== undefined) win?.clearTimeout(footerTimer);
    const now = options.clock();
    if (renderPageViews(document, footerLanguage, now) && win) {
      // 베를린 자정은 서머타임과 무관하게 UTC 정각입니다. 날짜가 지나면 타이머를 멈춥니다.
      const hour = 3_600_000;
      footerTimer = win.setTimeout(updateFooter, hour - now.getTime() % hour);
    }
  }
  if (document.getElementById('page-views')?.getAttribute('data-views')) {
    document.addEventListener('visibilitychange', () => { if (!document.hidden) updateFooter(); });
    document.defaultView?.addEventListener('pageshow', updateFooter);
  }
  const dailyNotice = element(document, 'div');
  const loading = element(document, 'div', 'loading-state'); loading.setAttribute('role', 'status');
  const loadingText = element(document, 'p'); const dot = element(document, 'span', 'loading-dot'); dot.setAttribute('aria-hidden', 'true'); syncChildren(loading, [dot, loadingText]);
  const error = element(document, 'div', 'error-state'); error.setAttribute('role', 'alert');
  const errorTitle = element(document, 'h2'), errorBody = element(document, 'p');
  const retry = element(document, 'button', 'retry-button'); retry.setAttribute('type', 'button'); retry.addEventListener('click', () => options.retry());
  const errorSource = sourceLink(document, ''); syncChildren(error, [errorTitle, errorBody, retry, errorSource]);
  const dates = new Map<string, { button: HTMLButtonElement; weekday: HTMLSpanElement; number: HTMLSpanElement; today: HTMLSpanElement; badge: HTMLSpanElement }>();
  const dateOptions = new Map<string, HTMLOptionElement>();
  const sections = new Map<string, { section: HTMLElement; header: HTMLDivElement; heading: HTMLHeadingElement; button: HTMLButtonElement; label: HTMLSpanElement; status: HTMLSpanElement; meals: HTMLDivElement; notice: HTMLDivElement }>();

  function describe(day: MenuDay, language: Language, format: Intl.DateTimeFormatOptions): string {
    const info = dayInfo(calendar, day, language);
    return [dateLabel(day.date, language, format), info.title, info.kind === 'holiday' && info.closure].filter(Boolean).join(' · ');
  }
  function renderMeals(day: MenuDay, state: AppState, container: HTMLDivElement, notice: HTMLDivElement, level: 'h3' | 'h4'): void {
    const info = dayInfo(calendar, day, state.language);
    const children: HTMLElement[] = [];
    if (info.title) {
      notice.className = `day-notice day-notice-${info.kind}`;
      const title = element(document, level, '', info.title);
      syncChildren(notice, info.detail ? [title, element(document, 'p', '', info.detail)] : [title]);
      children.push(notice);
    }
    if (info.serving) children.push(...visibleMeals(day).map(meal => cards.render(meal, state, level)));
    syncChildren(container, children);
  }

  function applyLanguage(state: AppState): void {
    const copy = copyFor(state.language); document.documentElement.lang = state.language; document.title = `${BRAND_NAME} ${copy.brandSubtitle} · Saarbrücken`;
    required(document, 'brand-link', 'a').setAttribute('aria-label', document.title);
    for (const node of document.querySelectorAll('[data-i18n]')) { const key = node.getAttribute('data-i18n'); if (isCopyKey(key) && node.textContent !== copy[key]) node.textContent = copy[key]; }
    for (const node of document.querySelectorAll('[data-i18n-aria]')) { const key = node.getAttribute('data-i18n-aria'); if (isCopyKey(key)) node.setAttribute('aria-label', copy[key]); }
    required(document, 'language', 'select').value = state.language; required(document, 'price-group', 'select').value = state.group;
    for (const node of document.querySelectorAll('[data-view]')) node.setAttribute('aria-pressed', String(node.getAttribute('data-view') === state.view));
  }
  function hideNavigation(): void {
    required(document, 'calendar-note', 'div').hidden = true;
    required(document, 'navigation', 'section').hidden = true; required(document, 'menu-toolbar', 'div').hidden = true;
    required(document, 'freshness-note', 'div').hidden = true; required(document, 'translation-note', 'div').hidden = true;
  }
  function renderError(state: AppState): void {
    hideNavigation(); const copy = copyFor(state.language); const content = required(document, 'menu-content', 'div');
    content.setAttribute('aria-busy', 'false'); setText(errorTitle, copy.errorTitle); setText(errorBody, copy.errorBody); setText(retry, copy.retry); setText(errorSource, copy.source); syncChildren(content, [error]);
  }
  function navigation(state: AppState, today: string): void {
    if (state.menu.status !== 'ready') return;
    const copy = copyFor(state.language); const weekList = groupWeeks(state.days), week = selectedWeek(state, state.selectedDate);
    if (!week) throw new Error('Missing selected week');
    const index = weekList.findIndex(item => item.key === week.key);
    const currentMonday = mondayOf(today);
    const nextMonday = new Date(`${currentMonday}T12:00:00Z`); nextMonday.setUTCDate(nextMonday.getUTCDate() + 7);
    setText(required(document, 'week-label', 'p'), week.key === currentMonday ? copy.thisWeek : week.key === nextMonday.toISOString().slice(0, 10) ? copy.nextWeekLabel : copy.publishedWeek);
    setText(required(document, 'week-range', 'p'), rangeLabel(week.days, state.language));
    required(document, 'previous-week', 'button').disabled = index === 0; required(document, 'next-week', 'button').disabled = index === weekList.length - 1;
    const strip = required(document, 'day-strip', 'div'); strip.style.setProperty('--day-count', String(Math.min(5, week.days.length))); strip.hidden = state.view === 'week';
    const buttons = week.days.map(day => {
      let entry = dates.get(day.date);
      if (!entry) {
        const button = element(document, 'button', 'day-button'); button.setAttribute('type', 'button'); button.setAttribute('data-date', day.date);
        button.addEventListener('click', () => options.navigate({ type: 'date', date: day.date }));
        entry = { button, weekday: element(document, 'span', 'weekday'), number: element(document, 'span', 'day-number'), today: element(document, 'span', 'today-dot'), badge: element(document, 'span', 'day-badge') };
        entry.today.setAttribute('aria-hidden', 'true'); dates.set(day.date, entry);
      }
      setText(entry.weekday, dateLabel(day.date, state.language, { weekday: 'short' })); setText(entry.number, String(Number(day.date.slice(-2))));
      const info = dayInfo(calendar, day, state.language);
      setText(entry.badge, info.badge);
      entry.button.setAttribute('data-kind', info.badge ? info.kind : 'menu');
      entry.button.setAttribute('aria-pressed', String(day.date === state.selectedDate));
      entry.button.setAttribute('aria-label', describe(day, state.language, { weekday: 'long', year: 'numeric', month: 'long', day: 'numeric' }));
      const children = [entry.weekday, entry.number];
      if (info.badge) children.push(entry.badge);
      if (day.date === today) children.push(entry.today);
      syncChildren(entry.button, children); return entry.button;
    });
    syncChildren(strip, buttons);
    const picker = required(document, 'date-picker', 'select');
    syncChildren(picker, state.days.map(day => {
      let option = dateOptions.get(day.date); if (!option) { option = element(document, 'option'); option.value = day.date; dateOptions.set(day.date, option); }
      setText(option, describe(day, state.language, { weekday: 'short', year: 'numeric', month: 'short', day: 'numeric' })); return option;
    })); picker.value = state.selectedDate ?? '';
    const available = new Set(state.days.map(day => day.date));
    for (const key of dates.keys()) if (!available.has(key)) dates.delete(key);
    for (const key of dateOptions.keys()) if (!available.has(key)) dateOptions.delete(key);
  }
  function weekSection(day: MenuDay, state: AppState, today: string): HTMLElement {
    let entry = sections.get(day.date);
    if (!entry) {
      const section = element(document, 'section', 'week-day'), header = element(document, 'div', 'week-day-header'), heading = element(document, 'h3');
      const button = element(document, 'button', 'week-day-button'); button.setAttribute('type', 'button'); button.setAttribute('data-date', day.date);
      button.addEventListener('click', () => options.navigate({ type: 'date', date: day.date }));
      const label = element(document, 'span'), arrow = element(document, 'span', '', '↗'); arrow.setAttribute('aria-hidden', 'true'); syncChildren(button, [label, arrow]); syncChildren(heading, [button]);
      entry = { section, header, heading, button, label, status: element(document, 'span', 'week-day-status'), meals: element(document, 'div', 'week-meals'), notice: element(document, 'div') };
      syncChildren(section, [header, entry.meals]); sections.set(day.date, entry);
    }
    const copy = copyFor(state.language); setText(entry.label, dateLabel(day.date, state.language, { weekday: 'long', month: 'short', day: 'numeric' }));
    entry.button.setAttribute('aria-label', `${describe(day, state.language, { weekday: 'long', month: 'long', day: 'numeric' })} · ${copy.openDay}`);
    const showStatus = day.date === today || (day.date < today && dayInfo(calendar, day, state.language).serving);
    setText(entry.status, day.date < today ? copy.pastMenu : copy.today); syncChildren(entry.header, showStatus ? [entry.heading, entry.status] : [entry.heading]);
    renderMeals(day, state, entry.meals, entry.notice, 'h4'); return entry.section;
  }
  function announcement(state: AppState, prefix = ''): void {
    if (state.menu.status !== 'ready' || state.selectedDate === null) return;
    const week = selectedWeek(state, state.selectedDate); const copy = copyFor(state.language);
    const day = week?.days.find(item => item.date === state.selectedDate);
    if (!week || !day) return;
    const selected = state.view === 'week' ? rangeLabel(week.days, state.language) : describe(day, state.language, { weekday: 'long', month: 'short', day: 'numeric' });
    setText(required(document, 'live-status', 'p'), `${prefix ? prefix + ' ' : ''}${selected}. ${copy[state.group]}.`);
  }
  function render(state: AppState): boolean {
    try {
      const snapshotTime = required(document, 'snapshot-source-time', 'p');
      snapshotTime.hidden = state.menu.status !== 'ready';
      applyLanguage(state); const content = required(document, 'menu-content', 'div');
      footerLanguage = state.language;
      updateFooter();
      if (state.menu.status === 'failed') { renderError(state); return false; }
      if (state.menu.status !== 'ready') { hideNavigation(); content.setAttribute('aria-busy', 'true'); setText(loadingText, copyFor(state.language).loading); syncChildren(content, [loading]); return false; }
      const menu = state.menu.value, copy = copyFor(state.language); const now = options.clock(), today = berlinToday(now);
      const sourceTime = new Intl.DateTimeFormat(LOCALES[state.language], {
        timeZone: 'Europe/Berlin', year: 'numeric', month: 'short', day: 'numeric',
        hour: '2-digit', minute: '2-digit', timeZoneName: 'short',
      }).format(new Date(menu.source.fetched_at));
      setText(snapshotTime, `${copy.snapshotSource}: ${sourceTime}`);
      const heading = required(document, 'menu-heading', 'h2'), day = state.days.find(item => item.date === state.selectedDate), week = selectedWeek(state, state.selectedDate);
      if (!day || !week) throw new Error('Missing selected day');
      navigation(state, today); required(document, 'navigation', 'section').hidden = false; required(document, 'menu-toolbar', 'div').hidden = false;
      setText(heading, state.view === 'week' ? copy.weekTitle : dateLabel(day.date, state.language, { weekday: 'long', month: 'short', day: 'numeric' }));
      const fresh = menuFreshness(menu, { selectedDate: state.selectedDate, view: state.view, today }); const note = required(document, 'freshness-note', 'div');
      const hasMeals = (state.view === 'week' ? week.days : [day]).some(item => dayInfo(calendar, item, state.language).serving);
      note.hidden = !hasMeals || !(fresh.expired || fresh.past); setText(note, fresh.expired ? copy.expiredNotice : fresh.past ? copy.pastNotice : '');
      const calendarNote = required(document, 'calendar-note', 'div');
      calendarNote.hidden = calendar.source === 'ok'; setText(calendarNote, copy.calendarUnavailable);
      const translationNote = required(document, 'translation-note', 'div'); translationNote.hidden = !hasMeals || state.translations.status !== 'failed' || state.language === 'de'; setText(translationNote, copy.translationsFailed);
      cards.prune(menu);
      if (state.view === 'day') { renderMeals(day, state, daily, dailyNotice, 'h3'); syncChildren(content, [daily]); }
      else { syncChildren(weekly, week.days.map(item => weekSection(item, state, today))); syncChildren(content, [weekly]); }
      for (const key of sections.keys()) if (!state.days.some(item => item.date === key)) sections.delete(key);
      content.setAttribute('aria-busy', 'false'); announcement(state); return true;
    } catch { renderError(state); return false; }
  }
  return { render, announcement };
}
