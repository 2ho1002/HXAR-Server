"""HXAR 관리자 페이지 (폰 홈 화면용): http://desktop-ammbhoe:8790/m

들어올 수 있는 조건 (셋 다):
1. Tailscale로 직접 들어온 접속 (공개 링크 · Funnel · 이 PC의 127.0.0.1로는 페이지 자체가 없음 = 404)
2. 그 기기의 Tailscale 계정이 이 PC 주인 계정 (tailscale whois) — 공유받은 계정 · 다른 사용자는 404
3. 관리자 2차 비밀번호 (사용자 요청 11-10: 아이디 · 비밀번호 없이 2차 비밀번호만. web_auth.json의 'admin', PBKDF2 해시만)
세션: 서버 메모리, 로그인 뒤 45분 만료, 10초마다 살아 있음 · 30초 끊기면 로그아웃(창을 닫으면 로그아웃).
실패는 일반 로그인과 같은 잠금(같은 곳 5번 · 전체 20번 → 10분).
버튼(POST)은 X-HXAR-M 헤더 + SameSite=Strict 쿠키라 다른 사이트에서 대신 누를 수 없다.
"""
import html
import json
import secrets
import threading
import time
import urllib.parse

import hxar_auth as auth

COOKIE = 'hxar_m'
SESS_SEC = 45 * 60
ALIVE_SEC = 30
STEP2_SEC = 180
_S = {}        # 세션 토큰 → {exp, seen, dev}
_P = {}        # 2단계 표 → [마감, 남은 횟수]
_L = threading.Lock()
_CACHE = {}
_OTP = {}      # 폰에서 공개 링크를 열 때 쓰는 인증번호 (마지막 하나): {act, salt, h, exp, tries, ip}
OPEN_ACTS = {'funnel_on': '공개 링크 켜기', 'users_on': 'HXAR 서버 켜기 (공개 링크 열림)'}


def otp_send(act, ip):
    import hashlib
    import hxar_notify
    code, salt = f'{secrets.randbelow(10000):04d}', secrets.token_bytes(16)
    _OTP.clear()
    _OTP.update(act=act, salt=salt, h=hashlib.sha256(salt + code.encode()).hexdigest(), exp=time.time() + 180, tries=3, ip=ip)
    ok = hxar_notify.send_auth(f'🔑 HXAR 폰 관리자 인증번호: {code}' + chr(10) + f'동작: {OPEN_ACTS[act]} · 3분 안에 입력'
                               + chr(10) + '직접 누른 게 아니면 입력하지 말고 무시하세요.')
    if not ok:
        _OTP.clear()
    return ok


def otp_check(act, code, ip):
    import hashlib
    o = dict(_OTP)
    if not o or o['act'] != act or o['ip'] != ip or time.time() > o['exp']:
        _OTP.clear()
        return '인증번호가 없거나 시간이 지났습니다. 다시 눌러 새 번호를 받으세요'
    if not secrets.compare_digest(hashlib.sha256(o['salt'] + str(code or '').strip().encode()).hexdigest(), o['h']):
        _OTP['tries'] -= 1
        if _OTP['tries'] <= 0:
            _OTP.clear()
            return '인증번호가 3번 틀렸습니다. 다시 눌러 새 번호를 받으세요'
        return f"인증번호가 맞지 않습니다 (남은 기회 {_OTP['tries']}번)"
    _OTP.clear()
    return ''


# ───────── 관리자 계정 (web_auth.json 'admin') ─────────
def set_admin(uid, pw, pw2):
    if not uid or len(pw) < 8 or len(pw2) < 4 or pw == pw2:
        raise ValueError('관리자 아이디 · 비밀번호(8자 이상) · 2차 비밀번호(4자 이상, 1차와 다르게)')
    with auth._FILE_LOCK:
        a = auth.load()
        a['admin'] = dict(id=uid.strip(), **auth._new_hash(pw), pw2=auth._new_hash(pw2), 바꾼시각=auth._now_s())
        auth._save(a)
    with _L:
        _S.clear()
        _P.clear()


