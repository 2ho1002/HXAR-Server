"""HXAR 서버 관리: 다른 컴퓨터 · 모바일에서 링크로 HXAR을 여는 서버(HXAR_web.py)와 공개 링크(Tailscale Funnel)를 관리한다.

화면 (위에서부터)
- 상태: 온라인 = Tailscale 연결 + HXAR 서버 + 공개 링크가 모두 켜져 밖에서 링크가 열리는 상태.
  꺼진 것이 있으면 '모두 켜기' 한 번으로 켠다. 항목마다 ON/OFF 스위치.
- 사용자 접속 (11-16): ON/OFF 하나. 끄면 모두 로그아웃 + 로그인 막힘, 켤 때는 텔레그램 인증번호. 자동 잠금 시각 · 쉰 시간.
- 지금 접속 (11-16): 살아 있는 접속 전부(게스트 · 관리자 포함) · 게스트 요청 · 로그인 실패/잠김, 각각 내보내기 · 취소 · 풀기.
- 링크: 보낼 링크, 복사 · 열어 보기, 모바일로 찍는 QR.
- 접속: 최근 로그인 기록(성공 · 실패, 모바일 · PC, 시각). HXAR_web.py가 _진단\\web_log.json에 남긴다.
  '전체 보기'(필터 · 계정) · '알려진 기기'는 창 안의 전체 화면 패널로 연다.
- 점검 (11-16): 지킴이 · 백업(지금 백업) · 텔레그램(시험 전송) · 오류 기록(보기). 디스크 파일은 바뀐 때만 다시 읽음.
- 운영 설정 (11-16): 자동 잠금 · 로그인 유지 · 알림 종류. 바꾸는 즉시 서버에 저장.
  위 새 카드는 서버의 /admin/overview(3초 캐시)로 그린다. 옛 서버면 '서버를 다시 켜면 보입니다'.
- 데이터: 화면 데이터 갱신 시각 · 케이스 · run 수, 확인 필요, OneDrive 마지막 수신, 자동 감시 주체.
  HXAR 열기 · 데이터 폴더 열기, HXAR 헤드리스 ON/OFF(창 없이 자동 정리 · OneDrive 감시, HXAR 창을 열면 스스로 쉰다).
- 상태 갱신: 파이썬 쪽 스레드가 1초마다 가벼운 것(포트 · 창 · 파일 시각)만 보고, 무거운 것은 따로 늦게
  (로그인 목록 3초, Tailscale 20초, 파일은 바뀐 때만 다시 읽음). 바뀐 것이 있을 때만 화면에 밀어 준다(evaluate_js).
- 설정: 로그인 계정(여러 개 · 계정마다 2차 비밀번호 · 권한), 모두 로그아웃, 윈도우 시작 시 서버 자동 켜기, 창 고정.
- 11-17 새 화면: 개요 · 접속 · 데이터 · 계정 · 점검 · 설정 여섯 탭 (HXAR 서버 관리 시스템 시안 3). 개요 = 점검 6항목 게이지 ·
  가운데 그림(PC · Tailscale · 공개 링크 · 기기) · 24시간 접속 그래프(web_log.json에서 시간별로 셈) · 지금 접속 · 점검 3장.
  창은 테두리 없는 창(신호등 버튼 · 위쪽 막대로 끌기 · 가장자리로 크기 조절). 안 되면 NATIVE_FRAME = True 로 기본 테두리.
실행: 바탕화면 'HXAR 서버' 바로가기 (pythonw "HXAR 서버.pyw")
점검: python "HXAR 서버.pyw" --selftest   (상태만 출력)
"""
import ctypes
import ctypes.wintypes
import hashlib
import hmac
import secrets
import datetime as dt
import json
import os
import re
import socket
import subprocess
import threading
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

PROG = Path(__file__).resolve().parent
DATA = Path(_d.read_text(encoding='utf-8').strip()) if (_d := PROG / 'data_dir.txt').is_file() else PROG.parent   # 데이터 폴더: data_dir.txt에 적힌 곳 (프로그램을 옮긴 뒤 11-19), 없으면 상위 폴더
WEB_PY = PROG / 'HXAR_web.py'
APP_PYW = PROG / 'HXAR.pyw'
ICON = PROG / 'server.ico' if (PROG / 'server.ico').exists() else PROG / 'app.ico'
PORT = 8790
TS = r'C:\Program Files\Tailscale\tailscale.exe'
PYW = Path(sys.executable).with_name('pythonw.exe')
STARTUP = Path(os.environ.get('APPDATA', '')) / 'Microsoft' / 'Windows' / 'Start Menu' / 'Programs' / 'Startup' / 'HXAR 서버 (자동 켜기).lnk'
NOWIN = getattr(subprocess, 'CREATE_NO_WINDOW', 0)
DIAG = PROG / '_진단'
WEB_LOG = DIAG / 'web_log.json'
sys.path.insert(0, str(PROG))
import hxar_auth as auth  # noqa: E402


def run(args, timeout=20):
    try:
        p = subprocess.run(args, capture_output=True, text=True, encoding='utf-8', errors='ignore', timeout=timeout,
                           creationflags=NOWIN)
        return (p.stdout or '') + (p.stderr or '')
    except Exception as e:
        return f'오류: {e}'


_CACHE = {}


def cached(key, sec, fn):
    """같은 값을 sec초 동안 다시 쓴다 (Tailscale 명령은 무거워서)."""
    t, v = _CACHE.get(key, (0, None))
    if time.time() - t > sec:
        v = fn()
        _CACHE[key] = (time.time(), v)
    return v


def ts_info():
    return cached('ts', 20, _ts_info)


def _ts_info():
    try:
        j = json.loads(run([TS, 'status', '--json']))
        s = j.get('Self', {})
        return j.get('BackendState') == 'Running' and bool(s.get('Online')), s.get('DNSName', '').rstrip('.')
    except Exception:
        return False, ''


def server_up():
    """포트에 붙어 보기만 한다 (HTTP 요청 없이, 수 ms)."""
    try:
        with socket.create_connection(('127.0.0.1', PORT), timeout=0.4):
            return True
    except OSError:
        return False


_MEMO = {}


def by_mtime(key, files, fn):
    """files 중 하나라도 바뀌었을 때만 fn()을 다시 부른다 (큰 파일을 매번 읽지 않게)."""
    sig = []
    for f in files:
        try:
            sig.append(f.stat().st_mtime_ns)
        except OSError:
            sig.append(None)
    sig = tuple(sig)
    old = _MEMO.get(key)
    if old and old[0] == sig:
        return old[1]
    v = fn()
    _MEMO[key] = (sig, v)
    return v


def funnel_on(fresh=False):
    if fresh:
        _CACHE.pop('fun', None)
    return cached('fun', 20, _funnel_on)


def _funnel_on():
    out = run([TS, 'funnel', 'status'])
    return 'Funnel on' in out and f'127.0.0.1:{PORT}' in out


def hxar_window():
    """HXAR 창이 떠 있으면 그 창 핸들."""
    try:
        u = ctypes.windll.user32
        u.FindWindowW.restype = ctypes.c_void_p
        return u.FindWindowW(None, 'HXAR') or None
    except Exception:
        return None


def ago(ts):
    s = max(0, int(time.time() - ts))
    return '방금' if s < 60 else f'{s // 60}분 전' if s < 3600 else f'{s // 3600}시간 전' if s < 86400 else f'{s // 86400}일 전'


def data_info():
    return by_mtime('data', [PROG / 'hx_data.js', DIAG / '상태.json', DIAG / 'onedrive.json'], _data_info)


def _data_info():
    """화면 데이터(hx_data.js) · 자동 정리 상태 · OneDrive 수신."""
    out = dict(갱신='', 케이스=0, run=0, 확인필요=0, OneDrive='')
    try:
        f = PROG / 'hx_data.js'
        t = f.read_text(encoding='utf-8')
        j = json.loads(t[t.index('{'):t.rindex('}') + 1])
        out.update(갱신=time.strftime('%m-%d %H:%M', time.localtime(f.stat().st_mtime)), 케이스=len(j.get('cases', [])),
                   run=len(j.get('runs', [])))
    except Exception:
        pass
    try:
        st = json.loads((DIAG / '상태.json').read_text(encoding='utf-8'))
        out['확인필요'] = sum(1 for i in st.get('issues', []) if not i.get('정보'))
    except Exception:
        pass
    try:
        led = json.loads((DIAG / 'onedrive.json').read_text(encoding='utf-8'))
        last = max((v.get('시각', '') for v in led.values() if v.get('결과') == '복사'), default='')
        out['OneDrive'] = last[5:16] if last else ''
    except Exception:
        pass
    return out


def access_log(n=8):
    return by_mtime('log', [WEB_LOG], lambda: _access_log(n))


def _access_log(n):
    try:
        log = json.loads(WEB_LOG.read_text(encoding='utf-8'))
    except Exception:
        return dict(recent=[], today=0, fail_today=0, yday=0)
    today = dt.date.today().isoformat()
    yday = (dt.date.today() - dt.timedelta(days=1)).isoformat()
    rec = [dict(t=x['t'][5:16].replace('T', ' '), ok=x.get('ok'), dev='모바일' if x.get('dev') == '폰' else x.get('dev', ''),
                where=x.get('where', ''), acct=x.get('acct', ''), note=x.get('note', '')) for x in log[-n:][::-1]]
    return dict(recent=rec, today=sum(1 for x in log if x['t'].startswith(today) and x.get('ok')),
                fail_today=sum(1 for x in log if x['t'].startswith(today) and not x.get('ok')),
                yday=sum(1 for x in log if x['t'].startswith(yday) and x.get('ok')))


def _c24_parse():
    """web_log.json → [(시각 초, 종류)] 종류: 0 로그인 · 1 게스트 로그인 · 2 실패. 파일이 바뀐 때만 다시 읽음."""
    try:
        log = json.loads(WEB_LOG.read_text(encoding='utf-8'))
    except Exception:
        return []
    out = []
    for x in log if isinstance(log, list) else []:
        try:
            t = to_epoch(x.get('t'))
            if t:
                out.append((t, 2 if not x.get('ok') else 1 if str(x.get('acct') or '').startswith('게스트') else 0))
        except Exception:
            pass
    return out


_C24 = [None, None]


def chart24():
    """최근 24시간, 한 시간씩 24칸 [로그인, 게스트, 실패] (맨 앞이 23시간 전, 맨 뒤가 지금 시각이 든 시간).
    h0 = 맨 앞 칸이 시작하는 시각(초). 로그가 없어도 0으로 채운 24칸을 준다."""
    rows = by_mtime('c24', [WEB_LOG], _c24_parse)
    h0 = int(dt.datetime.now().replace(minute=0, second=0, microsecond=0).timestamp()) - 23 * 3600
    key = (h0, id(rows))
    if _C24[0] == key:
        return _C24[1]
    b = [[0, 0, 0] for _ in range(24)]
    for t, k in rows:
        i = int((t - h0) // 3600)
        if 0 <= i < 24:
            b[i][k] += 1
    _C24[0], _C24[1] = key, dict(h0=h0, b=b)
    return _C24[1]


ADMIN_KEY = PROG / '_진단' / 'admin_key.txt'


def admin_req(path, post=False, body=None, timeout=3):
    """관리 API 한 번 부르기 → (HTTP 코드, 본문). 연결이 안 되면 (None, ''). body가 있으면 JSON으로 POST."""
    try:
        h = {'X-HXAR-Admin': ADMIN_KEY.read_text(encoding='utf-8').strip()}
        if body is not None:
            data = json.dumps(body, ensure_ascii=False).encode('utf-8')
            h['Content-Type'] = 'application/json; charset=utf-8'
        else:
            data = b'' if post else None
        req = urllib.request.Request(f'http://127.0.0.1:{PORT}{path}', data=data, headers=h,
                                     method='POST' if data is not None else 'GET')
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, r.read().decode('utf-8', 'replace')
    except urllib.error.HTTPError as e:
        try:
            return e.code, e.read().decode('utf-8', 'replace')
        except Exception:
            return e.code, ''
    except Exception:
        return None, ''


def admin(path, post=False, body=None):
    """HXAR 웹 서버의 관리 API. 서버가 꺼져 있거나 거절하면 None."""
    code, t = admin_req(path, post, body)
    return t if code is not None and 200 <= code < 300 else None


def R(ok, msg, **kw):
    """새 동작의 답: 화면은 ok로 성공 · 실패를 그린다 (글자 모양으로 짐작하지 않음)."""
    return dict(ok=bool(ok), msg=msg, **kw)


def call(path, post=True, body=None, timeout=3):
    """관리 동작 → (ok, 답 JSON 또는 글, 실패 문장)."""
    code, t = admin_req(path, post, body, timeout)
    if code is None:
        return False, None, '서버가 답하지 않습니다' if server_up() else '서버가 꺼져 있습니다'
    try:
        j = json.loads(t)
    except Exception:
        j = t.strip()
    if code == 404:
        return False, j, '지금 켜진 서버에는 이 기능이 없습니다 (서버를 다시 켜면 됩니다)'
    err = j.get('err') or j.get('msg') if isinstance(j, dict) else ''
    if not 200 <= code < 300:
        return False, j, (str(err) if err else f'서버가 받지 않았습니다 (HTTP {code})')
    if isinstance(j, dict) and j.get('ok') is False:
        return False, j, str(err or '서버가 받지 않았습니다')
    return True, j, ''


def to_epoch(v):
    """시각 값(초 · 밀리초 · ISO 글자)을 초로. 모르면 None."""
    if isinstance(v, bool) or v is None:
        return None
    if isinstance(v, (int, float)):
        return float(v) / (1000 if v > 1e12 else 1) if v > 0 else None
    try:
        return dt.datetime.fromisoformat(str(v).strip().replace(' ', 'T')[:19]).timestamp()
    except ValueError:
        return None


_STAB = {}


def stab(key, v, tol=2.5):
    """남은 시간 → 끝나는 시각으로 바꾸면 매번 1초쯤 흔들린다. 흔들림이면 전 값을 그대로 써서 괜히 다시 밀지 않는다."""
    if v is None:
        return None
    old = _STAB.get(key)
    if old is not None and abs(old - v) <= tol:
        return old
    _STAB[key] = v = round(v)
    return v


def _sess(x, now):
    """세션 한 줄 → 화면용 (끝나는 시각은 절대 시각, 화면이 스스로 센다)."""
    kind = x.get('kind') or ('guest' if x.get('guest') else 'user')
    return dict(uid=str(x.get('uid', '')), kind=kind, dev='모바일' if x.get('dev') == '폰' else (x.get('dev') or ''),
                where=x.get('where') or '', t0=to_epoch(x.get('t0')), seen=to_epoch(x.get('seen')), tabs=x.get('tabs') or 0,
                exp=stab(('s', x.get('uid'), x.get('t0')), now + float(x.get('left') or 0)))


def overview():
    return cached('ov', 3, _overview)


def _overview():
    """관리 개요 하나로: 잠금 · 지금 접속 · 게스트 요청 · 로그인 잠김 · 알림 · 운영 설정.
    st: ok | old(옛 서버라 없음) | down(서버 꺼짐) | err(서버가 답하지 않음)."""
    if not server_up():
        return dict(st='down')
    code, t = admin_req('/admin/overview')
    now = time.time()
    if code == 404:
        return dict(st='old')
    if code != 200:
        return dict(st='err')
    try:
        j = json.loads(t)
        if not isinstance(j, dict) or int(j.get('v', 0)) < 2:
            return dict(st='old')
        lk = j.get('lock') or {}
        idle = lk.get('idle_sec')
        lock = dict(on=bool(lk.get('on')), auto=bool(lk.get('auto')), since=to_epoch(lk.get('since')),
                    idle_from=stab('idle', now - float(idle)) if isinstance(idle, (int, float)) else None,
                    auto_sec=float(lk.get('auto_lock_sec') or 0))
        lo = j.get('lockouts') or {}
        al = lo.get('all') or {}
        notify = j.get('notify') or {}
        return dict(st='ok', lock=lock, raw=j.get('sessions') or [],
                    sess=[_sess(x, now) for x in j.get('sessions') or []],
                    guests=[dict(name=str(g.get('name', '')), where=g.get('where') or '',
                                 exp=stab(('g', g.get('name')), now + float(g.get('left_sec') or 0))) for g in j.get('guests_pending') or []],
                    places=[dict(where=str(p.get('where', '')), fails=p.get('fails', 0), limit=p.get('limit', 0), blocked=bool(p.get('blocked')),
                                 exp=stab(('p', p.get('where')), now + float(p.get('left_sec') or 0))) for p in lo.get('places') or []],
                    all=dict(fails=al.get('fails', 0), limit=al.get('limit', 0), blocked=bool(al.get('blocked')),
                             exp=stab('all', now + float(al.get('left_sec') or 0))),
                    notify=dict(off=bool(notify.get('off')), last_ok=to_epoch(notify.get('last_ok')),
                                last_err=_err(notify.get('last_err')), kinds={str(k): bool(v) for k, v in (notify.get('kinds') or {}).items()}),
                    set=dict(j.get('settings') or {}), labels={str(k): str(v) for k, v in (j.get('kinds_label') or {}).items()})
    except Exception:
        return dict(st='err')


def _err(e):
    if not isinstance(e, dict):
        return None
    return dict(t=to_epoch(e.get('t')), msg=str(e.get('msg') or ''))


def users():
    return cached('users', 3, _users)


def _users():
    """계정마다 온라인 여부 · 접속 정보 (서버 메모리의 로그인 기준).
    → (계정 목록, 관리 상태 ok|down|err, 옛 서버일 때의 세션 목록)."""
    ov, now, legacy = overview(), time.time(), []
    if ov['st'] == 'ok':
        live, adm = [x for x in ov['raw'] if (x.get('kind') or ('guest' if x.get('guest') else 'user')) == 'user'], 'ok'
    elif ov['st'] == 'down':
        live, adm = [], 'down'
    else:
        raw = admin('/admin/sessions')
        try:
            live, adm = (json.loads(raw), 'ok') if raw else ([], 'err')
        except ValueError:
            live, adm = [], 'err'
        legacy = [_sess(x, now) for x in live]
    out = []
    for a in auth.accounts():
        ss = sorted((x for x in live if x.get('uid') == a['id']), key=lambda x: -x['seen'])
        out.append(dict(a, on=bool(ss), n=len(ss), sess=[dict(dev='모바일' if x['dev'] == '폰' else x['dev'], where=x['where'], tabs=x['tabs'],
                    since=time.strftime('%H:%M', time.localtime(x['t0'])), left=x['left'] // 60,
                    now=now - x['seen'] < 20) for x in ss]))
    return out, adm, legacy


# ── 점검: 지킴이 · 백업 · 텔레그램 · 오류 기록 (디스크에서, 파일이 바뀐 때만 다시 읽음) ──
WD_LAST = DIAG / 'watchdog_last.json'
WD_ERR = DIAG / 'watchdog_error.log'
ERR_LOG = PROG / '오류.log'
BACKUP = Path('C:/Users/Hocheon/OneDrive/2. 연구실/HVAC/HXAR 백업')   # 백업은 OneDrive에만 (사용자 11-17, 로컬 _백업 안 씀)
NOTIFY_STATE = DIAG / 'notify_state.json'
NOTIFY_OFF = DIAG / 'notify_off'
KNOWN = DIAG / 'known_logins.json'


def mtime(f):
    try:
        st = f.stat()
        return st.st_mtime if st.st_size > 0 else None
    except OSError:
        return None


def _wd():
    try:
        j = json.loads(WD_LAST.read_text(encoding='utf-8'))
        return dict(t=to_epoch(j.get('t')), web_up=j.get('web_up'), restarted=bool(j.get('restarted')))
    except Exception:
        return None


def _bk_name_t(name):
    for fmt in ('%y%m%d_%H%M', '%y%m%d'):
        try:
            return dt.datetime.strptime(name, fmt).timestamp()
        except ValueError:
            pass
    return None


_BK_INFO = [None]


def backup_info():
    """가장 새 백업 폴더 {name, t, n}. _백업 폴더나 그 안의 '_백업 정보.txt'가 바뀐 때만 다시 본다."""
    files = [BACKUP] + ([_BK_INFO[0]] if _BK_INFO[0] else [])
    return by_mtime('bk', files, _backup_info)


def _backup_info():
    try:
        ds = [(t, d) for d in BACKUP.iterdir() if d.is_dir() for t in [_bk_name_t(d.name)] if t]
    except OSError:
        return None
    if not ds:
        return None
    t, d = max(ds, key=lambda x: (x[0], x[1].name))
    info = d / '_백업 정보.txt'
    _BK_INFO[0] = info
    n = None
    try:
        txt = info.read_text(encoding='utf-8')
        m =re.search(r'파일\s*(\d+)\s*개', txt)
        n = int(m.group(1)) if m else None
        m = re.search(r'(\d{4}-\d{2}-\d{2} \d{2}:\d{2})', txt)
        t = to_epoch(m.group(1)) or t if m else t
    except OSError:
        pass
    if n is None:
        try:
            n = sum(1 for f in d.iterdir() if f.is_file() and f.name != '_백업 정보.txt')
        except OSError:
            n = 0
    return dict(name=d.name, t=t, n=n)


def _notify_file():
    try:
        j = json.loads(NOTIFY_STATE.read_text(encoding='utf-8'))
        return dict(last_ok=to_epoch(j.get('last_ok')), last_err=_err(j.get('last_err')))
    except Exception:
        return dict(last_ok=None, last_err=None)


def checks(ov):
    tgm = (dict(ov['notify'], src='server') if ov.get('st') == 'ok'
           else dict(by_mtime('ns', [NOTIFY_STATE], _notify_file), off=NOTIFY_OFF.exists(), src='file'))
    tgm = {k: v for k, v in tgm.items() if k != 'kinds'}
    return dict(wd=by_mtime('wd', [WD_LAST], _wd), wd_err=mtime(WD_ERR), bk=backup_info(), tg=tgm, err=mtime(ERR_LOG))


def gauge6(ts, srv, fun, chk, now=None):
    """점검 6항목의 상태: Tailscale · 서버 · 공개 링크 · 지킴이 · 백업 · 텔레그램. 각 'ok' | 'warn' | 'err' | 'off'.
    시각이 지나 바뀌는 것(지킴이 15분 · 백업 2일)도 1초마다 다시 셈하므로 넘는 순간 화면에 밀려 간다."""
    now = now or time.time()
    wd, wde = chk.get('wd'), chk.get('wd_err')
    if wde and (not wd or not wd.get('t') or wde > wd['t']):
        g_wd = 'err'
    elif not wd or not wd.get('t'):
        g_wd = 'warn'
    else:
        g_wd = 'err' if now - wd['t'] > 900 else 'ok'
    bk = chk.get('bk')
    g_bk = 'err' if not bk or now - bk['t'] > 7 * 86400 else 'warn' if now - bk['t'] > 2 * 86400 else 'ok'
    tg = chk.get('tg') or {}
    le, lo = tg.get('last_err'), tg.get('last_ok')
    if tg.get('off'):
        g_tg = 'off'
    elif le and le.get('t') and (not lo or le['t'] > lo):
        g_tg = 'err'
    else:
        g_tg = 'ok' if lo else 'warn'
    return ['ok' if ts else 'err', 'ok' if srv else 'off', 'ok' if fun else 'off', g_wd, g_bk, g_tg]


def _known_file():
    try:
        j = json.loads(KNOWN.read_text(encoding='utf-8'))
        return {str(k): dict(dev=[str(x) for x in (v or {}).get('dev', [])], net=[str(x) for x in (v or {}).get('net', [])])
                for k, v in j.items() if isinstance(v, dict)}
    except Exception:
        return {}


def known_n():
    return by_mtime('known', [KNOWN], lambda: sum(len(v['dev']) for v in _known_file().values()))


def tail(f, n=30):
    """파일 끝 n줄 (큰 파일도 끝 64KB만 읽음)."""
    try:
        with open(f, 'rb') as fh:
            fh.seek(0, 2)
            size = fh.tell()
            fh.seek(max(0, size - 65536))
            return '\n'.join(fh.read().decode('utf-8', 'replace').splitlines()[-n:])
    except OSError:
        return ''


HL_STATE = DIAG / 'headless.json'
HL_STOP = DIAG / 'headless.stop'


def pid_alive(pid):
    try:
        k = ctypes.windll.kernel32
        k.OpenProcess.restype = ctypes.c_void_p
        h = k.OpenProcess(0x1000, False, int(pid))
        if not h:
            return False
        code = ctypes.c_ulong()
        ok = k.GetExitCodeProcess(ctypes.c_void_p(h), ctypes.byref(code))
        k.CloseHandle(ctypes.c_void_p(h))
        return bool(ok) and code.value == 259
    except Exception:
        return False


def headless():
    """HXAR 헤드리스가 돌고 있으면 {since, last, 정리}, 아니면 None (HXAR.pyw --headless가 쓰는 상태 파일)."""
    try:
        d = json.loads(HL_STATE.read_text(encoding='utf-8'))
    except Exception:
        return None
    if time.time() - d.get('beat', 0) > 30 or not pid_alive(d.get('pid', 0)):
        return None
    return dict(since=time.strftime('%H:%M', time.localtime(d.get('started', 0))), last=d.get('last', ''), 정리=d.get('정리', 0))


def status():
    ts, dns = ts_info()
    srv, fun = server_up(), funnel_on()
    accts, adm, legacy = users()
    ov = overview()
    try:
        chk = checks(ov)
    except Exception:
        chk = {}
    g = gauge6(ts, srv, fun, chk)
    return dict(ts=ts, srv=srv, funnel=fun, online=ts and srv and fun, link=f'https://{dns}' if dns else '', host=dns,
                auto=STARTUP.exists(), accts=accts, adm=adm, legacy=legacy, on_top=bool(UI.get('on_top')), water=water_on(), app=bool(hxar_window()),
                hl=headless(), data=data_info(), access=access_log(), ov={k: v for k, v in ov.items() if k != 'raw'},
                chk=chk, known_n=known_n(), g=g, gn=g.count('ok'), chart=chart24(), pc=PC_NAME, max=bool(MAXED[0]))


PC_NAME = os.environ.get('COMPUTERNAME') or socket.gethostname()
_KICK = threading.Event()


def fresh():
    """조작 직후: 캐시를 버리고 바로 다시 확인해 밀어 준다."""
    for k in ('ts', 'fun', 'users', 'ov'):
        _CACHE.pop(k, None)
    _KICK.set()


def pusher():
    """1초마다 상태를 만들어 바뀐 것이 있을 때만 화면의 paint()를 부른다. 같은 값이면 아무것도 보내지 않는다."""
    last, beat = None, 0
    while True:
        _KICK.wait(1.0)
        _KICK.clear()
        try:
            js = json.dumps(status(), ensure_ascii=False, sort_keys=True)
            if WIN and (js != last or time.time() - beat > 15):  # 15초마다 한 번은 살아 있음을 알림
                WIN.evaluate_js(f'window.paint && paint({js})')
                last, beat = js, time.time()
        except Exception:
            pass


OTP_LABEL = dict(server_on='HXAR 서버 켜기', server_off='HXAR 서버 끄기', funnel_on='공개 링크 켜기',
                 funnel_off='공개 링크 끄기', all_on='모두 켜기 (서버 + 공개 링크)', users_open='사용자 접속 열기')
OTP_SEC, OTP_TRIES = 180, 3
_OTP = {}   # 마지막으로 보낸 인증번호 하나만: {action, h, salt, exp, tries}


class Api:
    # ── 서버 · 공개 링크 켜기/끄기: 텔레그램 일회용 인증번호 (사용자 요청 11-11) ──
    def otp_send(self, action):
        """4자리 인증번호를 만들어 텔레그램 '서버 인증번호 관리' 방으로 보낸다. 성공하면 ''."""
        if action not in OTP_LABEL:
            return '알 수 없는 동작입니다'
        code, salt = f'{secrets.randbelow(10000):04d}', secrets.token_bytes(16)
        _OTP.clear()
        _OTP.update(action=action, salt=salt, h=hashlib.sha256(salt + code.encode()).hexdigest(),
                    exp=time.time() + OTP_SEC, tries=OTP_TRIES)
        import hxar_notify
        ok = hxar_notify.send_auth(f'🔑 HXAR 서버 창 인증번호: {code}\n동작: {OTP_LABEL[action]} · 3분 안에 입력\n'
                                   '직접 누른 게 아니면 입력하지 말고 무시하세요.')
        if not ok:
            _OTP.clear()
            return '텔레그램으로 인증번호를 보내지 못했습니다 (봇 · 인터넷 연결 확인)'
        return ''

    def otp_do(self, action, code):
        """인증번호가 맞으면 그 동작을 실행. 3분 · 3번 · 보낸 동작과 같을 때만."""
        o = dict(_OTP)
        if not o or o['action'] != action or time.time() > o['exp']:
            _OTP.clear()
            return '인증번호가 없거나 시간이 지났습니다. 다시 눌러 새 인증번호를 받으세요'
        good = hmac.compare_digest(hashlib.sha256(o['salt'] + str(code or '').strip().encode()).hexdigest(), o['h'])
        if not good:
            _OTP['tries'] -= 1
            if _OTP['tries'] <= 0:
                _OTP.clear()
                return '인증번호가 3번 틀렸습니다. 다시 눌러 새 인증번호를 받으세요'
            return f"인증번호가 맞지 않습니다 (남은 기회 {_OTP['tries']}번)"
        _OTP.clear()
        return getattr(self, '_do_' + action)()

    def status(self):
        """화면이 직접 물을 때(처음 · 조작 직후): 로그인 목록 캐시를 버리고 새로."""
        _CACHE.pop('users', None)
        _CACHE.pop('ov', None)
        _KICK.set()
        return json.dumps(status(), ensure_ascii=False)

    def headless_on(self):
        if hxar_window():
            return 'HXAR 창이 열려 있어 창이 감시 중입니다 (헤드리스 필요 없음). 창을 닫으면 켤 수 있습니다'
        if headless():
            return '헤드리스는 이미 켜져 있습니다'
        subprocess.Popen([str(PYW), '-X', 'utf8', str(APP_PYW), '--headless'], cwd=str(PROG), close_fds=True,
                         creationflags=0x00000008 | 0x00000200)  # 창 없이, 이 창을 닫아도 계속
        for _ in range(60):  # 처음 자동 정리가 끝나기 전에도 상태 파일은 바로 생긴다
            time.sleep(0.25)
            if headless():
                fresh()
                return '헤드리스를 켰습니다 · 창 없이 뒤에서 자동 정리 · OneDrive 감시 중'
        return '헤드리스가 켜지지 않았습니다 (HXAR_Launch\\오류.log 확인)'

    def headless_off(self):
        if not headless():
            return '헤드리스는 이미 꺼져 있습니다'
        DIAG.mkdir(exist_ok=True)
        HL_STOP.write_text('stop', encoding='utf-8')
        for _ in range(60):
            time.sleep(0.25)
            if not headless():
                fresh()
                return '헤드리스를 껐습니다'
        return '헤드리스가 자동 정리 중이라 끝나는 대로 꺼집니다'

    def _do_server_on(self):
        (PROG / '_진단' / 'web_keep').write_text('on', encoding='utf-8')  # 서버 지킴이: 켜 둔 상태로 유지
        if server_up():
            return '서버는 이미 켜져 있습니다'
        subprocess.Popen([str(PYW), '-X', 'utf8', str(WEB_PY)], cwd=str(PROG), close_fds=True,
                         creationflags=0x00000008 | 0x00000200)  # 창 없이, 이 창을 닫아도 계속
        for _ in range(40):
            time.sleep(0.25)
            if server_up():
                return '서버를 켰습니다'
        return '서버가 켜지지 않았습니다 (HXAR_Launch\\오류.log 확인)'

    def _do_server_off(self):
        (PROG / '_진단' / 'web_keep').unlink(missing_ok=True)  # 서버 지킴이: 일부러 끈 것이니 다시 켜지 않음
        run([sys.executable, '-X', 'utf8', str(WEB_PY), '--stop'])
        for _ in range(12):
            if not server_up():
                break
            time.sleep(0.25)
        return '서버를 껐습니다' if not server_up() else '서버를 끄지 못했습니다'

    def _do_funnel_on(self):
        if funnel_on():
            return '공개 링크는 이미 켜져 있습니다'
        out = run([TS, 'funnel', '--bg', str(PORT)], timeout=30)
        if 'login.tailscale.com' in out:
            return 'Tailscale 계정에서 Funnel 허용이 필요합니다: ' + out.strip().splitlines()[-1].strip()
        return '공개 링크를 켰습니다' if funnel_on(True) else '공개 링크를 켜지 못했습니다: ' + out.strip()[-200:]

    def _do_funnel_off(self):
        run([TS, 'funnel', '--https=443', 'off'])
        run([TS, 'serve', '--bg', str(PORT)])  # 인터넷만 닫고 내 Tailscale 기기용 HTTPS는 남김
        return '공개 링크를 껐습니다 (밖에서 열리지 않음)' if not funnel_on(True) else '공개 링크를 끄지 못했습니다'

    def _do_all_on(self):
        ts, _ = ts_info()
        if not ts:
            return 'Tailscale이 꺼져 있습니다. 작업 표시줄의 Tailscale을 먼저 켜 주세요'
        a = self._do_server_on()
        b = self._do_funnel_on()
        return '모두 켰습니다 · 온라인' if status()['online'] else f'{a} · {b}'

    # ── 로그인 계정: 여러 개, 계정마다 2차 비밀번호(선택) · 권한 ──
    def add_account(self, uid, pw, pwb, p2, p2b, perm):
        if pw != pwb:
            return '비밀번호 두 칸이 서로 다릅니다'
        if p2 != p2b:
            return '2차 비밀번호 두 칸이 서로 다릅니다'
        try:
            auth.add_account(uid, pw, p2, perm)
        except ValueError as e:
            return str(e)
        return f"계정을 만들었습니다: {uid.strip()}" + (' (2차 비밀번호 필요)' if p2 else '') + (' · 보기 전용' if perm == 'ro' else '')

    def set_pw(self, uid, pw, pwb):
        if pw != pwb:
            return '비밀번호 두 칸이 서로 다릅니다'
        try:
            auth.set_password(uid, pw)
        except ValueError as e:
            return str(e)
        return f'{uid} 비밀번호를 바꿨습니다. 이 계정으로 로그인해 있던 곳은 다시 로그인해야 합니다'

    def set_pw2(self, uid, p2, p2b):
        if p2 != p2b:
            return '2차 비밀번호 두 칸이 서로 다릅니다'
        try:
            auth.set_pw2(uid, p2)
        except ValueError as e:
            return str(e)
        return (f'{uid} 2차 비밀번호를 정했습니다. 다음 로그인부터 2차 비밀번호를 묻습니다' if p2
                else f'{uid} 2차 비밀번호를 없앴습니다') + ' (이 계정으로 로그인해 있던 곳은 다시 로그인)'

    def set_perm(self, uid, perm):
        try:
            auth.set_perm(uid, perm)
        except ValueError as e:
            return str(e)
        return f"{uid} 권한: {'보기 전용 (새로고침 안 됨)' if perm == 'ro' else '전체 기능'}"

    def del_account(self, uid):
        try:
            auth.delete_account(uid)
        except ValueError as e:
            return str(e)
        return f'{uid} 계정을 지웠습니다' + ('' if auth.is_set() else ' · 이제 아무도 로그인할 수 없습니다')

    def logout_all(self):
        n = admin('/admin/kick_all', post=True)
        auth.logout_all()
        return f'모두 로그아웃시켰습니다' + (f' (접속 {n}곳 끊음)' if n and n != '0' else '')

    def set_off(self, uid, off):
        try:
            n = auth.set_off(uid, bool(off))
        except ValueError as e:
            return str(e)
        if off:  # 서버 메모리의 로그인도 끊기
            admin('/admin/kick?u=' + urllib.parse.quote(uid), post=True)
        return f'{uid} 계정을 일시 정지했습니다 (로그인 막힘 · 계정은 그대로)' if off else f'{uid} 계정 정지를 풀었습니다'

    def kick(self, uid):
        n = admin('/admin/kick?u=' + urllib.parse.quote(uid), post=True)
        if n is None:
            return '서버가 꺼져 있어 내보낼 수 없습니다'
        return f'{uid} 접속 {n}곳을 끊었습니다 (다시 들어오려면 로그인)' if n != '0' else f'{uid}는 지금 접속해 있지 않습니다'

    # ── 사용자 접속 열기 · 닫기, 지금 접속, 로그인 잠김 (11-16). 답은 모두 {ok, msg} ──
    def _lock_check(self, want):
        _CACHE.pop('ov', None)
        ov = overview()
        fresh()
        return ov.get('st') != 'ok' or ov['lock']['on'] == want

    def users_lock(self):
        ok, j, err = call('/admin/lock?on=1')
        if not ok:
            return R(False, '사용자 접속을 닫지 못했습니다: ' + err)
        if not self._lock_check(True):
            return R(False, '서버가 답했지만 아직 열려 있습니다. 다시 눌러 주세요')
        n = j.get('n') if isinstance(j, dict) else None
        return R(True, '사용자 접속을 닫았습니다 · 모두 로그아웃됨' + (f' (접속 {n}곳 끊음)' if isinstance(n, int) and n > 0 else ''))

    def _do_users_open(self):
        ok, _, err = call('/admin/lock?on=0')
        if not ok:
            return R(False, '사용자 접속을 열지 못했습니다: ' + err)
        if not self._lock_check(False):
            return R(False, '서버가 답했지만 아직 닫혀 있습니다. 다시 눌러 주세요')
        return R(True, '사용자 접속을 열었습니다')

    def sess_kick(self, uid):
        ok, j, err = call('/admin/kick?u=' + urllib.parse.quote(str(uid)))
        if not ok:
            return R(False, f'{uid} 내보내지 못했습니다: {err}')
        fresh()
        n = str(j.get('n', '') if isinstance(j, dict) else j).strip()
        return R(True, f'{uid}는 이미 나갔습니다' if n == '0' else f'{uid} 접속을 끊었습니다' + (f' ({n}곳)' if n.isdigit() else ''))

    def guest_cancel(self, name):
        ok, _, err = call('/admin/guest_cancel?n=' + urllib.parse.quote(str(name)))
        if not ok:
            return R(False, f'게스트 요청을 취소하지 못했습니다: {err}')
        fresh()
        return R(True, f'게스트 요청을 취소했습니다 · {name}')

    def unblock(self, where=''):
        ok, _, err = call('/admin/unblock' + (('?w=' + urllib.parse.quote(str(where))) if where else ''))
        if not ok:
            return R(False, f'로그인 잠김을 풀지 못했습니다: {err}')
        fresh()
        return R(True, f'로그인 잠김을 풀었습니다 · {where}' if where else '모든 로그인 잠김을 풀었습니다')

    # ── 점검 ──
    def notify_test(self):
        ok, j, err = call('/admin/notify_test', timeout=20)
        fresh()
        if not ok:
            return R(False, '텔레그램 시험 전송 실패: ' + err)
        return R(True, '텔레그램으로 시험 메시지를 보냈습니다')

    def backup_now(self):
        _MEMO.pop('bk', None)
        t0 = time.time()
        try:
            p = subprocess.run([str(PYW), '-X', 'utf8', str(PROG / 'hxar_watchdog.pyw'), '--backup-now'], cwd=str(PROG),
                               creationflags=NOWIN, capture_output=True, timeout=120)
            rc = p.returncode
        except subprocess.TimeoutExpired:
            return R(False, '백업이 2분 안에 끝나지 않았습니다')
        except Exception as e:
            return R(False, f'백업을 시작하지 못했습니다: {e}')
        _MEMO.pop('bk', None)
        b = backup_info()
        info = b and BACKUP / b['name'] / '_백업 정보.txt'
        new = rc == 0 and bool(info) and (mtime(info) or 0) >= t0 - 2
        _KICK.set()
        if not new:
            mins = {time.strftime('%y%m%d_%H%M', time.localtime(t)) for t in (t0 - 60, t0, time.time())}
            if rc == 1 and b and b['name'] in mins:   # 같은 분의 백업이 이미 있으면 지킴이가 아무것도 만들지 않고 1로 끝남
                return R(True, f"방금 백업했습니다 · {time.strftime('%H:%M', time.localtime(b['t']))} · 파일 {b['n']}개 (같은 분에는 한 번만)")
            return R(False, '새 백업이 생기지 않았습니다' + (f' (끝 코드 {rc})' if rc else '') + ' · watchdog_error.log 확인')
        return R(True, f"백업했습니다 · {time.strftime('%H:%M', time.localtime(b['t']))} · 파일 {b['n']}개")

    def err_tail(self):
        parts = []
        for name, f in (('오류.log', ERR_LOG), ('지킴이 오류 (watchdog_error.log)', WD_ERR)):
            t = mtime(f)
            if t:
                parts.append(dict(name=name, t=t, text=tail(f, 30)))
        return R(True, '' if parts else '오류 기록이 없습니다', parts=parts)

    # ── 접속 기록 전체 · 알려진 기기 ──
    def log_all(self):
        try:
            log = json.loads(WEB_LOG.read_text(encoding='utf-8'))
        except FileNotFoundError:
            log = []
        except Exception as e:
            return R(False, f'접속 기록을 읽지 못했습니다: {e}', rows=[], accts=[])
        rows = [dict(t=str(x.get('t', ''))[:16].replace('T', ' '), ok=bool(x.get('ok')), where=x.get('where') or '',
                     dev='모바일' if x.get('dev') == '폰' else (x.get('dev') or ''), acct=x.get('acct') or '', note=x.get('note') or '')
                for x in log[::-1] if isinstance(x, dict)]
        return R(True, '', rows=rows, accts=sorted({r['acct'] for r in rows if r['acct']}))

    def known(self):
        code, t = admin_req('/admin/known')
        try:
            d = json.loads(t) if code == 200 else None
            d = {str(k): dict(dev=[str(x) for x in (v or {}).get('dev', [])], net=[str(x) for x in (v or {}).get('net', [])])
                 for k, v in d.items() if isinstance(v, dict)} if isinstance(d, dict) else None
        except Exception:
            d = None
        if d is None:
            return R(True, '', data=_known_file(), live=False)
        return R(True, '', data=d, live=True)

    def known_reset(self, uid=''):
        ok, _, err = call('/admin/known_reset' + (('?u=' + urllib.parse.quote(str(uid))) if uid else ''))
        if not ok:
            return R(False, f'기기 기록을 지우지 못했습니다: {err}')
        _MEMO.pop('known', None)
        _KICK.set()
        return R(True, f'{uid}의 기기 · 네트워크 기록을 지웠습니다' if uid else '모든 기기 기록을 지웠습니다')

    # ── 운영 설정: 바꾸는 즉시 저장 ──
    def save_settings(self, s, label=''):
        try:
            a, m = float(s.get('auto_lock_hours')), int(s.get('session_min'))
        except Exception:
            return R(False, '설정 값을 읽지 못했습니다')
        if not (a == 0 or 0.5 <= a <= 24):
            return R(False, '자동 잠금은 끔 또는 0.5 – 24시간입니다')
        if not 10 <= m <= 240:
            return R(False, '로그인 유지는 10 – 240분입니다')
        body = dict(auto_lock_hours=int(a) if a == int(a) else a, session_min=m,
                    kinds={str(k): bool(v) for k, v in (s.get('kinds') or {}).items()})
        ok, j, err = call('/admin/settings', body=body)
        if not ok:
            return R(False, f'{label or "설정"} 저장 못 함: {err}')
        fresh()
        extra = j.get('msg') if isinstance(j, dict) else ''
        return R(True, f'{label or "설정"} · 저장했습니다' + (f' ({extra})' if extra else ''))

    def copy_link(self):
        s = status()
        if not s['link']:
            return R(False, '링크가 없습니다 (Tailscale 연결 확인)')
        try:
            p = subprocess.run('clip', input=s['link'].encode('ascii'), creationflags=NOWIN, shell=True, timeout=5,
                               capture_output=True)
            ok = p.returncode == 0
        except Exception:
            ok = False
        return R(True, '링크를 복사했습니다') if ok else R(False, '링크를 복사하지 못했습니다 (클립보드 오류)')

    def open_link(self):
        s = status()
        if s['link']:
            try:
                os.startfile(s['link'])
            except OSError as e:
                return R(False, f'브라우저를 열지 못했습니다: {e}')
            return R(True, '브라우저에서 링크를 열었습니다')
        return R(False, '링크가 없습니다 (Tailscale 연결 확인)')

    def qr(self):
        """보낼 링크의 QR (SVG). 모바일 카메라로 찍으면 바로 열린다. → {ok, msg, svg}"""
        s = status()
        if not s['link']:
            return R(False, '링크가 없어 QR을 만들 수 없습니다 (Tailscale 연결 확인)', svg='')
        try:
            import qrcode
            import qrcode.image.svg
        except ImportError:
            return R(False, 'QR 패키지(qrcode)가 설치돼 있지 않아 QR을 만들 수 없습니다', svg='')
        try:
            img = qrcode.make(s['link'], image_factory=qrcode.image.svg.SvgPathImage, box_size=10, border=2)
            return R(True, '', svg=img.to_string(encoding='unicode'))
        except Exception as e:
            return R(False, f'QR을 만들지 못했습니다: {e}', svg='')

    def open_app(self):
        h = hxar_window()
        if h:
            u = ctypes.windll.user32
            u.ShowWindow.argtypes = [ctypes.c_void_p, ctypes.c_int]
            u.SetForegroundWindow.argtypes = [ctypes.c_void_p]
            u.ShowWindow(h, 9)  # 최소화돼 있으면 되살림
            u.SetForegroundWindow(h)
            return 'HXAR 창을 앞으로 가져왔습니다'
        subprocess.Popen([str(PYW), '-X', 'utf8', str(APP_PYW)], cwd=str(PROG), close_fds=True)
        return 'HXAR을 켰습니다'

    def open_data(self):
        os.startfile(str(DATA))
        return '데이터 폴더를 열었습니다'

    def autostart(self, on):
        if on:
            import win32com.client
            sc = win32com.client.Dispatch('WScript.Shell').CreateShortcut(str(STARTUP))
            sc.TargetPath = str(PYW)
            sc.Arguments = f'-X utf8 "{WEB_PY}"'
            sc.WorkingDirectory = str(PROG)
            sc.IconLocation = str(ICON)
            sc.Description = 'HXAR 서버 자동 켜기 (HXAR_web.py)'
            sc.Save()
            return '윈도우가 켜질 때 서버도 자동으로 켜집니다'
        if STARTUP.exists():
            STARTUP.unlink()
        return '자동 켜기를 껐습니다'

    # ── 창 틀 (테두리 없는 창의 신호등 · 끌기 · 크기 조절). 답은 {ok, msg} ──
    def win_close(self):
        if WIN:
            threading.Thread(target=WIN.destroy, daemon=True).start()
        return R(True, '창을 닫습니다')

    def win_min(self):
        if WIN:
            WIN.minimize()
        return R(True, '')

    def win_max(self):
        """최대화 ↔ 원래 크기. 테두리 없는 창은 기본 최대화가 작업 표시줄을 덮으므로 모니터 작업 영역에 직접 맞춘다."""
        ok = win_toggle_max()
        _KICK.set()
        return R(ok, '' if ok else '창을 찾지 못했습니다', max=bool(MAXED[0]))

    def win_drag(self):
        """위쪽 막대에서 마우스를 누른 순간 부른다. 버튼을 놓을 때까지 창을 따라 움직인다."""
        win_loop('move')
        return R(True, '')

    def win_size(self, edge):
        """가장자리 · 모서리에서 누른 순간 부른다. edge = n s e w ne nw se sw. 버튼을 놓을 때까지 크기를 맞춘다."""
        if edge in ('n', 's', 'e', 'w', 'ne', 'nw', 'se', 'sw'):
            win_loop(edge)
        return R(True, '')

    def set_on_top(self, on):
        UI['on_top'] = bool(on)
        if WIN:
            WIN.on_top = UI['on_top']
        save_ui()
        return '이 창을 다른 창 위에 고정했습니다' if UI['on_top'] else '창 고정을 풀었습니다'

    def water_side(self, on):
        try:
            set_water(bool(on))
        except Exception as e:
            return f'물측 설정을 저장하지 못했습니다 ({e})'
        _KICK.set()
        return '물측 데이터를 켰습니다 (열린 화면은 곧 다시 읽음)' if on else '물측 데이터를 껐습니다 · 화면의 물측 버튼은 비활성'


# ── 물측 사용 (11-17): 화면(열교환기 실험 분석.html)이 hx_side.js를 읽는다. 끄면 물측 버튼이 어두운 비활성, 값은 무시 ──
SIDE_JS = PROG / 'hx_side.js'


def water_on():
    try:
        import re as _re
        m = _re.search(r'"물측"\s*:\s*(true|false)', SIDE_JS.read_text(encoding='utf-8'))
        return bool(m and m.group(1) == 'true')
    except OSError:
        return False


def set_water(on):
    tmp = SIDE_JS.with_suffix('.tmp')
    tmp.write_text('/* 물측 사용 여부 — HXAR 서버 관리창 › 설정에서 바꿈 (11-17). false면 화면의 물측 버튼이 비활성 */\n'
                   f'window.HX_SIDES = {{"물측": {"true" if on else "false"}}};\n', encoding='utf-8')
    tmp.replace(SIDE_JS)
    try:   # 열려 있는 화면(앱 · 웹)이 hx_data.js 시각을 보고 다시 읽게 한다 (내용은 그대로)
        os.utime(PROG / 'hx_data.js', None)
    except OSError:
        pass


UI_FILE = DIAG / 'srv_ui.json'
NATIVE_FRAME = False   # True 면 기본 윈도우 테두리 (신호등 버튼 · 직접 끌기가 안 될 때의 되돌림)
UI_VER = 2             # 11-17 새 화면: 옛 497 × 688 저장값은 한 번 무시한다 (버전이 다르면 크기 · 자리를 버림)
MIN_W, MIN_H = 1200, 720
UI_DEFAULT = dict(x=240, y=70, w=1440, h=900, on_top=False, v=UI_VER)   # 실제 기본 자리는 default_geom()이 모니터에 맞춰 정함
WIN = None
MAXED = [False]        # 최대화 중인가
_NORMAL = [None]       # 최대화하기 전 (x, y, w, h) 물리 픽셀


def work_area():
    """주 모니터 작업 영역 (왼쪽, 위, 오른쪽, 아래). 못 읽으면 None."""
    try:
        r = ctypes.wintypes.RECT()
        ctypes.windll.user32.SystemParametersInfoW(0x30, 0, ctypes.byref(r), 0)   # SPI_GETWORKAREA
        return (r.left, r.top, r.right, r.bottom) if r.right > r.left else None
    except Exception:
        return None


def default_geom():
    """1440 × 900을 모니터 작업 영역에 맞춰 줄이고 가운데에 둔다."""
    wa = work_area()
    if not wa:
        return UI_DEFAULT['x'], UI_DEFAULT['y'], UI_DEFAULT['w'], UI_DEFAULT['h']
    ww, wh = wa[2] - wa[0], wa[3] - wa[1]
    w, h = min(UI_DEFAULT['w'], ww), min(UI_DEFAULT['h'], wh)
    return wa[0] + (ww - w) // 2, wa[1] + (wh - h) // 2, w, h


def geom_ok(x, y, w, h):
    """최소화 상태(-32000, 160×28)나 지금 없는 모니터 위치면 False — 그때는 기본 자리로 연다."""
    if w < MIN_W or h < MIN_H:
        return False
    try:
        u = ctypes.windll.user32
        u.MonitorFromPoint.restype = ctypes.c_void_p
        pt = ctypes.wintypes.POINT(int(x + w // 2), int(y + 15))
        return bool(u.MonitorFromPoint(pt, 0))   # 0 = 화면 밖이면 NULL
    except Exception:
        return x > -10000 and y > -10000


def load_ui():
    dx, dy, dw, dh = default_geom()
    base = dict(UI_DEFAULT, x=dx, y=dy, w=dw, h=dh)
    try:
        d = json.loads(UI_FILE.read_text(encoding='utf-8'))
        ui = {**base, **{k: d[k] for k in UI_DEFAULT if k in d}}
        if d.get('v') != UI_VER or not geom_ok(ui['x'], ui['y'], ui['w'], ui['h']):   # 옛 버전 · 최소화 · 없는 모니터 → 기본 자리
            ui.update(x=dx, y=dy, w=dw, h=dh)
        ui['v'] = UI_VER
        return ui
    except Exception:
        return base


UI = load_ui()


def save_ui():
    try:
        UI_FILE.parent.mkdir(exist_ok=True)
        UI_FILE.write_text(json.dumps(UI, ensure_ascii=False), encoding='utf-8')
    except Exception:
        pass


# ── 창 틀: 테두리 없는 창을 ctypes로 직접 옮기고 늘린다 (pywebview는 가장자리 크기 조절이 없음) ──
def _win_api():
    u = ctypes.windll.user32
    u.FindWindowW.restype = ctypes.c_void_p
    u.GetWindowRect.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.wintypes.RECT)]
    u.SetWindowPos.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_uint]
    u.GetAsyncKeyState.argtypes = [ctypes.c_int]
    u.GetAsyncKeyState.restype = ctypes.c_short
    u.MonitorFromWindow.argtypes = [ctypes.c_void_p, ctypes.c_uint]
    u.MonitorFromWindow.restype = ctypes.c_void_p
    u.GetMonitorInfoW.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
    u.GetDpiForWindow.argtypes = [ctypes.c_void_p]
    u.IsIconic.argtypes = [ctypes.c_void_p]
    return u


