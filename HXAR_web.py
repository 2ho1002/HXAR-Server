"""HXAR 웹: 다른 컴퓨터 · 다른 인터넷에서도 링크로 HXAR 화면을 연다.

세 가지 입구
1. 테일넷, 내 계정 기기(노트북 · 맥 · 아이폰, Tailscale 켜져 있을 때)
     http://desktop-ammbhoe:8790   — 전체 기능(새로고침 = HXAR 창의 새로고침과 같음)
   다른 Tailscale 계정에 이 PC를 공유하면(관리 콘솔 → Machines → desktop-ammbhoe → Share) 그 사람도
     http://100.105.240.60:8790    — 권한은 GUEST로 정함 (계정은 tailscale whois로 구분)
2. 공개 링크(Tailscale 없는 컴퓨터, 다른 인터넷) — Tailscale Funnel이 이 PC의 127.0.0.1:8790으로 이어 준다
     https://desktop-ammbhoe.tail6f2a2f.ts.net
   - 들어오면 항상 로그인 화면: 아이디 + 비밀번호('HXAR 서버' 창에서 계정 추가 · 바꾸기, hxar_auth.py).
     2차 비밀번호가 있는 계정은 두 단계: 아이디 · 비밀번호가 맞으면 2차 비밀번호 화면(3분 안, 5번까지).
     계정마다 권한(full 새로고침 가능 · ro 보기 전용)을 정한다.
     자동 로그인 없음 · 자동 로그아웃(사용자 요청 11-10): 탭을 닫으면 5초 뒤 서버에서 로그아웃,
     탭 복원 · 뒤로 가기 · 브라우저 다시 열기도 다시 로그인. 열린 탭은 10초마다 살아 있음을 보내고,
     30초 동안 신호가 없으면(닫힘 신호가 못 온 경우 · 폰 잠김) 로그아웃. 내 Tailscale 기기도 같음. 세션은 서버 메모리에만 있음(hxar_auth.py).
     같은 곳에서 5번 틀리면 그곳 10분 잠김, 전체 20번 틀리면 모두 10분 잠김.
   - 권한은 GUEST로 정함. 지금은 'full'(사용자 요청 11-10: 모든 사용자 새로고침 가능). 'ro'로 바꾸면 보기 전용.
   - 모두 로그아웃: 'HXAR 서버' 창 또는 python HXAR_web.py --logout-all
   - 서버 창 관리 API(/admin/*, 이 PC 127.0.0.1 + 관리 키만): sessions · kick · kick_all · overview · lock · unblock · guest_cancel ·
     notify_test · known · known_reset · settings. 설정(자동 잠금 시간 · 로그인 유지 시간 · 알림 종류)은 _진단\\settings.json, 바로 적용.
   - 공개 끄기: "C:\\Program Files\\Tailscale\\tailscale.exe" funnel --https=443 off

화면은 HXAR 창과 같은 '열교환기 실험 분석.html' + hx_data.js(자동 정리가 갱신)를 그대로 보낸다.
OneDrive 감시는 HXAR 창이 맡는다(둘이 같은 파일을 동시에 옮기지 않게).

실행:  pythonw HXAR_web.py               (창 없이 뒤에서)
       python HXAR_web.py --check        (주소 · 공개 링크만 보기)
       python HXAR_web.py --stop         (끄기)
"""
import argparse
import base64
import gzip
import hashlib
import hmac
import time
import importlib.machinery
import ipaddress
import json
import os
import secrets
import socket
import subprocess
import sys
import threading
import traceback
import urllib.error
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

PROG = Path(__file__).resolve().parent
DATA = Path(_d.read_text(encoding='utf-8').strip()) if (_d := PROG / 'data_dir.txt').is_file() else PROG.parent   # 데이터 폴더: data_dir.txt에 적힌 곳 (프로그램을 옮긴 뒤 11-19), 없으면 상위 폴더
HTML = PROG / '열교환기 실험 분석.html'
PORT = 8790
TAILNET = ipaddress.ip_network('100.64.0.0/10')
TS_EXE = r'C:\Program Files\Tailscale\tailscale.exe'
WEB = Path(os.environ.get('HXAR_WEBDIR') or PROG / '_진단')   # 시험 서버는 HXAR_WEBDIR로 다른 곳에 (실제 기록 · pid를 건드리지 않게)
PIDFILE = WEB / 'web.pid'
SESS = 'hxar_s'
FAILS = {}   # 로그인 실패 기록: 접속지 → [시각…]
ALL_FAILS = []   # 전체 로그인 실패 시각 (여러 곳에서 나눠 시도하는 것 막기)
GZ_CACHE = {}   # 전송 최적화(11-18): (파일, ETag) → gzip 바이트. 3D 좌표 파일은 크고 거의 안 바뀜
STATIC = ('/hx3d_tunnel.js', '/hx3d_mcu.js', '/hx3d_wire.js', '/hx_report.js')   # ETag로 다시 받지 않게 하는 파일
GUEST = 'full'   # 내 계정이 아닌 접속(공유 계정 · 공개 링크)의 권한: 'full' = 새로고침 가능, 'ro' = 보기 전용
sys.path.insert(0, str(PROG))
import hxar_auth as auth  # noqa: E402

# HXAR 창(HXAR.pyw)과 같은 자동 정리 · 진단 코드를 그대로 쓴다
app = importlib.machinery.SourceFileLoader('hxar_app', str(PROG / 'HXAR.pyw')).load_module()

