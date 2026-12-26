"""공식 Saarbrücken 식단 페이지의 안내 배너에서 명시된 휴무 기간을 읽습니다."""

from datetime import datetime
from html.parser import HTMLParser
import re

from mensa.menu_contract import SOURCE_URL


class _Banners(HTMLParser):
    """메뉴 본문이나 스크립트와 섞이지 않도록 완전히 닫힌 독일어 안내만 모읍니다."""

    def __init__(self):
        super().__init__()
        self.messages = []
        self.parts = None
        self.skip = None
        self.canonical = None

    def handle_starttag(self, tag, attrs):
        if self.skip:
            return
        if tag in {"button", "script", "style", "template"}:
            self.skip = tag
        elif tag == "link" and dict(attrs).get("rel") == "canonical":
            self.canonical = dict(attrs).get("href")
        elif tag == "aside":
            attrs = dict(attrs)
            if (attrs.get("id") in {"infoleiste-general", "infoleiste-fachbereich"}
                    and attrs.get("data-lang", "de") == "de"):
                self.parts = []

    def handle_data(self, data):
        if self.parts is not None and not self.skip:
            self.parts.append(data)

    def handle_endtag(self, tag):
        if tag == self.skip:
            self.skip = None
        elif tag == "aside" and self.parts is not None and not self.skip:
            self.messages.append(" ".join(self.parts))
            self.parts = None


# 같은 문장 안에서 대상, 휴무, 양 끝 날짜를 모두 확인합니다. 예외나 시간 제한이
# 붙은 문구를 종일 휴무로 잘못 읽지 않도록 문장의 일부만 일치하면 버립니다.
_DATE = r"[0-9]{1,2}\.[0-9]{1,2}\.[0-9]{4}"
_PERIOD = rf"(?:am {_DATE}|vo[mn] {_DATE}(?: bis (?:(?:zum|einschließlich) )?| *[–—-] *){_DATE})"
_SUBJECT = (r"(?:(?:alle|unsere|alle unsere) mensen|"
            r"(?:(?:die|unsere) )?(?:uds[ -])?mensa(?: (?:in )?saarbrücken)?)")
_VERB = r"(?:sind|ist|bleiben|bleibt)"
_CAUSE = r"(?:wegen|aufgrund|anlässlich) (?:(?:der|des|einer|eines|von) )?[a-zäöüß-]+"
_CLOSED = re.compile(
    rf"(?:liebe gäste, )?(?:"
    rf"{_SUBJECT} {_VERB} (?:{_CAUSE} )?{_PERIOD}|"
    rf"{_CAUSE} {_VERB} {_SUBJECT} {_PERIOD}|"
    rf"{_PERIOD} {_VERB} {_SUBJECT}"
    rf") (?:{_CAUSE} )?(?:ganztägig )?geschlossen[.!]?"
)
_GREETING = re.compile(
    r"(?:wir wünschen ihnen (?:allen )?)?frohe weihnachten"
    r"(?: und einen guten rutsch ins neue jahr)?[.!]?"
)


def _reason(sentence):
    if "weihnacht" in sentence:
        return "christmas"
    if re.search(r"sanierung|renovierung|umbau|bauarbeiten", sentence):
        return "renovation"
    if re.search(r"ferien|pause|betriebsurlaub", sentence):
        return "break"
    return "special"


def parse_closures(html: str, *, check_source=False) -> list[dict]:
    """배너에서 명시한 첫날과 마지막 날을 모두 포함하며 중복 공지는 한 번만 반환합니다."""
    banners = _Banners()
    banners.feed(html)
    banners.close()
    if check_source and (banners.canonical != SOURCE_URL or banners.parts is not None):
        raise ValueError("Unable to identify the Saarbrücken page")
    closures = []
    for message in banners.messages:
        text = " ".join(message.lower().split())
        # 다른 문장에서 특정 캠퍼스를 제외하거나 시간대를 제한할 수 있습니다.
        # 문맥을 모르는 경우 공지의 일부만 보고 식단을 숨기지 않습니다.
        sentences = [s for s in re.split(r"(?<=[.!?]) ", text) if not _GREETING.fullmatch(s)]
        if not all(_CLOSED.fullmatch(sentence) for sentence in sentences):
            continue
        for sentence in sentences:
            try:
                dates = [datetime.strptime(value, "%d.%m.%Y").date().isoformat()
                         for value in re.findall(_DATE, sentence)]
            except ValueError:
                continue
            period = {"start": dates[0], "end": dates[-1], "reason": _reason(sentence)}
            if dates[0] <= dates[-1] and period not in closures:
                closures.append(period)
    return closures
