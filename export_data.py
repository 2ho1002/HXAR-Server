"""열교환기 실험 분석 화면용 데이터 저장.

실험 데이터 파일 폴더의 *_1cy.xlsx를 읽어 HXAR_Launch/hx_data.js 한 파일에 저장한다.
화면(열교환기 실험 분석.html)은 이 파일만 읽으므로 서버가 필요 없다.
한 번 읽은 파일은 .hx_cache.json에 (크기, 수정 시각) 기준으로 기억해 다시 읽지 않는다.

사용:  python -X utf8 export_data.py            (기본: 이 폴더의 상위 = 실험 데이터 파일)
       python -X utf8 export_data.py --open     (저장 후 화면 열기, HXAR.bat이 쓰는 방식)
       python -X utf8 export_data.py --examples  (화면에 예시 케이스를 기본으로 켬)
"""
import argparse
import datetime as dt
import json
import os
import re
import statistics as st
import sys
from pathlib import Path

import openpyxl

PROG_DIR = Path(__file__).resolve().parent
DATA_DIR = Path(_d.read_text(encoding='utf-8').strip()) if (_d := PROG_DIR / 'data_dir.txt').is_file() else PROG_DIR.parent   # 데이터 폴더: data_dir.txt에 적힌 곳 (프로그램을 옮긴 뒤 11-19), 없으면 상위 폴더
OUT = PROG_DIR / 'hx_data.js'
CACHE = PROG_DIR / '.hx_cache.json'
VERSION = 3  # 읽는 방식이 바뀌면 올려서 캐시를 버린다 (2: 비고, 3: 실험명)

RAWCOLS = ['Vdot(m3/s)', 'CMM(m3/min)', 'rho_a(kg/m3)', 'Cp_a(J/kgK)', 'mdot(kg/s)', 'flow_raw', 'Cp_w(J/kgK)',
           'Patm(hPa)', 'RH(%)', 'Fan_MOUT(%)', 'HX_dP_raw(Pa)', 'HX_dP_offset(Pa)', 'HX_dP_corrected']


def num(v):
    return v if isinstance(v, (int, float)) and not isinstance(v, bool) else None