SHIM = """<script>
/* HXAR 웹: 창(pywebview) 대신 이 PC의 HXAR_web.py에 묻는다 */
(() => {
  const toLogin = () => location.replace('login');
  const PID = Math.random().toString(36).slice(2) + Date.now().toString(36);   /* 이 페이지 번호 (새로고침하면 새 번호) */
  const get = (u, o) => fetch(u, Object.assign({ cache: 'no-store', credentials: 'same-origin' }, o || {})).then(r => { if (r.status === 401) toLogin(); if (!r.ok) throw new Error(r.status); return r.text(); });
  /* 창을 닫으면 로그아웃: 10초마다 살아 있음, 닫으면 닫힘 (새로고침 · 뒤로 가기는 유지, 45분이면 만료) */
  /* 같은 계정이 다른 기기에서도 로그인해 있으면 살짝 알려 준다 (끊지 않음, 몇 초 뒤 사라짐) */
  let nDev = null;
  const note = (t, s) => {
    const go = () => {
      let el = document.getElementById('hxnote');
      if (!el) { el = document.createElement('div'); el.id = 'hxnote'; el.setAttribute('role', 'status'); el.setAttribute('aria-live', 'polite'); document.body.appendChild(el); }
      el.innerHTML = '<i></i><span><b></b><small></small></span>';
      el.querySelector('b').textContent = t; el.querySelector('small').textContent = s || '';
      el.classList.remove('show'); void el.offsetWidth; el.classList.add('show');
      clearTimeout(note.t); note.t = setTimeout(() => el.classList.remove('show'), 5200);
    };
    document.body ? go() : addEventListener('DOMContentLoaded', go);
  };
  const devs = n => {
    if (!n) return;
    const first = nDev === null;
    if (first && n > 1) setTimeout(() => note('다른 기기에서도 로그인되어 있어요', `같은 계정으로 지금 ${n}개 기기에서 사용 중이에요`), window.__hxHello ? 1900 : 300);
    else if (!first && n > nDev) note('다른 기기에서 같은 계정으로 로그인했어요', `지금 ${n}개 기기에서 사용 중이에요`);
    else if (!first && n < nDev && n === 1) note('이제 이 기기에서만 로그인되어 있어요', '');
    nDev = n;
  };
  const hb = () => fetch('api/hb?p=' + PID, { method: 'POST', cache: 'no-store', credentials: 'same-origin' })
    .then(r => { if (r.status === 401) { toLogin(); return null; } return r.ok ? r.json() : null; }).then(j => { if (j) { devs(j.n); window.pywebview.can_edit = !!j.can_edit; } }).catch(() => {});
  try {  /* 백그라운드 탭에서도 타이머가 늦춰지지 않게 워커가 10초마다 깨운다 */
    const w = new Worker(URL.createObjectURL(new Blob(['setInterval(() => postMessage(1), 10000)'], { type: 'text/javascript' })));
    w.onmessage = hb;
  } catch (e) { setInterval(hb, 10000); }
  document.addEventListener('visibilitychange', () => { if (document.visibilityState === 'visible') hb(); });
  addEventListener('pageshow', e => { if (e.persisted) hb(); });
  addEventListener('pagehide', () => { try { navigator.sendBeacon('api/bye?p=' + PID); } catch (e) {} });
  const api = {
    diag_status: () => get('api/diag_status'),
    data_version: () => get('api/data_version'),
    report_refresh: () => get('api/report_refresh', { method: 'POST' }),
    mark_seen: () => get('api/mark_seen', { method: 'POST' }),
    open_report: () => { window.open('api/report', '_blank'); return Promise.resolve('ok'); },
    open_excel: () => { location.href = 'api/xlsx'; return Promise.resolve('ok'); },
  };
  if (!__RO__) api.refresh = () => get('api/refresh', { method: 'POST' });
  if (__EDIT__) api.save_ref_limits = o => fetch('api/ref_limits', { method: 'POST', cache: 'no-store', credentials: 'same-origin', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(o) })
    .then(r => { if (r.status === 401) toLogin(); return r.text(); });   /* 냉매측 허용 범위 저장 (로그인한 비게스트 계정만) */
  window.pywebview = { web: true, api, can_edit: __EDIT__ };
  if (__LOGIN__) document.addEventListener('DOMContentLoaded', () => setTimeout(() => {
    const r = document.querySelector('.top .right');
    if (r) r.insertAdjacentHTML('beforeend', '<a class="hxar-out" href="logout" title="로그아웃">로그아웃</a>');
    /* 연결 사이트 버튼 (11-18): 새 탭으로 열고, 그 사이트 자체 로그인을 한 번 더 거친다. 꺼져 있으면 회색 */
    fetch('api/links', { cache: 'no-store', credentials: 'same-origin' }).then(x => x.ok ? x.json() : []).then(ls => {
      const out = r && r.querySelector('.hxar-out');
      if (!out) return;
      ls.forEach(l => {
        const a = document.createElement('a');
        a.className = 'hxar-out hxar-link' + (l.up ? '' : ' off');
        a.href = 'go/' + encodeURIComponent(l.id); a.target = '_blank'; a.rel = 'noopener noreferrer';
        a.textContent = l.name + ' 연결';
        a.title = l.up ? l.name + ' 새 탭으로 열기 (그 사이트 로그인 필요)' : l.name + ' 연결 안 됨 (꺼져 있음)';
        out.before(a);
      });
    }).catch(() => {});
  }, 300));
})();
</script>
<style>[data-app="open_folder"] { display: none !important; }__RO_CSS__
.hxar-out { margin-left: 8px; font-size: 13px; color: #A7A2B8; text-decoration: none; border: 1px solid #2A2638; border-radius: 8px; padding: 5px 10px; }
.hxar-out:hover { color: #C3B4FF; border-color: #4B3E86; }
.hxar-link.off { opacity: .45; }
#hxnote#hxnote#hxnote#hxnote { display: flex !important; position: fixed; left: 50%; bottom: calc(22px + env(safe-area-inset-bottom, 0px)); z-index: 2147482000; display: flex; align-items: center; gap: 12px;
  max-width: min(420px, calc(100vw - 32px)); padding: 12px 18px 12px 14px; border-radius: 14px; background: rgba(28, 24, 44, .94); border: 1px solid #3A3260;
  color: #ECEAF3; font: 14px/1.4 "Google Sans", "Noto Sans KR", "Malgun Gothic", system-ui, sans-serif; box-shadow: 0 12px 34px rgba(0, 0, 0, .4);
  backdrop-filter: blur(12px); -webkit-backdrop-filter: blur(12px); opacity: 0; transform: translate(-50%, 14px); pointer-events: none; transition: opacity .35s ease, transform .35s ease; }
#hxnote#hxnote#hxnote#hxnote.show { opacity: 1; transform: translate(-50%, 0); }
#hxnote i { width: 9px; height: 9px; border-radius: 50%; background: #C3B4FF; box-shadow: 0 0 10px #8B6CFF; flex: none; }
#hxnote b { display: block; font-weight: 500; }
#hxnote small { display: block; font-size: 12.5px; color: #A7A2B8; }
#hxnote small:empty { display: none; }
body.m-mode #hxnote#hxnote#hxnote#hxnote { bottom: calc(86px + env(safe-area-inset-bottom, 0px)); }
@media (prefers-reduced-motion: reduce) { #hxnote { transition: opacity .2s; transform: translate(-50%, 0); } }</style>
"""
HELLO = """<div id="hxhi" role="status" aria-live="polite"><div class="hxhi-in"><img src="app.png" alt=""><p class="hxhi-a">어서오세요</p>
<p class="hxhi-b"><b>__NAME__</b> 연구원님</p></div></div>
<style>
/* 로그인 직후 환영 화면 (HXAR 웹에서만). 1초 보여 주고 흐려지며 본 화면으로 */
#hxhi#hxhi#hxhi#hxhi { position: fixed; inset: 0; z-index: 2147483000; display: grid !important; place-items: center;
  background: radial-gradient(120% 70% at 50% -10%, #2A1F55 0%, #09080D 62%) #09080D; color: #ECEAF3;
  font-family: "Google Sans", "Noto Sans KR", "Malgun Gothic", system-ui, sans-serif; transition: opacity .55s ease, visibility .55s; }
#hxhi .hxhi-in { text-align: center; padding: 24px; animation: hxhiIn .6s cubic-bezier(.2,.8,.2,1) both; transition: transform .55s ease, filter .55s ease; }
#hxhi img { width: 64px; height: 64px; border-radius: 16px; box-shadow: 0 10px 40px rgba(139,108,255,.35); }
#hxhi .hxhi-a { margin: 22px 0 6px; font-size: 18px; color: #A7A2B8; letter-spacing: .02em; }
#hxhi .hxhi-b { margin: 0; font-size: clamp(28px, 7vw, 44px); font-weight: 400; letter-spacing: -0.02em; }
#hxhi .hxhi-b b { font-weight: 500; color: #C3B4FF; }
#hxhi.out { opacity: 0; visibility: hidden; }
#hxhi.out .hxhi-in { transform: scale(1.06); filter: blur(6px); }
@keyframes hxhiIn { from { opacity: 0; transform: translateY(14px); } to { opacity: 1; transform: none; } }
@media (prefers-reduced-motion: reduce) { #hxhi, #hxhi .hxhi-in { animation: none; transition: opacity .2s; } }
</style>
<script>
(() => {
  window.__hxHello = true;
  try { history.replaceState(null, '', location.pathname + location.hash); } catch (e) {}
  const el = document.getElementById('hxhi');
  setTimeout(() => { el.classList.add('out'); setTimeout(() => el.remove(), 650); }, 1100);
})();
</script>
"""
RO_CSS = ' [data-app="refresh"] { display: none !important; }'


def can_edit(cookie):
    """냉매측 허용 범위를 저장할 수 있는지: 로그인한 비게스트 계정(보기 전용 아님)만."""
    u = auth.session_user(cookie)
    return bool(u) and not u.get('guest') and u.get('perm') == 'full'
WEB_LOG = Path(os.environ.get('HXAR_WEBLOG') or WEB / 'web_log.json')   # 로그인 기록 (HXAR 서버 창의 '접속'에 보임). 최근 300건만 둔다
_LOG_LOCK = threading.Lock()


LINKS = WEB / 'links.json'   # 연결 사이트 (11-18): [{"id": "site1", "name": "표시 이름", "url": "https://<기기>.<tailnet>.ts.net"}]
LINK_TTL = 60                # 티켓 유효 시간(초). 받는 쪽은 시계 오차 ±30초까지 허용
LINK_UP = {}                 # id → 마지막 확인에서 응답이 왔는지


