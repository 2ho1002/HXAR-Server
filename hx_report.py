"""HXAR AI 리포트: 데이터 고찰 + 머신러닝 한 페이지 (사용자 요청 11-12).

- 숫자는 전부 여기서 계산한다(재현 가능). Claude는 그 숫자를 읽고 고찰 문장만 쓴다(지어낸 숫자 금지).
- 세팅별로 따로: 측면 유입(뒤 차단막 있음) · 바이패스(뒤 차단막 없음). 기준 Case 01(옵션 1, AR 1)은 두 세팅 공통.
- 고찰은 옵션 2(AR 0.76)를 중심으로 (사용자 요청).
- 바이패스는 0.6 CMM을 쓰지 않는다(사용자 11-11: 바이패스는 0.6 안 찍음).
- 머신러닝: 세팅 · 열교환기마다 ln y = b0 + b1·ln CMM + b2·AR + b3·AR² (AR 수준이 3개 미만이면 b3 빼고)
  y = Q/ITD, ΔP. 한 점씩 빼고 맞춰 보는 교차검증(LOO)으로 오차 %. 모델로 AR 0.5 – 1.0 성능을 예측하고
  기준 대비 (Q/ITD 비 ÷ ΔP 비)가 가장 큰 AR을 찾는다(측정 범위 밖은 외삽 표시).
- 데이터가 바뀌면(서명 sig) 다시 만든다. 결과: hx_report.js (window.HX_REPORT).
실행: python hx_report.py [--force] [--no-ai]
"""
import hashlib
import json
import math
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

import numpy as np

PROG = Path(__file__).resolve().parent
SRC = PROG / 'hx_data.js'
OUT = PROG / 'hx_report.js'
LOCK = PROG / '_진단' / 'report.lock'
VERSION = 3
CLAUDE = shutil.which('claude') or str(Path.home() / '.local' / 'bin' / 'claude.exe')
MODEL = 'opus'
EFFORT = 'medium'   # 사용자 11-12: 리포트는 Opus 5.5 · 노력 중간 (전역 설정 high와 별개)
BP_SKIP = {0.6}
FOCUS_OPT = 2


def load_payload():
    t = SRC.read_text(encoding='utf-8')
    return json.loads(t[t.index('{'):t.rindex('}') + 1])


def opt_no(s):
    d = ''.join(ch for ch in str(s or '') if ch.isdigit())
    return int(d) if d else None


def points(D):
    """(HX, 케이스) × 목표 CMM 평균 점. 세팅: 'bp' | 'side'. 기준 = 옵션 1."""
    by = {}
    for r in D['runs']:
        k = (r['HX'], r['케이스'], r['목표CMM'])
        by.setdefault(k, []).append(r)
    out = []
    for (hx, case, cmm), rs in by.items():
        f = lambda key: float(np.mean([x[key] for x in rs if isinstance(x.get(key), (int, float))]))
        r0 = rs[0]
        st = 'bp' if r0.get('세팅') == '바이패스' else 'side'
        q = (f('Q_air') + f('Q_w')) / 2
        itd = f('T_wi') - f('T_ai')
        dp, vdot = f('dP'), f('Vdot')
        out.append(dict(hx=hx, case=case, opt=opt_no(r0.get('옵션')), ar=float(r0['AR']), set=st, cmm=float(cmm), q=q, itd=itd,
                        qitd=q / itd, dp=dp, eb=f('EB'), wfan=dp * vdot, runs=[x.get('run_id') for x in rs]))
    return out


def rel(pts):
    base = {(p['hx'], p['cmm']): p for p in pts if p['opt'] == 1}
    for p in pts:
        b = base.get((p['hx'], p['cmm']))
        if b and p['opt'] != 1:
            p['rQ'] = (p['qitd'] / b['qitd'] - 1) * 100
            p['rP'] = (p['dp'] / b['dp'] - 1) * 100
            p['idx'] = (p['qitd'] / b['qitd']) / (p['dp'] / b['dp'])
            p['qw_r'] = (p['q'] / p['wfan']) / (b['q'] / b['wfan'])
    return pts


