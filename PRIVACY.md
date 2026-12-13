# Economy Research Drive 개인정보 처리방침

적용일은 2026년 12월 13일입니다. 운영자 본인의 환율 자료 관리용으로 사용합니다.

## 수집 및 이용

Google OAuth를 통해 운영자 계정의 Drive에서 이 앱으로 생성하거나 지정한 파일에 접근합니다. 파일 이름, 식별자, 환율 데이터베이스, 요약 및 검증 정보를 읽고 새 버전을 작성합니다. 사용 목적은 백업, 복원 및 무결성 검사입니다. 별도 회원 정보는 수집하지 않습니다.

## 저장과 전송

인증 설정과 토큰은 운영자 PC와 GitHub Actions 암호화 시크릿에 보관합니다. GitHub Actions 실행 환경에서 인증 정보와 필요한 파일을 일시적으로 처리하고 Google Drive에 결과를 보관합니다. 환율 조회 시 Google 인증 정보는 자료 제공기관에 전송하지 않습니다. Google 사용자 데이터를 판매하거나 광고, 범용 AI 모델 훈련에 사용하지 않습니다.

## 보관과 삭제

Drive의 버전별 자료는 운영자가 삭제할 때까지 보관합니다. 연동을 종료하려면 [Google 계정 연결 관리](https://myaccount.google.com/connections)에서 권한을 취소하고 GitHub 시크릿 및 로컬 인증 정보를 삭제합니다. 기존 백업은 별도로 삭제해야 합니다.

권한 및 삭제 관련 문의는 OAuth 동의 화면의 사용자 지원 이메일을 이용하세요. 공개 이슈에 개인 정보나 인증 정보를 게시하지 마세요.

Google API에서 받은 정보의 이용 및 전송에는 제한적 사용 요건을 포함한 [Google API 서비스 사용자 데이터 정책](https://developers.google.com/terms/api-services-user-data-policy)이 적용됩니다.
