# 메뉴와 번역 JSON을 읽고 수정하는 방법

Drive의 공개 `current.json`은 독일어 메뉴 `menu`와 영어/한국어 번역 `translations`를 한 묶음에 담습니다. 두 분기는 기존 `menu.json`·`translations.json`과 같은 스키마를 사용합니다. 이 문서는 유지보수자가 필드나 번역 규칙을 바꿀 때 지켜야 할 규칙을 설명합니다. 검사 함수는 `mensa/*_contract.py`에 있습니다. 운영 JSON은 소스에서 추적하지 않으며 고정된 테스트 예제만 `tests/fixtures/menu-data`에 보관합니다.

수집기는 작업 상태와 비공개 재사용 캐시를 수집 호스트의 상태 디렉터리에 저장합니다. 공개 데이터에는 검증한 메뉴와 사용할 수 있는 참조 번역만 담습니다. 웹브라우저는 GitHub Pages에 배포된 JSON을 HTTP로 읽으며, 번역이 없는 항목은 독일어 원문으로 표시합니다. 이 프로젝트는 JSON을 데이터베이스 엔진 없이 파일로 저장합니다.

## 날짜별 식단을 갱신하고 보존하는 규칙

Drive 식단 갱신 프로그램은 새 원본에 나온 날짜의 메뉴와 가격을 최신 값으로 교체하고, Berlin 기준 지난 30일·오늘·원본이 제공한 미래 메뉴를 공개합니다. 날짜가 `today - history_days`보다 과거이면 공개 범위에서 제외합니다. 같은 날짜를 반복 확인한 결과는 따로 쌓지 않고 마지막으로 검사를 통과한 내용 하나만 남깁니다. 보관 기간은 `[retention].history_days`로 조정합니다. 원본에서 사라진 날짜를 보존하는 기본 함수와 별도로 Drive 워커가 이 정책을 적용합니다.

프로그램은 날짜를 합치기 전에 새 원본 자체의 구조·가격 연결·최신 날짜 범위를 검사합니다. 새 원본 범위 안에서 빠진 날짜를 과거 자료로 채워 수집 오류를 숨기지 않습니다. 새 원본의 마지막 날짜보다 뒤에 있던 기존 미래 날짜도 보존 대상이 아닙니다. 번역이 없거나 손상된 항목은 독일어 원문으로 표시하며 새 메뉴·가격을 게시합니다. 별도 번역 작업이 부족한 번역을 보완합니다.

공개 `source.fetched_at`과 `source.sha256`은 해당 공개 메뉴의 기준이 된 원본 관찰 시각과 HTML 해시입니다. 검증·보관 처리한 메뉴에서 이 두 필드만 제외하고 이전 메뉴와 같으면 기존 공개 메뉴를 재사용합니다. 메뉴 순서·가격 원문·주의 표시·구성품·날짜 범위 등 다른 필드는 모두 비교에 포함합니다. 번역 결합과 보관 처리는 생략하지 않으며 새 번역이나 보관 날짜 변경은 새 릴리스를 만들 수 있습니다. 릴리스 해시 계산법은 변경하지 않습니다.

내용이 같은 재확인은 비공개 `source-check.json`에만 최신 관찰을 기록하므로 공개 시각은 수집기의 최근 활동을 뜻하지 않습니다. 보존한 지난 날짜를 다시 수집했다는 뜻도 아닙니다. `coverage`는 보존한 날짜까지 포함한 전체 조회 범위입니다. 화면은 지난 날짜의 메뉴를 선택하면 오늘 제공되는 식단이 아니라는 안내를 표시합니다.

## Drive에서 같은 게시본을 읽는 방법

메뉴와 번역을 함께 게시한 한 묶음을 release라고 부릅니다. [`DrivePublisher`](../mensa/drive_publication.py)는 설정된 폴더의 안정된 파일 ID를 유지하며 `current.json` 한 개를 갱신합니다. 공개 묶음의 최상위 필드는 정확히 다음 네 개입니다.

```json
{"schema_version":1,"release_id":"<64 lowercase hex>","menu":{},"translations":{}}
```