def read_run(p):
    """1cy 파일 하나 → 화면에 쓰는 값(평균, 출처 칸 값, 60점 기록)."""
    wb = openpyxl.load_workbook(p, read_only=True, data_only=True)
    try:
        info = {r[0]: r[1] for r in wb['실험정보'].iter_rows(max_col=2, values_only=True) if r and r[0]}
        rows = list(wb['raw data'].iter_rows(values_only=True))
        s = list(wb['요약'].iter_rows(values_only=True)) if '요약' in wb.sheetnames else []
    finally:
        wb.close()
    his = [i for i, r in enumerate(rows) if r and r[0] == 'Timestamp']
    if not his or len(s) < 2 or not str(s[1][0]).startswith('#'):
        return None  # 기록 0행 또는 요약 없음
    H = list(rows[his[0]])
    data = [r for r in rows[his[0] + 1:] if r and str(r[0])[:2] == '20']
    if not data:
        return None
    seg = dict(zip(s[0], s[1]))

    def col(name):
        if name not in H:
            return []
        j = H.index(name)
        return [r[j] for r in data if num(r[j]) is not None]

    raw = {k: (st.mean(col(k)) if col(k) else None) for k in RAWCOLS}
    dp, cmm = col('HX_dP_corrected'), col('CMM(m3/min)')
    period = float(str(info.get('취득 주기', '1')).split()[0] or 1)
    step = max(1, len(data) // 60)
    ix = {k: H.index(k) for k in ('Q_air(W)', 'Q_fluid(W)', 'HX_dP_corrected', 'CMM(m3/min)', 'EnergyBalance(%)')}
    trace = [[round(i * period), round(data[i][ix['Q_air(W)']], 2), round(abs(data[i][ix['Q_fluid(W)']]), 2),
              round(data[i][ix['HX_dP_corrected']], 3), round(data[i][ix['CMM(m3/min)']], 4),
              round(data[i][ix['EnergyBalance(%)']], 2)] for i in range(0, len(data), step)]
    return dict(
        HXinfo=info.get('열교환기 종류'), 비고=info.get('비고'), 실험명=info.get('실험명'), run_id=info.get('run_id'), 파일=p.name, 시작=str(info.get('기록 시작')),
        실험자=info.get('실험자'), 목표CMM=info.get('풍속 (CMM)'), 목표T=info.get('입구 공기 온도 (°C)'),
        목표LPM=info.get('물 유량 (LPM)'), N=seg.get('N'), 구간초=seg.get('지속(s)'),
        Q_air=seg['Q_air_avg(W)'], Q_air_sd=seg.get('Q_air_std(W)'), Q_w=abs(seg['Q_fluid_avg(W)']),
        Q_w_sd=seg.get('Q_fluid_std(W)'), T_ai=seg['Tin_air_avg(C)'], T_ao=seg['Tout_air_avg(C)'],
        T_wi=seg['Tfluid_in_avg(C)'], T_wo=seg['Tfluid_out_avg(C)'], dP=seg['HXdp_avg'],
        EB=seg['EnergyBalance_avg(%)'], uni_pre=seg.get('Pre_Uni_avg(%)'), uni_post=seg.get('Post_Uni_avg(%)'),
        Vdot=raw['Vdot(m3/s)'], CMM=raw['CMM(m3/min)'], rho_a=raw['rho_a(kg/m3)'], cp_a=raw['Cp_a(J/kgK)'],
        mdot=raw['mdot(kg/s)'], LPM=raw['flow_raw'], cp_w=raw['Cp_w(J/kgK)'], Patm=raw['Patm(hPa)'],
        RH=raw['RH(%)'], fan=raw['Fan_MOUT(%)'], dP_raw=raw['HX_dP_raw(Pa)'], dP_off=raw['HX_dP_offset(Pa)'],
        dP_sd=st.pstdev(dp) if len(dp) > 1 else 0, CMM_sd=st.pstdev(cmm) if len(cmm) > 1 else 0, trace=trace)


OUT_NAME = '실험목록.xlsx'
DROP_ARCHIVE = '_받은 원본'
INCOMPLETE = '_미완료 (기록 0행)'
CASE_RE = re.compile(r'^Case(\d+)_AR([0-9.]+)(?:_옵션\s*(\d+))?')   # 케이스 폴더: Case02_AR0.76_옵션2 (…)
STD_RE = re.compile(r'^Case\d+_AR[0-9.]+_[0-9.]+CMM')               # 정리된 파일: Case02_AR0.76_1.0CMM_1cy.xlsx
ATT_RE = re.compile(r'^(바이패스\s*)?(\d+)번째 시도')   # '바이패스 n번째 시도' 폴더는 시도 100+n (바이패스)                               # 두 번째 시도부터: <케이스>\2번째 시도\<풍량>\
KNUM = {'첫': 1, '한': 1, '두': 2, '세': 3, '네': 4, '다섯': 5, '여섯': 6, '일곱': 7, '여덟': 8, '아홉': 9, '열': 10}


def memo_attempt(memo):
    """비고의 'n번째 시도' (2번째 시도 · 두번째 시도 · 2차 시도 · 시도 2). 없으면 1."""
    t = str(memo or '')
    m = re.search(r'(\d+)\s*(?:번\s*째|차)\s*시도', t) or re.search(r'시도\s*(\d+)', t)
    if m:
        return max(1, int(m.group(1)))
    m = re.search(r'(첫|한|두|세|네|다섯|여섯|일곱|여덟|아홉|열)\s*번\s*째\s*시도', t)
    return KNUM[m.group(1)] if m else 1


def memo_option(memo):
    """비고의 '옵션 n' → n. 없으면 None."""
    m = re.search(r'옵션\s*(\d+)', str(memo or ''))
    if not m:   # 비고에 'Case03' · 'case 3'만 적은 경우 (11-13): 케이스 번호 = 옵션 번호
        m = re.search(r'case\s*0*(\d+)', str(memo or ''), re.I)
    return int(m.group(1)) if m else None


def att_dir(n):
    return f'{n}번째 시도'


REF_DIR = '냉매측'   # 냉매측(R-600a) 시료 DB 폴더. 물측 HX · 드롭 폴더로 보지 않는다 (2026-11-16)
AIR_DIR = '공기측'   # 물-공기 시료 DB(26 상반기) 공기측 폴더. 물측 HX · 드롭 폴더로 보지 않는다 (2026-11-18)
SET_DIRS = ('측면유입', '바이패스')   # <HX>\<세팅>\<케이스>\… (11-11). 세팅 폴더가 없는 옛 구조도 읽는다


def case_dirs(hx_path):
    """HX 폴더 안 케이스 폴더 → (세팅 이름 또는 None, 경로)."""
    hx_path = Path(hx_path)
    for x in (sorted(hx_path.iterdir()) if hx_path.is_dir() else []):
        if x.is_dir() and x.name in SET_DIRS:
            for y in sorted(x.iterdir()):
                if y.is_dir():
                    yield x.name, y
        elif x.is_dir():
            yield None, x


def layout(rel):
    """데이터 폴더 기준 상대 경로 → (HX 폴더, 케이스 폴더, 시도, 하위 폴더). 정리된 위치가 아니면 None.
    <HX>\\<케이스>\\<풍량 · _미완료>\\파일                 1번째 시도
    <HX>\\<케이스>\\<n번째 시도>\\<풍량 · _미완료>\\파일   n번째 시도 (비고에 적힌 대로)"""
    t = Path(rel).parts
    bp = len(t) >= 2 and t[1] == '바이패스'
    if len(t) >= 2 and t[1] in SET_DIRS:
        t = (t[0],) + t[2:]
    lay = _layout(t)
    return (lay[0], lay[1], lay[2] + 100 if bp and lay[2] < 100 else lay[2], lay[3]) if lay else None


def _layout(t):
    if len(t) == 4:
        return t[0], t[1], 1, t[2]
    if len(t) == 5 and ATT_RE.match(t[2]):
        m = ATT_RE.match(t[2])
        return t[0], t[1], int(m.group(2)) + (100 if m.group(1) else 0), t[3]
    return None


def hx_map():
    """HX 이름 → 폴더 이름 (options.json의 '폴더'). MCU460 → MCU460, Wire & Tube → Wire and Tube."""
    try:
        return dict(json.loads((PROG_DIR / 'options.json').read_text(encoding='utf-8')).get('폴더', {}))
    except Exception:
        return {}


def hx_dir(hx):
    return hx_map().get(hx, hx)


def hx_of_dir(name):
    return next((k for k, v in hx_map().items() if v == name), name)


def hx_dirs(data_dir):
    """HX 폴더 이름: options.json의 '폴더' + cases.json의 HX + 안에 Case 폴더가 있는 폴더."""
    data_dir = Path(data_dir)
    names = set(hx_map().values())
    try:
        names |= {hx_dir(c['HX']) for c in json.loads((data_dir / 'cases.json').read_text(encoding='utf-8')).values()}
    except Exception:
        pass
    for d in data_dir.iterdir():
        if d.is_dir() and not d.name.startswith('_') and d.resolve() != PROG_DIR and d.name not in (REF_DIR, AIR_DIR) and \
                any(CASE_RE.match(x.name) for _, x in case_dirs(d)):
            names.add(d.name)
    return names


def drop_files(data_dir, hints=False):
    """정리 안 된 엑셀.
    - 데이터 폴더 맨 위, 또는 HX · 프로그램 · _ 폴더가 아닌 폴더 안          → 힌트 없음
    - HX 폴더(MCU460 · Wire and Tube) 바로 아래나 케이스가 아닌 하위 폴더   → 힌트 HX
    - 케이스 폴더 안인데 표준 이름 · 위치(<케이스>\\<풍량>\\Case…)가 아님  → 힌트 HX + 케이스 폴더
    hints=True면 (경로, 힌트) 목록."""
    data_dir = Path(data_dir)
    hxs = hx_dirs(data_dir)
    out = [(p, {}) for p in data_dir.glob('*.xlsx') if p.name != OUT_NAME]
    for d in data_dir.iterdir():
        if not d.is_dir() or d.name.startswith('_') or d.resolve() == PROG_DIR or d.name in (REF_DIR, AIR_DIR):
            continue   # 냉매측\ 은 ar_manager.ref_auto가 따로 본다
        if d.name not in hxs:
            out += [(p, {}) for p in d.rglob('*.xlsx')]
            continue
        hx = hx_of_dir(d.name)
        for p in d.rglob('*.xlsx'):
            rel = p.relative_to(d).parts
            if len(rel) > 1 and rel[0] in SET_DIRS:
                rel = rel[1:]
            if any(x.startswith('_') and x != INCOMPLETE for x in rel[:-1]):
                continue
            case_dir = rel[0] if len(rel) > 1 and CASE_RE.match(rel[0]) else None
            if case_dir and STD_RE.match(p.name) and (len(rel) == 3 or len(rel) == 4 and ATT_RE.match(rel[1])):
                continue  # 정리된 파일 (n번째 시도 폴더 포함)
            out.append((p, dict(HX=hx, 케이스폴더=case_dir, 풍량폴더=rel[1] if case_dir and len(rel) == 3 else None)))
    out = sorted((x for x in out if not x[0].name.startswith('~$')), key=lambda x: x[0])
    return out if hints else [p for p, _ in out]


def is_wtm(p):
    """Wind Tunnel Monitor 엑셀처럼 보이는지 (시트 이름만 확인)."""
    import zipfile
    try:
        with zipfile.ZipFile(p) as z:
            wb = z.read('xl/workbook.xml').decode('utf-8', 'ignore')
        return '실험정보' in wb and 'raw data' in wb
    except Exception:
        return False


def _num0(v):
    try:
        return float(str(v).split()[0])
    except Exception:
        return None


def side_of(p, info=None):
    """측 판정 (냉매측_설계.md 2절) → ('w' | 'r' | '?', 근거).
    위에서부터: 1) 정보 시트에 냉매 이름 · 냉매 유량 항목  2) 데이터 열에 냉매 압력 · 질량유량 열이 있고 물 유량 열이 비었음
    3) 파일 이름에 R600a · 냉매 · _Tc<숫자> · _G<숫자>  4) 그 밖 → 물.
    냉매 근거와 물 근거(물 유량 값)가 같이 있으면 '?'(확인 필요). 열 이름 후보는 ref_columns.json.
    info: 이미 읽은 Wind Tunnel Monitor 실험정보(있으면). 물 유량이 적힌 풍동 파일은 파일을 다시 열지 않는다."""
    p = Path(p)
    try:
        import ref_calc
        cols = ref_calc.load_cols(PROG_DIR)
    except Exception:
        return 'w', '냉매측 모듈 없음'
    if not cols:
        return 'w', '대응표 없음'
    rx = (cols.get('판정') or {}).get('파일이름') or []
    by_name = next((x for x in rx if re.search(x, p.stem, re.I)), None)
    lpm = _num0((info or {}).get('물 유량 (LPM)'))
    w_info = lpm is not None and lpm > 0
    rkeys = ref_calc.cands(cols, '냉매이름') + ref_calc.cands(cols, '냉매유량')
    if info is not None and w_info and not by_name and not any(ref_calc._n(k) in rkeys for k in info):
        return 'w', '풍동 파일 · 물 유량 있음'
    try:
        book = ref_calc.read_book(p, cols, max_rows=400)
    except Exception as e:
        return ('r', f'파일 이름 ({by_name})') if by_name else ('w', f'읽기 실패 ({type(e).__name__})')
    r1 = ref_calc.has_info_key(book, cols, '냉매이름') or ref_calc.has_info_key(book, cols, '냉매유량')
    wv = ref_calc.col_values(book, cols, '물유량')
    w_col = bool(wv) and any(abs(v) > 1e-6 for v in wv)
    rcol = ref_calc.col_index(book, cols, 'm_r') is not None and \
        (ref_calc.col_index(book, cols, 'P_in') is not None or ref_calc.col_index(book, cols, 'P_out') is not None)
    why = '정보 시트 냉매 항목' if r1 else '냉매 압력 · 질량유량 열' if rcol else f'파일 이름 ({by_name})' if by_name else ''
    if not why:
        return 'w', '냉매 근거 없음'
    if w_col or w_info:
        return '?', why + ' + 물 유량 값 있음'
    return 'r', why


def export(data_dir=DATA_DIR, out=OUT, examples=False, log=print):
    data_dir = Path(data_dir)
    cases = json.loads((data_dir / 'cases.json').read_text(encoding='utf-8')) if (data_dir / 'cases.json').exists() else {}
    by_folder = {(c['HX'], c['폴더']): (no, c) for no, c in cases.items()}
    try:
        cache = json.loads(CACHE.read_text(encoding='utf-8'))
        if cache.get('v') != VERSION:
            cache = {}
    except Exception:
        cache = {}
    files = cache.setdefault('files', {})
    runs, seen, n_read = [], set(), 0
    hxs, drops = hx_dirs(data_dir), set(drop_files(data_dir))
    for p in sorted([*data_dir.glob('*/*/*/*_1cy.xlsx'), *data_dir.glob('*/*/*/*/*_1cy.xlsx'), *data_dir.glob('*/*/*/*/*/*_1cy.xlsx')]):
        rel = p.relative_to(data_dir)
        lay = layout(rel)
        if not lay or lay[0] not in hxs or lay[3].startswith('_') or p.name.startswith('~$') or p in drops:
            continue
        key = str(rel)
        stt = p.stat()
        sig = [stt.st_size, int(stt.st_mtime)]
        seen.add(key)
        if files.get(key, {}).get('sig') != sig:
            files[key] = {'sig': sig, 'run': read_run(p)}
            n_read += 1
        r = files[key]['run']
        if not r:
            continue
        hx = hx_of_dir(lay[0])
        no, c = by_folder.get((hx, lay[1]), (None, {}))
        runs.append(dict(r, HX=hx, 케이스=c.get('케이스', '미등록 ' + lay[1]), no=no,
                         AR=c.get('AR'), 옵션=c.get('옵션', ''), 폴더=str(rel.parent), 시도=lay[2]))
    for k in [k for k in files if k not in seen]:
        del files[k]
    cache['v'] = VERSION
    CACHE.write_text(json.dumps(cache, ensure_ascii=False), encoding='utf-8')
    # 같은 케이스를 다시 잰 경우(비고 'n번째 시도'): 풍량이 다 찍힌 마지막 시도를 케이스 전체에 쓴다.
    # 진행 중(풍량이 덜 찍힌) 시도는 새로고침해도 자동으로 쓰지 않는다. 기본이 아닌 시도의 run은 시도runs로 넘겨 화면에서 고를 수 있게 한다.
    # 세팅: 같은 옵션 · AR에서 뒤 차단막을 뺀 측정(바이패스). cases.json 케이스의 '바이패스시도'에 든 시도를
    # '<케이스> 바이패스' 케이스(no '<번호>B', 세팅 '바이패스')로 따로 본다. 바이패스 안의 시도 번호는 1부터 다시 센다.
    # 비고에 '바이패스'가 적힌 run도 바이패스다 (폴더는 비고의 'n번째 시도'를 따라 측면 유입 시도 폴더에 섞여 들어올 수 있음).
    # 바이패스 시도 번호는 폴더 시도별 묶음을 처음 기록 시각 순으로 1부터 센다.
    def is_bp(r):   # 측면 유입이 적혀 있으면 측면 유입. 아니면 비고 · 실험명(=원래 파일명) · 원래 파일명에 '바이패스'가 있거나 바이패스시도
        c = cases.get(r.get('no')) or {}
        t = ' '.join(str(x or '') for x in (r.get('비고'), r.get('실험명'), (c.get('원본파일') or {}).get(r.get('파일'), ''))).replace(' ', '')
        if '측면유입' in t:
            return False
        return '바이패스' in t or r.get('run_id') in (c.get('바이패스run') or []) or r['시도'] in [int(x) for x in (c.get('바이패스시도') or [])]
    try:   # options.json '바이패스_시작' 이후 기록은 모두 바이패스 (사용자 11-11: 지금 찍는 건 다 바이패스)
        bp_since = json.loads((PROG_DIR / 'options.json').read_text(encoding='utf-8')).get('바이패스_시작') or '9999'
    except Exception:
        bp_since = '9999'
    try:   # options.json '제외run': 사용자가 지운 run (예: EB가 비정상인 측정)
        excl = set(json.loads((PROG_DIR / 'options.json').read_text(encoding='utf-8')).get('제외run') or [])
    except Exception:
        excl = set()
    runs = [r for r in runs if r.get('run_id') not in excl]
    bp = [r for r in runs if is_bp(r) or r['시도'] >= 100 or str(r.get('시작') or '') >= bp_since]   # 바이패스_시작 이후는 무조건 바이패스 (측면 유입은 건드리지 않음)
    first = {}
    for r in bp:
        k = (r['HX'], r['no'], r['시도'])
        first[k] = min(first.get(k, '9'), str(r.get('시작') or ''))
    for r in bp:
        c = cases.get(r['no']) or {}
        order = sorted((v, k[2]) for k, v in first.items() if k[:2] == (r['HX'], r['no']))
        r.update(케이스=c['케이스'] + ' 바이패스', no=f"{r['no']}B", 세팅='바이패스', 원래시도=r['시도'],
                 시도=[n for _, n in order].index(r['시도']) + 1)
    att = {}
    for r in runs:
        att.setdefault((r['HX'], r['케이스']), {}).setdefault(r['시도'], set()).add(r.get('목표CMM'))
    pick = {}
    for k, a in att.items():
        need = len(set().union(*a.values()))
        done = [n for n, cm in a.items() if len(cm) >= need]
        pick[k] = max(done) if done else max(a)
    old = [r for r in runs if r['시도'] != pick[(r['HX'], r['케이스'])]]
    runs = [r for r in runs if r['시도'] == pick[(r['HX'], r['케이스'])]]
    try:
        options = json.loads((PROG_DIR / 'options.json').read_text(encoding='utf-8'))['options']
    except Exception:
        options = [dict(no=1, AR=1.0, c_mm=0, 근거='기존 세팅')]
    try:  # 성능지표(j · f · HTRD)용 형상값. 스펙시트 사본 (hx_geometry.json)
        geom = json.loads((PROG_DIR / 'hx_geometry.json').read_text(encoding='utf-8'))
    except Exception:
        geom = {}
    payload = dict(생성=dt.datetime.now().strftime('%Y-%m-%d %H:%M'), examples=examples, options=options,
                   geom=geom.get('형상', {}), geom_src=geom.get('출처', ''),
                   cases=[dict(no=no, **c) for no, c in sorted(cases.items(), key=lambda x: int(x[0]))
                          if any(r.get('no') == no for r in runs)] +
                         [dict(c, no=f'{no}B', 케이스=c['케이스'] + ' 바이패스', 세팅='바이패스', 기준=False)
                          for no, c in sorted(cases.items(), key=lambda x: int(x[0])) if any(r.get('no') == f'{no}B' for r in runs)],
                   runs=runs,  # 데이터가 있는 케이스만. 바이패스 케이스는 뒤에
                   대기=[str(p.relative_to(data_dir)) for p in drop_files(data_dir) if is_wtm(p)][:50],
                   이전시도=[dict(HX=r['HX'], 케이스=r['케이스'], 목표CMM=r.get('목표CMM'), 시도=r['시도'],
                                 run_id=r.get('run_id'), 폴더=r['폴더']) for r in old],
                   시도runs=old)  # 기본이 아닌 시도의 run 전체 (화면 카드에서 시도를 고를 때 씀)
    try:   # 냉매측: refs · ref_runs 키로 따로 (물측 키는 그대로, 맨 뒤에 붙음). 실패해도 물측은 저장한다
        import ref_calc
        payload['refs'], payload['ref_runs'] = ref_calc.export_refs(data_dir, PROG_DIR, log)
        payload['ref_limits'] = ref_calc.load_limits(PROG_DIR)   # 목표 대비 허용 범위 (ref_limits.json)
    except Exception as e:
        payload['refs'], payload['ref_runs'], payload['ref_limits'] = dict(오류=f'{type(e).__name__}: {e}'), [], {}
    try:   # 공기측 (물-공기 시료 DB 26 상반기): airs · air_runs 키로 따로. 실패해도 나머지는 저장한다
        import air_calc
        payload['airs'], payload['air_runs'] = air_calc.export_air(data_dir, PROG_DIR, log)
    except Exception as e:
        payload['airs'], payload['air_runs'] = dict(오류=f'{type(e).__name__}: {e}'), []
    js = json.dumps(payload, ensure_ascii=False, separators=(',', ':')).replace('</', '<\\/')
    tmp = Path(out).with_suffix('.tmp')
    tmp.write_text('// 자동 생성: export_data.py. 직접 고치지 마세요.\nwindow.HX_DATA = ' + js + ';\n', encoding='utf-8')
    tmp.replace(out)
    log(f'hx_data.js 저장: 케이스 {len(payload["cases"])}개, run {len(runs)}개 (새로 읽은 파일 {n_read}개)')
    return payload


if __name__ == '__main__':
    if sys.stdout:
        try:
            sys.stdout.reconfigure(encoding='utf-8')
        except Exception:
            pass
    ap = argparse.ArgumentParser()
    ap.add_argument('--data', default=str(DATA_DIR))
    ap.add_argument('--out', default=str(OUT))
    ap.add_argument('--examples', action='store_true')
    ap.add_argument('--open', action='store_true', help='저장한 뒤 화면을 브라우저로 연다')
    a = ap.parse_args()
    try:
        export(a.data, a.out, a.examples)
    finally:
        if a.open:
            os.startfile(str(PROG_DIR / '열교환기 실험 분석.html'))
