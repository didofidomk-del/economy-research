# 경제 리포트 개발 계획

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
