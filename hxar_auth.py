"""HXAR 웹 로그인 계정 · 세션.

계정 (11-10 사용자 요청: "이차 비번을 사용해야 되는 계정을 하나 파자")
- 계정은 여러 개. 계정마다 아이디 · 비밀번호, 선택으로 2차 비밀번호, 권한('full' 새로고침 가능 · 'ro' 보기 전용).
- 'HXAR 서버' 창에서 추가 · 바꾸기 · 지우기. 비밀번호는 저장하지 않고 PBKDF2-SHA256 해시 + 솔트만 _진단\\web_auth.json에 둔다.
- 2차 비밀번호가 있는 계정은 로그인이 두 단계: 아이디 · 비밀번호가 맞으면 2차 비밀번호 화면(3분 안, 5번까지).
- 예전 형식(아이디 하나: id · salt · hash)은 읽을 때 계정 목록으로 옮긴다(첫 저장 때 새 형식으로 씀).
- 계정의 비밀번호 · 2차 비밀번호를 바꾸거나 계정을 지우면 그 계정의 세대(gen)가 바뀌어 그 계정 로그인만 끊긴다.
  '모두 로그아웃'은 서명 비밀값을 바꿔 모두 끊는다.

세션 · 자동 로그아웃 (사용자 요청 11-10 최종: "새로고침 · 뒤로 가기 · 탭 복원은 그대로, 45분 만료, 창 닫으면 강제 로그아웃")
- 세션은 HXAR 웹 서버 메모리(_LIVE)에만 있다. 서버를 다시 켜면 모두 로그아웃.
- 로그인 뒤 45분이면 무조건 만료(쿠키 서명에 만료 시각). 서버 창 설정(session_min, 10 – 240분)이 SESSION_SEC를 바꾸면 그 뒤 로그인부터.
- 페이지마다 번호(pid)를 만들어 10초마다 살아 있음을 보낸다(워커). 창 · 탭을 닫으면(pagehide) 그 번호로 닫힘을 보내고,
  살아 있는 다른 페이지가 없으면 5초 뒤 로그아웃. 새로고침은 새 번호의 페이지가 곧 들어와 유지된다.
  닫힘 신호가 못 와도(강제 종료 · 폰 잠김) 30초 동안 신호가 없으면 로그아웃.
- 서버 창은 관리 API(127.0.0.1, 관리 키)로 접속 현황을 보고, 사람별로 내보내거나 모두 로그아웃시킨다.
"""
import datetime as dt
import hashlib
import hmac
import json
import os
import secrets
import threading
import time
from pathlib import Path

AUTHFILE = Path(os.environ.get('HXAR_AUTHFILE') or Path(__file__).resolve().parent / '_진단' / 'web_auth.json')  # 시험용으로 바꿀 수 있음
ITER = 200_000
SESSION_SEC = 45 * 60     # 로그인 뒤 45분이면 만료 (사용자 요청 11-10)
ALIVE_SEC = 30            # 살아 있음 신호가 끊긴 뒤 이만큼 지나면 로그아웃
GRACE_SEC = 5             # 탭을 닫은 뒤 이만큼 지나면 로그아웃
STEP2_SEC = 180           # 2차 비밀번호 화면 유효 시간
STEP2_TRIES = 5           # 2차 비밀번호 틀릴 수 있는 횟수 (넘으면 처음부터)
PERMS = ('full', 'ro')
_LIVE = {}                # 세션 id → 살아 있는 마감 시각
_SUSER = {}               # 세션 id → {uid, gen, t0 로그인 시각, exp 만료, seen 마지막 신호, where, dev}
_TABS = {}                # 세션 id → {페이지 번호: 마지막 신호}  (창 닫힘 판단)
_GONE = {}                # 세션 id → 닫힌 페이지 번호들
_PENDING = {}             # 2차 비밀번호 대기 표 → [아이디, 마감, 남은 횟수]
_LIVE_LOCK = threading.Lock()
_FILE_LOCK = threading.Lock()


def _now_s():
    return dt.datetime.now().strftime('%Y-%m-%d %H:%M:%S')


