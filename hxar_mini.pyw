"""HXAR 상태 (아주 작은 표시줄): 초록불 3개 — Tailscale 연결 · HXAR 서버 · 공개 링크.

- 큰 'HXAR 서버' 관리 창은 평소 닫아 두고, 이 작은 표시줄만 띄워 둔다 (가볍게: tkinter, 화면 엔진 없음).
- 항상 위 · 테두리 없음 · 끌어서 옮기기 (자리 기억: _진단\\mini_ui.json).
- 더블클릭: 큰 관리 창 열기. 오른쪽 클릭: 메뉴 (관리 창 열기 · 위치 초기화 · 닫기).
- 15초마다 확인. Tailscale · 공개 링크는 Tailscale 명령, 서버는 포트(8790) 연결로 본다.
- 하나만 뜬다 (같은 이름 뮤텍스).
"""
import ctypes
import json
import os
import socket
import subprocess
import threading
import tkinter as tk
from pathlib import Path

PROG = Path(__file__).resolve().parent
UI = PROG / '_진단' / 'mini_ui.json'
CALL = PROG / '_진단' / 'mini_call'   # 이미 떠 있을 때 바로가기를 또 누르면 이 파일로 '화면 안으로 와' 신호
BIG = Path(os.environ.get('USERPROFILE', '')) / 'Desktop' / 'HXAR 서버.lnk'
TS = r'C:\Program Files\Tailscale\tailscale.exe'
NOWIN = getattr(subprocess, 'CREATE_NO_WINDOW', 0)
BG, INK, DIM, OK, BAD, LINE = '#13111B', '#ECEAF3', '#8A8597', '#5BD49A', '#F2B866', '#2A2638'
EVERY = 15000


def ts_cmd(*a):
    try:
        return subprocess.run([TS, *a], capture_output=True, text=True, encoding='utf-8', errors='ignore',
                              timeout=10, creationflags=NOWIN).stdout
    except Exception:
        return ''


def work_area():
    """지금 주 화면의 작업 영역 (작업 표시줄 뺀 곳): (왼, 위, 오른, 아래)."""
    class R(ctypes.Structure):
        _fields_ = [('l', ctypes.c_long), ('t', ctypes.c_long), ('r', ctypes.c_long), ('b', ctypes.c_long)]
    rc = R()
    ctypes.windll.user32.SystemParametersInfoW(0x30, 0, ctypes.byref(rc), 0)  # SPI_GETWORKAREA
    return rc.l, rc.t, rc.r, rc.b