예제의 빈 객체는 구조 설명용입니다. 실제 게시물에는 아래 계약을 모두 통과한 메뉴와 번역이 들어 있어야 합니다. `schema_version`은 1이고 `release_id`는 소문자 SHA256 64자리입니다. Drive 파일 ID·폴더 ID와 릴리스 ID는 서로 다른 값입니다. 파일 ID는 설치에서 계속 유지하며 릴리스 ID는 내용이 달라지면 바뀝니다.

익명 다운로드 주소는 `https://drive.usercontent.google.com/download?id=FILE_ID&export=download&authuser=0&confirm=t`입니다. GitHub Actions 배포 실행기가 저장소 변수 `MENSA_DRIVE_FILE_ID`로 이 주소를 구성하고 공개 JSON을 내려받습니다. API 키와 브라우저 CORS 허용은 필요하지 않습니다. `read_publication`은 기본적으로 envelope·중복 필드·메뉴·번역·해시를 엄격하게 검사합니다. 빌더도 게시 계약과 검토 사전의 구조를 검사하며, 사전 문구와 번역 문장이 같아야 한다는 조건은 적용하지 않습니다. 이 검사를 통과하지 못한 묶음은 배포하지 않습니다.

빌더는 `today=None`으로 검증하므로 배포 성공만으로 최신 원본을 확인했다고 판단할 수 없습니다. 공개 자료의 기준 시각인 `menu.source.fetched_at`, 메뉴 날짜 범위와 수집 호스트의 최근 관찰 기록을 구별합니다. 번역만 보완해 새 릴리스를 게시해도 공개 원본 기준 시각은 바뀌지 않습니다.

검증한 묶음은 Pages 배포물의 `data/publication.json`에 같은 네 필드로 설치합니다. [`createDataClient`](../frontend/data_client.ts)의 `loadPublication`은 같은 사이트의 이 파일을 한 번 요청하고 최상위 필드·스키마·릴리스 ID 형식을 검사합니다. 컨트롤러는 같은 응답의 메뉴와 번역을 각각 검사합니다. 번역 분기 오류는 유효한 독일어 메뉴를 숨기지 않으며, 오래된 응답은 새 화면 상태를 덮어쓰지 못합니다. CDN이 이전 응답을 반환해도 그 응답 안에 메뉴·번역이 모두 있으므로 이전 릴리스 파일의 삭제 여부에 의존하지 않습니다.

배포물에는 `data/current.json` 포인터와 현재 릴리스의 `data/releases/<ID>/menu.json`·`translations.json`도 배포 확인과 구버전 호환을 위해 포함합니다. 새 브라우저 읽기는 이 세 파일을 사용하지 않습니다. Pages 빌드는 이전 릴리스를 누적하지 않으며 수집 호스트의 로컬 보관 정책은 별도로 유지합니다.

브라우저는 메뉴·번역의 해시를 다시 계산하지 않습니다. Python 게시기와 빌더가 두 분기의 전체 계약·연결·릴리스 해시를 검사합니다. 브라우저는 묶음의 최상위 필드·표시 스키마·ID 형식을 검사하고, 번역을 표시할 때 정확한 독일어 이름과 구성품 순서가 맞는지 확인합니다. 불일치는 독일어 표시로 처리합니다.

## 릴리스 해시와 로컬 보존

게시 ID는 JSON 키를 정렬하고 불필요한 공백을 없애며 UTF-8로 바꾼 두 분기에서 계산합니다. 무한/NaN 숫자는 거절합니다. 계산 대상은 `u64be(menu byte length) + menu bytes + u64be(cache byte length) + cache bytes`입니다. u64be는 길이를 8바이트 big-endian 정수로 쓴 값이며 cache는 translations 내용입니다. 이 전체 바이트의 SHA256이 `release_id`입니다. Drive envelope 자체의 바이트 해시는 아닙니다.

로컬 준비 폴더는 [`DirectoryPublisher`](../mensa/releases.py) 형식을 사용합니다.

```text
data/
  current.json                    로컬 선택 포인터
  releases/
    <release_id>/
      menu.json
      translations.json
```