def fit(rows, ykey):
    """ln y = b0 + b1 ln CMM + b2 AR (+ b3 AR²). 계수 · R² · LOO 오차(%)."""
    ars = sorted({r['ar'] for r in rows})
    quad = len(ars) >= 3
    X = np.array([[1, math.log(r['cmm']), r['ar']] + ([r['ar'] ** 2] if quad else []) for r in rows])
    y = np.log(np.array([r[ykey] for r in rows]))
    if len(rows) <= X.shape[1] + 1:
        return None
    b, *_ = np.linalg.lstsq(X, y, rcond=None)
    yh = X @ b
    r2 = 1 - ((y - yh) ** 2).sum() / max(((y - y.mean()) ** 2).sum(), 1e-12)
    errs = []
    for i in range(len(rows)):
        m = np.ones(len(rows), bool); m[i] = False
        bi, *_ = np.linalg.lstsq(X[m], y[m], rcond=None)
        errs.append(abs(math.exp(X[i] @ bi) / math.exp(y[i]) - 1) * 100)
    return dict(b=[round(float(v), 5) for v in b], quad=quad, r2=round(float(r2), 4), loo=round(float(np.mean(errs)), 2), loo_max=round(float(np.max(errs)), 2),
                n=len(rows), ar_range=[min(ars), max(ars)], cmm_range=[min(r['cmm'] for r in rows), max(r['cmm'] for r in rows)])


def predict(m, cmm, ar):
    x = [1, math.log(cmm), ar] + ([ar ** 2] if m['quad'] else [])
    return math.exp(sum(a * c for a, c in zip(m['b'], x)))


def section(pts, hx, st):
    rows = [p for p in pts if p['hx'] == hx and (p['set'] == st or p['opt'] == 1) and not (st == 'bp' and p['cmm'] in BP_SKIP)]
    if not any(p['opt'] != 1 for p in rows):
        return None
    tab = sorted(({k: (round(v, 4) if isinstance(v, float) else v) for k, v in p.items()} for p in rows), key=lambda p: (p['opt'], p['cmm']))
    focus = [p for p in tab if p['opt'] == FOCUS_OPT]
    ml = {}
    for y in ('qitd', 'dp'):
        m = fit(rows, y)
        if m:
            ml[y] = m
    pred = []
    if 'qitd' in ml and 'dp' in ml:
        cm = 1.0 if any(abs(p['cmm'] - 1.0) < 1e-6 for p in rows) else sorted({p['cmm'] for p in rows})[-1]
        q1, d1 = predict(ml['qitd'], cm, 1.0), predict(ml['dp'], cm, 1.0)
        for ar in [round(0.50 + 0.02 * i, 2) for i in range(26)]:
            q, d = predict(ml['qitd'], cm, ar), predict(ml['dp'], cm, ar)
            pred.append(dict(ar=ar, qitd=round(q, 3), dp=round(d, 4), rQ=round((q / q1 - 1) * 100, 2), rP=round((d / d1 - 1) * 100, 2), idx=round((q / q1) / (d / d1), 4),
                             extrap=not (ml['qitd']['ar_range'][0] - 1e-9 <= ar <= ml['qitd']['ar_range'][1] + 1e-9)))
        best = max((p for p in pred if not p['extrap']), key=lambda p: p['idx'])
        f2 = next((p for p in focus if abs(p['cmm'] - cm) < 1e-6), None)
        chk = None
        if f2:
            pq, pd = predict(ml['qitd'], cm, f2['ar']), predict(ml['dp'], cm, f2['ar'])
            chk = dict(ar=f2['ar'], cmm=cm, qitd_meas=f2['qitd'], qitd_pred=round(pq, 3), dp_meas=f2['dp'], dp_pred=round(pd, 4),
                       err_q=round((pq / f2['qitd'] - 1) * 100, 2), err_p=round((pd / f2['dp'] - 1) * 100, 2))
        ml['pred_cmm'] = cm
        ml['best'] = best
        ml['opt2_check'] = chk
    return dict(hx=hx, set=st, table=tab, focus=focus, ml=ml, pred=pred)