def load():
    """{'secret': …, 'accounts': [{id, salt, hash, iter, pw2: {salt, hash, iter} | None, perm, gen, 바꾼시각}]}"""
    try:
        a = json.loads(AUTHFILE.read_text(encoding='utf-8'))
    except Exception:
        a = {}
    if 'accounts' not in a:  # 예전 형식 → 목록
        acc = []
        if a.get('id') and a.get('hash'):
            acc.append(dict(id=a['id'], salt=a['salt'], hash=a['hash'], iter=a.get('iter', ITER), pw2=None, perm='full',
                            gen=1, 바꾼시각=a.get('바꾼시각', '')))
        a = dict(secret=a.get('secret') or secrets.token_hex(32), accounts=acc)
    return a


def _save(d):
    AUTHFILE.parent.mkdir(exist_ok=True)
    tmp = AUTHFILE.with_suffix('.tmp')
    tmp.write_text(json.dumps(d, ensure_ascii=False, indent=1), encoding='utf-8')
    tmp.replace(AUTHFILE)


def _hash(pw, salt, it=ITER):
    return hashlib.pbkdf2_hmac('sha256', pw.encode('utf-8'), salt, it).hex()


def _new_hash(pw):
    salt = secrets.token_bytes(16)
    return dict(salt=salt.hex(), hash=_hash(pw, salt), iter=ITER)


def _ok(rec, pw):
    return hmac.compare_digest(_hash(pw or '', bytes.fromhex(rec['salt']), rec.get('iter', ITER)), rec['hash'])


def _find(a, uid):
    uid = (uid or '').strip()
    return next((x for x in a['accounts'] if hmac.compare_digest(x['id'].encode('utf-8'), uid.encode('utf-8'))), None)


def is_set():
    return bool(load()['accounts'])


def accounts():
    """화면용 목록 (해시는 빼고)."""
    return [dict(id=x['id'], has2=bool(x.get('pw2')), perm=x.get('perm', 'full'), off=bool(x.get('off')), 바꾼시각=x.get('바꾼시각', ''))
            for x in load()['accounts']]


def account_id():
    """예전 호출용: 계정 아이디들 (쉼표)."""
    return ', '.join(x['id'] for x in load()['accounts'])


def _check_new(uid, pw, pw2):
    uid = (uid or '').strip()
    if not uid or len(uid) > 40:
        raise ValueError('아이디를 1 – 40자로 넣어 주세요')
    if len(pw or '') < 6:
        raise ValueError('비밀번호는 6자 이상으로 넣어 주세요')
    if pw2 and len(pw2) < 4:
        raise ValueError('2차 비밀번호는 4자 이상으로 넣어 주세요')
    if pw2 and pw2 == pw:
        raise ValueError('2차 비밀번호는 1차 비밀번호와 달라야 합니다')
    return uid


def add_account(uid, pw, pw2='', perm='full'):
    """새 계정. 같은 아이디가 있으면 오류."""
    uid = _check_new(uid, pw, pw2)
    if perm not in PERMS:
        raise ValueError('권한은 full 또는 ro')
    with _FILE_LOCK:
        a = load()
        if _find(a, uid):
            raise ValueError(f'이미 있는 아이디입니다: {uid}')
        a['accounts'].append(dict(id=uid, **_new_hash(pw), pw2=_new_hash(pw2) if pw2 else None, perm=perm, gen=1, 바꾼시각=_now_s()))
        _save(a)


def set_account(uid, pw):
    """예전 호출 호환: 아이디가 있으면 비밀번호를 바꾸고, 없으면 새로 만든다."""
    with _FILE_LOCK:
        a = load()
        have = _find(a, uid)
    if have:
        set_password(uid, pw)
    else:
        add_account(uid, pw)


def _edit(uid, fn):
    with _FILE_LOCK:
        a = load()
        x = _find(a, uid)
        if not x:
            raise ValueError(f'없는 아이디입니다: {uid}')
        fn(a, x)
        _save(a)


def set_password(uid, pw):
    if len(pw or '') < 6:
        raise ValueError('비밀번호는 6자 이상으로 넣어 주세요')

    def f(a, x):
        if x.get('pw2') and _ok(x['pw2'], pw):
            raise ValueError('1차 비밀번호는 2차 비밀번호와 달라야 합니다')
        x.update(**_new_hash(pw), gen=x.get('gen', 1) + 1, 바꾼시각=_now_s())
    _edit(uid, f)


