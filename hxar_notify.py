"""HXAR → 텔레그램 알림 (보내기만).

- 봇: Claude용 텔레그램 봇을 같이 쓴다. 토큰은 ~/.claude/channels/telegram/.env, 받는 사람은 access.json의 allowFrom[0].
  토큰을 HXAR 폴더에 복사하지 않고, 보낼 때마다 거기서 읽는다.
- 명령은 받지 않는다(getUpdates 안 함): 그 봇의 메시지 받기는 Claude가 하고 있어 겹치면 안 되고,
  텔레그램으로 서버를 조작하게 하면 털렸을 때 위험하다.
- 보내기는 뒤에서(스레드) 하고, 같은 문장은 60초 안에 한 번만, 전체 분당 20개까지.
- 끄기: _진단\\notify_off 파일을 만들면 보내지 않는다.
- 알림 종류(KINDS): _진단\\settings.json의 kinds에서 종류별로 끌 수 있다 (서버 창 설정). 인증번호(send_auth)는 종류가 아니라 늘 보낸다.
- 실제로 보낼 때마다 결과(마지막 성공 시각 · 마지막 오류 시각과 짧은 이유)를 _진단\\notify_state.json에 남긴다 (서버 창 · 지킴이가 같이 봄).
  토큰 · 주소는 남기지 않는다.
- 시험 서버(HXAR_WEBDIR)는 그 폴더의 파일을 쓴다.
"""
import json
import os
import threading
import time
import urllib.parse
import urllib.request
from pathlib import Path

TG_DIR = Path.home() / '.claude' / 'channels' / 'telegram'
DIAG = Path(os.environ.get('HXAR_WEBDIR') or Path(__file__).resolve().parent / '_진단')
OFF = DIAG / 'notify_off'
TOPICS = DIAG / 'notify_topics.json'   # 그룹 'Optimus HXAR'의 방 번호
SETTINGS = DIAG / 'settings.json'      # 서버 창에서 정한 설정 (kinds: 알림 종류별 켜기 · 끄기)
STATE = DIAG / 'notify_state.json'     # 마지막 성공 · 마지막 오류
AUTH_MARK, DATA_MARK = ('✅', '🔐', '⚠️', '🚫'), ('📥', '🟡', '📊', '🔴')
KINDS = {   # 알림 종류 (키는 바꾸지 않음) → 서버 창에 보이는 이름
    'login': '로그인',
    'fail': '로그인 실패 · 잠김',
    'newdev': '새 기기 · 새 위치',
    'request': '접속 요청',
    'guest': '게스트 로그인',
    'lock': '잠금 (자동 · 수동)',
    'data': '데이터 · EB',
    'watchdog': '지킴이 · 서버 켜짐',
}


def _topic(name):
    """방 이름(server · data · auth) → (그룹, 방 번호). 방 설정이 없으면 (None, None) = 개인 채팅."""
    try:
        t = json.loads(TOPICS.read_text(encoding='utf-8'))
        return str(t['chat_id']), t['topics'][name]
    except Exception:
        return None, None


def _room(text):
    """알림 종류 → (그룹, 방 번호). 방 설정이 없으면 (개인 채팅, None).
    서버 인증번호 관리: 로그인 · 관리자 로그인 · 실패 · 잠김 / 데이터 분석 관리: 새 데이터 · 확인 필요 / 서버 관리: 나머지"""
    return _topic('data' if text.startswith(DATA_MARK) else 'server')   # 인증번호 방(auth)은 인증번호만 (로그인 알림은 서버 관리 방)


_L = threading.Lock()
_SL = threading.Lock()
_SENT = {}      # 문장 → 마지막 보낸 시각
_TIMES = []     # 최근 보낸 시각들


def kinds():
    """알림 종류별 켜짐 {kind: bool}. 설정 파일이 없거나 빠진 종류는 켜짐."""
    try:
        k = json.loads(SETTINGS.read_text(encoding='utf-8')).get('kinds') or {}
    except Exception:
        k = {}
    return {x: k.get(x) is not False for x in KINDS}


def kind_on(kind):
    return not kind or kinds().get(kind, True)


def _conf():
    token = ''
    for line in (TG_DIR / '.env').read_text(encoding='utf-8').splitlines():
        if line.strip().startswith('TELEGRAM_BOT_TOKEN='):
            token = line.split('=', 1)[1].strip().strip('"').strip("'")
    chat = json.loads((TG_DIR / 'access.json').read_text(encoding='utf-8'))['allowFrom'][0]
    return token, str(chat)


