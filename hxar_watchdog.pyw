"""HXAR 서버 지킴이 + 매일 백업. 윈도우 작업 스케줄러 'HXAR 지킴이'가 5분마다 창 없이 실행한다.

지킴이
- HXAR 웹 서버(8790)가 죽어 있으면 다시 켜고 텔레그램 '서버 관리' 방으로 알린다 (알림 종류 'watchdog'을 꺼 두면 안 보냄).
  단, 'HXAR 서버' 창에서 일부러 끈 경우(_진단\\web_keep 없음)는 켜지 않는다.
- 웹 서버가 죽어 있으면 자동 정리 '한 번 확인'(HXAR.pyw --once)을 잠깐 띄운다 (계속 떠 있는 헤드리스는 켜지 않음, 사용자 11-12).
- 실행할 때마다 결과를 _진단\\watchdog_last.json에 남긴다: {t, web_up, restarted, backup(새로 만든 백업 폴더 이름 | null)}.
매일 백업 (하루 한 번)
- OneDrive\\2. 연구실\\HVAC\\HXAR 백업\\<yyMMdd>\\ 에 계정(web_auth.json) · 접속 기록 · 기기 기록 · 텔레그램 방 설정 · options · 형상 ·
  cases.json · 실험목록.xlsx 를 복사. 30일 지난 백업 폴더는 지운다(이 폴더 안의 것만).
지금 백업 (서버 창 버튼): pythonw hxar_watchdog.pyw --backup-now
- _백업\\<yyMMdd>_<HHmm>\\ 에 같은 파일 · 같은 정보 파일. 이미 있는 폴더 · 파일은 덮어쓰지 않는다 (같은 분에 두 번이면 두 번째는 안 만듦).
- 30일 정리는 두 이름 모두 보고, 나이는 폴더 이름의 날짜로 판단한다 (수정 시각이 아님).
"""
import datetime as dt
import json
import re
import shutil
import socket
import subprocess
import sys
import time
from pathlib import Path

PROG = Path(__file__).resolve().parent
DATA = Path(_d.read_text(encoding='utf-8').strip()) if (_d := PROG / 'data_dir.txt').is_file() else PROG.parent   # 데이터 폴더: data_dir.txt에 적힌 곳 (프로그램을 옮긴 뒤 11-19), 없으면 상위 폴더
DIAG = PROG / '_진단'
BACKUP = Path('C:/Users/Hocheon/OneDrive/2. 연구실/HVAC/HXAR 백업')   # 백업은 OneDrive에만 (사용자 11-17, 로컬 _백업 안 씀)
PYW = Path(sys.executable).with_name('pythonw.exe')
TS = r'C:\Program Files\Tailscale\tailscale.exe'
KEEP_DAYS = 30
NAME = re.compile(r'^(\d{6})(?:_(\d{4}))?$')   # yyMMdd (매일) · yyMMdd_HHmm (지금 백업)
sys.path.insert(0, str(PROG))


def tg(text):
    try:
        import hxar_notify
        hxar_notify._send(text, 'watchdog')
    except Exception:
        pass


def up(port=8790):
    try:
        with socket.create_connection(('127.0.0.1', port), timeout=3):
            return True
    except OSError:
        return False


def funnel_on():
    try:
        out = subprocess.run([TS, 'funnel', 'status'], capture_output=True, text=True, timeout=15, encoding='utf-8',
                             creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0)).stdout
        return 'Funnel on' in out
    except Exception:
        return False


def guard():
    """돌려주는 값: 웹 서버를 다시 켰는지."""
    restarted = False
    if (DIAG / 'web_keep').exists() and not up():
        subprocess.Popen([str(PYW), '-X', 'utf8', str(PROG / 'HXAR_web.py')], cwd=str(PROG), close_fds=True,
                         creationflags=0x00000008 | 0x00000200)
        restarted = True
        time.sleep(8)
        tg('🛟 서버 지킴이: HXAR 웹 서버가 꺼져 있어 다시 켰습니다' + ('' if up() else ' — 그래도 안 켜짐, PC 확인 필요'))
    if not up():  # 웹 서버가 없을 때만 (있으면 웹 서버가 10분마다 '한 번 확인'을 띄움)
        try:
            import importlib.machinery
            app = importlib.machinery.SourceFileLoader('hxar_app', str(PROG / 'HXAR.pyw')).load_module()
            if not app.app_window() and not app.headless_state():
                app.once_launch()
        except Exception:
            pass
    return restarted


