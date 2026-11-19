# HXAR 연결 사이트 (11-18)

HXAR 위쪽 막대의 `<이름> 연결` 버튼을 누르면 그 사이트가 새 탭으로 열립니다.
그 사이트는 HXAR에서 보낸 **일회용 티켓**을 확인한 뒤, **자기 로그인을 한 번 더** 받습니다(방식 A).
HXAR 쪽에는 `/sso`가 없습니다. 그 사이트에서 HXAR로 올 때는 HXAR 로그인 화면이 그대로 뜹니다.

## 사이트 추가하기
1. `_진단\links.json`을 만들거나 고칩니다.
   ```json
   [{"id": "site1", "name": "표시 이름", "url": "https://<기기 이름>.<tailnet>.ts.net"}]
   ```
   - `id`는 영문, 숫자, `-`, `_`로 32자까지 씁니다. 티켓의 `aud` 값과 같아야 합니다.
   - `url`은 `https://` 또는 `http://`로 시작해야 하고, 끝에 `/`를 붙이지 않습니다.
2. HXAR 웹을 다시 켭니다(`python HXAR_web.py --stop` 후 다시 실행). 첫 버튼 클릭 때 `_진단\link_<id>.key`가 생깁니다.
3. 그 키 파일 **내용을 그대로** 상대 PC로 옮깁니다. git, 메신저, 메일로 보내지 마세요.
4. 상대 사이트가 꺼져 있으면 버튼이 흐리게 보입니다. 1분마다 확인합니다.

## 티켓 규격
`GET <url>/sso?t=<티켓>`으로 303 이동합니다. 티켓은 다음 형식입니다.

```
base64url(JSON 바이트) + "." + base64url(HMAC-SHA256(키 파일 내용(UTF-8), JSON 바이트))
```

base64url은 패딩 `=`를 뺀 형식입니다.

| 필드 | 값 |
|---|---|
| `v` | `1` |
| `iss` | `"hxar"` |
| `aud` | links.json의 `id` |
| `uid` | HXAR 로그인 아이디 (게스트면 게스트 이름) |
| `perm` | `"full"` 또는 `"ro"` (HXAR에서 보기 전용이면 `ro`) |
| `iat` / `exp` | 발급 시각 / 발급 + 60초 (유닉스 초) |
| `nonce` | 랜덤 16바이트 (base64url) |

### 받는 쪽 검증 순서
1. 서명을 `hmac.compare_digest`로 비교합니다.
2. `v == 1`이고 `iss == "hxar"`인지 확인합니다.
3. `aud`가 자기 id와 같은지 확인합니다.
4. `iat - 30 ≤ 지금 ≤ exp + 30`인지 확인합니다.
5. 같은 `nonce`는 한 번만 받습니다(만료 시각까지 메모리에 보관).

받는 쪽 기준 구현(`verify` 함수)과 시험 10가지는 `_진단\link_test.py`에 있습니다(HXAR 폴더에서 `python _진단\link_test.py .`로 실행, 포트 18790·18791). 상대 사이트 프롬프트에도 같은 규칙이 들어 있습니다.

## 바뀐 곳 (HXAR_web.py)
- `links()`, `link_key()`, `make_ticket()`, `link_watch()`
- 경로 `/api/links`, `/go/<id>`: 로그인한 사람만 쓸 수 있고, 아니면 401입니다.
- SHIM에 연결 버튼을 넣었습니다(새 탭, `noopener noreferrer`).
- 같은 날 전송 최적화도 했습니다: gzip, `hx3d_*.js`와 `hx_report.js`의 ETag.
- 백업: `_백업\HXAR_web_backup_261118_1750.py`(최적화 전), `_백업\HXAR_web_backup_*_sso전.py`(연결 전)