def links():
    try:
        ls = json.loads(LINKS.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return []
    ok = lambda i: isinstance(i, str) and 0 < len(i) <= 32 and all(c.isalnum() or c in '-_' for c in i)
    return [l for l in ls if isinstance(l, dict) and ok(l.get('id')) and str(l.get('url', '')).startswith(('https://', 'http://'))]


def link_key(lid):
    """사이트마다 따로 쓰는 비밀키(_진단\\link_<id>.key). 처음 부르면 만든다. 같은 내용을 그 사이트 PC에 사람이 옮긴다."""
    f = WEB / f'link_{lid}.key'
    if not f.exists():
        WEB.mkdir(exist_ok=True)
        f.write_text(secrets.token_urlsafe(32), encoding='utf-8')
    return f.read_text(encoding='utf-8').strip().encode()


def b64u(b):
    return base64.urlsafe_b64encode(b).rstrip(b'=').decode()


def make_ticket(lid, uid, perm):
    """일회용 티켓: base64url(JSON) + '.' + base64url(HMAC-SHA256(키, JSON 바이트)). 받는 쪽 검증 규칙은 README_연결.md."""
    now = int(time.time())
    body = json.dumps({'v': 1, 'iss': 'hxar', 'aud': lid, 'uid': uid, 'perm': perm, 'iat': now, 'exp': now + LINK_TTL,
                       'nonce': b64u(secrets.token_bytes(16))}, separators=(',', ':'), ensure_ascii=False).encode()
    return b64u(body) + '.' + b64u(hmac.new(link_key(lid), body, hashlib.sha256).digest())


def link_watch():
    """연결 사이트가 켜져 있는지 1분마다 (응답만 오면 켜짐, 4초 기다림)."""
    import urllib.request
    while True:
        for l in links():
            try:
                urllib.request.urlopen(urllib.request.Request(l['url'].rstrip('/') + '/', method='HEAD'), timeout=4)
                LINK_UP[l['id']] = True
            except urllib.error.HTTPError:
                LINK_UP[l['id']] = True
            except Exception:
                LINK_UP[l['id']] = False
        time.sleep(60)


ADMIN_KEY = WEB / 'admin_key.txt'   # 서버 창이 관리 API를 부를 때 쓰는 키 (이 PC 안에만)


def admin_key():
    if not ADMIN_KEY.exists():
        WEB.mkdir(exist_ok=True)
        ADMIN_KEY.write_text(secrets.token_urlsafe(32), encoding='utf-8')
    return ADMIN_KEY.read_text(encoding='utf-8').strip()


def device_of(ua):
    ua = ua or ''
    if 'iPad' in ua or ('Android' in ua and 'Mobile' not in ua) or 'Tablet' in ua:
        return '패드'
    if 'Mobi' in ua or 'iPhone' in ua or 'Android' in ua:
        return '모바일'
    return 'PC'


import hxar_notify  # noqa: E402  텔레그램 알림 (보내기만)
NOTIFY = not os.environ.get('HXAR_WEBDIR')   # 시험 서버(HXAR_WEBDIR)는 알림을 보내지 않는다


def tg(text, kind=None):
    """kind = hxar_notify.KINDS의 키 (서버 창 설정에서 꺼 둔 종류는 보내지 않음)."""
    if NOTIFY:
        hxar_notify.notify(text, kind)


def log_login(ok, where, ua, acct='', note=''):
    if ok:  # 로그인 성공 알림 (실패는 H.fail에서 첫 번째 · 잠길 때만)
        tg(('🔐 관리자 로그인' if '관리자' in (note or '') else '✅ 로그인 · ' + (acct or '?')) + f' · {device_of(ua)} · {where}',
           'guest' if note == '게스트' else 'login')
    with _LOG_LOCK:
        try:
            log = json.loads(WEB_LOG.read_text(encoding='utf-8'))
        except Exception:
            log = []
        rec = dict(t=time.strftime('%Y-%m-%dT%H:%M:%S'), ok=bool(ok), where=where, dev=device_of(ua),
                   acct=(acct or '')[:40], note=note)
        log.append(rec)
        try:
            WEB.mkdir(exist_ok=True)
            WEB_LOG.write_text(json.dumps(log[-300:], ensure_ascii=False), encoding='utf-8')
        except Exception:
            pass
        try:  # 11-18 월별 보관: _진단\기록\접속기록_YYYY-MM.jsonl (지우지 않고 쌓음, 한 줄 약 0.1 KB)
            arc = WEB / '기록'
            arc.mkdir(exist_ok=True)
            with open(arc / time.strftime('접속기록_%Y-%m.jsonl'), 'a', encoding='utf-8') as fh:
                fh.write(json.dumps(rec, ensure_ascii=False) + '\n')
        except Exception:
            pass


def html_esc(v):
    return str(v or '').replace('&', '&amp;').replace('<', '&lt;').replace('>', '&gt;').replace('"', '&quot;')


def run_ts(*args):
    return subprocess.run([TS_EXE, *args], capture_output=True, text=True, timeout=15, encoding='utf-8',
                          creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0)).stdout


def tailscale_ip():
    try:
        return next((x for x in run_ts('ip', '-4').split() if ipaddress.ip_address(x) in TAILNET), None)
    except Exception:
        return None


def tailscale_self():
    try:
        s = json.loads(run_ts('status', '--json'))['Self']
        return s['HostName'].lower(), s.get('DNSName', '').rstrip('.')
    except Exception:
        return socket.gethostname().lower(), ''


LOGIN_PAGE = """<!doctype html><html lang="ko"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>HXAR 로그인</title><link rel="icon" href="app.ico">
<style>
* { box-sizing: border-box; }
body { margin: 0; min-height: 100vh; display: grid; place-items: center; padding: 16px; color: #ECEAF3;
  background: radial-gradient(120% 70% at 50% -10%, #2A1F55 0%, #09080D 60%) #09080D;
  font: 15px/1.5 "Google Sans", "Noto Sans KR", "Malgun Gothic", system-ui, sans-serif; }
form { width: 100%; max-width: 340px; background: #13111B; border: 1px solid #2A2638; border-radius: 12px; padding: 26px 24px; }
h1 { font-size: 22px; font-weight: 500; margin: 0 0 4px; }
p { margin: 0 0 18px; color: #A7A2B8; font-size: 13.5px; }
label { display: block; font-size: 13px; color: #A7A2B8; margin: 12px 0 6px; }
input { width: 100%; font: inherit; color: #ECEAF3; background: #0E0C14; border: 1px solid #2A2638; border-radius: 8px; padding: 10px 12px; }
input:focus { outline: none; border-color: #7C6BD6; }
button { width: 100%; margin-top: 20px; font: inherit; font-weight: 500; color: #E6DFFF; background: #2B2250;
  border: 1px solid #4B3E86; border-radius: 8px; padding: 10px; cursor: pointer; }
button:hover { background: #352A63; }
.err { color: #F2B866; font-size: 13.5px; margin-top: 14px; min-height: 20px; }
</style></head><body>
<form method="post" action="login" autocomplete="off" onsubmit="sessionStorage.setItem('hxar_tab', '1')">
  <h1>HXAR</h1><p>열교환기 AR 실험 분석</p>
  <label for="u">아이디</label><input id="u" name="u" autocomplete="off" required autofocus>
  <label for="p">비밀번호</label><input id="p" name="p" type="password" autocomplete="off" required>
  <button type="submit">로그인</button>
  <p style="margin:14px 0 0;text-align:center"><a href="guest" style="color:#A7A2B8">게스트로 들어가기</a></p>
  <div class="err">__ERR__</div>
</form></body></html>"""

LOGIN2_PAGE = LOGIN_PAGE.split('<form')[0] + """<form method="post" action="login2" autocomplete="off" onsubmit="sessionStorage.setItem('hxar_tab', '1')">
  <h1>2차 비밀번호</h1><p>__ID__ 계정은 2차 비밀번호가 필요합니다. 3분 안에 넣어 주세요.</p>
  <input type="hidden" name="t" value="__T__">
  <label for="p2">2차 비밀번호</label><input id="p2" name="p2" type="password" autocomplete="off" required autofocus>
  <button type="submit">확인</button>
  <div class="err">__ERR__</div>
  <p style="margin:14px 0 0"><a href="login" style="color:#A7A2B8">처음부터 다시 로그인</a></p>
</form></body></html>"""


def in_tailnet(ip):
    try:
        return ipaddress.ip_address(ip) in TAILNET
    except ValueError:
        return False


_WHO = {}


def login_of(ip):
    """테일넷 주소 → 그 기기 주인의 Tailscale 계정 (tailscale whois). 공유받은 다른 계정도 여기서 구분된다."""
    hit = _WHO.get(ip)
    if not hit or time.time() - hit[1] > 300:  # 5분마다 다시 확인 (주소가 다른 기기로 바뀌는 경우 대비)
        try:
            hit = (json.loads(run_ts('whois', '--json', ip))['UserProfile']['LoginName'].lower(), time.time())
        except Exception:
            _WHO.pop(ip, None)
            return ''  # 못 알아내면 기억하지 않고 다음에 다시 묻는다
        _WHO[ip] = hit
    return hit[0]


OWNER = None


def owner():
    """이 PC의 Tailscale 계정 = 전체 기능을 쓰는 사람."""
    global OWNER
    if OWNER is None:
        ip = tailscale_ip()
        OWNER = login_of(ip) if ip else ''
    return OWNER


import hxar_admin  # noqa: E402  관리자 페이지 /m (폰 홈 화면용, 내 Tailscale 기기 + 관리자 계정만)


def app_window():
    try:
        import ctypes
        return ctypes.windll.user32.FindWindowW(None, 'HXAR')
    except Exception:
        return 0


CHECK_SEC = 600   # 자동 확인 주기(초)
_LAST_CHECK = [0.0]


def ensure_headless():
    """자동 정리(OneDrive 감시 · AI 리포트)를 가볍게 (사용자 요청 11-12: 헤드리스를 계속 켜 두지 말 것).
    HXAR 창도 (사용자가 직접 켠) 헤드리스도 없으면 CHECK_SEC마다 '한 번 확인'(HXAR.pyw --once)을 잠깐 띄운다.
    새 파일이 없으면 몇 초 만에 끝나고, 있으면 정리 + 리포트를 쓰고 끝난다. 계속 떠 있는 프로세스는 없다."""
    try:
        if app.app_window() or app.headless_state() or time.time() - _LAST_CHECK[0] < CHECK_SEC:
            return False
        _LAST_CHECK[0] = time.time()
        app.once_launch()
        return True
    except Exception:
        app.log_error()
    return False