class _MI(ctypes.Structure):
    _fields_ = [('cbSize', ctypes.c_ulong), ('rcMonitor', ctypes.wintypes.RECT), ('rcWork', ctypes.wintypes.RECT), ('dwFlags', ctypes.c_ulong)]


def _find():
    """이 프로세스가 연 'HXAR 서버' 창만 찾는다 (같은 제목의 다른 창 · 다른 프로세스는 건드리지 않음). → (user32, hwnd | None)"""
    u = _win_api()
    u.GetWindowThreadProcessId.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.wintypes.DWORD)]
    u.IsWindowVisible.argtypes = [ctypes.c_void_p]
    u.GetWindowTextW.argtypes = [ctypes.c_void_p, ctypes.c_wchar_p, ctypes.c_int]
    mine, found = os.getpid(), [None]
    enum = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)

    def cb(h, _):
        p = ctypes.wintypes.DWORD()
        u.GetWindowThreadProcessId(h, ctypes.byref(p))
        if p.value == mine and u.IsWindowVisible(h):
            buf = ctypes.create_unicode_buffer(64)
            u.GetWindowTextW(h, buf, 64)
            if buf.value == 'HXAR 서버':
                found[0] = h
                return False
        return True
    u.EnumWindows.argtypes = [enum, ctypes.c_void_p]
    u.EnumWindows(enum(cb), None)
    return u, found[0]


def _rect(u, h):
    r = ctypes.wintypes.RECT()
    u.GetWindowRect(h, ctypes.byref(r))
    return r.left, r.top, r.right - r.left, r.bottom - r.top


def _put(u, h, x, y, w, hh):
    u.SetWindowPos(h, None, int(x), int(y), int(w), int(hh), 0x0004 | 0x0010)   # NOZORDER | NOACTIVATE


def _dpi_scale(u, h):
    try:
        return max(1.0, u.GetDpiForWindow(h) / 96)
    except Exception:
        return 1.0


def _work_of(u, h):
    mi = _MI()
    mi.cbSize = ctypes.sizeof(_MI)
    u.GetMonitorInfoW(u.MonitorFromWindow(h, 2), ctypes.byref(mi))
    w = mi.rcWork
    return w.left, w.top, w.right, w.bottom


def win_toggle_max():
    u, h = _find()
    if not h:
        return False
    if MAXED[0]:
        n = _NORMAL[0]
        if n:
            _put(u, h, *n)
        MAXED[0] = False
        return True
    _NORMAL[0] = _rect(u, h)
    l, t, r, b = _work_of(u, h)
    _put(u, h, l, t, r - l, b - t)
    MAXED[0] = True
    return True


_LOOP = [0]


def win_loop(mode):
    """마우스 왼쪽 버튼이 눌려 있는 동안 창을 옮기거나(move) 늘린다(n s e w ne nw se sw). 최소 크기를 지킨다.
    움직이지 않은 채 버튼을 놓으면 아무것도 바꾸지 않는다 (두 번 누르기 = 최대화 ↔ 복원이 어긋나지 않게)."""
    u, h = _find()
    if not h or not (u.GetAsyncKeyState(0x01) & 0x8000):   # 버튼을 이미 놓았으면 (늦게 온 호출) 아무것도 안 함
        return
    _LOOP[0] += 1          # 새 끌기가 시작되면 앞의 것은 멈춘다 (두 루프가 겹쳐 창이 엉뚱하게 움직이지 않게)
    gen = _LOOP[0]
    sc = _dpi_scale(u, h)
    p0 = ctypes.wintypes.POINT()
    p = ctypes.wintypes.POINT()
    ctypes.windll.user32.GetCursorPos(ctypes.byref(p0))
    if MAXED[0]:
        if mode != 'move':
            return
        # 최대화 중에는 5픽셀 넘게 끌어야 원래 크기로 돌아와 마우스 자리에 붙는다
        while True:
            if not u.GetAsyncKeyState(0x01) & 0x8000:
                return
            ctypes.windll.user32.GetCursorPos(ctypes.byref(p))
            if abs(p.x - p0.x) + abs(p.y - p0.y) > 5:
                break
            time.sleep(0.01)
        n = _NORMAL[0] or (100, 100, int(1440 * sc), int(900 * sc))
        l, t, r, b = _work_of(u, h)
        frac = (p.x - l) / max(1, r - l)
        MAXED[0] = False
        _put(u, h, p.x - n[2] * frac, t, n[2], n[3])
        _KICK.set()
        p0.x, p0.y = p.x, p.y
    x0, y0, w0, h0 = _rect(u, h)
    minw, minh = int(MIN_W * sc), int(MIN_H * sc)
    last = (x0, y0, w0, h0)
    while u.GetAsyncKeyState(0x01) & 0x8000 and gen == _LOOP[0]:
        ctypes.windll.user32.GetCursorPos(ctypes.byref(p))
        dx, dy = p.x - p0.x, p.y - p0.y
        x, y, w, hh = x0, y0, w0, h0
        if mode == 'move':
            x, y = x0 + dx, y0 + dy
        else:
            if 'e' in mode:
                w = max(minw, w0 + dx)
            if 's' in mode:
                hh = max(minh, h0 + dy)
            if 'w' in mode:
                w = max(minw, w0 - dx)
                x = x0 + w0 - w
            if 'n' in mode:
                hh = max(minh, h0 - dy)
                y = y0 + h0 - hh
        if (x, y, w, hh) != last:
            _put(u, h, x, y, w, hh)
            last = (x, y, w, hh)
        time.sleep(0.008)