def _admin():
    return auth.load().get('admin') or {}


def check1(uid, pw):
    ad = _admin()
    if not ad:
        auth._hash(pw or '', b'0' * 16)
        return False
    ok_id = secrets.compare_digest((uid or '').strip().encode('utf-8'), ad['id'].encode('utf-8'))
    return auth._ok(ad, pw) and ok_id


def check2(pw2):
    ad = _admin()
    return bool(ad.get('pw2')) and auth._ok(ad['pw2'], pw2)


# ───────── 세션 ─────────
def _sweep():
    now = time.time()
    for k in [k for k, v in _S.items() if v['exp'] < now or now - v['seen'] > ALIVE_SEC]:
        _S.pop(k, None)
    for k in [k for k, v in _P.items() if v[0] < now]:
        _P.pop(k, None)


def new_session(dev, ip):
    t = secrets.token_urlsafe(32)
    now = time.time()
    with _L:
        _sweep()
        _S[t] = dict(exp=now + SESS_SEC, seen=now, dev=dev, ip=ip)
    return t


def session_ok(t, touch=True, ip=None):
    """세션은 로그인한 그 기기(테일넷 주소)에서만 쓸 수 있다. 쿠키가 새어 다른 기기로 가도 무효."""
    with _L:
        _sweep()
        s = _S.get(t or '')
        if s and ip is not None and s.get('ip') != ip:
            s = None
        if s and touch:
            s['seen'] = time.time()
        return s


# ───────── 화면 ─────────
HEAD = """<!doctype html><html lang="ko"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover">
<meta name="apple-mobile-web-app-capable" content="yes"><meta name="apple-mobile-web-app-status-bar-style" content="black-translucent">
<meta name="apple-mobile-web-app-title" content="HXAR 관리"><meta name="theme-color" content="#09080D">
<link rel="apple-touch-icon" href="/app.png"><link rel="icon" href="/app.ico"><title>HXAR 관리</title>
<style>
:root { --bg:#09080D; --card:#13111B; --line:#2A2638; --ink:#ECEAF3; --ink2:#A7A2B8; --lav:#C3B4FF; --lavbg:#2B2250; --lavline:#4B3E86;
  --ok:#5BD49A; --off:#8A8597; --warn:#F2B866; }
* { box-sizing:border-box; -webkit-tap-highlight-color:transparent; }
body { margin:0; min-height:100vh; color:var(--ink); background:radial-gradient(120% 50% at 50% -10%, #2A1F55 0%, var(--bg) 60%) var(--bg);
  font:15px/1.5 -apple-system, "Apple SD Gothic Neo", "Noto Sans KR", "Malgun Gothic", sans-serif;
  padding:calc(env(safe-area-inset-top) + 16px) 16px calc(env(safe-area-inset-bottom) + 24px); }
h1 { font-size:20px; font-weight:600; margin:0; flex:1; }
.top { display:flex; align-items:center; gap:10px; margin-bottom:14px; }
.card { background:var(--card); border:1px solid var(--line); border-radius:12px; padding:14px; margin-bottom:12px; }
.h { font-size:12.5px; color:var(--ink2); margin:16px 2px 6px; }
.dot { width:10px; height:10px; border-radius:50%; background:var(--off); display:inline-block; flex:none; }
.dot.on { background:var(--ok); box-shadow:0 0 8px var(--ok); }
.row { display:flex; align-items:center; gap:10px; min-height:44px; border-top:1px solid var(--line); }
.row:first-child { border-top:0; }
.row .n { flex:1; }
.sub { color:var(--ink2); font-size:12.5px; }
button { font:inherit; font-size:14px; color:var(--ink); background:#1E1A2B; border:1px solid var(--line); border-radius:10px;
  min-height:40px; padding:0 14px; }
button.main { background:var(--lavbg); border-color:var(--lavline); color:var(--lav); }
button.warn { color:var(--warn); border-color:#5a4526; }
button:disabled { opacity:.5; }
input { width:100%; font:inherit; font-size:16px; color:var(--ink); background:#0E0C14; border:1px solid var(--line); border-radius:10px; padding:12px; margin:6px 0 10px; }
.big { font-size:24px; font-weight:600; }
.log li { list-style:none; padding:6px 0; border-top:1px solid var(--line); font-size:13px; color:var(--ink2); }
.log { margin:0; padding:0; } .log li:first-child { border-top:0; } .log .bad { color:var(--warn); }
#msg { position:fixed; left:16px; right:16px; bottom:calc(env(safe-area-inset-bottom) + 12px); background:#1E1A2B; border:1px solid var(--lavline);
  color:var(--lav); border-radius:12px; padding:12px 14px; font-size:14px; display:none; }
.err { color:var(--warn); min-height:20px; font-size:14px; }
</style></head><body>"""

