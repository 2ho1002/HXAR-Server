"""HXAR: 열교환기 AR 실험 분석 앱.

브라우저 없이 자기 창으로 '열교환기 실험 분석.html'을 띄운다(pywebview, 화면 엔진은 Windows의 WebView2).
켜질 때와 새로고침할 때, 그리고 켜져 있는 동안 OneDrive 실험 폴더(as_test_drive)에 새 파일이 생기면(30초마다 확인)
폴더를 자동 정리한다(ar_manager.auto):
  OneDrive 새 파일 복사(원본은 그대로) → 케이스 폴더 등록 → 비고 '옵션 n' · 'n번째 시도'나 넣은 케이스 폴더로 정리
  → 중복 정리 → 실험목록 · hx_data.js 갱신. 화면은 데이터가 바뀌면 스스로 다시 읽는다.
자동으로 못 푼 문제(케이스를 모르는 파일 등)가 남으면 Claude를 헤드리스로 띄워 진단 · 조치하고,
결과를 HXAR_Launch\\_진단\\진단_<시각>.md에 남긴다. 화면 오른쪽 위에 진행 상태가 보인다.
pywebview가 없으면 기본 브라우저로 연다.

실행:  pythonw HXAR.pyw            (바탕화면 HXAR 바로가기 · HXAR.bat)
점검:  python HXAR.pyw --selftest <출력폴더>   (창을 띄워 화면 상태를 저장하고 닫음)
"""
import ctypes
import hashlib
import json
import os
import shutil
import subprocess
import sys
import threading
import time
import traceback
from pathlib import Path

PROG = Path(__file__).resolve().parent
DATA = Path(_d.read_text(encoding='utf-8').strip()) if (_d := PROG / 'data_dir.txt').is_file() else PROG.parent   # 데이터 폴더: data_dir.txt에 적힌 곳 (프로그램을 옮긴 뒤 11-19), 없으면 상위 폴더
HTML = PROG / '열교환기 실험 분석.html'
ICON = PROG / 'app.ico'
DIAG = PROG / '_진단'
TITLE = 'HXAR'
CLAUDE = shutil.which('claude') or str(Path.home() / '.local' / 'bin' / 'claude.exe')
DIAG_MODEL = 'sonnet'      # 빠른 진단용
DIAG_TIMEOUT = 480         # 초
WATCH_SEC = 30             # OneDrive 확인 주기(초)
AUTO_LOCK = threading.Lock()
sys.path.insert(0, str(PROG))


def log_error():
    try:
        tb = traceback.format_exc()
        (PROG / '오류.log').write_text(tb, encoding='utf-8')
        keep_error(PROG / '_진단', tb, 'HXAR')
    except Exception:
        pass


def keep_error(diag, text, who):
    """11-18 월별 보관: _진단\기록\오류_YYYY-MM.log 에 시각 · 출처와 함께 덧붙임 (덮어쓰지 않음)."""
    try:
        import time as _t
        arc = Path(diag) / '기록'
        arc.mkdir(parents=True, exist_ok=True)
        with open(arc / _t.strftime('오류_%Y-%m.log'), 'a', encoding='utf-8') as fh:
            fh.write(f'===== {_t.strftime("%Y-%m-%d %H:%M:%S")} · {who}\n{text}\n')
    except Exception:
        pass


def export():
    import export_data
    return export_data.export(DATA, log=lambda m: None)


def run_auto():
    """폴더 자동 정리 (한 번에 하나). 실패하면 화면 데이터만 다시 만든다."""
    with AUTO_LOCK:
        try:
            import ar_manager
            return ar_manager.auto(DATA, log=lambda m: None)
        except Exception:
            log_error()
            export()
            return dict(정리=0, 중복옮김=0, issues=[dict(종류='자동 정리 오류', 내용=traceback.format_exc()[-800:])])


def watch_step(last_drops):
    """OneDrive 실험 폴더 · 데이터 폴더에 새로 넣은 파일이 있으면 자동 정리한다. 돌려주는 값: (지금 목록, 정리했는지)."""
    import ar_manager
    import export_data
    if DIAGNOSER.running():  # Claude 진단이 파일을 다루는 중에는 기다린다
        return last_drops, False
    try:
        drops = sorted((str(q), q.stat().st_size, int(q.stat().st_mtime)) for q in export_data.drop_files(DATA))
        if ar_manager.onedrive_pending() or (drops and drops != last_drops):
            DIAGNOSER.maybe_start(run_auto())
            drops = sorted((str(q), q.stat().st_size, int(q.stat().st_mtime)) for q in export_data.drop_files(DATA))
            report_maybe()   # 새 데이터 → AI 리포트도 (같은 데이터면 hx_report.py가 바로 끝냄)
            return drops, True
        return drops, False
    except Exception:
        log_error()
        return last_drops, False


