GAMETRACKER v0.83 — 이환 일정 및 이미지 연동 시험

index.html을 열면 확인된 일정과 배너가 표시됩니다. 이환을 선택하세요.
기존 파일의 기록은 설정에서 백업한 뒤 새 파일에 복원하는 것을 권장합니다.
file:// 실행은 내장 데이터만 사용하며 실시간 갱신되지 않습니다.

GitHub Pages 배포 (공개 저장소, main 브랜치 기준):
1. GitHub에서 새 public 저장소를 생성합니다.
2. ZIP을 풀고 index.html, data, scripts, .github 폴더를 그대로 저장소 루트에 올립니다. .github 폴더 누락 주의.
3. Settings > Pages > Build and deployment > Source를 GitHub Actions로 지정합니다.
4. Actions > NTE schedule and Pages > Run workflow를 실행합니다.
5. 실행 결과와 Pages 주소를 확인합니다. 실패 시 Actions 로그를 확인하세요.
6. 이후 6시간 간격으로 수집 시도 및 배포합니다. 예약 실행 지연 가능.

수집 범위: 공식 한국어 공지 내 명시적 KST 시작/종료 시간이 있는 이벤트 및 픽업 일부.
이미지는 동일 구역에서 이벤트 이름이 alt에 명시된 공식 도메인의 이미지가 단 하나일 때만 자동 등록합니다.
불확실한 이미지는 건너뛰며 기존 이미지/일정은 보존합니다. 이미지가 없으면 기존 텍스트로 표시합니다.
현재 확인한 9개 배너는 Neverless에 게시된 게임 공지 이미지 외부 URL을 수동 연결한 것입니다. 재배포 전 이미지 이용 조건 확인 필요.
방송, 리딤코드, 점검 후 시작하는 신규 일정 및 기타 게임 자동 수집은 아직 미완성입니다.
테스트: python scripts/collect_nte.py --test
실제 수집: python scripts/collect_nte.py (네트워크 필요). 현재 개발 환경 DNS 제한으로 실제 접근 검증 실패.
GitHub 배포 및 브라우저 동작은 미검증. 수집 실패 시 기존 JSON으로 배포합니다.

[v0.87] Dashboard news: Game Donga RSS titles and links, hourly GitHub Actions (not guaranteed exact), browser JSON check every 5 min. Local HTML shows initial historical articles only. No article images or full text copied. Live network untested. Initial articles with unknown dates are removed on first successful collection.

v0.88: 뉴스 카드 이미지 우선, 기사 OG 이미지 주소 자동 추출. 이미지 없는 기사는 제외. 원문 링크와 출처 표시. 외부 이미지 이용 조건 및 실제 로딩 확인 필요.

v0.89 OTAGA 시험판: 기존 RSS 수집 중단. OTAGA 상세 페이지에서 확인한 대표 이미지 6개를 초기 데이터로 연결. 상태는 확인 당시의 참고값이며 실시간이 아님. 외부 이미지 링크 사용; 공개 배포 및 자동 수집 전에 이용 조건 확인 필요. scripts/collect_otaga.py는 오프라인 파서 예제이며 자동 실행되지 않음. 기존 NTE 수집은 유지.


v0.92: 1.6 preview schedule snapshot (four characters); noon KST is provisional until official maintenance notice. Official collector handles explicit KST and same-day maintenance end, new/rerun headings. Preview discovery from video/SNS is not automated.

V0.94: Experimental Gachafeed RSS subscriber. Actual XML format unavailable during development; fixture only. No active NTE codes in initial snapshot. RSS scheduled every 15 min, NTE hourly. Verify permission for redistribution before enabling public deployment. Unknown status/format is skipped; failed collection retains data. Local HTML does not fetch live RSS.