def on_screen(x, y, w, h):
    """창의 대부분이 어느 모니터 안에 보이는지."""
    import ctypes.wintypes as wt
    MONITOR_DEFAULTTONULL = 0
    return bool(ctypes.windll.user32.MonitorFromPoint(wt.POINT(x + w // 2, y + h // 2), MONITOR_DEFAULTTONULL))


def check():
    try:
        j = json.loads(ts_cmd('status', '--json') or '{}')
        ts = j.get('BackendState') == 'Running' and bool(j.get('Self', {}).get('Online'))
    except Exception:
        ts = False
    try:
        with socket.create_connection(('127.0.0.1', 8790), timeout=2):
            srv = True
    except OSError:
        srv = False
    fun = 'Funnel on' in ts_cmd('funnel', 'status') if ts else False
    try:  # 잠금 표시 파일: 'auto 2026-11-13 02:07:47' (자동) 또는 날짜만 (직접 끔)
        t = (PROG / '_진단' / 'users_off').read_text(encoding='utf-8').strip()
        closed = ('자동 잠금 ' if t.startswith('auto') else '잠금 ') + t.split()[-1][:5]
    except OSError:
        closed = ''
    return ts, srv, fun, closed


class Mini:
    def __init__(self):
        self.r = r = tk.Tk()
        r.title('HXAR 상태')
        r.overrideredirect(True)
        r.attributes('-topmost', True)
        r.configure(bg=LINE)
        try:
            r.iconbitmap(str(PROG / 'server.ico' if (PROG / 'server.ico').exists() else PROG / 'app.ico'))
        except Exception:
            pass
        box = tk.Frame(r, bg=BG, padx=8, pady=4)
        box.pack(padx=1, pady=1)
        self.dots = {}
        tk.Label(box, text='HXAR', bg=BG, fg=INK, font=('Malgun Gothic', 9, 'bold')).pack(side='left', padx=(0, 6))
        for key, name in (('ts', 'TS'), ('srv', '서버'), ('fun', '공개')):
            c = tk.Canvas(box, width=10, height=10, bg=BG, highlightthickness=0)
            c.pack(side='left')
            self.dots[key] = c.create_oval(1, 1, 9, 9, fill=DIM, outline='')
            self.dots[key + '_c'] = c
            tk.Label(box, text=name, bg=BG, fg=DIM, font=('Malgun Gothic', 8)).pack(side='left', padx=(2, 6))
        self.tip = tk.Label(box, text='', bg=BG, fg=BAD, font=('Malgun Gothic', 8))
        self.tip.pack(side='left')
        for w in [r, box, *box.winfo_children()]:
            w.bind('<ButtonPress-1>', self.press)
            w.bind('<B1-Motion>', self.drag)
            w.bind('<ButtonRelease-1>', self.save)
            w.bind('<Double-Button-1>', lambda e: self.open_big())
            w.bind('<Button-3>', self.menu)
        self.tip_text, self.bub = '', None
        for w in [r, box, *box.winfo_children()]:
            w.bind('<Enter>', self.show_tip)
            w.bind('<Leave>', self.hide_tip)
        self.m = tk.Menu(r, tearoff=0)
        self.m.add_command(label='관리 창 열기', command=self.open_big)
        self.m.add_command(label='위치 초기화 (오른쪽 아래)', command=self.home)
        self.m.add_separator()
        self.m.add_command(label='표시줄 닫기', command=r.destroy)
        self.place()
        self.tick()
        self.keep_visible()

    def place(self):
        try:
            d = json.loads(UI.read_text(encoding='utf-8'))
            self.r.update_idletasks()
            if not on_screen(d['x'], d['y'], self.r.winfo_reqwidth(), self.r.winfo_reqheight()) or (d['x'], d['y']) == (0, 0):
                raise ValueError('화면 밖')
            self.r.geometry(f"+{d['x']}+{d['y']}")
        except Exception:
            self.home()

    def home(self):
        """지금 주 화면 오른쪽 아래 (작업 표시줄 위)."""
        self.r.update_idletasks()
        w, h = self.r.winfo_reqwidth(), self.r.winfo_reqheight()
        l, t, rr, b = work_area()
        self.r.geometry(f'+{rr - w - 12}+{b - h - 12}')
        self.r.deiconify()
        self.r.lift()
        self.r.after(200, self.save)

    def keep_visible(self):
        """모니터가 바뀌어 화면 밖으로 나갔으면 다시 불러온다 (또는 바로가기를 다시 눌렀을 때)."""
        try:
            if CALL.exists():
                CALL.unlink(missing_ok=True)
                self.home()
            elif not on_screen(self.r.winfo_x(), self.r.winfo_y(), self.r.winfo_width(), self.r.winfo_height()):
                self.home()
        except Exception:
            pass
        self.r.after(2000, self.keep_visible)

    def press(self, e):
        self.dx, self.dy = e.x_root - self.r.winfo_x(), e.y_root - self.r.winfo_y()

    def drag(self, e):
        self.r.geometry(f'+{e.x_root - self.dx}+{e.y_root - self.dy}')

    def save(self, e=None):
        if self.r.winfo_x() == 0 and self.r.winfo_y() == 0:
            return  # 아직 자리 잡기 전
        try:
            UI.parent.mkdir(exist_ok=True)
            UI.write_text(json.dumps(dict(x=self.r.winfo_x(), y=self.r.winfo_y())), encoding='utf-8')
        except Exception:
            pass

    def show_tip(self, e):
        if self.bub or not self.tip_text:
            return
        self.bub = b = tk.Toplevel(self.r)
        b.overrideredirect(True)
        b.attributes('-topmost', True)
        tk.Label(b, text=self.tip_text, bg='#1E1A2B', fg=INK, font=('Malgun Gothic', 8), padx=8, pady=4,
                 wraplength=260, justify='left').pack()
        b.update_idletasks()
        b.geometry(f'+{max(0, self.r.winfo_x() + self.r.winfo_width() - b.winfo_reqwidth())}+{self.r.winfo_y() - b.winfo_reqheight() - 4}')

    def hide_tip(self, e):
        if self.bub:
            self.bub.destroy()
            self.bub = None

    def menu(self, e):
        self.m.tk_popup(e.x_root, e.y_root)

    def open_big(self):
        if BIG.exists():
            os.startfile(str(BIG))

    def tick(self):
        """확인은 스레드 하나가 계속 돌고(새 스레드를 만들지 않음), 화면은 메인에서만 1초마다 바뀐 것만 그린다."""
        self.state, self.shown = None, None
        threading.Thread(target=self._loop, daemon=True).start()
        self._pull()

    def _loop(self):
        import time
        while True:
            try:
                self.state = check()
            except Exception:
                pass
            time.sleep(EVERY / 1000)

    def _pull(self):
        if self.state is not None and self.state != self.shown:
            self.shown = self.state
            self.paint(*self.state)
        self.r.after(1000, self._pull)

    def paint(self, ts, srv, fun, closed):
        for key, on in (('ts', ts), ('srv', srv and not closed), ('fun', fun)):
            self.dots[key + '_c'].itemconfig(self.dots[key], fill=OK if on else (BAD if key == 'srv' and closed else DIM))
        self.tip.config(text=closed if srv and closed else '')
        self.r.update_idletasks()  # 글자 길이가 바뀌어 화면 오른쪽을 넘으면 안으로
        if self.r.winfo_x() + self.r.winfo_reqwidth() > work_area()[2]:
            self.home()
        self.tip_text = ('사용자 접속이 잠겨 있습니다 (서버는 켜져 있음). 풀려면 폰 관리자 앱에서 「HXAR 서버 켜기」.'
                         if srv and closed else 'TS · 서버 · 공개 모두 켜짐' if ts and srv and fun else
                         '꺼진 것: ' + ', '.join(n for n, v in (('Tailscale', ts), ('서버', srv), ('공개 링크', fun)) if not v))


if __name__ == '__main__':
    k32 = ctypes.windll.kernel32
    _m = k32.CreateMutexW(None, False, r'Local\HXAR_mini_one')
    if k32.GetLastError() != 183:
        Mini().r.mainloop()
    else:  # 이미 떠 있음 → 그 표시줄을 지금 화면 오른쪽 아래로 불러온다
        CALL.parent.mkdir(exist_ok=True)
        CALL.write_text('1', encoding='utf-8')
