# 경제 리포트 개발 계획

## 정기 수집 운영

GitHub Actions의 Economy production은 매일 한국 시간 오전 7시 15분(전날 UTC 22시 15분)에 실행하도록 설정했다. 실제 시작 시각은 대기열에 따라 늦어질 수 있다. 수집, 검증, Drive 저장과 집필 자료 갱신까지 처리한다. 수동 실행도 가능하다. PDF 생성과 예약 발행은 포함하지 않는다.

한국은행 ECOS에서 수출입 금액지수·물가지수와 경상수지를 읽어 packet-v3.txt의 external에 단위와 기간을 함께 기록한다. 금액지수는 달러 금액이 아니며 경상수지를 통관 무역수지로 해석하지 않는다. 산업통상부 신규 수집, PC 원문 갱신, 월별 발표 검증과 품목별 차트는 종료했다. 이전 DB의 관측 이력과 검증된 파일은 유지한다.

예약 도입 후 [동일 워크플로 수동 실행](https://github.com/didofidomk-del/economy-research/actions/runs/49111265739)에서 테스트 30건, 신규 자료실의 제외 기관 검사, 집필 자료 해시 대조와 PC 복원을 통과했다. 첫 예약 시각의 실제 기동 여부는 별도 확인 대상이다.

## 최신 집필 자료 검증

[운영 수집 검증](https://github.com/didofidomk-del/economy-research/actions/runs/49083266926)에서 테스트 29건과 Drive 재다운로드 및 PC 백업을 확인했다. 운영 수집 직전에 editorial/economy-status.txt를 pending으로 전환한다. 자료 기준일이 한국 기준 당일이고 환율·금리 차의 마지막 관측이 7일 이내인지 확인한다.

검증 후 economy-latest.txt를 갱신하고 다시 읽어 일치하면 상태 파일에 ready, 버전, 기준일, SHA-256을 기록한다. 집필 전 두 파일의 날짜와 버전 및 해시를 확인하고 저장 직전 상태를 다시 확인한다. 확인 실패 시 이전 원고로 대체하지 않는다. 수집 시작 전 인프라 오류로 상태 변경 자체가 실패하면 당일의 직전 자료가 남을 수 있다.

주간 1회 예약에서 최신본과 해시를 확인했으나 무역 단위와 원문 누락으로 발행을 보류했다. packet-v2.txt에 월별 단위·출처·발표일을 추가하고 누락 차단 테스트를 포함해 30건을 통과했다. [원격 교정본 검증](https://github.com/didofidomk-del/economy-research/actions/runs/49083832634)에서 별도로 작성한 주간 원고를 PDF로 변환하고 최신 자료를 교체했다. 이후 독립 대화에서 주간 PDF 작성과 저장을 한 차례 검증했다. 해당 원고는 이전 자료 구조를 이용했다.

## 1. 로컬 환율 수집과 검증 · 시제품 완료

Python 3.14 표준 라이브러리만 사용한다. 저장소 루트에서 실행한다.

| 명령 | 검증 범위 |
| --- | --- |
| `python -m unittest -v` | 합성 응답으로 재실행, 휴일, 수정, 지연, 인증 정보 제외, 오류 복구, 동시 쓰기 검사 |
| `python fx.py --sample` | 공식 FRED CSV와 ECOS 공개 샘플 키로 최근 10일의 ECOS 자료를 받아 sample 폴더에서 검증 |
| `python fx.py` | ECOS_API_KEY 환경 변수 필요. ECOS 최근 366일과 FRED 전체를 data 폴더에 반영. 정식 키는 Actions에서 검증 |

- [FRED DEXKOUS](https://fred.stlouisfed.org/series/DEXKOUS)는 뉴욕 현지 정오 전신환 매입률이다.
- [한국은행 ECOS 공개 응답](https://ecos.bok.or.kr/api/StatisticSearch/sample/json/kr/1/2/731Y001/D/20240102/20240103/0000001)의 731Y001 일별 항목 0000001은 원/미국달러 매매기준율이다. 두 계열 모두 미화 1달러당 원으로 기록한다. ECOS의 정확한 산정 시간대와 고시 시각은 운영 전 공식 설명으로 추가 확인한다.
- fx.sqlite3의 rates는 계열·관측일·수정 차수별로 값을 보존한다. collected_at은 해당 버전을 최초 수집한 시각이다. summary.json은 최신 응답의 유효 관측 두 건으로 증감률을 계산한다. 한국 날짜 기준 7일 초과를 임시 지연 기준으로 사용한다.
- 운영 전 ECOS 장기 정정분 재조회와 출처별 휴일·공표 주기를 반영한다. DB 커밋 후 JSON 교체 실패에 대비해 두 파일을 묶은 버전 검증을 추가한다.

## 2. 원격 수동 검증 · Ubuntu 수동 실행 통과

1. 공개 파일과 이력을 점검한 뒤 [첫 Ubuntu 실행](https://github.com/didofidomk-del/economy-research/actions/runs/49042404976)에서 커밋 7d607ba의 자동 테스트 5건과 두 출처의 샘플 수집이 통과했다. 기본 실행은 결과를 폐기한다. main에서 persist를 선택하면 검증된 샘플을 복원하고 갱신본을 별도 버전에 저장한다.
2. Drive 하위 폴더 8개 생성과 커넥터를 통한 시험 텍스트의 SHA-256 대조를 완료했다. 경제 전용 OAuth 테스트 앱과 drive.file 권한으로 샘플 DB와 요약 파일의 rclone 왕복 및 SHA-256 검사를 완료했다. rclone으로 Economy Research 아래 DB, Raw, News, Research, Reports, Charts, Archive, Logs를 분리한다. 대용량 원자료에 한해 Parquet을 검토한다.
3. [Ubuntu 저장 검증](https://github.com/didofidomk-del/economy-research/actions/runs/49046003342)에서 테스트 7건, 이전 샘플 복원, 갱신, 재다운로드, SHA-256 대조를 통과했다. 새 버전을 로컬에서도 복원했다. 불완전한 업로드는 모의 테스트로 검증했다. 집필 환경의 자동 요약 읽기와 운영 장애 복구 검증이 남았다.
4. 프로덕션 전환 후 새 데스크톱 클라이언트로 재인증했다. [운영 인증 검증](https://github.com/didofidomk-del/economy-research/actions/runs/49048178304)에서 만료된 액세스 토큰으로 시작해 갱신과 샘플 복원·저장을 확인했다. 이전 클라이언트 삭제 후에도 갱신을 재확인했다.

### 정식 키 운영 경로

`FX production`은 main에서 수동으로 실행한다. 저장소 Actions 시크릿 ECOS_API_KEY에 정식 키를 등록한다. 첫 실행에서만 initialize를 선택하고 이후에는 기존 검증본을 복원한다. 시험용 sample과 운영용 production은 별도 폴더를 쓴다. 키 누락과 샘플 키는 Drive 호출 전에 차단한다. [정식 키 최초 실행](https://github.com/didofidomk-del/economy-research/actions/runs/49049796024)과 [초기화 없는 재실행](https://github.com/didofidomk-del/economy-research/actions/runs/49049907165)이 통과했다. 두 버전을 각각 복원해 무결성과 SHA-256을 검사했고 전체 관측 이력과 요약이 동일했다.

### 일별 지표 확대

[운영 실행](https://github.com/didofidomk-del/economy-research/actions/runs/49050405495)에서 기존 환율 두 계열과 아래 네 계열을 함께 검증했다. 기존 rates 테이블은 유지하고 indicators 테이블에 새 계열과 수정 이력을 저장한다. 금리 변화는 bp, 지수 변화는 %로 표시한다.

- [한국은행 기준금리](https://ecos.bok.or.kr/api/StatisticSearch/sample/json/kr/1/2/722Y001/D/20240102/20240103/0101000)는 722Y001의 0101000 항목이며 단위는 연%다.
- 미국 국채 [2년](https://fred.stlouisfed.org/series/DGS2)과 [10년](https://fred.stlouisfed.org/series/DGS10) 금리는 고정만기 수익률이다.
- [명목 광의 달러지수](https://fred.stlouisfed.org/series/DTWEXBGS)는 2006년 1월을 100으로 한다.

### 월간·분기 지표와 집필용 자료

[13개 계열 운영 검증](https://github.com/didofidomk-del/economy-research/actions/runs/49067738003)과 PC 복원 후 세 파일의 SHA-256 대조를 완료했다. 월간 자료는 관측월, 분기 자료는 관측분기를 사용한다. 기간 시작일은 SQLite 정렬용이며 발표일로 쓰지 않는다. 한국은행 ECOS는 운영 기준 최근 120개 기간을 조회하며 FRED는 전체 CSV를 사용한다.

| 항목 | 한국 ECOS | 미국 FRED | 비교 기준 |
|---|---|---|---|
| 소비자물가 | 901Y009/0 | [CPIAUCNS](https://fred.stlouisfed.org/series/CPIAUCNS) | 원계열 전년 동월 대비 % |
| 실업률 | 901Y027/I61BC/I28B | [UNRATE](https://fred.stlouisfed.org/series/UNRATE) | 계절조정 전월 대비 %p |
| 실질 GDP | 200Y104/1400 | [GDPC1](https://fred.stlouisfed.org/series/GDPC1) | 계절조정 전 분기 대비 %, 연율 환산 없음 |
| 비농업 고용 | 해당 없음 | [PAYEMS](https://fred.stlouisfed.org/series/PAYEMS) | 계절조정 전월 대비 천 명 |

비교 기간이 없으면 변화량을 비운다. 기간 종료 후 월간 45일, 분기 100일 초과를 임시 지연 기준으로 삼는다. 집필 시 summary.json의 macro와 brief.txt를 함께 사용한다. 지표별 출처, 기준 기간, 조정 방식과 지연 표시를 확인한다. 신규 버전은 DB와 두 요약 파일의 해시를 verified.json에 보관한다. 기존 2개 파일 버전도 복원할 수 있다.

## 3. 무인 운영과 백업 · PC 백업 검증 완료

백업 명령은 `python backup.py DESTINATION`이다. 경제 전용 rclone 설정을 사용한다. DB 하위에는 운영 버전별 DB, 요약, 해시를 보관한다. Code 하위에는 로컬 Git HEAD의 추적 파일만 ZIP으로 저장한다. 백업 결과는 backup.log에 UTC로 기록한다. 로그인 1분 후와 매시간 실행하며 중복 실행을 방지한다. Windows 작업을 직접 실행해 새 버전만 추가되는 것을 확인했다. 실제 재로그인과 향후 보고서·차트 백업은 미검증이다.

PC를 종료하고 Actions에서 수집과 Drive 갱신, ChatGPT 예약에서 읽기와 시험 원고 저장을 검증한다. 실패하면 발행하지 않는다. 독립 백업 작업으로 로그인 시와 가동 중 누락된 자료와 코드를 단방향 복사한다. 임시 파일 검증 후 교체하며 원격 삭제를 전파하지 않는다.

## 4. 발행 시험 · 대기

일간과 주간 발행을 각각 시험하고 품질과 운영 비용을 검토한 뒤 주기를 결정한다.

### 차트북과 주간 시범호

[운영 수집과 복원 검증](https://github.com/didofidomk-del/economy-research/actions/runs/49069316078)에서 charts.html을 DB·JSON·집필 자료와 함께 저장했다. 월별·분기별 비교 기간이 없으면 차트의 선을 끊고 표에는 결측을 표시한다. 메타데이터 charts_version이 1인 버전은 차트북까지 검증한다. 이전 2개·3개 파일 버전도 호환된다.

주간 시범호 PDF와 차트북 사본은 별도로 Drive에 저장하고 다운로드를 확인했다. 자동화 범위는 수집 실행 시 차트북 생성과 버전별 저장 및 PC 백업까지다. PC 종료 상태에서 예약 집필과 PDF 저장, 일간 및 주간 발행 주기 결정은 남아 있다.

### 중국·대만 월별 물가

[중국 국가통계국](https://www.stats.gov.cn/english/PressRelease/)의 소비자물가와 공업제품 생산자물가, [대만 행정원 주계총처](https://eng.stat.gov.tw/News.aspx?n=2317)의 소비자물가와 생산자물가를 영문 발표문에서 직접 읽는다. 두 기관은 별도 인증키가 필요 없다. HTTPS 검증을 유지하며 시스템 curl과 Python 표준 라이브러리를 사용한다.

- 공식 전년 동월 대비 변화율(%)을 저장한다. 직전 달 상승률과의 차이(%p)는 해당 월이 존재할 때만 표시한다. 두 기관의 생산자물가 조사 범위가 다르므로 별도 그래프를 사용한다.
- 각 계열의 최근 발표 3건을 다시 확인하고 이전 관측 및 수정 이력을 누적한다. 더 오래된 정정은 자동 소급하지 않는다. 원문 주소와 수집 시각을 저장한다.
- 공식 목록의 링크 도메인, 관측월과 비교연도, 증감 방향을 확인한다. 발표 양식 변경 등으로 값을 확정하지 못하면 해당 실행의 저장을 중단한다.
- 차트북 버전 2는 기존 그래프 6개에 중국과 대만 각 1개를 추가한다. 이전 차트북은 버전 1 규칙으로 검증한다.
- [운영 검증](https://github.com/didofidomk-del/economy-research/actions/runs/49075321394)에서 테스트 20건, Drive 왕복, PC 복원과 로컬 시험 수집 결과 대조를 통과했다.

### 리포트 수집 범위 확장

수집처는 데이터를 직접 제공하는 기관 또는 매체 단위로 센다. 같은 기관의 시세와 발표문은 한 곳으로 집계한다. 목표는 15~20곳과 150~300개 관측 계열이다.

| 자료 | 직접 연결 | 수집 기준 |
|---|---|---|
| 거시경제 | 한국은행 ECOS, FRED, 중국 NBS, 대만 DGBAS, 세계은행 | 기존 계열과 ECOS 주요 지표, 세계은행 10개국 9개 지표의 직전 5개 연도 |
| 시장 | ECB, 미국 재무부, 대만 TWSE 및 ECOS·FRED | 유로 기준 환율, 미 국채 만기별 수익률, 주가와 금리 |
| 정책·통계 발표 | Fed, BOJ, ECB, BoE, RBA, BEA, Census | 기관별 피드 앞 30건 이내 |
| 연구·분석 | BIS, EIA | 연구보고서 및 에너지 해설 |
| 경제 뉴스 | BBC, DW | 제목·발표일·원문 링크 |
| 기업 | [TWSE](https://openapi.twse.com.tw/) | 대만 상장사 월매출 원자료와 전년비. 전년 매출이 0 이하면 증감률 생략 |

국가별로 구분되는 계열, 통화쌍과 만기별 시계열을 각각 센다. 동일 계열의 과거값·수정본·전년비 부가 열, 기업 및 문서 수는 더하지 않는다. 서로 다른 기준기간을 같은 시점으로 간주하지 않는다.

운영 워크플로가 기본 수집 후 확장 자료를 같은 임시 DB에 기록한다. economic, documents, companies에 변경 이력을 누적한다. 문서 본문은 저장하지 않고 제목과 링크는 외부 자료로만 취급한다. coverage.json의 series는 economic 열 순서, documents는 문서 열 순서, firms는 firm_columns 순서다.

기업·정책·연구·뉴스 중 한 분야가 비거나 최소 규모에 미달하면 새 버전 게시를 중단한다. 일부 경로만 실패하면 missing에 표시한다. 이전 버전에서 빠진 값을 가져와 채우지 않는다. 추가 파일의 해시를 DB에도 기록하고 구버전 복원을 유지한다.


[운영 검증](https://github.com/didofidomk-del/economy-research/actions/runs/49076836410)에서 합성 테스트 24건, 국내 원문 저장본을 이용한 재검증, Drive 왕복과 PC 복원 및 최소 수집 규모 검사를 통과했다.

다음 검증 항목은 월 전환 시 발표 서식 변경, 연초 미국 국채 거래일 공백, 장기 누적 시 DB 크기다. 일간·주간 자동 집필과 예약 발행은 별도 단계다.

### 일간·주간 시범호

검증본에서 환율과 장단기 금리 차, 월별 수출 구성을 계산하고 해당 버전에 연결한 원고로 PDF를 생성했다. 일간·주간 각 1회 렌더링 확인과 Drive 사본의 SHA-256 대조를 통과했다. 현재 PDF 생성은 로컬에서 수행하며 원고와 렌더러는 비공개로 관리한다. 실행별 사용량 비교 및 PC 종료 상태에서 집필·저장 검증은 남아 있다.

### 원격 집필 자료와 PDF 교정본

운영 수집 워크플로는 새 검증본을 게시한 뒤 같은 동시 실행 그룹 안에서 다시 읽는다. 수집 누락이 없을 때만 버전별 editorial 폴더에 packet.txt를 만들고 재다운로드하여 비교한다. 계산에는 관측일별 마지막 수정본을 사용한다. 집필 자료 생성 실패 시 검증된 DB는 유지한다.

별도 Private editorial proof 워크플로의 기본 실행은 자료 생성만 한다. proof 옵션을 켜면 같은 버전 폴더의 비공개 manuscript.json을 읽고 해당 버전의 원고만 처리한다. 원고는 데이터로만 읽는다. 일간과 주간 PDF를 생성하고 페이지 제목을 추출 대조한 뒤 원고 해시별 폴더에 저장한다. 모든 파일의 바이트가 일치해야 verified.json을 남긴다. 교정본을 최종 발행 폴더로 자동 이동하지 않는다.

[Ubuntu 검증](https://github.com/didofidomk-del/economy-research/actions/runs/49081698696)에서 기존 원고로 두 PDF를 생성했다. 원격 왕복과 별도 다운로드 해시 검사 및 세 페이지 한글 배치 확인을 마쳤다. 정기 발행과 새 원고의 자동 전달은 별도 검증 대상이다.

[운영 수집 연동](https://github.com/didofidomk-del/economy-research/actions/runs/49081946229)에서 수집부터 집필 자료 자동 생성까지 통과했다. PC 복원은 첫 오류 후 재시도하여 성공했고 자료 버전을 대조했다. 별도 클라우드 1회 시험에서 지정한 검증본으로 새 일간 원고를 작성하고 PDF를 Drive에 저장한 뒤 본문을 읽어 확인했다. 예약은 종료됐다. 장기 반복 운영과 실제 전원 종료 조건 검증이 남았다.