EB_ALERT_PCT = 50   # 에너지 밸런스가 이 값(%) 미만인 새 run은 텔레그램 알림 (사용자 11-11)
EB_SEEN = PROG / '_진단' / 'eb_alerted.json'


def eb_alert():
    """hx_data.js의 run 중 EB < 50 %이고 아직 알리지 않은 것 → 🔴 알림. 처음 실행 때는 지금 있는 run을 알린 것으로 친다."""
    try:
        txt = (PROG / 'hx_data.js').read_text(encoding='utf-8')
        d = json.loads(txt[txt.index('{'):txt.rindex('}') + 1])
        runs = list(d.get('runs', [])) + list(d.get('시도runs', []))
        first = not EB_SEEN.exists()
        seen = set() if first else set(json.loads(EB_SEEN.read_text(encoding='utf-8')))
        for r in runs:
            rid, eb = r.get('run_id'), r.get('EB')
            if rid is None or eb is None or eb >= EB_ALERT_PCT or rid in seen:
                continue
            seen.add(rid)
            if not first:
                case = str(r.get('케이스', '')).replace(' 바이패스', '')
                setting = '바이패스' if '바이패스' in str(r.get('케이스', '')) else '측면 유입'
                tg(chr(10).join([f"🔴 EB {eb:.1f} % · 50 % 미만",
                                 f"케이스: {r.get('HX', '')} {case} ({setting})",
                                 f"시도: {r.get('시도', 1)}번째 시도 · 풍량 {float(r.get('목표CMM') or 0):.1f} CMM",
                                 f"run {rid} · {str(r.get('시작', ''))[5:16]}",
                                 f"비고: {r.get('비고') or '-'}"]), 'data')
        EB_SEEN.write_text(json.dumps(sorted(seen)), encoding='utf-8')
    except Exception:
        app.log_error()


def keep_headless():
    time.sleep(5)
    st, last = PROG / '_진단' / '상태.json', None
    try:
        last = st.stat().st_mtime
    except OSError:
        pass
    while True:
        ensure_headless()
        auto_lock_check()

        try:  # 자동 정리 결과가 바뀌면 알림: 새 데이터 정리 · 확인 필요
            m = st.stat().st_mtime
            if last is not None and m != last:
                d = json.loads(st.read_text(encoding='utf-8'))
                bad = [i for i in d.get('issues', []) if not i.get('정보')]
                if d.get('정리') or d.get('OneDrive'):
                    tg(f"📥 새 데이터 · OneDrive {d.get('OneDrive', 0)}개 받음 · {d.get('정리', 0)} run 정리", 'data')
                # 같은 '확인 필요' 목록이면 다시 보내지 않음 (10분마다 같은 알림 반복, 2026-11-19)
                sigf = PROG / '_진단' / 'tg_확인필요.txt'
                sig = chr(10).join(sorted(str(i.get('내용', '')) for i in bad))
                try:
                    old_sig = sigf.read_text(encoding='utf-8')
                except OSError:
                    old_sig = None
                if bad and sig != old_sig:
                    tg(f"🟡 확인 필요 {len(bad)}건 · " + '; '.join(str(i.get('내용', ''))[:60] for i in bad[:2]), 'data')
                if sig != old_sig:
                    sigf.write_text(sig, encoding='utf-8')
                eb_alert()
            last = m
        except Exception:
            pass
        time.sleep(30)


CLOSED_FLAG = WEB / 'users_off'   # 있으면 사용자 접속 끔(점검 중). 폰 관리자 페이지에서 켜고 끈다
CLOSED_PAGE = """<!doctype html><html lang="ko"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>HXAR 점검 중</title></head><body style="margin:0;min-height:100vh;display:grid;place-items:center;background:#09080D;color:#ECEAF3;
font:16px/1.6 -apple-system,'Noto Sans KR','Malgun Gothic',sans-serif;text-align:center;padding:16px">
<div><div style="font-size:22px;margin-bottom:6px">HXAR 점검 중</div><div style="color:#A7A2B8">지금은 접속할 수 없습니다. 잠시 뒤 다시 열어 주세요.</div></div></body></html>"""


CLOSED_PAGE = CLOSED_PAGE.replace('지금은 접속할 수 없습니다. 잠시 뒤 다시 열어 주세요.</div></div>', '''지금은 접속할 수 없습니다.</div>
<form method="post" action="request" style="margin-top:18px"><input name="n" maxlength="20" placeholder="이름" required
style="font:inherit;padding:9px 12px;border-radius:8px;border:1px solid #2A2638;background:#0E0C14;color:#ECEAF3">
<button style="font:inherit;padding:9px 14px;border-radius:8px;border:1px solid #4B3E86;background:#2B2250;color:#E6DFFF">관리자에게 열어 달라고 요청</button></form>
<div style="color:#A7A2B8;font-size:13px;margin-top:10px">__MSG__</div></div>''')
AUTO_LOCK_SEC = 3 * 3600   # 이만큼 아무도 접속해 있지 않으면 자동 잠금 (사용자 요청 11-11)
LAST_ACTIVE = [time.time()]
_GUESTS = {}           # 게스트 표 → {name, salt, h, exp, tries, where}
_REQS = []             # 게스트 · 접속 요청 시각 (스팸 막기)
FAIL_WIN, FAIL_PLACE, FAIL_ALL = 600, 5, 20   # 로그인 실패: 10분 안에 같은 곳 5번 · 전체 20번이면 잠김
SETTINGS = WEB / 'settings.json'   # 서버 창에서 바꾸는 설정 (재시작 없이 바로 적용, 켤 때 읽음)
DEFAULTS = dict(auto_lock_hours=3, session_min=45)


def hours_text(h):
    m = int(round(h * 60))
    return ((f'{m // 60}시간' if m >= 60 else '') + (f' {m % 60}분' if m % 60 else '')).strip()