REPORT_PROC = None


def report_maybe(force=False):
    """AI 리포트(hx_report.py): 데이터가 바뀌었으면 뒤에서 다시 만든다 (숫자 계산 + Claude 고찰). 한 번에 하나."""
    global REPORT_PROC
    try:
        if REPORT_PROC is not None and REPORT_PROC.poll() is None:
            return 'running'
        args = [sys.executable, '-X', 'utf8', str(PROG / 'hx_report.py')] + (['--force'] if force else [])
        REPORT_PROC = subprocess.Popen(args, cwd=str(PROG), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                       creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        return 'started'
    except Exception:
        log_error()
        return 'error'


def watch():
    """켜져 있는 동안 WATCH_SEC마다 watch_step."""
    last_drops = None
    while True:
        time.sleep(WATCH_SEC)
        last_drops, _ = watch_step(last_drops)


# ── 헤드리스: 창 없이 뒤에서 자동 정리 · OneDrive 감시만 (사용자 요청 11-10, 'HXAR 서버' 창에서 켜고 끔) ──
# - 화면 엔진(WebView2)을 띄우지 않아 가볍다. 상태는 _진단\headless.json (pid · 시작 · 마지막 확인 · 정리 횟수).
# - HXAR 창이 열리면 창이 감시를 맡으므로 헤드리스는 스스로 끝난다(둘이 같은 파일을 동시에 옮기지 않게).
#   창은 시작할 때 headless.stop을 만들고 헤드리스가 끝날 때까지 기다린 뒤 자동 정리를 시작한다.
# - 헤드리스가 켜져 있던 상태에서 창을 열었다가 닫으면, 창이 헤드리스를 다시 켠다.
HL_STATE = DIAG / 'headless.json'
HL_STOP = DIAG / 'headless.stop'
HL_BEAT = 10   # 상태 파일을 고치는 주기(초). 30초 넘게 안 고쳐졌으면 꺼진 것으로 본다


def app_window():
    try:
        u = ctypes.windll.user32
        u.FindWindowW.restype = ctypes.c_void_p
        return bool(u.FindWindowW(None, TITLE))
    except Exception:
        return False


def pid_alive(pid):
    try:
        k = ctypes.windll.kernel32
        k.OpenProcess.restype = ctypes.c_void_p
        h = k.OpenProcess(0x1000, False, int(pid))  # PROCESS_QUERY_LIMITED_INFORMATION
        if not h:
            return False
        code = ctypes.c_ulong()
        ok = k.GetExitCodeProcess(ctypes.c_void_p(h), ctypes.byref(code))
        k.CloseHandle(ctypes.c_void_p(h))
        return bool(ok) and code.value == 259  # STILL_ACTIVE
    except Exception:
        return False


def headless_state():
    """돌고 있으면 상태 dict, 아니면 None."""
    try:
        d = json.loads(HL_STATE.read_text(encoding='utf-8'))
    except Exception:
        return None
    return d if time.time() - d.get('beat', 0) < 3 * HL_BEAT and pid_alive(d.get('pid', 0)) else None


def headless_launch():
    pyw = Path(sys.executable).with_name('pythonw.exe')
    subprocess.Popen([str(pyw if pyw.exists() else sys.executable), '-X', 'utf8', str(Path(__file__).resolve()), '--headless'],
                     cwd=str(PROG), close_fds=True, creationflags=0x00000008 | 0x00000200)  # 창 없이, 따로


def once_launch():
    """한 번 확인(--once)을 창 없이 따로 띄운다. 이미 도는 중이면 once()가 스스로 바로 끝난다."""
    pyw = Path(sys.executable).with_name('pythonw.exe')
    subprocess.Popen([str(pyw if pyw.exists() else sys.executable), '-X', 'utf8', str(Path(__file__).resolve()), '--once'],
                     cwd=str(PROG), close_fds=True, creationflags=0x00000008 | 0x00000200)


def headless_stop(wait=60):
    """돌고 있는 헤드리스에게 끝내라고 하고 끝날 때까지 기다린다. 돌고 있었으면 True."""
    if not headless_state():
        return False
    DIAG.mkdir(exist_ok=True)
    HL_STOP.write_text('stop', encoding='utf-8')
    t = time.time()
    while headless_state() and time.time() - t < wait:
        time.sleep(0.3)
    return True


_HL_MUTEX = None


def once():
    """한 번 확인하고 끝 (작업 스케줄러가 10분마다 부른다, 사용자 요청 11-12: 계속 켜 두지 말고 가볍게).
    HXAR 창이나 헤드리스가 돌고 있으면 그쪽이 맡으므로 바로 끝. 새 파일이 있으면 정리하고,
    데이터가 바뀌었으면 AI 리포트를 다 쓸 때까지 기다렸다가 끝낸다(같은 데이터면 리포트는 몇 초 만에 끝남)."""
    if app_window() or headless_state():
        return
    lock = DIAG / 'once.lock'
    DIAG.mkdir(exist_ok=True)
    if lock.exists() and time.time() - lock.stat().st_mtime < 900:
        return   # 앞 확인이 아직 도는 중 (리포트 작성 등)
    lock.write_text(str(os.getpid()), encoding='utf-8')
    try:
        DIAGNOSER.maybe_start(run_auto())
        subprocess.run([sys.executable, '-X', 'utf8', str(PROG / 'hx_report.py')], cwd=str(PROG), timeout=1500,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        if DIAGNOSER.running():   # Claude 진단이 시작됐으면 끝날 때까지 (프로세스가 먼저 끝나면 진단 결과를 못 남김)
            DIAGNOSER.proc.wait(timeout=DIAG_TIMEOUT)
            t0 = time.time()
            while DIAGNOSER.last().get('상태') == '진행' and time.time() - t0 < 180:   # 진단 뒤 정리 · 기록까지
                time.sleep(1)
    except Exception:
        log_error()
    finally:
        lock.unlink(missing_ok=True)


def headless():
    global _HL_MUTEX
    # 윈도우 이름 있는 뮤텍스로 헤드리스는 딱 하나만 (상태 파일 신호가 늦어 지킴이가 또 켜도 두 번째는 바로 끝남)
    try:
        k32 = ctypes.windll.kernel32
        _HL_MUTEX = k32.CreateMutexW(None, False, r'Local\HXAR_headless_one')
        if k32.GetLastError() == 183:  # ERROR_ALREADY_EXISTS
            return
    except Exception:
        pass
    if app_window() or headless_state():
        return  # 창이 감시 중이거나 이미 하나 돌고 있음
    DIAG.mkdir(exist_ok=True)
    HL_STOP.unlink(missing_ok=True)
    st = dict(pid=os.getpid(), started=time.time(), beat=time.time(), last='', 정리=0)

    def save():
        st['beat'] = time.time()
        tmp = HL_STATE.with_suffix('.tmp')
        tmp.write_text(json.dumps(st, ensure_ascii=False), encoding='utf-8')
        # 서버 창 · 웹 서버가 이 파일을 읽는 그 순간에는 윈도우가 바꿔치기를 막는다(WinError 5) → 잠깐 뒤 다시 시도, 끝내 안 되면 이번 한 번만 건너뜀
        for i in range(10):
            try:
                tmp.replace(HL_STATE)
                return
            except PermissionError:
                time.sleep(0.05 * (i + 1))

    stop = lambda: HL_STOP.exists() or app_window()
    try:
        save()
        DIAGNOSER.maybe_start(run_auto())  # 꺼져 있는 동안 들어온 파일부터
        report_maybe()
        st['last'] = time.strftime('%H:%M:%S')
        save()
        last_drops, nxt, beat = None, time.time() + WATCH_SEC, time.time()
        while not stop():
            time.sleep(1)
            now = time.time()
            if now >= nxt:
                last_drops, did = watch_step(last_drops)
                st['last'] = time.strftime('%H:%M:%S')
                st['정리'] += int(did)
                nxt = now + WATCH_SEC
                save()
                beat = now
            elif now - beat >= HL_BEAT:
                save()
                beat = now
    except Exception:
        log_error()
    finally:
        HL_STATE.unlink(missing_ok=True)
        HL_STOP.unlink(missing_ok=True)


def blocking(state):
    return [i for i in state.get('issues', []) if not i.get('정보')]


PROMPT = """너는 HXAR(열교환기 AR 실험 분석 앱)의 자동 진단이다. 사용자는 지금 응답할 수 없다.
질문하지 말고, 확실한 것만 고치고, 나머지는 사용자가 무엇을 하면 되는지 적는다.

작업 폴더(데이터 폴더): {data}
먼저 읽을 것: HXAR_Launch\\관리 세션 안내.md, HXAR_Launch\\options.json
폴더 규칙: MCU460\\ = MCU460, Wire and Tube\\ = Wire & Tube. 케이스 폴더 이름 CaseNN_AR<값>_옵션n (…)에서 케이스 · AR · 옵션을 읽는다.
케이스 폴더 안에 넣은 원본은 자동 정리가 이미 처리한다. 남은 것은 아래 문제뿐이다.

자동 정리가 처리하지 못한 문제:
{issues}

할 수 있는 것
- 엑셀 읽기: python(openpyxl, read_only)로 실험정보 시트 등을 읽기만 한다.
- ar_manager 명령 (작업 폴더에서): python -X utf8 HXAR_Launch\\ar_manager.py --drop scan
  / --drop import <번호> --case N --ar X --option "옵션 n" / --drop drop-clean / auto / analyze
- '케이스 모름'은 실험정보(메모 · 비고 · 시작 시각), 파일 이름, 넣은 위치, 같은 날 다른 run으로 케이스가 하나로 확실할 때만 가져온다. 아니면 가져오지 않는다.
- 비고 규칙(사용자): '옵션 n'이 케이스(이 시리즈는 Case n = 옵션 n), 'n번째 시도'(두 번째부터 적음)가 시도 번호. 자동 정리가 이미 이 규칙을 쓴다.
- OneDrive(as_test_drive)는 읽기만 한다. 새 파일은 자동 정리가 데이터 폴더의 'OneDrive 수신\'으로 복사해 온다.
하지 말 것
- 파일 삭제, 엑셀 내용 수정, 폴더 이름 변경, cases.json · options.json 직접 수정, HXAR_Launch 안의 코드 수정.
- 이 시리즈 밖의 데이터(06-01 DB, Skiving)와 비교.
마지막에 python -X utf8 HXAR_Launch\\ar_manager.py auto 를 한 번 실행한다.

출력: 한국어 마크다운, 짧게. 이 출력이 그대로 HXAR에 보인다.
## 결과
(한 줄)
## 한 조치
(항목별, 없으면 "없음")
## 사용자 확인 필요
(무엇을 어떻게 하면 되는지. 예: "MCU460\\WTM_run9301_*.xlsx는 어느 케이스인지 알 수 없음 → 해당 케이스 폴더(예: MCU460\\Case03_…\\1.0 CMM)로 옮기고 새로고침". 없으면 "없음")
"""


class Diag:
    """자동 정리로 못 푼 문제 → Claude 헤드리스 진단 (한 번에 하나, 같은 문제는 한 번만)."""

    def __init__(self):
        self.proc = None
        self.lock = threading.Lock()
        DIAG.mkdir(exist_ok=True)
        self.last_path = DIAG / 'last.json'

    def last(self):
        try:
            return json.loads(self.last_path.read_text(encoding='utf-8'))
        except Exception:
            return {}

    def save(self, d):
        self.last_path.write_text(json.dumps(d, ensure_ascii=False, indent=1), encoding='utf-8')

    def running(self):
        return self.proc is not None and self.proc.poll() is None

    def maybe_start(self, state):
        issues = blocking(state)
        if not issues:
            return None
        sig = hashlib.sha1(json.dumps(issues, sort_keys=True, ensure_ascii=False).encode('utf-8')).hexdigest()[:12]
        with self.lock:
            if self.running():
                return 'running'
            if self.last().get('sig') == sig:
                return 'same'
            if not Path(CLAUDE).exists():
                return 'no-claude'
            report = DIAG / f"진단_{time.strftime('%y%m%d_%H%M%S')}.md"
            prompt = PROMPT.format(data=DATA, issues=json.dumps(issues, ensure_ascii=False, indent=1))
            out = open(report, 'w', encoding='utf-8')
            self.proc = subprocess.Popen(
                [CLAUDE, '-p', '--model', DIAG_MODEL, '--permission-mode', 'acceptEdits', '--output-format', 'text',
                 '--allowedTools', 'Read', 'Glob', 'Grep', 'Bash(python:*)'],
                cwd=str(DATA), stdin=subprocess.PIPE, stdout=out, stderr=subprocess.STDOUT,
                creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
            self.save(dict(sig=sig, report=report.name, 시작=time.strftime('%Y-%m-%d %H:%M:%S'), 상태='진행', 봄=False,
                           문제=len(issues)))
            threading.Thread(target=self._wait, args=(self.proc, out, prompt), daemon=True).start()
            return 'started'

    def _wait(self, proc, out, prompt):
        st = '끝'
        try:
            proc.communicate(prompt.encode('utf-8'), timeout=DIAG_TIMEOUT)
            if proc.returncode:
                st = f'오류 {proc.returncode}'
        except subprocess.TimeoutExpired:
            proc.kill()
            st = '시간 초과'
        except Exception:
            st = '오류'
        finally:
            out.close()
        after = run_auto()
        d = self.last()
        d.update(상태=st, 끝=time.strftime('%Y-%m-%d %H:%M:%S'), 남은문제=len(blocking(after)))
        self.save(d)

    def status(self):
        d = self.last()
        d['running'] = self.running()
        try:
            st = json.loads((DIAG / '상태.json').read_text(encoding='utf-8'))
            d['확인필요'] = len(blocking(st))
        except Exception:
            d['확인필요'] = 0
        rp = DIAG / d['report'] if d.get('report') else None
        if rp and rp.exists() and not d['running']:
            d['text'] = rp.read_text(encoding='utf-8', errors='ignore')[:4000]
        return d


DIAGNOSER = Diag()


class Api:
    """화면(JS)에서 window.pywebview.api.<이름>()으로 부른다."""

    def refresh(self):
        s = run_auto()
        diag = DIAGNOSER.maybe_start(s)
        report_maybe()   # 데이터가 바뀌었으면 AI 리포트도
        n = len(blocking(s))
        msg = f"정리 {s.get('정리', 0)} run · 중복 {s.get('중복옮김', 0)}개" + (f' · 확인 필요 {n}건' if n else '')
        if diag == 'started':
            msg += ' · Claude 진단 시작'
        return json.dumps(dict(msg=msg, diag=diag, n=n), ensure_ascii=False)

    def save_ref_limits(self, obj, who='HXAR 앱'):
        """냉매측 허용 범위 저장 (화면의 '허용 범위 설정' 창). 검증 · 백업 · 원자적 저장 뒤 화면 데이터(hx_data.js)를 다시 만든다."""
        try:
            import ref_calc
            r = ref_calc.save_limits(PROG, obj, who)
            if r.get('ok'):
                with AUTO_LOCK:   # 자동 정리와 겹치지 않게
                    export()
            return json.dumps(r, ensure_ascii=False)
        except Exception:
            log_error()
            return json.dumps(dict(ok=False, msg='저장 중 오류'), ensure_ascii=False)

    def report_refresh(self):
        """AI 리포트를 지금 데이터로 다시 쓴다 (화면의 '다시 쓰기')."""
        return report_maybe(force=True)

    def diag_status(self):
        return json.dumps(DIAGNOSER.status(), ensure_ascii=False)

    def data_version(self):
        """hx_data.js가 바뀌면 화면이 다시 읽는다(자동 수신 · 진단 뒤)."""
        try:
            return str((PROG / 'hx_data.js').stat().st_mtime_ns)
        except OSError:
            return ""

    def open_report(self):
        d = DIAGNOSER.last()
        rp = DIAG / d['report'] if d.get('report') else DIAG / '상태.json'
        if rp.exists():
            d['봄'] = True
            DIAGNOSER.save(d) if d.get('report') else None
            os.startfile(str(rp))
        return 'ok'

    def mark_seen(self):
        d = DIAGNOSER.last()
        if d:
            d['봄'] = True
            DIAGNOSER.save(d)
        return 'ok'

    def open_excel(self):
        f = DATA / '실험목록.xlsx'
        os.startfile(str(f if f.exists() else DATA))
        return 'ok'

    def open_folder(self):
        os.startfile(str(DATA))
        return 'ok'


def set_window_icon():
    """WinForms 창 아이콘을 app.ico로 (작업 표시줄 · 제목 표시줄)."""
    if not ICON.exists():
        return
    u = ctypes.windll.user32
    u.FindWindowW.restype = ctypes.c_void_p
    u.LoadImageW.restype = ctypes.c_void_p
    u.LoadImageW.argtypes = [ctypes.c_void_p, ctypes.c_wchar_p, ctypes.c_uint, ctypes.c_int, ctypes.c_int, ctypes.c_uint]
    u.SendMessageW.argtypes = [ctypes.c_void_p, ctypes.c_uint, ctypes.c_void_p, ctypes.c_void_p]
    for _ in range(20):
        hwnd = u.FindWindowW(None, TITLE)
        if hwnd:
            break
        time.sleep(0.1)
    else:
        return
    big = u.LoadImageW(None, str(ICON), 1, 256, 256, 0x10)
    small = u.LoadImageW(None, str(ICON), 1, 32, 32, 0x10)
    u.SendMessageW(hwnd, 0x80, 1, big)
    u.SendMessageW(hwnd, 0x80, 0, small)


def selftest(win, out_dir):
    """창이 뜬 뒤 화면 상태를 JSON으로 저장하고 닫는다."""
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    time.sleep(4)
    try:
        res = win.evaluate_js("""JSON.stringify({
          title: document.title, app: document.body.classList.contains('app'),
          appbar: [...document.querySelectorAll('#appbar button')].map(b => b.textContent),
          diag: (document.querySelector('#diag') || {}).textContent || '',
          plans: document.querySelectorAll('.plan').length, h1: (document.querySelector('.hero h1') || {}).innerText,
          data: (window.HX_DATA || {}).생성, runs: ((window.HX_DATA || {}).runs || []).length })""")
        (out / 'selftest.json').write_text(str(res), encoding='utf-8')
        u = ctypes.windll.user32
        u.FindWindowW.restype = ctypes.c_void_p
        u.SendMessageW.argtypes = [ctypes.c_void_p, ctypes.c_uint, ctypes.c_void_p, ctypes.c_void_p]
        u.SendMessageW.restype = ctypes.c_void_p
        hwnd = u.FindWindowW(None, TITLE)
        (out / 'selftest_icon.txt').write_text('icon set: ' + str(bool(u.SendMessageW(hwnd, 0x7F, 1, 0))), encoding='utf-8')
    except Exception:
        (out / 'selftest_error.txt').write_text(traceback.format_exc(), encoding='utf-8')
    finally:
        win.destroy()


def main():
    try:  # 작업 표시줄에서 python이 아니라 HXAR로 따로 묶이게
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID('Hocheon.HXAR')
    except Exception:
        pass
    args = sys.argv[1:]
    if args[:1] == ['--headless']:
        return headless()
    if args[:1] == ['--once']:
        return once()
    resume = args[:1] != ['--selftest'] and headless_stop()  # 창이 감시를 맡는다. 닫을 때 헤드리스를 다시 켠다
    state = run_auto()
    if args[:1] != ['--selftest']:
        report_maybe()
    try:
        import webview
    except ImportError:
        os.startfile(str(HTML))
        if resume:
            headless_launch()
        return
    if args[:1] != ['--selftest']:
        DIAGNOSER.maybe_start(state)  # 꺼져 있는 동안 들어온 파일도 진단
        threading.Thread(target=watch, daemon=True).start()
    win = webview.create_window(TITLE, HTML.as_uri(), js_api=Api(), width=1440, height=920, min_size=(1000, 680),
                                background_color='#09080D', text_select=True)
    win.events.shown += lambda: threading.Thread(target=set_window_icon, daemon=True).start()
    if args[:1] == ['--selftest']:
        out_dir = args[1] if len(args) > 1 else str(PROG / '_selftest')
        win.events.loaded += lambda: threading.Thread(target=selftest, args=(win, out_dir), daemon=True).start()
    store = PROG / '.webview'  # 강조 기준 · 예시 스위치 같은 화면 설정을 다음 실행에도 기억
    webview.start(private_mode=False, storage_path=str(store), icon=str(ICON))
    if resume:
        headless_launch()


if __name__ == '__main__':
    try:
        main()
    except Exception:
        log_error()
        if sys.stdout:
            raise