PAGE = r"""<!doctype html><html lang="ko"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>HXAR 서버</title>
<link rel="preconnect" href="https://fonts.googleapis.com"><link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>
<link rel="stylesheet" href="https://fonts.googleapis.com/css2?family=Google+Sans:wght@400;500&family=Noto+Sans+KR:wght@400;500&display=swap">
<style>
/* ===== tokens ===== (values: see apple_notes.md) */
:root{
  /* HXAR page tokens (열교환기 실험 분석.html) */
  --bg:#09080d; --lav:#c3b4ff; --violet:#8b6cff;
  /* Apple dark system colors (HIG color, 2025-06) */
  --green:#30D158; --red:#FF4245; --orange:#FF9230; --yellow:#FFD600;
  --blue:#0091FF; --indigo:#6D7CFF; --purple:#DB34F2; --teal:#00D2E0; --mint:#00DAC3; --cyan:#3CD3FE;
  /* label / separator / fill */
  --l1:rgba(255,255,255,.96); --l2:rgba(235,235,245,.62); --l3:rgba(235,235,245,.34); --l4:rgba(235,235,245,.18);
  --sep:rgba(255,255,255,.10);
  --fill:rgba(120,120,128,.36); --fill2:rgba(120,120,128,.32); --fill3:rgba(120,120,128,.24); --fill4:rgba(120,120,128,.18);
  --accent:#7A5CFF; --accent-t:#B3A4FF;
  --font:-apple-system,BlinkMacSystemFont,"Pretendard Variable",Pretendard,"SF Pro Text","Segoe UI","Malgun Gothic",sans-serif;
  --mono:ui-monospace,"SF Mono","JetBrains Mono",Consolas,monospace;
  --lw:340px; --rw:400px; --bh:256px;
  --r-win:20px; --r-card:16px; --r-in:12px; --r-btn:8px;
}
*{box-sizing:border-box}
html,body{margin:0;height:100%;background:#050409;color:var(--l1);font:400 13px/1.4 var(--font);letter-spacing:-.006em;-webkit-font-smoothing:antialiased;overflow:hidden;font-variant-numeric:tabular-nums}
button{font:inherit;color:inherit;background:none;border:0;padding:0;cursor:pointer;letter-spacing:inherit}
.i{fill:none;stroke:currentColor;stroke-width:1.75;stroke-linecap:round;stroke-linejoin:round;flex:none;display:block}

/* ===== macOS window ===== */
.win{position:absolute;inset:8px;border-radius:var(--r-win);overflow:hidden;display:flex;flex-direction:column;min-height:700px;
  background:
    radial-gradient(70% 46% at 50% -8%,rgba(118,86,240,.34),transparent 72%),
    radial-gradient(42% 38% at 0% 100%,rgba(96,72,220,.24),transparent 72%),
    radial-gradient(42% 38% at 100% 100%,rgba(84,112,255,.20),transparent 72%),
    #0b0a12;
  box-shadow:0 0 0 .5px rgba(255,255,255,.28),0 0 0 1px rgba(0,0,0,.6),0 16px 48px rgba(0,0,0,.5)}
.win::before{content:"";position:absolute;inset:0;pointer-events:none;z-index:0;
  background-image:radial-gradient(rgba(255,255,255,.30) 1px,transparent 1.4px);background-size:22px 22px;
  -webkit-mask-image:radial-gradient(80% 70% at 50% 25%,#000 20%,transparent 100%);mask-image:radial-gradient(80% 70% at 50% 25%,#000 20%,transparent 100%);opacity:.5}

/* unified toolbar */
.top{height:52px;flex:none;display:flex;align-items:center;gap:12px;padding:0 14px 0 20px;position:relative;z-index:6;
  background:linear-gradient(180deg,rgba(30,27,46,.72),rgba(22,20,34,.50));-webkit-backdrop-filter:blur(30px) saturate(180%);backdrop-filter:blur(30px) saturate(180%);
  border-bottom:1px solid var(--sep);box-shadow:inset 0 1px 0 rgba(255,255,255,.07)}
.tl{display:flex;gap:8px;margin-right:6px}
.tl i{width:12px;height:12px;border-radius:50%;display:block;box-shadow:inset 0 0 0 .5px rgba(0,0,0,.28)}
.tl i:nth-child(1){background:#FF5F57}.tl i:nth-child(2){background:#FEBC2E}.tl i:nth-child(3){background:#28C840}
.tbtn0{width:32px;height:32px;border-radius:8px;display:grid;place-items:center;color:var(--l2)}
.tbtn0:hover{background:rgba(255,255,255,.08);color:var(--l1)}
.brand{display:flex;align-items:center;gap:9px;margin:0 8px 0 2px}
.brand svg.ap{width:28px;height:28px;display:block;filter:drop-shadow(0 2px 4px rgba(0,0,0,.4))}
.brand b{font:500 15px/1 var(--font);letter-spacing:.02em}
.seg{display:flex;padding:2px;height:32px;border-radius:999px;background:var(--fill3);box-shadow:inset 0 0 0 .5px rgba(255,255,255,.06)}
.seg button{height:28px;padding:0 15px;border-radius:999px;font-weight:500;font-size:13px;color:var(--l2);transition:background .15s,color .15s}
.seg button:hover{color:var(--l1)}
.seg button.on{color:#fff;font-weight:500;background:linear-gradient(180deg,rgba(255,255,255,.30),rgba(255,255,255,.17));box-shadow:inset 0 .5px 0 rgba(255,255,255,.5),0 1px 3px rgba(0,0,0,.35)}
.spacer{flex:1}
.stat{height:26px;display:flex;align-items:center;gap:7px;padding:0 11px 0 9px;border-radius:999px;font-weight:500;font-size:12.5px;background:rgba(48,209,88,.16);color:var(--green);box-shadow:inset 0 0 0 .5px rgba(48,209,88,.4)}
.stat i{width:7px;height:7px;border-radius:50%;background:var(--green);box-shadow:0 0 0 3px rgba(48,209,88,.2)}
.stat.alert{background:rgba(255,66,69,.16);color:#FF6B6E;box-shadow:inset 0 0 0 .5px rgba(255,66,69,.45)}
.stat.alert i{background:var(--red);box-shadow:0 0 0 3px rgba(255,66,69,.22)}

/* Liquid Glass (floating controls only) */
.lg{position:relative;background:linear-gradient(180deg,rgba(255,255,255,.17),rgba(255,255,255,.06));-webkit-backdrop-filter:blur(20px) saturate(180%);backdrop-filter:blur(20px) saturate(180%);
  border:1px solid rgba(255,255,255,.15);
  box-shadow:inset 0 1px 0 rgba(255,255,255,.42),inset 0 -1px 0 rgba(255,255,255,.05),inset 1px 0 0 rgba(255,255,255,.08),0 8px 28px rgba(0,0,0,.34)}
.lg::before{content:"";position:absolute;inset:0;border-radius:inherit;background:linear-gradient(115deg,rgba(255,255,255,.20) 0%,rgba(255,255,255,0) 34%);pointer-events:none}
.grp{display:flex;align-items:center;height:36px;padding:0 3px;border-radius:999px}
.ibtn{position:relative;width:32px;height:30px;border-radius:999px;display:grid;place-items:center;color:var(--l1)}
.ibtn:hover{background:rgba(255,255,255,.12)}
.badge{position:absolute;top:-3px;right:-1px;min-width:16px;height:16px;padding:0 4px;border-radius:999px;background:var(--red);color:#fff;font:500 10.5px/16px var(--font);text-align:center;box-shadow:0 0 0 2px #1b1830}
.pop{height:30px;display:flex;align-items:center;gap:7px;padding:0 8px 0 3px;border-radius:999px;font-weight:500}
.pop b{width:24px;height:24px;border-radius:50%;display:grid;place-items:center;font:500 11px/1 var(--font);background:linear-gradient(140deg,#8b6cff,#4F46E5);color:#fff}
.pop .i{color:var(--l3)}

/* ===== body grid ===== */
.body{flex:1;min-height:0;display:grid;grid-template-columns:var(--lw) minmax(0,1fr) var(--rw);grid-template-rows:minmax(0,1fr) var(--bh);gap:14px;padding:12px 14px 14px;position:relative;z-index:1}
.redline{position:absolute;left:0;right:0;top:52px;height:2px;background:linear-gradient(90deg,transparent,var(--red) 12%,var(--red) 88%,transparent);box-shadow:0 0 14px 1px rgba(255,66,69,.5);z-index:7;display:none}
body[data-state=b] .redline{display:block}
.scene-layer{grid-column:2;grid-row:1;margin:-12px -70px -54px;position:relative;z-index:0;pointer-events:none}
.scene-layer::after{content:"";position:absolute;inset:0;pointer-events:none;background:radial-gradient(ellipse 52% 50% at 56% 52%,rgba(139,108,255,.13),transparent 70%)}
#scene{position:absolute;inset:0;width:100%;height:100%;overflow:visible;pointer-events:auto}
/* standard material (content layer) */
.card{position:relative;z-index:2;background:linear-gradient(180deg,rgba(255,255,255,.075),rgba(255,255,255,.045));-webkit-backdrop-filter:blur(30px) saturate(170%);backdrop-filter:blur(30px) saturate(170%);
  border:1px solid rgba(255,255,255,.09);border-radius:var(--r-card);box-shadow:inset 0 1px 0 rgba(255,255,255,.09),0 10px 30px rgba(0,0,0,.26);min-width:0;min-height:0}
.ch{display:flex;align-items:center;gap:8px;height:24px;flex:none}
.ch h2{margin:0;font:500 15px/1 var(--font);letter-spacing:-.014em}
.tx{color:var(--accent-t);font:500 13px/1 var(--font);padding:6px 6px;border-radius:7px;white-space:nowrap}
.tx:hover{background:rgba(139,108,255,.14)}
.tx.red{color:var(--red)}.tx.red:hover{background:rgba(255,66,69,.12)}
.tx.grey{color:var(--l2)}.tx.grey:hover{background:rgba(255,255,255,.07)}
.chip{height:20px;display:inline-flex;align-items:center;padding:0 8px;border-radius:999px;font:500 11.5px/1 var(--font);background:rgba(139,108,255,.20);color:var(--accent-t)}
.chip.grey{background:var(--fill4);color:var(--l2)}
.cap{font-size:11.5px;color:var(--l2)}
.faint{color:var(--l3)}
.sec-t{display:flex;align-items:center;gap:6px;font-size:11.5px;font-weight:500;color:var(--l3);margin-bottom:8px}

/* ===== L ===== */
.cL{grid-column:1;grid-row:1/3;padding:18px 18px 18px;display:flex;flex-direction:column;justify-content:space-between;gap:10px}
.gauge-wrap{position:relative;display:flex;justify-content:center;margin-top:2px}
#gauge{width:236px;height:206px;overflow:visible}
.g-center{position:absolute;left:0;right:0;top:66px;text-align:center;pointer-events:none}
.g-big{font:500 40px/1 var(--font);letter-spacing:.005em}
.g-big .of{color:var(--l3);font-weight:500}
.g-word{margin-top:8px;display:inline-flex;align-items:center;gap:5px;font-weight:500;font-size:13px;color:var(--green)}
.g-word.alert{color:#FF6B6E}
.g-sub{margin-top:3px;font-size:11.5px;color:var(--l3)}
.legend6{display:grid;grid-template-columns:repeat(3,1fr);gap:7px 6px;margin-top:-4px}
.lg6{display:flex;align-items:center;gap:6px;font-size:11.5px;color:var(--l2);white-space:nowrap;min-width:0}
.lg6 i{width:7px;height:7px;border-radius:50%;flex:none}
.lg6.warn{color:#FFB066}.lg6.err{color:#FF8386}
.tiles{display:grid;grid-template-columns:1fr 1fr;gap:10px}
.tile{position:relative;overflow:hidden;border-radius:var(--r-in);background:rgba(255,255,255,.06);box-shadow:inset 0 0 0 .5px rgba(255,255,255,.08),inset 0 1px 0 rgba(255,255,255,.07);padding:11px 12px;height:82px;display:flex;flex-direction:column;justify-content:space-between}
.tile::after{content:"";position:absolute;right:-30px;top:-34px;width:96px;height:96px;border-radius:50%;background:radial-gradient(closest-side,var(--tc),transparent);opacity:.30;pointer-events:none}
.tlb{position:relative;display:flex;align-items:center;gap:7px;font-size:12px;font-weight:500;color:var(--l2)}
.sq{width:22px;height:22px;border-radius:6px;display:grid;place-items:center;color:#fff;background:linear-gradient(180deg,color-mix(in srgb,var(--tc) 82%,#fff),var(--tc));box-shadow:inset 0 .5px 0 rgba(255,255,255,.45),0 1px 2px rgba(0,0,0,.3);flex:none}
.tv{position:relative;display:flex;align-items:baseline;gap:4px}
.tv b{font:500 24px/1 var(--font);letter-spacing:.004em}
.tv span{font-size:12px;color:var(--l2)}
.tv em{font-style:normal;font-size:11px;color:var(--l2);margin-left:auto}
.bars{display:flex;flex-direction:column;gap:12px}
.bar-h{display:flex;align-items:center;gap:6px;margin-bottom:6px;height:18px}
.bar-h .bl{font-size:12.5px;color:var(--l2)}
.bar-h .bv{margin-left:auto;font-size:13px;font-weight:500}
.bar-h .bv span{color:var(--l3);font-weight:400}
.bar-h .tx{font-size:12px;padding:3px 6px;margin-left:2px}
.track{height:6px;border-radius:999px;position:relative;background:var(--fill3)}
.fill{position:absolute;left:0;top:0;bottom:0;border-radius:999px}

/* ===== C ===== */
.center{grid-column:2;grid-row:1;position:relative;z-index:3;display:flex;flex-direction:column;align-items:flex-start;pointer-events:none;min-width:0}
.center > *{pointer-events:auto}
.title{margin:0;font:500 28px/1.15 var(--font);letter-spacing:.01em;white-space:nowrap}
.subcap{margin-top:6px;font-size:12px;color:var(--l2);display:flex;align-items:center;gap:6px}
.subcap .i{color:var(--l3)}
.rail{margin-top:14px;display:inline-flex;align-items:center;height:56px;padding:0 8px;border-radius:999px}
.ri{display:flex;align-items:center;gap:10px;padding:0 14px;height:36px;white-space:nowrap;position:relative}
.ri + .ri::before{content:"";position:absolute;left:0;top:8px;bottom:8px;width:1px;background:rgba(255,255,255,.14)}
.ri-l{font-weight:500;font-size:13px}
.ri-s{font-size:12px;color:var(--green);min-width:26px;text-align:right}
.ri-s.offt{color:var(--l3)}
/* iOS-proportion switch 51:31 -> 46x28 */
.sw{width:46px;height:28px;border-radius:999px;position:relative;background:var(--fill);flex:none;transition:background .2s}
.sw::after{content:"";position:absolute;top:2px;left:2px;width:24px;height:24px;border-radius:50%;background:#fff;box-shadow:0 3px 8px rgba(0,0,0,.15),0 1px 1px rgba(0,0,0,.16),0 3px 1px rgba(0,0,0,.10);transition:left .2s}
.sw.on{background:var(--green)}
.sw.on::after{left:20px}
.sw.spin::after{background:transparent;box-shadow:none;border:2.5px solid rgba(255,255,255,.7);border-top-color:transparent;width:18px;height:18px;top:5px;left:5px;animation:rot .9s linear infinite}
@keyframes rot{to{transform:rotate(360deg)}}
.railcap{white-space:nowrap;align-self:flex-start;margin-top:8px;font-size:11.5px;color:var(--l2);line-height:1.5;display:flex;flex-direction:column}
.railcap .l1{display:flex;align-items:center;gap:5px}
.railcap .i{color:var(--l3)}
.railcap.alert .l1{color:#FFB066}.railcap.alert .l1 .i{color:var(--orange)}
.railcap .l2{color:var(--l3);padding-left:19px}
.linkpill{position:absolute;left:50%;bottom:12px;transform:translateX(-50%);display:flex;align-items:center;gap:5px;height:48px;padding:0 7px 0 16px;border-radius:999px;white-space:nowrap}
.linkpill > .i{color:var(--accent-t);margin-right:6px}
.url{font:400 12.5px/1 var(--mono);color:var(--l1);margin-right:10px;letter-spacing:-.01em}
.url span{color:var(--l2)}
.pbtn{position:relative;height:32px;display:inline-flex;align-items:center;gap:6px;padding:0 13px;border-radius:999px;font-size:12.5px;font-weight:500;color:var(--l1);background:rgba(255,255,255,.10);box-shadow:inset 0 .5px 0 rgba(255,255,255,.28)}
.pbtn:hover{background:rgba(255,255,255,.17)}
.pbtn .i{color:var(--l2)}
.pbtn.pri{background:linear-gradient(180deg,#8E73FF,#6A4AF0);color:#fff;box-shadow:inset 0 1px 0 rgba(255,255,255,.4),0 2px 8px rgba(106,74,240,.45)}
.pbtn.pri .i{color:#fff}

/* chart */
.cChart{grid-column:2;grid-row:2;padding:16px 18px 12px;display:flex;flex-direction:column}
.legend{display:flex;align-items:center;gap:14px;margin-left:14px}
.legend span{display:flex;align-items:center;gap:6px;font-size:12px;color:var(--l2)}
.legend i{width:8px;height:8px;border-radius:50%}
.drop{margin-left:auto;height:28px;display:flex;align-items:center;gap:6px;padding:0 8px 0 12px;border-radius:var(--r-btn);font-size:12.5px;font-weight:500;background:var(--fill3);box-shadow:inset 0 .5px 0 rgba(255,255,255,.12)}
.drop .i{color:var(--l2)}
#chart{flex:1;min-height:0;width:100%;margin-top:6px;overflow:visible}
#scrub{height:26px;width:100%;flex:none;margin-top:4px;overflow:visible}

/* ===== R top ===== */
.cNow{grid-column:3;grid-row:1;padding:16px 16px 12px;display:flex;flex-direction:column}
.cNow .ch .tx{margin-left:auto}
.tbl{margin-top:10px}
.tr{display:grid;grid-template-columns:76px 58px minmax(0,1fr) 74px 54px;align-items:center;column-gap:5px;position:relative}
.tr.th{height:26px;font-size:11px;font-weight:500;color:var(--l3);border-bottom:1px solid var(--sep)}
.tr.td{height:52px}
.tr.td::after{content:"";position:absolute;left:33px;right:0;bottom:0;height:1px;background:var(--sep)}
.tr.td:hover{background:rgba(255,255,255,.04);border-radius:8px}
.who{display:flex;align-items:center;gap:8px;font-weight:500;white-space:nowrap}
.who b{width:25px;height:25px;border-radius:50%;display:grid;place-items:center;font:500 11px/1 var(--font);flex:none;color:#fff}
.dev{display:flex;align-items:center;gap:5px;color:var(--l2);white-space:nowrap}
.loc{display:flex;flex-direction:column;line-height:1.3;min-width:0}
.loc .ip{font:400 10.5px/1.3 var(--mono);color:var(--l3);white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.rem{display:flex;align-items:center;gap:6px;white-space:nowrap}
.mini{width:34px;height:4px;border-radius:2px;background:var(--fill3);position:relative;overflow:hidden;flex:none}
.mini i{position:absolute;left:0;top:0;bottom:0;border-radius:2px}
.tr .tx{justify-self:end;font-size:12.5px;padding:5px 4px}
.empty{height:48px;display:flex;align-items:center;gap:8px;justify-content:center;color:var(--l3);font-size:12.5px;border-bottom:1px solid var(--sep)}
.sub{margin-top:12px}
.req{height:42px;display:flex;align-items:center;gap:9px;padding:0 6px 0 9px;border-radius:var(--r-in);background:rgba(255,255,255,.06);box-shadow:inset 0 0 0 .5px rgba(255,255,255,.08)}
.req .sq{--tc:var(--indigo);width:24px;height:24px}
.req .t{flex:1;font-size:12.5px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;font-weight:500}
.req .t span{color:var(--l2);font-weight:400}
.alarm{height:46px;display:flex;align-items:center;gap:9px;padding:0 7px 0 9px;border-radius:var(--r-in);background:linear-gradient(90deg,rgba(255,66,69,.34),rgba(255,66,69,.12));box-shadow:inset 0 0 0 1px rgba(255,66,69,.5),inset 0 1px 0 rgba(255,255,255,.14),0 0 22px rgba(255,66,69,.28);color:#fff}
.alarm .sq{--tc:var(--red);width:26px;height:26px;border-radius:7px}
.alarm .t{flex:1;font-size:12.5px;font-weight:500;white-space:nowrap}
.alarm .t span{font-weight:400;opacity:.82}
.alarm .tx{color:#fff;background:rgba(255,255,255,.18);padding:6px 13px;border-radius:999px;box-shadow:inset 0 .5px 0 rgba(255,255,255,.4)}
.rec{display:flex;flex-direction:column;flex:1;min-height:0;overflow:hidden;-webkit-mask-image:linear-gradient(to bottom,#000 calc(100% - 22px),transparent);mask-image:linear-gradient(to bottom,#000 calc(100% - 22px),transparent)}
.sub.recent{flex:1;min-height:60px;display:flex;flex-direction:column}
.rr{flex:none;height:29px;display:flex;align-items:center;gap:10px;font-size:12px;border-bottom:1px solid var(--sep);padding:0 4px}
.rr .tm{font:400 11px/1 var(--mono);color:var(--l3);width:38px}
.rr .w{flex:1;color:var(--l2);white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.rr .w b{color:var(--l1);font-weight:500}
.res{font-size:11.5px;display:flex;align-items:center;gap:5px;white-space:nowrap}
.res i{width:6px;height:6px;border-radius:50%}
.foot{margin-top:8px;padding-top:9px;display:flex;align-items:center}
.foot .tx{margin-left:auto;display:flex;align-items:center;gap:2px}

/* ===== R bottom ===== */
.cChk{grid-column:3;grid-row:2;padding:16px 16px 14px;display:flex;flex-direction:column}
.cChk .ch .tx{margin-left:auto}
.chk3{flex:1;min-height:0;display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:8px;margin-top:10px}
.ck{position:relative;overflow:hidden;border-radius:var(--r-in);background:rgba(255,255,255,.06);box-shadow:inset 0 0 0 .5px rgba(255,255,255,.08),inset 0 1px 0 rgba(255,255,255,.07);padding:11px 10px 10px;display:flex;flex-direction:column;min-width:0}
.ck::before{content:"";position:absolute;left:-20%;right:-20%;bottom:-66%;height:100%;border-radius:50%;background:radial-gradient(closest-side,var(--gc),transparent);opacity:.5;pointer-events:none}
.ck > *{position:relative}
.ck-h{display:flex;align-items:center;gap:7px}
.ck-n{font-weight:500;font-size:13px;white-space:nowrap}
.ck-s{margin-top:8px;font:500 16px/1.1 var(--font);color:var(--sc,var(--green));white-space:nowrap}
.tl2{margin-top:8px;display:flex;flex-direction:column;position:relative;padding-left:13px}
.tl2::before{content:"";position:absolute;left:3px;top:6px;bottom:18px;width:1px;background:rgba(255,255,255,.16)}
.tp{position:relative;padding-bottom:4px}
.tp::before{content:"";position:absolute;left:-13px;top:4px;width:7px;height:7px;border-radius:50%;background:var(--l4)}
.tp.ok::before{background:var(--green)}.tp.err::before{background:var(--red)}.tp.warn::before{background:var(--orange)}
.tp .k{font-size:10.5px;color:var(--l3);line-height:1.25}
.tp .v{font-size:12px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;line-height:1.3}
.ck-c{font-size:10.5px;color:var(--l3);white-space:nowrap;overflow:hidden;text-overflow:ellipsis;margin-top:1px}
.ck-c.mono{font:400 9.5px/1.3 var(--mono);letter-spacing:-.2px}
.ck .cbtn{margin-top:auto;height:28px;border-radius:var(--r-btn);font-size:12px;font-weight:500;color:var(--l1);background:rgba(255,255,255,.12);box-shadow:inset 0 .5px 0 rgba(255,255,255,.3);display:flex;align-items:center;justify-content:center;gap:4px}
.ck .cbtn:hover{background:rgba(255,255,255,.18)}
.ck .cbtn.fill{background:linear-gradient(180deg,#8E73FF,#6A4AF0);color:#fff;box-shadow:inset 0 1px 0 rgba(255,255,255,.4),0 2px 8px rgba(106,74,240,.45)}
.ck .cnote{margin-top:auto;height:28px;display:flex;align-items:center;gap:5px;font-size:11px;color:var(--l3)}

/* scene bits */
.flow{animation:flow 1.4s linear infinite}
@keyframes flow{to{stroke-dashoffset:-24}}
.pulse{animation:pulse 1.6s ease-out infinite;transform-box:fill-box;transform-origin:center}
@keyframes pulse{0%{opacity:.7;transform:scale(.6)}100%{opacity:0;transform:scale(2.2)}}
.node .edge{transition:stroke-opacity .15s}
.node:hover{filter:brightness(1.15)}
.lbl text{font-family:var(--font)}

/* ===== macOS alert (code dialog) ===== */
.scrim{position:absolute;inset:0;background:rgba(0,0,0,.42);z-index:20;display:none;align-items:center;justify-content:center;border-radius:var(--r-win)}
body.dlg .scrim{display:flex}
.dialog{width:300px;padding:22px 20px 16px;border-radius:22px;text-align:center;background:linear-gradient(180deg,rgba(62,58,88,.80),rgba(40,37,62,.80));-webkit-backdrop-filter:blur(40px) saturate(180%);backdrop-filter:blur(40px) saturate(180%);
  box-shadow:inset 0 1px 0 rgba(255,255,255,.35),inset 0 0 0 .5px rgba(255,255,255,.2),0 0 0 .5px rgba(0,0,0,.5),0 24px 64px rgba(0,0,0,.55)}
.dialog .aic{width:60px;height:60px;margin:0 auto 10px;display:block;filter:drop-shadow(0 4px 8px rgba(0,0,0,.4))}
.dialog h3{margin:0;font:500 13px/1.3 var(--font);letter-spacing:-.006em}
.dialog p{margin:4px 0 14px;color:var(--l2);font-size:11.5px}
.digits{display:flex;gap:8px;justify-content:center}
.dg{width:44px;height:50px;border-radius:10px;display:grid;place-items:center;font:500 24px/1 var(--font);background:rgba(0,0,0,.28);box-shadow:inset 0 0 0 .5px rgba(255,255,255,.2),inset 0 1px 2px rgba(0,0,0,.35)}
.dg.cur{box-shadow:inset 0 0 0 1px rgba(255,255,255,.2),0 0 0 3.5px rgba(139,108,255,.6)}
.dg.cur::after{content:"";width:2px;height:24px;background:var(--accent-t);border-radius:1px}
.dmeta{margin-top:12px;font-size:11px;color:var(--l2);display:flex;flex-direction:column;align-items:center;gap:2px}
.dmeta .tx{font-size:11.5px;padding:3px 6px}
.dact{margin-top:12px;display:flex;gap:8px}
.dact button{flex:1;height:28px;border-radius:999px;font-weight:500;font-size:13px;background:rgba(255,255,255,.14);box-shadow:inset 0 .5px 0 rgba(255,255,255,.35)}
.dact .prim{background:linear-gradient(180deg,#8E73FF,#6A4AF0);color:#fff;font-weight:500;box-shadow:inset 0 1px 0 rgba(255,255,255,.4),0 2px 8px rgba(106,74,240,.5)}

/* ===== 1280 class ===== */
@media (max-width:1360px){
  :root{--lw:300px;--rw:360px;--bh:228px}
  .loc .ip{display:none}
  #gauge{width:196px;height:172px}
  .g-center{top:52px}.g-big{font-size:34px}
  .tile{height:72px;padding:9px 11px}
  .tv b{font-size:21px}
  .bars{gap:9px}
  .tr{grid-template-columns:68px 54px minmax(0,1fr) 60px 52px}
  .mini{width:26px}
  .tr.td{height:44px}
  .title{font-size:25px}
  .seg button{padding:0 11px}
  .brand b{display:none}
  .ck-c{display:none}
  .tp .v{font-size:11px}
  .linkpill .pbtn:not(.pri){width:32px;padding:0;justify-content:center;font-size:0;gap:0}
  .url{font-size:11.5px}
  .ri{padding:0 10px;gap:8px}
  .rail{height:52px}
  .tx{font-size:12.5px}
}
@media (max-height:840px){.sub{margin-top:9px}}
@media (max-width:900px){
  html,body{overflow:auto}
  .win{position:relative;inset:auto;margin:8px;min-height:0}
  .body{display:flex;flex-direction:column;padding:8px 12px 16px}
  .center{order:1}.linkpill{position:static;transform:none;margin-top:10px}
  .cL{order:2}.scene-layer{order:3;margin:0;height:260px}.cNow{order:4}.cChart{order:5;height:260px}.cChk{order:6;height:260px}
  .seg{overflow-x:auto;max-width:46vw}
}
/* ===== sidebar (Liquid Glass, bowed edges) ===== */
.mscrim{position:absolute;inset:0;z-index:14;background:rgba(6,4,14,.22);display:none}
.shd{position:absolute;left:0;top:0;z-index:14;pointer-events:none;overflow:visible;display:none}
.side{position:absolute;left:12px;top:60px;bottom:12px;width:304px;z-index:15;display:none;
  background:linear-gradient(180deg,rgba(80,68,138,.42),rgba(40,34,80,.50) 55%,rgba(36,30,78,.58));
  -webkit-backdrop-filter:blur(34px) saturate(190%) brightness(.92);backdrop-filter:blur(34px) saturate(190%) brightness(.92);color:var(--l1)}
body.menu .side,body.menu .mscrim,body.menu .shd{display:block}
.side::before{content:"";position:absolute;inset:0;pointer-events:none;
  background:radial-gradient(130% 44% at 50% 106%,rgba(160,128,255,.95),rgba(100,78,240,.45) 46%,transparent 74%),
             radial-gradient(60% 24% at 12% 102%,rgba(60,211,254,.30),transparent 70%)}
.side::after{content:"";position:absolute;left:0;right:0;top:0;height:46%;pointer-events:none;background:linear-gradient(115deg,rgba(255,255,255,.16),rgba(255,255,255,0) 46%)}
.rim{position:absolute;inset:0;width:100%;height:100%;pointer-events:none;overflow:visible;z-index:3}
.sbody{position:absolute;inset:0;padding:20px 20px 18px;display:flex;flex-direction:column;z-index:2}
.s-top{display:flex;align-items:center;gap:10px;padding:0 4px 0 6px}
.s-top .ap{width:34px;height:34px;filter:drop-shadow(0 3px 6px rgba(0,0,0,.4))}
.s-top b{font:500 18px/1 var(--font);letter-spacing:.02em}
.sclose{margin-left:auto;width:30px;height:30px;border-radius:50%;display:grid;place-items:center;background:rgba(255,255,255,.12);box-shadow:inset 0 .5px 0 rgba(255,255,255,.4)}
.s-prof{display:flex;align-items:center;gap:10px;margin-top:20px;padding:10px 12px 10px 10px;border-radius:18px;background:rgba(255,255,255,.09);box-shadow:inset 0 0 0 .5px rgba(255,255,255,.16),inset 0 1px 0 rgba(255,255,255,.18)}
.av{position:relative;width:38px;height:38px;flex:none}
.av b{width:38px;height:38px;border-radius:50%;display:grid;place-items:center;font:500 15px/1 var(--font);background:linear-gradient(140deg,#9a82ff,#4F46E5);color:#fff;box-shadow:inset 0 1px 0 rgba(255,255,255,.4)}
.av i{position:absolute;right:-1px;bottom:-1px;width:11px;height:11px;border-radius:50%;background:var(--green);box-shadow:0 0 0 2.5px #2c2656}
.pn{display:flex;flex-direction:column;min-width:0;line-height:1.25}
.pn strong{font-size:14px;font-weight:500}
.pn span{font:400 10.5px/1.3 var(--mono);color:var(--l2);white-space:nowrap}
.s-prof em{margin-left:auto;font-style:normal;font-size:11px;font-weight:500;padding:3px 8px;border-radius:999px;background:rgba(48,209,88,.20);color:var(--green)}
.s-big{margin-top:20px;font:400 34px/1.1 var(--font);letter-spacing:.01em;display:flex;align-items:center;gap:10px}
.s-big u{width:16px;height:1.5px;background:rgba(255,255,255,.8);display:block;text-decoration:none}
.s-big s{text-decoration:none;color:var(--accent-t);margin-left:-9px}
.s-cap{margin:16px 4px 6px;padding-top:14px;border-top:1px solid rgba(255,255,255,.14);font-size:11px;font-weight:500;letter-spacing:.08em;color:var(--l3)}
.s-nav,.s-bot{display:flex;flex-direction:column;gap:2px}
.s-nav a,.s-bot a{display:flex;align-items:center;gap:11px;height:40px;padding:0 10px 0 6px;border-radius:14px;font-size:14px;font-weight:500;color:var(--l1);cursor:pointer;position:relative}
.s-nav a:hover,.s-bot a:hover{background:rgba(255,255,255,.07)}
.s-nav a.sel{background:linear-gradient(180deg,rgba(255,255,255,.22),rgba(255,255,255,.12));box-shadow:inset 0 .5px 0 rgba(255,255,255,.5),0 1px 3px rgba(0,0,0,.25);font-weight:500}
.chp{width:28px;height:28px;border-radius:8px;display:grid;place-items:center;color:#fff;flex:none;background:linear-gradient(180deg,color-mix(in srgb,var(--c) 78%,#fff),var(--c));box-shadow:inset 0 .5px 0 rgba(255,255,255,.5),0 1px 2px rgba(0,0,0,.3)}
.chv{margin-left:auto;color:var(--l3)}
.sub2{position:relative;margin:0 0 4px 20px;padding-left:20px;display:flex;flex-direction:column;gap:2px}
.sub2::before{content:"";position:absolute;left:0;top:0;bottom:18px;width:1px;background:rgba(255,255,255,.22)}
.s-nav .sub2 a{height:34px;font-size:13px;font-weight:400;color:var(--l2);padding:0 10px 0 12px;gap:8px;border-radius:999px}
.sub2 a i{position:absolute;left:-23px;top:50%;width:5px;height:5px;border-radius:50%;margin-top:-2.5px;background:rgba(255,255,255,.4)}
.sub2 a.sel2{color:#fff;font-weight:500;background:linear-gradient(180deg,rgba(255,255,255,.24),rgba(255,255,255,.13));box-shadow:inset 0 .5px 0 rgba(255,255,255,.5),0 1px 3px rgba(0,0,0,.25)}
.sub2 a.sel2 i{background:#fff;box-shadow:0 0 0 3px rgba(255,255,255,.2)}
.sub2 .chip{margin-left:auto;background:rgba(255,255,255,.2);color:#fff}
.s-note{margin-top:auto;display:flex;align-items:center;gap:10px;padding:11px 12px;border-radius:16px;background:rgba(255,255,255,.08);box-shadow:inset 0 0 0 .5px rgba(255,255,255,.16),inset 0 1px 0 rgba(255,255,255,.16);font-size:12px;line-height:1.35}
.s-note .sq{width:30px;height:30px;border-radius:9px;--tc:var(--green)}
.s-note.bad .sq{--tc:var(--red)}
.s-note strong{display:block;font-size:12.5px;font-weight:500}
.s-note span{color:var(--l2);font-size:11.5px}
.s-bot{margin-top:12px;padding-top:8px;border-top:1px solid rgba(255,255,255,.14)}
body.menu .top .tbtn0{background:rgba(255,255,255,.14);color:#fff}
/* ===== round 3: bold flat midnight palette ===== */
:root{
  --bg:#070A14; --base:#0B1020; --s1:#0F1B3D; --s2:#14275A;
  --blue:#2F5BFF; --blue2:#4C77FF; --purple:#5B2BD9; --purple2:#6B3FE8; --cyan:#00D2E0;
  --link:#6F95FF;
  --l2:rgba(235,238,250,.74); --l3:rgba(220,228,250,.56); --l4:rgba(220,228,250,.22);
  --sep:rgba(150,175,255,.14);
  --fill:rgba(120,130,160,.40); --fill3:rgba(120,140,200,.20); --fill4:rgba(120,140,200,.16);
  --accent:#2F5BFF; --accent-t:#6F95FF;
  --font:"Google Sans","Noto Sans KR","Malgun Gothic",system-ui,sans-serif;
  --mono:var(--font);
}
html,body{background:#04060D;font-family:var(--font);letter-spacing:0}
.win{background:linear-gradient(180deg,#0B1020,#070A14);box-shadow:0 0 0 .5px rgba(160,185,255,.30),0 0 0 1px rgba(0,0,0,.6),0 16px 48px rgba(0,0,0,.55)}
.win::before{background-image:radial-gradient(rgba(120,150,255,.5) 1px,transparent 1.4px);opacity:.22}
.top{background:rgba(11,16,32,.88);-webkit-backdrop-filter:blur(16px);backdrop-filter:blur(16px);box-shadow:none}
.brand b{font-weight:500;letter-spacing:.02em}
.seg{background:var(--s1);box-shadow:inset 0 0 0 1px rgba(150,175,255,.14)}
.seg button.on{background:var(--blue);box-shadow:none;font-weight:500;color:#fff}
.stat{background:rgba(48,209,88,.16);box-shadow:inset 0 0 0 1px rgba(48,209,88,.45)}
.stat i{box-shadow:none}
.stat.alert i{box-shadow:none}
/* glass: neutral midnight, crisp rim */
.lg{background:rgba(20,39,90,.62);-webkit-backdrop-filter:blur(14px) saturate(130%);backdrop-filter:blur(14px) saturate(130%);border:1px solid rgba(150,178,255,.28);
  box-shadow:inset 0 1px 0 rgba(255,255,255,.16),0 6px 18px rgba(0,0,0,.40)}
.lg::before{display:none}
.badge{box-shadow:0 0 0 2px #14275A}
.pop b{background:var(--purple)}
.scene-layer::after{display:none}
.card{background:rgba(15,27,61,.80);-webkit-backdrop-filter:blur(16px) saturate(130%);backdrop-filter:blur(16px) saturate(130%);
  border:1px solid rgba(130,160,255,.16);box-shadow:inset 0 1px 0 rgba(255,255,255,.05),0 8px 24px rgba(0,0,0,.35)}
.ch h2{font-weight:500;letter-spacing:-.005em}
.tx:hover{background:rgba(47,91,255,.22)}
.chip{background:rgba(47,91,255,.30);color:#B3C7FF;font-weight:500}
.sec-t{font-weight:500}
.tile,.ck,.req{background:var(--s2);box-shadow:none}
.tile::after{display:none}
.sq{background:var(--tc);box-shadow:none}
.tlb{font-weight:500}
.tv b{font-weight:500}
.track{background:rgba(255,255,255,.10)}
.g-big{font-weight:500;font-size:50px}
.g-center{top:93px}
#gauge{width:300px;height:262px}
.g-word{font-weight:500}
.title{font-weight:500;letter-spacing:-.01em}
.rail{height:56px}
.ri-l{font-weight:500}
.sw::after{box-shadow:0 2px 5px rgba(0,0,0,.35)}
.linkpill{border-radius:999px}
.pbtn{background:rgba(255,255,255,.12);box-shadow:none}
.pbtn.pri{background:var(--blue);box-shadow:none;color:#fff}
.drop{background:var(--s2);box-shadow:none}
.who b{background:var(--c,var(--blue));font-weight:500}
.alarm{background:#5A1417;box-shadow:inset 0 0 0 1px #FF4245,0 0 14px rgba(255,66,69,.35);font-weight:500}
.alarm .t{font-weight:500}
.alarm .tx{background:rgba(255,255,255,.18);box-shadow:none}
.ck::before{display:none}
.ck-n,.ck-s{font-weight:500}
.ck .cbtn{background:rgba(255,255,255,.12);box-shadow:none}
.ck .cbtn.fill{background:var(--blue);box-shadow:none}
.rr .w b{font-weight:500}
.scrim{background:rgba(3,6,16,.55)}
.dialog{background:rgba(15,27,61,.94);-webkit-backdrop-filter:blur(20px);backdrop-filter:blur(20px);box-shadow:inset 0 1px 0 rgba(255,255,255,.14),0 0 0 1px rgba(150,178,255,.30),0 24px 64px rgba(0,0,0,.6)}
.dialog h3{font-weight:500;font-size:14px}
.dg{background:#0B1020;box-shadow:inset 0 0 0 1px rgba(150,178,255,.30)}
.dg.cur{box-shadow:inset 0 0 0 1px var(--blue),0 0 0 3px rgba(47,91,255,.55)}
.dg.cur::after{background:#6F95FF}
.dg{font-weight:500}
.dact button{background:rgba(255,255,255,.12);box-shadow:none;font-weight:500}
.dact .prim{background:var(--blue);box-shadow:none}
/* sidebar */
.mscrim{background:rgba(3,6,16,.35)}
.side{background:rgba(11,22,52,.80);-webkit-backdrop-filter:blur(22px) saturate(130%);backdrop-filter:blur(22px) saturate(130%)}
.side::before{background:linear-gradient(0deg,rgba(91,43,217,.55),rgba(47,91,255,.18) 14%,transparent 30%)}
.side::after{display:none}
.s-top b{font-weight:500}
.sclose{background:rgba(255,255,255,.12);box-shadow:none}
.s-prof{background:rgba(255,255,255,.06);box-shadow:inset 0 0 0 1px rgba(150,178,255,.20)}
.av b{background:var(--purple);box-shadow:none;font-weight:500}
.av i{box-shadow:0 0 0 2.5px #0F1B3D}
.pn strong{font-weight:500}.pn span{font-family:var(--font)}
.s-prof em{font-weight:500}
.s-big{font-weight:400}
.s-big s{color:#6F95FF}
.s-cap{font-weight:500;letter-spacing:.04em}
.s-nav a,.s-bot a{font-weight:500}
.s-nav a.sel{background:var(--blue);box-shadow:none;font-weight:500}
.chp{background:var(--c);box-shadow:none}
.sub2 a.sel2{background:rgba(255,255,255,.14);box-shadow:inset 0 0 0 1px rgba(150,178,255,.35);font-weight:500}
.sub2 a.sel2 i{box-shadow:none}
.s-nav .sub2 a{font-weight:400}
.s-note{background:rgba(255,255,255,.06);box-shadow:inset 0 0 0 1px rgba(150,178,255,.20)}
.s-note strong{font-weight:500}
body.menu .top .tbtn0{background:var(--s2)}
@media (max-width:1360px){#gauge{width:240px;height:210px}.g-center{top:72px}.g-big{font-size:42px}}

/* ===== 11-17 실제 창으로 옮기며 덧붙인 것 (시안 3 아래에 이어 붙임) ===== */
[hidden]{display:none !important}
html,body{user-select:none;-webkit-user-select:none}
input,select,textarea{user-select:text;-webkit-user-select:text}
/* 창: 시안의 바깥 여백 · 둥근 모서리는 빼고 창 전체를 채운다 */
.win{inset:0;border-radius:0;min-height:0;box-shadow:inset 0 0 0 1px rgba(150,178,255,.22)}
.scrim{border-radius:0}
body.native .tl{display:none}
body.native .top{padding-left:14px}
.tl{margin-right:8px}
.tl button{width:12px;height:12px;border-radius:50%;display:block;position:relative;box-shadow:inset 0 0 0 .5px rgba(0,0,0,.28);padding:0}
.tl button:nth-child(1){background:#FF5F57}.tl button:nth-child(2){background:#FEBC2E}.tl button:nth-child(3){background:#28C840}
.tl button svg{position:absolute;inset:0;width:12px;height:12px;opacity:0;stroke:rgba(0,0,0,.62);stroke-width:1.5;fill:none;stroke-linecap:round}
.tl:hover button svg{opacity:1}
body.blur .tl button{background:#3a4258}
.top{cursor:default}
.rz{position:absolute;z-index:60;display:none}
body.frame .rz{display:block}
body.max .rz{display:none}
.rz.z-n,.rz.z-s{left:10px;right:10px;height:5px;cursor:ns-resize}.rz.z-n{top:0}.rz.z-s{bottom:0}
.rz.z-e,.rz.z-w{top:10px;bottom:10px;width:5px;cursor:ew-resize}.rz.z-e{right:0}.rz.z-w{left:0}
.rz.z-ne,.rz.z-nw,.rz.z-se,.rz.z-sw{width:10px;height:10px}
.rz.z-ne{top:0;right:0;cursor:nesw-resize}.rz.z-nw{top:0;left:0;cursor:nwse-resize}
.rz.z-se{bottom:0;right:0;cursor:nwse-resize}.rz.z-sw{bottom:0;left:0;cursor:nesw-resize}
/* 위쪽 막대 */
.seg button,.stat,.grp,.pop,.ibtn,.tbtn0{cursor:pointer}
.stat{cursor:default}
.stat.off{background:rgba(150,160,190,.16);color:var(--l2);box-shadow:inset 0 0 0 1px rgba(150,160,190,.35)}
.stat.off i{background:#8E8E93}
.live{font-size:11.5px;color:var(--l3);display:inline-flex;align-items:center;gap:5px;margin-left:8px}
.live i{width:6px;height:6px;border-radius:50%;background:var(--green);animation:blink 2.4s ease-in-out infinite}
.live.stale{color:#FFB066}.live.stale i{background:var(--orange);animation:none}
@keyframes blink{50%{opacity:.35}}
.pop{cursor:default}
.hint{color:var(--l3);font-size:11.5px}
/* 화면 (탭) */
.view{display:none;flex:1;min-height:0}
.view.on{display:grid}
#v-ov.view.on{display:grid}
.page{grid-template-columns:minmax(0,1fr) minmax(0,1fr);grid-auto-rows:min-content;align-content:start;gap:14px;padding:14px 18px 18px;overflow-y:auto;position:relative;z-index:1;scrollbar-width:thin;scrollbar-color:rgba(150,178,255,.3) transparent}
.page.one{grid-template-columns:minmax(0,1fr);max-width:1100px;width:100%;margin:0 auto}
.page .card{padding:16px 18px}
.page .card{align-self:start}
.page .card.tall{align-self:stretch}
.page .tr{grid-template-columns:150px 96px minmax(0,1fr) 150px 80px}
.page .card.span2{grid-column:1/-1}
.page .card.tall{grid-row:span 2}
.card-h{display:flex;align-items:center;gap:10px;min-height:24px;margin-bottom:10px;flex-wrap:wrap}
.card-h h2{margin:0;font:500 15px/1 var(--font);letter-spacing:-.005em}
.card-h .sp{flex:1}
.btnrow{display:flex;gap:8px;flex-wrap:wrap;align-items:center}
.b2{height:30px;padding:0 13px;border-radius:var(--r-btn);font-size:12.5px;font-weight:500;color:var(--l1);background:rgba(255,255,255,.12);display:inline-flex;align-items:center;gap:6px;white-space:nowrap}
.b2:hover{background:rgba(255,255,255,.19)}
.b2.pri{background:var(--blue);color:#fff}.b2.pri:hover{background:var(--blue2)}
.b2.red{color:#FF8386}.b2.red:hover{background:rgba(255,66,69,.16)}
.b2.sm{height:26px;padding:0 10px;font-size:12px}
.b2:disabled{opacity:.45;cursor:default}
body.busy .b2,body.busy .tx,body.busy .pbtn,body.busy .cbtn,body.busy .sw{pointer-events:none;opacity:.6}
.kv2{display:grid;grid-template-columns:132px minmax(0,1fr);gap:0;font-size:13px}
.kv2 > *{padding:10px 0;border-bottom:1px solid var(--sep);min-width:0}
.kv2 dt{color:var(--l2);margin:0}
.kv2 dd{margin:0;color:var(--l1)}
.kv2 dd.warn{color:#FFB066}.kv2 dd.ok{color:#5BE07E}.kv2 dd.err{color:#FF8386}
.kv2 dt:nth-last-child(2),.kv2 dd:last-child{border-bottom:0}
.lrow{display:flex;align-items:center;gap:12px;min-height:54px;padding:8px 2px;border-bottom:1px solid var(--sep)}
.lrow:last-child{border-bottom:0}
.lrow .tx2{flex:1;min-width:0}
.lrow .t1{font-weight:500;font-size:13.5px;display:flex;align-items:center;gap:7px;flex-wrap:wrap}
.lrow .t2{font-size:12px;color:var(--l2);margin-top:2px;line-height:1.45}
.lrow .acts{display:flex;gap:6px;flex-wrap:wrap;justify-content:flex-end}
.bdg{display:inline-flex;align-items:center;height:18px;padding:0 8px;border-radius:999px;font-size:11px;font-weight:500;background:var(--fill4);color:var(--l2);white-space:nowrap}
.bdg.blue{background:rgba(47,91,255,.30);color:#B3C7FF}
.bdg.amber{background:rgba(255,146,48,.18);color:#FFB066}
.bdg.red{background:rgba(255,66,69,.18);color:#FF8386}
.bdg.green{background:rgba(48,209,88,.16);color:#5BE07E}
.od{width:8px;height:8px;border-radius:50%;background:#48484A;flex:none}
.od.on{background:var(--green);box-shadow:0 0 0 3px rgba(48,209,88,.18)}
.od.warn{background:var(--orange)}.od.err{background:var(--red)}
.av2{width:30px;height:30px;border-radius:50%;display:grid;place-items:center;font:500 12.5px/1 var(--font);color:#fff;flex:none}
/* 스위치 줄 */
.srow{display:flex;align-items:center;gap:14px;min-height:56px;padding:9px 2px;border-bottom:1px solid var(--sep)}
.srow:last-child{border-bottom:0}
.srow .tx2{flex:1;min-width:0}
.srow .t1{font-weight:500;font-size:13.5px}
.srow .t2{font-size:12px;color:var(--l2);margin-top:2px}
button.sw{border:0;padding:0;cursor:pointer}
button.sw:disabled{opacity:.4;cursor:not-allowed}
.sw.sm{width:40px;height:24px}.sw.sm::after{width:20px;height:20px}.sw.sm.on::after{left:18px}
.sw.sm.spin::after{width:15px;height:15px;top:4px;left:4px}
.sw.wait::after{animation:blink .8s ease-in-out infinite}
.ri .sw{outline:none}
.ri .sw:focus-visible,.b2:focus-visible,.tx:focus-visible,.pbtn:focus-visible,.cbtn:focus-visible,button:focus-visible{outline:2px solid #6F95FF;outline-offset:2px}
.ri-s.dim{color:var(--l3)}
/* 칩 · 구분 버튼 · 입력 */
.segc{display:inline-flex;padding:2px;border-radius:999px;background:var(--s1);box-shadow:inset 0 0 0 1px rgba(150,175,255,.14)}
.segc button{height:26px;padding:0 13px;border-radius:999px;font-size:12.5px;font-weight:500;color:var(--l2)}
.segc button:hover{color:var(--l1)}
.segc button.on{background:var(--blue);color:#fff}
.sel2{font:inherit;font-size:12.5px;color:var(--l1);background:var(--s1);border:1px solid rgba(150,175,255,.22);border-radius:var(--r-btn);height:28px;padding:0 8px}
.sel2:focus,.inp:focus{outline:none;border-color:var(--blue2)}
.inp{font:inherit;font-size:13px;color:var(--l1);background:#0B1020;border:1px solid rgba(150,175,255,.22);border-radius:var(--r-btn);padding:7px 10px;min-width:0;width:100%}
.rng{-webkit-appearance:none;appearance:none;height:6px;border-radius:999px;background:rgba(255,255,255,.14);width:220px;outline:none}
.rng::-webkit-slider-thumb{-webkit-appearance:none;width:20px;height:20px;border-radius:50%;background:#fff;box-shadow:0 2px 5px rgba(0,0,0,.4);cursor:pointer}
.setv{min-width:56px;text-align:right;font-weight:500;font-size:13px}
.form{display:grid;grid-template-columns:1fr 1fr;gap:8px;margin-top:6px}
.form .full{grid-column:1/-1}
.form .ttl{grid-column:1/-1;font-size:13px;font-weight:500}
.form .opt{grid-column:1/-1;font-size:12px;color:var(--l2)}
.form .btnrow{grid-column:1/-1}
/* 목록 · 표 */
.lt{width:100%;border-collapse:collapse;font-size:12.5px}
.lt th{height:28px;text-align:left;font-size:11px;font-weight:500;color:var(--l3);border-bottom:1px solid var(--sep);padding:0 6px;position:sticky;top:0;background:#0F1B3D;z-index:1}
.lt td{height:34px;padding:0 6px;border-bottom:1px solid var(--sep);white-space:nowrap;overflow:hidden;text-overflow:ellipsis;max-width:220px}
.lt tr:hover td{background:rgba(255,255,255,.03)}
.lt .res{font-size:12px}
.logbox{max-height:calc(100vh - 250px);overflow-y:auto;scrollbar-width:thin;scrollbar-color:rgba(150,178,255,.3) transparent}
.chipb{height:26px;padding:0 12px;border-radius:999px;font-size:12.5px;font-weight:500;color:var(--l2);background:var(--fill4)}
.chipb.on{background:var(--blue);color:#fff}
.kn{border-radius:var(--r-in);background:var(--s2);padding:11px 13px;margin-bottom:9px}
.kn h3{margin:0;font:500 13.5px/1 var(--font);display:flex;align-items:center;gap:8px}
.kn .k{font-size:11px;color:var(--l3);margin:9px 0 3px;font-weight:500}
.kn ul{list-style:none;margin:0;padding:0;font-size:12.5px;color:var(--l2)}
.kn li{padding:2px 0;overflow-wrap:anywhere}
.kn li.none{color:var(--l3)}
pre.errlog{white-space:pre-wrap;overflow-wrap:anywhere;font:11.5px/1.5 Consolas,"Google Sans Code",monospace;color:var(--l2);background:#0B1020;border:1px solid rgba(150,175,255,.18);border-radius:var(--r-btn);padding:10px 12px;margin:6px 0 14px;max-height:300px;overflow:auto;user-select:text;-webkit-user-select:text}
.bigtiles{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:10px}
.quiet{color:var(--l3);font-size:12.5px}
.ckbig{display:flex;flex-direction:column;gap:2px}
.ckbig .stw{font:500 22px/1.2 var(--font);color:var(--sc,#30D158);margin:2px 0 8px}
/* 토스트 · 알림 팝오버 */
.toast{position:absolute;left:50%;bottom:18px;transform:translate(-50%,16px);max-width:min(720px,80%);z-index:40;padding:10px 18px;border-radius:999px;font-size:13px;font-weight:500;opacity:0;pointer-events:none;transition:opacity .18s,transform .18s;
  background:rgba(20,39,90,.96);border:1px solid rgba(150,178,255,.35);box-shadow:0 8px 28px rgba(0,0,0,.5);text-align:center}
.toast.show{opacity:1;transform:translate(-50%,0)}
.toast.bad{background:#5A1417;border-color:#FF4245;color:#FFE4E4}
.bellpop{position:absolute;right:100px;top:56px;width:340px;z-index:30;border-radius:16px;padding:12px;display:none;background:rgba(15,27,61,.97)}
.bellpop.on{display:block}
.bellpop h4{margin:2px 4px 8px;font:500 13px/1 var(--font)}
.al{display:flex;align-items:center;gap:10px;padding:8px 6px;border-top:1px solid var(--sep);font-size:12.5px}
.al:first-of-type{border-top:0}
.al .m{flex:1;min-width:0}.al .m b{font-weight:500;display:block}.al .m span{color:var(--l2);font-size:11.5px}
.al .bdot{width:8px;height:8px;border-radius:50%;flex:none;background:var(--orange)}
.al .bdot.err{background:var(--red)}
.subcap .tx{margin-left:6px;padding:3px 8px;font-size:12px;background:rgba(47,91,255,.28);color:#CFDBFF;border-radius:999px}
/* 대화 상자 */
.dialog{position:relative}
.dialog .dact .dng{background:#C4262A;color:#fff}
.dialog .dact button{cursor:pointer}
.dg.bad{box-shadow:inset 0 0 0 1px var(--red),0 0 0 3px rgba(255,66,69,.35)}
.digits{position:relative}
.digits input{position:absolute;inset:0;width:100%;height:100%;opacity:0;cursor:text;font-size:20px}
.dmeta.bad{color:#FF8386}
/* 개요 안의 작은 보정 */
.tr .tx.grey[disabled]{opacity:.4}
.cNow .tr{grid-template-columns:88px 56px minmax(0,1fr) 72px 54px}
.who .nm{display:flex;flex-direction:column;line-height:1.2;min-width:0}
.who .nm span:first-child{overflow:hidden;text-overflow:ellipsis}
.who .nm small{font-size:10px;font-weight:400;color:var(--l3);white-space:nowrap}
.tr.td > .who{min-width:0}
.req .t{min-width:0}
.rr .tm{width:46px}
.cNow .sub:first-of-type{margin-top:10px}
.cNow{overflow:hidden}
.cNow .scroll{flex:1;min-height:0;overflow:hidden;display:flex;flex-direction:column}
.kind-note{font-size:11.5px;color:var(--l3);margin-top:8px}
.center .subcap{min-height:20px}
@media (max-height:780px){
  .cL{padding:14px 16px;gap:6px}
  #gauge{width:196px;height:172px}.g-center{top:62px}.g-big{font-size:38px}
  .tile{height:64px;padding:8px 11px}.tv b{font-size:20px}
  .bars{gap:8px}.bar-h{margin-bottom:4px}
  .legend6{margin-top:-8px}
  .rail{height:50px}
  .title{font-size:24px}
}
@media (max-width:1360px){
  .cNow .tr{grid-template-columns:96px 26px minmax(0,1fr) 62px 50px}
  .cNow .tr .dev{font-size:0;gap:0}
  .bellpop{right:80px}
  .kv2{grid-template-columns:110px minmax(0,1fr)}
  .logbox{max-height:calc(100vh - 230px)}
}

/* 1200 폭(창 최소)까지 줄어들 때 */
@media (max-width:1260px){
  :root{--lw:280px;--rw:330px}
  .ri{padding:0 8px;gap:6px}
  .ri-l{font-size:12.5px}
  .ri .sw{width:40px;height:24px}.ri .sw::after{width:20px;height:20px}.ri .sw.on::after{left:18px}
  .ri .sw.spin::after{width:15px;height:15px;top:4px;left:4px}
  .rail{height:48px;padding:0 4px}
  .title{font-size:23px}
  .cNow .tr{grid-template-columns:80px 22px minmax(0,1fr) 50px 58px}
  .cNow{padding:14px 14px 10px}
  .tr .tx{font-size:12px}
  #gauge{width:180px;height:160px}.g-center{top:56px}.g-big{font-size:34px}
  .tiles{gap:8px}
  .bellpop{right:60px}
}
@media (max-height:780px){
  .subcap{margin-top:3px}
  .rail{margin-top:8px}
  .railcap{margin-top:5px}
  .linkpill{height:42px;bottom:8px}
  .pbtn{height:28px}
}

</style></head><body>
<svg width="0" height="0" style="position:absolute" aria-hidden="true"><symbol id="ap1" viewBox="0 0 1024 1024"><defs>
    <clipPath id="a2c"><path d="M924.0 512.0 L923.6 650.4 L922.6 694.5 L920.8 726.3 L918.3 751.9 L915.1 773.7 L911.2 792.6 L906.4 809.3 L901.0 824.2 L894.7 837.7 L887.6 849.8 L879.6 860.8 L870.7 870.7 L860.8 879.6 L849.8 887.6 L837.7 894.7 L824.2 901.0 L809.3 906.4 L792.6 911.2 L773.7 915.1 L751.9 918.3 L726.3 920.8 L694.5 922.6 L650.4 923.6 L512.0 924.0 L373.6 923.6 L329.5 922.6 L297.7 920.8 L272.1 918.3 L250.3 915.1 L231.4 911.2 L214.7 906.4 L199.8 901.0 L186.3 894.7 L174.2 887.6 L163.2 879.6 L153.3 870.7 L144.4 860.8 L136.4 849.8 L129.3 837.7 L123.0 824.2 L117.6 809.3 L112.8 792.6 L108.9 773.7 L105.7 751.9 L103.2 726.3 L101.4 694.5 L100.4 650.4 L100.0 512.0 L100.4 373.6 L101.4 329.5 L103.2 297.7 L105.7 272.1 L108.9 250.3 L112.8 231.4 L117.6 214.7 L123.0 199.8 L129.3 186.3 L136.4 174.2 L144.4 163.2 L153.3 153.3 L163.2 144.4 L174.2 136.4 L186.3 129.3 L199.8 123.0 L214.7 117.6 L231.4 112.8 L250.3 108.9 L272.1 105.7 L297.7 103.2 L329.5 101.4 L373.6 100.4 L512.0 100.0 L650.4 100.4 L694.5 101.4 L726.3 103.2 L751.9 105.7 L773.7 108.9 L792.6 112.8 L809.3 117.6 L824.2 123.0 L837.7 129.3 L849.8 136.4 L860.8 144.4 L870.7 153.3 L879.6 163.2 L887.6 174.2 L894.7 186.3 L901.0 199.8 L906.4 214.7 L911.2 231.4 L915.1 250.3 L918.3 272.1 L920.8 297.7 L922.6 329.5 L923.6 373.6Z"/></clipPath>
    <linearGradient id="a2bg" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#2F5BFF"/><stop offset="1" stop-color="#14287F"/></linearGradient>
    <linearGradient id="a2rim" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#fff" stop-opacity=".55"/><stop offset=".4" stop-color="#fff" stop-opacity=".06"/><stop offset="1" stop-color="#fff" stop-opacity=".2"/></linearGradient>
    <filter id="a2ds" x="-20%" y="-20%" width="140%" height="150%"><feDropShadow dx="0" dy="12" stdDeviation="12" flood-color="#030620" flood-opacity=".45"/></filter></defs>
    <g clip-path="url(#a2c)">
    <rect width="1024" height="1024" fill="url(#a2bg)"/>
    <circle cx="60" cy="1000" r="520" fill="#5B2BD9"/>
    <g filter="url(#a2ds)"><circle cx="512" cy="500" r="262" fill="none" stroke="#070A14" stroke-opacity=".35" stroke-width="74"/><path d="M305.5 661.3 A262 262 0 0 1 252.0 531.9" fill="none" stroke="#fff" stroke-width="74" stroke-linecap="round" opacity="1"/><path d="M252.0 468.1 A262 262 0 0 1 305.5 338.7" fill="none" stroke="#fff" stroke-width="74" stroke-linecap="round" opacity="1"/><path d="M350.7 293.5 A262 262 0 0 1 480.1 240.0" fill="none" stroke="#fff" stroke-width="74" stroke-linecap="round" opacity="1"/><path d="M543.9 240.0 A262 262 0 0 1 673.3 293.5" fill="none" stroke="#fff" stroke-width="74" stroke-linecap="round" opacity="1"/><path d="M718.5 338.7 A262 262 0 0 1 772.0 468.1" fill="none" stroke="#fff" stroke-width="74" stroke-linecap="round" opacity="1"/><path d="M772.0 531.9 A262 262 0 0 1 718.5 661.3" fill="none" stroke="#fff" stroke-width="74" stroke-linecap="round" opacity="0.38"/><rect x="442" y="422" width="26" height="150" rx="13" fill="#fff"/><rect x="498" y="422" width="26" height="150" rx="13" fill="#fff"/><rect x="554" y="422" width="26" height="150" rx="13" fill="#fff"/></g>
    <circle cx="512" cy="802" r="24" fill="#30D158"/>
    </g>
    <path d="M924.0 512.0 L923.6 650.4 L922.6 694.5 L920.8 726.3 L918.3 751.9 L915.1 773.7 L911.2 792.6 L906.4 809.3 L901.0 824.2 L894.7 837.7 L887.6 849.8 L879.6 860.8 L870.7 870.7 L860.8 879.6 L849.8 887.6 L837.7 894.7 L824.2 901.0 L809.3 906.4 L792.6 911.2 L773.7 915.1 L751.9 918.3 L726.3 920.8 L694.5 922.6 L650.4 923.6 L512.0 924.0 L373.6 923.6 L329.5 922.6 L297.7 920.8 L272.1 918.3 L250.3 915.1 L231.4 911.2 L214.7 906.4 L199.8 901.0 L186.3 894.7 L174.2 887.6 L163.2 879.6 L153.3 870.7 L144.4 860.8 L136.4 849.8 L129.3 837.7 L123.0 824.2 L117.6 809.3 L112.8 792.6 L108.9 773.7 L105.7 751.9 L103.2 726.3 L101.4 694.5 L100.4 650.4 L100.0 512.0 L100.4 373.6 L101.4 329.5 L103.2 297.7 L105.7 272.1 L108.9 250.3 L112.8 231.4 L117.6 214.7 L123.0 199.8 L129.3 186.3 L136.4 174.2 L144.4 163.2 L153.3 153.3 L163.2 144.4 L174.2 136.4 L186.3 129.3 L199.8 123.0 L214.7 117.6 L231.4 112.8 L250.3 108.9 L272.1 105.7 L297.7 103.2 L329.5 101.4 L373.6 100.4 L512.0 100.0 L650.4 100.4 L694.5 101.4 L726.3 103.2 L751.9 105.7 L773.7 108.9 L792.6 112.8 L809.3 117.6 L824.2 123.0 L837.7 129.3 L849.8 136.4 L860.8 144.4 L870.7 153.3 L879.6 163.2 L887.6 174.2 L894.7 186.3 L901.0 199.8 L906.4 214.7 L911.2 231.4 L915.1 250.3 L918.3 272.1 L920.8 297.7 L922.6 329.5 L923.6 373.6Z" fill="none" stroke="url(#a2rim)" stroke-width="5"/></symbol></svg>
<svg width="0" height="0" style="position:absolute" aria-hidden="true"><defs>
<symbol id="i-panel" viewBox="0 0 24 24"><rect width="18" height="18" x="3" y="3" rx="3"/><path d="M9 3v18"/></symbol>
<symbol id="i-bell" viewBox="0 0 24 24"><path d="M10.268 21a2 2 0 0 0 3.464 0"/><path d="M3.262 15.326A1 1 0 0 0 4 17h16a1 1 0 0 0 .74-1.673C19.41 13.956 18 12.499 18 8A6 6 0 0 0 6 8c0 4.499-1.411 5.956-2.738 7.326"/></symbol>
<symbol id="i-sliders" viewBox="0 0 24 24"><line x1="21" x2="14" y1="4" y2="4"/><line x1="10" x2="3" y1="4" y2="4"/><line x1="21" x2="12" y1="12" y2="12"/><line x1="8" x2="3" y1="12" y2="12"/><line x1="21" x2="16" y1="20" y2="20"/><line x1="12" x2="3" y1="20" y2="20"/><line x1="14" x2="14" y1="2" y2="6"/><line x1="8" x2="8" y1="10" y2="14"/><line x1="16" x2="16" y1="18" y2="22"/></symbol>
<symbol id="i-moon" viewBox="0 0 24 24"><path d="M12 3a6 6 0 0 0 9 9 9 9 0 1 1-9-9Z"/></symbol>
<symbol id="i-down" viewBox="0 0 24 24"><path d="m6 9 6 6 6-6"/></symbol>
<symbol id="i-right" viewBox="0 0 24 24"><path d="m9 18 6-6-6-6"/></symbol>
<symbol id="i-left" viewBox="0 0 24 24"><path d="m15 18-6-6 6-6"/></symbol>
<symbol id="i-users" viewBox="0 0 24 24"><path d="M16 21v-2a4 4 0 0 0-4-4H6a4 4 0 0 0-4 4v2"/><circle cx="9" cy="7" r="4"/><path d="M22 21v-2a4 4 0 0 0-3-3.87"/><path d="M16 3.13a4 4 0 0 1 0 7.75"/></symbol>
<symbol id="i-login" viewBox="0 0 24 24"><path d="M15 3h4a2 2 0 0 1 2 2v14a2 2 0 0 1-2 2h-4"/><path d="m10 17 5-5-5-5"/><path d="M15 12H3"/></symbol>
<symbol id="i-logout" viewBox="0 0 24 24"><path d="M9 21H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h4"/><path d="m16 17 5-5-5-5"/><path d="M21 12H9"/></symbol>
<symbol id="i-shieldalert" viewBox="0 0 24 24"><path d="M20 13c0 5-3.5 7.5-7.66 8.95a1 1 0 0 1-.67-.01C7.5 20.5 4 18 4 13V6a1 1 0 0 1 1-1c2 0 4.5-1.2 6.24-2.72a1.17 1.17 0 0 1 1.52 0C14.51 3.81 17 5 19 5a1 1 0 0 1 1 1z"/><path d="M12 8v4"/><path d="M12 16h.01"/></symbol>
<symbol id="i-shield" viewBox="0 0 24 24"><path d="M20 13c0 5-3.5 7.5-7.66 8.95a1 1 0 0 1-.67-.01C7.5 20.5 4 18 4 13V6a1 1 0 0 1 1-1c2 0 4.5-1.2 6.24-2.72a1.17 1.17 0 0 1 1.52 0C14.51 3.81 17 5 19 5a1 1 0 0 1 1 1z"/></symbol>
<symbol id="i-phone" viewBox="0 0 24 24"><rect width="14" height="20" x="5" y="2" rx="3"/><path d="M12 18h.01"/></symbol>
<symbol id="i-monitor" viewBox="0 0 24 24"><rect width="20" height="14" x="2" y="3" rx="2"/><path d="M8 21h8"/><path d="M12 17v4"/></symbol>
<symbol id="i-devices" viewBox="0 0 24 24"><path d="M18 8V6a2 2 0 0 0-2-2H4a2 2 0 0 0-2 2v7a2 2 0 0 0 2 2h8"/><path d="M10 19v-3.96"/><path d="M7 19h5"/><rect width="6" height="10" x="16" y="12" rx="2"/></symbol>
<symbol id="i-link" viewBox="0 0 24 24"><path d="M10 13a5 5 0 0 0 7.54.54l3-3a5 5 0 0 0-7.07-7.07l-1.72 1.71"/><path d="M14 11a5 5 0 0 0-7.54-.54l-3 3a5 5 0 0 0 7.07 7.07l1.71-1.71"/></symbol>
<symbol id="i-copy" viewBox="0 0 24 24"><rect width="14" height="14" x="8" y="8" rx="2"/><path d="M4 16c-1.1 0-2-.9-2-2V4c0-1.1.9-2 2-2h10c1.1 0 2 .9 2 2"/></symbol>
<symbol id="i-ext" viewBox="0 0 24 24"><path d="M15 3h6v6"/><path d="M10 14 21 3"/><path d="M18 13v6a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V8a2 2 0 0 1 2-2h6"/></symbol>
<symbol id="i-qr" viewBox="0 0 24 24"><rect width="5" height="5" x="3" y="3" rx="1"/><rect width="5" height="5" x="16" y="3" rx="1"/><rect width="5" height="5" x="3" y="16" rx="1"/><path d="M21 16h-3a2 2 0 0 0-2 2v3"/><path d="M21 21v.01"/><path d="M12 7v3a2 2 0 0 1-2 2H7"/><path d="M3 12h.01"/><path d="M12 3h.01"/><path d="M12 16v.01"/><path d="M16 12h1"/><path d="M21 12v.01"/><path d="M12 21v-1"/></symbol>
<symbol id="i-hourglass" viewBox="0 0 24 24"><path d="M5 22h14"/><path d="M5 2h14"/><path d="M17 22v-4.172a2 2 0 0 0-.586-1.414L12 12l-4.414 4.414A2 2 0 0 0 7 17.828V22"/><path d="M7 2v4.172a2 2 0 0 0 .586 1.414L12 12l4.414-4.414A2 2 0 0 0 17 6.172V2"/></symbol>
<symbol id="i-lock" viewBox="0 0 24 24"><rect width="18" height="11" x="3" y="11" rx="2"/><path d="M7 11V7a5 5 0 0 1 10 0v4"/></symbol>
<symbol id="i-warn" viewBox="0 0 24 24"><path d="m21.73 18-8-14a2 2 0 0 0-3.48 0l-8 14A2 2 0 0 0 4 21h16a2 2 0 0 0 1.73-3"/><path d="M12 9v4"/><path d="M12 17h.01"/></symbol>
<symbol id="i-drive" viewBox="0 0 24 24"><path d="M22 12H2"/><path d="M5.45 5.11 2 12v6a2 2 0 0 0 2 2h16a2 2 0 0 0 2-2v-6l-3.45-6.89A2 2 0 0 0 16.76 4H7.24a2 2 0 0 0-1.79 1.11z"/><path d="M6 16h.01"/><path d="M10 16h.01"/></symbol>
<symbol id="i-send" viewBox="0 0 24 24"><path d="M14.536 21.686a.5.5 0 0 0 .937-.024l6.5-19a.496.496 0 0 0-.635-.635l-19 6.5a.5.5 0 0 0-.024.937l7.93 3.18a2 2 0 0 1 1.112 1.11z"/><path d="m21.854 2.147-10.94 10.939"/></symbol>
<symbol id="i-refresh" viewBox="0 0 24 24"><path d="M3 12a9 9 0 0 1 9-9 9.75 9.75 0 0 1 6.74 2.74L21 8"/><path d="M21 3v5h-5"/><path d="M21 12a9 9 0 0 1-9 9 9.75 9.75 0 0 1-6.74-2.74L3 16"/><path d="M8 16H3v5"/></symbol>
<symbol id="i-check" viewBox="0 0 24 24"><circle cx="12" cy="12" r="10"/><path d="m9 12 2 2 4-4"/></symbol>
<symbol id="i-alert" viewBox="0 0 24 24"><circle cx="12" cy="12" r="10"/><path d="M12 8v4"/><path d="M12 16h.01"/></symbol>
<symbol id="i-xc" viewBox="0 0 24 24"><circle cx="12" cy="12" r="10"/><path d="m15 9-6 6"/><path d="m9 9 6 6"/></symbol>
<symbol id="i-userx" viewBox="0 0 24 24"><path d="M16 21v-2a4 4 0 0 0-4-4H6a4 4 0 0 0-4 4v2"/><circle cx="9" cy="7" r="4"/><path d="m17 8 5 5"/><path d="m22 8-5 5"/></symbol>
<symbol id="i-key" viewBox="0 0 24 24"><path d="M2.586 17.414A2 2 0 0 0 2 18.828V21a1 1 0 0 0 1 1h3a1 1 0 0 0 1-1v-1a1 1 0 0 1 1-1h1a1 1 0 0 0 1-1v-1a1 1 0 0 1 1-1h.172a2 2 0 0 0 1.414-.586l.814-.814a6.5 6.5 0 1 0-4-4z"/><circle cx="16.5" cy="7.5" r=".5" fill="currentColor"/></symbol>
<symbol id="i-clock" viewBox="0 0 24 24"><circle cx="12" cy="12" r="10"/><path d="M12 6v6l4 2"/></symbol>
<symbol id="i-grid" viewBox="0 0 24 24"><rect width="7" height="9" x="3" y="3" rx="1"/><rect width="7" height="5" x="14" y="3" rx="1"/><rect width="7" height="9" x="14" y="12" rx="1"/><rect width="7" height="5" x="3" y="16" rx="1"/></symbol>
<symbol id="i-db" viewBox="0 0 24 24"><ellipse cx="12" cy="5" rx="9" ry="3"/><path d="M3 5v14a9 3 0 0 0 18 0V5"/><path d="M3 12a9 3 0 0 0 18 0"/></symbol>
<symbol id="i-user" viewBox="0 0 24 24"><circle cx="12" cy="8" r="5"/><path d="M20 21a8 8 0 0 0-16 0"/></symbol>
<symbol id="i-pulse" viewBox="0 0 24 24"><path d="M22 12h-2.48a2 2 0 0 0-1.93 1.46l-2.35 8.36a.25.25 0 0 1-.48 0L9.24 2.18a.25.25 0 0 0-.48 0l-2.35 8.36A2 2 0 0 1 4.49 12H2"/></symbol>
</defs></svg>

<div class="win" id="win">
  <header class="top" id="top">
    <div class="tl"><button id="tl-x" title="닫기" aria-label="닫기"><svg viewBox="0 0 12 12"><path d="M3.6 3.6l4.8 4.8M8.4 3.6L3.6 8.4"/></svg></button><button id="tl-m" title="최소화" aria-label="최소화"><svg viewBox="0 0 12 12"><path d="M3.2 6h5.6"/></svg></button><button id="tl-z" title="최대화" aria-label="최대화 · 원래 크기"><svg viewBox="0 0 12 12"><path d="M3.4 8.6V4.4h4.2M8.6 3.4v4.2H4.4" style="stroke-linejoin:round"/></svg></button></div>
    <button class="tbtn0" id="menuBtn" title="메뉴" aria-label="메뉴"><svg class="i" width="18" height="18"><use href="#i-panel"/></svg></button>
    <div class="brand"><svg class="ap"><use href="#ap1"/></svg><b>HXAR</b></div>
    <nav class="seg" id="tabs"><button data-tab="ov" class="on">개요</button><button data-tab="conn">접속</button><button data-tab="data">데이터</button><button data-tab="acct">계정</button><button data-tab="chk">점검</button><button data-tab="set">설정</button></nav>
    <div class="spacer"></div>
    <div class="stat off" id="statPill"><i></i><span>확인 중</span></div>
    <div class="grp lg">
      <button class="ibtn" id="bellBtn" title="알림" aria-label="알림"><svg class="i" width="17" height="17"><use href="#i-bell"/></svg><span class="badge" id="badge" hidden>0</span></button>
      <button class="ibtn" id="setBtn" title="설정" aria-label="설정"><svg class="i" width="17" height="17"><use href="#i-sliders"/></svg></button>
    </div>
    <div class="grp lg pop" title="이 PC의 관리 창"><b>관</b><span>관리자</span></div>
  </header>
  <div class="redline" id="redline"></div>
  <div class="bellpop lg" id="bellpop"></div>

  <main class="body view on" id="v-ov">
    <div class="scene-layer"><svg id="scene" xmlns="http://www.w3.org/2000/svg"></svg></div>

    <section class="card cL">
      <div class="ch"><h2>서버 상태</h2><span class="cap" style="margin-left:auto">점검 6항목</span></div>
      <div>
        <div class="gauge-wrap"><svg id="gauge" viewBox="0 0 236 206"></svg>
          <div class="g-center"><div class="g-big" id="gBig"></div><div class="g-word" id="gWord"></div><div class="g-sub">정상 항목 수</div></div>
        </div>
        <div class="legend6" id="legend6"></div>
      </div>
      <div class="tiles" id="tiles"></div>
      <div>
        <div class="sec-t">잠금 · 세션 한도</div>
        <div class="bars" id="bars"></div>
      </div>
    </section>

    <section class="center">
      <h1 class="title">HXAR Server Management System</h1>
      <div class="subcap"><svg class="i" width="14" height="14"><use href="#i-monitor"/></svg><span id="subcap"></span><span class="live stale" id="live"><i></i><span id="live-t">연결 중</span></span><button class="tx" id="b-all" data-a="all_on" hidden>모두 켜기</button></div>
      <div class="rail lg" id="rail"></div>
      <div class="railcap" id="railcap"></div>
      <div class="linkpill lg">
        <svg class="i" width="18" height="18"><use href="#i-link"/></svg>
        <span class="url" id="url">–</span>
        <button class="pbtn pri" id="b-copy"><svg class="i" width="15" height="15"><use href="#i-copy"/></svg>링크 복사</button>
        <button class="pbtn" id="b-open"><svg class="i" width="15" height="15"><use href="#i-ext"/></svg>열어 보기</button>
        <button class="pbtn" id="b-qr" title="모바일로 열기 (QR 코드)"><svg class="i" width="15" height="15"><use href="#i-qr"/></svg>QR</button>
      </div>
    </section>

    <section class="card cChart">
      <div class="ch"><h2>24시간 접속</h2>
        <div class="legend"><span><i style="background:#2F5BFF"></i>로그인</span><span><i style="background:#00D2E0"></i>게스트</span><span><i style="background:var(--red)"></i>실패</span></div>
        <span class="drop">최근 24시간</span>
      </div>
      <svg id="chart"></svg>
      <svg id="scrub"></svg>
    </section>

    <section class="card cNow" id="cNow"></section>

    <section class="card cChk">
      <div class="ch"><h2>점검</h2><button class="tx" id="b-errgo">오류 기록 보기</button></div>
      <div class="chk3" id="chk3"></div>
    </section>
  </main>

  <main class="page view" id="v-conn">
    <section class="card" id="c-now2"></section>
    <section class="card tall" id="c-log"></section>
    <section class="card" id="c-known"></section>
  </main>

  <main class="page view" id="v-data">
    <div class="bigtiles span2 card" style="grid-column:1/-1;padding:14px;background:transparent;border:0;box-shadow:none" id="d-tiles"></div>
    <section class="card" id="d-main"></section>
    <section class="card" id="d-hl"></section>
  </main>

  <main class="page one view" id="v-acct">
    <section class="card" id="a-list"></section>
    <section class="card" id="a-form" hidden></section>
  </main>

  <main class="page view" id="v-chk">
    <section class="card" id="k-wd"></section>
    <section class="card" id="k-bk"></section>
    <section class="card" id="k-tg"></section>
    <section class="card" id="k-err"></section>
  </main>

  <main class="page view" id="v-set">
    <section class="card" id="s-ops"></section>
    <section class="card" id="s-kinds"></section>
    <section class="card span2" id="s-pc"></section>
    <section class="card span2" id="s-side"></section>
  </main>

  <div class="rz z-n" data-e="n"></div><div class="rz z-s" data-e="s"></div><div class="rz z-e" data-e="e"></div><div class="rz z-w" data-e="w"></div>
  <div class="rz z-ne" data-e="ne"></div><div class="rz z-nw" data-e="nw"></div><div class="rz z-se" data-e="se"></div><div class="rz z-sw" data-e="sw"></div>

  <!-- 탐색 사이드바 (Liquid Glass, 휘어진 가장자리) -->
  <div class="mscrim" id="mscrim"></div>
  <svg width="0" height="0" style="position:absolute" id="refrsvg"></svg>
  <svg class="shd" id="shd"></svg>
  <aside class="side" id="side" aria-label="메뉴">
    <svg class="rim" id="rim"></svg>
    <div class="sbody">
      <div class="s-top"><svg class="ap"><use href="#ap1"/></svg><b>HXAR</b><button class="sclose" id="sclose" aria-label="메뉴 닫기"><svg class="i" width="15" height="15"><use href="#i-left"/></svg></button></div>
      <div class="s-prof"><div class="av"><b>관</b><i></i></div><div class="pn"><strong>관리자</strong><span id="sPc">이 PC</span></div><em>이 PC</em></div>
      <div class="s-big"><u></u><span id="sBig">개요</span><s>.</s></div>
      <div class="s-cap">메뉴</div>
      <nav class="s-nav" id="sNav">
        <a data-go="ov"><span class="chp" style="--c:#5B2BD9"><svg class="i" width="16" height="16"><use href="#i-grid"/></svg></span>개요</a>
        <a data-go="conn" id="sConn"><span class="chp" style="--c:#2F5BFF"><svg class="i" width="16" height="16"><use href="#i-users"/></svg></span>접속<svg class="i chv" width="15" height="15"><use href="#i-down"/></svg></a>
        <div class="sub2"><a data-go="conn" data-sub="now"><i></i>지금 접속<span class="chip" id="nowN">0명</span></a><a data-go="conn" data-sub="log"><i></i>접속 기록</a><a data-go="conn" data-sub="known"><i></i>알려진 기기</a></div>
        <a data-go="data"><span class="chp" style="--c:#00A3B8"><svg class="i" width="16" height="16"><use href="#i-db"/></svg></span>데이터<svg class="i chv" width="15" height="15"><use href="#i-right"/></svg></a>
        <a data-go="acct"><span class="chp" style="--c:#4C77FF"><svg class="i" width="16" height="16"><use href="#i-user"/></svg></span>계정<svg class="i chv" width="15" height="15"><use href="#i-right"/></svg></a>
        <a data-go="chk"><span class="chp" style="--c:#FF9230"><svg class="i" width="16" height="16"><use href="#i-pulse"/></svg></span>점검<svg class="i chv" width="15" height="15"><use href="#i-right"/></svg></a>
        <a data-go="set"><span class="chp" style="--c:#5A6A9A"><svg class="i" width="16" height="16"><use href="#i-sliders"/></svg></span>설정<svg class="i chv" width="15" height="15"><use href="#i-right"/></svg></a>
      </nav>
      <div class="s-note" id="sNote"></div>
      <div class="s-bot"><a id="s-logout"><span class="chp" style="--c:#FF4245"><svg class="i" width="16" height="16"><use href="#i-logout"/></svg></span>모두 로그아웃</a><a id="s-close"><span class="chp" style="--c:#636366"><svg class="i" width="16" height="16"><use href="#i-xc"/></svg></span>창 닫기</a></div>
    </div>
  </aside>

  <div class="toast" id="toast" role="status" aria-live="polite"></div>
  <div class="scrim" id="scrim"><div class="dialog" id="dlgBox" role="dialog" aria-modal="true"></div></div>
</div>

<script>window.FRAMELESS=__FRAME__;
'use strict';
/* HXAR 서버 관리 시스템 화면. 파이썬이 바뀐 것이 있을 때만 paint(status)를 불러 준다 (페이지가 따로 묻지 않음). */
const $ = s => document.querySelector(s), $$ = s => [...document.querySelectorAll(s)];
const esc = s => String(s ?? '').replace(/[&<>"]/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]));
const ic = (n, s = 16, st = '') => `<svg class="i" width="${s}" height="${s}" style="${st}"><use href="#i-${n}"/></svg>`;
const COL = { ok: '#30D158', warn: '#FF9230', err: '#FF4245', off: '#48484A' };
const WORD = { ok: '정상', warn: '주의', err: '경고', off: '꺼짐' };
const FONT = 'Google Sans,Noto Sans KR,Malgun Gothic,system-ui,sans-serif';
const api = () => window.pywebview && window.pywebview.api;
const dev = d => d === '폰' ? '모바일' : (d || '기기 ?');
const p2 = x => String(x).padStart(2, '0');
const toMs = v => v == null || v === '' ? 0 : typeof v === 'number' ? (v < 1e12 ? v * 1000 : v) : (Date.parse(String(v).replace(' ', 'T')) || 0);
const nowS = () => Date.now() / 1000;
function hm(v) {
  const ms = toMs(v); if (!ms) return '–';
  const d = new Date(ms), t = `${p2(d.getHours())}:${p2(d.getMinutes())}`;
  return d.toDateString() === new Date().toDateString() ? t : `${d.getMonth() + 1}/${d.getDate()} ${t}`;
}
function md(v) {
  const ms = toMs(v); if (!ms) return '–';
  const d = new Date(ms); return `${p2(d.getMonth() + 1)}/${p2(d.getDate())} ${p2(d.getHours())}:${p2(d.getMinutes())}`;
}
function dur(s) {
  s = Math.max(0, Math.floor(s));
  if (s < 60) return `${s}초`;
  if (s < 600) return `${Math.floor(s / 60)}분` + (s % 60 ? ` ${s % 60}초` : '');
  if (s < 3600) return `${Math.floor(s / 60)}분`;
  if (s < 86400) return `${Math.floor(s / 3600)}시간` + (Math.floor(s % 3600 / 60) ? ` ${Math.floor(s % 3600 / 60)}분` : '');
  return `${Math.floor(s / 86400)}일`;
}
const ago = v => { const s = nowS() - toMs(v) / 1000; return s < 60 ? '방금' : s < 3600 ? `${Math.floor(s / 60)}분 전` : dur(s) + ' 전'; };
const hrs = h => !h ? '끔' : h < 1 ? `${Math.round(h * 60)}분` : `${+h.toFixed(1)}시간`;
const ovQuiet = o => o.st === 'old' ? '서버를 다시 켜면 보입니다' : o.st === 'down' ? '서버가 꺼져 있습니다'
  : o.st === 'err' ? '서버가 관리 요청에 답하지 않습니다' : '확인 중…';
const badMsg = m => /못|오류|다릅니다|달라야|넣어 주세요|필요합니다|없습니다|없는 아이디|이미 있는|꺼져 있습니다|필요 없/.test(m) && !/없앴습니다/.test(m);
const AVC = ['#2F5BFF', '#00A3B8', '#6B3FE8', '#4C77FF', '#00A3B8', '#5B2BD9'];
const avc = (id, kind) => kind === 'admin' ? '#5B2BD9' : AVC[[...String(id)].reduce((a, c) => a + c.charCodeAt(0), 0) % AVC.length];
const ini = id => ([...String(id || '?')][0] || '?').toUpperCase();
const CACHE = {};
function setHTML(el, html) { const k = el.id || el; if (CACHE[k] === html) return false; CACHE[k] = html; el.innerHTML = html; return true; }
const noop = () => { };

let S = null, busy = false, lastPush = 0, TAB = 'ov', SUB = '', toastT = null;
const ov = () => (S && S.ov) || { st: 'down' };
const sessAll = () => { const o = ov(); return o.st === 'ok' ? (o.sess || []) : ((S && S.legacy) || []); };
const usersNow = () => sessAll().filter(x => x.kind !== 'admin');

/* ── 알림 (토스트) ── */
function say(m, bad) {
  const t = $('#toast'); t.textContent = m; t.title = m; t.className = 'toast show' + (bad ? ' bad' : '');
  clearTimeout(toastT); toastT = setTimeout(() => t.className = 'toast' + (bad ? ' bad' : ''), bad ? 9000 : 6000);
}

/* ── 대화 상자 (확인 · 인증번호) ── */
let DLG = null;
function dlgOpen(html) { $('#dlgBox').innerHTML = html; document.body.classList.add('dlg'); }
function dlgClose() { document.body.classList.remove('dlg'); DLG = null; }
function ask(title, body, okLabel = '확인', danger = true) {
  return new Promise(res => {
    DLG = { type: 'ask', res };
    dlgOpen(`<svg class="aic"><use href="#ap1"/></svg><h3>${esc(title)}</h3><p>${esc(body)}</p>
      <div class="dact"><button data-d="x">취소</button><button class="${danger ? 'dng' : 'prim'}" data-d="ok">${esc(okLabel)}</button></div>`);
    setTimeout(() => { const b = $('#dlgBox [data-d=ok]'); b && b.focus(); }, 30);
  });
}
const OTP_FN = new Set(['server_on', 'server_off', 'funnel_on', 'funnel_off', 'all_on', 'users_open']);
const OTP_T = { server_on: 'HXAR 서버 켜기', server_off: 'HXAR 서버 끄기', funnel_on: '공개 링크 켜기', funnel_off: '공개 링크 끄기', all_on: '모두 켜기', users_open: '사용자 접속 열기' };
const SWID = { server_on: 'srv', server_off: 'srv', funnel_on: 'link', funnel_off: 'link', users_open: 'users', users_lock: 'users', headless_on: 'hl', headless_off: 'hl' };
const PEND = {};
const OFF_ASK = {
  server_off: ['HXAR 서버 끄기', '서버를 끄면 링크로 HXAR이 열리지 않습니다. 끌까요?', '끄기'],
  funnel_off: ['공개 링크 끄기', '공개 링크를 끄면 밖에서 HXAR이 열리지 않습니다. 끌까요?', '끄기'],
  headless_off: ['헤드리스 끄기', '헤드리스를 끄면 HXAR 창이 꺼져 있는 동안 OneDrive 자동 수신이 멈춥니다. 끌까요?', '끄기'],
  users_lock: ['사용자 접속 잠그기', '사용자 접속을 닫으면 지금 로그인한 사람이 모두 로그아웃되고, 다시 열 때까지 로그인할 수 없습니다. 닫을까요?', '잠그기'],
};
let OTP = null;
function otpDraw() {
  const o = OTP; if (!o) return;
  const v = o.val, cur = Math.min(v.length, 3);
  const left = Math.max(0, Math.ceil((o.exp - Date.now()) / 1000));
  const expired = left <= 0;
  const meta = o.err ? o.err : expired ? '시간이 지났습니다 · 코드를 다시 받으세요'
    : `남은 시간 ${Math.floor(left / 60)}:${p2(left % 60)} · 남은 시도 ${o.tries}번`;
  const box = $('#otpm'); if (box) { box.textContent = meta; $('#dlgBox .dmeta').classList.toggle('bad', !!o.err || expired); }
  $$('#dlgBox .dg').forEach((d, i) => { d.textContent = v[i] || ''; d.classList.toggle('cur', !o.err && i === cur && v.length < 4); d.classList.toggle('bad', !!o.err); });
}
function otpOpen() {
  const o = OTP;
  dlgOpen(`<svg class="aic"><use href="#ap1"/></svg><h3>${esc(OTP_T[o.fn] || o.fn)}</h3>
    <p>텔레그램 「서버 인증번호 관리」 방으로 보낸 4자리 코드를 입력하세요.</p>
    <div class="digits"><div class="dg"></div><div class="dg"></div><div class="dg"></div><div class="dg"></div><input id="otp-in" inputmode="numeric" maxlength="4" autocomplete="off" aria-label="인증번호 4자리"></div>
    <div class="dmeta"><span id="otpm"></span><button class="tx" data-d="resend">코드 다시 보내기</button></div>
    <div class="dact"><button data-d="x">취소</button><button class="prim" data-d="otp">확인</button></div>`);
  DLG = { type: 'otp' }; otpDraw(); setTimeout(() => { const i = $('#otp-in'); i && i.focus(); }, 30);
  $('#otp-in').addEventListener('input', e => { e.target.value = e.target.value.replace(/\D/g, '').slice(0, 4); OTP.val = e.target.value; OTP.err = ''; otpDraw(); });
}
async function guarded(fn) {
  const id = SWID[fn]; if (id) { PEND[id] = 1; rail(); }
  say('텔레그램으로 인증번호를 보내는 중…');
  const err = await api().otp_send(fn);
  if (err) { say(err, true); otpEnd(); return; }
  OTP = { fn, exp: Date.now() + 180000, tries: 3, val: '', err: '' }; otpOpen(); say('텔레그램에서 인증번호를 확인하세요');
}
function otpEnd() { const f = OTP && OTP.fn; OTP = null; if (f && SWID[f]) PEND[SWID[f]] = 0; if (DLG && DLG.type === 'otp') dlgClose(); rail(); pull(); }
async function otpSubmit() {
  if (!OTP) return;
  if (OTP.val.length < 4) { OTP.err = '4자리를 모두 넣어 주세요'; otpDraw(); return; }
  const fn = OTP.fn, m = await api().otp_do(fn, OTP.val);
  if (typeof m === 'string' && /맞지 않습니다/.test(m)) {
    const t = m.match(/남은 기회 (\d)번/); OTP.tries = t ? +t[1] : OTP.tries - 1;
    OTP.err = `코드가 맞지 않습니다 · 남은 시도 ${OTP.tries}번`; OTP.val = ''; $('#otp-in').value = ''; otpDraw(); $('#otp-in').focus(); return;
  }
  otpEnd();
  if (m && typeof m === 'object') say(m.msg, !m.ok); else say(m, badMsg(m) || /시간이 지났|3번 틀렸/.test(m));
}
async function otpResend() {
  if (!OTP) return; const fn = OTP.fn; say('텔레그램으로 인증번호를 다시 보내는 중…');
  const err = await api().otp_send(fn);
  if (err) { say(err, true); return; }
  OTP = { fn, exp: Date.now() + 180000, tries: 3, val: '', err: '' }; $('#otp-in').value = ''; otpDraw(); say('인증번호를 다시 보냈습니다');
}
$('#scrim').addEventListener('click', e => {
  const b = e.target.closest('[data-d]');
  if (!b) { if (e.target.id === 'scrim' && DLG && DLG.type === 'ask') { const r = DLG.res; dlgClose(); r(false); } return; }
  const d = b.dataset.d;
  if (DLG && DLG.type === 'ask') { const r = DLG.res; dlgClose(); r(d === 'ok'); return; }
  if (d === 'x') { otpEnd(); say('취소했습니다'); } else if (d === 'otp') otpSubmit(); else if (d === 'resend') otpResend();
});
document.addEventListener('keydown', e => {
  if (e.key === 'Escape') {
    if (DLG && DLG.type === 'ask') { const r = DLG.res; dlgClose(); r(false); }
    else if (DLG && DLG.type === 'otp') { otpEnd(); say('취소했습니다'); }
    else if ($('#bellpop').classList.contains('on')) $('#bellpop').classList.remove('on');
    else if (document.body.classList.contains('menu')) menu(false);
  } else if (e.key === 'Enter' && DLG && DLG.type === 'otp') otpSubmit();
});

/* ── 동작: 한 번에 하나, 끝나면 바로 다시 받아 그림 ── */
async function pull() { try { paint(JSON.parse(await api().status())); } catch (e) { } }
async function act(fn, ...args) {
  if (busy) return; busy = true; document.body.classList.add('busy'); say('처리 중…');
  let m;
  try {
    m = await fn(...args);
    if (m && typeof m === 'object') say(m.msg || (m.ok ? '완료했습니다' : '하지 못했습니다'), !m.ok);   /* 새 동작: {ok, msg} */
    else say(m, badMsg(m));
  } catch (err) { m = ''; say('오류: ' + err, true); }
  busy = false; document.body.classList.remove('busy');
  await pull();
  return m;
}
async function doSwitch(fn) {
  const id = SWID[fn];
  if (OFF_ASK[fn]) { const a = OFF_ASK[fn]; if (!await ask(a[0], a[1], a[2])) return; }
  if (OTP_FN.has(fn)) return guarded(fn);
  if (id) { PEND[id] = 1; rail(); renderTab(); }
  await act(api()[fn]);
  if (id) { PEND[id] = 0; rail(); renderTab(); }
}

/* ── 위쪽 막대 · 알림 ── */
function problems() {
  const s = S, g = s.g || [], o = ov(), A = [], c = s.chk || {};
  if (g[0] === 'err') A.push({ lv: 'err', t: 'Tailscale', d: 'Tailscale이 꺼져 있습니다 · 작업 표시줄에서 켜 주세요' });
  if (g[3] === 'err' || g[3] === 'warn') A.push({ lv: g[3], t: '지킴이', d: g[3] === 'warn' ? '아직 기록이 없습니다' : c.wd && c.wd.t ? `마지막 ${hm(c.wd.t)} · 15분 넘게 안 돎` : '오류가 났습니다', fix: ['점검 보기', 'goChk'] });
  if (g[4] === 'err' || g[4] === 'warn') A.push({ lv: g[4], t: '백업', d: c.bk ? `${dur(nowS() - c.bk.t)} 전 백업 · 2일 넘게 없음` : '백업이 없습니다', fix: ['지금 백업', 'backup_now'] });
  if (g[5] === 'err' || g[5] === 'warn') { const le = c.tg && c.tg.last_err; A.push({ lv: g[5], t: '텔레그램', d: g[5] === 'warn' ? '아직 전송 기록이 없습니다' : `전송 실패 ${le ? hm(le.t) + ' · ' + (le.msg || '이유 모름') : ''}`, fix: ['시험 전송', 'notify_test'] }); }
  if (o.st === 'ok') {
    if (o.all && o.all.blocked) A.push({ lv: 'err', t: '로그인 잠김 · 모든 곳', d: `실패 ${o.all.fails} / ${o.all.limit}`, fix: ['모두 풀기', 'unblock_all'] });
    (o.places || []).filter(p => p.blocked).forEach(p => A.push({ lv: 'err', t: '로그인 잠김', d: `${p.where} · 실패 ${p.fails} / ${p.limit}`, fix: ['풀기', 'unblock', p.where] }));
  }
  return A;
}
function renderTop() {
  const s = S, A = problems(), p = $('#statPill');
  const st = A.length ? 'alert' : s.online ? 'on' : 'off';
  p.className = 'stat' + (st === 'alert' ? ' alert' : st === 'off' ? ' off' : ''); p.querySelector('span').textContent = st === 'alert' ? '확인 필요' : st === 'on' ? '온라인' : '오프라인';
  const b = $('#badge'); b.hidden = !A.length; b.textContent = A.length;
  $('#redline').style.display = A.length ? 'block' : 'none';
  document.body.classList.toggle('max', !!s.max);
  $('#tl-z').title = s.max ? '원래 크기' : '최대화';
  if (!$('#bellpop').classList.contains('on')) return;
  bellDraw();
}
function bellDraw() {
  const A = problems();
  setHTML($('#bellpop'), `<h4>${A.length ? `확인 필요 ${A.length}건` : '알림'}</h4>` + (A.length ? A.map((a, i) => `<div class="al"><span class="bdot ${a.lv}"></span><div class="m"><b>${esc(a.t)}</b><span>${esc(a.d)}</span></div>${a.fix ? `<button class="b2 sm pri" data-bell="${i}">${esc(a.fix[0])}</button>` : ''}</div>`).join('') : '<div class="quiet" style="padding:8px 6px">열려 있는 문제가 없습니다</div>'));
}
$('#bellBtn').onclick = e => { e.stopPropagation(); const b = $('#bellpop'); b.classList.toggle('on'); if (b.classList.contains('on')) { CACHE.bellpop = null; bellDraw(); } };
$('#bellpop').addEventListener('click', e => {
  e.stopPropagation(); const b = e.target.closest('[data-bell]'); if (!b || busy) return;
  const a = problems()[+b.dataset.bell]; if (!a) return; const f = a.fix[1]; $('#bellpop').classList.remove('on');
  if (f === 'goChk') go('chk'); else if (f === 'unblock_all') act(api().unblock, ''); else if (f === 'unblock') act(api().unblock, a.fix[2]); else act(api()[f]);
});
document.addEventListener('click', e => { if (!e.target.closest('#bellpop')) $('#bellpop').classList.remove('on'); });
$('#setBtn').onclick = () => go('set');

/* ── 개요: 스위치 3개 · 안내 ── */
function lockText() {
  const o = ov();
  if (o.st !== 'ok') return { a: ovQuiet(o), b: '', al: false, ic: 'lock' };
  const L = o.lock, h = L.auto_sec / 3600;
  if (L.on) return { a: `${L.auto ? '자동 잠금됨' : '잠금'} · ${md(L.since)}`, b: L.auto ? `${hrs(h)} 동안 아무도 쓰지 않아 닫혔습니다` : '닫혀 있어 사용자는 로그인할 수 없습니다', al: true, ic: 'lock' };
  if (!L.auto_sec) return { a: '열림 · 자동 잠금 끔', b: '', al: false, ic: 'clock' };
  if (L.idle_from == null) return { a: '열림', b: `${hrs(h)} 동안 아무도 쓰지 않으면 자동 잠금`, al: false, ic: 'clock' };
  const idle = nowS() - L.idle_from, at = L.idle_from + L.auto_sec;
  return { a: idle < 60 ? '지금 사용 중 · ' + `${hrs(h)} 쉬면 자동 잠금` : `${dur(idle)}째 조용함 · ${dur(at - nowS())} 뒤 자동 잠금`, b: '', al: false, ic: 'clock' };
}
function railState() {
  const s = S, o = ov();
  return { srv: { on: !!s.srv, dis: false }, link: { on: !!s.funnel, dis: !s.ts && !s.funnel }, users: { on: o.st === 'ok' && !o.lock.on, dis: o.st !== 'ok', unk: o.st !== 'ok' } };
}
let railKey = '';
function rail() {
  if (!S) return;
  const R = railState();
  const it = (id, label) => {
    const r = R[id], sp = PEND[id];
    const txt = sp ? '확인 중' : r.unk ? '확인 불가' : r.on ? '켜짐' : '꺼짐';
    return `<div class="ri"><span class="ri-l">${label}</span><span class="ri-s ${r.on && !sp ? '' : 'offt'}">${txt}</span><button class="sw ${sp ? 'spin' : r.on ? 'on' : ''}" role="switch" aria-checked="${r.on}" aria-label="${label}" data-sw="${id}"${r.dis && !sp ? ' disabled' : ''}></button></div>`;
  };
  const lt = lockText(), rc = $('#railcap');
  const html = it('srv', 'HXAR 서버') + it('link', '공개 링크') + it('users', '사용자 접속');
  const html2 = `<div class="l1">${ic(lt.ic, 14)}${esc(lt.a)}</div>` + (lt.b ? `<div class="l2">${esc(lt.b)}</div>` : '');
  const ch = setHTML($('#rail'), html), ch2 = setHTML(rc, html2);
  rc.classList.toggle('alert', lt.al);
  if (ch || ch2 || railKey !== lt.a) {
    railKey = lt.a;
    requestAnimationFrame(() => {
      const items = $$('.ri'); if (items.length < 3 || !$('#v-ov').classList.contains('on')) return;
      const c = $('.center').getBoundingClientRect(), rr = $('#rail').getBoundingClientRect();
      const x = Math.min(items[2].getBoundingClientRect().left - c.left + 14, rr.right - c.left - 14 - rc.getBoundingClientRect().width);
      rc.style.marginLeft = Math.max(0, x) + 'px';
      if (ch) { sceneKey = ''; scene(); }
    });
  }
}
function subcap() {
  const d = new Date();
  $('#subcap').textContent = `이 PC · ${S && S.pc || ''} · ${p2(d.getMonth() + 1)}/${p2(d.getDate())} ${p2(d.getHours())}:${p2(d.getMinutes())}`;
  const st = Date.now() - lastPush > 20000;
  $('#live').className = 'live' + (st ? ' stale' : ''); $('#live-t').textContent = st ? '다시 연결 중' : '실시간';
  $('#b-all').hidden = !S || S.online || !S.ts;
  if (S) { const l = S.link || '', i = l.indexOf('.'); setHTML($('#url'), l ? `${esc(i > 0 ? l.slice(0, i) : l)}${i > 0 ? `<span>${esc(l.slice(i))}</span>` : ''}` : '링크 없음 (Tailscale 연결 확인)'); }
}

/* ── 개요: 게이지 · 타일 · 막대 ── */
const GN = ['Tailscale', 'HXAR 서버', '공개 링크', '지킴이', '백업', '텔레그램'];
function gauge() {
  const g = (S.g && S.g.length === 6) ? S.g : ['off', 'off', 'off', 'off', 'off', 'off'];
  const cx = 118, cy = 104, r = 86, sw = 14, a0 = 135, span = 270, n = 6, trim = 6.9;
  const pt = (a, rr) => [cx + rr * Math.cos(a * Math.PI / 180), cy + rr * Math.sin(a * Math.PI / 180)];
  const arc = (s, e, rr) => { const p1 = pt(s, rr), p2 = pt(e, rr); return `M${p1[0].toFixed(2)} ${p1[1].toFixed(2)}A${rr} ${rr} 0 ${e - s > 180 ? 1 : 0} 1 ${p2[0].toFixed(2)} ${p2[1].toFixed(2)}`; };
  let s = `<path d="${arc(a0, a0 + span, r)}" stroke="rgba(255,255,255,.10)" stroke-width="${sw}" stroke-linecap="round" fill="none"/>`;
  const seg = span / n;
  g.forEach((st, i) => { s += `<path d="${arc(a0 + i * seg + trim, a0 + (i + 1) * seg - trim, r)}" stroke="${COL[st]}" stroke-width="${sw}" stroke-linecap="round" fill="none"><title>${GN[i]} · ${WORD[st]}</title></path>`; });
  setHTML($('#gauge'), s);
  const ok = g.filter(x => x === 'ok').length, bad = g.some(x => x === 'warn' || x === 'err'), off = g.some(x => x === 'off');
  setHTML($('#gBig'), `${ok}<span class="of"> / 6</span>`);
  const w = $('#gWord'), word = bad ? '확인 필요' : off ? '꺼진 항목 있음' : '정상';
  setHTML(w, `${ic(bad || off ? 'alert' : 'check', 15)}${word}`); w.classList.toggle('alert', bad); w.style.color = bad ? '' : off ? 'var(--l2)' : '';
  setHTML($('#legend6'), GN.map((nm, i) => { const st = g[i]; return `<div class="lg6 ${st === 'ok' ? '' : st}" title="${nm} · ${WORD[st]}"><i style="background:${COL[st]}"></i>${nm}${st !== 'ok' ? ' · ' + WORD[st] : ''}</div>`; }).join(''));
}
function tiles() {
  const s = S, a = s.access || {}, u = usersNow().length;
  const d = (a.today || 0) - (a.yday || 0);
  const em = (a.today || a.yday) ? (d > 0 ? `어제보다 ↑${d}` : d < 0 ? `어제보다 ↓${-d}` : '어제와 같음') : '';
  const T = [['지금 접속', 'users', '#2F5BFF', [u, '명']], ['오늘 로그인', 'login', '#5B2BD9', [a.today || 0, '회', em]], ['로그인 실패', 'shieldalert', '#FF9230', [a.fail_today || 0, '회']], ['알려진 기기', 'devices', '#00A3B8', [s.known_n || 0, '대']]];
  setHTML($('#tiles'), T.map(t => { const v = t[3]; return `<div class="tile" style="--tc:${t[2]}"><div class="tlb"><span class="sq">${ic(t[1], 14)}</span>${t[0]}</div>
    <div class="tv"><b>${v[0]}</b><span>${v[1]}</span>${v[2] ? `<em>${v[2]}</em>` : ''}</div></div>`; }).join(''));
}
function bars() {
  const o = ov(), ok = o.st === 'ok';
  const B = [];
  if (!ok) {
    ['자동 잠금까지', '가장 짧은 세션', 'IP별 실패', '전체 실패'].forEach(l => B.push({ l, v: '—', p: 0, c: '#48484A', q: ovQuiet(o) }));
  } else {
    const L = o.lock, set = o.set || {}, smax = (+set.session_min || 30) * 60;
    if (L.on) B.push({ l: '자동 잠금까지', v: '잠김', p: 0, c: '#48484A', grey: 1 });
    else if (!L.auto_sec) B.push({ l: '자동 잠금까지', v: '끔', p: 0, c: '#48484A', grey: 1 });
    else {
      const left = L.idle_from == null ? L.auto_sec : Math.max(0, L.idle_from + L.auto_sec - nowS());
      B.push({ l: '자동 잠금까지', v: dur(left), m: hrs(L.auto_sec / 3600), p: Math.min(1, left / L.auto_sec), c: left < 900 ? '#FF9230' : '#2F5BFF' });
    }
    const ls = usersNow().filter(x => +x.exp > 0).map(x => +x.exp - nowS()).filter(x => x > 0);
    if (ls.length) { const m = Math.min(...ls); B.push({ l: '가장 짧은 세션', v: dur(m), m: `${Math.round(smax / 60)}분`, p: Math.min(1, m / smax), c: m < 600 ? '#FF9230' : '#00D2E0' }); }
    else B.push({ l: '가장 짧은 세션', v: '—', p: 0, c: '#00D2E0' });
    const pl = o.places || [], mx = pl.reduce((a, p) => Math.max(a, p.fails || 0), 0), lim = (pl[0] && pl[0].limit) || 5;
    const red = pl.some(p => p.blocked) || mx >= lim;
    B.push({ l: 'IP별 실패', v: String(mx), m: String(lim), p: Math.min(1, mx / lim), c: red ? '#FF4245' : '#FF9230', red });
    const al = o.all || {}, alim = al.limit || 20, af = al.fails || 0;
    B.push({ l: '전체 실패', v: String(af), m: String(alim), p: Math.min(1, af / alim), c: al.blocked || af >= alim ? '#FF4245' : '#6B3FE8', red: al.blocked || af >= alim, btn: af > 0 || pl.length > 0 });
  }
  setHTML($('#bars'), B.map(b => `<div><div class="bar-h"><span class="bl">${b.l}</span>${b.btn ? '<button class="tx" data-act="uball">모두 풀기</button>' : ''}
    <span class="bv" style="${b.red ? 'color:#FF6B6E' : b.grey || b.q ? 'color:var(--l2)' : ''}" ${b.q ? `title="${esc(b.q)}"` : ''}>${b.v}${b.m ? `<span> / ${b.m}</span>` : ''}</span></div>
    <div class="track">${b.p > 0 ? `<div class="fill" style="width:${(b.p * 100).toFixed(1)}%;background:${b.c}"></div>` : ''}</div></div>`).join(''));
}

/* ── 지금 접속 (개요 오른쪽 위 · 접속 탭) ── */
function locParts(w) {
  w = String(w || '');
  if (w.startsWith('공개 링크')) return ['공개 링크', w.replace(/^공개 링크\s*·?\s*/, '')];
  if (!w) return ['', ''];
  return ['Tailscale', w];
}
function sessTable() {
  const o = ov(), sess = sessAll(), set = o.set || {}, smax = (+set.session_min || 30) * 60;
  if (S.adm === 'down' || o.st === 'down') return `<div class="empty">${ic('userx', 17)}서버가 꺼져 있습니다</div>`;
  if (S.adm === 'err' && o.st !== 'ok') return `<div class="empty">${ic('userx', 17)}서버가 답하지 않아 접속 상태를 알 수 없습니다</div>`;
  const sorted = [...sess].sort((a, b) => (a.kind === 'admin' ? -1 : b.kind === 'admin' ? 1 : (b.seen || 0) - (a.seen || 0)));
  let h = `<div class="tr th"><span>계정</span><span>기기</span><span>위치</span><span>남은 시간</span><span></span></div>`;
  sorted.forEach(x => {
    const [lc, ip] = locParts(x.where), mob = dev(x.dev) === '모바일', admin = x.kind === 'admin', guest = x.kind === 'guest';
    const rem = admin || !+x.exp ? '<span class="faint">—</span>' : `<span class="mini"><i data-exp="${+x.exp}" data-max="${smax}" style="background:#4C77FF"></i></span><span data-exp="${+x.exp}" data-f="m"></span>`;
    h += `<div class="tr td"><span class="who"><b style="background:${avc(x.uid, x.kind)}">${esc(ini(x.uid))}</b><span class="nm"><span title="${esc(x.uid)}">${esc(x.uid)}</span>${guest ? '<small>게스트 · 보기 전용</small>' : admin ? '<small>관리자</small>' : ''}</span></span>
      <span class="dev">${ic(mob ? 'phone' : 'monitor', 15)}${mob ? '모바일' : 'PC'}</span>
      <span class="loc" title="${esc(x.where)}"><span>${esc(lc)}</span>${ip ? `<span class="ip">${esc(ip)}</span>` : ''}</span>
      <span class="rem">${rem}</span>${admin ? '<span></span>' : `<button class="tx red" data-act="sk" data-id="${esc(x.uid)}" data-k="${esc(x.kind)}">내보내기</button>`}</div>`;
  });
  if (!usersNow().length) h += `<div class="empty">${ic('userx', 17)}접속 중인 사용자가 없습니다</div>`;
  return h;
}
function sessExtras() {
  const o = ov(); let h = '';
  if (o.st !== 'ok') return o.st === 'old' ? '<div class="kind-note">게스트 · 로그인 잠김은 서버를 다시 켜면 보입니다</div>' : '';
  const g = o.guests || [], pl = o.places || [], al = o.all || {};
  if (g.length) h += `<div class="sub"><div class="sec-t">접속 요청 · ${g.length}</div>` + g.map(x => `<div class="req"><span class="sq">${ic('hourglass', 14)}</span><span class="t" title="${esc(x.where)}">게스트 요청 <span>· ${esc(x.name)} · ${esc(x.where)} · <span data-exp="${+x.exp || 0}" data-f="req"></span></span></span><button class="tx grey" data-act="gc" data-id="${esc(x.name)}">취소</button></div>`).join('') + '</div>';
  const blocked = pl.filter(p => p.blocked), soft = pl.filter(p => !p.blocked);
  if (al.blocked || blocked.length) {
    h += `<div class="sub"><div class="sec-t" style="color:#FF6B6E">로그인 잠김 · ${blocked.length + (al.blocked ? 1 : 0)}</div>`;
    if (al.blocked) h += `<div class="alarm"><span class="sq">${ic('warn', 15)}</span><span class="t">모든 곳 <span>· 실패 ${al.fails} / ${al.limit} · <span data-exp="${+al.exp || 0}" data-f="ub"></span></span></span><button class="tx" data-act="uball">모두 풀기</button></div>`;
    h += blocked.map(p => `<div class="alarm" style="margin-top:6px"><span class="sq">${ic('warn', 15)}</span><span class="t" title="${esc(p.where)}">${esc(p.where)} <span>· 실패 ${p.fails} / ${p.limit} · <span data-exp="${+p.exp || 0}" data-f="ub"></span></span></span><button class="tx" data-act="ub" data-id="${esc(p.where)}">풀기</button></div>`).join('') + '</div>';
  }
  if (soft.length) h += `<div class="sub"><div class="sec-t">로그인 실패 · ${soft.length}</div>` + soft.map(p => `<div class="req"><span class="sq" style="--tc:#FF9230">${ic('shieldalert', 14)}</span><span class="t" title="${esc(p.where)}">${esc(p.where)} <span>· 실패 ${p.fails} / ${p.limit} · <span data-exp="${+p.exp || 0}" data-f="rs"></span></span></span><button class="tx grey" data-act="ub" data-id="${esc(p.where)}">풀기</button></div>`).join('') + '</div>';
  return h;
}
function recentRows() {
  const a = S.access || {}, today = (() => { const d = new Date(); return `${p2(d.getMonth() + 1)}-${p2(d.getDate())}`; })();
  if (!(a.recent || []).length) return '<div class="empty" style="border:0">아직 접속 기록이 없습니다</div>';
  return a.recent.map(r => {
    const dpart = String(r.t || '').slice(0, 5), tp = String(r.t || '').slice(6), tm = dpart === today ? tp : dpart.replace('-', '/');
    const guest = String(r.acct || '').startsWith('게스트');
    const who = r.acct || r.where || '?', place = locParts(r.where)[0];
    const c = r.ok ? ['#5BE07E', '#30D158'] : ['#FF8386', '#FF4245'];
    const res = r.ok ? '성공' + (guest ? ' · 보기 전용' : '') : '실패' + (r.note ? ' · ' + r.note : '');
    return `<div class="rr"><span class="tm">${esc(tm)}</span><span class="w" title="${esc((r.where || '') + (r.note ? ' · ' + r.note : ''))}"><b>${esc(who)}</b> · ${esc(place)} · ${esc(dev(r.dev))}</span><span class="res" style="color:${c[0]}"><i style="background:${c[1]}"></i>${esc(res)}</span></div>`;
  }).join('');
}
function nowCard(full) {
  const n = usersNow().length, a = S.access || {};
  let h = `<div class="ch"><h2>지금 접속</h2><span class="chip ${n ? '' : 'grey'}">${n}명</span><button class="tx ${n ? 'red' : 'grey'}" data-act="logall">모두 로그아웃</button></div>
    <div class="tbl">${sessTable()}</div>${sessExtras()}`;
  if (!full) h += `<div class="sub recent"><div class="sec-t">최근 기록</div><div class="rec">${recentRows()}</div></div>`;
  h += `<div class="foot"><span class="cap">오늘 로그인 ${a.today || 0} · 실패 ${a.fail_today || 0}</span>${full ? '' : `<button class="tx" data-go="conn" data-sub="log">접속 기록 전체 보기${ic('right', 14)}</button>`}</div>`;
  return h;
}

/* ── 점검 카드 (개요 3장 · 점검 탭) ── */
function chkInfo() {
  const c = S.chk || {}, g = S.g || [], n = nowS();
  const wd = c.wd, wdErr = c.wd_err && (!wd || !wd.t || c.wd_err > wd.t), bk = c.bk, t = c.tg || {}, le = t.last_err, lo = t.last_ok;
  const W = { st: g[3] || 'off', w: '정상', last: wd && wd.t ? hm(wd.t) : '–', next: wd && wd.t ? hm(wd.t + 300) : '–' };
  if (wdErr) W.w = '오류'; else if (!wd || !wd.t) W.w = '기록 없음'; else if (n - wd.t > 900) W.w = '멈춤';
  const B = { st: g[4] || 'off', w: '정상' };
  if (!bk) B.w = '없음'; else if (n - bk.t > 2 * 86400) B.w = dur(n - bk.t) + ' 전';
  const T = { st: g[5] || 'off', w: '정상' };
  if (t.off) T.w = '꺼짐'; else if (g[5] === 'err') T.w = '전송 실패'; else if (!lo) T.w = '기록 없음';
  return { c, wd, wdErr, bk, t, le, lo, W, B, T };
}
const SCOL = { ok: '#30D158', warn: '#FF9230', err: '#FF6B6E', off: '#9AA3BD' };
function checks3() {
  const I = chkInfo(), bk = I.bk, bad = I.B.st === 'warn' || I.B.st === 'err';
  const cards = [
    { n: '지킴이', ic: 'shield', c: '#2F5BFF', s: I.W.w, st: I.W.st, tl: [['마지막', I.W.last, I.W.st === 'ok' ? 'ok' : I.W.st === 'err' ? 'err' : ''], ['다음', I.W.st === 'ok' ? I.W.next : '–', '']], cap: '5분마다' },
    { n: '백업', ic: 'drive', c: '#00A3B8', s: I.B.w, st: I.B.st, tl: [['최근', bk ? md(bk.t) : '없음', I.B.st === 'ok' ? 'ok' : I.B.st === 'warn' ? 'warn' : 'err'], ['파일', bk ? bk.n + '개' : '–', '']], cap: bk ? 'backup_' + bk.name : '', mono: 1, btn: 'backup_now', bt: '지금 백업', bi: 'drive', fill: bad },
    { n: '텔레그램', ic: 'send', c: '#5B2BD9', s: I.T.w, st: I.T.st, tl: [['마지막 성공', I.lo ? md(I.lo) : '없음', I.lo ? 'ok' : ''], ['마지막 오류', I.le && I.le.t ? md(I.le.t) + (I.le.msg ? `<br><span style="color:#FF8386">${esc(I.le.msg)}</span>` : '') : '없음', I.le && I.le.t && (!I.lo || I.le.t > I.lo) ? 'err' : '']], btn: 'notify_test', bt: '시험 전송', bi: 'send' },
  ];
  setHTML($('#chk3'), cards.map(c => `<div class="ck" style="--sc:${SCOL[c.st] || SCOL.ok}">
    <div class="ck-h"><span class="sq" style="--tc:${c.c}">${ic(c.ic, 14)}</span><span class="ck-n">${c.n}</span></div>
    <div class="ck-s">${esc(c.s)}</div>
    <div class="tl2">${c.tl.map(t => `<div class="tp ${t[2]}"><div class="k">${t[0]}</div><div class="v">${t[1]}</div></div>`).join('')}</div>
    ${c.cap ? `<div class="ck-c ${c.mono ? 'mono' : ''}" title="${esc(c.cap)}">${esc(c.cap)}</div>` : ''}
    ${c.btn ? `<button class="cbtn ${c.fill ? 'fill' : ''}" data-act="${c.btn}">${ic(c.bi, 14)}${c.bt}</button>` : `<div class="cnote">${ic('refresh', 13)}자동 점검</div>`}</div>`).join(''));
}

/* ── 24시간 접속 그래프 ── */
function mono(pts){
  const n=pts.length,dx=[],m=[],t=[];
  for(let i=0;i<n-1;i++){dx[i]=pts[i+1][0]-pts[i][0];m[i]=(pts[i+1][1]-pts[i][1])/dx[i];}
  t[0]=m[0];t[n-1]=m[n-2];
  for(let i=1;i<n-1;i++){ if(m[i-1]*m[i]<=0) t[i]=0; else t[i]=(m[i-1]+m[i])/2; }
  for(let i=0;i<n-1;i++){ if(m[i]===0){t[i]=0;t[i+1]=0;continue;} const a=t[i]/m[i],b=t[i+1]/m[i],h=a*a+b*b; if(h>9){const k=3/Math.sqrt(h);t[i]=k*a*m[i];t[i+1]=k*b*m[i];} }
  let d=`M${pts[0][0].toFixed(2)} ${pts[0][1].toFixed(2)}`;
  for(let i=0;i<n-1;i++){const h=dx[i]/3;d+=`C${(pts[i][0]+h).toFixed(2)} ${(pts[i][1]+t[i]*h).toFixed(2)} ${(pts[i+1][0]-h).toFixed(2)} ${(pts[i+1][1]-t[i+1]*h).toFixed(2)} ${pts[i+1][0].toFixed(2)} ${pts[i+1][1].toFixed(2)}`;}
  return d;
}

let chartKey = '';
function chartData() {
  const c = S.chart || {}, b = c.b && c.b.length === 24 ? c.b : Array.from({ length: 24 }, () => [0, 0, 0]);
  return { h0: c.h0 || 0, login: b.map(x => x[0]), guest: b.map(x => x[1]), fail: b.map(x => x[2]) };
}
function chart(force) {
  if (!S || !$('#v-ov').classList.contains('on')) return;
  const el = $('#chart'), W = el.clientWidth, H = el.clientHeight; if (!W || !H) return;
  const D = chartData(), key = JSON.stringify([D, W, H]); if (key === chartKey && !force) return; chartKey = key;
  el.setAttribute('viewBox', `0 0 ${W} ${H}`);
  const L = 6, R = 36, T = 12, B = 20, pw = W - L - R, ph = H - T - B;
  const mx = Math.max(0, ...D.login, ...D.guest, ...D.fail), top = Math.max(1, mx + (mx > 0 ? 1 : 0)), step = Math.max(1, Math.ceil(top / 5));
  const X = i => L + pw * i / 23, Y = v => T + ph * (1 - v / top);
  const IND = '#2F5BFF', TEAL = '#00D2E0', RED = '#FF4245';
  const hour = i => new Date((D.h0 + i * 3600) * 1000).getHours();
  let s = `<defs><linearGradient id="aG" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="${IND}" stop-opacity=".42"/><stop offset="1" stop-color="${IND}" stop-opacity="0"/></linearGradient></defs>`;
  let lastTick = -1;
  for (let v = 0; v <= top; v += step) { lastTick = v; const y = Y(v); s += `<line x1="${L}" x2="${W - R + 6}" y1="${y}" y2="${y}" stroke="rgba(150,178,255,${v === 0 ? .30 : .14})"/><text x="${W - R + 12}" y="${y + 4}" font-size="11" fill="rgba(220,228,250,.62)" font-family="${FONT}">${v + step > top ? v + '회' : v}</text>`; }
  for (let i = 0; i < 22; i += 3) s += `<text x="${X(i)}" y="${H - 3}" text-anchor="middle" font-size="11" fill="rgba(220,228,250,.62)" font-family="${FONT}">${p2(hour(i))}</text>`;
  s += `<text x="${X(23)}" y="${H - 3}" text-anchor="end" font-size="11" fill="rgba(235,238,250,.8)" font-family="${FONT}">지금</text>`;
  const P = a => a.map((v, i) => [X(i), Y(v)]);
  const dl = mono(P(D.login)), dg = mono(P(D.guest)), df = mono(P(D.fail));
  s += `<path d="${dl}L${X(23)} ${Y(0)}L${X(0)} ${Y(0)}Z" fill="rgba(47,91,255,.24)"/>`;
  s += `<path d="${df}L${X(23)} ${Y(0)}L${X(0)} ${Y(0)}Z" fill="rgba(255,66,69,.16)"/>`;
  s += `<path d="${dg}" stroke="${TEAL}" stroke-width="2" fill="none" stroke-linecap="round" stroke-linejoin="round"/>`;
  s += `<path d="${df}" stroke="${RED}" stroke-width="2" fill="none" stroke-linecap="round" stroke-linejoin="round"/>`;
  s += `<path d="${dl}" stroke="#4C77FF" stroke-width="2.6" fill="none" stroke-linecap="round" stroke-linejoin="round"/>`;
  s += `<g id="hv"></g><rect id="hvr" x="${L}" y="${T}" width="${pw}" height="${ph + 6}" fill="transparent"/>`;
  el.innerHTML = s; CH = { X, Y, D, W, H, T, L, pw, ph, hour };
  if (mx > 0) {   /* 가장 큰 점 하나에 말풍선 (같으면 가장 최근) */
    let best = null; [['fail', RED, '실패'], ['login', '#4C77FF', '로그인'], ['guest', TEAL, '게스트']].forEach(([k, c, nm]) => { D[k].forEach((v, i) => { if (v > 0 && (!best || v > best.v || (v === best.v && i >= best.i && k !== 'guest'))) best = { k, c, nm, v, i }; }); });
    if (best) hover(best.i, best);
  }
  /* 아래 띠: 한눈에 보는 합계 (눌러 움직이는 것은 아님) */
  const sc = $('#scrub'), SW = sc.clientWidth, SH = 26; sc.setAttribute('viewBox', `0 0 ${SW} ${SH}`);
  const sx = i => L + (SW - L - R) * i / 23, tot = D.login.map((v, i) => v + D.guest[i] + D.fail[i]), tm = Math.max(1, ...tot);
  const sp = mono(tot.map((v, i) => [sx(i), SH - 4 - (SH - 9) * v / tm]));
  sc.innerHTML = `<rect x="${L}" y="1" width="${SW - L - R}" height="${SH - 2}" rx="8" fill="#14275A"/><path d="${sp}L${sx(23)} ${SH - 4}L${sx(0)} ${SH - 4}Z" fill="rgba(47,91,255,.35)"/><path d="${sp}" stroke="#4C77FF" stroke-width="1" fill="none"/>`;
}
let CH = null;
function hover(i, best) {
  if (!CH) return; const { X, Y, D, W, T, ph, hour } = CH, g = $('#hv'); if (!g) return;
  const px = X(i), vals = [['로그인', D.login[i], '#4C77FF'], ['게스트', D.guest[i], '#00D2E0'], ['실패', D.fail[i], '#FF4245']];
  let s = `<line x1="${px}" x2="${px}" y1="${T}" y2="${Y(0)}" stroke="rgba(255,255,255,.28)"/>`;
  vals.forEach(v => { if (v[1] > 0 || !best) s += `<circle cx="${px}" cy="${Y(v[1])}" r="${best && v[2] !== best.c ? 0 : 4.4}" fill="${v[2]}" stroke="#fff" stroke-width="2"/>`; });
  const txt = best ? `${p2(hour(i))}시 · ${best.nm} ${best.v}` : `${p2(hour(i))}시 · 로그인 ${vals[0][1]} · 게스트 ${vals[1][1]} · 실패 ${vals[2][1]}`;
  const cv = hover.cv || (hover.cv = document.createElement('canvas').getContext('2d')); cv.font = `500 12px ${FONT}`;
  const tw = cv.measureText(txt).width + 38, py = best ? Y(D[best.k][i]) : Y(Math.max(...vals.map(v => v[1])));
  const tx = px > W / 2 ? px - tw - 12 : px + 12, ty = Math.max(T - 6, py - 14);
  s += `<g><rect x="${tx}" y="${ty}" width="${tw}" height="28" rx="14" fill="#14275A" stroke="rgba(130,160,255,.45)"/><circle cx="${tx + 14}" cy="${ty + 14}" r="3.5" fill="${best ? best.c : '#4C77FF'}"/><text x="${tx + 25}" y="${ty + 18.5}" font-size="12" font-weight="500" fill="#fff" font-family="${FONT}">${esc(txt)}</text></g>`;
  g.innerHTML = s;
}
$('#chart').addEventListener('mousemove', e => {
  if (!CH) return; const r = $('#chart').getBoundingClientRect(), x = e.clientX - r.left;
  const i = Math.max(0, Math.min(23, Math.round((x - CH.L) / CH.pw * 23))); hover(i, null);
});
$('#chart').addEventListener('mouseleave', () => { chartKey = ''; chart(true); });

/* ── 가운데 그림 ── */
let V = null, sceneKey = '';
function sceneModel() {
  const s = S, o = ov(), us = usersNow(), pcs = us.filter(x => dev(x.dev) !== '모바일'), mobs = us.filter(x => dev(x.dev) === '모바일');
  const pl = o.st === 'ok' ? (o.places || []).filter(p => p.blocked) : [], allb = o.st === 'ok' && o.all && o.all.blocked;
  const nm = a => a.length ? a[0].uid + (a.length > 1 ? ` 외 ${a.length - 1}명` : '') : '';
  const blk = pl.length ? pl[0].where.replace(/^공개 링크\s*·?\s*/, '') + (pl.length > 1 ? ` 외 ${pl.length - 1}곳` : '') : allb ? '모든 곳' : '';
  const d = s.data || {};
  return { on: !!s.srv, ts: !!s.ts, link: !!s.funnel, locked: o.st === 'ok' && !!o.lock.on, pcs: nm(pcs) ? [nm(pcs)] : [], mobs: nm(mobs) ? [nm(mobs)] : [], blk, data: { 케이스: d.케이스 || 0, run: d.run || 0, 확인필요: d.확인필요 || 0 } };
}
function sceneMaybe() {
  if (!S || !$('#v-ov').classList.contains('on')) return;
  const svg = $('#scene'); const k = JSON.stringify([sceneModel(), svg.clientWidth, svg.clientHeight, $('#railcap').offsetHeight]);
  if (k === sceneKey) return; scene();
}
function scene(){
  const svg=$('#scene'), W=svg.clientWidth, H=svg.clientHeight; V=sceneModel(); sceneKey=JSON.stringify([V,W,H,$('#railcap').offsetHeight]); svg.setAttribute('viewBox',`0 0 ${W} ${H}`);
  const DW=780, DH=600; const sr=svg.getBoundingClientRect();
  const zt=$('#railcap').getBoundingClientRect().bottom-sr.top+8+(H<480?18:0), zb0=$('.linkpill').getBoundingClientRect().top-sr.top-6, zb=zb0-(H<480?24:0);
  const ZT=172, ZB=488; let s=Math.min(W/DW,(zb-zt)/(ZB-ZT),1.12); const ox=(W-DW*s)/2, oy=zt+((zb-zt)-(ZB-ZT)*s)/2-ZT*s;
  const X0=356, Y0=338, C=Math.cos(Math.PI/6);
  const P=(x,y,z=0)=>[X0+(x-y)*C, Y0+(x+y)*0.5-z];
  const Wd=(sx,sy)=>{const a=(sx-X0)/C,b=2*(sy-Y0);return[(a+b)/2,(b-a)/2]};
  const T=p=>[ox+p[0]*s, oy+p[1]*s];
  const f=n=>n.toFixed(1); const pts=a=>a.map(p=>f(p[0])+','+f(p[1])).join(' ');
  const on=V.on, locked=V.locked, tsOn=V.ts, linkOn=V.link; const grp=a=>esc(a[0]);
  const EDGE='rgba(130,160,255,.65)', EDGE2='rgba(130,160,255,.32)', OFF='#48484A';
  const LIVE='#BCD3FF';
  const SL={top:'url(#fT)',left:'url(#fL)',right:'url(#fR)',edge:EDGE};
  function box(x,y,z,w,d,h,o){o=Object.assign({},SL,o||{});
    const t=[P(x,y,z+h),P(x+w,y,z+h),P(x+w,y+d,z+h),P(x,y+d,z+h)];
    const l=[P(x,y+d,z),P(x+w,y+d,z),P(x+w,y+d,z+h),P(x,y+d,z+h)];
    const r=[P(x+w,y,z),P(x+w,y+d,z),P(x+w,y+d,z+h),P(x+w,y,z+h)];
    let g=`<polygon points="${pts(l)}" fill="${o.left}"/><polygon points="${pts(r)}" fill="${o.right}"/><polygon points="${pts(t)}" fill="${o.top}"/>`;
    if(o.edge!=='none'){
      const ew=o.ew||1;
      g+=`<polyline class="edge" points="${pts([l[0],l[1],r[0]])}" fill="none" stroke="${o.edge}" stroke-opacity=".55" stroke-width="${ew}"/>`;
      g+=`<line class="edge" x1="${f(l[1][0])}" y1="${f(l[1][1])}" x2="${f(l[2][0])}" y2="${f(l[2][1])}" stroke="${o.edge}" stroke-opacity=".75" stroke-width="${ew}"/>`;
      g+=`<line class="edge" x1="${f(l[0][0])}" y1="${f(l[0][1])}" x2="${f(l[3][0])}" y2="${f(l[3][1])}" stroke="${o.edge}" stroke-opacity=".45" stroke-width="${ew}"/>`;
      g+=`<line class="edge" x1="${f(r[0][0])}" y1="${f(r[0][1])}" x2="${f(r[3][0])}" y2="${f(r[3][1])}" stroke="${o.edge}" stroke-opacity=".35" stroke-width="${ew}"/>`;
      g+=`<polygon class="edge" points="${pts(t)}" fill="none" stroke="${o.edgeTop||o.edge}" stroke-opacity=".95" stroke-width="${ew}"/>`;
    }
    return {svg:g,t,l,r};
  }
  const boxC=(c,z,w,d,h,o)=>box(c[0]-w/2,c[1]-d/2,z,w,d,h,o);
  function cyl(c,z,r,h,o){o=o||{};const T1=P(c[0],c[1],z+h),B=P(c[0],c[1],z),rx=r*1.2247,ry=r*0.7071;
    let g=`<path d="M${f(T1[0]-rx)} ${f(T1[1])}L${f(B[0]-rx)} ${f(B[1])}A${f(rx)} ${f(ry)} 0 0 0 ${f(B[0]+rx)} ${f(B[1])}L${f(T1[0]+rx)} ${f(T1[1])}Z" fill="url(#fC)" stroke="${o.edge||EDGE}" stroke-opacity=".5" stroke-width=".9"/>`;
    g+=`<ellipse cx="${f(T1[0])}" cy="${f(T1[1])}" rx="${f(rx)}" ry="${f(ry)}" fill="${o.top||'url(#fT)'}" stroke="${o.edge||EDGE}" stroke-width="1"/>`;
    return g;}
  // face transform: left (front-left) plane at world y=yf, spanning x0..x0+w, z0..z0+h ; local u right, v down
  const faceL=(x0,yf,z0,h,k=1)=>{const o=P(x0,yf,z0+h);return `matrix(${(C*k).toFixed(4)},${.5*k},0,${k},${f(o[0])},${f(o[1])})`;};
  let defs=`<defs>
   <linearGradient id="fT" x1="0" y1="0" x2="1" y2="1"><stop offset="0" stop-color="#16295F"/><stop offset="1" stop-color="#16295F"/></linearGradient>
   <linearGradient id="fL" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#0F1D47"/><stop offset="1" stop-color="#0F1D47"/></linearGradient>
   <linearGradient id="fR" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#0A1433"/><stop offset="1" stop-color="#0A1433"/></linearGradient>
   <linearGradient id="fC" x1="0" y1="0" x2="1" y2="0"><stop offset="0" stop-color="#4B24B8"/><stop offset=".55" stop-color="#4B24B8"/><stop offset="1" stop-color="#4B24B8"/></linearGradient>
   <linearGradient id="gTop" x1="0" y1="0" x2="1" y2="1"><stop offset="0" stop-color="#4C77FF"/><stop offset=".5" stop-color="#4C77FF"/><stop offset="1" stop-color="#4C77FF"/></linearGradient>
   <linearGradient id="gL" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#2F5BFF"/><stop offset=".35" stop-color="#2F5BFF"/><stop offset="1" stop-color="#2F5BFF"/></linearGradient>
   <linearGradient id="gR" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#1D3DBE"/><stop offset=".35" stop-color="#1D3DBE"/><stop offset="1" stop-color="#1D3DBE"/></linearGradient>
   <linearGradient id="scr" x1="0" y1="0" x2="1" y2="1"><stop offset="0" stop-color="#2F5BFF"/><stop offset=".55" stop-color="#2F5BFF"/><stop offset="1" stop-color="#2F5BFF"/></linearGradient>
   <linearGradient id="bez" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#0A1330"/><stop offset="1" stop-color="#0A1330"/></linearGradient>
   <linearGradient id="hxT" x1="0" y1="0" x2="1" y2="1"><stop offset="0" stop-color="#E6ECFF"/><stop offset="1" stop-color="#E6ECFF"/></linearGradient>
   <linearGradient id="portal" x1="0" y1="1" x2="0" y2="0"><stop offset="0" stop-color="#2F5BFF" stop-opacity=".35"/><stop offset="1" stop-color="#2F5BFF" stop-opacity="0"/></linearGradient>
   <linearGradient id="beam" x1="0" y1="1" x2="0" y2="0"><stop offset="0" stop-color="#2F5BFF" stop-opacity="0"/><stop offset="1" stop-color="#2F5BFF" stop-opacity="0"/></linearGradient>
   <linearGradient id="redT" x1="0" y1="0" x2="1" y2="1"><stop offset="0" stop-color="#FF4245"/><stop offset="1" stop-color="#FF4245"/></linearGradient>
   <linearGradient id="redL" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#C22A2D"/><stop offset="1" stop-color="#C22A2D"/></linearGradient>
   <linearGradient id="redR" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#8C1A1D"/><stop offset="1" stop-color="#8C1A1D"/></linearGradient>
   <linearGradient id="plateT" x1="0" y1="0" x2="1" y2="1"><stop offset="0" stop-color="#0F1B3D"/><stop offset=".5" stop-color="#0F1B3D"/><stop offset="1" stop-color="#0F1B3D"/></linearGradient>
   <linearGradient id="cld" gradientUnits="userSpaceOnUse" x1="0" y1="4" x2="0" y2="40"><stop offset="0" stop-color="#EAF0FF"/><stop offset="1" stop-color="#EAF0FF"/></linearGradient>
   <filter id="blur6" x="-50%" y="-50%" width="200%" height="200%"><feGaussianBlur stdDeviation="6"/></filter>
   <filter id="blur14" x="-80%" y="-80%" width="260%" height="260%"><feGaussianBlur stdDeviation="14"/></filter>
   <filter id="blur30" x="-80%" y="-80%" width="260%" height="260%"><feGaussianBlur stdDeviation="30"/></filter>
   <filter id="glow" x="-30%" y="-30%" width="160%" height="160%"><feGaussianBlur stdDeviation="2.2" result="b"/><feMerge><feMergeNode in="b"/><feMergeNode in="SourceGraphic"/></feMerge></filter>
  </defs>`;
  let g='';
  const pcS=[196,330];
  let dots='';
  for(let i=-17;i<=17;i++)for(let j=-17;j<=17;j++){const p=P(i*20,j*20,0);
    const dd=Math.hypot((p[0]-390)/400,(p[1]-338)/230); if(dd>1) continue; const a=.34*Math.pow(1-dd,1.3);
    if(a<.02) continue; dots+=`<circle cx="${f(p[0])}" cy="${f(p[1])}" r="${(i%5===0&&j%5===0)?1.4:.85}" fill="rgba(130,160,255,${a.toFixed(3)})"/>`;}
  g+=dots;
  const PL=150, PLh=7;
  g+=box(-PL,-PL,-PLh,PL*2,PL*2,PLh,{top:'url(#plateT)',left:'#0A1330',right:'#060C20',edge:'rgba(130,160,255,.5)'}).svg;
  const IN=PL-10; g+=`<polygon points="${pts([P(-IN,-IN),P(IN,-IN),P(IN,IN),P(-IN,IN)])}" fill="none" stroke="rgba(130,160,255,.2)" stroke-dasharray="3 5"/>`;
  [[-PL,-PL],[PL,-PL],[PL,PL],[-PL,PL]].forEach(([x,y])=>{const p=P(x,y,0);g+=`<circle cx="${f(p[0])}" cy="${f(p[1])}" r="2" fill="#6F95FF" opacity=".9"/>`;});

  const N={pc:Wd(196,334), data:Wd(108,412), hub:Wd(398,262), gate:Wd(470,402), mon:Wd(604,276), mob:Wd(640,356), blk:Wd(652,428)};
  const live=on;
  function route(a,b,order){ return order==='y'?[a,[a[0],b[1]],b]:[a,[b[0],a[1]],b]; }
  function polyLen(ps){let L=0;for(let i=1;i<ps.length;i++)L+=Math.hypot(ps[i][0]-ps[i-1][0],ps[i][1]-ps[i-1][1]);return L;}
  function at(ps,t){const L=polyLen(ps)*t;let acc=0;for(let i=1;i<ps.length;i++){const sl=Math.hypot(ps[i][0]-ps[i-1][0],ps[i][1]-ps[i-1][1]);if(acc+sl>=L){const u=(L-acc)/sl;return[ps[i-1][0]+(ps[i][0]-ps[i-1][0])*u,ps[i-1][1]+(ps[i][1]-ps[i-1][1])*u];}acc+=sl;}return ps[ps.length-1];}
  function split(ps,t){const L=polyLen(ps)*t;let acc=0,a=[ps[0]];for(let i=1;i<ps.length;i++){const sl=Math.hypot(ps[i][0]-ps[i-1][0],ps[i][1]-ps[i-1][1]);if(acc+sl>=L){const u=(L-acc)/sl;const m=[ps[i-1][0]+(ps[i][0]-ps[i-1][0])*u,ps[i-1][1]+(ps[i][1]-ps[i-1][1])*u];a.push(m);return[a,[m].concat(ps.slice(i))];}a.push(ps[i]);acc+=sl;}return[a,[]];}
  const chips=[];
  function road(a,b,order,mode){
    const ws=route(a,b,order); const sp=ws.map(w=>P(w[0],w[1],0));
    let r=`<polyline points="${pts(sp)}" fill="none" stroke="rgba(130,160,255,.10)" stroke-width="9" stroke-linejoin="round" stroke-linecap="round"/>`;
    if(mode==='live'){
      r+=`<polyline points="${pts(sp)}" fill="none" stroke="#2F5BFF" stroke-width="5" stroke-opacity=".45" stroke-linejoin="round"/>`;
      r+=`<polyline points="${pts(sp)}" fill="none" stroke="${LIVE}" stroke-opacity=".8" stroke-width="1.6" stroke-linejoin="round"/>`;
      r+=`<polyline class="flow" points="${pts(sp)}" fill="none" stroke="#fff" stroke-width="2.4" stroke-dasharray="3 9" stroke-linecap="round" stroke-linejoin="round"/>`;
    } else if(mode==='off'){
      r+=`<polyline points="${pts(sp)}" fill="none" stroke="${OFF}" stroke-width="1.6" stroke-dasharray="4 4"/>`;
    } else if(mode==='cut'){
      const [p1,p2]=split(sp,.5), g1=split(p1,.86)[0], g2=split(p2,.14)[1];
      r+=`<polyline points="${pts(g1)}" fill="none" stroke="${LIVE}" stroke-opacity=".45" stroke-width="1.5" stroke-linejoin="round"/>`;
      r+=`<polyline points="${pts(g2)}" fill="none" stroke="#636366" stroke-opacity=".8" stroke-width="1.4" stroke-dasharray="3 4" stroke-linejoin="round"/>`;
      chips.push(at(sp,.5));
    }
    return r;
  }
  g+=road(N.pc,N.hub,'x',on&&tsOn?'live':'off');
  g+=road(N.pc,N.gate,'y',on&&linkOn?'live':'off');
  g+=road(N.hub,N.mon,'y',locked?'cut':(V.pcs.length&&on&&tsOn?'live':'off'));
  g+=road(N.gate,N.mob,'y',locked?'cut':(V.mobs.length&&on&&linkOn?'live':'off'));
  if(V.blk) g+=road(N.gate,N.blk,'y','off');

  const nodes=[];
  // PC
  nodes.push({d:N.pc[0]+N.pc[1],svg:(()=>{const c=N.pc;let n='';
    n+=boxC(c,0,100,100,8,{top:'#0F1B3D'}).svg;
    const tw=boxC(c,8,62,62,104,on?{left:'url(#gL)',right:'url(#gR)',top:'url(#gTop)',edge:'#6F95FF',edgeTop:'#F1ECFF'}:{edge:OFF});
    n+=tw.svg;
    for(let k=0;k<6;k++){const z=26+k*14,y=c[1]+31; const a=P(c[0]-24,y,z),b=P(c[0]+20,y,z),a2=P(c[0]-24,y,z+6),b2=P(c[0]+20,y,z+6);
      n+=`<polygon points="${pts([a,b,b2,a2])}" fill="rgba(5,3,20,.45)" stroke="rgba(195,180,255,${on?.30:.1})" stroke-width=".7"/>`;
      const led=P(c[0]+25,y,z+3); n+=`<circle cx="${f(led[0])}" cy="${f(led[1])}" r="1.3" fill="${on?(k===2?'#FF9230':'#30D158'):OFF}" />`;}
    for(let k=0;k<9;k++){const x=c[0]+31,y=c[1]-22+k*5.5; const a=P(x,y,30),b=P(x,y,96); n+=`<line x1="${f(a[0])}" y1="${f(a[1])}" x2="${f(b[0])}" y2="${f(b[1])}" stroke="rgba(255,255,255,.07)"/>`;}
    const hx=boxC([c[0]-2,c[1]-12],112,40,22,15,{top:'url(#hxT)',left:'#AEBBE0',right:'#8393C2',edge:'#F3F1FF',ew:.8});
    n+=hx.svg;
    for(let k=1;k<13;k++){const x=c[0]-22+k*3.1,y=c[1]-1; const a=P(x,y,112.5),b=P(x,y,126.5); n+=`<line x1="${f(a[0])}" y1="${f(a[1])}" x2="${f(b[0])}" y2="${f(b[1])}" stroke="#5A6A9A" stroke-width=".8"/>`;
      const a2=P(x,c[1]-23,127),b2=P(x,c[1]-1,127); n+=`<line x1="${f(a2[0])}" y1="${f(a2[1])}" x2="${f(b2[0])}" y2="${f(b2[1])}" stroke="#AEBBE0" stroke-width=".6"/>`;}
    [[-4,117],[4,122],[-4,122],[4,117]].forEach(([dy,z])=>{const p=P(c[0]+18.5,c[1]-12+dy,z);n+=`<ellipse cx="${f(p[0])}" cy="${f(p[1])}" rx="1.6" ry="1.8" fill="#FF7A2E" stroke="#FFC9A3" stroke-width=".6"/>`;});
    return n;})()});
  // DATA + iso cloud
  nodes.push({d:N.data[0]+N.data[1],svg:(()=>{const c=N.data;let n='';
    n+=boxC(c,0,70,70,4,{top:'#0F1B3D'}).svg;
    for(let k=0;k<3;k++){n+=cyl(c,4+k*14,24,10,{top:'#6C3FF0',edge:'#9B7BFF'});
      const p=P(c[0],c[1],4+k*14+5); n+=`<line x1="${f(p[0]-22)}" y1="${f(p[1]+8)}" x2="${f(p[0]-12)}" y2="${f(p[1]+10.5)}" stroke="#00D2E0" stroke-width="1.4" stroke-linecap="round" opacity=".9"/>`;}
    const tp=P(c[0],c[1],46), cl=P(c[0],c[1],106);
    // soft ground shadow of the cloud on the top disc
    n+=`<line class="flow" x1="${f(tp[0])}" y1="${f(tp[1]-6)}" x2="${f(cl[0])}" y2="${f(cl[1]+16)}" stroke="#BCD3FF" stroke-opacity=".8" stroke-width="1.4" stroke-dasharray="2 5"/>`;
    const cs=[[14,28,10],[29,18,14],[45,23,12],[54,30,9]];
    const shapes=(extra)=>cs.map(q=>`<circle cx="${q[0]}" cy="${q[1]}" r="${q[2]}" ${extra}/>`).join('')+`<rect x="14" y="26" width="40" height="13" ${extra}/>`;
    const CK=1.3, e0=cl[0]-C*33*CK, f0=cl[1]-0.5*33*CK-22*CK;
    let cg='';
    for(let t=12;t>=1;t--){cg+=`<g transform="translate(${(C*t).toFixed(2)},${(-0.5*t).toFixed(2)})" fill="${t>6?'#231C52':'#2F2670'}">${shapes('')}</g>`;}
    cg+=`<g fill="none" stroke="#E6DEFF" stroke-width="3.2" stroke-linejoin="round">${shapes('')}</g>`;
    cg+=`<g fill="url(#cld)">${shapes('')}</g>`;
    cg+=`<path d="M33 35 V20 M27 26 L33 20 L39 26" fill="none" stroke="#5A43D8" stroke-width="2.6" stroke-linecap="round" stroke-linejoin="round"/>`;
    n+=`<g transform="matrix(${(C*CK).toFixed(4)},${.5*CK},0,${CK},${f(e0)},${f(f0)})">${cg}</g>`;
    return n;})()});
  // HUB
  nodes.push({d:N.hub[0]+N.hub[1],svg:(()=>{const c=N.hub;let n='';
    function hex(R,z,h,top,edge){const V=[];for(let k=0;k<6;k++){const a=(k*60+30)*Math.PI/180;V.push([c[0]+R*Math.cos(a),c[1]+R*Math.sin(a)]);}
      let o='';const faces=[];for(let k=0;k<6;k++){const A=V[k],B=V[(k+1)%6];const nA=(k*60+60)*Math.PI/180;const vis=Math.cos(nA)+Math.sin(nA);if(vis<=0.01)continue;
        const t=(Math.sin(nA)-Math.cos(nA)+1.414)/2.828;const col=`rgb(${Math.round(12+t*16)},${Math.round(28+t*22)},${Math.round(84+t*52)})`;
        faces.push(`<polygon points="${pts([P(A[0],A[1],z),P(B[0],B[1],z),P(B[0],B[1],z+h),P(A[0],A[1],z+h)])}" fill="${col}" stroke="${edge}" stroke-opacity=".45" stroke-width=".8"/>`);}
      o+=faces.join('');o+=`<polygon class="edge" points="${pts(V.map(v=>P(v[0],v[1],z+h)))}" fill="${top}" stroke="${edge}" stroke-width="1"/>`;return o;}
    const ce=tsOn?'#6F95FF':OFF;
    n+=hex(62,0,10,'url(#fT)',ce);
    n+=hex(46,10,9,'#1A3278',ce);
    const rc=P(c[0],c[1],19); n+=`<ellipse cx="${f(rc[0])}" cy="${f(rc[1])}" rx="${f(36*1.2247)}" ry="${f(36*.7071)}" fill="none" stroke="#6F95FF" stroke-opacity=".7" stroke-width="1" stroke-dasharray="2 3"/>`;
    const bright=[[0,1],[1,1],[2,1],[1,2]];
    for(let i=0;i<3;i++)for(let j=0;j<3;j++){const p=P(c[0]+(i-1)*13,c[1]+(j-1)*13,19);const isB=bright.some(b=>b[0]===i&&b[1]===j);
      n+=`<ellipse cx="${f(p[0])}" cy="${f(p[1])}" rx="${f(4.4*1.2247)}" ry="${f(4.4*.7071)}" fill="${isB?'#F4F1FF':'rgba(244,241,255,.22)'}" ${isB?'filter="url(#glow)"':''}/>`;}
    return n;})()});
  // GATE
  nodes.push({d:N.gate[0]+N.gate[1],svg:(()=>{const c=N.gate;let n='';const lv=linkOn;const ce=lv?EDGE:OFF;
    n+=boxC(c,0,96,40,5,{top:'#0F1B3D'}).svg;
    const fl=[P(c[0]-24,c[1]-8,5),P(c[0]+24,c[1]-8,5),P(c[0]+24,c[1]+8,5),P(c[0]-24,c[1]+8,5)];
    if(lv) n+=`<polygon points="${pts(fl)}" fill="#2F5BFF" opacity=".0"/><polygon points="${pts(fl)}" fill="#2F5BFF" opacity=".6"/>`;
    n+=box(c[0]-38,c[1]-8,5,14,16,56,{edge:ce,top:'#6C3FF0',left:'#5B2BD9',right:'#3F1CA3'}).svg;
    if(lv) n+=`<polygon points="${pts([P(c[0]-24,c[1],5),P(c[0]+24,c[1],5),P(c[0]+24,c[1],61),P(c[0]-24,c[1],61)])}" fill="url(#portal)"/>`;
    n+=box(c[0]+24,c[1]-8,5,14,16,56,{edge:ce,top:'#6C3FF0',left:'#5B2BD9',right:'#3F1CA3'}).svg;
    n+=box(c[0]-42,c[1]-10,61,84,20,12,{edge:ce,top:'#14275A',left:'#0F1D47',right:'#0A1433'}).svg;
    return n;})()});
  // DEVICES
  const devOpA=V.pcs.length?(locked?.4:1):.3, devOpB=V.mobs.length?(locked?.4:1):.3;
  const sideR=(x1,yf,d,z0,h)=>`<polygon points="${pts([P(x1,yf,z0),P(x1,yf-d,z0),P(x1,yf-d,z0+h),P(x1,yf,z0+h)])}" fill="#0A1433" stroke="${EDGE}" stroke-opacity=".6" stroke-width=".8"/>`;
  const topF=(x0,x1,yf,d,z1)=>`<polygon points="${pts([P(x0,yf-d,z1),P(x1,yf-d,z1),P(x1,yf,z1),P(x0,yf,z1)])}" fill="#4B24B8" stroke="${EDGE}" stroke-opacity=".7" stroke-width=".8"/>`;
  // monitor
  nodes.push({d:N.mon[0]+N.mon[1],svg:(()=>{const c=N.mon;let n=`<g opacity="${devOpA}">`;
    n+=boxC(c,0,56,56,4,{top:'#0F1B3D',edge:EDGE2}).svg;
    n+=boxC(c,4,30,17,2,{top:'#14275A',left:'#0F1D47',right:'#0A1433',edge:EDGE2}).svg;
    n+=boxC(c,6,7,5,14,{top:'#14275A',left:'#0F1D47',right:'#0A1433',edge:'none'}).svg;
    const K=1.3,w=46,h=29,z0=22,d=3.6,x0=c[0]-w*K/2,yf=c[1]+d/2,wK=w*K,hK=h*K;
    n+=sideR(x0+wK,yf,d,z0,hK)+topF(x0,x0+wK,yf,d,z0+hK);
    n+=`<g transform="${faceL(x0,yf,z0,hK,K)}"><rect x="0" y="0" width="${w}" height="${h}" rx="2.6" fill="url(#bez)" stroke="#CFC6FF" stroke-opacity=".7" stroke-width=".7"/>
      <rect x="1.8" y="1.8" width="${w-3.6}" height="${h-5.6}" rx="1.4" fill="${locked?'#1B1740':'url(#scr)'}"/>
      <g fill="#fff" opacity=".85"><circle cx="5" cy="5" r=".8"/><circle cx="7.4" cy="5" r=".8"/><circle cx="9.8" cy="5" r=".8"/></g>
      <rect x="5" y="9" width="17" height="2" rx="1" fill="#fff" opacity=".8"/><rect x="5" y="13" width="26" height="1.6" rx=".8" fill="#fff" opacity=".5"/><rect x="5" y="16.5" width="21" height="1.6" rx=".8" fill="#fff" opacity=".5"/>
      <rect x="30" y="8.6" width="11" height="8" rx="1.4" fill="#fff" opacity=".28"/><path d="M31.5 15.4 L34.5 12 L37 14 L40 10.4" fill="none" stroke="#fff" stroke-width=".9" opacity=".9"/>
      <circle cx="${w/2}" cy="${h-2.1}" r=".7" fill="#CFC6FF" opacity=".7"/></g>`;
    return n+'</g>';})()});
  // phone
  nodes.push({d:N.mob[0]+N.mob[1],svg:(()=>{const c=N.mob;let n=`<g opacity="${devOpB}">`;
    n+=boxC(c,0,46,46,4,{top:'#0F1B3D',edge:EDGE2}).svg;
    n+=boxC(c,4,13,6,2,{top:'#14275A',left:'#0F1D47',right:'#0A1433',edge:EDGE2,ew:.7}).svg;
    const K=1.32,w=18,h=34,z0=6,d=3.4,x0=c[0]-w*K/2,yf=c[1]+d/2,wK=w*K,hK=h*K;
    n+=sideR(x0+wK,yf,d,z0,hK)+topF(x0,x0+wK,yf,d,z0+hK);
    n+=`<g transform="${faceL(x0,yf,z0,hK,K)}"><rect x="0" y="0" width="${w}" height="${h}" rx="3.6" fill="url(#bez)" stroke="#CFC6FF" stroke-opacity=".75" stroke-width=".7"/>
      <rect x=".9" y=".9" width="${w-1.8}" height="${h-1.8}" rx="2.8" fill="${locked?'#1B1740':'url(#scr)'}"/>
      <rect x="${w/2-3}" y="2.2" width="6" height="1.9" rx=".95" fill="#0D0B1F"/>
      <rect x="2.6" y="8" width="8" height="1.8" rx=".9" fill="#fff" opacity=".85"/><rect x="2.6" y="12" width="12.8" height="6.5" rx="1.4" fill="#fff" opacity=".3"/>
      <rect x="2.6" y="20.5" width="12.8" height="1.4" rx=".7" fill="#fff" opacity=".5"/><rect x="2.6" y="23.6" width="9" height="1.4" rx=".7" fill="#fff" opacity=".5"/>
      <rect x="${w/2-3.2}" y="${h-3}" width="6.4" height=".9" rx=".45" fill="#fff" opacity=".8"/></g>`;
    return n+'</g>';})()});
  if(V.blk){
    nodes.push({d:N.blk[0]+N.blk[1],svg:(()=>{const c=N.blk;let n='';
      const b0=P(c[0],c[1],0); n+=`<ellipse cx="${f(b0[0])}" cy="${f(b0[1])}" rx="40" ry="22" fill="#FF4245" opacity=".30" filter="url(#blur6)"/>`;
      n+=boxC(c,0,36,36,4,{top:'#4A1013',left:'#33090B',right:'#220607',edge:'#FF4245'}).svg;
      const bk=boxC(c,4,22,22,22,{top:'url(#redT)',left:'url(#redL)',right:'url(#redR)',edge:'#FFB3B4',edgeTop:'#FFE0E0'});
      n+=`<polygon points="${pts(bk.t)}" fill="#FF4245" opacity=".9" filter="url(#blur14)"/>`+bk.svg;
      return n;})()});
  }
  nodes.sort((a,b)=>a.d-b.d).forEach(nd=>g+=`<g class="node">${nd.svg}</g>`);

  let ov='';
  chips.forEach(cp=>{const p=T(cp);ov+=`<g transform="translate(${f(p[0])},${f(p[1])})"><rect x="-13" y="-10" width="26" height="20" rx="10" fill="rgba(60,34,8,.92)" stroke="#FF9230" stroke-opacity=".85"/><g transform="translate(-7,-7) scale(.58)" fill="none" stroke="#FF9230" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round"><rect width="18" height="11" x="3" y="11" rx="2"/><path d="M7 11V7a5 5 0 0 1 10 0v4"/></g></g>`;});
  const cv=document.createElement('canvas').getContext('2d');
  const tw=(t,wt)=>{cv.font=`${wt} 12px ${FONT}`;return cv.measureText(t).width;};
  function label(anchor,dy,dx,parts,o){o=o||{};const a=T(anchor);const e=[a[0],a[1]+dy];const dir=Math.sign(dx);
    const w=parts.reduce((s,p)=>s+tw(p[0],p[2]||400),0)+24; const x0=Math.max(84,Math.min(W-84-w,dir>0?e[0]+dx:e[0]+dx-w)); const y0=e[1]-13;
    const dc=o.dot||'#30D158', op=o.op||1;
    let l=`<g class="lbl" opacity="${op}">`;
    l+=`<polyline points="${f(a[0])},${f(a[1])} ${f(e[0])},${f(e[1])} ${f(e[0]+dx)},${f(e[1])}" fill="none" stroke="rgba(235,235,245,.40)" stroke-width="1"/>`;
    l+=`${o.pulse?`<circle cx="${f(a[0])}" cy="${f(a[1])}" r="8" fill="${dc}" opacity=".24" class="pulse"/>`:''}<circle cx="${f(a[0])}" cy="${f(a[1])}" r="3.6" fill="${dc}" stroke="#0b0a12" stroke-width="1.2"/>`;
    l+=`<rect x="${f(x0)}" y="${f(y0)}" width="${f(w)}" height="26" rx="13" fill="${o.bg||'rgba(15,27,61,.94)'}" stroke="${o.stroke||'rgba(130,160,255,.45)'}"/>`;
    l+=`<text x="${f(x0+12)}" y="${f(y0+17.2)}" font-size="12">`+parts.map(p=>`<tspan fill="${p[1]}" font-weight="${p[2]||400}">${p[0]}</tspan>`).join('')+`</text></g>`;
    return l;}
  const G='#30D158',S='rgba(235,235,245,.66)',Pm='#fff';
  const c=N, X=esc;
  ov+=label(P(c.pc[0],c.pc[1],127),-30,-14,[['이 PC',Pm,500],[' · ',S],[on?'서버 켜짐':'꺼짐',on?G:S]],{dot:on?'#30D158':'#636366'});
  const dd=V.data, need=+dd.확인필요||0;
  ov+=label(P(c.data[0],c.data[1],0),50,14,[['데이터',Pm,500],[' · Case '+dd.케이스+' · Run '+dd.run+' · ',S],['확인 필요 '+need,need?'#FFB066':S,need?500:400]],{dot:need?'#FF9230':'#30D158'});
  ov+=label(P(c.hub[0],c.hub[1],19),-62,-14,[['Tailscale',Pm,500],[' · ',S],[tsOn?'연결됨':'꺼짐',tsOn?G:S]],{dot:tsOn?'#30D158':'#636366'});
  ov+=label(P(c.gate[0],c.gate[1],73),-30,14,[['공개 링크',Pm,500],[' · ',S],[linkOn?'켜짐':'꺼짐',linkOn?G:S]],{dot:linkOn?'#30D158':'#636366'});
  const dop=locked?.5:1;
  if(V.pcs.length) ov+=label(P(c.mon[0],c.mon[1],62),-30,-14,[[grp(V.pcs),Pm,500],[' · PC',S]],{op:dop,dot:locked?'#636366':'#30D158'});
  if(V.mobs.length) ov+=label(P(c.mob[0],c.mob[1],6),50,-14,[[grp(V.mobs),Pm,500],[' · 모바일',S]],{op:dop,dot:locked?'#636366':'#30D158'});
  if(V.blk) ov+=label(P(c.blk[0],c.blk[1],4),40,-14,[['차단된 IP',"#FFD2D3",500],[' · '+X(V.blk),"#FF9B9D"]],{dot:'#FF4245',pulse:true,bg:'rgba(74,16,19,.95)',stroke:'rgba(255,66,69,.7)'});
  svg.innerHTML=defs+`<g transform="translate(${f(ox)},${f(oy)}) scale(${s.toFixed(4)})">${g}</g>`+ov;
}


/* ── 개요 ── */
function renderOv() {
  if (!S) return;
  rail(); gauge(); tiles(); bars(); checks3();
  if (setHTML($('#cNow'), nowCard(false))) { }
  chart(); sceneMaybe();
}

/* ── 접속 탭 ── */
const LOG = { rows: [], accts: [], fail: false, acct: '', sig: '', loaded: false, err: '' };
let KN = null, KNsig = '';
function connSkeleton() {
  if ($('#c-log').dataset.ready) return; $('#c-log').dataset.ready = 1;
  $('#c-log').innerHTML = `<div class="card-h"><h2>접속 기록</h2><span class="hint" id="lg-n"></span><span class="sp"></span>
    <button class="chipb on" data-lf="">전체</button><button class="chipb" data-lf="1">실패만</button>
    <select class="sel2" id="lg-acct" aria-label="계정"><option value="">모든 계정</option></select></div><div class="logbox" id="logbody"><div class="quiet">불러오는 중…</div></div>`;
  $('#c-known').innerHTML = `<div class="card-h"><h2>알려진 기기</h2><span class="hint" id="kn-n"></span><span class="sp"></span><button class="b2 sm red" data-act="knall">모두 지우기</button></div><div id="knbody"><div class="quiet">불러오는 중…</div></div>`;
}
async function loadLog() {
  const r = await api().log_all();
  if (!r.ok) { LOG.err = r.msg; drawLog(); say(r.msg, true); return; }
  LOG.err = ''; LOG.rows = r.rows; LOG.accts = r.accts; LOG.loaded = true; if (LOG.acct && !LOG.accts.includes(LOG.acct)) LOG.acct = '';
  const sel = $('#lg-acct'); if (sel) { sel.innerHTML = `<option value="">모든 계정</option>` + LOG.accts.map(a => `<option value="${esc(a)}">${esc(a)}</option>`).join(''); sel.value = LOG.acct; }
  drawLog();
}
function drawLog() {
  const body = $('#logbody'); if (!body) return;
  $$('#c-log [data-lf]').forEach(b => b.classList.toggle('on', !!b.dataset.lf === LOG.fail));
  if (LOG.err) { body.innerHTML = `<div class="quiet">${esc(LOG.err)}</div>`; return; }
  const rows = LOG.rows.filter(r => (!LOG.fail || !r.ok) && (!LOG.acct || r.acct === LOG.acct));
  $('#lg-n').textContent = `${rows.length}건`;
  body.innerHTML = rows.length ? `<table class="lt"><thead><tr><th>시간</th><th>기기</th><th>계정</th><th>위치</th><th>결과</th></tr></thead><tbody>` + rows.slice(0, 500).map(x => `<tr><td>${esc(x.t.slice(5))}</td><td>${esc(dev(x.dev))}</td><td>${esc(x.acct || '–')}</td><td title="${esc(x.where)}">${esc(x.where)}</td>
    <td class="res" style="color:${x.ok ? '#5BE07E' : '#FF8386'}" title="${esc(x.note)}">${x.ok ? '성공' : '실패'}${x.note ? ' · ' + esc(x.note) : ''}</td></tr>`).join('') + '</tbody></table>' + (rows.length > 500 ? '<div class="quiet" style="margin-top:8px">최근 500건만 보입니다</div>' : '')
    : '<div class="quiet">해당하는 기록이 없습니다</div>';
}
async function loadKnown() {
  const r = await api().known(); KN = r; drawKnown();
}
function drawKnown() {
  const body = $('#knbody'); if (!body || !KN) return;
  const d = KN.data || {}, ids = Object.keys(d);
  $('#kn-n').textContent = KN.live ? `${S && S.known_n || 0}대` : '서버에서 받지 못해 파일에서 읽었습니다 · 지우기는 서버를 다시 켜면 됩니다';
  const li = a => a.length ? a.map(x => `<li>${esc(x)}</li>`).join('') : '<li class="none">없음</li>';
  body.innerHTML = ids.length ? ids.map(id => `<div class="kn"><h3>${esc(id)}<span class="hint">기기 ${d[id].dev.length} · 네트워크 ${d[id].net.length}</span><span style="flex:1"></span><button class="b2 sm red" data-act="kr" data-id="${esc(id)}"${KN.live ? '' : ' disabled'}>기록 지우기</button></h3>
    <div class="k">기기</div><ul>${li(d[id].dev)}</ul><div class="k">네트워크</div><ul>${li(d[id].net)}</ul></div>`).join('') : '<div class="quiet">아직 기록된 기기가 없습니다</div>';
}
function renderConn() {
  connSkeleton();
  setHTML($('#c-now2'), nowCard(true));
  const a = S.access || {}, sig = [(a.recent && a.recent[0] && a.recent[0].t) || '', a.today, a.fail_today].join('|');
  if (!LOG.loaded || sig !== LOG.sig) { LOG.sig = sig; loadLog(); }
  if (!KN || KNsig !== String(S.known_n)) { KNsig = String(S.known_n); loadKnown(); }
}

/* ── 데이터 탭 ── */
function renderData() {
  const d = S.data || {}, h = S.hl;
  const watcher = S.app ? ['ok', 'HXAR 창'] : h ? ['ok', `헤드리스 · 마지막 확인 ${h.last || '–'}`] : ['warn', '없음 → OneDrive 자동 수신 안 됨'];
  const T = [['화면 데이터 갱신', d.갱신 || '–', '', 'clock', '#00A3B8'], ['케이스', d.케이스 || 0, '개', 'grid', '#2F5BFF'], ['run', d.run || 0, '개', 'db', '#5B2BD9'], ['확인 필요', d.확인필요 || 0, '건', 'alert', d.확인필요 ? '#FF9230' : '#30D158']];
  setHTML($('#d-tiles'), T.map(t => `<div class="tile" style="--tc:${t[4]};height:92px"><div class="tlb"><span class="sq">${ic(t[3], 14)}</span>${t[0]}</div><div class="tv"><b style="${t[0] === '화면 데이터 갱신' ? 'font-size:19px' : ''}">${esc(t[1])}</b><span>${t[2]}</span></div></div>`).join(''));
  setHTML($('#d-main'), `<div class="card-h"><h2>데이터</h2></div>
    <dl class="kv2"><dt>확인 필요</dt><dd class="${d.확인필요 ? 'warn' : ''}">${d.확인필요 ? d.확인필요 + '건 (HXAR에서 진단 결과 확인)' : '없음'}</dd>
    <dt>OneDrive</dt><dd>${d.OneDrive ? '마지막 수신 ' + esc(d.OneDrive) : '새로 받은 파일 없음'}</dd>
    <dt>지금 보는 곳</dt><dd class="${watcher[0]}">${esc(watcher[1])}</dd></dl>
    <div class="btnrow" style="margin-top:14px"><button class="b2 pri" data-act="open_app">${S.app ? 'HXAR 앞으로' : 'HXAR 열기'}</button><button class="b2" data-act="open_data">데이터 폴더</button></div>`);
  const dis = S.app && !h;
  setHTML($('#d-hl'), `<div class="card-h"><h2>HXAR 헤드리스</h2></div>
    <div class="srow"><div class="tx2"><div class="t1">창 없이 뒤에서 자동 정리 · OneDrive 감시</div><div class="t2">${S.app ? 'HXAR 창이 열려 있어 쉬는 중 (창을 닫으면 다시 이어 감)' : h ? `켜짐 · ${esc(h.since)}부터 · 자동 정리 ${h.정리}번` : '가벼운 감시 프로그램입니다. HXAR 창을 열면 스스로 쉽니다.'}</div></div>
      <button class="sw ${PEND.hl ? 'spin' : h ? 'on' : ''}" role="switch" aria-checked="${!!h}" aria-label="HXAR 헤드리스" data-sw2="${h ? 'headless_off' : 'headless_on'}"${dis ? ' disabled' : ''}></button></div>`);
}

/* ── 계정 탭 ── */
function renderAcct() {
  const A = S.accts || [], nOn = A.filter(a => a.on).length;
  const sum = A.length ? `${A.length}명 · ` + (S.adm === 'err' ? '접속 상태 모름' : S.adm === 'down' ? '서버 꺼짐' : `지금 접속 ${nOn}명`) : '아직 없음 (아무도 로그인 못 함)';
  setHTML($('#a-list'), `<div class="card-h"><h2>로그인 계정</h2><span class="hint">${esc(sum)}</span><span class="sp"></span><button class="b2 pri" data-act="add">계정 추가</button><button class="b2" data-act="logall">모두 로그아웃</button></div>` +
    (A.length ? A.map(a => `<div class="lrow"><span class="od ${a.on ? 'on' : ''}" title="${a.on ? '온라인' : '오프라인'}"></span><span class="av2" style="background:${avc(a.id)}">${esc(ini(a.id))}</span>
      <div class="tx2"><div class="t1">${esc(a.id)}<span class="bdg ${a.has2 ? 'blue' : ''}">${a.has2 ? '2차 비밀번호' : '1차만'}</span>${a.perm === 'ro' ? '<span class="bdg amber">보기 전용</span>' : ''}${a.off ? '<span class="bdg red">정지됨</span>' : ''}${a.n > 1 ? `<span class="bdg blue">${a.n}개 기기</span>` : ''}</div>
      ${a.on ? `<div class="t2">${a.sess.map(x => `${esc(dev(x.dev))} · ${esc(x.since)}부터 · ${x.now ? '지금 보는 중' : '잠시 쉬는 중'} · 만료까지 ${x.left}분`).join('<br>')}</div>` : ''}</div>
      <div class="acts">${a.on ? `<button class="b2 sm red" data-act="ak" data-id="${esc(a.id)}">내보내기</button>` : ''}<button class="b2 sm" data-act="ed" data-k="pw" data-id="${esc(a.id)}">비밀번호</button><button class="b2 sm" data-act="ed" data-k="p2" data-id="${esc(a.id)}">2차 비밀번호</button>
      <button class="b2 sm" data-act="perm" data-id="${esc(a.id)}" data-v="${a.perm === 'ro' ? 'full' : 'ro'}">${a.perm === 'ro' ? '전체 기능으로' : '보기 전용으로'}</button>
      <button class="b2 sm ${a.off ? '' : 'red'}" data-act="off" data-id="${esc(a.id)}" data-v="${a.off ? '' : '1'}">${a.off ? '정지 해제' : '정지'}</button><button class="b2 sm red" data-act="del" data-id="${esc(a.id)}">지우기</button></div></div>`).join('')
    : '<div class="quiet" style="padding:12px 2px">계정이 없습니다. 「계정 추가」로 만들어 주세요.</div>'));
}
const pwi = (id, ph) => `<input class="inp" id="${id}" type="password" placeholder="${ph}" autocomplete="new-password">`;
const bxb = (ok, extra = '') => `<div class="btnrow"><button class="b2 pri" id="bx-ok">${ok}</button>${extra}<button class="b2" id="bx-x">취소</button></div>`;
let BX = null;
function openBox(kind, id) {
  const a = (S.accts || []).find(x => x.id === id) || {}, bx = $('#a-form'); BX = { kind, id: id || '' };
  let h;
  if (kind === 'add') h = `<div class="form"><div class="ttl">새 계정</div><input class="inp full" id="f-id" placeholder="아이디 (1 – 40자)" autocomplete="off">
    ${pwi('f-pw', '비밀번호 (6자 이상)')}${pwi('f-pwb', '비밀번호 확인')}${pwi('f-p2', '2차 비밀번호 (선택, 4자 이상)')}${pwi('f-p2b', '2차 비밀번호 확인')}
    <div class="opt">2차 비밀번호를 넣으면 로그인할 때 비밀번호 다음에 한 번 더 묻습니다. 1차와 달라야 합니다.</div>
    <select class="sel2 full" id="f-perm" style="height:34px"><option value="full">전체 기능 (새로고침 가능)</option><option value="ro">보기 전용</option></select>${bxb('만들기')}</div>`;
  else if (kind === 'pw') h = `<div class="form"><div class="ttl">${esc(id)} · 새 비밀번호</div>${pwi('f-pw', '새 비밀번호 (6자 이상)')}${pwi('f-pwb', '비밀번호 확인')}${bxb('바꾸기')}</div>`;
  else h = `<div class="form"><div class="ttl">${esc(id)} · 2차 비밀번호 ${a.has2 ? '바꾸기' : '정하기'}</div>${pwi('f-p2', '2차 비밀번호 (4자 이상)')}${pwi('f-p2b', '2차 비밀번호 확인')}
    <div class="opt">1차 비밀번호와 달라야 합니다.</div>${bxb(a.has2 ? '바꾸기' : '정하기', a.has2 ? '<button class="b2 red" id="bx-rm">2차 비밀번호 없애기</button>' : '')}</div>`;
  bx.innerHTML = h; bx.hidden = false; (bx.querySelector('input') || {}).focus?.(); bx.scrollIntoView({ block: 'nearest', behavior: 'smooth' });
}
const closeBox = () => { const bx = $('#a-form'); bx.hidden = true; bx.innerHTML = ''; BX = null; };
const fv = id => ($('#' + id) || {}).value || '';
$('#a-form').addEventListener('click', async e => {
  if (!BX) return; const { kind: k, id } = BX;
  if (e.target.id === 'bx-x') return closeBox();
  if (e.target.id === 'bx-rm') { if (!await ask('2차 비밀번호 없애기', `${id}의 2차 비밀번호를 없앨까요? 다음 로그인부터 비밀번호만 묻습니다.`, '없애기')) return; const m = await act(api().set_pw2, id, '', ''); if (m && !badMsg(m)) closeBox(); return; }
  if (e.target.id !== 'bx-ok') return;
  const m = k === 'add' ? await act(api().add_account, fv('f-id'), fv('f-pw'), fv('f-pwb'), fv('f-p2'), fv('f-p2b'), fv('f-perm'))
    : k === 'pw' ? await act(api().set_pw, id, fv('f-pw'), fv('f-pwb')) : await act(api().set_pw2, id, fv('f-p2'), fv('f-p2b'));
  if (m && !badMsg(m)) closeBox();
});

/* ── 점검 탭 ── */
let ERRL = null;
async function loadErr() { const r = await api().err_tail(); ERRL = r; renderChkTab(true); }
function renderChkTab(force) {
  const I = chkInfo(), c = I.c, bk = I.bk, n = nowS();
  const row = (k, v, cls) => `<dt>${k}</dt><dd class="${cls || ''}">${v}</dd>`;
  const big = (name, icn, color, st, word, rows, btns) => `<div class="card-h"><span class="sq" style="--tc:${color};display:grid;place-items:center;width:26px;height:26px;border-radius:7px;color:#fff;background:${color}">${ic(icn, 15)}</span><h2>${name}</h2></div><div class="ckbig"><div class="stw" style="--sc:${SCOL[st] || SCOL.ok}">${esc(word)}</div></div><dl class="kv2">${rows}</dl>${btns ? `<div class="btnrow" style="margin-top:14px">${btns}</div>` : ''}`;
  setHTML($('#k-wd'), big('지킴이', 'shield', '#2F5BFF', I.W.st, I.W.w,
    row('마지막 확인', I.wd && I.wd.t ? `${esc(hm(I.wd.t))} (${ago(I.wd.t)})` : '아직 기록이 없습니다', I.W.st === 'err' ? 'err' : '') + row('다음 확인', I.W.st === 'ok' ? esc(I.W.next) + ' · 5분마다' : '–')
    + row('서버 상태', I.wd && I.wd.web_up === false ? '꺼져 있음' : I.wd ? '켜져 있음' : '–', I.wd && I.wd.web_up === false ? 'warn' : '') + row('지킴이 오류', I.wdErr ? esc(md(c.wd_err)) : '없음', I.wdErr ? 'err' : '')
    + (I.wd && I.wd.restarted ? row('최근', '서버를 다시 켬') : '')));
  setHTML($('#k-bk'), big('백업', 'drive', '#00A3B8', I.B.st, I.B.w,
    row('최근 백업', bk ? `${esc(md(bk.t))} (${ago(bk.t)})` : '아직 백업이 없습니다', I.B.st === 'ok' ? '' : I.B.st) + row('파일', bk ? bk.n + '개' : '–') + row('폴더', bk ? 'OneDrive\\HXAR 백업\\' + esc(bk.name) : '–') + row('기준', '2일 넘게 없으면 주의 · 7일이면 경고'),
    `<button class="b2 ${I.B.st !== 'ok' ? 'pri' : ''}" data-act="backup_now">${ic('drive', 14)}지금 백업</button>`));
  const t = I.t;
  setHTML($('#k-tg'), big('텔레그램', 'send', '#5B2BD9', I.T.st, I.T.w,
    row('알림', t.off ? '꺼짐 · 알림을 보내지 않습니다' : '켜짐', t.off ? 'warn' : '') + row('마지막 성공', I.lo ? `${esc(md(I.lo))} (${ago(I.lo)})` : '아직 기록이 없습니다')
    + row('마지막 오류', I.le && I.le.t ? `${esc(md(I.le.t))} · ${esc(I.le.msg || '이유 모름')}` : '없음', I.T.st === 'err' ? 'err' : '') + row('기준', t.src === 'file' ? '파일 (서버 꺼짐 · 옛 서버)' : '서버'),
    `<button class="b2" data-act="notify_test">${ic('send', 14)}시험 전송</button>`));
  const body = ERRL ? (ERRL.parts.length ? ERRL.parts.map(p => `<div class="k" style="font-size:11.5px;color:var(--l3);margin-top:8px">${esc(p.name)} · ${esc(hm(p.t))} · 끝 30줄</div><pre class="errlog">${esc(p.text)}</pre>`).join('') : '<div class="quiet" style="padding:6px 0">오류 기록이 없습니다</div>') : '<div class="quiet">불러오는 중…</div>';
  setHTML($('#k-err'), `<div class="card-h"><span class="sq" style="display:grid;place-items:center;width:26px;height:26px;border-radius:7px;color:#fff;background:#FF9230">${ic('warn', 15)}</span><h2>오류 기록</h2><span class="sp"></span><button class="b2 sm" data-act="errload">다시 읽기</button></div>
    <div class="ckbig"><div class="stw" style="--sc:${c.err ? (n - c.err < 86400 ? '#FF9230' : '#9AA3BD') : '#30D158'}">${c.err ? (n - c.err < 86400 ? '최근 24시간 안에 있음' : '있음') : '없음'}</div></div>${c.err ? `<div class="hint">마지막 ${esc(md(c.err))} (${ago(c.err)})</div>` : ''}${body}`);
}

/* ── 설정 탭 ── */
const AUTO_H = [0, 1, 3, 6, 12, 24];
let RNG = false;
function renderSet() {
  const o = ov(), ok = o.st === 'ok';
  if (!RNG) {
    if (!ok) setHTML($('#s-ops'), `<div class="card-h"><h2>운영 설정</h2></div><div class="quiet">${ovQuiet(o)}</div>`);
    else {
      const cur = +o.set.auto_lock_hours, sm = +o.set.session_min, list = AUTO_H.includes(cur) ? AUTO_H : [...AUTO_H, cur].sort((a, b) => a - b);
      const lo = Math.min(15, sm), hi = Math.max(120, sm);
      setHTML($('#s-ops'), `<div class="card-h"><h2>운영 설정</h2></div>
        <div class="srow"><div class="tx2"><div class="t1">자동 잠금</div><div class="t2">아무도 쓰지 않으면 사용자 접속을 닫습니다</div></div>
          <div class="segc" role="group" aria-label="자동 잠금">${list.map(v => `<button class="${v === cur ? 'on' : ''}" data-act="auto" data-v="${v}">${v ? hrs(v) : '끔'}</button>`).join('')}</div></div>
        <div class="srow"><div class="tx2"><div class="t1">로그인 유지</div><div class="t2">새로 로그인할 때부터 적용</div></div>
          <input class="rng" id="s-sess" type="range" min="${lo}" max="${hi}" step="5" value="${sm}" aria-label="로그인 유지 (분)"><span class="setv" id="s-sessv">${sm}분</span></div>`);
    }
  }
  const K = ok ? (o.notify.kinds || {}) : {}, L = ok ? (o.labels || {}) : {}, keys = [...new Set([...Object.keys(L), ...Object.keys(K)])];
  setHTML($('#s-kinds'), `<div class="card-h"><h2>알림 종류</h2><span class="hint">${ok && keys.length ? `${keys.filter(k => K[k]).length} / ${keys.length} 켜짐` : ''}</span></div>` + (ok ? keys.map(k => `<div class="srow" style="min-height:44px"><div class="tx2"><div class="t1" style="font-weight:400">${esc(L[k] || k)}</div></div>
    <button class="sw sm ${K[k] ? 'on' : ''}" role="switch" aria-checked="${!!K[k]}" aria-label="${esc(L[k] || k)}" data-nk="${esc(k)}"></button></div>`).join('') + '<div class="quiet" style="margin-top:8px">인증번호는 항상 보냅니다. 바꾸는 즉시 저장됩니다.</div>' : `<div class="quiet">${ovQuiet(o)}</div>`));
  setHTML($('#s-pc'), `<div class="card-h"><h2>이 PC</h2></div>
    <div class="srow"><div class="tx2"><div class="t1">Windows 시작 시 서버 자동 켜기</div><div class="t2">윈도우가 켜질 때 HXAR 서버도 함께 켜집니다</div></div><button class="sw ${S.auto ? 'on' : ''}" role="switch" aria-checked="${!!S.auto}" aria-label="Windows 시작 시 서버 자동 켜기" data-fn="autostart"></button></div>
    <div class="srow"><div class="tx2"><div class="t1">이 창을 다른 창 위에 고정</div><div class="t2">다른 프로그램을 써도 이 창이 가려지지 않습니다</div></div><button class="sw ${S.on_top ? 'on' : ''}" role="switch" aria-checked="${!!S.on_top}" aria-label="이 창을 다른 창 위에 고정" data-fn="set_on_top"></button></div>`);
  setHTML($('#s-side'), `<div class="card-h"><h2>분석 화면</h2></div>
    <div class="srow"><div class="tx2"><div class="t1">물측 데이터 사용</div><div class="t2">끄면 화면의 물측 버튼이 어두운 비활성이 되고 값은 무시합니다 · 냉매측 · 공기측 · 통합만 보입니다</div></div><button class="sw ${S.water ? 'on' : ''}" role="switch" aria-checked="${!!S.water}" aria-label="물측 데이터 사용" data-fn="water_side"></button></div>`);
}
function saveSet(patch, label) {
  const o = ov(); if (o.st !== 'ok') { say('서버를 다시 켜면 바꿀 수 있습니다', true); return; }
  const kinds = { ...(o.notify.kinds || {}), ...(patch.kinds || {}) };
  return act(api().save_settings, { auto_lock_hours: +o.set.auto_lock_hours, session_min: +o.set.session_min, ...patch, kinds }, label);
}
document.addEventListener('input', e => { if (e.target.id === 's-sess') { RNG = true; $('#s-sessv').textContent = e.target.value + '분'; } });
document.addEventListener('change', async e => {
  if (e.target.id === 's-sess') { const v = +e.target.value; await saveSet({ session_min: v }, `로그인 유지 ${v}분`); RNG = false; renderSet(); }
  else if (e.target.id === 'lg-acct') { LOG.acct = e.target.value; drawLog(); }
});

/* ── 화면 전환 · 사이드바 ── */
const TN = { ov: '개요', conn: '접속', data: '데이터', acct: '계정', chk: '점검', set: '설정' };
function renderTab() {
  if (!S) return;
  if (TAB === 'ov') renderOv(); else if (TAB === 'conn') renderConn(); else if (TAB === 'data') renderData();
  else if (TAB === 'acct') renderAcct(); else if (TAB === 'chk') renderChkTab(); else if (TAB === 'set') renderSet();
}
function markNav() {
  $('#sBig').textContent = (SUB === 'log' ? '접속 기록' : SUB === 'known' ? '알려진 기기' : SUB === 'now' ? '지금 접속' : TN[TAB]);
  $$('#sNav > a').forEach(a => a.classList.toggle('sel', a.dataset.go === TAB));
  $$('.sub2 a').forEach(a => a.classList.toggle('sel2', TAB === 'conn' && a.dataset.sub === SUB));
  $('#sConn').classList.toggle('open', TAB === 'conn');
}
function go(tab, sub) {
  TAB = tab; SUB = sub || '';
  $$('.view').forEach(v => v.classList.toggle('on', v.id === 'v-' + tab));
  $$('#tabs button').forEach(b => b.classList.toggle('on', b.dataset.tab === tab));
  markNav(); menu(false);
  if (tab === 'chk') loadErr();
  if (tab === 'conn') { LOG.sig = ''; KNsig = ''; }
  if (S) renderTab();
  if (tab === 'ov') requestAnimationFrame(() => { if (!S) return; CACHE.cNow = null; chartKey = ''; sceneKey = ''; rail(); renderOv(); });
  if (tab === 'conn' && SUB) setTimeout(() => { const t = $(SUB === 'log' ? '#c-log' : SUB === 'known' ? '#c-known' : '#c-now2'); t && t.scrollIntoView({ block: 'nearest', behavior: 'smooth' }); }, 80);
}
$('#tabs').addEventListener('click', e => { const b = e.target.closest('[data-tab]'); if (b) go(b.dataset.tab); });
/* ---------- sidebar: bowed Liquid Glass ---------- */
function sidePath(W,H,r,b){
  return `M${r} 0H${W-r}A${r} ${r} 0 0 1 ${W} ${r}Q${W-2*b} ${H/2} ${W} ${H-r}A${r} ${r} 0 0 1 ${W-r} ${H}H${r}A${r} ${r} 0 0 1 0 ${H-r}Q${2*b} ${H/2} 0 ${r}A${r} ${r} 0 0 1 ${r} 0Z`;
}
function buildSide(){
  const sd=$('#side'); if(!document.body.classList.contains('menu')) return;
  const W=sd.offsetWidth,H=sd.offsetHeight,r=30,b=BOW; const d=sidePath(W,H,r,b);
  sd.style.clipPath=`path('${d}')`;
  $('#rim').setAttribute('viewBox',`0 0 ${W} ${H}`);
  $('#rim').innerHTML=`<defs><linearGradient id="rg" gradientUnits="userSpaceOnUse" x1="0" y1="0" x2="${W}" y2="${H}">
    <stop offset="0" stop-color="#fff" stop-opacity="1"/><stop offset=".18" stop-color="#fff" stop-opacity=".55"/><stop offset=".55" stop-color="#fff" stop-opacity=".16"/><stop offset=".85" stop-color="#8FB0FF" stop-opacity=".35"/><stop offset="1" stop-color="#fff" stop-opacity=".55"/></linearGradient>
    <filter id="rb" x="-10%" y="-10%" width="120%" height="120%"><feGaussianBlur stdDeviation="6"/></filter></defs>
    <path d="${d}" fill="none" stroke="rgba(160,185,255,.10)" stroke-width="16" filter="url(#rb)"/>
    <path d="${d}" fill="none" stroke="url(#rg)" stroke-width="2.2"/>`;
  if(REFR){ // light edge refraction: displacement map (neutral grey inside, ramps at the rim), Chromium only
    const E=26, map=`<svg xmlns='http://www.w3.org/2000/svg' width='${W}' height='${H}'><defs>
      <linearGradient id='l'><stop offset='0' stop-color='rgb(255,128,128)'/><stop offset='1' stop-color='rgb(255,128,128)' stop-opacity='0'/></linearGradient>
      <linearGradient id='r'><stop offset='0' stop-color='rgb(0,128,128)' stop-opacity='0'/><stop offset='1' stop-color='rgb(0,128,128)'/></linearGradient>
      <linearGradient id='t' x1='0' y1='0' x2='0' y2='1'><stop offset='0' stop-color='rgb(128,255,128)'/><stop offset='1' stop-color='rgb(128,255,128)' stop-opacity='0'/></linearGradient>
      <linearGradient id='b' x1='0' y1='0' x2='0' y2='1'><stop offset='0' stop-color='rgb(128,0,128)' stop-opacity='0'/><stop offset='1' stop-color='rgb(128,0,128)'/></linearGradient></defs>
      <rect width='${W}' height='${H}' fill='rgb(128,128,128)'/>
      <rect width='${E}' height='${H}' fill='url(#l)'/><rect x='${W-E}' width='${E}' height='${H}' fill='url(#r)'/>
      <rect width='${W}' height='${E}' fill='url(#t)'/><rect y='${H-E}' width='${W}' height='${E}' fill='url(#b)'/></svg>`;
    $('#refrsvg').innerHTML=`<filter id="refr" filterUnits="userSpaceOnUse" x="0" y="0" width="${W}" height="${H}" color-interpolation-filters="sRGB"><feImage href="data:image/svg+xml;utf8,${encodeURIComponent(map)}" x="0" y="0" width="${W}" height="${H}" result="m"/><feDisplacementMap in="SourceGraphic" in2="m" scale="${REFR}" xChannelSelector="R" yChannelSelector="G"/></filter>`;
    sd.style.backdropFilter=sd.style.webkitBackdropFilter='blur(20px) saturate(190%) brightness(.92) url(#refr)';
  }
  const sh=$('#shd'); sh.style.left=sd.offsetLeft+'px'; sh.style.top=sd.offsetTop+'px'; sh.setAttribute('width',W); sh.setAttribute('height',H);
  sh.innerHTML=`<defs><filter id="sb" x="-30%" y="-20%" width="160%" height="140%"><feGaussianBlur stdDeviation="20"/></filter></defs><path d="${d}" fill="rgba(0,0,0,.55)" transform="translate(0,20)" filter="url(#sb)"/>`;
}

let BOW = 9; const REFR = 0;
function menu(on) { document.body.classList.toggle('menu', on === undefined ? !document.body.classList.contains('menu') : on); if (document.body.classList.contains('menu')) { renderSide(); buildSide(); } }
$('#menuBtn').addEventListener('click', () => menu());
$('#sclose').addEventListener('click', () => menu(false));
$('#mscrim').addEventListener('click', () => menu(false));
$('#side').addEventListener('click', e => {
  const a = e.target.closest('[data-go]'); if (a) { go(a.dataset.go, a.dataset.sub); return; }
  if (e.target.closest('#s-logout')) { menu(false); doLogout(); } else if (e.target.closest('#s-close')) { api().win_close(); }
});
function renderSide() {
  if (!S) return; const A = problems(), bad = A.length;
  $('#nowN').textContent = usersNow().length + '명'; $('#sPc').textContent = S.pc || '이 PC';
  const nt = $('#sNote'); nt.classList.toggle('bad', !!bad);
  setHTML(nt, `<span class="sq">${ic(bad ? 'alert' : 'check', 17)}</span><div><strong>확인 필요 ${bad}건</strong><span>${bad ? esc(A.map(a => a.t.replace(/ · .*/, '')).filter((v, i, a) => a.indexOf(v) === i).join(' · ')) : '모두 정상'}</span></div>`);
}

/* ── 한 곳으로 모은 클릭 ── */
async function doLogout() { if (await ask('모두 로그아웃', '로그인해 둔 모든 브라우저가 다시 로그인해야 합니다. 진행할까요?', '로그아웃')) act(api().logout_all); }
const ACT = {
  async sk(b) {
    const id = b.dataset.id, n = sessAll().filter(x => x.uid === id).length;
    if (!await ask(`${id} 내보내기`, `${id}의 접속을 지금 끊을까요?` + (n > 1 ? ` (${id}로 들어온 ${n}곳 모두)` : '') + (b.dataset.k === 'user' ? ' 다시 들어오려면 로그인해야 합니다.' : ''), '내보내기')) return;
    act(api().sess_kick, id);
  },
  async gc(b) { if (await ask('게스트 요청 취소', `${b.dataset.id}의 게스트 요청을 취소할까요?`, '취소하기')) act(api().guest_cancel, b.dataset.id); },
  ub(b) { act(api().unblock, b.dataset.id); },
  uball() { act(api().unblock, ''); },
  logall() { doLogout(); },
  backup_now() { act(api().backup_now); },
  notify_test() { act(api().notify_test); },
  errload() { loadErr(); },
  open_app() { act(api().open_app); },
  open_data() { act(api().open_data); },
  async kr(b) { if (!await ask('기록 지우기', `${b.dataset.id}의 기기 · 네트워크 기록을 지울까요?`, '지우기')) return; await act(api().known_reset, b.dataset.id); KNsig = ''; loadKnown(); },
  async knall() { if (!await ask('모두 지우기', '모든 계정의 기기 · 네트워크 기록을 지울까요? 다음 로그인부터 새 기기로 알려집니다.', '모두 지우기')) return; await act(api().known_reset, ''); KNsig = ''; loadKnown(); },
  add() { const bx = $('#a-form'); !bx.hidden && BX && BX.kind === 'add' ? closeBox() : openBox('add'); },
  ed(b) { openBox(b.dataset.k, b.dataset.id); },
  async ak(b) { const id = b.dataset.id; if (await ask(`${id} 내보내기`, `${id}의 접속을 지금 끊을까요? 다시 들어오려면 로그인해야 합니다.`, '내보내기')) act(api().kick, id); },
  async perm(b) { const id = b.dataset.id; if (b.dataset.v === 'ro' && !await ask('보기 전용으로 바꾸기', `${id}를 보기 전용으로 바꿀까요? 새로고침(자동 정리)을 못 합니다.`, '바꾸기')) return; act(api().set_perm, id, b.dataset.v); },
  async off(b) { const id = b.dataset.id, v = !!b.dataset.v; if (v && !await ask('계정 일시 정지', `${id} 계정을 일시 정지할까요? 접속이 끊기고 로그인할 수 없습니다 (계정은 그대로).`, '정지')) return; act(api().set_off, id, v); },
  async del(b) { const id = b.dataset.id; if (!await ask('계정 지우기', `${id} 계정을 지울까요? 이 계정으로 로그인해 있던 곳도 끊깁니다.` + ((S.accts || []).length === 1 ? ' 마지막 계정이라 지우면 아무도 로그인할 수 없습니다.' : ''), '지우기')) return; closeBox(); act(api().del_account, id); },
  auto(b) { const v = +b.dataset.v; saveSet({ auto_lock_hours: v }, '자동 잠금 ' + hrs(v)); },
};
document.addEventListener('click', e => {
  const g = e.target.closest('[data-go]:not(#side *)'); if (g) { go(g.dataset.go, g.dataset.sub); return; }
  const a = e.target.closest('[data-act]');
  if (a) { if (busy) return; const f = ACT[a.dataset.act]; if (f) f(a); return; }
  const sw = e.target.closest('button.sw[data-sw]');
  if (sw) { if (busy || PEND[sw.dataset.sw] || sw.disabled) return; const R = railState()[sw.dataset.sw], want = !R.on;
    doSwitch(sw.dataset.sw === 'srv' ? (want ? 'server_on' : 'server_off') : sw.dataset.sw === 'link' ? (want ? 'funnel_on' : 'funnel_off') : (want ? 'users_open' : 'users_lock')); return; }
  const s2 = e.target.closest('button.sw[data-sw2]'); if (s2) { if (!busy && !s2.disabled) doSwitch(s2.dataset.sw2); return; }
  const nk = e.target.closest('button.sw[data-nk]');
  if (nk) { if (busy) return; const want = nk.getAttribute('aria-checked') !== 'true', k = nk.dataset.nk; nk.setAttribute('aria-checked', String(want)); nk.classList.toggle('on', want); nk.classList.add('wait');
    const lab = ((ov().labels) || {})[k] || k; saveSet({ kinds: { [k]: want } }, `알림 · ${lab} ${want ? '켬' : '끔'}`); return; }
  const fn = e.target.closest('button.sw[data-fn]');
  if (fn) { if (busy) return; const want = fn.getAttribute('aria-checked') !== 'true'; fn.setAttribute('aria-checked', String(want)); fn.classList.toggle('on', want); act(api()[fn.dataset.fn], want); return; }
  const lf = e.target.closest('[data-lf]'); if (lf) { LOG.fail = !!lf.dataset.lf; drawLog(); }
});
$('#b-all').onclick = () => { if (!busy) guarded('all_on'); };
$('#b-errgo').onclick = () => go('chk');
$('#b-copy').onclick = () => { if (!busy) act(api().copy_link); };
$('#b-open').onclick = () => { if (!busy) act(api().open_link); };

/* ── QR ── */
let QR = { svg: '', link: '' };
async function toggleQR() {
  let p = $('#qrpop');
  if (!p) { p = document.createElement('div'); p.id = 'qrpop'; p.className = 'lg'; p.style.cssText = 'position:absolute;left:50%;bottom:72px;transform:translateX(-50%);padding:12px;border-radius:18px;z-index:6;display:none;text-align:center';
    $('.center').appendChild(p); }
  if (p.style.display === 'block') { p.style.display = 'none'; return; }
  if (!QR.svg || QR.link !== S.link) { const r = await api().qr(); if (!r || !r.ok) { say((r && r.msg) || 'QR을 만들지 못했습니다', true); return; } QR = { svg: r.svg, link: S.link }; }
  p.innerHTML = `<div style="background:#fff;border-radius:10px;padding:8px;width:176px;height:176px"><div style="width:160px;height:160px">${QR.svg}</div></div><div class="cap" style="margin-top:8px">모바일 카메라로 찍으면 링크가 열립니다</div>`;
  const sv = p.querySelector('svg'); if (sv) { sv.style.width = '160px'; sv.style.height = '160px'; sv.style.display = 'block'; }
  p.style.display = 'block';
}
$('#b-qr').onclick = e => { e.stopPropagation(); toggleQR(); };
document.addEventListener('click', e => { const p = $('#qrpop'); if (p && !e.target.closest('#qrpop') && !e.target.closest('#b-qr')) p.style.display = 'none'; });

/* ── 남은 시간 · 쉰 시간: 밀어 받은 시각으로 화면이 스스로 센다 (서버에 다시 묻지 않음) ── */
const FMT = { m: l => dur(l), req: l => `${Math.floor(l / 60)}:${p2(Math.floor(l % 60))} 남음`, ub: l => dur(l) + ' 뒤 풀림', rs: l => dur(l) + ' 뒤 초기화' };
function tick() {
  if (!S) return;
  subcap();
  $$('[data-exp]').forEach(el => {
    const ex = +el.dataset.exp, l = ex - nowS();
    if (el.tagName === 'I') { el.style.width = Math.max(0, Math.min(100, l / +el.dataset.max * 100)).toFixed(1) + '%'; el.style.background = l < 900 ? '#FF9230' : '#4C77FF'; return; }
    el.textContent = !ex ? '' : l <= 0 ? '곧 끝남' : (FMT[el.dataset.f] || (x => dur(x) + ' 남음'))(l);
  });
  if (TAB === 'ov') { rail(); bars(); } else if (TAB === 'chk') renderChkTab(); else if (TAB === 'data') { /* 값이 바뀔 때만 push */ }
  if (OTP) otpDraw();
  const bp = $('#bellpop'); if (bp.classList.contains('on')) bellDraw();
}
setInterval(tick, 1000);

/* ── 파이썬이 밀어 주는 상태 ── */
function paint(s) {
  S = s; lastPush = Date.now();
  renderTop(); renderTab();
  if (document.body.classList.contains('menu')) renderSide();
  tick();
  if (!$('#v-ov').classList.contains('on')) { /* 개요가 아닐 때도 사이드바 숫자 */ renderSide(); }
}
window.paint = paint;
setInterval(() => { if (Date.now() - lastPush > 20000) { subcap(); pull(); } }, 5000);
window.addEventListener('pywebviewready', pull);

/* ── 창 틀: 신호등 · 위쪽 막대로 끌기 · 가장자리로 크기 조절 ── */
if (window.FRAMELESS) document.body.classList.add('frame'); else document.body.classList.add('native');
$('#tl-x').onclick = () => api() && api().win_close();
$('#tl-m').onclick = () => api() && api().win_min();
$('#tl-z').onclick = () => api() && api().win_max();
const noDrag = t => t.closest('button,nav,.grp,.stat,select,input,a');
$('#top').addEventListener('mousedown', e => { if (e.button !== 0 || noDrag(e.target) || !api()) return; api().win_drag(); });
$('#top').addEventListener('dblclick', e => { if (noDrag(e.target) || !api()) return; api().win_max(); });
$$('.rz').forEach(r => r.addEventListener('mousedown', e => { if (e.button !== 0 || !api()) return; e.preventDefault(); api().win_size(r.dataset.e); }));
window.addEventListener('blur', () => document.body.classList.add('blur'));
window.addEventListener('focus', () => document.body.classList.remove('blur'));

markNav();
function relayout() { if (!S) return; chartKey = ''; chart(); rail(); buildSide(); sceneKey = ''; sceneMaybe(); }
let rt; const rq = () => { clearTimeout(rt); rt = setTimeout(relayout, 60); }; addEventListener('resize', rq);
if (window.ResizeObserver) new ResizeObserver(rq).observe($('#win'));
(document.fonts ? document.fonts.ready : Promise.resolve()).then(() => { if (S) relayout(); });

</script></body></html>"""