로컬 포인터는 정확히 `{"schema_version":1,"release_id":"<64 lowercase hex>"}`이며 Drive의 네 필드 envelope와 다릅니다. 게시기는 검사를 통과한 두 파일을 저장한 뒤 포인터를 교체하고 이전 릴리스를 남깁니다. 같은 ID에 다른 내용을 덮어쓰지 않습니다. 기본 읽기는 전체 게시 조건을 검사합니다. 워커의 `recover_translations=True` 읽기는 원래 바이트·해시와 메뉴를 확인한 뒤 개별 번역을 복구할 수 있게 원래 쌍을 반환합니다. 정리한 번역을 옛 ID의 내용으로 취급하지 않으며 새 내용에는 새 게시 ID를 계산합니다.

수집 호스트의 로컬 게시 준비 폴더는 Drive 재시도의 입력이며 웹서버에 연결하지 않습니다. 별도로 Pages 빌더는 현재 릴리스의 이 구조와 브라우저용 `data/publication.json`을 배포물에 설치합니다. `--drive-file-id`는 공개 Drive 묶음을, `--data-dir`는 지정한 로컬 메뉴·번역을 입력으로 사용합니다. 비공개 상태·캐시는 배포물에 포함하지 않습니다.

## 수집 호스트의 비공개 상태

`paths.state_dir`에 저장하는 주요 파일은 다음과 같습니다. 실행 방식은 `--config /path/to/worker.toml`을 기준으로 하며, `--base BASE`도 `BASE/worker.toml`의 동일한 설정을 사용합니다.

| 파일 | 역할 |
| --- | --- |
| `queue.json` | 수집 예약 슬롯, 완료 슬롯, 실패 후 대기와 재시도 상태 |
| `source-check.json` | 검증한 최근 원본의 `source`와 `coverage`; 같은 공개 내용의 재확인도 기록 |
| `translation-work.json` | 별도 번역 작업의 대상·준비 릴리스, 시도 횟수, 대기와 오류 상태 |
| `translation-state.json` | 재사용할 번역 캐시와 항목별 사용 기록 |
| `drive-publication.json` | 수집 게시의 이전 공개 릴리스·준비 릴리스·수집 예약 슬롯·목적지 복구 기록 |
| `pages-deployment.json` | Drive 현재본에 대한 Pages 배포 대상·요청·실행 확인·재시도 기록 |
| `last-result.json` | 마지막 실행 결과와 별도로 기록한 번역·배포 결과 |
| `worker.lock` | 수집·번역·배포·유지보수 작업의 동시 실행을 막는 잠금 |

`queue.json`의 `completed_period`는 완료한 Berlin 기준 예약 슬롯입니다. 실제 원본의 구조·현재 날짜 검사를 통과하면 `source-check.json`을 원자적으로 교체합니다. 이후 게시가 실패해도 관찰 기록은 남으며 준비본 재전송·번역 전용 실행·유휴 실행은 이 기록을 갱신하지 않습니다. 원본 수집·검증에 실패하면 기존 기록을 유지합니다. `--status`는 이 로컬 상태를 읽으며 Drive·모델·GitHub에 연결하지 않습니다. 운영자가 원인을 해결한 뒤 사용하는 `--retry-translations`는 번역 오류와 대기를 해제하고 시도 횟수와 수집 큐를 보존합니다. 실제 번역 재개는 다음 일반 실행에서 처리합니다.

## menu.json의 필드

원본 수집 함수 [`scripts/menu_source.py`](../scripts/menu_source.py)는 고정된 원본 페이지에서 날짜별 메뉴를 추출합니다. 메뉴 검사 함수 [`mensa/menu_contract.py`](../mensa/menu_contract.py)는 아래 필드와 원본 가격 연결을 확인합니다. 공개 메뉴의 schema_version은 1입니다.