def set_pw2(uid, pw2):
    """2차 비밀번호 정하기. 빈 값이면 2차 비밀번호를 없앤다."""
    if pw2 and len(pw2) < 4:
        raise ValueError('2차 비밀번호는 4자 이상으로 넣어 주세요')

    def f(a, x):
        if pw2 and _ok(x, pw2):
            raise ValueError('2차 비밀번호는 1차 비밀번호와 달라야 합니다')
        x.update(pw2=_new_hash(pw2) if pw2 else None, gen=x.get('gen', 1) + 1, 바꾼시각=_now_s())
    _edit(uid, f)


def set_perm(uid, perm):
    if perm not in PERMS:
        raise ValueError('권한은 full 또는 ro')
    _edit(uid, lambda a, x: x.update(perm=perm))


def delete_account(uid):
    with _FILE_LOCK:
        a = load()
        x = _find(a, uid)
        if not x:
            raise ValueError(f'없는 아이디입니다: {uid}')
        a['accounts'].remove(x)
        _save(a)


def logout_all():
    with _FILE_LOCK:
        a = load()
        a['secret'] = secrets.token_hex(32)
        _save(a)
    with _LIVE_LOCK:
        _LIVE.clear()
        _SUSER.clear()
        _TABS.clear()
        _GONE.clear()
        _PENDING.clear()


def check(uid, pw):
    """1단계(아이디 · 비밀번호). 맞으면 계정(dict), 아니면 None. 아이디가 없어도 같은 시간이 걸리게.
    일시 정지된 계정은 비밀번호가 맞아도 None (계정은 그대로 둠)."""
    a = load()
    x = _find(a, uid)
    if not x:
        _hash(pw or '', b'0' * 16)
        return None
    return x if _ok(x, pw) and not x.get('off') else None


def is_off(uid):
    x = _find(load(), uid)
    return bool(x and x.get('off'))


def set_off(uid, off):
    """계정 일시 정지 · 해제. 정지하면 그 계정으로 로그인해 있던 곳도 바로 끊긴다."""
    _edit(uid, lambda a, x: x.update(off=bool(off)))
    return kick(uid) if off else 0


# ── 게스트: 관리자가 텔레그램으로 받은 번호를 알려 주면 들어오는 보기 전용 임시 로그인 ──
def new_guest_session(name, where='', dev=''):
    a = load()
    now = time.time()
    sid, exp = secrets.token_urlsafe(18), int(now) + SESSION_SEC
    with _LIVE_LOCK:
        _LIVE[sid] = now + ALIVE_SEC
        _SUSER[sid] = dict(uid='게스트 · ' + name, guest=True, name=name, gen=0, t0=now, exp=exp, seen=now, where=where, dev=dev)
    return f'{sid}.{exp}.{_sig(a, sid, exp)}'


def new_admin_session(where='', dev=''):
    """관리자 앱(/m)에서 'HXAR 보기'를 눌렀을 때의 본 화면 로그인 (전체 기능). 관리자 앱 확인을 거친 뒤에만 만든다."""
    a = load()
    now = time.time()
    sid, exp = secrets.token_urlsafe(18), int(now) + SESSION_SEC
    with _LIVE_LOCK:
        _LIVE[sid] = now + ALIVE_SEC
        _SUSER[sid] = dict(uid='관리자', admin=True, name='관리자', gen=0, t0=now, exp=exp, seen=now, where=where, dev=dev)
    return f'{sid}.{exp}.{_sig(a, sid, exp)}'


# ── 처음 보는 기기 · 위치 기억 (계정별) ──
def _net(ip):
    import ipaddress
    try:
        a = ipaddress.ip_address(ip)
        return str(ipaddress.ip_network(f"{ip}/{16 if a.version == 4 else 48}", strict=False))
    except ValueError:
        return ip


KNOWN = AUTHFILE.parent / 'known_logins.json'
_KNOWN_LOCK = threading.Lock()


def known_logins():
    """기억한 기기 · 위치 {아이디: {dev: [...], net: [...]}} (서버 창 보기용)."""
    try:
        k = json.loads(KNOWN.read_text(encoding='utf-8'))
    except Exception:
        return {}
    return {u: dict(dev=list(r.get('dev', [])), net=list(r.get('net', []))) for u, r in k.items() if isinstance(r, dict)}