def _why(e):
    """오류 → 짧은 이유 (토큰 · 주소는 넣지 않음)."""
    import socket
    import urllib.error
    if isinstance(e, urllib.error.HTTPError):
        return {400: '400 요청 오류 (방 · 채팅 번호 확인)', 401: '401 토큰 오류', 403: '403 봇이 막힘 (방에서 빠짐)',
                404: '404 토큰 오류', 429: '429 너무 잦음'}.get(e.code, f'{e.code} 텔레그램 오류')
    if isinstance(e, (TimeoutError, socket.timeout)) or isinstance(getattr(e, 'reason', None), (TimeoutError, socket.timeout)):
        return '시간 초과'
    if isinstance(e, urllib.error.URLError):
        return '연결 안 됨 (인터넷 확인)'
    return '오류 ' + type(e).__name__


def _record(ok, err=None):
    """보낸 결과를 notify_state.json에. 돌려주는 값: (ok, err)."""
    try:
        with _SL:
            try:
                s = json.loads(STATE.read_text(encoding='utf-8'))
            except Exception:
                s = {}
            now = time.strftime('%Y-%m-%d %H:%M:%S')
            if ok:
                s['last_ok'] = now
            else:
                s['last_err'] = dict(t=now, msg=str(err or '실패')[:80])
            STATE.parent.mkdir(exist_ok=True)
            tmp = STATE.with_suffix('.tmp')
            tmp.write_text(json.dumps(s, ensure_ascii=False), encoding='utf-8')
            tmp.replace(STATE)
    except Exception:
        pass
    return bool(ok), (None if ok else str(err or '실패')[:80])


def state():
    """{'last_ok': 'yyyy-mm-dd HH:MM:SS' | None, 'last_err': {t, msg} | None}"""
    try:
        s = json.loads(STATE.read_text(encoding='utf-8'))
    except Exception:
        s = {}
    return dict(last_ok=s.get('last_ok'), last_err=s.get('last_err'))


def _post(text, room=None):
    """실제로 한 번 보낸다. room: 'server' · 'data' · 'auth' · 'dm'(개인 채팅) · None(문장으로 정함). (성공, 이유). 예외를 내지 않는다."""
    try:
        try:
            token, chat = _conf()
        except Exception:
            return _record(False, '토큰 · 받는 사람 설정을 못 읽음')
        gid, tid = (None, None) if room == 'dm' else _topic(room) if room else _room(text)
        q = dict(chat_id=gid or chat, text=text, disable_web_page_preview='true')
        if tid:
            q['message_thread_id'] = tid
        r = None
        for tri in range(3):  # 11-18: 순간적인 시간 초과 · 연결 끊김은 두 번 더 시도 (HTTP 오류는 바로 실패)
            try:
                r = urllib.request.urlopen(f'https://api.telegram.org/bot{token}/sendMessage',
                                           data=urllib.parse.urlencode(q).encode(), timeout=12).read()
                break
            except urllib.error.HTTPError as e:
                return _record(False, _why(e))
            except Exception as e:
                if tri == 2:
                    return _record(False, _why(e))
                time.sleep(1.5)
        try:
            ok = bool(json.loads(r).get('ok'))
        except Exception:
            ok = False
        return _record(ok, None if ok else '텔레그램 거절')
    except Exception as e:
        return _record(False, '오류 ' + type(e).__name__)


def _send(text, kind=None):
    """바로 보낸다 (지킴이 · notify의 뒤 스레드). 꺼 둔 종류(kind)면 보내지 않는다. 예외를 내지 않는다."""
    try:
        if kind_on(kind):
            _post(text)
    except Exception:
        pass  # 알림이 실패해도 서버는 그대로 (토큰 · 네트워크 문제)


def notify(text, kind=None):
    """텔레그램으로 보낸다(뒤에서). 보낼 차례면 True. kind = KINDS의 키 (꺼 둔 종류면 보내지 않음)."""
    if OFF.exists() or not kind_on(kind):
        return False
    now = time.time()
    with _L:
        if now - _SENT.get(text, 0) < 60:
            return False
        _TIMES[:] = [t for t in _TIMES if now - t < 60]
        if len(_TIMES) >= 20:
            return False
        _SENT[text] = now
        _TIMES.append(now)
        for k in [k for k, t in _SENT.items() if now - t > 600]:
            _SENT.pop(k, None)
    threading.Thread(target=_send, args=(text,), daemon=True).start()
    return True


def send_auth(text):
    """인증번호용: '서버 인증번호 관리' 방(방 설정이 없으면 개인 채팅)으로 바로 보내고 성공 여부를 돌려준다.
    종류 · notify_off와 상관없이 늘 보낸다."""
    return _post(text, 'auth')[0]


def send_test():
    """서버 창의 '알림 시험': 서버 관리 방으로 한 통. 중복 · 분당 제한 · notify_off · 종류와 상관없이 보낸다. (성공, 이유)."""
    return _post('🧪 HXAR 알림 시험 · ' + time.strftime('%m-%d %H:%M:%S') + ' · 이 메시지가 보이면 알림이 정상입니다', 'server')


def send_now(text):
    """시험용: 바로 보내고 결과를 돌려준다."""
    ok, err = _post('HXAR · ' + text, 'dm')
    return True if ok else f'실패: {err}'