| 필드 | menu.json에서 뜻하는 내용 |
| --- | --- |
| `source.url`, `source.fetched_at`, `source.sha256` | 공개 메뉴의 기준이 된 원본 주소·관찰 시각·HTML SHA256. 내용이 같으면 유지합니다. |
| `coverage.start`, `coverage.end` | 이 파일에 들어 있는 식단 날짜 범위 |
| `days[].date`, `days[].meals` | ISO 날짜와 그 날짜의 원본 순서 메뉴 목록 |
| `meals[].id` | 원본에서 추출한 각 발생을 구별하는 ID |
| `translation_key` | 이 요리 이름과 순서가 있는 구성품 이름에 연결할 번역 key |
| `category`, `location`, `name_de` | 원본 분류, 위치, 독일어 요리 이름 |
| `components[].name_de`, `components[].notices` | 곁들임 음식 이름과 그 구성품의 원본 주의 표시 |
| `meals[].notices` | 요리 자체의 원본 주의 표시 |
| `prices`, `price_status`, `price_source` | 학생/교직원/방문객 가격과 검증 상태, 그 값을 확인한 원본 가격 기록 |

아래는 한 메뉴의 설명용 예제입니다. 실제 id와 translation_key는 코드가 원문으로 계산합니다.

```json
{
  "id": "<date-source-hash>",
  "translation_key": "<content-hash>",
  "category": "Wahlessen",
  "location": "Aufgang C",
  "name_de": "German dish",
  "components": [{"name_de": "German side", "notices": []}],
  "notices": [],
  "prices": {"student": 350, "staff": 465, "guest": 535},
  "price_status": "verified",
  "price_source": {
    "date": "2026-10-01", "category": "Wahlessen", "name": "German dish",
    "raw": "S: 3,50 | M: 4,65 | G: 5,35"
  }
}
```

가격 검사 함수는 원본의 S/M/G를 학생/교직원/방문객 가격과 각각 대조합니다. 저장 가격은 유로의 정수 센트이므로 예제의 350은 3.50유로입니다. 세 라벨은 각각 한 번 있어야 하며 순서, 소수점/소수 쉼표, 끝의 선택적인 € 기호는 달라도 됩니다. HTML 글씨 꾸밈에도 의존하지 않습니다. 원래 가격 문구는 `raw`에 보존합니다. 개별 가격표는 같은 날짜·분류·독일어 이름의 메뉴에 연결합니다. 라벨 누락·중복, 잘못된 금액이나 소유 관계는 거절합니다.

가격표는 그 가격표가 들어 있는 개별 메뉴에만 적용합니다. 같은 판매대의 마지막 메뉴에 가격표가 하나만 있어도 앞선 메뉴와 공통 가격이라는 근거가 되지 않습니다. 요리 A·요리 B·샐러드 뷔페 중 샐러드 뷔페에만 가격표가 있으면 샐러드 뷔페만 가격을 갖습니다.

구버전은 이런 가격을 앞선 메뉴에 복사하고 `price_source.scope:"counter"`로 기록했습니다. 기존 묶음은 읽기 호환성을 유지하지만 이 값은 확인된 개별 메뉴 가격으로 사용하지 않습니다. 브라우저는 해당 금액을 표시하지 않고, 다음 수집에서 보존하는 과거 메뉴도 `prices:null`, `price_status:"source_pending"`, 해당 메뉴 자신의 출처와 `raw:null`로 정리합니다. 원래 가격표가 있던 메뉴의 금액은 유지합니다. 새 수집은 `scope` 필드를 생성하지 않습니다.

메뉴에 개별 가격표가 없으면 수집 함수는 `prices:null`, `price_status:"source_pending"`, `price_source.raw:null`을 저장합니다. 이전 수집에 가격이 있었더라도 현재 원본에 없으면 같은 상태로 게시합니다. 화면은 “가격 정보 확인 필요” 링크로 원본을 안내합니다. 이 상태는 가격 추가 예정 시각이나 현재 원본의 실시간 상태를 보증하지 않습니다. 유지보수자는 이전 금액이나 다른 메뉴·판매대·날짜·PDF 값으로 이 항목을 채우지 마세요.