LOGIN = HEAD + """<div class="top"><h1>HXAR 관리</h1></div>
<form method="post" action="/m/login" class="card" autocomplete="off">__STEP__<div class="err" id="err">__ERR__</div></form>
</body></html>"""
STEP1 = """<label class="sub">관리자 2차 비밀번호</label>
<input name="p2" type="password" inputmode="numeric" autocomplete="off" required autofocus><button class="main" style="width:100%">들어가기</button>"""
STEP2 = """<input type="hidden" name="t" value="__T__"><label class="sub">2차 비밀번호 (3분 안에)</label>
<input name="p2" type="password" inputmode="numeric" required autofocus><button class="main" style="width:100%">로그인</button>
<p class="sub"><a href="/m" style="color:var(--ink2)">처음부터</a></p>"""

APP = HEAD + """<div class="top"><h1>HXAR 관리</h1><button id="out">로그아웃</button></div>
<button class="main" id="b-view" style="width:100%;min-height:50px;margin-bottom:12px">HXAR 보기 (관리자 · 전체 기능)</button>
<div class="card"><div style="display:flex;align-items:center;gap:12px"><span class="dot" id="d-on"></span>
  <div><div class="big" id="big">확인 중…</div><div class="sub" id="why"></div></div></div></div>
<div class="h">서버</div>
<div class="card">
  <div class="row"><span class="dot" id="d-srv"></span><span class="n">HXAR 서버 (사용자 접속)<div class="sub" id="srv-s"></div></span><button id="b-srv">–</button></div>
  <div class="row"><span class="dot" id="d-fun"></span><span class="n">공개 링크</span><button id="b-fun">–</button></div>
  <div class="row"><span class="dot" id="d-app"></span><span class="n">HXAR 자동 정리<div class="sub" id="app-s"></div></span><button id="b-hl" hidden>–</button></div>
</div>
<div class="h">사용자 <span id="u-sum"></span></div>
<div class="card" id="users"></div>
<div class="card" style="display:flex;gap:8px;flex-wrap:wrap"><button class="warn" id="b-all">모두 로그아웃</button><button id="b-ref">데이터 새로고침</button></div>
<div class="h">데이터</div><div class="card sub" id="data"></div>
<div class="h">최근 접속</div><div class="card"><ul class="log" id="log"></ul></div>
<div id="msg"></div>
<script>
const $ = s => document.querySelector(s);
const esc = s => String(s ?? '').replace(/[&<>"']/g, c => ({ '&':'&amp;', '<':'&lt;', '>':'&gt;', '"':'&quot;', "'":'&#39;' }[c]));
const call = (a, body) => fetch('/m/api/' + a, { method: body === undefined ? 'GET' : 'POST', cache: 'no-store', credentials: 'same-origin',
  headers: { 'X-HXAR-M': '1', 'Content-Type': 'application/x-www-form-urlencoded' }, body }).then(r => { if (r.status === 401) location.replace('/m'); return r.json(); });
let tm;
const say = m => { const b = $('#msg'); b.textContent = m; b.style.display = 'block'; clearTimeout(tm); tm = setTimeout(() => b.style.display = 'none', 4000); };
function paint(s) {
  $('#d-on').className = 'dot' + (s.funnel ? ' on' : ''); $('#big').textContent = s.funnel ? '온라인' : '공개 링크 꺼짐';
  $('#why').textContent = s.funnel ? '밖에서 링크로 열립니다' : 'Tailscale 기기에서만 열립니다';
  $('#d-srv').className = 'dot' + (s.open ? ' on' : ''); $('#srv-s').textContent = s.open ? '켜짐 · 사용자 로그인 가능' : '꺼짐 · 사용자에게 「점검 중」 (관리자 페이지는 열림)';
  $('#b-srv').textContent = s.open ? '끄기' : '켜기'; $('#b-srv').dataset.on = s.open ? '1' : '';
  $('#d-fun').className = 'dot' + (s.funnel ? ' on' : ''); $('#b-fun').textContent = s.funnel ? '끄기' : '켜기'; $('#b-fun').dataset.on = s.funnel ? '1' : '';
  $('#d-app').className = 'dot' + (s.win || s.hl ? ' on' : '');
  $('#app-s').textContent = s.win ? 'HXAR 창이 감시 중' : s.hl ? '헤드리스가 감시 중' + (s.funnel ? ' (공개 링크 켜짐 → 자동 유지)' : '') : '꺼짐 · OneDrive 자동 수신 안 됨';
  $('#b-hl').hidden = !!s.win; $('#b-hl').textContent = s.hl ? '끄기' : '켜기'; $('#b-hl').dataset.on = s.hl ? '1' : '';
  const on = s.users.filter(u => u.on).length; $('#u-sum').textContent = `· ${s.users.length}명 · 접속 ${on}명`;
  $('#users').innerHTML = s.users.map(u => `<div class="row"><span class="dot ${u.on ? 'on' : ''}"></span><span class="n">${esc(u.id)}
    <div class="sub">${u.off ? '⛔ 일시 정지됨 · ' : ''}${u.guest ? '게스트 (보기 전용) · ' : ''}${u.on ? u.sess.map(x => `${esc(x.dev)} · ${esc(x.since)}부터 · 만료까지 ${x.left}분`).join('<br>') : (u.has2 ? '2차 비밀번호' : '1차만') + ' · 오프라인'}</div></span>
    ${u.on ? `<button class="warn" data-kick="${esc(u.id)}">내보내기</button>` : ''}${u.guest ? '' : `<button data-off="${esc(u.id)}" data-v="${u.off ? '' : '1'}">${u.off ? '정지 해제' : '정지'}</button>`}</div>`).join('');
  $('#data').innerHTML = `화면 데이터 ${esc(s.data.갱신)} 갱신 · 케이스 ${s.data.케이스} · run ${s.data.run}<br>확인 필요 ${s.data.확인필요 ? s.data.확인필요 + '건' : '없음'}`;
  $('#log').innerHTML = s.log.map(x => `<li class="${x.ok ? '' : 'bad'}">${esc(x.t)} · ${x.ok ? '로그인' : '실패'}${x.acct ? ' · ' + esc(x.acct) : ''} · ${esc(x.dev)} · ${esc(x.where)}</li>`).join('') || '<li>기록 없음</li>';
}
async function tick() { try { paint(await call('status')); } catch (e) {} }
async function act(a, body, ok) { try { const r = await call(a, body || ''); say(r.msg || ok); tick(); } catch (e) { say('실패: ' + e); } }
document.addEventListener('click', e => {
  const o = e.target.closest('[data-off]');
  if (o) { const v = o.dataset.v; if (!v || confirm(o.dataset.off + ' 계정을 일시 정지할까요? 지금 접속도 끊기고 로그인할 수 없습니다 (계정은 그대로).')) act('set_off', 'u=' + encodeURIComponent(o.dataset.off) + '&v=' + v); return; }
  const k = e.target.closest('[data-kick]');
  if (k && confirm(k.dataset.kick + '의 접속을 끊을까요?')) act('kick', 'u=' + encodeURIComponent(k.dataset.kick));
});
async function opener(act) {  /* 공개 링크를 여는 동작: 텔레그램 인증번호 */
  const r = await call('otp_send', 'act=' + act);
  if (!r.ok) return say(r.msg || '인증번호를 보내지 못했습니다');
  const code = prompt('텔레그램 「서버 인증번호 관리」 방으로 보낸 4자리 인증번호 (3분 안에)');
  if (!code) return say('취소했습니다');
  act === 'funnel_on' || act === 'users_on' ? actc(act, code) : 0;
}
async function actc(a, code) { try { const r = await call(a, 'code=' + encodeURIComponent(code)); say(r.msg); tick(); } catch (e) { say('실패: ' + e); } }
$('#b-srv').onclick = () => { const on = $('#b-srv').dataset.on; if (!on) return opener('users_on'); if (on && !confirm('HXAR 서버를 끌까요? 사용자는 바로 끊기고 공개 링크도 닫혀 인터넷에서 안 열립니다. (이 관리 페이지는 Tailscale로 계속 열림)')) return; act('users_off'); };
$('#b-all').onclick = () => confirm('모든 사용자를 로그아웃시킬까요?') && act('kick_all');
$('#b-ref').onclick = () => act('refresh');
$('#b-fun').onclick = () => { const on = $('#b-fun').dataset.on; if (on && !confirm('공개 링크를 끄면 밖에서 HXAR이 열리지 않습니다. 끌까요?')) return; on ? act('funnel_off') : opener('funnel_on'); };
$('#b-hl').onclick = () => { const on = $('#b-hl').dataset.on; if (on && !confirm('헤드리스를 끌까요? 공개 링크가 켜져 있으면 30초 안에 다시 켜집니다.')) return; act(on ? 'headless_off' : 'headless_on'); };
$('#b-view').onclick = async () => { try { const r = await call('open_hxar', ''); if (r.ok) location.href = '/?hi=1'; else say(r.msg || '열지 못했습니다'); } catch (e) { say('실패: ' + e); } };
$('#out').onclick = () => location.replace('/m/logout');
tick(); setInterval(tick, 10000);
document.addEventListener('visibilitychange', () => { if (document.visibilityState === 'visible') tick(); });
</script></body></html>"""