def settings():
    h = AUTO_LOCK_SEC / 3600
    return dict(auto_lock_hours=h if h % 1 else int(h), session_min=auth.SESSION_SEC // 60)


def apply_settings(s):
    """설정을 바로 적용: 자동 잠금은 다음 확인부터, 세션 시간은 그 뒤 로그인부터 (알림 종류는 hxar_notify가 파일에서 읽음)."""
    global AUTO_LOCK_SEC
    AUTO_LOCK_SEC = int(float(s.get('auto_lock_hours', DEFAULTS['auto_lock_hours'])) * 3600)
    auth.SESSION_SEC = int(s.get('session_min', DEFAULTS['session_min'])) * 60


def load_settings():
    try:
        s = json.loads(SETTINGS.read_text(encoding='utf-8'))
        ok, _ = check_settings(s)
        return s if ok else {}
    except Exception:
        return {}   # 파일이 없거나 깨짐 = 기본값 (3시간 · 45분 · 알림 모두 켬)


def check_settings(b):
    """서버 창이 보낸 값 검사. (통과, 이유)."""
    if not isinstance(b, dict):
        return False, '설정 형식이 맞지 않습니다'
    if 'auto_lock_hours' in b:
        v = b['auto_lock_hours']
        if isinstance(v, bool) or not isinstance(v, (int, float)) or not (v == 0 or 0.5 <= v <= 24):
            return False, '자동 잠금은 0(안 함) 또는 0.5 – 24시간으로 넣어 주세요'
    if 'session_min' in b:
        v = b['session_min']
        if isinstance(v, bool) or not isinstance(v, (int, float)) or v != int(v) or not 10 <= v <= 240:
            return False, '로그인 유지 시간은 10 – 240분(정수)으로 넣어 주세요'
    if 'kinds' in b:
        k = b['kinds']
        if not isinstance(k, dict) or any(x not in hxar_notify.KINDS or not isinstance(v, bool) for x, v in k.items()):
            return False, '알림 종류가 맞지 않습니다'
    return True, ''


def save_settings(b):
    """검사 → 파일에 저장 → 바로 적용. (통과, 이유)."""
    ok, why = check_settings(b)
    if not ok:
        return False, why
    if not any(k in b for k in ('auto_lock_hours', 'session_min', 'kinds')):
        return False, '바꿀 설정이 없습니다'
    s = dict(settings(), kinds=hxar_notify.kinds())
    for k in ('auto_lock_hours', 'session_min'):
        if k in b:
            s[k] = int(b[k]) if k == 'session_min' else b[k]
    s['kinds'].update(b.get('kinds') or {})
    WEB.mkdir(exist_ok=True)
    tmp = SETTINGS.with_suffix('.tmp')
    tmp.write_text(json.dumps(s, ensure_ascii=False, indent=1), encoding='utf-8')
    tmp.replace(SETTINGS)
    apply_settings(s)
    return True, ''


def auto_lock_check():
    """아무도 접속해 있지 않은 채 AUTO_LOCK_SEC가 지나면 자동 잠금 (접속 요청 화면만 보임). 0이면 자동 잠금 안 함."""
    try:
        if auth.live_sessions():
            LAST_ACTIVE[0] = time.time()
        elif AUTO_LOCK_SEC and not users_closed() and time.time() - LAST_ACTIVE[0] > AUTO_LOCK_SEC:
            WEB.mkdir(exist_ok=True)
            CLOSED_FLAG.write_text('auto ' + time.strftime('%Y-%m-%d %H:%M:%S'), encoding='utf-8')
            tg(f'🔒 {hours_text(AUTO_LOCK_SEC / 3600)} 동안 접속이 없어 HXAR을 자동 잠금 · 접속 요청이 오면 폰 관리자에서 「HXAR 서버 켜기」', 'lock')
            return True
    except Exception:
        pass
    return False


def lock_state():
    try:
        t = CLOSED_FLAG.read_text(encoding='utf-8').strip()
    except OSError:
        t = None
    on = t is not None
    idle = 0 if auth.live_sessions() else int(time.time() - LAST_ACTIVE[0])
    return dict(on=on, auto=bool(on and t.startswith('auto')), since=(t or '').replace('auto', '', 1).strip() if on else '',
                idle_sec=idle, auto_lock_sec=int(AUTO_LOCK_SEC))


def lockouts():
    """로그인 실패 현황 (지금 10분 창 안에 1번 이상 실패한 곳만)."""
    now = time.time()
    places = []
    for w, v in list(FAILS.items()):
        v = sorted(t for t in list(v) if now - t < FAIL_WIN)
        if not v:
            continue
        blocked = len(v) >= FAIL_PLACE   # 잠겼으면 풀릴 때까지, 아니면 기록이 모두 사라질 때까지
        left = FAIL_WIN - (now - (v[-FAIL_PLACE] if blocked else v[-1]))
        places.append(dict(where=w, fails=len(v), limit=FAIL_PLACE, left_sec=max(0, int(left)), blocked=blocked))
    a = sorted(t for t in list(ALL_FAILS) if now - t < FAIL_WIN)
    ab = len(a) >= FAIL_ALL
    left = (FAIL_WIN - (now - (a[-FAIL_ALL] if ab else a[-1]))) if a else 0
    return dict(places=places, all=dict(fails=len(a), limit=FAIL_ALL, left_sec=max(0, int(left)), blocked=ab))


def unblock(w=''):
    """로그인 실패 기록 지우기: w가 있으면 그곳만, 없으면 모두(전체 기록 포함). 지운 수."""
    if w:
        return int(bool(FAILS.pop(w, None)))
    n = sum(1 for v in list(FAILS.values()) if v) + int(bool(ALL_FAILS))
    FAILS.clear()
    ALL_FAILS.clear()
    return n


def guests_pending():
    now = time.time()
    return [dict(name=g['name'], where=g['where'], left_sec=int(g['exp'] - now)) for g in list(_GUESTS.values()) if g['exp'] > now]


def guest_cancel(name):
    ks = [k for k, g in list(_GUESTS.items()) if name and g['name'] == name]
    for k in ks:
        _GUESTS.pop(k, None)
    return bool(ks)


def overview():
    """서버 창 '관리' 한 번에 보기 (GET /admin/overview)."""
    ns = hxar_notify.state()
    return dict(v=2, lock=lock_state(), sessions=auth.live_sessions(kind=True), guests_pending=guests_pending(), lockouts=lockouts(),
                notify=dict(off=hxar_notify.OFF.exists(), last_ok=ns['last_ok'], last_err=ns['last_err'], kinds=hxar_notify.kinds()),
                settings=settings(), kinds_label=dict(hxar_notify.KINDS))


apply_settings(load_settings())   # 켤 때 설정 파일 읽기 (없으면 기본값)


def req_ok(where):
    """요청은 같은 곳 10분에 3번, 전체 1시간에 10번까지."""
    now = time.time()
    _REQS[:] = [x for x in _REQS if now - x[1] < 3600]
    return sum(1 for w, t in _REQS if w == where and now - t < 600) < 3 and len(_REQS) < 10


def clean_name(n):
    n = ''.join(ch for ch in (n or '').strip() if ch.isalnum() or ch in ' ._-')[:20].strip()
    return n


GUEST_HEAD = None  # LOGIN_PAGE에서 만듦 (아래 guest_page)


def users_closed():
    return CLOSED_FLAG.exists()


def set_users_closed(off):
    if off:
        WEB.mkdir(exist_ok=True)
        CLOSED_FLAG.write_text(time.strftime('%Y-%m-%d %H:%M:%S'), encoding='utf-8')
        n = auth.kick_all()
        tg(f'⛔ HXAR 사용자 접속 끔 (점검 중) · 접속 {n}곳 끊음', 'lock')
        return n
    CLOSED_FLAG.unlink(missing_ok=True)
    LAST_ACTIVE[0] = time.time()
    tg('🟢 HXAR 사용자 접속 켬', 'lock')
    return 0


ADMIN_ENV = dict(users_closed=users_closed, set_users_closed=set_users_closed, dns=tailscale_self()[1], ensure_headless=ensure_headless, login_of=login_of, owner=owner, run_ts=run_ts, PROG=PROG, WEB_LOG=WEB_LOG, PORT=PORT, in_tailnet=in_tailnet, log_login=log_login,
                 device_of=device_of, app=app, app_window=app_window)


class H(BaseHTTPRequestHandler):
    server_version = 'HXAR'
    sys_version = ''
    timeout = 30   # 느리게 보내며 연결을 붙잡는 요청은 30초 뒤 끊는다

    def log_message(self, format, *args):  # noqa: A002 (기본 서명 그대로)
        pass

    def send(self, code, body, ctype='text/plain; charset=utf-8', extra=None, cache='no-store', gz=None):
        """전송 최적화(11-18): 브라우저가 gzip을 받으면 1 KB 넘는 글자 응답을 압축(9 MB → 3 MB).
        gz = 미리 압축해 둔 바이트(같은 파일을 매번 다시 압축하지 않게). cache = Cache-Control 값."""
        if isinstance(body, str):
            body = body.encode('utf-8')
        extra = dict(extra or {})
        textual = ctype.startswith(('text/', 'application/json'))
        if textual and len(body) > 1024 and 'gzip' in (self.headers.get('Accept-Encoding') or '').lower():
            body = gz if gz is not None else gzip.compress(body, 6)
            extra['Content-Encoding'] = 'gzip'
        if textual:
            extra['Vary'] = 'Accept-Encoding'
        self.send_response(code)
        self.send_header('Content-Type', ctype)
        self.send_header('Content-Length', str(len(body)))
        self.send_header('Cache-Control', cache)
        self.send_header('X-Robots-Tag', 'noindex, nofollow')
        self.send_header('X-Content-Type-Options', 'nosniff')
        self.send_header('X-Frame-Options', 'DENY')                       # 다른 사이트 안에 넣어 속이기 막기
        self.send_header('Content-Security-Policy', "frame-ancestors 'none'; base-uri 'none'; form-action 'self'")
        self.send_header('Referrer-Policy', 'no-referrer')
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        if self.command != 'HEAD':
            self.wfile.write(body)

    def static(self, f, ctype):
        """크고 거의 안 바뀌는 파일: ETag가 같으면 304(본문 없음). 로그인 확인은 부르기 전에 끝남.
        private = 중간 서버는 저장하지 않음, no-cache = 쓸 때마다 서버에 바뀌었는지 물어봄."""
        st = f.stat()
        tag = f'"{st.st_mtime_ns:x}-{st.st_size:x}"'
        hdr = {'ETag': tag}
        if tag in [t.strip() for t in (self.headers.get('If-None-Match') or '').split(',')]:
            self.send_response(304)
            self.send_header('ETag', tag)
            self.send_header('Cache-Control', 'private, no-cache')
            self.send_header('Vary', 'Accept-Encoding')
            self.end_headers()
            return
        body = f.read_bytes()
        key = (f.name, tag)
        if key not in GZ_CACHE:
            for k in [k for k in GZ_CACHE if k[0] == f.name]:
                del GZ_CACHE[k]
            GZ_CACHE[key] = gzip.compress(body, 6)
        return self.send(200, body, ctype, hdr, cache='private, no-cache', gz=GZ_CACHE[key])

    def qp(self, k):
        return urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query).get(k, [''])[0][:64]

    def admin(self, path):
        """서버 창 전용 관리 API: 이 PC 안(127.0.0.1)에서, Funnel을 거치지 않고(X-Forwarded-For 없음), 관리 키가 맞을 때만."""
        ok = (ipaddress.ip_address(self.client_address[0]).is_loopback and not self.headers.get('X-Forwarded-For')
              and hmac.compare_digest(self.headers.get('X-HXAR-Admin') or '', admin_key()))
        if not ok:
            return self.send(404, '없음')
        if path == '/admin/sessions':
            return self.send(200, json.dumps(auth.live_sessions(), ensure_ascii=False), 'application/json; charset=utf-8')
        if path == '/admin/kick' and self.command == 'POST':
            return self.send(200, str(auth.kick(self.qp('u'))))
        if path == '/admin/kick_all' and self.command == 'POST':
            return self.send(200, str(auth.kick_all()))
        J = lambda d: self.send(200, json.dumps(d, ensure_ascii=False), 'application/json; charset=utf-8')
        post = self.command == 'POST'
        if path == '/admin/overview':
            return J(overview())
        if path == '/admin/known':
            return J(auth.known_logins())
        if not post:
            return self.send(404, '없음')
        if path == '/admin/lock':   # 사용자 접속 끔(1) · 켬(0). 공개 링크(Funnel)는 건드리지 않음
            on = self.qp('on')
            if on not in ('0', '1'):
                return J(dict(ok=False, err='on=1 또는 on=0'))
            n = set_users_closed(on == '1') if (on == '1') != users_closed() else 0   # 이미 그 상태면 그대로 (잠근 시각 유지)
            return J(dict(ok=True, n=n, lock=lock_state()))
        if path == '/admin/unblock':
            return J(dict(ok=True, n=unblock(self.qp('w').strip())))
        if path == '/admin/guest_cancel':
            return J(dict(ok=guest_cancel(self.qp('n').strip())))
        if path == '/admin/notify_test':
            if not NOTIFY:
                return J(dict(ok=False, err='시험 서버: 보내지 않음'))
            ok, err = hxar_notify.send_test()
            return J(dict(ok=ok, err=err))
        if path == '/admin/known_reset':
            auth.known_reset(self.qp('u').strip() or None)
            return J(dict(ok=True))
        if path == '/admin/settings':
            try:
                n = max(0, min(int(self.headers.get('Content-Length') or 0), 4096))
                b = json.loads(self.rfile.read(n).decode('utf-8') or '{}')
            except Exception:
                return J(dict(ok=False, err='설정 형식이 맞지 않습니다 (JSON)'))
            ok, why = save_settings(b)
            if not ok:
                return J(dict(ok=False, err=why))   # 잘못된 값도 200 + ok:false (서버 창이 이유를 읽게)
            return J(dict(ok=True, settings=settings(), kinds=hxar_notify.kinds()))
        return self.send(404, '없음')

    def is_admin_web(self):
        u = auth.session_user(self.cookie(SESS))
        return bool(u and u.get('admin'))

    def closed(self, path):
        """잠금 중: '점검 중' + 접속 요청 칸. 요청하면 관리자 텔레그램으로."""
        msg = ''
        if path == '/request' and self.command == 'POST' and self.reachable():
            name, w = clean_name(self.form().get('n', [''])[0]), self.where()
            if not name:
                msg = '이름을 적어 주세요'
            elif not req_ok(w):
                msg = '요청이 너무 많습니다. 잠시 뒤 다시 해 주세요'
            else:
                _REQS.append((w, time.time()))
                tg(f"🙋 HXAR 접속 요청 · {name} · {device_of(self.headers.get('User-Agent'))} · {w}" + chr(10)
                   + '열어 주려면 폰 관리자에서 「HXAR 서버 켜기」', 'request')
                msg = '요청했습니다. 관리자가 열면 다시 들어와 주세요'
        return self.send(503, CLOSED_PAGE.replace('__MSG__', html_esc(msg)), 'text/html; charset=utf-8')

    def guest_page(self, step, err='', tok='', name=''):
        head = LOGIN_PAGE.split('<form')[0]
        if step == 1:
            body = f'''<form method="post" action="guest" autocomplete="off"><h1>게스트</h1><p>이름을 적고 요청하면 관리자에게 인증번호가 갑니다</p>
  <label for="n">이름</label><input id="n" name="n" maxlength="20" required autofocus>
  <button type="submit">인증번호 요청</button><div class="err">{html_esc(err)}</div>
  <p style="margin:14px 0 0;text-align:center"><a href="login" style="color:#A7A2B8">돌아가기</a></p></form></body></html>'''
        else:
            body = f'''<form method="post" action="guest2" autocomplete="off" onsubmit="sessionStorage.setItem('hxar_tab', '1')"><h1>게스트 · {html_esc(name)}</h1>
  <p>관리자에게 받은 4자리 인증번호를 넣어 주세요 (5분 안에)</p><input type="hidden" name="t" value="{html_esc(tok)}">
  <label for="c">인증번호</label><input id="c" name="c" inputmode="numeric" maxlength="4" required autofocus>
  <button type="submit">들어가기</button><div class="err">{html_esc(err)}</div>
  <p style="margin:14px 0 0;text-align:center"><a href="guest" style="color:#A7A2B8">처음부터</a></p></form></body></html>'''
        return self.send(200 if not err else 401, head + body, 'text/html; charset=utf-8')

    def guest_post(self, path):
        import hashlib
        f, w, now = self.form(), self.where(), time.time()
        if self.locked():
            return self.guest_page(1, '여러 번 틀려 10분간 잠겼습니다')
        if path == '/guest':
            name = clean_name(f.get('n', [''])[0])
            if not name:
                return self.guest_page(1, '이름을 적어 주세요')
            if not req_ok(w):
                return self.guest_page(1, '요청이 너무 많습니다. 잠시 뒤 다시 해 주세요')
            _REQS.append((w, now))
            code, salt, tok = f'{secrets.randbelow(10000):04d}', secrets.token_bytes(16), secrets.token_urlsafe(24)
            for k in [k for k, v in _GUESTS.items() if v['exp'] < now]:
                _GUESTS.pop(k, None)
            _GUESTS[tok] = dict(name=name, salt=salt, h=hashlib.sha256(salt + code.encode()).hexdigest(), exp=now + 300, tries=3, where=w)
            ok = hxar_notify.send_auth(f"👤 HXAR 게스트 로그인 요청 · {name} · {device_of(self.headers.get('User-Agent'))} · {w}" + chr(10)
                                       + f'인증번호: {code} (5분) · 들여보내려면 이 번호를 게스트에게 알려 주세요' + chr(10)
                                       + '모르는 요청이면 알려 주지 말고 무시하세요.') if NOTIFY else True
            if not NOTIFY:  # 시험 서버(HXAR_WEBDIR)만: 알림 대신 시험 폴더에 번호를 남김
                (WEB / 'guest_code_test.txt').write_text(code, encoding='utf-8')
            if not ok:
                _GUESTS.pop(tok, None)
                return self.guest_page(1, '관리자에게 알리지 못했습니다. 잠시 뒤 다시 해 주세요')
            return self.guest_page(2, tok=tok, name=name)
        tok = f.get('t', [''])[0]
        g = _GUESTS.get(tok)
        if not g or g['exp'] < now or g['where'] != w:
            _GUESTS.pop(tok, None)
            return self.guest_page(1, '시간이 지났습니다. 처음부터 다시 요청해 주세요')
        if not secrets.compare_digest(hashlib.sha256(g['salt'] + f.get('c', [''])[0].strip().encode()).hexdigest(), g['h']):
            g['tries'] -= 1
            self.fail()
            log_login(False, self.src(), self.headers.get('User-Agent'), '게스트 · ' + g['name'], '게스트 인증번호 틀림')
            if g['tries'] <= 0:
                _GUESTS.pop(tok, None)
                return self.guest_page(1, '3번 틀렸습니다. 처음부터 다시 요청해 주세요')
            return self.guest_page(2, f"인증번호가 맞지 않습니다 (남은 기회 {g['tries']}번)", tok, g['name'])
        _GUESTS.pop(tok, None)
        log_login(True, self.src(), self.headers.get('User-Agent'), '게스트 · ' + g['name'], '게스트')
        return self.send(303, '', extra={'Location': '/?hi=1', 'Set-Cookie': self.session_cookie(
            auth.new_guest_session(g['name'], self.src(), device_of(self.headers.get('User-Agent'))))})

    def watch_login(self, uid):
        """처음 보는 기기 · 위치로 로그인하면 텔레그램 경고 (계정마다 기억)."""
        try:
            ua = self.headers.get('User-Agent') or ''
            fp = device_of(ua) + ' · ' + next((b for b in ('Edg', 'Whale', 'SamsungBrowser', 'Chrome', 'Firefox', 'Safari') if b in ua), '기타')
            ip = self.where()
            nd, nn = auth.seen_login(uid, fp, ip)
            if nd or nn:
                tg(f"⚠️ {uid} · " + ' · '.join(x for x, y in (('처음 보는 기기 ' + fp, nd), ('새 위치 ' + ip, nn)) if y), 'newdev')
        except Exception:
            pass

    def cookie(self, name):
        for part in (self.headers.get('Cookie') or '').split(';'):
            n, _, v = part.strip().partition('=')
            if n == name:
                return v
        return ''

    def is_owner(self):
        ip = self.client_address[0]
        return in_tailnet(ip) and bool(owner()) and login_of(ip) == owner()

    def reachable(self):
        """테일넷 기기 또는 Funnel(이 PC의 tailscaled → 127.0.0.1)로 들어온 것만 받는다."""
        ip = self.client_address[0]
        return in_tailnet(ip) or ipaddress.ip_address(ip).is_loopback

    def access(self, pid=None):
        """'full' = 새로고침 가능, 'ro' = 보기 전용, None = 로그인 필요.
        계정 권한이 'ro'면 어디서든 보기 전용. 그 밖에는 내 계정 Tailscale 기기는 full, 공유 계정 · 공개 링크는 GUEST.
        pid = 살아 있음 신호를 보낸 페이지 번호 (창 닫힘 판단용)."""
        c = self.cookie(SESS)
        if not self.reachable() or not auth.session_ok(c, pid=pid):
            return None
        u = auth.session_user(c)
        if not u:
            return None
        if u['perm'] == 'ro':
            return 'ro'
        return 'full' if self.is_owner() else GUEST

    def where(self):
        """로그인 실패를 세는 접속지. 공개 링크는 Funnel(tailscaled)이 X-Forwarded-For 맨 끝에 붙인 실제 주소를 쓴다.
        맨 앞 값은 접속한 쪽이 마음대로 넣을 수 있어 쓰지 않는다. 테일넷 기기는 연결 주소 그대로."""
        ip = self.client_address[0]
        if ipaddress.ip_address(ip).is_loopback:
            xff = [x.strip() for x in (self.headers.get('X-Forwarded-For') or '').split(',') if x.strip()]
            return xff[-1] if xff else ip
        return ip

    def locked(self):
        now = time.time()
        k = self.where()
        for o in [o for o, v in FAILS.items() if not v or now - v[-1] > 600]:  # 오래된 기록 정리
            FAILS.pop(o, None)
        FAILS[k] = [t for t in FAILS.get(k, []) if now - t < 600]
        ALL_FAILS[:] = [t for t in ALL_FAILS if now - t < 600]
        return len(FAILS[k]) >= 5 or len(ALL_FAILS) >= 20

    def src(self):
        ip = self.client_address[0]
        return (login_of(ip) or ip) if in_tailnet(ip) else ('공개 링크 · ' + self.where())

    def form(self):
        try:
            n = max(0, min(int(self.headers.get('Content-Length') or 0), 4096))
        except ValueError:
            n = 0
        return urllib.parse.parse_qs(self.rfile.read(n).decode('utf-8', 'ignore'))

    def fail(self):
        w = self.where()
        FAILS.setdefault(w, []).append(time.time())
        ALL_FAILS.append(time.time())
        n = len(FAILS[w])
        if n == 1:
            tg(f'⚠️ 로그인 실패 · {w}', 'fail')
        elif n == 5:
            tg(f'🚫 같은 곳에서 5번 실패 → 10분 잠김 · {w}', 'fail')
        if len(ALL_FAILS) == 20:
            tg('🚫 전체 로그인 실패 20번 → 모든 로그인 10분 잠김 (공격 의심)', 'fail')
        time.sleep(0.8)

    def login2_page(self, uid, tok, err='', code=200):
        page = LOGIN2_PAGE.replace('__ID__', html_esc(uid)).replace('__T__', html_esc(tok)).replace('__ERR__', err)
        self.send(code, page, 'text/html; charset=utf-8')

    def login_page(self, err='', code=200):
        if not auth.is_set():
            err = err or '아직 계정이 정해지지 않았습니다. 이 PC의 \'HXAR 서버\' 창에서 아이디 · 비밀번호를 정해 주세요.'
        self.send(code, LOGIN_PAGE.replace('__ERR__', err), 'text/html; charset=utf-8')

    def deny(self):
        path = urllib.parse.urlparse(self.path).path
        if not self.reachable():
            return self.send(403, '없음')
        if path in ('/', '/index.html'):
            return self.send(303, '', extra={'Location': 'login'})
        return self.send(401, '로그인이 필요합니다')

    def session_cookie(self, value, age=None):
        """age 없음 = 브라우저를 닫으면 사라지는 쿠키(자동 로그인 없음). age=0 = 지우기."""
        secure = '' if in_tailnet(self.client_address[0]) else ' Secure;'  # http(테일넷 주소)에서는 Secure 쿠키가 안 붙는다
        keep = '' if age is None else f' Max-Age={age};'
        return f'{SESS}={value};{keep} Path=/; HttpOnly;{secure} SameSite=Strict'

    def do_HEAD(self):
        self.do_GET()

    def do_GET(self):
        u = urllib.parse.urlparse(self.path)
        path = urllib.parse.unquote(u.path)
        if path == '/m' or path.startswith('/m/'):
            return hxar_admin.handle(self, ADMIN_ENV)
        if users_closed() and not path.startswith('/admin/') and path not in ('/app.ico', '/favicon.ico', '/app.png')                 and not self.is_admin_web():  # 관리자 앱에서 연 본 화면은 잠금 중에도 열림
            return self.closed(path)
        if path == '/guest' and self.reachable():
            return self.guest_page(1)
        if path in ('/login', '/login2') and self.reachable():
            return self.send(303, '', extra={'Location': '/'}) if self.access() else \
                (self.send(303, '', extra={'Location': 'login'}) if path == '/login2' else self.login_page())
        if path == '/logout' and self.reachable():
            auth.session_end(self.cookie(SESS))
            return self.send(303, '', extra={'Location': 'login', 'Set-Cookie': self.session_cookie('', 0)})
        if path in ('/app.ico', '/favicon.ico') and self.reachable():
            return self.send(200, (PROG / 'app.ico').read_bytes(), 'image/x-icon')
        if path == '/app.png' and self.reachable():
            return self.send(200, (PROG / 'app.png').read_bytes(), 'image/png')
        if path.startswith('/admin/'):
            return self.admin(path)
        mode = self.access()
        if not mode:
            return self.deny()
        try:
            if path == '/api/links':   # 게스트(코드로 들어온 공개 링크 손님)에게는 연결 버튼을 안 보임 (11-19)
                if (auth.session_user(self.cookie(SESS)) or {}).get('guest'):
                    return self.send(200, '[]', 'application/json; charset=utf-8')
                return self.send(200, json.dumps([{'id': l['id'], 'name': str(l.get('name') or l['id'])[:30],
                                                   'up': LINK_UP.get(l['id'], True)} for l in links()], ensure_ascii=False),
                                 'application/json; charset=utf-8')
            if path.startswith('/go/'):   # 연결 사이트로: 티켓을 붙여 그 사이트 /sso로 (그 사이트가 자체 로그인을 한 번 더 받음)
                l = next((x for x in links() if x['id'] == path[4:]), None)
                u = auth.session_user(self.cookie(SESS))
                if not l or not u or u.get('guest'):   # 게스트는 티켓을 받지 못함
                    return self.send(404, '없음')
                t = make_ticket(l['id'], u.get('id', ''), mode)
                return self.send(303, '', extra={'Location': l['url'].rstrip('/') + '/sso?t=' + t})
            if path in ('/', '/index.html'):
                page = HTML.read_text(encoding='utf-8')
                ro = mode == 'ro'
                shim = SHIM.replace('__RO__', 'true' if ro else 'false').replace('__RO_CSS__', RO_CSS if ro else '') \
                    .replace('__LOGIN__', 'true').replace('__EDIT__', 'true' if can_edit(self.cookie(SESS)) else 'false')
                i = page.find('<script')
                page = page[:i] + shim + page[i:] if i >= 0 else shim + page
                if 'hi=1' in (u.query or ''):   # 방금 로그인: 환영 화면 1초 뒤 본 화면으로 (새로고침하면 안 뜸)
                    who = (auth.session_user(self.cookie(SESS)) or {}).get('id', '')
                    b = page.find('<body')   # 화면 첫 요소 바로 앞 (이 HTML은 <body> 태그 없이 <header>부터 시작)
                    b = page.find('>', b) + 1 if b >= 0 else page.find('<header')
                    b = b if b > 0 else len(page)
                    page = page[:b] + HELLO.replace('__NAME__', html_esc(who)) + page[b:]
                return self.send(200, page, 'text/html; charset=utf-8')
            if path in STATIC:   # 3D 풍동 트윈 좌표 (풍동 · 프레임 · 냉매 루프, 단순화 HX는 화면에서 만듦)
                return self.static(PROG / path[1:], 'text/javascript; charset=utf-8')
            if path == '/hx_side.js':   # 물측 사용 여부 (서버 관리창 설정, 11-17). 없으면 빈 파일 = 물측 끔
                f = PROG / 'hx_side.js'
                return self.send(200, f.read_bytes() if f.exists() else b'', 'text/javascript; charset=utf-8')
            if path == '/hx_data.js':
                return self.send(200, (PROG / 'hx_data.js').read_bytes(), 'text/javascript; charset=utf-8')
            if path in ('/app.ico', '/favicon.ico'):
                return self.send(200, (PROG / 'app.ico').read_bytes(), 'image/x-icon')
            if path == '/api/diag_status':
                return self.send(200, app.Api().diag_status(), 'application/json; charset=utf-8')
            if path == '/api/data_version':
                try:
                    v = str((PROG / 'hx_data.js').stat().st_mtime_ns)
                except OSError:
                    v = ''
                return self.send(200, v)
            if path == '/api/report':
                d = app.DIAGNOSER.last()
                rp = app.DIAG / d['report'] if d.get('report') else app.DIAG / '상태.json'
                return self.send(200, rp.read_text(encoding='utf-8', errors='ignore') if rp.exists() else '진단 기록이 없습니다.')
            if path == '/api/xlsx':
                f = DATA / '실험목록.xlsx'
                return self.send(200, f.read_bytes(), 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
                                 {'Content-Disposition': "attachment; filename*=UTF-8''" + urllib.parse.quote(f.name)})
            self.send(404, '없음')
        except Exception:
            app.log_error()
            self.send(500, '오류')

    def do_POST(self):
        path = urllib.parse.urlparse(self.path).path
        if path == '/m' or path.startswith('/m/'):
            return hxar_admin.handle(self, ADMIN_ENV)
        if users_closed() and not path.startswith('/admin/') and path not in ('/app.ico', '/favicon.ico', '/app.png')                 and not self.is_admin_web():  # 관리자 앱에서 연 본 화면은 잠금 중에도 열림
            return self.closed(path)
        if path in ('/guest', '/guest2') and self.reachable():
            return self.guest_post(path)
        if path == '/login' and self.reachable():
            if self.locked():
                return self.login_page('로그인을 여러 번 틀려 10분간 잠겼습니다. 잠시 뒤 다시 해 주세요.', 429)
            f = self.form()
            uid = f.get('u', [''])[0].strip()
            acct = auth.check(uid, f.get('p', [''])[0]) if auth.is_set() else None
            if acct and auth.needs_pw2(acct):  # 1단계 통과 → 2차 비밀번호 화면
                return self.login2_page(acct['id'], auth.start_step2(acct['id']))
            log_login(bool(acct), self.src(), self.headers.get('User-Agent'), uid)
            if acct:
                FAILS.pop(self.where(), None)
                self.watch_login(acct['id'])
                return self.send(303, '', extra={'Location': '/?hi=1', 'Set-Cookie': self.session_cookie(auth.new_session(acct['id'], self.src(), device_of(self.headers.get('User-Agent'))))})
            self.fail()
            return self.login_page('아이디 또는 비밀번호가 맞지 않습니다.', 401)
        if path == '/login2' and self.reachable():
            if self.locked():
                return self.login_page('로그인을 여러 번 틀려 10분간 잠겼습니다. 잠시 뒤 다시 해 주세요.', 429)
            f = self.form()
            tok = f.get('t', [''])[0]
            uid, left, why = auth.check_step2(tok, f.get('p2', [''])[0])
            if why == 'ok':
                log_login(True, self.src(), self.headers.get('User-Agent'), uid, '2차 비밀번호')
                FAILS.pop(self.where(), None)
                self.watch_login(uid)
                return self.send(303, '', extra={'Location': '/?hi=1', 'Set-Cookie': self.session_cookie(auth.new_session(uid, self.src(), device_of(self.headers.get('User-Agent'))))})
            log_login(False, self.src(), self.headers.get('User-Agent'), uid or '', '2차 비밀번호 틀림')
            self.fail()
            if why == 'bad':
                return self.login2_page(uid, tok, f'2차 비밀번호가 맞지 않습니다. 남은 기회 {left}번.', 401)
            return self.login_page('2차 비밀번호 시간이 지났거나 여러 번 틀렸습니다. 처음부터 다시 로그인해 주세요.', 401)
        if path == '/api/bye' and self.reachable():  # 탭을 닫음 → 5초 뒤 로그아웃
            auth.session_bye(self.cookie(SESS), self.qp('p'))
            return self.send(204, '')
        if path.startswith('/admin/'):
            return self.admin(path)
        mode = self.access(pid=self.qp('p') if path == '/api/hb' else None)
        if not mode:
            return self.deny()
        try:
            if path == '/api/hb':  # 살아 있음 (access가 마감을 늘림). 같은 계정 로그인 수를 함께 알려 준다
                return self.send(200, '{"n":%d,"can_edit":%s}' % (auth.devices(self.cookie(SESS)), 'true' if can_edit(self.cookie(SESS)) else 'false'), 'application/json')
            if path == '/api/report_refresh':   # AI 리포트 다시 쓰기 (전체 기능 계정만)
                if mode != 'full':
                    return self.send(403, '보기 전용입니다.')
                return self.send(200, app.report_maybe(force=True))
            if path == '/api/refresh':
                if mode != 'full':
                    return self.send(403, '공개 링크는 보기 전용입니다.')
                return self.send(200, app.Api().refresh(), 'application/json; charset=utf-8')
            if path == '/api/mark_seen':
                return self.send(200, app.Api().mark_seen() if mode == 'full' else 'ok')
            if path == '/api/ref_limits':   # 냉매측 허용 범위 저장: 로그인한 비게스트 계정만 (게스트 · 보기 전용 = 403)
                c = self.cookie(SESS)
                if not can_edit(c):
                    return self.send(403, '게스트는 바꿀 수 없습니다.')
                if 'application/json' not in (self.headers.get('Content-Type') or ''):
                    return self.send(415, 'JSON만 받습니다.')
                try:
                    n = int(self.headers.get('Content-Length') or 0)
                except ValueError:
                    n = -1
                if not 0 < n <= 2048:
                    return self.send(413, '요청이 너무 큽니다.')
                try:
                    obj = json.loads(self.rfile.read(n).decode('utf-8'))
                except ValueError:
                    return self.send(400, '형식이 맞지 않습니다.')
                res = app.Api().save_ref_limits(obj, who=auth.session_user(c)['id'])
                return self.send(200 if json.loads(res).get('ok') else 400, res, 'application/json; charset=utf-8')
            self.send(404, '없음')
        except Exception:
            app.log_error()
            self.send(500, '오류')