def remember(win):
    """닫을 때 크기 · 위치를 기억해 다음에 같은 자리 · 같은 크기로 연다."""
    try:
        x, y, w, h = int(win.x), int(win.y), int(win.width), int(win.height)
        if MAXED[0] and _NORMAL[0]:   # 최대화한 채로 닫으면 최대화 전 크기를 저장 (물리 → 논리 픽셀)
            u, hw = _find()
            sc = _dpi_scale(u, hw) if hw else 1.0
            nx, ny, nw, nh = _NORMAL[0]
            x, y, w, h = int(nx / sc), int(ny / sc), int(nw / sc), int(nh / sc)
        if geom_ok(x, y, w, h):   # 최소화된 채로 닫으면 저장 안 함 (11-13: -32000 저장돼 창이 안 보였음)
            UI.update(x=x, y=y, w=w, h=h, v=UI_VER)
            save_ui()
    except Exception:
        pass


def set_window_icon():
    """작업 표시줄 · 제목 표시줄 아이콘을 server.ico로 (pywebview icon 인자가 WinForms에서 안 먹는 경우 대비)."""
    import threading
    def go():
        u = _win_api()
        u.LoadImageW.restype = ctypes.c_void_p
        u.LoadImageW.argtypes = [ctypes.c_void_p, ctypes.c_wchar_p, ctypes.c_uint, ctypes.c_int, ctypes.c_int, ctypes.c_uint]
        u.SendMessageW.argtypes = [ctypes.c_void_p, ctypes.c_uint, ctypes.c_void_p, ctypes.c_void_p]
        for _ in range(30):
            h = _find()[1]   # 내 프로세스의 창만 (같은 제목의 다른 창에 아이콘을 씌우지 않음)
            if h:
                break
            time.sleep(0.1)
        else:
            return
        u.SendMessageW(h, 0x80, 1, u.LoadImageW(None, str(ICON), 1, 256, 256, 0x10))
        u.SendMessageW(h, 0x80, 0, u.LoadImageW(None, str(ICON), 1, 32, 32, 0x10))
    threading.Thread(target=go, daemon=True).start()