def _cached(key, sec, fn):
    t, v = _CACHE.get(key, (0, None))
    if time.time() - t > sec:
        v = fn()
        _CACHE[key] = (time.time(), v)
    return v


def _status(env):
    run_ts, PROG, WEB_LOG, port = env['run_ts'], env['PROG'], env['WEB_LOG'], env['PORT']
    funnel = _cached('fun', 15, lambda: (lambda o: 'Funnel on' in o and f'127.0.0.1:{port}' in o)(run_ts('funnel', 'status')))
    live, now = auth.live_sessions(), time.time()
    users = []
    for a in auth.accounts():
        ss = [x for x in live if x['uid'] == a['id']]
        users.append(dict(id=a['id'], has2=a['has2'], off=a.get('off', False), on=bool(ss), sess=[dict(dev=x['dev'], left=x['left'] // 60,
                     since=time.strftime('%H:%M', time.localtime(x['t0']))) for x in ss]))
    for x in [x for x in live if x.get('guest')]:  # 게스트 (보기 전용 임시 로그인)
        users.append(dict(id=x['uid'], has2=False, off=False, guest=True, on=True, sess=[dict(dev=x['dev'], left=x['left'] // 60,
                     since=time.strftime('%H:%M', time.localtime(x['t0'])))]))
    try:
        log = json.loads(WEB_LOG.read_text(encoding='utf-8'))[-8:][::-1]
    except Exception:
        log = []
    log = [dict(t=x['t'][5:16].replace('T', ' '), ok=x.get('ok'), acct=x.get('acct', ''), dev=x.get('dev', ''),
                where=x.get('where', '')) for x in log]
    data = dict(갱신='–', 케이스=0, run=0, 확인필요=0)
    try:
        js = (PROG / 'hx_data.js').read_text(encoding='utf-8')
        d = json.loads(js[js.index('=') + 1:].strip().rstrip(';'))
        data.update(갱신=d.get('생성', '–'), 케이스=len(d.get('cases', [])), run=len(d.get('runs', [])))
        st = json.loads((PROG / '_진단' / '상태.json').read_text(encoding='utf-8'))
        data['확인필요'] = sum(1 for i in st.get('issues', []) if not i.get('정보'))
    except Exception:
        pass
    win, hl = bool(env['app'].app_window()), bool(env['app'].headless_state())
    return dict(funnel=funnel, users=users, log=log, data=data, win=win, hl=hl, open=not env['users_closed']())


