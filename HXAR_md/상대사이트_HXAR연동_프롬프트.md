# 상대 사이트 만들 때 넣을 프롬프트 (HXAR 연동, 방식 A)

작성 날짜는 2026-11-19입니다. 아래 코드 블록을 그 컴퓨터의 Claude Code에 그대로 붙여 넣고, `<…>` 부분만 바꾸세요.

**방식 A:** HXAR의 `연결` 버튼으로 들어오면 일회용 티켓을 확인합니다. 그다음 **그 사이트 자체 로그인을 한 번 더** 거쳐야 들어갈 수 있습니다.

11-19 보안 점검에서 아래 두 가지를 추가했습니다.
- **2번:** HXAR 계정과 사이트 계정이 같은 사람인지 확인합니다(`hxar_ids`).
- **3번:** Funnel 뒤에서 실제 접속 IP를 구하는 규칙을 넣었습니다(`X-Forwarded-For` 맨 끝 값).

```text
이 컴퓨터에 <사이트 이름> 웹사이트를 만들어 줘. 용도: <무엇을 보여 주는 사이트인지>.
다른 PC의 HXAR 웹과 연결되도록 처음부터 설계한다.

[변수]
SITE_ID = "<site1>"              # HXAR links.json의 id와 같아야 함 (영문·숫자·-·_, 32자 이내)
PORT = <포트>
PUBLIC_URL = "https://<이 기기 이름>.<tailnet>.ts.net"
HXAR_URL = "https://desktop-ammbhoe.tail6f2a2f.ts.net"
LINK_KEY_FILE = "hxar_link.key"  # HXAR의 _진단\link_<SITE_ID>.key 내용을 사람이 그대로 옮김
TICKET_SKEW = 30                 # 시계 오차 허용(초)
REQUIRE_HXAR = true              # true면 HXAR 티켓 없이 온 사람은 로그인 화면도 못 봄
MATCH_HXAR_ID = true             # true면 사이트 계정마다 허용한 HXAR 아이디와 티켓 uid가 같아야 함

1. 공개
- 서버는 127.0.0.1:PORT에서만 연다. 0.0.0.0은 금지.
- 밖으로는 tailscale funnel --bg --https=443 PORT 로만 연다.
- README에 공개를 켜는 명령과 끄는 명령을 적는다.

2. 들어오는 순서 (방식 A: HXAR 티켓 + 이 사이트 자체 로그인 둘 다 필요)
(1) GET /sso?t=<티켓> 에서 티켓을 검증한다.
- 형식: base64url(JSON 바이트) + "." + base64url(HMAC-SHA256(키 파일 내용 UTF-8, JSON 바이트))
- base64url은 패딩 '='가 없다.
- JSON 필드: v=1, iss="hxar", aud, uid, perm("full"/"ro"), iat, exp(발급+60초), nonce
- 검증 순서 (서명을 먼저 확인하고, 그 뒤에 JSON을 해석한다):
  · 서명을 hmac.compare_digest로 비교
  · v==1, iss=="hxar"
  · aud==SITE_ID
  · iat-TICKET_SKEW ≤ 지금 ≤ exp+TICKET_SKEW
  · nonce는 한 번만 받는다. 만료 시각까지 기억하고, 재시작해도 남도록 파일(nonce.json)에도 적는다.
- 실패하면 이유를 로그에만 남기고, 화면에는 "연결이 만료되었습니다. HXAR에서 다시 눌러 주세요"만 보여 준다.
(2) 티켓이 통과하면 5분짜리 "HXAR 확인" 쿠키를 준다.
- 쿠키에는 uid, perm, 만료 시각을 서명해서 넣는다.
- 쿠키 속성: HttpOnly, Secure, SameSite=Lax
- 그다음 티켓을 뺀 /login 으로 303 이동한다.
(3) /login 은 이 사이트 자체 아이디·비밀번호 로그인이다.
- REQUIRE_HXAR가 true인데 HXAR 확인 쿠키가 없으면, 로그인 칸 대신 다음 두 가지만 보여 준다:
  · "HXAR에서 '연결' 버튼으로 들어오세요" 안내
  · HXAR_URL 버튼
- HXAR 확인 쿠키가 있으면 로그인 칸 위에 "HXAR 계정: <uid>"를 보여 준다. 남의 HXAR 링크로 들어왔는지 사용자가 알아챌 수 있게 하기 위해서다.
- 비밀번호는 PBKDF2-SHA256(20만 회 이상)과 salt로 저장한다.
- 계정은 관리 스크립트(manage_users.py)로 추가, 변경, 삭제한다.
- 각 계정에는 hxar_ids 목록을 둔다. 이 계정으로 들어와도 되는 HXAR 아이디들이다.
(4) 아이디·비밀번호가 맞으면 아래를 확인한다.
- MATCH_HXAR_ID가 true면, HXAR 확인 쿠키의 uid가 그 계정의 hxar_ids 안에 있어야 한다.
  · 없으면 거부하고 "HXAR 계정과 이 사이트 계정이 맞지 않습니다"를 보여 준다.
  · 이때 비밀번호 실패 횟수에도 1을 더한다.
- 통과하면 이 사이트 세션을 만들고 HXAR 확인 쿠키는 지운다.
  · 세션은 서버 메모리에 두고, 45분 뒤 만료된다.
  · 세션 쿠키: HttpOnly, Secure, SameSite=Lax
- 권한은 HXAR perm과 이 사이트 계정 권한 중 더 약한 쪽을 쓴다 (ro가 하나라도 있으면 보기 전용).

3. 접속 IP와 잠금 (Funnel 뒤에서 매우 중요)
- Funnel로 들어온 요청은 연결 주소가 전부 127.0.0.1로 보인다.
  연결 주소로 잠금을 걸면 한 사람이 틀려도 모두가 잠긴다.
- 실제 접속 IP를 구하는 규칙:
  · 연결 주소가 127.0.0.1(loopback)이면 X-Forwarded-For의 "맨 끝" 값을 쓴다. 이 값은 Tailscale이 붙인 것이다.
  · 맨 앞 값은 접속자가 마음대로 넣을 수 있으니 절대 쓰지 않는다.
  · X-Forwarded-For가 없으면 연결 주소를 쓴다.
  · 연결 주소가 loopback이 아니면 X-Forwarded-For를 무시한다.
- 위에서 구한 IP 기준으로, 5번 틀리면 그 IP를 10분 잠근다.
- 전체 실패가 20번이면 모두를 10분 잠근다. 여러 IP로 나눠서 시도하는 것을 막기 위해서다.
- 같은 규칙을 /sso 실패에도 적용한다.

4. 보안
- 티켓, 쿠키 값, 비밀번호를 로그에 남기지 않는다.
- 모든 응답에 붙일 헤더:
  · Referrer-Policy: no-referrer
  · X-Frame-Options: DENY
  · Cache-Control: no-store
  · X-Content-Type-Options: nosniff
- ?next= 같은 이동 주소는 '/'로 시작하고 '//'로 시작하지 않는 내부 경로만 허용한다.
- hxar_link.key, 계정 파일, nonce.json은 .gitignore에 넣는다. OneDrive 같은 동기화 폴더에 두지 않는다.

5. 화면
- 위쪽 막대에 "HXAR 연결" 버튼을 둔다.
  · 새 탭으로 연다: target=_blank, rel="noopener noreferrer"
  · 주소는 HXAR_URL이다. HXAR에서는 HXAR 로그인 화면이 뜬다.
- 로그아웃은 이 사이트 세션만 끊는다.

6. 넘겨줄 것
- README.md에 적을 것: 공개 켜기·끄기 명령, 키 파일 위치, 티켓 규격 표, 계정 관리 방법(hxar_ids 포함), IP 규칙
- test_sso.py로 확인할 것:
  · 정상 티켓 → 로그인 화면이 열림
  · 재사용 티켓 → 거부 (서버를 재시작한 뒤에도 거부)
  · 서명이 틀린 티켓, aud가 다른 티켓, 만료된 티켓 → 거부
  · 티켓 없이 /login → 안내만 보임
  · 티켓 + 틀린 비밀번호 → 거부
  · 티켓 + 맞는 비밀번호 + hxar_ids 불일치 → 거부
  · 티켓 + 맞는 비밀번호 + hxar_ids 일치 → 들어감
  · X-Forwarded-For 맨 앞을 바꿔 보내도 잠금을 피하지 못함
  · 127.0.0.1로 들어온 서로 다른 맨 끝 IP는 따로 셈
```

## 사이트를 만든 뒤 HXAR 쪽에서 할 일
1. HXAR `_진단\links.json`에 다음을 넣습니다.
   ```json
   [{"id": "<site1>", "name": "<표시 이름>", "url": "<그 사이트 주소>"}]
   ```
2. HXAR 웹을 다시 켭니다.
3. 버튼을 한 번 눌러 `_진단\link_<site1>.key`가 생기게 합니다.
4. 그 키 파일 내용을 상대 PC의 `hxar_link.key`로 옮깁니다.
5. 양쪽에서 확인합니다.
   - HXAR → 버튼 → 그 사이트 로그인 → 들어감
   - 그 사이트 → `HXAR 연결` → HXAR 로그인 화면

**HXAR 게스트:** 코드로 들어온 공개 링크 손님에게는 버튼이 보이지 않고 티켓도 발급되지 않습니다(11-19).