def nudge_window():
    """최소화했다가 되돌리면 WebView2가 자기 화면 위치를 잘못 기억해 마우스 클릭이 20픽셀쯤 어긋난다 (시험에서 확인).
    창 너비를 1픽셀 늘렸다 되돌리면 바로잡힌다."""
    def go():
        time.sleep(0.3)
        u, h = _find()
        if not h or u.IsIconic(h):
            return
        x, y, w, hh = _rect(u, h)
        _put(u, h, x, y, w + 1, hh)
        time.sleep(0.06)
        _put(u, h, x, y, w, hh)
    threading.Thread(target=go, daemon=True).start()


def fit_window():
    """테두리 없는 창은 만들어진 뒤 테두리가 사라지면서 바깥 크기가 테두리 두께만큼 줄어든다 (1440 × 900 → 1424 × 861).
    열린 직후 저장한 (또는 기본) 크기 · 자리로 다시 맞춘다. 다음에 열 때마다 조금씩 작아지는 것도 막는다."""
    def go():
        for _ in range(60):
            u, h = _find()
            if h:
                break
            time.sleep(0.1)
        else:
            return
        sc = _dpi_scale(u, h)
        _put(u, h, UI['x'] * sc, UI['y'] * sc, UI['w'] * sc, UI['h'] * sc)
    threading.Thread(target=go, daemon=True).start()