def device_ok(h, env):
    """내 Tailscale 계정 기기에서 온 접속인지.
    - http://desktop-ammbhoe:8790/m (테일넷 직접): 연결 주소가 테일넷이고 whois가 주인 계정.
    - https://desktop-ammbhoe.tail6f2a2f.ts.net/m (Tailscale HTTPS 경유): 이 PC의 tailscaled가 127.0.0.1로 넘겨주고
      실제 기기 주소를 X-Forwarded-For 맨 끝에 붙인다. 그 주소가 테일넷이고 whois가 주인 계정이면 통과.
      공개 링크(Funnel)로 온 접속은 실제 주소가 인터넷 주소라 테일넷이 아니고, Funnel 표시 헤더도 붙어 막힌다."""
    ip = h.client_address[0]
    if h.headers.get('Tailscale-Funnel-Request'):
        return False
    if env['in_tailnet'](ip):
        real = ip
    elif ip in ('127.0.0.1', '::1'):
        xff = [x.strip() for x in (h.headers.get('X-Forwarded-For') or '').split(',') if x.strip()]
        real = xff[-1] if xff else ''
        # Tailscale은 테일넷 기기에만 이 계정 헤더를 붙이고, 밖에서 보낸 같은 이름 헤더는 지운다 (Funnel에는 안 붙음)
        if (h.headers.get('Tailscale-User-Login') or '').lower() != env['owner']():
            return False
    else:
        return False
    if not env['in_tailnet'](real):
        return False
    me = env['owner']()
    return real if me and env['login_of'](real) == me else False