def known_reset(uid=None):
    """기억 지우기: uid가 있으면 그 계정만, 없으면 모두. 지운 계정 수를 돌려준다 (다음 로그인은 '처음 로그인'처럼 기억만 함)."""
    with _KNOWN_LOCK:
        k = known_logins()
        n = len(k) if not uid else int(uid in k)
        k = {} if not uid else {u: r for u, r in k.items() if u != uid}
        KNOWN.parent.mkdir(exist_ok=True)
        KNOWN.write_text(json.dumps(k, ensure_ascii=False, indent=1), encoding='utf-8')
    return n


def seen_login(uid, dev_fp, ip):
    """처음 보는 기기 · 위치인지 (new_dev, new_net). 처음 로그인하는 계정은 경고하지 않고 기억만 한다."""
    f = KNOWN
    with _KNOWN_LOCK:
        try:
            k = json.loads(f.read_text(encoding='utf-8'))
        except Exception:
            k = {}
        r = k.setdefault(uid, dict(dev=[], net=[]))
        first = not r['dev'] and not r['net']
        net = _net(ip)
        nd, nn = dev_fp not in r['dev'], net not in r['net']
        if nd:
            r['dev'] = (r['dev'] + [dev_fp])[-30:]
        if nn:
            r['net'] = (r['net'] + [net])[-30:]
        if nd or nn:
            f.parent.mkdir(exist_ok=True)
            f.write_text(json.dumps(k, ensure_ascii=False, indent=1), encoding='utf-8')
    return (False, False) if first else (nd, nn)


def needs_pw2(acct):
    return bool(acct and acct.get('pw2'))


def start_step2(uid):
    """2차 비밀번호 화면용 표 (서버 메모리, STEP2_SEC 동안)."""
    tok = secrets.token_urlsafe(24)
    now = time.time()
    with _LIVE_LOCK:
        for k in [k for k, v in _PENDING.items() if v[1] < now]:
            _PENDING.pop(k, None)
        _PENDING[tok] = [uid, now + STEP2_SEC, STEP2_TRIES]
    return tok


def check_step2(tok, pw2):
    """2단계. 돌려주는 값: (아이디 | None, 남은 횟수, 이유). 이유: 'ok' · 'bad' · 'expired'."""
    with _LIVE_LOCK:
        p = _PENDING.get(tok or '')
        if not p or p[1] < time.time():
            _PENDING.pop(tok or '', None)
            return None, 0, 'expired'
    a = load()
    x = _find(a, p[0])
    if x and x.get('pw2') and _ok(x['pw2'], pw2):
        with _LIVE_LOCK:
            _PENDING.pop(tok, None)
        return x['id'], 0, 'ok'
    with _LIVE_LOCK:
        p[2] -= 1
        left = p[2]
        if left <= 0:
            _PENDING.pop(tok, None)
            return None, 0, 'expired'
    return p[0], left, 'bad'   # 아이디는 화면 안내용 (세션은 'ok'일 때만)


def _sig(a, sid, exp):
    return hmac.new(bytes.fromhex(a['secret']), f"{sid}|{exp}".encode('utf-8'), 'sha256').hexdigest()


def new_session(uid, where='', dev=''):
    a = load()
    x = _find(a, uid)
    now = time.time()
    sid, exp = secrets.token_urlsafe(18), int(now) + SESSION_SEC
    with _LIVE_LOCK:
        _LIVE[sid] = now + ALIVE_SEC
        _SUSER[sid] = dict(uid=x['id'] if x else uid, gen=(x or {}).get('gen', 1), t0=now, exp=exp, seen=now,
                           where=where, dev=dev)
    return f'{sid}.{exp}.{_sig(a, sid, exp)}'


def _sid(v, a=None):
    """서명 · 만료(로그인 뒤 45분)가 맞으면 세션 id, 아니면 None."""
    a = a or load()
    try:
        sid, exp, sig = (v or '').split('.')
    except ValueError:
        return None
    if not a.get('secret') or not exp.isdigit() or int(exp) < time.time():
        return None
    return sid if hmac.compare_digest(sig, _sig(a, sid, int(exp))) else None


def _drop(sid):
    _LIVE.pop(sid, None)
    _SUSER.pop(sid, None)
    _TABS.pop(sid, None)
    _GONE.pop(sid, None)