원본 수집 함수는 추출 결과와 별도로 HTML의 요리/구성품/주의 표시 요소, metadata 속성, 가격 표시와 S/M/G 표식을 종류별로 세어 대조합니다. 구성품 이름 안의 가격 문구는 원문 설명으로 보존하며 가격표 추출과 가격 표식 집계에서 모두 제외합니다. 구성품의 선택 가격으로 기본 식사 가격을 덮어쓰지 않습니다. 별도 HTML parser가 센 종류별 토큰 개수와 메뉴 추출 코드가 소비한 개수가 같아야 하므로 단순히 요리 개수만 맞추는 검사가 아닙니다. 정보성 안내는 요리 목록에서 제외합니다. 유효한 날짜 탭/패널에 판매대나 요리가 없으면 해당 날짜를 빈 meals 목록으로 반환합니다. 메뉴 검사 함수는 원본 메뉴의 개수·증감량·증감률과 중복 발생 수를 수집 실패의 근거로 사용하지 않습니다. 새 날짜 범위 안의 이전 날짜 누락, 원문 파싱 누락·잘못된 메타데이터·가격 형식 오류는 계속 거절합니다.

게시 전 날짜 검사 함수 `require_current_coverage`([`scripts/update_menu.py`](../scripts/update_menu.py))는 coverage.end가 Berlin 기준 오늘보다 과거이면 거절합니다. `update_menu --validate-only`의 파일 형식/번역 검사는 이 날짜 검사를 대신하지 않습니다.

## 원본 발생 ID와 화면의 중복 제거가 다른 이유

메뉴 ID 계산 코드는 날짜·분류·독일어 이름을 정렬된 compact JSON으로 묶어 SHA256을 계산하고 ISO 날짜와 함께 사용합니다. 원본에서 같은 항목이 반복되면 수집 함수는 두 번째부터 -2, -3 같은 순번을 붙입니다. 서로 다른 발생에 같은 ID를 쓰지 않으며 반복된 원본을 모두 menu.json에 보관합니다.

화면에서 표시할 항목을 고르는 `visibleMeals(day)` 함수([`frontend/selectors.ts`](../frontend/selectors.ts))는 같은 날짜의 항목 중 ID를 제외한 모든 내용이 같은 첫 번째 항목만 반환합니다. 비교에는 분류·위치·독일어 이름·translation_key·순서가 있는 구성품/주의 표시·학생/교직원/방문객 가격 전부·가격 상태와 원문 기록이 들어갑니다. 일간/주간 화면을 그리는 코드는 두 보기에서 이 함수를 사용합니다.

화면 코드는 첫 번째 ID로 카드와 열린 상세를 유지하지만 JSON과 앱의 원본 메뉴 목록은 바꾸지 않습니다. 다른 날짜의 같은 요리, 공통 곁들임 음식, 이름만 같은 변형 메뉴는 유지합니다. 선택한 가격 한 개나 번역 제목만으로 항목을 합치지 않습니다. 유지보수자가 메뉴 필드를 추가하면 Python/브라우저 형식 검사와 이 전체 내용 비교도 함께 검토해 주세요.

## 공개 번역과 비공개 재사용 캐시

번역 파일은 schema_version 1이며 entries에 요리별 번역, notices에 주의 표시 대응표를 저장합니다. 원문으로 번역 key를 계산하는 `source_key` 함수([`mensa/translation_contract.py`](../mensa/translation_contract.py))는 `{"name_de": ..., "components": [...]}`의 키를 정렬하고 공백 없는 UTF-8 JSON으로 직렬화해 SHA256을 계산합니다. components는 원본 순서의 구성품 이름입니다. 원문이나 순서가 바뀌면 key도 바뀝니다.