def _copy_into(dst):
    """백업 파일들을 dst(새로 만든 빈 폴더)에 복사 + 정보 파일. 이미 있는 파일은 덮어쓰지 않는다."""
    files = [DIAG / n for n in ('web_auth.json', 'web_log.json', 'known_logins.json', 'notify_topics.json')]
    files += [PROG / 'options.json', PROG / 'hx_geometry.json', DATA / 'cases.json', DATA / '실험목록.xlsx']
    n = 0
    for f in files:
        if f.exists() and not (dst / f.name).exists():
            shutil.copy2(f, dst / f.name)
            n += 1
    info = dst / '_백업 정보.txt'
    if not info.exists():
        info.write_text(f'{time.strftime("%Y-%m-%d %H:%M")} · 파일 {n}개', encoding='utf-8')


def prune(now=None):
    """30일 지난 백업 폴더 정리 (_백업 안의 yyMMdd · yyMMdd_HHmm 폴더만, 이름의 날짜로). 지운 폴더 이름들."""
    if not BACKUP.is_dir():
        return []
    cut = (now or dt.datetime.now()) - dt.timedelta(days=KEEP_DAYS)
    gone = []
    for d in BACKUP.iterdir():
        m = NAME.match(d.name)
        if not d.is_dir() or not m:
            continue
        try:
            when = dt.datetime.strptime(m.group(1) + (m.group(2) or '0000'), '%y%m%d%H%M')
        except ValueError:
            continue
        if when < cut and d.resolve().parent == BACKUP.resolve():
            shutil.rmtree(d, ignore_errors=True)
            gone.append(d.name)
    return gone


def daily_backup():
    """하루 한 번. 돌려주는 값: 새로 만든 폴더 이름 (오늘 것이 이미 있으면 None)."""
    day = time.strftime('%y%m%d')
    dst = BACKUP / day
    if dst.exists():
        return None
    dst.mkdir(parents=True)
    _copy_into(dst)
    prune()
    return day


def backup_now():
    """지금 백업: _백업\\<yyMMdd>_<HHmm>. 돌려주는 값: 폴더 이름 (같은 이름이 이미 있으면 None, 덮어쓰지 않음)."""
    name = time.strftime('%y%m%d_%H%M')
    BACKUP.mkdir(exist_ok=True)
    try:
        (BACKUP / name).mkdir()   # 이미 있으면 FileExistsError → 만들지 않음
    except FileExistsError:
        return None
    _copy_into(BACKUP / name)
    prune()
    return name


def write_last(web_up, restarted, backup):
    try:
        DIAG.mkdir(exist_ok=True)
        (DIAG / 'watchdog_last.json').write_text(json.dumps(dict(t=time.strftime('%Y-%m-%d %H:%M:%S'), web_up=bool(web_up),
                                                                   restarted=bool(restarted), backup=backup), ensure_ascii=False), encoding='utf-8')
    except Exception:
        pass


def keep_err(tb):
    """최신 오류는 watchdog_error.log(화면용, 덮어씀), 월별 _진단\기록\오류_YYYY-MM.log 에는 덧붙임 (11-18)."""
    try:
        (DIAG / 'watchdog_error.log').write_text(tb, encoding='utf-8')
        arc = DIAG / '기록'
        arc.mkdir(exist_ok=True)
        with open(arc / time.strftime('오류_%Y-%m.log'), 'a', encoding='utf-8') as fh:
            fh.write(f'===== {time.strftime("%Y-%m-%d %H:%M:%S")} · 지킴이\n{tb}\n')
    except Exception:
        pass


if __name__ == '__main__':
    if '--backup-now' in sys.argv[1:]:
        try:
            b = backup_now()
            print(b or '이번 분에 만든 백업이 이미 있어 만들지 않았습니다')
            sys.exit(0 if b else 1)
        except Exception:
            import traceback
            keep_err(traceback.format_exc())
            sys.exit(2)
    restarted, backup = False, None
    try:
        restarted = guard()
        backup = daily_backup()
    except Exception:
        import traceback
        keep_err(traceback.format_exc())
    write_last(up(), restarted, backup)
