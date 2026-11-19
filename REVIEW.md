# HXAR 서버 코드 검토 안내 (검토하는 Claude용)

이 저장소는 HXAR 프로그램의 **코드만** 담은 사본이다. 실제 실행 폴더는 연구실 PC(Windows 10)에 있고,
계정 · 접속 기록 · 관리 키 · 실험 데이터(`_진단/`, `_백업/`, `hx_data.js` 등)는 일부러 뺐다. 여기서 실행은 되지 않는다.

## 무엇인가
열교환기 실험 데이터를 정리해 웹 화면으로 보여 주는 프로그램(HXAR)과, 그 화면을 원격으로 열어 주는 웹 서버 · 관리 도구.
Python 3.12 표준 라이브러리 위주(http.server), 창은 pywebview(WebView2).

## 파일 역할
| 파일 | 역할 |
|---|---|
| `HXAR_web.py` | 웹 서버. 127.0.0.1:8790 + Tailscale 주소에만 연다. 로그인 · 세션 쿠키 · 보안 헤더 · 로그인 실패 잠금 · 손님 요청 · 관리 API(`/admin/*`) |
| `hxar_auth.py` | 계정(PBKDF2-SHA256 200k) · 2차 비밀번호 · 세션(메모리, 45분, 살아 있음 신호) |
| `hxar_admin.py` | 관리자 모바일 페이지 `/m` (본인 Tailscale 기기 + 관리자 비밀번호만, 그 밖은 404) |
| `hxar_passkey.py` | 관리자 Face ID 로그인 (WebAuthn 패스키, ES256, 공개키만 저장) |
| `hxar_notify.py` | 텔레그램 알림 (토큰은 저장소 밖 `~/.claude/channels/telegram/.env`) |
| `hxar_watchdog.pyw` | 5분마다: 웹 서버 살리기 · 매일 백업(OneDrive) · 30일 정리 |
| `HXAR 서버.pyw` | 서버 관리 창(pywebview). 관리 API를 127.0.0.1 + 관리 키로 부른다 |
| `HXAR.pyw`, `hxar_mini.pyw`, `ui.html` | 본 HXAR 앱 · 미니 창 · 화면 |
| `ar_manager.py`, `air_calc.py`, `ref_calc.py`, `export_data.py`, `hx_report.*` | 데이터 정리 · 계산 · 보고서 |

## 접속 구조
- 공개 링크: 인터넷 → Tailscale Funnel(HTTPS) → 이 PC tailscaled → `127.0.0.1:8790`. Funnel 요청에는 `X-Forwarded-For`, `Tailscale-Funnel-Request` 헤더가 붙는다.
- 테일넷 직접: `100.x.y.z:8790`. 본인 계정 기기는 전체 기능, 공유 계정은 보기 전용.
- 관리 API: loopback + `X-Forwarded-For` 없음 + 관리 키(hmac 비교)일 때만. 아니면 404.

## 검토해 줬으면 하는 것
1. 보안: 인증 우회, 세션 위조, Funnel/XFF 헤더 신뢰 문제, 경로 우회, XSS, CSRF, 관리 API 노출
2. 버그: 스레드 경쟁(세션 dict 등), 예외 처리, 파일 쓰기 중 손상
3. 결과는 **파일:줄 + 문제 + 재현 조건 + 고칠 방향**으로. 확실한 것과 추측을 나눠서.

## 바꾸지 말 것 (사용자가 정한 동작)
- 로그인 방식(아이디 · 비밀번호 + 계정별 선택 2차 비밀번호)은 그대로 둔다. 2단계 인증 추가 제안은 하지 않아도 된다.
- 세션 45분 만료, 창을 닫으면 로그아웃, 서버 재시작 시 전체 로그아웃.
- Funnel 공개 링크는 유지한다.
- 이 저장소에서 직접 고치기보다 **검토 보고서**를 먼저 낸다.