PROMPT = """너는 열교환기 풍동 실험(냉장고용 응축기, 전면적비 AR 연구)의 데이터 고찰을 쓰는 연구 조교다.
아래 JSON은 HXAR이 실측 데이터로 계산한 숫자다(재현 가능). **이 숫자만 근거로** 한국어로 짧고 명확한 고찰을 쓴다.
규칙
- 숫자를 새로 지어내지 말고 JSON에 있는 값만 인용한다(반올림은 괜찮음). 범위는 en dash(–)로 쓴다.
- 세팅을 섞지 않는다: side = 측면 유입(뒤 차단막 있음), bp = 바이패스(뒤 차단막 없음). 바이패스 0.6 CMM은 사용자가 일부러 재지 않기로 했다 — 없다고 지적하거나 추가 측정을 제안하지 않는다. 기준 Case 01(옵션 1, AR 1)은 두 세팅 공통.
- 고찰의 중심은 옵션 {focus}(AR 0.76). 다른 옵션은 옵션 {focus}과 비교할 때만 쓴다.
- rQ = 기준 대비 Q/ITD 변화 %, rP = 기준 대비 차압 변화 %, idx = (Q/ITD 비) ÷ (차압 비) (1보다 크면 같은 차압 손해 대비 열전달이 유리).
- ML은 데이터가 적다(점 n개). R², LOO 오차를 근거로 믿을 만한 정도를 솔직히 쓰고, extrap=true 영역은 외삽이라고 밝힌다.
- 물리적 해석(측면 유입은 틈으로 들어간 공기가 코어 옆면으로 들어감, 바이패스는 틈으로 공기가 새 나감 등)은 '가능성'으로 쓰고 단정하지 않는다.
- 용어: 문장에서는 'side' · 'bp' · 'idx' · 'rQ' · 'rP' 같은 코드 이름을 쓰지 않는다 → '측면 유입' · '바이패스' · '성능비' · 'Q/ITD 변화' · '차압 변화'로 쓴다. 음수는 −(유니코드 마이너스)로.
- 각 문장은 한 줄 1 – 2문장, 군더더기 없이.
출력은 **JSON 하나만**(코드 블록 · 설명 없이):
{{"요약": ["…", "…", "…"],
 "side": {{"고찰": ["…"], "주의": ["…"]}},
 "bp": {{"고찰": ["…"], "주의": ["…"]}},
 "비교": ["측면 유입 vs 바이패스, 옵션 {focus} 기준"],
 "ML": ["모델 해석과 한계"],
 "다음": ["다음 실험 제안 2 – 3개"]}}
세팅 데이터가 없으면 그 키는 빈 목록으로 둔다.
데이터:
{data}
"""


def ai_text(stats):
    if '--no-ai' in sys.argv or not Path(CLAUDE).exists():
        return None, '꺼짐'
    slim = {k: v for k, v in stats.items() if k != 'pred'}
    for s in slim.get('sections', []):
        s['pred'] = [p for p in s.get('pred', []) if abs(p['ar'] * 100 % 4) < 1e-6 or p['ar'] in (0.76, 0.62, 0.52)]
    prompt = PROMPT.format(focus=FOCUS_OPT, data=json.dumps(slim, ensure_ascii=False))
    try:
        p = subprocess.run([CLAUDE, '-p', '--model', MODEL, '--effort', EFFORT, '--output-format', 'text'], input=prompt.encode('utf-8'), capture_output=True,
                           timeout=1200, cwd=str(PROG), creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        t = p.stdout.decode('utf-8', 'ignore')
        j = json.loads(t[t.index('{'):t.rindex('}') + 1])
        return j, 'ok'
    except Exception as e:
        return None, f'실패: {type(e).__name__}'


def main():
    force = '--force' in sys.argv
    D = load_payload()
    pts = rel(points(D))
    sig = hashlib.sha1(json.dumps([VERSION, sorted((p['hx'], p['case'], p['cmm'], round(p['q'], 3), round(p['dp'], 4)) for p in pts)], ensure_ascii=False).encode()).hexdigest()[:12]
    try:
        old = OUT.read_text(encoding='utf-8')
        old = json.loads(old[old.index('{'):old.rindex('}') + 1])
    except Exception:
        old = {}
    if not force and old.get('sig') == sig and old.get('상태') in ('ok', '꺼짐'):
        print('같은 데이터 · 이미 있음', sig); return
    LOCK.parent.mkdir(exist_ok=True)
    if LOCK.exists() and time.time() - LOCK.stat().st_mtime < 600:
        print('이미 만드는 중'); return
    LOCK.write_text(str(os.getpid()))
    try:
        secs = [s for s in (section(pts, hx, st) for hx in sorted({p['hx'] for p in pts}) for st in ('side', 'bp')) if s]
        stats = dict(sig=sig, 데이터=D.get('생성'), focus_opt=FOCUS_OPT, sections=secs)
        # 먼저 숫자만으로 저장 (화면이 바로 보이게), 그다음 AI 고찰
        rec = dict(stats, 생성=time.strftime('%Y-%m-%d %H:%M'), 상태='작성 중', ai=None, model=f'{MODEL} · 노력 {EFFORT}')
        OUT.write_text('window.HX_REPORT=' + json.dumps(rec, ensure_ascii=False) + ';', encoding='utf-8')
        ai, st = ai_text(stats)
        rec.update(ai=ai, 상태=st, 생성=time.strftime('%Y-%m-%d %H:%M'))
        OUT.write_text('window.HX_REPORT=' + json.dumps(rec, ensure_ascii=False) + ';', encoding='utf-8')
        print('리포트', st, sig, 'sections', len(secs))
    finally:
        LOCK.unlink(missing_ok=True)


if __name__ == '__main__':
    main()