def session_user(v):
    """로그인한 계정 {id, perm} (없으면 None). 계정이 지워졌거나 비밀번호가 바뀌었으면 None."""
    a = load()
    sid = _sid(v, a)
    if not sid:
        return None
    with _LIVE_LOCK:
        u = _SUSER.get(sid)
    if not u:
        return None
    if u.get('guest'):  # 게스트는 늘 보기 전용
        return dict(id=u['name'], perm='ro', guest=True)
    if u.get('admin'):  # 관리자 앱에서 연 본 화면: 전체 기능
        return dict(id='관리자', perm='full', admin=True)
    x = _find(a, u['uid'])
    if not x or x.get('gen', 1) != u['gen'] or x.get('off'):
        return None
    return dict(id=x['id'], perm=x.get('perm', 'full'))


def session_ok(v, pid=None, touch=True):
    """살아 있는 세션인지. touch=True면 마감을 늘린다(pid = 그 페이지 번호).
    닫힘 신호를 보낸 페이지(pid)의 늦은 신호는 마감을 늘리지 않는다."""
    a = load()
    sid = _sid(v, a)
    if not sid:
        return False
    now = time.time()
    with _LIVE_LOCK:
        until, u = _LIVE.get(sid), _SUSER.get(sid)
        x = _find(a, u['uid']) if u and not (u.get('guest') or u.get('admin')) else None
        acct_ok = bool(u) and (u.get('guest') or u.get('admin') or (x and x.get('gen', 1) == u['gen'] and not x.get('off')))
        if until is None or until < now or not acct_ok:
            _drop(sid)
            return False
        if pid and pid in _GONE.get(sid, ()):
            return True  # 닫힌 페이지의 늦은 신호: 통과만, 늘리지 않음
        if touch:
            _LIVE[sid] = max(until, now + ALIVE_SEC)
            u['seen'] = now
            if pid:
                _TABS.setdefault(sid, {})[pid] = now
        return True


def session_bye(v, pid=None):
    """페이지가 닫힘(pagehide). 그 세션에 살아 있는 다른 페이지가 없으면 GRACE_SEC 뒤 로그아웃.
    새로고침은 새 페이지가 곧 들어와 다시 늘리므로 유지되고, 창을 닫으면 5초 뒤 끝난다."""
    sid = _sid(v)
    if not sid:
        return
    now = time.time()
    with _LIVE_LOCK:
        if sid not in _LIVE:
            return
        tabs = _TABS.setdefault(sid, {})
        if pid:
            _GONE.setdefault(sid, set()).add(pid)
            tabs.pop(pid, None)
        if not any(now - t < ALIVE_SEC for t in tabs.values()):
            _LIVE[sid] = min(_LIVE[sid], now + GRACE_SEC)


def session_end(v):
    sid = _sid(v)
    if sid:
        with _LIVE_LOCK:
            _drop(sid)


def kick(uid):
    """그 계정의 모든 로그인을 바로 끝낸다. 돌려주는 값: 끝낸 수."""
    with _LIVE_LOCK:
        sids = [s for s, u in _SUSER.items() if u['uid'] == uid]
        for s in sids:
            _drop(s)
    return len(sids)


def kick_all():
    with _LIVE_LOCK:
        n = len(_LIVE)
        for s in list(_LIVE):
            _drop(s)
    return n


def devices(v):
    """이 로그인과 같은 계정으로 지금 로그인해 있는 곳(세션) 수. 모르면 0."""
    sid = _sid(v)
    now = time.time()
    with _LIVE_LOCK:
        u = _SUSER.get(sid)
        if not u:
            return 0
        return sum(1 for s, x in _SUSER.items() if x['uid'] == u['uid'] and _LIVE.get(s, 0) >= now and x['exp'] >= now)


def live_sessions(kind=False):
    """지금 로그인해 있는 곳 목록 (서버 창 '사용자'용). kind=True면 각 줄에 kind('user' · 'guest' · 'admin')를 붙인다."""
    now = time.time()
    out = []
    with _LIVE_LOCK:
        for s in [s for s, t in _LIVE.items() if t < now]:
            _drop(s)
        for s, u in _SUSER.items():
            if u['exp'] < now:
                continue
            out.append(dict(uid=u['uid'], guest=bool(u.get('guest')), t0=u['t0'], seen=u['seen'], left=int(u['exp'] - now), where=u['where'],
                            dev=u['dev'], tabs=sum(1 for t in _TABS.get(s, {}).values() if now - t < ALIVE_SEC)))
            if kind:
                out[-1]['kind'] = 'guest' if u.get('guest') else 'admin' if u.get('admin') else 'user'
    return out