같은 원문·구성품의 번역은 같은 key에서 재사용하거나 교체합니다. Drive 공개 번역에는 보관 중인 메뉴가 참조하는 key와 주의 표시만 담습니다. 미사용 번역은 비공개 캐시에서 재사용하며 기본 한도는 미사용 180일·식단과 주의 표시 합계 5,000항목·사용 기록 포함 16MiB입니다. 필요하거나 보호된 항목만으로 한도를 넘으면 임의 삭제 대신 게시를 중단합니다. 자세한 정책은 [운영 문서](operations.md#데이터-보관-한도와-정리)에 있습니다.

```json
{
  "schema_version": 1,
  "entries": {
    "<content-hash>": {
      "source": {"name_de": "German dish", "components": ["German side"]},
      "en": {"name": "English dish", "components": ["English side"]},
      "ko": {"name": "한국어 요리", "components": ["한국어 곁들임"]},
      "origin": "reviewed-draft",
      "model": "assistant-draft",
      "prompt_version": "menu-v4"
    }
  },
  "notices": {"Weizen": {"en": "Wheat", "ko": "밀"}}
}
```

번역 검사 함수는 en/ko에 각각 name/components만 있고 구성품 개수가 원문과 같은지 검사합니다. source와 key도 맞아야 합니다. origin은 사람이 작성한 editorial-draft, 검토한 reviewed-draft 또는 model입니다. model과 prompt_version은 어떤 모델/번역 요청 규칙으로 만들었는지 기록합니다. 표현을 정리해도 코드는 원래 작성/생성 출처를 보존하며 사람의 초안을 모델 생성으로 바꾸지 않습니다.

번역 요청 함수는 모델 응답에 `<0xEB><0xA0><0x9D>`처럼 연속된 바이트 토큰이 있으면 UTF-8로 엄격하게 해독해 실제 문자(`렝`)로 복원합니다. 복원할 수 없는 바이트열이나 구조가 잘못된 모델 응답은 해당 항목만 미완성으로 남기고 다음 항목을 처리합니다. 기존 캐시의 잘못된 원문 연결·언어 누락·구성품 수·바이트 토큰은 `recover_cache`가 항목별로 제거하고 현재 원문으로 재생성합니다. 정상 번역은 보존하며 모델을 사용할 수 없으면 원문 표시로 게시합니다. 읽을 수 없는 JSON, 잘못된 컨테이너 스키마, 원본 메뉴나 게시 해시의 손상은 개별 번역 오류와 구분하여 처리합니다.

번역 생성 조건을 기록하는 generation_identity 함수와 재사용을 판단하는 reusable_translation 함수는 `mensa/translation_contract.py`에 있습니다. generation_identity는 모델 종류(provider), 이름(model), 운영자가 선언한 버전(revision)과 번역 규칙·주의 표시 표의 SHA256 지문을 만듭니다. 번역 항목의 같은 이름인 generation_identity 필드에 이 결과가 저장됩니다. reusable_translation은 모델이 만든 항목의 요청 규칙 버전·모델 이름·저장된 생성 조건을 확인해 다시 사용할 수 있는지 판단합니다. TOML 경로에서는 임시 URL/포트/API key가 바뀌어도 같은 모델 버전이면 재사용 판단을 유지할 수 있습니다. 운영자가 모델 내용을 바꾸면 revision도 관리해야 합니다. 환경변수로 실행하는 별도 수동 번역 경로에는 revision 선언이 없으므로 URL이 이 비교 기록에 들어갑니다.

새 모델 번역의 요청 규칙 버전은 menu-v4이고 재사용 지원 버전은 menu-v3/menu-v4입니다. 사람의 편집·검토 번역은 모델의 요청 규칙 버전과 무관하게 재사용합니다. Drive 수집기는 [`RetainedTranslationStore`](../mensa/retention_runtime.py)를 통해 비공개 `translation-state.json`에 `schema_version`, `cache`, `usage`를 함께 원자적으로 저장합니다. 사용 기록은 항목별 `last_used` 날짜와 `pinned` 여부이며 공개 JSON에 넣지 않습니다. 첫 이관에만 기존 `translation-checkpoint.json`을 읽고 새 파일이 생기면 옛 파일을 다시 병합하지 않습니다. 새 원본에서 실제 사용한 항목만 날짜를 갱신하므로 과거 메뉴를 보존하거나 번역만 재시도한 것으로 캐시 수명이 늘어나지 않습니다. Drive envelope에는 검증한 메뉴와 사용할 수 있는 참조 번역을 담고, 사용 기록·모델 작업 상태·미사용 번역은 수집 호스트에 보관합니다.

브라우저는 생성 기록이 아니라 정확한 원문 연결과 표시값을 검사해 번역을 사용합니다. 번역이 원문에 맞지 않으면 독일어 이름/구성품을 유지합니다. 유효한 메뉴 분기가 준비되면 독일어로 화면을 만들고 번역 분기가 준비되면 보완합니다. 번역 분기 실패는 메뉴 실패와 별도로 안내합니다.

## 사람이 검토하는 이름과 주의 표시

유지보수자는 [`data/editorial-translations.json`](../data/editorial-translations.json)에 검토한 구문을, [`data/notice-translations.json`](../data/notice-translations.json)에 정확한 독일어 주의 표시와 영어/한국어 문구를 적습니다. 두 번째 대응표를 코드에서 glossary라고 부릅니다. 기존 정상 번역과 공개본의 교정은 보존하고, 없는 번역에 이 작성 입력이나 LLM을 사용합니다. 사전 변경만으로 기존 공개 번역을 자동으로 덮어쓰지 않습니다. 안내 전용 요청은 원문을 `name_de`, 빈 `components`, `kind:notice`로 전달합니다. 결과의 두 언어 `name`을 `notices[독일어 원문]`의 `en`·`ko`로 저장하며, 요리 번역 항목과 섞지 않습니다.

번역 검사 코드는 오래된 schema 1 파일에서 top-level notices가 생략되면 빈 표로 읽을 수 있습니다. 현재 메뉴의 번역이 빠져도 게시할 수 있습니다. 존재하는 번역은 두 언어·필드·원문 연결·구성품 수·표시 가능한 문자열을 검사하며, 특정 요리명이나 사전 문장과 정확히 같을 것을 요구하지 않습니다. 사전은 번역을 작성하는 입력이며 LLM의 의미 정확성을 판정하는 정답지가 아닙니다. 브라우저도 손상된 개별 번역을 제외하고 해당 항목의 독일어 이름·구성품·주의 표시를 보존합니다. 원문 주의 표시를 삭제하거나 임의의 알레르기를 추가하지 않습니다.

새 번역을 작성할 때 [`mensa/translation_contract.py`](../mensa/translation_contract.py)는 mensaVital/KlimaTeller를 독일어 원문에 남기고 새 제목을 설명형으로 정리합니다. Wikingertopf의 “Meatball stew”/“고기완자 스튜”, Köttbullar의 “Swedish meatballs”/“스웨덴식 미트볼”, 구성품 Peperoni의 “Chili peppers”/“고추”는 새 항목의 작성 기본값입니다. 기존 정상 캐시에는 다시 적용하지 않으며 다른 표현의 게시를 막지 않습니다. 코드와 유지보수자는 vegan 등 식단 의미와 구성품 순서를 보존하고 원문에 없는 재료를 더하지 않습니다.

이름 표현을 정리하는 코드는 이름을 바꾼 항목에 name_policy_version:"semantic-names-v1", 구성품을 바꾼 항목에 component_policy_version:"semantic-components-v1"을 기록합니다. 번역 요청 함수는 모델이 가격·주의 표시를 생성하지 못하게 결과 필드를 제한합니다. Ollama를 선택한 요청은 loopback /api/chat을 사용하고 thinking을 끄며 JSON schema로 결과를 제한합니다. 요청 함수는 정상 완료와 구성품 수를 다시 확인합니다.

화면의 날짜/Today 계산은 Europe/Berlin 기준입니다. 화면은 식단 날짜 범위와 공개 자료 기준 시각을 보여 주고 지난 날짜 선택과 모든 식단 날짜의 만료를 별도로 안내합니다. 내용이 같은 재확인은 공개 시각을 바꾸지 않으므로 48시간 경과만으로 수집기 장애를 판단하지 않습니다. 로컬 파일 작성 코드는 일반 파일시스템을 전제로 하며 Drive 게시기도 전원 손실이나 동시 원격 수정을 원자적으로 복구하지 않습니다. 같은 준비 폴더와 Drive 목적지에는 한 워커만 연결해 주세요.

가격 상태는 공개 자료에 그 메뉴의 확인된 개별 가격이 있는지를 나타냅니다. `source_pending`에는 개별 가격표가 없었던 메뉴와 구버전의 추정 가격을 제거한 메뉴가 포함됩니다. 원본 사이트가 가격을 추가하면 다음 성공한 수집에서 새 게시본을 만들고 별도 배포 작업이 Pages에 반영합니다. 화면 문구로 가격 공개 시점이나 원본의 현재 상태를 단정하지 않습니다.