def page():
    """창 틀 여부(__FRAME__)만 채워 넣는다. 로고는 페이지 안의 SVG라 server.png를 읽지 않는다 (창 아이콘은 set_window_icon이 server.ico로)."""
    return PAGE.replace('__FRAME__', '0' if NATIVE_FRAME else '1')


def main():
    global WIN
    if sys.argv[1:2] == ['--selftest']:
        print(json.dumps(status(), ensure_ascii=False, indent=1))
        return
    try:
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID('Hocheon.HXAR.Server')
    except Exception:
        pass
    try:
        ctypes.windll.user32.SetProcessDPIAware()   # 작업 영역 · 창 좌표를 실제 픽셀로 (pywebview도 같은 호출)
    except Exception:
        pass
    import webview
    WIN = webview.create_window('HXAR 서버', html=page(), js_api=Api(), x=UI['x'], y=UI['y'], width=UI['w'], height=UI['h'],
                                min_size=(MIN_W, MIN_H), on_top=bool(UI.get('on_top')), background_color='#070A14',
                                frameless=not NATIVE_FRAME, easy_drag=False, resizable=True)
    WIN.events.closing += lambda: remember(WIN)
    WIN.events.shown += set_window_icon
    if not NATIVE_FRAME:
        WIN.events.shown += fit_window
        WIN.events.restored += nudge_window
    threading.Thread(target=pusher, daemon=True).start()
    webview.start(icon=str(ICON))


if __name__ == '__main__':
    main()