def handle(h, env):
    """HXAR_web.H에서 /m 으로 시작하는 요청. 조건이 안 맞으면 페이지가 없는 것처럼 404."""
    dev_ip = device_ok(h, env)
    if not dev_ip:
        return h.send(404, '없음')
    u = urllib.parse.urlparse(h.path)
    path, post = u.path, h.command == 'POST'
    tok = h.cookie(COOKIE)
    https = h.client_address[0] in ('127.0.0.1', '::1') and h.headers.get('X-Forwarded-Proto') == 'https'
    cookie = lambda v, age=None: (f'{COOKIE}={v};' + ('' if age is None else f' Max-Age={age};') + ' Path=/m; HttpOnly;'
                                  + (' Secure;' if https else '') + ' SameSite=Strict')
    if path == '/m/logout':
        with _L:
            _S.pop(tok, None)
        return h.send(303, '', extra={'Location': '/m', 'Set-Cookie': cookie('', 0)})
    rp_id, origin = env['dns'], 'https://' + env['dns']
    jbody = lambda: json.loads(h.rfile.read(max(0, min(int(h.headers.get('Content-Length') or 0), 16384))) or b'{}')
    Jx = lambda code, d: h.send(code, json.dumps(d, ensure_ascii=False), 'application/json; charset=utf-8')
    # Face ID(패스키)는 사용자 요청으로 뺐다 (11-11). /m/pk/* 는 없음
    if path == '/m/login' and post:
        if h.locked():
            return h.send(429, LOGIN.replace('__STEP__', STEP1).replace('__ERR__', '여러 번 틀려 10분간 잠겼습니다'), 'text/html; charset=utf-8')
        f = h.form()
        t = f.get('t', [''])[0]
        if t:  # 2단계
            with _L:
                _sweep()
                p = _P.get(t)
                if p and p[2] != dev_ip:  # 다른 기기에서 쓴 표는 무효
                    p = None
            if p and check2(f.get('p2', [''])[0]):
                with _L:
                    _P.pop(t, None)
                env['log_login'](True, h.src(), h.headers.get('User-Agent'), '관리자', '관리자 페이지')
                return h.send(303, '', extra={'Location': '/m', 'Set-Cookie': cookie(new_session(env['device_of'](h.headers.get('User-Agent')), dev_ip))})
            h.fail()
            env['log_login'](False, h.src(), h.headers.get('User-Agent'), '관리자', '관리자 2차 비밀번호 틀림')
            with _L:
                if p:
                    p[1] -= 1
                    if p[1] <= 0:
                        _P.pop(t, None)
                left = p[1] if p and t in _P else 0
            if left:
                return h.send(401, LOGIN.replace('__STEP__', STEP2.replace('__T__', html.escape(t)))
                              .replace('__ERR__', f'2차 비밀번호가 맞지 않습니다 (남은 기회 {left}번)'), 'text/html; charset=utf-8')
            return h.send(401, LOGIN.replace('__STEP__', STEP1).replace('__ERR__', '처음부터 다시 로그인해 주세요'), 'text/html; charset=utf-8')
        if f.get('p2', [''])[0] and not t:  # 2차 비밀번호만으로 로그인 (사용자 요청 11-10; 내 Tailscale 기기 확인은 그대로)
            if check2(f.get('p2', [''])[0]):
                env['log_login'](True, h.src(), h.headers.get('User-Agent'), '관리자', '관리자 페이지')
                return h.send(303, '', extra={'Location': '/m', 'Set-Cookie': cookie(new_session(env['device_of'](h.headers.get('User-Agent')), dev_ip))})
            h.fail()
            env['log_login'](False, h.src(), h.headers.get('User-Agent'), '관리자', '관리자 2차 비밀번호 틀림')
            return h.send(401, LOGIN.replace('__STEP__', STEP1).replace('__ERR__', '2차 비밀번호가 맞지 않습니다'), 'text/html; charset=utf-8')
        if check1(f.get('u', [''])[0], f.get('p', [''])[0]):
            t = secrets.token_urlsafe(24)
            with _L:
                _P[t] = [time.time() + STEP2_SEC, 5, dev_ip]
            return h.send(200, LOGIN.replace('__STEP__', STEP2.replace('__T__', t)).replace('__ERR__', ''), 'text/html; charset=utf-8')
        h.fail()
        env['log_login'](False, h.src(), h.headers.get('User-Agent'), '관리자', '관리자 비밀번호 틀림')
        return h.send(401, LOGIN.replace('__STEP__', STEP1).replace('__ERR__', '아이디 또는 비밀번호가 맞지 않습니다'), 'text/html; charset=utf-8')
    s = session_ok(tok, touch=path in ('/m', '/m/', '/m/api/status'), ip=dev_ip)
    if path in ('/m', '/m/'):
        if not s:
            return h.send(200, LOGIN.replace('__STEP__', STEP1).replace('__ERR__', ''), 'text/html; charset=utf-8')
        return h.send(200, APP, 'text/html; charset=utf-8')
    if not path.startswith('/m/api/'):
        return h.send(404, '없음')
    if not s or h.headers.get('X-HXAR-M') != '1':
        return h.send(401, '{}', 'application/json')
    J = lambda d: h.send(200, json.dumps(d, ensure_ascii=False), 'application/json; charset=utf-8')
    a = path[len('/m/api/'):]
    if a == 'status':
        return J(_status(env))
    if not post:
        return h.send(405, '{}', 'application/json')
    if a == 'open_hxar':  # 관리자 앱 → 본 HXAR (사용자 로그인 없이, 전체 기능, 잠금 중에도)
        env['log_login'](True, h.src(), h.headers.get('User-Agent'), '관리자', '관리자 앱 → HXAR 보기')
        return h.send(200, json.dumps(dict(ok=True)), 'application/json',
                      extra={'Set-Cookie': h.session_cookie(auth.new_admin_session(h.src(), env['device_of'](h.headers.get('User-Agent'))))})
    if a == 'set_off':
        f = h.form()
        uid, off = f.get('u', [''])[0], bool(f.get('v', [''])[0])
        try:
            n = auth.set_off(uid, off)
        except ValueError as e:
            return J(dict(msg=str(e)))
        env['log_login'](True, h.src(), h.headers.get('User-Agent'), '관리자', f"{uid} {'정지' if off else '정지 해제'}")
        return J(dict(msg=f'{uid} 계정을 일시 정지했습니다 (접속 {n}곳 끊음)' if off else f'{uid} 계정 정지를 풀었습니다'))
    if a == 'kick':
        uid = h.form().get('u', [''])[0]
        return J(dict(msg=f'{uid} 접속 {auth.kick(uid)}곳을 끊었습니다'))
    if a == 'otp_send':
        act = h.form().get('act', [''])[0]
        if act not in OPEN_ACTS:
            return J(dict(msg='알 수 없는 동작'))
        return J(dict(ok=otp_send(act, dev_ip), msg='' if _OTP else '텔레그램으로 인증번호를 보내지 못했습니다'))
    if a in OPEN_ACTS:  # 공개 링크를 여는 동작: 인증번호 확인
        err = otp_check(a, h.form().get('code', [''])[0], dev_ip)
        if err:
            return J(dict(msg=err, bad=True))
    if a == 'users_off':  # 사용자 끊기 + 공개 링크(인터넷) 닫기. 내 Tailscale 기기용 관리 페이지는 남음
        n = env['set_users_closed'](True)
        env['run_ts']('funnel', '--https=443', 'off')
        env['run_ts']('serve', '--bg', str(env['PORT']))
        _CACHE.pop('fun', None)
        return J(dict(msg=f'HXAR 서버를 껐습니다 · 사용자 {n}곳 끊음 · 공개 링크 닫음 (인터넷에서 안 열림)'))
    if a == 'users_on':
        env['set_users_closed'](False)
        env['run_ts']('funnel', '--bg', str(env['PORT']))
        _CACHE.pop('fun', None)
        env['ensure_headless']()
        return J(dict(msg='HXAR 서버를 켰습니다 · 공개 링크 열림 · 사용자 로그인 가능'))
    if a == 'kick_all':
        return J(dict(msg=f'모두 로그아웃시켰습니다 ({auth.kick_all()}곳)'))
    if a == 'refresh':
        r = json.loads(env['app'].Api().refresh())
        return J(dict(msg='데이터 새로고침 · ' + r.get('msg', '')))
    if a == 'headless_on':
        if env['app'].app_window():
            return J(dict(msg='HXAR 창이 열려 있어 창이 감시 중입니다'))
        if not env['app'].headless_state():
            env['app'].headless_launch()
        return J(dict(msg='헤드리스를 켰습니다 (OneDrive 자동 수신)'))
    if a == 'headless_off':
        env['app'].headless_stop(wait=15)
        return J(dict(msg='헤드리스를 껐습니다' + (' · 공개 링크가 켜져 있어 30초 안에 다시 켜집니다' if _CACHE.get('fun', (0, False))[1] else '')))
    if a in ('funnel_on', 'funnel_off'):
        if a == 'funnel_on':
            env['run_ts']('funnel', '--bg', str(env['PORT']))
        else:
            env['run_ts']('funnel', '--https=443', 'off')
            env['run_ts']('serve', '--bg', str(env['PORT']))  # 내 Tailscale 기기용 HTTPS는 남김
        _CACHE.pop('fun', None)
        hl = a == 'funnel_on' and env['ensure_headless']()
        return J(dict(msg='공개 링크를 ' + ('켰습니다' if a == 'funnel_on' else '껐습니다') + (' · HXAR 헤드리스도 켰습니다' if hl else '')))
    return h.send(404, '{}', 'application/json')
