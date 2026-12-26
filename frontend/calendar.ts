import type { Language, MenuDay } from './contracts.js';
import { copyFor } from './copy.js';

type Names = Readonly<Record<Language, string>>;
interface CalendarDay { readonly holiday?: Names; readonly closure?: Names }
interface Calendar {
  readonly source: 'ok' | 'unavailable';
  readonly days: Readonly<Record<string, CalendarDay>>;
}

function validNames(value: unknown): value is Names {
  return typeof value === 'object' && value !== null && ['ko', 'de', 'en'].every(key => {
    const text: unknown = Reflect.get(value, key);
    return typeof text === 'string' && text.trim().length > 0;
  });
}

/** 잘못된 공지 데이터가 정상 식단을 숨기지 않도록 달력을 별도로 읽습니다. */
export function readCalendar(document: Document): Calendar {
  const raw = document.getElementById('service-calendar')?.textContent;
  const unavailable = { source: 'unavailable', days: {} } as const;
  if (!raw) return unavailable;
  try {
    const { source, days } = JSON.parse(raw);
    if ((source !== 'ok' && source !== 'unavailable') || !days || typeof days !== 'object' || Array.isArray(days)) return unavailable;
    for (const [date, item] of Object.entries(days)) {
      if (!/^\d{4}-\d\d-\d\d$/.test(date) || !item || typeof item !== 'object' ||
          ('closure' in item && !validNames(item.closure)) ||
          ('holiday' in item && !validNames(item.holiday))) return unavailable;
    }
    return { source, days };
  } catch { return unavailable; }
}

export function dayInfo(calendar: Calendar, day: MenuDay, language: Language) {
  const copy = copyFor(language);
  const event = calendar.days[day.date];
  const holiday = event?.holiday?.[language], closure = event?.closure?.[language];
  const serving = !closure && day.meals.length > 0;
  const badge = holiday ? copy.holiday : closure ? copy.closed : serving ? '' : copy.unpublished;
  const title = holiday ? `${copy.publicHoliday} · ${holiday}` : closure ?? (serving ? '' : copy.unpublished);
  const detail = closure ? (holiday ? closure : copy.closureNotice) : serving ? '' : copy.empty;
  return { badge, title, detail, serving, closure, kind: holiday ? 'holiday' : closure ? 'closed' : 'unpublished' };
}