def urls(port):
    ip = tailscale_ip()
    host, dns = tailscale_self()
    tail = f'http://{host}:{port}  (또는 http://{ip}:{port})' if ip else None
    pub = f'https://{dns}' if dns else None
    return ip, tail, pub


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--port', type=int, default=PORT)
    ap.add_argument('--check', action='store_true', help='주소 · 공개 링크만 보여 주고 끝')
    ap.add_argument('--stop', action='store_true', help='뒤에서 도는 HXAR 웹을 끈다')
    ap.add_argument('--logout-all', action='store_true', help='로그인한 모든 브라우저를 로그아웃시킨다')
    a = ap.parse_args()
    if a.stop:
        try:
            os.kill(int(PIDFILE.read_text()), 9)
            print('껐습니다')
        except Exception as e:
            print('꺼진 상태이거나 끄지 못함:', e)
        return
    if a.logout_all:
        auth.logout_all()
        print('모두 로그아웃시켰습니다')
        return
    ip, tail, pub = urls(a.port)
    live = a.port == PORT and not os.environ.get('HXAR_WEBDIR')   # 실제 서버만 web.txt · web.pid를 쓴다
    if live:
        (WEB / 'web.txt').write_text(f'테일넷: {tail}\n공개 링크: {pub}\n', encoding='utf-8')
    if a.check:
        print('테일넷  :', tail)
        print('공개 링크:', pub, '(Tailscale Funnel이 켜져 있어야 열림, 로그인 필요)')
        acc = auth.accounts()
        print('로그인 계정:', ', '.join(f"{a['id']}({'2차' if a['has2'] else '1차'} · {a['perm']})" for a in acc) or '아직 정하지 않음')
        return
    admin_key()  # 서버 창이 쓸 관리 키를 미리 만든다
    if a.port == PORT and not os.environ.get('HXAR_WEBDIR'):  # 실제 서버만: 공개 링크가 켜져 있으면 헤드리스도 켠다
        threading.Thread(target=keep_headless, daemon=True).start()
        tg('🟢 HXAR 서버 켜짐', 'watchdog')
    servers = [ThreadingHTTPServer(('127.0.0.1', a.port), H)]  # 공개 링크(Funnel)는 여기로 들어온다
    if ip:
        servers.append(ThreadingHTTPServer((ip, a.port), H))  # 테일넷 기기
    WEB.mkdir(exist_ok=True)
    if live:
        PIDFILE.write_text(str(os.getpid()))
    for s in servers[1:]:
        threading.Thread(target=s.serve_forever, daemon=True).start()
    threading.Thread(target=link_watch, daemon=True).start()   # 연결 사이트 켜짐 확인 (없으면 아무것도 안 함)
    servers[0].serve_forever()


if __name__ == '__main__':
    try:
        main()
    except Exception:
        app.log_error()
        raise
