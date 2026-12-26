# 식단 갱신 프로그램의 설정과 운영

수집기는 수집 호스트에서 원본 식단·가격을 읽고 사용할 수 있는 번역과 함께 Drive `current.json`에 게시합니다. 번역 작업은 별도 상태로 진행하며 빠진 번역은 독일어 원문으로 표시합니다. 실행 진입점은 [`scripts/local_refresh.py`](../scripts/local_refresh.py)입니다. GitHub Actions 배포 실행기는 이 공개 묶음을 검증해 화면 코드와 함께 Pages에 배포합니다. 웹브라우저는 Pages의 JSON을 읽습니다. 큐·비공개 재사용 캐시·복구 기록은 수집 호스트에 보관합니다.

## 운영 구성과 상태 확인

공통 운영 절차는 명시한 설정 파일을 사용합니다. 호스트별 설치 경로와 자동 실행 방법은 [새 환경 설치](#새-환경에-설치할-때)에서 선택합니다. 일상 식단 갱신에는 데이터 커밋·PR이나 브라우저용 API 키가 필요하지 않습니다.

| 대상 | 경로 또는 설정 |
| --- | --- |
| 코드 체크아웃 | 검토한 코드와 번역 사전을 읽는 `paths.checkout_dir`입니다. |
| 비공개 상태 | 큐·캐시·결과·준비 저널을 보관하는 `paths.state_dir`입니다. |
| 설정 | `--config PATH`로 전체 TOML을 지정합니다. `--base BASE`는 `BASE/worker.toml`을 읽습니다. |
| 로컬 게시 준비 폴더 | 검증한 메뉴·번역 릴리스를 저장하는 `paths.public_dir`입니다. |
| Python | Python 3.12 이상을 사용합니다. |
| 모델 | 준비된 Ollama 또는 MLX를 쓰는 `managed` 또는 실행 중인 endpoint를 쓰는 `external`입니다. |
| 번역 실행 자원 | `resources`의 플랫폼·가용 메모리·CPU 부하 기준을 적용합니다. |
| 자동 실행 | 호스트의 LaunchAgent 또는 systemd timer가 실행 기회를 제공합니다. |
| 데이터 목적지 | 설정한 rclone remote·폴더 ID·안정된 `current.json` 파일 ID |
| 화면 | 기존 GitHub Pages 주소, 저장소 변수 `MENSA_DRIVE_FILE_ID` |
| 원본 확인 시각 | `Europe/Berlin` 기준 매시 00·15·30·45분 |
| Pages 배포 요청 | 선택 `[deployment]`의 저장소·워크플로와 실행 계정의 `gh` 인증 |

검토한 코드 체크아웃에서 실제 설정 경로로 바꾸어 실행합니다. 베를린 날짜 계산은 Python 시간대 정보를 사용하므로 호스트의 시스템 시간대를 바꿀 필요가 없습니다.

```sh
python3 -m scripts.local_refresh --config /path/to/worker.toml --status
```

`--status`는 `queue`, `source_check`, `last_result`, `translation_work`, `deployment`를 읽고 수집·모델·Drive·GitHub 통신을 실행하지 않습니다. 일반 실행은 같은 명령에서 `--status`를 빼며 일정·재시도 대기·잠금을 따릅니다. 수동 호출도 아직 오지 않은 수집 시각이나 재시도 시각을 앞당기지 않습니다. Drive 수집은 모델 자원을 기다리지 않고 번역 생성에 자원 조건을 적용합니다.

`idle`은 새 수집 작업 없음, `waiting`은 재시도 시각 전, `busy`는 다른 실행이 잠금 보유, `completed`는 해당 수집 작업의 Drive 게시 확인 완료입니다. 같은 공개본을 유지한 수집도 완료될 수 있습니다. `deferred`는 작업 조건 미충족이므로 `reason`을 확인합니다. 최상위 수집 결과가 `failed`·`blocked`이면 CLI는 종료 코드 1을 반환합니다. `last_result.translations.status`와 `last_result.deployment.status`는 별도 번역·배포 결과입니다. 수집 완료와 번역·배포 대기 또는 실패가 함께 나타날 수 있으며 종료 코드 0만으로 번역 완료나 Pages 반영을 판단하지 않습니다.

Drive·directory 수집에서 `no_data`는 식단표에 날짜와 메뉴 항목이 없고 원본이 “Für die nächsten 2 Wochen liegen keine Daten vor.”라고 명시한 경우입니다. 작업자는 기존 공개본과 마지막으로 메뉴를 검증한 `source-check.json`을 유지하며, 이번 실행에서 식단 번역·게시·배포를 건너뛰고 종료 코드 0을 반환합니다. 별도로 설정한 조회수 갱신은 새 식단이 없어도 계속됩니다. 안내가 없거나 날짜 탭·패널이나 메뉴 구조가 일부만 남은 응답은 계속 오류로 처리합니다.

일반 수집이나 재시도 시각이 된 수집에서 `no_data`를 확인하면 큐는 해당 슬롯을 완료하고 다음 15분 슬롯에 원본을 다시 확인합니다. 이미 준비한 Drive 업로드가 만료되거나 원격 자료가 바뀌어 새 메뉴가 필요하면 큐는 기존 작업과 준비본을 보존하고 15분 뒤부터 다시 수집합니다. 작업자가 확인한 결과와 해당 슬롯은 `last_result.status`와 `last_result.period`에서 확인합니다.

## 수집 일정·날짜 보존과 운영 한계

자동 실행기는 15분마다 실행 기회를 제공하며 수집 대상은 베를린 매시 00·15·30·45분 일정으로 정합니다. 큐는 아직 수집하지 않은 지난 작업을 최신 예정 시각으로 합치고 이미 준비한 게시·재시도 대기는 보존합니다. 호스트가 꺼져 있거나 잠들었거나 네트워크를 사용할 수 없으면 새 원본을 확인하지 못합니다. 다시 실행할 수 있게 된 후 다음 기회에 최신 작업을 처리합니다. 작업 ID는 Berlin의 날짜·시각을 사용하므로 가을 서머타임 종료 때 반복되는 한 시간의 동일 슬롯을 두 번 실행하지 않습니다. 이 주기는 정확한 실시간 실행 보장이 아닙니다.

원본을 확인할 때마다 업로드하거나 배포하지 않습니다. 검증·날짜 보존 후 `source.fetched_at`과 `source.sha256`만 제외한 메뉴가 같으면 기존 공개 메뉴를 재사용합니다. 번역 결합과 보관 처리는 계속하며 메뉴·가격·주의 표시·가격 원문·번역이나 보관 날짜가 달라지면 새 게시본을 만듭니다. 실제 확인 기록은 비공개 `source-check.json`에 남기므로 공개본의 시각이 유지되어도 수집 성공을 확인할 수 있습니다. 15분 주기는 수집 일정이며 하루 업로드·배포 횟수의 상한이 아닙니다.

일반 실패의 대기는 15 → 30 → 60 → 120 → 240 → 360분이며 이후 360분 상한입니다. 모델의 network/timeout/HTTP 408·429·5xx 오류는 재시도하고 유효한 Retry-After가 더 길면 그 값을 따릅니다. 자동 재시도 불가 모델 실패는 날짜가 바뀌어도 운영자 해제 전까지 유지합니다. 재시도 시각은 가장 빠른 실행 가능 시각이며 실제 실행에는 호스트와 다음 호출 기회가 필요합니다.

새 원본의 날짜는 최신 검증 값으로 교체하고 지난 날짜에는 아래 보관 한도를 적용합니다. 정상적인 메뉴 개수·중복 수 변화와 빈 식단은 허용하며 원문 구조·날짜 연결·가격 출처·가격표 추출은 계속 검사합니다. 현재 원본에 실제로 가격이 없으면 `source_pending`으로 게시하고 이전 금액을 복사하지 않습니다. 새 원본 자체를 먼저 검사하므로 보관 기간 적용으로 수집 누락을 숨기지 않습니다.

번역은 같은 원문·구성품 key에서 재사용하거나 교체하며 공개용 데이터와 비공개 재사용 캐시의 수명을 분리합니다. 과거 메뉴를 단순 순회·복사한 것만으로 미사용 항목의 마지막 사용일을 갱신하지 않습니다. 현재 메뉴·진행 작업·보호된 교정에 필요한 번역은 임의로 제거하지 않습니다.

같은 준비 폴더와 Drive 목적지에 한 수집기만 연결합니다. 업로드 후 읽기 확인은 동시 원격 작성·전원 손실을 원자적으로 되돌린다는 보장이 아닙니다. 원격 오류가 나면 관찰한 결과와 보존한 준비본을 대조해 해당 단계만 복구해 주세요.

## 페이지 조회 통계

GitHub Pages에서 [Cloudflare Web Analytics](https://developers.cloudflare.com/web-analytics/get-started/)를 사용할 때는 호스팅과 DNS를 유지합니다. Web Analytics에 사이트의 호스트 이름을 등록하고 해당 사이트의 스크립트에서 `data-cf-beacon`의 공개 `token` 값만 복사합니다. 저장소의 Settings → Secrets and variables → Actions → Variables에서 `MENSA_CLOUDFLARE_ANALYTICS_TOKEN`으로 등록합니다. 32자리 16진수 공개 사이트 식별자만 허용하며 HTML에 노출되므로 계정 API 키나 비밀 토큰을 입력하지 마세요.

변수를 변경한 뒤 [Pages 배포](deployment.md#github-pages에-화면-코드-게시하기)를 실행합니다. 브라우저에서 식단 페이지를 열고 Cloudflare 대시보드에서 해당 호스트와 식단 경로의 조회를 확인합니다. 여러 프로젝트가 호스트를 공유하면 경로로 구분합니다. 식단 날짜 변경은 페이지를 새로 여는 동작과 다릅니다. 통계를 끄려면 변수를 지우고 다시 배포합니다. 변수가 없거나 비어 있으면 스크립트를 넣지 않습니다.

### 하단에 조회수 표시하기

맥의 Drive 수집기는 `[deployment]` 설정과 전용 파일이 있을 때 15분 주기로 Cloudflare에서 이 저장소의 GitHub Pages 경로와 그 아래 `index.html`의 페이지 조회수를 읽습니다. 봇을 제외한 페이지 로드 횟수이며 방문자 수와는 다릅니다. 베를린 자정 기준으로 집계하며, 수집 첫날에는 어제 값을 `—`로 표시합니다. 날짜가 지난 게시본은 오늘 대신 집계 날짜를 보여 줍니다. 맥이 절전 중이거나 Cloudflare 반영과 Pages 배포가 지연되면 최신 조회가 늦게 보일 수 있습니다.

Cloudflare에서 해당 계정 하나에 [Account Analytics 읽기 권한](https://developers.cloudflare.com/analytics/graphql-api/getting-started/authentication/api-token-auth/)만 부여한 토큰을 만듭니다. 맥의 작업자 상태 경로에 `analytics` 폴더를 소유자 전용(`0700`)으로 만들고 그 안에 `cloudflare.env` 파일(`0600`)을 두세요. 아래 네 항목을 한 줄에 하나씩 `이름=값` 형식으로 따옴표 없이 저장합니다. 이 파일은 Git이나 Actions에 올리지 않습니다.

| 이름 | 값 |
| --- | --- |
| `MENSA_CF_TOKEN` | 통계 읽기 전용 비밀 토큰 |
| `MENSA_CF_ACCOUNT` | Cloudflare 대시보드의 계정 ID |
| `MENSA_CF_SITE` | Web Analytics 주소 중 `siteTag~in`에 해당하는 사이트 ID |
| `MENSA_CF_START` | 추적을 시작한 독일 현지 날짜(`YYYY-MM-DD`) |

맥의 `gh` 로그인에는 이 저장소의 Actions 변수 쓰기와 워크플로 실행 권한이 필요합니다. 수집기는 `analytics/daily.json`에 날짜별 조회수를 보관하며 최근 날짜를 다시 읽어 덮어씁니다. 누적값 보존을 위해 이 파일을 비공개로 백업하세요. 오래된 기록을 다시 가져오면 [Cloudflare 표본 추출](https://developers.cloudflare.com/web-analytics/limits/)에 따라 값이 달라질 수 있습니다. 새 집계가 있으면 `MENSA_PAGE_VIEWS` 저장소 변수에 날짜와 집계값 세 개만 저장하고 Pages 배포를 요청합니다. 공개 페이지에서 확인한 집계가 그대로면 배포를 생략합니다.

실행 결과의 `page_views`는 공개 확인 시 `current`, 배포 대기 중에는 `pending`, 통계 오류 시에는 `unavailable`입니다. 통계 오류는 식단 작업의 종료 상태를 바꾸지 않습니다. 표시를 끄려면 맥의 `analytics` 폴더를 비공개 백업 위치로 옮기고 `MENSA_PAGE_VIEWS`를 삭제한 뒤 Pages를 다시 배포합니다. 사용하지 않는 읽기 토큰은 Cloudflare에서 폐기하세요.

## 공휴일과 멘자 휴무

Pages가 배포 때마다 [공식 식단 페이지](https://www.stw-saarland.de/gastro/mensa-saarbruecken/)에서 독일어 안내 배너를 읽습니다. 식단이 바뀌지 않는 날에도 매일 UTC 04시 17분에 갱신을 요청합니다. Actions 대기 시간에 따라 실제 반영 시각은 달라질 수 있습니다. 달력은 페이지 HTML에 들어가며 식단·번역 게시본의 ID나 수집기 설치를 바꾸지 않습니다.

공식 배너에서 대상과 연도가 명시된 종일 휴무만 읽습니다. 지원하지 않는 문장, 일부 시간대 휴무와 다른 캠퍼스 공지는 건너뜁니다. 공지에서 날짜가 사라지면 다음 빌드에서 자동 표시도 사라집니다. 원본을 읽거나 식별하지 못하면 확인 실패 안내와 함께 공휴일·검토한 예외·기존 메뉴를 표시합니다. 메뉴가 없다는 사실만으로 휴무를 판단하지 않습니다.

법정 공휴일은 [holidays](https://pypi.org/project/holidays/)의 독일 자를란트(`DE-SL`) 달력을 사용합니다. 베를린 기준 전년·올해·내년을 계산합니다. 공휴일에 메뉴가 있으면 그대로 보여 드리며, 종일 휴무가 확인된 날에는 메뉴 대신 휴무 사유를 표시합니다. 새 임시공휴일은 설치한 라이브러리에 즉시 반영되지 않을 수 있습니다.

새 공휴일이나 자동으로 읽지 못한 휴무는 공공기관 또는 멘자 발표를 확인한 후 [calendar-overrides.json](../data/calendar-overrides.json)의 배열에 하루당 한 항목씩 추가해 주세요. 아래 날짜와 주소는 형식 예시입니다. `holiday`는 공휴일, `closure`는 멘자 종일 휴무입니다. 평일 날짜, 근거가 되는 공개 HTTPS 주소와 한국어·영어·독일어 이름을 입력합니다. 같은 날짜에 두 종류를 함께 등록할 수 있지만 같은 종류의 중복은 빌드 오류입니다. 공식 배너와 등록한 휴무가 겹치면 배너의 사유를 사용합니다.

```json
[
  {
    "date": "2030-06-03",
    "type": "holiday",
    "source": "https://example.org/announcement",
    "name": {"ko": "임시공휴일", "en": "Special public holiday", "de": "Sonderfeiertag"}
  }
]
```

수정한 파일이 `main`에 반영되면 Pages가 다시 배포됩니다. 임시 지정이 취소되면 항목을 지워 주세요. 라이브러리 버전을 변경할 때는 [독일 연방은행 공휴일 달력](https://www.bundesbank.de/de/aufgaben/unbarer-zahlungsverkehr/target/feiertagskalender-2027-749314)에서 적용 연도와 전국·자를란트 공휴일을 대조해 주세요. 은행만 쉬는 날은 제외합니다.

## 실패 확인과 재시도

### 수집 확인과 공개 자료 상태를 확인하는 순서

웹사이트는 공개 자료의 기준 시각인 `menu.source.fetched_at`을 표시합니다. 내용이 같으면 이 값은 유지되며 번역만 게시하거나 Pages를 다시 배포해도 바뀌지 않습니다. 따라서 공개본의 나이만으로 수집기 장애를 판단하거나 48시간 경고를 표시하지 않습니다. 공개 날짜가 모두 과거이거나 선택 날짜가 과거이면 화면은 해당 날짜 안내를 표시합니다. 수집기의 실제 최근 확인은 비공개 `source_check`에서 확인합니다.

1. 웹브라우저 Network에서 Pages의 `data/publication.json`을 확인합니다. 한 응답의 `menu.source.fetched_at`, `menu.coverage`, `release_id`를 기록하고 원본 식단표의 현재 내용과 대조합니다. 메뉴와 번역은 이 응답에 함께 들어 있습니다.
2. 수집 호스트에서 `--status`를 실행합니다. `source_check.source.fetched_at`은 구조·현재 날짜 검사를 통과한 최근 원본 확인 시각입니다. `queue.completed_period`는 완료한 예정 슬롯이고 `last_result.at`는 마지막 실행 결과 기록 시각입니다. `queue.pending`이 있으면 `period`, `phase`, `attempts`, `next_attempt_at`, `last_error`를 확인합니다.
3. 마지막 실행 시각도 오래되었다면 호스트의 전원·잠자기·로그인 또는 서비스 상태와 자동 호출 로그를 확인합니다. 최근 실행이 실패했다면 `last_result.reason`과 수집 오류를 확인합니다. `waiting`이면 기록한 재시도 시각을 지킵니다. 번역 상태만 실패했다면 수집 완료와 Drive 게시 여부를 별도로 확인합니다.
4. 익명 다운로드한 Drive `current.json`의 `release_id`와 Pages 값을 비교합니다. 내용이 바뀌지 않았다면 오래된 공개 기준 시각은 정상입니다. 원본 확인에 실패했으면 수집·인증 경로를, 원본을 확인했지만 게시에 실패했으면 Drive 업로드 경로를 조사합니다. Drive와 Pages ID가 다르면 `deployment`와 Actions의 다운로드·검증·배포 결과를 확인합니다. 배포 작업은 별도로 재시도하며 필요하면 [수동 배포](deployment.md#github-pages에-화면-코드-게시하기)를 요청합니다.
5. 배포가 성공했는데 웹브라우저가 이전 자료를 보이면 페이지를 다시 불러오고 Network의 실제 `data/publication.json` 응답과 `Age`·`Cache-Control`을 확인합니다. CDN 캐시가 남아 있으면 이전 게시본의 메뉴·번역을 함께 표시할 수 있습니다. 구버전 화면이 포인터와 릴리스 파일을 따로 요청한다면 새 JavaScript가 적용되었는지도 확인합니다. 번역 보완만으로도 릴리스 ID가 바뀔 수 있으므로 새 ID와 새 원본 수집을 구별합니다.

`--status`는 원격 상태를 확인하지 않습니다. 공개 페이지는 수집 호스트의 비공개 상태를 읽지 않으므로 수집기의 가동 여부를 보여 주지 않습니다. 실제 확인 기록, Drive 게시본, Pages 게시본을 단계별로 대조합니다.

### 상태와 준비본 보존

Drive·directory 모드에서는 수집과 번역이 같은 잠금 아래 별도 상태로 진행합니다. 수집은 모델 자원을 기다리지 않고 원본 메뉴·가격과 사용할 수 있는 번역을 게시합니다. 번역이 빠지거나 손상된 항목은 독일어로 표시합니다. `--status`의 `translation_work`와 마지막 결과의 `translations`에서 번역 상태를 확인합니다. `idle`·`completed`·`deferred`·`waiting`·`blocked`·`failed`는 번역 결과이며 성공한 수집을 실패로 바꾸지 않습니다. 상태 조회는 Drive·모델을 호출하지 않습니다.

| 보존할 대상 | 의미 |
| --- | --- |
| `queue.json`, `last-result.json` | 완료/대기 수집 시각·시도·대기·오류와 최근 결과입니다. |
| `source-check.json` | 검증한 최근 원본의 주소·확인 시각·HTML 해시와 날짜 범위입니다. 게시 실패 후에도 원본 확인 성공은 기록하며 준비본 재전송·번역만 실행할 때는 갱신하지 않습니다. |
| `pages-deployment.json` | Pages 배포 대상·요청·실행 확인·재시도 기록입니다. Drive 게시 및 수집 큐와 별도로 유지합니다. |
| `translation-state.json` | 검증한 중간/재사용 번역과 마지막 사용일·보호 여부를 함께 저장합니다. 공개 파일이 아닙니다. |
| `translation-work.json` | 번역 대상·준비 게시본 ID, 시도·재시도 시각·안전한 오류와 자동 재시도 중지 상태입니다. 수집 큐와 별도입니다. |
| `translation-checkpoint.json` | 전환 전 중간 번역입니다. 새 번역 상태가 생기기 전 한 번만 읽고 이후 재병합하지 않습니다. |
| `retention-releases.json` | 로컬 준비본과 원격 성공본을 구별하는 소유권·성공 기록입니다. |
| `drive-publication.json` | 준비한 수집 예약 슬롯·릴리스 ID·목적지와 이전 공개 릴리스 ID입니다. 업로드 결과가 불명확해도 같은 준비본으로 재개하는 입력입니다. |
| `worker.toml` | 경로·모델/revision·자원·Drive 목적지입니다. OAuth 비밀을 넣지 않습니다. |
| 로컬 게시 준비 폴더의 `data/current.json`, `data/releases/` | 완성된 로컬 묶음입니다. 현재 포인터가 가리키는 준비본이 원격에서 성공 확인된 게시본과 항상 같지는 않습니다. |

업로드가 실패하거나 응답을 잃어도 준비한 로컬 묶음과 저널을 삭제하지 않습니다. 다음 실행은 원격을 검사하여 이미 같은 내용이면 업로드를 생략하고 완료를 이어갑니다. 같은 수집 예약 슬롯의 목적지가 바뀌면 중단하므로 장애 복구 중 파일 ID를 임의로 새로 만들지 않습니다. 원격 중복 파일·ID 불일치·손상된 envelope는 내용을 보존하여 조사합니다.

새 수집은 Drive의 현재 공개 묶음을 기준으로 삼아 공개본의 교정과 이력을 유지합니다. 재시도 중 원격이 원래 기준이나 준비본과 다른 유효한 묶음으로 바뀌었으면 그 공개본에서 다시 준비합니다. 수집 도중 다시 바뀌면 덮어쓰지 않고 다음 재시도로 넘깁니다. 로컬 준비 포인터만 보고 공개본의 교정을 되돌리지 않습니다.

파일 수정·백업·코드 반영 전에는 [플랫폼별 중지 절차](#새-환경에-설치할-때)로 자동 실행과 현재 작업을 멈추며 별도 수동 작업도 중지합니다. 수정 도구도 같은 `worker.lock`의 OS 잠금을 확보해야 합니다. 비공개 상태·로컬 게시 준비 폴더·설정·저널을 일관된 백업으로 보존하고 잠금 파일을 삭제하지 않습니다.

### 모델 시작 실패와 자동 복구

managed Ollama는 준비 응답을 기다리는 동안 짧은 HTTP 요청 사이에 시작한 프로세스의 종료와 해당 프로세스 그룹의 CPU·로그 활동을 확인합니다. 프로세스가 종료되면 `model_process_exited`, 준비되지 않은 채 CPU 사용량 증가나 로그 변화가 `inference.startup_idle_seconds` 동안 관찰되지 않으면 `model_startup_stalled`로 분류합니다. 기본 무활동 시간은 120초입니다. CPU·로그 활동을 계속 관찰하는 시작 작업에는 전체 경과 시간만으로 종료하는 제한을 적용하지 않습니다.

이 두 실패를 감지하면 워커는 자신이 시작한 프로세스 그룹을 정리한 뒤 `inference.startup_restarts` 횟수까지 새 프로세스로 다시 시도합니다. 기본값 1은 최초 시작에 더해 최대 한 번 재시작한다는 뜻이며 0은 이 즉시 재시작을 끕니다. 한도를 소진하면 실패를 번역 작업 상태에 남기고 기존의 지속되는 재시도 대기를 따릅니다. 이전에 완료한 번역은 보존합니다. `external` endpoint에는 이 감시와 프로세스 종료를 적용하지 않습니다.

시작 상태 관찰 자체가 불가능하면 `model_health_unavailable`로 기록하고 즉시 재시작 대신 기존 재시도 대기로 넘깁니다. 세 오류는 모두 재시도 가능하며 `translation-work.json`의 `generation_failure`에는 `code`와 `retryable`을, `last_error`에는 안전한 메시지를, `next_attempt_at`에는 다음 재시도 가능 시각을 남깁니다. 상태의 안전한 오류에 비공개 모델 로그 원문을 포함하지 않습니다.

CPU 사용이나 로그 출력은 실제 준비 진행을 보장하지 않습니다. 계속 CPU를 쓰거나 같은 로그를 반복하는 멈춤은 이 무활동 감시만으로 발견할 수 없습니다. 반복 실패를 조사할 때는 `--status`의 번역 오류와 `inference.log_dir`의 비공개 모델 로그, 호스트 자원 상태를 함께 확인해 주세요. 무활동 시간을 늘리는 것만으로 모델·권한·실행 파일 문제를 고쳤다고 판단하지 않습니다.

### 번역 재시도와 작업 재개

원인인 인증·통신·자원·모델·원문 문제를 먼저 고칩니다. 기존 개별 번역의 손상·원문 연결 오류는 캐시에서 제외하고 다시 생성합니다. 새로운 모델 응답이 JSON·필드·구성품 수를 지키지 않으면 해당 항목을 미완성으로 남겨 다음 항목으로 진행하고, 남은 번역은 대기 후 재시도합니다. 기존 번역 문장과 다르다는 이유로 실패시키지 않습니다. 미등록 주의 표시도 원문을 유지하며 번역합니다. 인증·설정 같은 자동 재시도 중지 원인을 고친 뒤에는 다음 명령으로 번역 대기만 해제합니다.

```sh
python3 -m scripts.local_refresh --config /path/to/worker.toml --retry-translations
python3 -m scripts.local_refresh --config /path/to/worker.toml --status
```

이 명령은 같은 `worker.lock` 아래 번역 대기와 오류만 해제하고 시도 이력·수집 큐·공개 자료는 보존합니다. 모델이나 수집을 즉시 실행하지 않으며 다음 정상 호출에서 작업합니다. 수집·업로드 실패의 대기는 이 명령으로 해제하지 않습니다.

번역 작업이 정상 완료되면 재시도 지연 계산에 사용하는 `attempts`를 0으로 초기화합니다. 이후 새 오류는 첫 실패의 대기 시간부터 시작하며, 과거 장애의 긴 대기 시간을 이어받지 않습니다. 수동 대기 해제만으로는 이 값을 초기화하지 않습니다.

상태에서 수집 시각·단계·시도와 준비 저널이 보존됐는지 확인한 뒤 플랫폼별 절차로 기존 자동 실행을 재개합니다.

기존 Git 게시의 `snapshot-journal.json`·commit/run 번호·복구 참조는 전환 전 작업 확인과 역사 보존 대상입니다. 이를 Drive 복구 절차에 섞거나 삭제하여 전환을 강행하지 않습니다. 현재 `directory`·`github` 예제는 명시적인 기존 설치 호환용이며 Drive의 기본 설정으로 복사하지 않습니다.

## 설정 파일의 경로·모델·게시 값

[`config/worker.drive.example.toml`](../config/worker.drive.example.toml)은 상대 경로의 Drive 예제입니다. `load_worker_config`는 `[paths]`, `[inference]`, `[resources]`, `[publication]`과 선택적인 `[retention]`, `[deployment]`를 받습니다. 보관 설정 생략 시 아래 기본값을 적용하며 알 수 없는 키·0 이하 한도·잘못된 형식을 거절합니다. 상대 경로는 TOML 위치 기준이며 symlink의 실제 경로도 확인합니다. `~`·환경변수는 확장하지 않습니다.

| 키 | Drive 운영에서의 의미 |
| --- | --- |
| `paths.checkout_dir` | 코드와 검토 번역 사전을 읽는 체크아웃입니다. 운영 JSON을 쓰지 않습니다. |
| `paths.state_dir` | 0700 비공개 큐·결과·중간 번역·준비 저널 폴더입니다. |
| `paths.public_dir` | 검증한 메뉴·번역 릴리스를 담는 로컬 게시 준비 폴더입니다. |
| `inference.mode` | `managed`는 Ollama나 MLX를 시작하고 종료하며 `external`은 실행 중인 모델을 사용합니다. |
| `inference.provider` | managed는 `ollama` 또는 `mlx`, external은 `ollama` 또는 `openai`입니다. |
| `inference.model`, `revision` | 실제 모델 이름과 버전입니다. managed Ollama는 실제 보고되는 digest와 revision이 일치해야 합니다. |
| `inference.startup_idle_seconds` | managed 전용 선택 값이며 기본 120초입니다. Ollama의 시작 중 무활동 한도이며 MLX에서는 가중치 확인을 포함한 시작 응답 대기 한도입니다. |
| `inference.startup_restarts` | managed 전용 선택 값이며 기본 1입니다. 시작 실패를 정리한 뒤 즉시 재시작할 최대 횟수인 0 이상의 정수입니다. |
| `resources.platform` | 실제 호스트의 `macos` 또는 `linux`입니다. |
| `resources.min_available_bytes` | 최소 가용 메모리의 양의 정수 바이트입니다. |
| `resources.max_load_per_cpu` | 가용 CPU 용량에 곱할 양의 유한 부하 계수입니다. |
| `publication.mode` | Drive 설치는 `drive`입니다. |
| `publication.remote` | 인증된 rclone remote 이름이며 `:`로 끝납니다. |
| `publication.folder_id`, `file_id` | 목적지 폴더와 `current.json`의 ID입니다. 영문자·숫자·밑줄·하이픈 10~200자입니다. |
| `deployment.repository`, `workflow` | Drive 게시 후 Pages 배포를 요청할 `owner/repository`와 workflow 파일 이름입니다. 이 선택 설정을 생략하면 자동 배포를 요청하지 않습니다. |

checkout/state/public 세 경로는 같거나 서로 포함할 수 없습니다. managed의 `binary`, `models_dir`, `log_dir`도 명시해야 하며 모델/로그는 checkout·데이터 준비 폴더와 겹칠 수 없습니다. binary는 데이터 준비 폴더 안에 둘 수 없습니다. 경로는 아직 없어도 선언할 수 있지만 기존 경로의 파일/폴더 종류가 다르면 거절합니다. 설정 읽기는 모델·Drive 인증·호스트 적합성을 확인하거나 수집기를 활성화하지 않습니다.

external에는 `url`만 추가하고 managed 전용 키를 섞지 않습니다. Ollama의 실제 요청은 loopback `/api/chat`을 사용하며 query를 허용하지 않습니다. OpenAI-compatible은 실제 요청 endpoint 전체를 지정합니다. 설정 기반 CLI에는 API key TOML 필드가 없으며 현재 빈 key를 전달하므로 인증이 필요한 endpoint는 별도의 검토된 연결이 필요합니다.

모델 번역 재사용은 provider/model/revision과 번역 정책·주의 표시 대응표의 지문으로 판단합니다. 일시적인 URL·포트·API key는 설정 기반 재사용 정체성에 넣지 않습니다. MLX는 파일 지문을 확인하고 Ollama는 제공된 태그 정보를 확인합니다. 외부 모델의 revision은 운영자가 지정합니다. Drive의 `--base`와 `--config`는 같은 설정 기반 번역 실행기를 사용합니다. `--base`는 설정 파일을 BASE에서 찾는 편의 경로입니다. 모델·자원은 TOML 선언을 적용하고 전원 조건은 선택한 플랫폼의 구현을 사용합니다. 생성 조건 기록이 없는 이전 모델 번역은 우선 표시하고 별도 번역 작업에서 현 설정으로 재생성할 수 있습니다. 운영체제별 자동 실행 등록과 자원 측정은 해당 호스트에 맞는 구현을 사용합니다.

### Apple Silicon에서 로컬 Glimmer로 전환하기

수집기와 별도로 `mlx-vlm`이 Muse Glimmer를 지원하는 Python 가상 환경과 로컬 MLX 가중치 폴더를 준비합니다. Python 3.12와 `mlx-vlm==0.8.6`에서 텍스트 입력을 확인했습니다. 수집기 Python에 MLX를 설치할 필요는 없습니다. 기존 멘자 설치에서는 가중치를 `BASE/models/glimmer`에, 가상 환경을 `BASE/runtime/mlx`에 두세요. 해당 경로를 설정하면 `models`와 `runtime`에 보존한 기존 모델과 실행 파일도 식단 저장 용량에서 제외됩니다. 모델 파일은 Pages나 저장소에 포함하지 마세요.

[자동 실행을 멈추고](#실패-확인과-재시도) 기존 설정을 백업합니다. 체크아웃에서 `python3 -B -m mensa.glimmer_worker --revision BASE/models/glimmer`을 실행하고 출력된 `sha256:`으로 시작하는 값 전체를 아래 `revision`에 지정합니다. 모델 폴더의 가중치·설정·채팅 템플릿 파일을 변경했다면 다시 계산합니다. `worker.toml`에서 기존 `[inference]` 절만 교체하고 실행 파일은 가상 환경의 Python 경로를 유지합니다.

```toml
[inference]
mode = "managed"
provider = "mlx"
model = "Muse-Glimmer-1.5-30B-MLX-4bit"
revision = "위 명령으로 계산한 지문"
binary = "runtime/mlx/bin/python"
models_dir = "models/glimmer"
log_dir = "logs"
```

`python3 -m scripts.local_refresh --base BASE --status`에서 설정을 확인하고 자동 실행을 재개합니다. 유효한 새 식단에 모델 번역이 필요할 때 수집기가 파일 지문을 확인하고 한 번 로드한 모델을 묶음 안에서 재사용합니다. 별도 HTTP 서버를 띄우지 않습니다. 완료한 최종 응답만 기존 메뉴와 주의 표시 검증을 거쳐 저장합니다. 원본이 휴무 중이고 공개 식단이 만료됐다면 새 식단을 받을 때까지 자동 번역을 보류합니다. 전환을 되돌릴 때는 자동 실행을 멈추고 이전 설정의 `[inference]` 절을 복원합니다.

## 새 환경에 설치할 때

Python 3.12 이상, rclone, 선택한 모델의 실행 파일·가중치와 실행 계정을 준비합니다. Drive 인증은 실제 수집기 사용자로 설정합니다. 코드는 읽는 경로, 비공개 상태, 로컬 게시 준비 폴더를 분리하고 Drive 예제의 모델·revision·자원·remote·ID를 실제 값으로 채웁니다. 모델을 자동으로 다운로드하거나 파일럿 예제를 실행 가능 증거로 취급하지 않습니다.

### Linux의 systemd 설치

Drive 예제와 `configure_drive`가 생성하는 설정은 macOS 자원 기본값을 사용합니다. Linux에서는 활성화 전에 실제 경로와 아래 필드를 조정합니다. 다음은 32 GiB 여유 메모리 기준을 유지하는 배치 예이며 모델과 호스트에 맞게 자원 기준을 선택합니다.

```toml
[paths]
checkout_dir = "/opt/mensa/worker-checkout"
state_dir = "/var/lib/mensa/private"
public_dir = "/var/lib/mensa/publication"

[inference]
mode = "managed"
provider = "ollama"
model = "gemma4:31b"
revision = "REPLACE_WITH_EXACT_OLLAMA_MODEL_DIGEST"
binary = "/var/lib/mensa/private/runtime/ollama"
models_dir = "/var/lib/mensa/private/models"
log_dir = "/var/lib/mensa/private/logs"

[resources]
platform = "linux"
min_available_bytes = 34359738368
max_load_per_cpu = 0.6
```

이 블록은 전체 설정의 일부입니다. `[publication]`의 실제 remote·폴더/파일 ID, 자동 Pages 요청에 사용할 `[deployment]`와 `[retention]`을 함께 유지합니다. 모델을 바꾸면 `model`과 실제 `revision`도 바꿉니다. `configure_drive`는 생성 기본값과 다른 기존 설정을 충돌로 처리하므로 Linux용으로 조정한 설정을 다시 덮어쓰는 도구로 사용하지 않습니다.

[`deploy/mensa-refresh.service`](../deploy/mensa-refresh.service)·[timer](../deploy/mensa-refresh.timer)의 `WorkingDirectory`, Python 경로, `ExecStart --config`, `User`·`Group`, `ReadWritePaths`를 실제 배치에 맞춥니다. 위 예에서는 `/var/lib/mensa/private`와 `/var/lib/mensa/publication`에 쓰기를 허용해야 합니다. `ProtectHome=true` 조건에서도 실행 계정이 rclone과 GitHub CLI의 인증 설정을 읽을 수 있게 준비합니다. 기본 홈 밖에 둔다면 서비스에 `RCLONE_CONFIG`와 `GH_CONFIG_DIR` 경로를 지정하고 인증 파일을 비공개로 관리합니다. 서비스 환경에서도 `rclone`과 `gh` 실행 파일을 찾을 수 있어야 합니다.

같은 서비스 계정에서 `python3 -m scripts.local_refresh --config /etc/mensa/worker.toml --status`를 확인합니다. 최초 설치에서는 호스트에 맞게 조정한 서비스·timer 파일을 배치하고 활성화합니다.

```sh
sudo install -m 0644 deploy/mensa-refresh.service deploy/mensa-refresh.timer /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now mensa-refresh.timer
```

실제 서비스 실행 결과와 `--status`를 확인합니다. 예제 timer는 부팅 2분 후와 서비스 종료 15분 후에 실행 기회를 줍니다. Linux 자원 검사는 보이는 proc/cgroup-v2·CPU affinity를 반영하고 AC 전원은 검사하지 않습니다. 다른 GPU 작업이나 숨은 상위 제한까지 확인하지는 못합니다.

설치된 서비스의 중지·재개에는 다음 명령을 사용합니다.

```sh
sudo systemctl stop mensa-refresh.timer mensa-refresh.service
sudo systemctl start mensa-refresh.timer
```

### macOS의 LaunchAgent 설치

macOS에서는 예를 들어 `~/Library/Application Support/Mensa`를 BASE로 사용할 수 있습니다. BASE의 `checkout` 연결, `runtime/ollama`, `models`, `logs`와 `worker.toml`을 준비합니다. 코드 체크아웃과 로컬 게시 준비 폴더의 실제 경로는 BASE 밖에 둡니다. 설치기에 사용하는 Python 3.12 이상 실행 파일이 LaunchAgent 명령에도 기록됩니다.

```sh
python3 -m scripts.install_local_worker --base "$HOME/Library/Application Support/Mensa"
```

설치기는 `BASE/Mensa Refresh` 실행 래퍼를 소유자 전용 권한(`0700`)으로 준비한 뒤 현재 사용자의 `~/Library/LaunchAgents/io.github.garlicvread.mensa-refresh.plist`를 작성·등록합니다. launchd는 등록 시와 900초 간격으로 이 래퍼를 호출합니다. 래퍼는 `exec "$@"`로 설치에 사용한 Python에 인수와 환경 변수를 그대로 전달해 `-m scripts.local_refresh --base` 수집기를 실행합니다.

재설치할 때 설치기는 현재 사용자가 소유하고 내용이 일치하는 일반 파일만 래퍼로 재사용하며 필요하면 권한을 `0700`으로 복구합니다. 같은 경로에 수정한 파일이나 다른 소유자의 파일, 심볼릭 링크, 하드 링크 또는 디렉터리가 있으면 설치를 중단합니다. 해당 경로의 용도를 확인하고 필요한 파일을 별도 경로에 보존한 뒤 다시 설치해 주세요.

plist 저장에 실패하면 설치기는 이번에 생성한 래퍼만 정리합니다. 기존 래퍼나 설치 중 내용이 바뀌거나 교체된 파일은 보존합니다. 기존 plist도 그대로 유지하며 새 작업을 등록하지 않습니다.

Python을 직접 호출하는 기존 LaunchAgent에 래퍼를 적용하려면 위 설치 명령을 한 번 다시 실행해 주세요. 이후 일반 코드 갱신이나 Drive 전환에서는 정상 LaunchAgent를 재설치할 필요가 없습니다.

현재 작업을 중지할 때는 다음 명령을 사용합니다.

```sh
launchctl bootout "gui/$(id -u)/io.github.garlicvread.mensa-refresh"
```

작업을 재개할 때는 같은 사용자로 실행합니다.

```sh
launchctl bootstrap "gui/$(id -u)" "$HOME/Library/LaunchAgents/io.github.garlicvread.mensa-refresh.plist"
launchctl kickstart "gui/$(id -u)/io.github.garlicvread.mensa-refresh"
```

### macOS의 로그인·화면 잠금·잠자기

화면 잠금은 로그인 세션을 유지하므로 호스트가 깨어 있으면 실행할 수 있습니다. 번역 생성에는 메모리·CPU 부하와 AC 전원 또는 배터리 없음 조건도 적용합니다. 로그아웃·시스템 잠자기·전원 꺼짐 동안에는 이 LaunchAgent가 실행하지 않습니다. 깨어난 후 다음 기회에 큐가 최신 미수집 시각을 판단하며 이미 준비한 게시와 재시도 대기는 유지합니다. LaunchAgent는 강제로 깨우지 않습니다.

잠자기 설정은 `pmset -g custom`과 [Apple 안내](https://support.apple.com/guide/mac-help/set-sleep-and-wake-settings-mchle41a6ccd/mac)로 확인합니다. `sleep 0`도 수동 잠자기·덮개 닫기·전원 꺼짐을 막지는 않습니다. FileVault 재부팅 후 첫 잠금 해제는 사용자가 수행합니다. 수집기는 로그인 암호나 디스크 암호화를 바꾸지 않습니다.

### 개발 산출물과 체크아웃 검사

Drive 수집기는 소스 체크아웃을 읽기만 합니다. 개발·검사는 운영 체크아웃과 분리하고, 검토 코드의 fast-forward는 자동 실행을 멈춘 뒤 같은 `worker.lock` 아래에서 진행합니다. 기존 미커밋/미추적 파일·큐·모델은 보존합니다. Git이 무시하는 개발 결과와 운영 데이터는 서로 다른 수명으로 관리하며, 코드 정리 때문에 로컬 게시 준비 폴더를 삭제하지 않습니다.

## Drive 연결과 후임자 인계

수집기 실행 계정에 rclone을 준비하고 `rclone config`로 자신의 Google Drive 연결을 만듭니다. `publication.remote`에는 `gdrive:` 같은 rclone remote 이름을 넣습니다. 기존 파일을 읽고 목적지 파일을 작성할 수 있는 인증이 필요합니다. 후임자는 자신의 계정으로 인증하고 remote·폴더 ID·파일 ID를 설정합니다. 다른 운영자의 OAuth token을 문서나 소스에 복사하지 않습니다.

OAuth client와 인증 수명은 [rclone 공식 자체 client ID 안내](https://rclone.org/drive/#making-your-own-client-id)를 확인해 준비합니다. client ID/client secret과 token은 rclone의 비공개 설정에서 관리하고 수집기 TOML·Git·로그·사이트에 넣지 않습니다. 이 절차에 결제 활성화나 유료 서비스 추가를 포함하지 않습니다.

운영자는 목적지의 공개 읽기 설정을 준비한 뒤 아래 주소가 로그인 없이 JSON을 반환하는지 확인합니다. 프로그램과 전환 절차는 폴더·파일의 공유 설정을 변경하지 않습니다. 폴더 이름을 바꾸어도 폴더 ID는 유지됩니다.

```text
https://drive.usercontent.google.com/download?id=FILE_ID&export=download&authuser=0&confirm=t
```

`FILE_ID`는 `current.json`의 파일 ID이며 폴더 ID와 다릅니다. 익명 HTTP 요청과 실제 Actions 실행에서 성공 상태·JSON 본문을 확인합니다. 서버 측 다운로드이므로 Drive 응답의 브라우저 CORS 허용은 필요하지 않습니다. Drive 로그인 화면이나 HTML 다운로드 확인 페이지는 성공한 데이터 응답이 아닙니다. 수집기는 `publication.file_id`를 사용하고 Pages 배포 실행기에는 Actions 변수로 같은 파일 ID를 전달합니다. 브라우저용 API 키는 필요하지 않습니다.

수집기는 Drive 게시본을 별도 배포 상태와 대조하고 아직 반영하지 않은 릴리스를 `workflow_dispatch`로 요청합니다. `pages-deployment.json`을 먼저 기록하고 실행을 조회하므로 응답을 잃거나 수집기가 다시 시작해도 확인을 이어갑니다. 배포 실패는 다음 호출에서 재시도하며 새 메뉴 수집이나 번역을 실패로 바꾸지 않습니다. 업로드 직후 로컬 배포 기록을 쓰기 전에 종료되어도 다음 실행이 Drive 현재본에서 배포 대상을 복구합니다.

운영자는 `[deployment]`에 아래 값을 설정하고 수집기 실행 계정의 기존 `gh` 인증에 해당 저장소의 Actions 실행 권한이 있는지 확인합니다. 자격 증명은 TOML에 넣지 않습니다. 이 설정이 없으면 Drive 게시만 수행하므로 Pages는 main push 또는 수동 배포로 갱신해야 합니다.

```toml
[deployment]
repository = "garlicvread/2026_KIST_EU_accelerating_MENSA_menu_lookup"
workflow = "update-and-deploy.yml"
```

Actions의 `Deploy Pages and menu data`는 요청한 `release_id`가 새로 내려받은 Drive 묶음과 맞으면 배포하며, 더 최신 묶음으로 대체된 요청만 데이터 배포를 생략합니다. 내용이 같은 경우의 반복 요청은 수집기의 배포 상태가 억제합니다. 공개 Pages 캐시를 배포 생략의 근거로 사용하지 않습니다. main push·일반 수동 요청·달력 정기 갱신은 코드와 데이터를 함께 배포합니다. 수동 요청은 [실행 명령](deployment.md#github-pages에-화면-코드-게시하기)을 사용합니다. 다운로드·검증·빌드가 실패하면 기존 Pages 배포를 유지합니다. Drive 게시 완료와 Pages 반영 완료는 별도 단계이므로 Drive 묶음과 Pages `data/publication.json`의 릴리스 ID를 대조합니다.

배포 실행은 `build`(검사·Drive 읽기·빌드·업로드)와 그 성공을 기다리는 `deploy`(Pages 게시)로 나뉩니다. `deploy`만 실패했다면 [실패 작업만 재실행하는 절차](deployment.md#github-pages에-화면-코드-게시하기)로 이미 올린 파일을 재사용합니다. 파일이 만료됐으면 새 실행을 시작합니다. 업로드 성공 직후 `No artifacts named "github-pages"`가 발생한 로그를 메뉴·번역 검증 실패로 해석하지 마세요.

폴더 안의 예약 이름은 `current.json` 한 개입니다. 수집기는 기존 파일의 ID와 내용을 확인하고 같은 파일을 갱신합니다. 이름 중복·ID 불일치·유효하지 않은 기존 묶음은 오류로 처리합니다. 폴더의 다른 파일을 삭제·동기화하지 않습니다. 인계 기록에는 코드 버전, 설정·비공개 상태·로컬 게시 준비 경로, remote 이름, 폴더/파일 ID, 배포 저장소·워크플로·실행 계정, 모델/revision, 마지막 원본 확인·게시·배포 확인을 남기며 인증 비밀은 제외합니다.

이 구조는 기존 Drive·GitHub Pages의 저장 공간과 사용 한도를 이용합니다. 추가 유료 호스팅·용량 구매·결제 계정 연결은 운영 절차에 포함하지 않습니다. 한도·인증·통신 오류가 나면 기존 공개 묶음을 보존하고 원인을 해결합니다.

## 명령별 옵션과 기본값

프로젝트 최상위에서 실행하며 실제 지원 옵션은 각 명령의 `--help`로 확인합니다.

| 명령 | 주요 옵션과 효과 |
| --- | --- |
| `python3 -m scripts.local_refresh` | `--base BASE` 또는 `--config PATH`가 필요합니다. `--status`는 조회, `--retry-translations`는 번역 대기 해제입니다. |
| `python3 -m scripts.configure_drive` | `--base`, `--checkout`, `--data-dir`, `--remote`, `--folder-id`가 필요합니다. `--source-data`, `--model-revision`은 선택 옵션입니다. |
| `python3 -m scripts.retention` | `--config PATH`로 정리 후보를 읽기 전용 JSON으로 출력합니다. `--apply`는 같은 큐 잠금에서 현재 원격·준비 참조를 확인하고 적용합니다. |
| `python3 -m scripts.update_menu` | `--data-dir DIR`로 메뉴/번역 폴더를 선택합니다. `--validate-only`는 저장된 쌍만 검사합니다. 이를 빼면 수집·번역 후 그 로컬 쌍을 갱신하며 Drive 게시를 대신하지 않습니다. |
| `python3 -m scripts.build_site` | `--drive-file-id ID`는 Drive 묶음을 내려받아 화면과 JSON을 빌드합니다. `--data-dir DIR`는 명시한 로컬 쌍을 포함하며 두 옵션은 상호 배타적입니다. `--with-calendar`는 [공휴일과 멘자 휴무](#공휴일과-멘자-휴무)를 포함합니다. |
| `python3 -m scripts.install_local_worker` | macOS LaunchAgent 설치기입니다. `--write-only`는 `Mensa Refresh` 래퍼와 plist를 쓰고 등록·중지는 생략합니다. |

빌더의 `--source` 기본은 `site`, `--output`은 `.tmp/pages`, `--compiled`는 `dist/frontend`, `--glossary`는 `data/notice-translations.json`이며 코드 루트 기준입니다. 출력은 새 폴더여야 합니다. Python 빌더는 TypeScript를 컴파일하지 않으므로 먼저 `npm run compile`을 실행하거나 [빌드 준비](deployment.md#코드-배포-준비) 후 `npm run build -- --with-calendar --drive-file-id FILE_ID --output NEW_DIR`를 사용합니다.

예제 검사는 `python3 -m scripts.update_menu --validate-only --data-dir tests/fixtures/menu-data`입니다. 이 명령은 최신 날짜 검사가 아닙니다. 수집기의 새 원본 게시 경로는 coverage의 마지막 날짜가 Berlin 기준 오늘보다 과거인지와 전체 공개 조건을 검사합니다. 기존 호출 호환을 위한 기본 `site/data` 경로는 남아 있지만 운영 JSON을 소스에서 추적하거나 Drive의 대체 입력으로 사용하지 않습니다.

## 데이터 보관 한도와 정리

| `[retention]` 키 | 기본값·동작 |
| --- | --- |
| `history_days` | 30. Berlin 기준 `today - 30 days` 이후의 메뉴와 원본의 미래 날짜를 공개합니다. |
| `cache_unused_days` | 180. 미사용 비참조 모델 번역·주의 표시를 정리합니다. |
| `cache_max_entries`, `cache_max_bytes` | 5,000항목·16 MiB. 식단/주의 표시와 사용 기록을 함께 제한하고 오래 사용하지 않은 항목부터 정리합니다. |
| `keep_releases` | 현재본 포함 최근 성공 10개. 현재 포인터·원격 현재본·준비 저널의 참조를 추가 보호합니다. |
| `log_days`, `log_max_bytes` | 14일·총 10 MiB. 알려진 로그만 처리하며 열린 stdout/stderr 파일의 inode를 유지합니다. |
| `backup_days` | 전환 검증 후 14일. 등록한 전환 백업 중 최근 1개를 보호하고 그 외에는 이 기간 뒤 정리합니다. |
| `max_bundle_bytes` | 공개 묶음 전체 8 MiB. 필요한 원본·번역을 잘라 크기를 맞추지 않습니다. |
| `max_storage_bytes` | 생성 자료 256 MiB. 모델·소스·Git을 제외하고 캐시·릴리스·로그·등록 백업을 포함합니다. |

현재 메뉴·진행 작업에 필요한 항목과 `editorial-draft`·`reviewed-draft`는 캐시 퇴출에서 보호합니다. 명시적인 사용 기록의 `pinned`도 보호하며 model 출처로 남은 수동 교정은 자동 식별하지 못합니다. 보호 항목만으로 한도를 넘으면 삭제 대신 중단합니다. 사용 기록은 `translation-state.json`에서 캐시와 함께 원자적으로 바뀌고 제거한 항목의 기록도 정리합니다.

다음 첫 명령으로 정리 후보와 보호 사유·전후 바이트를 확인한 뒤 두 번째 명령으로 적용합니다. 적용은 idle 큐와 같은 `worker.lock`을 요구하며 실제 원격·로컬 포인터와 준비 저널의 릴리스를 보호합니다.

```sh
python3 -m scripts.retention --config /path/to/worker.toml
python3 -m scripts.retention --config /path/to/worker.toml --apply
```

원격 업로드·읽기 확인 후 성공 기록을 남기고 오래된 등록 릴리스를 정리합니다. 로컬 포인터만으로 성공을 판단하지 않습니다. 로그는 유휴·실패 상태에도 잠금 안에서 한도를 적용합니다. 미등록 파일·알 수 없는 symlink·인증·큐·모델·다른 Drive 파일은 삭제하지 않습니다. 전환 백업은 명시적으로 소유권을 기록하고 검증 완료일을 남긴 경로만 자동 관리합니다.

재부팅·재마운트 후에는 같은 파일시스템의 장치 번호(`st_dev`)가 달라질 수 있습니다. 저장된 소유권 기록은 장치 번호를 제외한 inode·권한과 파일의 크기·수정 시각·링크 수·내용 해시를 비교합니다. 기존 기록도 같은 방식으로 읽으므로 운영자가 기록을 지우거나 다시 등록할 필요가 없습니다. 정리 계획을 만든 뒤 적용할 때는 현재 장치 번호까지 다시 비교하며, 파일·경로 교체나 내용 변경을 발견하면 중단합니다.

Drive 내부 이전 버전은 현재 파일 크기와 별도로 관리됩니다. 프로그램은 영구 고정을 사용하지 않으며 [Google의 blob 버전 정리 정책](https://developers.google.com/workspace/drive/api/guides/manage-revisions)을 따릅니다. 이 프로그램의 보관 한도는 Drive 전체 저장량을 제한하지 않으며 폴더 전체 purge/cleanup을 실행하지 않습니다.

## 최초 데이터 이관과 설정 준비

[`scripts/configure_drive.py`](../scripts/configure_drive.py)는 기존 메뉴·번역 또는 이미 있는 Drive 묶음을 검증하여 로컬 게시 준비 폴더와 BASE 설정을 준비하고 Drive에 게시합니다. 검증한 코드 폴더에서 같은 실행 계정으로 실행합니다. 큐가 대기 작업 없이 idle 상태여야 하며 명령이 기존 `worker.lock`을 확보합니다. 먼저 자동 실행과 수동 작업을 멈추고 [배포 순서](deployment.md#기존-git-게시에서-drive로-전환하기)에 따라 백업해 주세요.

```sh
python3 -m scripts.configure_drive \
  --base /path/to/private-state \
  --checkout /path/to/checkout \
  --data-dir /path/to/publication \
  --remote gdrive: \
  --folder-id FOLDER_ID \
  --source-data OLD_PAIR_DIR
```

`FOLDER_ID`는 목적지 폴더 ID로, `OLD_PAIR_DIR`는 `menu.json`·`translations.json`을 보존한 폴더로 바꿉니다. 구버전 체크아웃에 있던 `site/data`를 사용하려면 그 두 파일이 제거되는 코드 반영 전에 별도로 보존합니다. 이미 유효한 Drive `current.json`에서 인계받으면 `--source-data`를 생략합니다. 원격 파일이 없는 신규 목적지에는 명시한 검증 쌍이 필요합니다.

명령은 기존 큐·모델·로그를 비우지 않고 `BASE/worker.toml`을 준비하며 `config_path`, `file_id`, `release_id`, `data_dir`를 반환합니다. 기존 번역은 비공개 재사용 캐시로 이관하고 보관 기간의 메뉴·참조 번역만 공개합니다. 생성 설정은 managed Ollama `gemma4:31b`, BASE 아래 실행 파일·모델·로그 경로, `resources.platform = "macos"`, 가용 메모리 32 GiB·부하 계수 0.6을 사용합니다. Linux나 다른 모델을 사용하면 활성화 전에 [설치 절차](#새-환경에-설치할-때)에 맞게 조정합니다.

기본 revision은 설치된 Ollama manifest의 SHA256 digest를 읽습니다. 다른 위치의 모델은 `--model-revision`에 `/api/tags`의 정확한 digest를 지정합니다. 이 명령은 모델을 실행하거나 내려받지 않습니다. managed 실행은 실제 보고된 digest와 설정을 비교합니다. 기존 준비 데이터·설정과 충돌하거나 원격 묶음이 입력 또는 보관 정책 적용 결과와 다르면 중단합니다. 실패하면 입력과 실제 원격 결과를 보존하여 같은 대상에 재개합니다.

설정 준비 후 익명 공개 읽기를 확인하고 저장소 변수 `MENSA_DRIVE_FILE_ID`를 반환된 파일 ID로 한 번 설정합니다. 자동 Pages 요청용 `[deployment]`와 실행 계정의 `gh` 인증도 확인합니다. 검토한 운영 코드·Pages를 반영한 뒤 수집기를 재개하고 실제 배포 요청을 확인합니다. 설정 파일을 만들었다는 사실만으로 활성화 완료를 기록하지 않습니다. 상세 순서는 [배포 안내](deployment.md)에 있습니다.

전환 명령은 실행 계정이 소유한 `logs` 폴더를 0700, 기존 `model.log`를 0600으로 준비합니다. 로그 내용과 inode·다른 파일은 보존하고 symlink·FIFO·hardlink·다른 소유자의 경로는 원격 작업 전에 거절합니다. 기존 설정에 같은 명령을 재실행해도 이 권한 준비를 수행합니다.
