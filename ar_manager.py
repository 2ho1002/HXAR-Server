"""MCU AR 실험 관리 프로그램.

하는 일
  1. 카카오워크 다운로드 폴더에서 아직 안 가져온 풍동 실험 엑셀(Wind Tunnel Monitor 출력)을 찾는다.
  2. 고른 run을 케이스(Case 01 – …, AR · 옵션)에 배정해 '실험 데이터 정리' 폴더로 복사한다(SHA-256 확인, 원본은 그대로 둔다).
  3. 실험목록.xlsx(케이스 목록 · AR 비교 · 측정 요약 · 파일 목록 · 그래프)를 다시 만든다.

실행
  더블클릭: 실행.bat               (브라우저에 대시보드가 열린다. 검은 창을 닫으면 꺼진다)
  명령줄  : python -X utf8 ar_manager.py scan | analyze | import <run번호…> --case 2 [--ar 0.8 --option "옵션 1" --memo …]

폴더 구조 (이 파일이 있는 프로그램 폴더(HXAR_Launch)의 상위 = 데이터 폴더)
  <데이터 폴더>\\cases.json                       케이스 등록부
  <데이터 폴더>\\<HX>\\<케이스 폴더>\\<풍량> CMM\\*.xlsx
  <데이터 폴더>\\<HX>\\<케이스 폴더>\\_미완료 (기록 0행)\\*.xlsx

파일 이름 (가져올 때 이렇게 바꾼다. 원래 이름은 cases.json의 '원본파일'에 남는다)
  Case01_AR1_0.6CMM_1cy.xlsx        분석용 (사이클 구간)
  Case01_AR1_0.6CMM_세션파일.xlsx   전체 기록
  Case01_AR1_0.6CMM_재측정2_1cy.xlsx  같은 풍량을 다시 찍은 경우
  Case01_AR1_1.2CMM_미완료_run934.xlsx  기록 0행
  <데이터 폴더>\\실험목록.xlsx                     자동 생성 (이전 판은 HXAR_Launch\\_이전 목록\\ 에 보관)
"""
import argparse
import datetime as dt
import hashlib
import json
import os
import shutil
import statistics as st
import sys
import time
from pathlib import Path

import openpyxl
from openpyxl.chart import Reference, ScatterChart, Series
from openpyxl.chart.marker import Marker
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

PROG_DIR = Path(__file__).resolve().parent
DATA_DIR = Path(_d.read_text(encoding='utf-8').strip()) if (_d := PROG_DIR / 'data_dir.txt').is_file() else PROG_DIR.parent   # 데이터 폴더: data_dir.txt에 적힌 곳 (프로그램을 옮긴 뒤 11-19), 없으면 상위 폴더
CONFIG = PROG_DIR / 'config.json'
DEFAULT_INBOX = r'C:\Users\Hocheon\Desktop\HVAC\연구실\이상유동 연구실\99. 카카오워크 다운로드 파일'
INCOMPLETE = '_미완료 (기록 0행)'
OUT_NAME = '실험목록.xlsx'
ONEDRIVE_DEFAULT = r'C:\Users\Hocheon\OneDrive\as_test_drive'   # options.json 'OneDrive'로 바꿀 수 있음
ONEDRIVE_IN = 'OneDrive 수신'                                    # 데이터 폴더 안, 복사해 온 원본이 잠깐 머무는 곳
ONEDRIVE_SETTLE = 60                                             # 초. 이보다 최근에 바뀐 파일은 아직 쓰는 중으로 보고 다음에


# ───────────────────────── 설정 · 케이스 등록부 ─────────────────────────
def load_config():
    cfg = {'inbox': DEFAULT_INBOX}
    if CONFIG.exists():
        cfg.update(json.loads(CONFIG.read_text(encoding='utf-8')))
    return cfg


def save_config(cfg):
    CONFIG.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding='utf-8')


def cases_path(data_dir):
    return Path(data_dir) / 'cases.json'


def load_cases(data_dir):
    p = cases_path(data_dir)
    if not p.exists():
        return {}
    return {int(k): v for k, v in json.loads(p.read_text(encoding='utf-8')).items()}


def save_cases(data_dir, cases):
    cases_path(data_dir).write_text(
        json.dumps({str(k): v for k, v in sorted(cases.items())}, ensure_ascii=False, indent=2), encoding='utf-8')


def fmt_num(x):
    return f'{float(x):g}'


def case_label(no):
    return f'Case {no % 100:02d}'


def case_key(hx, n):
    """cases.json 키: MCU460 = 번호, Wire & Tube = 100 + 번호 (options.json '폴더' 순서)."""
    from export_data import hx_map
    keys = list(hx_map())
    return int(n) + 100 * (keys.index(hx) if hx in keys else len(keys))


def norm_hx(v):
    """실험정보 '열교환기 종류' 값 → HX 이름."""
    from export_data import hx_map, hx_of_dir
    v = str(v or '').strip()
    if not v or v in hx_map():
        return v or None
    if hx_of_dir(v) != v:
        return hx_of_dir(v)
    low = v.lower()
    return next((k for k in hx_map() if k.split()[0].lower() in low), v)


# ───────────────────────── 엑셀 한 개 읽기 ─────────────────────────
_CACHE = {}


def cached(kind, path, fn):
    """파일 크기 · 수정시각이 같으면 이전 결과를 다시 쓴다."""
    st_ = os.stat(path)
    k = (kind, str(path), st_.st_size, st_.st_mtime_ns)
    if k not in _CACHE:
        _CACHE[k] = fn(path)
    return _CACHE[k]


def sha256(path):
    return cached('sha', path, _sha256)


def _sha256(path):
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        for chunk in iter(lambda: f.read(1 << 20), b''):
            h.update(chunk)
    return h.hexdigest()


def read_info(path):
    return cached('info', path, _read_info)


def _read_info(path):
    """Wind Tunnel Monitor 파일이면 실험정보 dict, 아니면 None."""
    try:
        wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
    except Exception:
        return None
    try:
        if '실험정보' not in wb.sheetnames or 'raw data' not in wb.sheetnames:
            return None
        info = {r[0]: r[1] for r in wb['실험정보'].iter_rows(max_col=2, values_only=True) if r and r[0]}
        if 'Wind Tunnel Monitor' not in str(info.get('버전', '')):
            return None
        return info
    finally:
        wb.close()


def read_run(path):
    return dict(cached('run', path, _read_run))


def _read_run(path):
    """요약 시트 첫 구간 + raw data 평균 몇 개."""
    wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
    try:
        info = {r[0]: r[1] for r in wb['실험정보'].iter_rows(max_col=2, values_only=True) if r and r[0]}
        rows = list(wb['raw data'].iter_rows(values_only=True))
        his = [i for i, r in enumerate(rows) if r and r[0] == 'Timestamp']
        H = rows[his[0]] if his else ()
        data = [r for r in rows[his[0] + 1:] if r and r[0]] if his else []

        def mean(col):
            if col not in H:
                return None
            j = H.index(col)
            v = [r[j] for r in data if isinstance(r[j], (int, float))]
            return st.mean(v) if v else None
        seg = {}
        if '요약' in wb.sheetnames:
            s = list(wb['요약'].iter_rows(values_only=True))
            if len(s) > 1 and s[1] and str(s[1][0]).startswith('#'):
                seg = dict(zip(s[0], s[1]))
        rec = dict(info=info, 행수=len(data))
        if seg:
            rec.update(실측CMM=mean('CMM(m3/min)'), 실측LPM=mean('flow_raw'), Patm=mean('Patm(hPa)'), RH=mean('RH(%)'),
                       Tin_air=seg.get('Tin_air_avg(C)'), Tout_air=seg.get('Tout_air_avg(C)'),
                       Tw_in=seg.get('Tfluid_in_avg(C)'), Tw_out=seg.get('Tfluid_out_avg(C)'),
                       Q_air=seg.get('Q_air_avg(W)'), Q_w=abs(seg.get('Q_fluid_avg(W)') or 0), dP=seg.get('HXdp_avg'),
                       EB=seg.get('EnergyBalance_avg(%)'), 구간초=seg.get('지속(s)'))
            rec['Q_avg'] = (rec['Q_air'] + rec['Q_w']) / 2
            rec['ITD'] = rec['Tw_in'] - rec['Tin_air']
            rec['Q/ITD'] = rec['Q_avg'] / rec['ITD']
        return rec
    finally:
        wb.close()


def kind_of(name):
    if name.endswith('_1cy.xlsx'):
        return '1cy'
    if '세션파일' in name:
        return '세션'
    return '기타'


def cmm_dir(cmm):
    return f'{float(cmm):.1f} CMM'


def std_names(case_no, case, run, n=1):
    """run 하나의 파일들 → 새 이름. 바뀌는 건 풍량뿐이라 이름에 케이스 · AR · 풍량 · 종류만 넣는다."""
    head = f"Case{case_no:02d}_AR{fmt_num(case['AR'])}_{float(run['CMM']):.1f}CMM" + \
        (f"_{run['시도']}번째시도" if run.get('시도', 1) > 1 else '')
    if run['미완료']:
        rid = f"_run{run['run_id']}" if run.get('run_id') is not None else ''
        return [f"{head}_미완료{rid}" + (f'_{i}' if i else '') + '.xlsx' for i in range(len(run['files']))]
    tag = f'_재측정{n}' if n > 1 else ''
    out = []
    for f in run['files']:
        k = f['kind']
        out.append(f"{head}{tag}_{'1cy' if k == '1cy' else '세션파일' if k == '세션' else Path(f['name']).stem}.xlsx")
    return out


def place_run(case_no, case, run, dst_dir):
    """이미 같은 파일이 있으면 그 이름을, 없으면 비어 있는 이름(재측정 번호)을 고른다."""
    n = 1
    while True:
        names = std_names(case_no, case, run, n)
        clash = False
        for f, nm in zip(run['files'], names):
            d = dst_dir / nm
            if d.exists() and sha256(d) != f['sha']:
                clash = True
        if not clash or run['미완료']:
            return names
        n += 1


# ───────────────────────── 1. 새 파일 찾기 ─────────────────────────
def imported_state(data_dir):
    """데이터 폴더에 이미 있는 파일 해시와 run_id → 케이스 폴더."""
    from export_data import drop_files
    hs, rids = set(), {}
    drops = set(drop_files(data_dir))
    for p in Path(data_dir).rglob('*.xlsx'):
        if p.name.startswith('~$') or p.name == OUT_NAME or p.resolve().is_relative_to(PROG_DIR):  # 프로그램 폴더(이름이 바뀌어도) 제외
            continue
        if p in drops or p.relative_to(data_dir).parts[0].startswith('_'):  # 드롭 파일 · _받은 원본은 '가져온 것'이 아님
            continue
        if p.relative_to(data_dir).parts[0] == AIR_DIR:   # 공기측(26 상반기 시료 DB)은 물측 run 번호와 겹칠 수 있어 따로 (air_auto)
            continue
        hs.add(sha256(p))
        info = read_info(p)
        if info and info.get('run_id') is not None and p.relative_to(data_dir).parts[0] != '냉매측':
            t = p.relative_to(data_dir).parts
            rids[info['run_id']] = t[2] if len(t) > 2 and t[1] in ('측면유입', '바이패스') else t[1]
    return hs, rids


def scan_inbox(inbox, data_dir):
    """새 run 목록. run = run_id가 같은 파일 묶음(1cy + 세션파일). 기록 0행 파일은 따로 한 run."""
    if not inbox or not Path(inbox).is_dir():
        raise FileNotFoundError(f'받은 파일 폴더가 없습니다: {inbox!r}')
    done, known_rids = imported_state(data_dir)
    files = []
    hint = {}
    if Path(inbox).resolve() == Path(data_dir).resolve():  # 드롭 모드: 데이터 폴더에 바로 넣은 파일
        from export_data import drop_files
        pairs = drop_files(data_dir, hints=True)
        cand, hint = [x for x, _ in pairs], {x: h for x, h in pairs}
    else:
        cand = sorted(Path(inbox).glob('*.xlsx'))
    for p in cand:
        if p.name.startswith('~$'):
            continue
        info = read_info(p)
        if info is None:
            continue
        from export_data import side_of
        if side_of(p, info)[0] != 'w':   # 냉매측 · 애매 → ref_auto가 '확인 필요'로 남김 (2026-11-16)
            continue
        try:   # options.json '제외run'은 다시 가져오지 않는다
            if info.get('run_id') in set(json.loads((PROG_DIR / 'options.json').read_text(encoding='utf-8')).get('제외run') or []):
                continue
        except Exception:
            pass
        h = sha256(p)
        if h in done:
            continue
        rows = info.get('총 기록 행') or 0
        files.append(dict(path=str(p), name=p.name, sha=h, info=info, rows=rows, kind=kind_of(p.name), hint=hint.get(p, {})))
    groups = {}
    for f in files:
        rid = f['info'].get('run_id')
        key = ('run', rid) if rid is not None and f['rows'] else ('file', f['name'])
        groups.setdefault(key, []).append(f)
    runs = []
    from export_data import memo_attempt, memo_option
    for key, fs in groups.items():
        i = fs[0]['info']
        hs = [f['hint'] for f in fs]
        fhx = norm_hx(i.get('열교환기 종류'))
        cfs = {h.get('케이스폴더') for h in hs}
        runs.append(dict(
            파일HX=fhx, 케이스폴더=cfs.pop() if len(cfs) == 1 else None,
            풍량폴더=next((h.get('풍량폴더') for h in hs if h.get('풍량폴더')), None),
            run_id=i.get('run_id'), 시작=str(i.get('기록 시작') or ''), HX=next((h['HX'] for h in hs if h.get('HX')), fhx),
            CMM=i.get('풍속 (CMM)'), T=i.get('입구 공기 온도 (°C)'), W=i.get('물 유량 (LPM)'),
            행수=max(f['rows'] for f in fs), 실험자=i.get('실험자'), 미완료=all(not f['rows'] or f['info'].get('완료 구간 수') == 0 for f in fs),  # 기록 0행 또는 완료 사이클 0
            중복=known_rids.get(i.get('run_id')) if i.get('run_id') is not None else None,
            비고=i.get('비고'), 시도=memo_attempt(i.get('비고')), 옵션번호=memo_option(i.get('비고')),
            files=sorted(fs, key=lambda f: f['kind'])))
    for r in runs:
        r['key'] = '-'.join(sorted(f['sha'][:12] for f in r['files']))
    runs.sort(key=lambda r: r['시작'])
    for n, r in enumerate(runs, 1):
        r['no'] = n
    return runs


# ───────────────────────── 2. 가져오기 ─────────────────────────
def ensure_case(data_dir, cases, no, ar=None, option='', memo='', first_run=None):
    """케이스가 없으면 만든다. 폴더 이름: CaseNN_AR<ar>_<옵션> (<yyMMdd>_T<°C>_W<LPM>)."""
    if no in cases:
        c = cases[no]
        changed = False
        for k, v in (('AR', ar), ('옵션', option), ('메모', memo)):
            if v not in (None, '') and c.get(k) in (None, ''):
                c[k] = v
                changed = True
        return c, changed
    if ar is None:
        raise ValueError(f'{case_label(no)}은(는) 새 케이스입니다. AR 값을 넣어 주세요.')
    if first_run is None:
        raise ValueError('새 케이스는 가져올 run이 있어야 만들 수 있습니다.')
    d = first_run['시작'][:10].replace('-', '')[2:]
    opt = option.replace(' ', '') if option else ''
    tags = [d] + [f'{k}{fmt_num(first_run[k])}' for k in ('T', 'W') if first_run.get(k) is not None]   # 물 유량이 비어 있는 파일도 있다 (11-12 Wire)
    folder = f'Case{no % 100:02d}_AR{float(ar):.2f}' + (f'_{opt}' if opt else '') + f" ({'_'.join(tags)})"
    # 사용자가 미리 만들어 둔 빈 케이스 폴더(같은 번호 · AR · 옵션)가 있으면 새로 만들지 않고 그 폴더를 쓴다
    from export_data import hx_dir, CASE_RE, case_dirs
    hd = Path(data_dir) / hx_dir(first_run['HX'])
    for _, x in case_dirs(hd):
        m = CASE_RE.match(x.name)
        if not (x.is_dir() and m and int(m.group(1)) == no % 100) or next(x.rglob('*.xlsx'), None) is not None:
            continue
        if abs(float(m.group(2)) - float(ar)) < 0.005 and (not opt or not m.group(3) or f'옵션{m.group(3)}' == opt):
            folder = x.name
            break
    c = dict(케이스=case_label(no), HX=first_run['HX'], AR=float(ar), 옵션=option or '', 메모=memo or '',
             폴더=folder, 기준=(float(ar) == 1.0 and not any(x.get('기준') for x in cases.values()
                                                             if x.get('HX') == first_run['HX'])))
    cases[no] = c
    return c, True


def archive_originals(runs, data_dir, log=print):
    """드롭 모드에서 가져온 원본을 <데이터 폴더>\\_받은 원본\\<yyMMdd>\\로 옮긴다(지우지 않음)."""
    dst_dir = Path(data_dir) / '_받은 원본' / dt.datetime.now().strftime('%y%m%d')
    dst_dir.mkdir(parents=True, exist_ok=True)
    for r in runs:
        for f in r['files']:
            src = Path(f['path'])
            if not src.exists():
                continue
            dst = dst_dir / src.name
            if dst.exists():
                dst = dst_dir / f'{src.stem}_{f["sha"][:6]}{src.suffix}'
            shutil.move(str(src), str(dst))
            log(f'  원본 보관: _받은 원본\\{dst_dir.name}\\{dst.name}')
    for d in sorted({Path(f['path']).parent for r in runs for f in r['files']}, key=lambda d: -len(d.parts)):
        try:  # 비게 된 드롭 폴더 정리 (데이터 폴더 자체는 그대로)
            from export_data import hx_dirs
            if d.resolve() != Path(data_dir).resolve() and d.relative_to(data_dir).parts[0] not in hx_dirs(data_dir) \
                    and not any(d.iterdir()):
                d.rmdir()
        except OSError:
            pass


def drop_clean(data_dir, log=print):
    """드롭 파일 중 이미 가져온 것과 같은 파일은 _받은 원본\\<yyMMdd>\\이미 있음 으로 옮기고, 풍동 파일이 아닌 엑셀은 목록만 알린다."""
    from export_data import drop_files
    done, _ = imported_state(data_dir)
    dup_dir = Path(data_dir) / '_받은 원본' / dt.datetime.now().strftime('%y%m%d') / '이미 있음'
    moved, other = 0, []
    from export_data import side_of
    for p in drop_files(data_dir):
        if read_info(p) is None:
            if side_of(p)[0] == 'w':
                other.append(str(p.relative_to(data_dir)))
            continue
        if sha256(p) in done:
            dup_dir.mkdir(parents=True, exist_ok=True)
            dst = dup_dir / p.name
            if dst.exists():
                dst = dup_dir / f'{p.stem}_{sha256(p)[:6]}{p.suffix}'
            shutil.move(str(p), str(dst))
            log(f'  이미 있는 파일 → _받은 원본\\{dup_dir.parent.name}\\이미 있음\\{dst.name}')
            moved += 1
    for o in other:
        log(f'  풍동 파일 아님(그대로 둠): {o}')
    log(f'정리: 이미 있는 파일 {moved}개 옮김, 풍동 파일 아닌 엑셀 {len(other)}개')
    return moved, other


def sync_cases(data_dir, cases, log=print):
    """HX 폴더 안의 케이스 폴더(Case02_AR0.76_옵션2 …)를 cases.json에 맞춘다. 엑셀이 하나라도 든 폴더만 등록.
    폴더 이름이 바뀌었으면 '폴더'만 고친다. 돌려주는 값: (바뀌었는지, 문제 목록)."""
    from export_data import hx_dirs, hx_of_dir, CASE_RE
    data_dir = Path(data_dir)
    changed, issues = False, []
    for dn in sorted(hx_dirs(data_dir)):
        d = data_dir / dn
        if not d.is_dir():
            continue
        hx = hx_of_dir(dn)
        from export_data import case_dirs
        for _, c in case_dirs(d):
            if c.name.startswith('_'):
                continue
            has = next(c.rglob('*.xlsx'), None) is not None
            m = CASE_RE.match(c.name)
            if not m:
                if has:
                    issues.append(dict(종류='케이스 폴더 이름', 내용=f'{dn}\\{c.name}: CaseNN_AR<값>_옵션n 형식이 아님'))
                continue
            if not has:
                continue
            n, ar, opt = int(m.group(1)), float(m.group(2)), m.group(3)
            key = next((k for k, v in cases.items() if v.get('HX') == hx and k % 100 == n), None)
            if key is None:
                key = case_key(hx, n)
                cases[key] = dict(케이스=case_label(n), HX=hx, AR=ar, 옵션=f'옵션 {opt}' if opt else '', 메모='', 폴더=c.name,
                                  기준=ar == 1.0 and not any(v.get('기준') for v in cases.values() if v.get('HX') == hx))
                log(f'  케이스 등록: {hx} {case_label(n)} AR {ar:g}' + (f' 옵션 {opt}' if opt else '') + f'  ← {c.name}')
                changed = True
                continue
            cv = cases[key]
            if cv.get('폴더') != c.name:
                log(f"  케이스 폴더 이름 반영: {cv.get('폴더')}  →  {c.name}")
                cv['폴더'] = c.name
                changed = True
            if cv.get('AR') is not None and abs(float(cv['AR']) - ar) > 1e-9:
                issues.append(dict(종류='AR 불일치', 내용=f"{hx} {cv['케이스']}: 등록 AR {cv['AR']:g}, 폴더 이름 AR {ar:g}"))
    if changed:
        save_cases(data_dir, cases)
    return changed, issues


def load_options():
    try:
        return json.loads((PROG_DIR / 'options.json').read_text(encoding='utf-8'))
    except Exception:
        return {}


def case_by_option(cases, hx, n):
    """비고의 '옵션 n' → (케이스 키, 새 케이스면 dict(AR, 옵션), 못 정한 이유).
    이 시리즈는 케이스 번호 = 옵션 번호(Case 01 = 옵션 1 …). 등록된 케이스 중 같은 옵션이 있으면 그 케이스."""
    opt = f'옵션 {n}'
    key = next((k for k, v in cases.items()
                if v.get('HX') == hx and str(v.get('옵션', '')).replace(' ', '') == opt.replace(' ', '')), None)
    if key is not None:
        return key, None, None
    row = next((o for o in load_options().get('options', {}).get(hx, []) if o.get('no') == n), None)
    if row is None:
        return None, None, f'options.json의 {hx} 표에 {opt}이(가) 없음'
    key = case_key(hx, n)
    if key in cases:
        return None, None, f"{case_label(key)}는 이미 {cases[key].get('옵션') or '옵션 없는'} 케이스라 {opt}을(를) 넣을 수 없음"
    return key, dict(AR=row['AR'], 옵션=opt), None


def all_hashes(data_dir):
    """데이터 폴더 안 모든 엑셀(_받은 원본 포함, 프로그램 폴더 제외)의 해시."""
    out = set()
    for q in Path(data_dir).rglob('*.xlsx'):
        if not q.name.startswith('~$') and not q.resolve().is_relative_to(PROG_DIR):
            out.add(sha256(q))
    return out


# OneDrive 수신은 두 갈래: w = 물측(options OneDrive → 데이터 폴더/OneDrive 수신/),
# r = 냉매측(options OneDrive_냉매 → 데이터 폴더/냉매측/OneDrive 수신/, 냉매측 자동 정리가 처리). 기록 파일도 따로.
ONEDRIVE_REF_IN = ('냉매측', 'OneDrive 수신')   # _로 시작하면 냉매측 정리가 건너뛰므로 밑줄 없이
# a = 공기측(options OneDrive_공기 = 냉매-공기_HXAR\물-공기 실험 데이터 (26 상반기) → 데이터 폴더/공기측/OneDrive 수신/, 2026-11-18).
# 냉매측 OneDrive 폴더 안에 있지만 냉매측 수신은 이 폴더를 건너뛴다.
AIR_DIR = '공기측'
ONEDRIVE_AIR_IN = (AIR_DIR, 'OneDrive 수신')


def onedrive_src(kind='w'):
    if kind in ('r', 'a'):
        v = load_options().get('OneDrive_냉매' if kind == 'r' else 'OneDrive_공기')
        return Path(v) if v else None
    return Path(load_options().get('OneDrive', ONEDRIVE_DEFAULT))


def onedrive_ledger_path(kind='w'):
    return PROG_DIR / '_진단' / {'r': 'onedrive_ref.json', 'a': 'onedrive_air.json'}.get(kind, 'onedrive.json')


def onedrive_pending(kind=None):
    """OneDrive에서 아직 확인 안 한 엑셀 (파일 크기 · 수정시각만 본다. HXAR이 30초마다 부른다). kind None = 세 갈래 모두."""
    if kind is None:
        return onedrive_pending('w') + onedrive_pending('r') + onedrive_pending('a')
    src = onedrive_src(kind)
    if not src or not src.is_dir():
        return []
    try:
        led = json.loads(onedrive_ledger_path(kind).read_text(encoding='utf-8'))
    except Exception:
        led = {}
    skip = onedrive_src('a') if kind == 'r' else None   # 냉매측 폴더 안의 공기측 폴더는 공기측 수신이 맡는다
    if skip and not skip.is_dir():
        skip = None
    now, out = time.time(), []
    for q in src.rglob('*.xlsx'):
        if q.name.startswith('~$') or (skip and q.is_relative_to(skip)):
            continue
        try:
            st_ = q.stat()
        except OSError:
            continue
        if now - st_.st_mtime >= ONEDRIVE_SETTLE and led.get(str(q.relative_to(src)), {}).get('sig') != [st_.st_size, int(st_.st_mtime)]:
            out.append(q)
    return out


def pull_onedrive(data_dir, log=print):
    """물측 · 냉매측 · 공기측 OneDrive 폴더를 차례로 받는다. 돌려주는 값: 복사한 파일 수 합계."""
    return _pull_onedrive(data_dir, 'w', log) + _pull_onedrive(data_dir, 'r', log) + _pull_onedrive(data_dir, 'a', log)


def _pull_onedrive(data_dir, kind, log=print):
    """OneDrive 실험 폴더(as_test_drive)에 새로 쌓인 엑셀을 데이터 폴더의 'OneDrive 수신\\<같은 경로>'로 복사한다.
    OneDrive 쪽은 읽기만 한다(옮기기 · 지우기 · 고치기 없음). 데이터 폴더에 같은 파일이 이미 있으면 건너뛴다.
    처음 켤 때는 그때 있던 파일을 '기존'으로 적어 두기만 한다. 기록: HXAR_Launch\\_진단\\onedrive.json"""
    src = onedrive_src(kind)
    if not src or not src.is_dir():
        return 0
    lp = onedrive_ledger_path(kind)
    inbox = Path(data_dir).joinpath(*{'r': ONEDRIVE_REF_IN, 'a': ONEDRIVE_AIR_IN}[kind]) if kind in ('r', 'a') else Path(data_dir) / ONEDRIVE_IN
    try:
        led = json.loads(lp.read_text(encoding='utf-8'))
        first = False
    except Exception:
        led, first = {}, kind != 'a'   # 공기측은 처음부터 있던 파일(26 상반기 DB)도 받는다
    done, n = None, 0
    for q in sorted(onedrive_pending(kind)):
        rel = str(q.relative_to(src))
        st_ = q.stat()
        sig = [st_.st_size, int(st_.st_mtime)]
        if first:
            led[rel] = dict(sig=sig, 결과='기존 (자동 수신을 켤 때 있던 파일)')
            continue
        h = _sha256(q)
        if done is None:
            done = all_hashes(data_dir)
        if h in done:
            led[rel] = dict(sig=sig, sha=h, 결과='이미 있음', 시각=dt.datetime.now().strftime('%Y-%m-%d %H:%M:%S'))
            continue
        dst = inbox / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        if dst.exists() and sha256(dst) != h:
            dst = dst.with_name(f'{dst.stem}_{h[:6]}{dst.suffix}')
        shutil.copy2(q, dst)
        if _sha256(dst) != h:
            raise IOError(f'OneDrive 복사 확인 실패: {rel}')
        done.add(h)
        led[rel] = dict(sig=sig, sha=h, 결과='복사', 복사=str(dst.relative_to(data_dir)),
                        시각=dt.datetime.now().strftime('%Y-%m-%d %H:%M:%S'))
        log(f'  OneDrive → {dst.relative_to(data_dir)}')
        n += 1
    lp.parent.mkdir(exist_ok=True)
    lp.write_text(json.dumps(led, ensure_ascii=False, indent=1), encoding='utf-8')
    if first:
        log(f"OneDrive 자동 수신 시작({ {'r': '냉매측', 'a': '공기측'}.get(kind, '물측') }): 지금 있는 파일 {len(led)}개는 기존으로 기록 (다음부터 새 파일만 복사)")
    return n


def auto(data_dir, log=print):
    """폴더 기준 자동 정리 (HXAR이 켜질 때 · 새로고침할 때).
    1) 케이스 폴더 등록 · 이름 반영  2) 케이스 폴더 안에 넣은 원본 → 표준 이름으로 정리, 원본은 _받은 원본으로
    3) 이미 있는 파일과 같은 파일 정리  4) 실험목록 · hx_data.js 갱신.
    사람(또는 Claude 진단)이 판단할 것은 issues로 남기고 HXAR_Launch\\_진단\\상태.json에 쓴다."""
    data_dir = Path(data_dir)
    try:
        pulled = pull_onedrive(data_dir, log)
        od_err = None
    except Exception as e:
        pulled, od_err = 0, f'{type(e).__name__}: {e}'
    cases = load_cases(data_dir)
    changed, issues = sync_cases(data_dir, cases, log)
    if od_err:
        issues.append(dict(종류='OneDrive 수신 오류', 내용=od_err, 정보=True))
    placed = 0
    for r in scan_inbox(data_dir, data_dir):
        names = [f['name'] for f in r['files']]
        where = sorted({str(Path(f['path']).parent.relative_to(data_dir)) for f in r['files']})
        tag = f"{r['HX'] or 'HX 모름'} · {r['CMM']} CMM · {r['시작']} · run {r['run_id']}"
        cf = r.get('케이스폴더')
        new = None
        if cf:
            key = next((k for k, v in cases.items() if v.get('HX') == r['HX'] and v.get('폴더') == cf), None)
            if key is None:
                issues.append(dict(종류='케이스 미등록', 내용=f'{cf}: 케이스로 등록되지 않음', 파일=names, 위치=where))
                continue
        elif r['HX'] and r.get('옵션번호'):  # 비고 '옵션 n' → 그 옵션 케이스 (HX는 파일의 열교환기 종류)
            key, new, why = case_by_option(cases, r['HX'], r['옵션번호'])
            if key is None:
                issues.append(dict(종류='케이스 모름', 내용=f"{tag} — 비고 '{r.get('비고')}': {why}", 파일=names, 위치=where))
                continue
        else:
            issues.append(dict(종류='케이스 모름', 내용=f"{tag} — 케이스 폴더 밖에 있고 비고에 '옵션 n'이 없음"
                               + (f" (비고: {r.get('비고')})" if r.get('비고') else ''), 파일=names, 위치=where))
            continue
        if r['파일HX'] and r['파일HX'] != r['HX']:
            issues.append(dict(종류='HX 불일치', 내용=f"{tag} — 파일은 {r['파일HX']}, 넣은 폴더는 {r['HX']}", 파일=names, 위치=where))
            continue
        if r['중복']:
            issues.append(dict(종류='run 중복', 내용=f"{tag} — 같은 run이 이미 {r['중복']}에 있음(내용 다름)", 파일=names, 위치=where))
            continue
        import_runs([r], data_dir, cases, key, ar=(new or {}).get('AR'), option=(new or {}).get('옵션', ''), log=log)
        archive_originals([r], data_dir, log=log)
        placed += 1
        pf = r.get('풍량폴더')
        if pf and not r['미완료'] and pf != cmm_dir(r['CMM']):
            issues.append(dict(종류='풍량 폴더 다름', 내용=f"{pf}에 넣었지만 파일 풍량이 {r['CMM']} CMM이라 {cmm_dir(r['CMM'])}에 정리함",
                               파일=names, 정보=True))
    try:
        ref_issues, ref_placed = ref_auto(data_dir, log=log)
    except Exception as e:
        ref_issues, ref_placed = [dict(종류='냉매측 처리 오류', 내용=f'{type(e).__name__}: {e}')], 0
    issues += ref_issues
    try:
        air_issues, air_placed = air_auto(data_dir, log=log)
    except Exception as e:
        air_issues, air_placed = [dict(종류='공기측 처리 오류', 내용=f'{type(e).__name__}: {e}')], 0
    issues += air_issues
    moved, other = drop_clean(data_dir, log=log)
    issues += [dict(종류='풍동 파일 아님', 내용=o, 정보=True) for o in other]
    if changed or placed or moved:
        analyze(data_dir, log=log)
        if (data_dir / ('~$' + OUT_NAME)).exists():
            issues.append(dict(종류='실험목록 열림', 내용=f'{OUT_NAME}이(가) 엑셀에서 열려 있어 갱신하지 못함 → 닫고 새로고침', 정보=True))
    else:
        import export_data
        export_data.export(data_dir, log=log)
    state = dict(시각=dt.datetime.now().strftime('%Y-%m-%d %H:%M:%S'), 정리=placed, 중복옮김=moved, 케이스갱신=changed,
                 OneDrive=pulled, 냉매측정리=ref_placed, 공기측정리=air_placed, issues=issues)
    out = PROG_DIR / '_진단'
    out.mkdir(exist_ok=True)
    (out / '상태.json').write_text(json.dumps(state, ensure_ascii=False, indent=1), encoding='utf-8')
    log(f"자동 정리: OneDrive 새 파일 {pulled}개, 정리 {placed} run, 중복 {moved}개, 확인 필요 {sum(not i.get('정보') for i in issues)}건")
    return state


# ───────────────────────── 냉매측 (R-600a 시료 DB, 2026-11-16) ─────────────────────────
REF_REG = 'refs.json'   # 냉매측 등록부 (데이터 폴더). cases.json(물측)과 따로


def load_refs(data_dir):
    try:
        v = json.loads((Path(data_dir) / REF_REG).read_text(encoding='utf-8'))
        return v if isinstance(v, list) else []
    except Exception:
        return []


def ref_auto(data_dir, log=print):
    """냉매측 파일: 드롭 파일 중 냉매측(또는 애매)으로 판정된 것 + 냉매측\\ 안의 정리 안 된 파일.
    ref_columns.json '확정'이 false면 가져오지 않고 '확인 필요(열 대응 미확정)'로만 남긴다.
    확정이면 냉매측\\<시료>\\T<공기>_Tc<응축>\\<시료>_T<공기>_Tc<응축>_G<유량>.xlsx 로 복사(SHA-256 확인)하고
    refs.json에 등록, 원본은 _받은 원본\\<yyMMdd>\\ 로 옮긴다. 돌려주는 값: (issues, 정리한 파일 수)."""
    from export_data import drop_files, side_of, REF_DIR
    import ref_calc
    data_dir = Path(data_dir)
    cols = ref_calc.load_cols(PROG_DIR)
    ok = bool(cols and cols.get('확정'))
    cand = []
    for p in drop_files(data_dir):
        s, why = side_of(p, read_info(p))
        if s != 'w':
            cand.append((p, s, why, None))
    base = data_dir / REF_DIR
    for p in ref_calc.ref_files(data_dir):
        if not ref_calc.is_std(data_dir, p):
            parts = p.relative_to(base).parts
            cand.append((p, 'r', '냉매측 폴더에 있음', parts[0] if len(parts) > 1 and parts[0] in ref_calc.SAMPLE_KEYS else None))
    issues, placed = [], 0
    if not cand:
        return issues, placed
    reg = load_refs(data_dir)
    shas = {x.get('sha') for x in reg}
    day = data_dir / '_받은 원본' / dt.datetime.now().strftime('%y%m%d')

    def park(src, sub=''):
        d = day / sub if sub else day
        d.mkdir(parents=True, exist_ok=True)
        dst = d / src.name
        if dst.exists():
            dst = d / f'{src.stem}_{_sha256(src)[:6]}{src.suffix}'
        shutil.move(str(src), str(dst))
        return dst
    for p, s, why, hint in cand:
        rel = str(p.relative_to(data_dir))
        if s == '?':
            issues.append(dict(종류='측 판정 애매', 내용=f'{rel}: {why} — 물측인지 냉매측인지 확인 필요', 파일=[p.name]))
            continue
        if not ok:
            issues.append(dict(종류='확인 필요(열 대응 미확정)', 내용=f'{rel}: 냉매측 파일로 보임({why}). '
                               'HXAR_Launch\\ref_columns.json의 열 이름을 채우고 "확정": true로 바꾸면 가져옴', 파일=[p.name]))
            continue
        h = _sha256(p)
        if h in shas:
            dst = park(p, '이미 있음')
            log(f'  냉매측 이미 있는 파일 → {dst.relative_to(data_dir)}')
            continue
        try:
            r = ref_calc.read_ref_run(p, cols, hint)
        except Exception as e:
            issues.append(dict(종류='냉매측 읽기 실패', 내용=f'{rel}: {e}', 파일=[p.name]))
            continue
        miss = [k for k in ('시료', '공기온도', '응축온도', '냉매유량') if r.get(k) in (None, '')]
        if miss:
            issues.append(dict(종류='냉매측 조건 모름', 내용=f"{rel}: {', '.join(miss)}을(를) 파일 · 정보 시트 · 폴더에서 못 찾음", 파일=[p.name]))
            continue
        dd = ref_calc.std_dir(data_dir, r)
        dd.mkdir(parents=True, exist_ok=True)
        n = 1
        while (dd / ref_calc.std_name(r, n)).exists():
            n += 1
        dst = dd / ref_calc.std_name(r, n)
        shutil.copy2(p, dst)
        if _sha256(dst) != h:
            raise IOError(f'냉매측 복사 확인 실패: {dst}')
        reg.append(dict(시료=r['시료'], 공기온도=r['공기온도'], 응축온도=r['응축온도'], 냉매유량=r['냉매유량'], 재측정=n,
                        파일=str(dst.relative_to(data_dir)), 원본파일=p.name, sha=h, 가져온시각=dt.datetime.now().strftime('%Y-%m-%d %H:%M:%S')))
        shas.add(h)
        park(p)
        log(f'  냉매측 정리: {dst.relative_to(data_dir)}  ← {p.name}')
        placed += 1
    if placed:
        (data_dir / REF_REG).write_text(json.dumps(reg, ensure_ascii=False, indent=1), encoding='utf-8')
    return issues, placed


# ───────────────────────── 공기측 (물-공기 시료 DB 26 상반기, 2026-11-18) ─────────────────────────
AIR_REG = 'airs.json'   # 공기측 등록부 (데이터 폴더). cases.json(물측) · refs.json(냉매측)과 따로


def load_airs(data_dir):
    try:
        v = json.loads((Path(data_dir) / AIR_REG).read_text(encoding='utf-8'))
        return v if isinstance(v, list) else []
    except Exception:
        return []


def air_auto(data_dir, log=print):
    """공기측\\OneDrive 수신\\ 의 파일을 물측과 같은 방식으로 정리한다.
    세션(세션파일 + Ncy) 단위로 공기측\\<시료>\\T<공기>\\<풍량> CMM\\<시료>_T<공기>_<풍량>CMM_W<관내>_<구분><회차>_<1cy|세션파일>.xlsx
    로 복사(SHA-256 확인) · airs.json 등록, 받은 파일은 _받은 원본\\<yyMMdd>\\공기측\\<같은 경로>로 옮긴다.
    회차 = 같은 시료 · 조건 · 구분 안에서 시간 순서. trash 폴더 · 로거 형식이 아닌 파일은 공기측\\_보류\\ 로.
    시료 · 공기온도 · 풍량을 모르면 그대로 두고 '확인 필요'. 돌려주는 값: (issues, 정리한 세션 수)."""
    import re
    import air_calc as A
    data_dir = Path(data_dir)
    inbox = data_dir.joinpath(*ONEDRIVE_AIR_IN)
    if not inbox.is_dir():
        return [], 0
    files = [p for p in inbox.rglob('*.xlsx') if not p.name.startswith('~$')]
    if not files:
        return [], 0
    stamp = dt.datetime.now().strftime('%Y-%m-%d %H:%M:%S')
    day = data_dir / '_받은 원본' / dt.datetime.now().strftime('%y%m%d') / AIR_DIR
    hold = data_dir / AIR_DIR / '_보류'

    def mv(p, root):
        dst = root / p.relative_to(inbox)
        dst.parent.mkdir(parents=True, exist_ok=True)
        if dst.exists():
            dst = dst.with_name(f'{dst.stem}_{_sha256(p)[:6]}{dst.suffix}')
        shutil.move(str(p), str(dst))
        return dst
    issues, placed, held, unk = [], 0, [], {}
    for p in files:   # trash 폴더 → 보류
        if any(A.SKIP_RE.search(x) for x in p.relative_to(inbox).parts[:-1]):
            held.append(str(mv(p, hold).relative_to(data_dir)))
    S, fails = A.sessions(inbox)
    for f in fails:   # 로거 형식 아님 (결과 정리표 · 상관식 보고서 · 깨진 파일)
        p = inbox / f['파일']
        if p.exists():
            held.append(str(mv(p, hold).relative_to(data_dir)))
    reg = load_airs(data_dir)
    shas = {x.get('sha') for x in reg}
    t0 = lambda s: min((str(rows[0][0]) for _, rows in s['cyc'].values() if rows), default='')
    for (folder, base), s in sorted(S.items(), key=lambda kv: t0(kv[1])):
        paths = [inbox / folder / n for n in s['파일']]
        paths = [p for p in paths if p.exists()]
        if not paths:
            continue
        if not s['cyc']:
            held += [str(mv(p, hold).relative_to(data_dir)) for p in paths]
            continue
        t = A.target(s, Path(folder).parts)
        sm = A.sample_of(*Path(folder).parts, s['info'].get('열교환기 종류'))
        miss = [n for n, v in (('시료', sm), ('공기온도', t['T']), ('풍량', t['CMM'])) if v is None]
        if miss:   # 폴더 · 모르는 항목별로 한 건 (같은 폴더의 세션 여러 개를 묶음)
            u = unk.setdefault((folder, ', '.join(miss)), [])
            u += [p.name for p in paths if p.name.endswith('세션파일.xlsx')] or [paths[0].name]
            continue
        hs = {p: _sha256(p) for p in paths}
        if all(h in shas for h in hs.values()):
            for p in paths:
                mv(p, day / '이미 있음')
            log(f'  공기측 이미 있는 세션 → _받은 원본\\{day.parent.name}\\{AIR_DIR}\\이미 있음\\{base}')
            continue
        kind = re.sub(r'[\\/:*?"<>|_\s\d.]+', '', str(s['이름'].get('구분') or s['info'].get('용도') or '')) or '기타'
        dd = data_dir / A.std_dir(sm, t)
        dd.mkdir(parents=True, exist_ok=True)
        head = A.std_head(sm, t)
        n = 1
        while any(dd.glob(f'{head}_{kind}{n}_*.xlsx')):
            n += 1
        for p in paths:
            nm = A.parse_name(p.name) or {}
            suf = '세션파일' if nm.get('세션파일') else f"{nm['사이클']}cy" if nm.get('사이클') else 'raw'
            dst, k = dd / f'{head}_{kind}{n}_{suf}.xlsx', 2
            while dst.exists():
                dst, k = dd / f'{head}_{kind}{n}_{"raw" if suf == "raw" else suf + "_"}{k}.xlsx', k + 1
            shutil.copy2(p, dst)
            if _sha256(dst) != hs[p]:
                raise IOError(f'공기측 복사 확인 실패: {dst}')
            reg.append(dict(시료=sm, 공기온도=t['T'], 풍량=t['CMM'], 관내유량=t['LPM'], 구분=kind, 회차=n,
                            파일=str(dst.relative_to(data_dir)), 원본파일=str(p.relative_to(inbox)), sha=hs[p], 가져온시각=stamp))
            shas.add(hs[p])
            mv(p, day)
        log(f'  공기측 정리: {dd.relative_to(data_dir)}\\{head}_{kind}{n}  ← {folder}\\{base} ({len(paths)}개)')
        placed += 1
    if placed:
        (data_dir / AIR_REG).write_text(json.dumps(reg, ensure_ascii=False, indent=1), encoding='utf-8')
    for d in sorted((x for x in inbox.rglob('*') if x.is_dir()), key=lambda x: -len(x.parts)):   # 빈 폴더 정리 (xlsx 아닌 파일이 남은 폴더는 둠)
        try:
            d.rmdir()
        except OSError:
            pass
    for (folder, miss), names in unk.items():
        issues.append(dict(종류='공기측 조건 모름', 내용=f"{AIR_DIR}\\OneDrive 수신\\{folder}: 세션 {len(names)}개의 {miss}을(를) 폴더 · 파일 이름 · 실험정보에서 못 찾음 "
                           f"(폴더 이름에 28C · 0.9 CMM처럼 넣으면 다음 정리 때 가져옴)", 파일=names[:20]))
    if held:
        log(f'  공기측 보류 {len(held)}개 → {AIR_DIR}\\_보류\\')
        issues.append(dict(종류='공기측 보류', 내용=f'trash 폴더이거나 로거 형식이 아닌 엑셀 {len(held)}개를 {AIR_DIR}\\_보류\\ 로 옮김 (정리표 · 보고서 · 깨진 파일 등)',
                           파일=held[:20], 정보=True))
    return issues, placed


def import_runs(runs, data_dir, cases, no, ar=None, option='', memo='', log=print):
    if not runs:
        raise ValueError('가져올 run을 고르세요.')
    hx = {r['HX'] for r in runs}
    if len(hx) != 1:
        raise ValueError(f'한 번에 한 HX만 가져올 수 있습니다: {hx}')
    case, _ = ensure_case(data_dir, cases, no, ar, option, memo, first_run=runs[0])
    if case['HX'] != runs[0]['HX']:
        raise ValueError(f"{case['케이스']}는 {case['HX']} 케이스입니다. 고른 run은 {runs[0]['HX']}입니다.")
    from export_data import hx_dir
    hxp = Path(data_dir) / hx_dir(case['HX'])
    use_set = (hxp / '측면유입').is_dir() or (hxp / '바이패스').is_dir()   # <HX>\측면유입|바이패스\<케이스>\… 구조
    base = (hxp / '측면유입' / case['폴더']) if use_set else hxp / case['폴더']
    case_no = no % 100
    orig = case.setdefault('원본파일', {})
    n_ok = 0
    from export_data import att_dir
    for r in sorted(runs, key=lambda r: r['시작']):
        sub = INCOMPLETE if r['미완료'] else cmm_dir(r['CMM'])
        try:
            bp_since = json.loads((PROG_DIR / 'options.json').read_text(encoding='utf-8')).get('바이패스_시작') or '9999'
        except Exception:
            bp_since = '9999'
        rbase = base
        if str(r.get('시작') or '') >= bp_since or '바이패스' in str(r.get('비고') or ''):  # 바이패스는 측면 유입 폴더에 넣지 않는다
            if use_set:   # <HX>\바이패스\<케이스>\<n번째 시도>\<풍량> (11-11 사용자 구조: 1번째 시도도 폴더로)
                rbase = hxp / '바이패스' / case['폴더']
                sub = f"{att_dir(r.get('시도', 1))}\\{sub}"
            else:
                sub = f"바이패스 {att_dir(r.get('시도', 1))}\\{sub}"
        elif use_set:   # <HX>\측면유입\<케이스>\<n번째 시도>\<풍량>
            sub = f"{att_dir(r.get('시도', 1))}\\{sub}"
        elif r.get('시도', 1) > 1:  # 비고에 'n번째 시도' → <케이스>\\n번째 시도\\<풍량>
            sub = f"{att_dir(r['시도'])}\\{sub}"
        if use_set and not r['미완료']:   # 같은 시도에 같은 풍량이 이미 찍혀 있으면 다음 시도로 (시간 순으로 구분, 사용자 11-12)
            mine = {f['sha'] for f in r['files']}
            n = r.get('시도', 1)
            while any(q.name.endswith('_1cy.xlsx') and sha256(q) not in mine for q in (rbase / att_dir(n) / cmm_dir(r['CMM'])).glob('*.xlsx')):
                n += 1
            if n != r.get('시도', 1):
                r['시도'] = n
                sub = f"{att_dir(n)}\\{cmm_dir(r['CMM'])}"
        dst_dir = rbase / sub
        dst_dir.mkdir(parents=True, exist_ok=True)
        for f, nm in zip(r['files'], place_run(case_no, case, r, dst_dir)):
            dst = dst_dir / nm
            if dst.exists():
                if sha256(dst) == f['sha']:
                    log(f'  이미 있음: {sub}\\{nm}')
                    continue
                dst = dst_dir / f'{dst.stem}_{f["sha"][:6]}{dst.suffix}'
            orig[dst.name] = f['name']
            shutil.copy2(f['path'], dst)
            if sha256(dst) != f['sha']:
                raise IOError(f'복사 확인 실패: {dst}')
            log(f'  복사: {sub}\\{dst.name}')
            n_ok += 1
    save_cases(data_dir, cases)
    log(f"{case['케이스']} ({case['폴더']})에 파일 {n_ok}개 복사. 원본은 받은 폴더에 그대로 있습니다.")
    return case


def tidy(data_dir, cases, log=print, dry=False):
    """이미 들어 있는 파일을 표준 이름 · 폴더로 바꾼다(내용은 그대로, 이름만)."""
    data_dir = Path(data_dir)
    moved = 0
    for no, c in sorted(cases.items()):
        from export_data import hx_dir
        bases = [b for b in (data_dir / hx_dir(c['HX']) / s / c['폴더'] for s in ('', '측면유입')) if b.is_dir()]
        if not bases:
            continue
        base = bases[0]
        orig = c.setdefault('원본파일', {})
        groups = {}
        for p in sorted(base.glob('*/*.xlsx')):
            if p.name.startswith('~$'):
                continue
            i = read_info(p) or {}
            inc = p.parent.name == INCOMPLETE
            key = ('file', p.name) if inc else ('run', i.get('run_id'))
            groups.setdefault(key, []).append(dict(path=p, name=p.name, sha=sha256(p), kind=kind_of(p.name),
                                                   info=i, rows=i.get('총 기록 행') or 0))
        runs = []
        for key, fs in groups.items():
            i = fs[0]['info']
            runs.append(dict(run_id=i.get('run_id'), CMM=i.get('풍속 (CMM)'), 시작=str(i.get('기록 시작') or ''),
                             미완료=fs[0]['path'].parent.name == INCOMPLETE,
                             files=sorted(fs, key=lambda f: f['kind'])))
        seen = {}
        for r in sorted(runs, key=lambda r: (r['미완료'], r['시작'])):
            n = 1
            if not r['미완료']:
                seen[r['CMM']] = seen.get(r['CMM'], 0) + 1
                n = seen[r['CMM']]
            sub = INCOMPLETE if r['미완료'] else cmm_dir(r['CMM'])
            for f, nm in zip(r['files'], std_names(no % 100, c, r, n)):
                dst = base / sub / nm
                if f['path'] == dst:
                    continue
                if dst.exists():
                    raise FileExistsError(f'이미 있는 이름: {dst}')
                log(f"  {f['path'].relative_to(base)}  →  {dst.relative_to(base)}")
                if not dry:
                    dst.parent.mkdir(parents=True, exist_ok=True)
                    f['path'].rename(dst)
                    orig[nm] = orig.pop(f['name'], f['name'])
                moved += 1
        if not dry:
            for d in base.iterdir():
                if d.is_dir() and not any(d.iterdir()):
                    d.rmdir()
    if not dry:
        save_cases(data_dir, cases)
    log(f'이름 바꿈 {moved}개' + (' (미리보기)' if dry else ''))
    return moved


# ───────────────────────── 3. 분석 ─────────────────────────
def collect(data_dir, cases):
    from export_data import hx_dirs, hx_of_dir, drop_files
    by_folder = {(c['HX'], c['폴더']): (no, c) for no, c in cases.items()}
    recs = []
    hxs, drops = hx_dirs(data_dir), set(drop_files(data_dir))
    from export_data import layout
    for p in sorted([*Path(data_dir).glob('*/*/*/*.xlsx'), *Path(data_dir).glob('*/*/*/*/*.xlsx'), *Path(data_dir).glob('*/*/*/*/*/*.xlsx')]):
        rel = p.relative_to(data_dir)
        lay = layout(rel)
        if not lay:
            continue
        hx, cf, att, sub = lay
        if hx not in hxs or p.name.startswith('~$') or p in drops:
            continue
        hx = hx_of_dir(hx)
        no, c = by_folder.get((hx, cf), (None, {}))
        rec = read_run(p)
        i = rec['info']
        rec.update(파일=p.name, 원본=c.get('원본파일', {}).get(p.name, ''), 폴더=str(rel.parent), HX=hx, 케이스번호=no,
                   케이스=c.get('케이스', '미등록'), AR=c.get('AR'), 옵션=c.get('옵션', ''),
                   종류=kind_of(p.name) if sub != INCOMPLETE else '미완료', run_id=i.get('run_id'),
                   시작=i.get('기록 시작'), 종료=i.get('기록 종료'), 실험자=i.get('실험자'),
                   목표CMM=i.get('풍속 (CMM)'), 목표T=i.get('입구 공기 온도 (°C)'), 목표LPM=i.get('물 유량 (LPM)'),
                   버전=i.get('버전'), 시도=att)
        recs.append(rec)
    # 뒤 차단막을 뺀 측정(바이패스): 비고에 '바이패스' 또는 cases.json '바이패스시도' → '<케이스> 바이패스' (export_data와 같은 규칙)
    def is_bp(r):   # export_data와 같은 판정: 측면 유입이 적혀 있으면 아님. 비고 · 실험명 · 원래 파일명에 '바이패스' 또는 바이패스시도
        i, c = r.get('info') or {}, cases.get(r.get('케이스번호')) or {}
        t = ' '.join(str(x or '') for x in (i.get('비고'), i.get('실험명'), r.get('원본'))).replace(' ', '')
        if '측면유입' in t:
            return False
        return '바이패스' in t or (r.get('info') or {}).get('run_id') in (c.get('바이패스run') or []) or r.get('시도', 1) in [int(x) for x in (c.get('바이패스시도') or [])]
    try:   # options.json '바이패스_시작' 이후 기록은 모두 바이패스 (사용자 11-11: 지금 찍는 건 다 바이패스)
        bp_since = json.loads((PROG_DIR / 'options.json').read_text(encoding='utf-8')).get('바이패스_시작') or '9999'
    except Exception:
        bp_since = '9999'
    bp = [r for r in recs if is_bp(r) or r.get('시도', 1) >= 100 or str(r.get('시작') or '') >= bp_since]   # 바이패스_시작 이후는 무조건 바이패스
    first = {}
    for r in bp:
        k = (r['HX'], r.get('케이스번호'), r.get('시도', 1))
        first[k] = min(first.get(k, '9'), str(r.get('시작') or ''))
    for r in bp:
        c = cases.get(r.get('케이스번호')) or {}
        order = [n for _, n in sorted((v, k[2]) for k, v in first.items() if k[:2] == (r['HX'], r.get('케이스번호')))]
        r.update(케이스=c.get('케이스', r['케이스']) + ' 바이패스', 세팅='바이패스', 시도=order.index(r.get('시도', 1)) + 1)
    return recs


def points(recs):
    """케이스 × 목표 풍량별 대표값. 같은 풍량 run이 여럿이면 평균하고 n을 남긴다."""
    runs = [r for r in recs if r['종류'] == '1cy' and r.get('Q_avg') is not None]
    att = {}   # 같은 케이스를 다시 쟀으면(비고 'n번째 시도') 풍량이 다 찍힌 마지막 시도를 케이스 전체에 쓴다 (export_data와 같은 규칙)
    for r in runs:
        att.setdefault((r['HX'], r['케이스']), {}).setdefault(r.get('시도', 1), set()).add(float(r['목표CMM']))
    pick = {}
    for k, a in att.items():
        need = len(set().union(*a.values()))
        done = [n for n, cm in a.items() if len(cm) >= need]
        pick[k] = max(done) if done else max(a)
    runs = [r for r in runs if r.get('시도', 1) == pick[(r['HX'], r['케이스'])]]
    pts = {}
    for r in runs:
        pts.setdefault((r['HX'], r['케이스'], float(r['목표CMM'])), []).append(r)
    out = []
    for (hx, case, cmm), rs in sorted(pts.items()):
        m = {k: st.mean(x[k] for x in rs) for k in ('Q_air', 'Q_w', 'Q_avg', 'Q/ITD', 'dP', 'EB', 'Tin_air', 'Tw_in', '실측CMM')}
        m.update(HX=hx, 케이스=case, CMM=cmm, AR=rs[0]['AR'], 옵션=rs[0]['옵션'], n=len(rs),
                 run_ids=', '.join(str(x['run_id']) for x in rs))
        out.append(m)
    return out


def baseline_case(cases, hx):
    cs = [c for c in cases.values() if c.get('HX') == hx]
    for c in cs:
        if c.get('기준'):
            return c['케이스']
    ones = sorted((c['케이스'] for c in cs if c.get('AR') == 1.0))
    return ones[0] if ones else None


def add_ratios(pts, cases):
    """같은 HX · 같은 목표 풍량의 기준 케이스로 나눈 값 (Q는 Q_avg/ITD 기준)."""
    for p in pts:
        b_case = baseline_case(cases, p['HX'])
        b = next((q for q in pts if q['HX'] == p['HX'] and q['케이스'] == b_case and q['CMM'] == p['CMM']), None)
        p['Q비'] = p['Q/ITD'] / b['Q/ITD'] if b else None
        p['dP비'] = p['dP'] / b['dP'] if b else None


FONT = 'Malgun Gothic'
HDR = PatternFill('solid', fgColor='1F3A5F')
GOOD = PatternFill('solid', fgColor='DDF0E4')
WARN = PatternFill('solid', fgColor='FDF0D5')
BAD = PatternFill('solid', fgColor='F8DCD8')
ZEBRA = PatternFill('solid', fgColor='F6F8FB')
BOLD = Font(name=FONT, size=10, bold=True)
BODY = Font(name=FONT, size=10)
HFONT = Font(name=FONT, size=10, bold=True, color='FFFFFF')
UP = Font(name=FONT, size=10, bold=True, color='1E7B4F')
DOWN = Font(name=FONT, size=10, bold=True, color='B03A2E')
THIN = Side(style='thin', color='D5DBE3')


def col_format(name):
    """열 이름으로 소수 자릿수를 정한다."""
    n = name or ''
    if '비 (' in n or '÷' in n:
        return '0.000'
    if 'Δp' in n or 'LPM' in n:
        return '0.000'
    if 'W/K' in n:
        return '0.00'
    if 'CMM' in n:
        return '0.0' if '목표' in n else '0.000'
    if 'AR' == n:
        return '0.0##'
    if any(k in n for k in ('(W)', '(°C)', '(K)', '(%)', 'hPa', 'RH', '(s)')):
        return '0.0'
    return '0.000'


def table(ws, cols, rows, widths, r0=1, fmt=None, group_col=None):
    fmt = fmt or {}
    GRP = Side(style='medium', color='8C99AA')
    ws.row_dimensions[r0].height = 32
    for j, c in enumerate(cols, 1):
        cell = ws.cell(r0, j, c)
        cell.font = HFONT
        cell.fill = HDR
        cell.alignment = Alignment(wrap_text=True, vertical='center', horizontal='center')
    for i, row in enumerate(rows, r0 + 1):
        ws.row_dimensions[i].height = 18
        for j, v in enumerate(row, 1):
            cell = ws.cell(i, j, v)
            cell.font = BODY
            cell.border = Border(bottom=THIN)
            if (i - r0) % 2 == 0:
                cell.fill = ZEBRA
            if group_col is not None and i > r0 + 1 and row[group_col] != rows[i - r0 - 2][group_col]:
                cell.border = Border(top=GRP, bottom=THIN)
            if isinstance(v, str):
                cell.alignment = Alignment(horizontal='center' if len(v) <= 12 else 'left')
            if isinstance(v, (int, float)) and not isinstance(v, bool):
                cell.alignment = Alignment(horizontal='right')
                if isinstance(v, float):
                    cell.number_format = fmt.get(cols[j - 1], col_format(cols[j - 1]))
            name = cols[j - 1]
            if name == 'EB (%)' and isinstance(v, (int, float)):
                cell.fill = GOOD if 95 <= v <= 105 else (WARN if 90 <= v <= 110 else BAD)
            if ('÷' in name) and isinstance(v, float):
                cell.font = UP if v > 1.005 else (DOWN if v < 0.995 else BODY)
    for j, w in enumerate(widths, 1):
        ws.column_dimensions[get_column_letter(j)].width = w
    ws.freeze_panes = ws.cell(r0 + 1, 1)
    ws.sheet_view.showGridLines = False
    return r0 + len(rows)


COLORS = ['1F4E79', 'C55A11', '548235', 'BF0041', '7030A0', '2E75B6', '806000']
SYMBOLS = ['circle', 'square', 'triangle', 'diamond', 'x', 'star', 'plus']


def nice_range(vals, pad=0.05, floor0=False, ticks=5):
    """눈금이 깔끔한 (min, max, step). 값이 없으면 (None, None, None)."""
    import math
    v = [x for x in vals if isinstance(x, (int, float))]
    if not v:
        return None, None, None
    lo, hi = min(v), max(v)
    span = (hi - lo) or abs(hi) * 0.1 or 1
    lo, hi = lo - span * pad, hi + span * pad
    raw = (hi - lo) / ticks
    mag = 10 ** math.floor(math.log10(raw))
    step = next(m * mag for m in (1, 2, 2.5, 5, 10) if m * mag >= raw)
    lo, hi = math.floor(lo / step) * step, math.ceil(hi / step) * step
    if floor0:
        lo = max(lo, 0)
    return round(lo, 10), round(hi, 10), step


def scatter(title, x_title, y_title, anchor, ws, series, xr=(None, None, None), yr=(None, None, None), xfmt='0.0',
            yfmt='0.00', w=18, h=10):
    from openpyxl.chart.layout import Layout, ManualLayout
    ch = ScatterChart()
    ch.title = title
    ch.style = 2
    ch.scatterStyle = 'lineMarker'
    ch.width, ch.height = w, h
    ch.x_axis.title, ch.y_axis.title = x_title, y_title
    ch.x_axis.delete = False
    ch.y_axis.delete = False
    ch.x_axis.number_format, ch.y_axis.number_format = xfmt, yfmt
    ch.x_axis.majorGridlines = None
    ch.x_axis.scaling.min, ch.x_axis.scaling.max, ch.x_axis.majorUnit = xr
    ch.y_axis.scaling.min, ch.y_axis.scaling.max, ch.y_axis.majorUnit = yr
    ch.legend.position = 'r'
    for t in (ch.title, ch.x_axis.title, ch.y_axis.title):
        t.overlay = False
    ch.plot_area.layout = Layout(manualLayout=ManualLayout(layoutTarget='inner', xMode='edge', yMode='edge',
                                                           x=0.13, y=0.13, w=0.62, h=0.68))
    for k, (name, xref, yref) in enumerate(series):
        s = Series(yref, xref, title=name)
        col = COLORS[k % len(COLORS)]
        s.marker = Marker(symbol=SYMBOLS[k % len(SYMBOLS)], size=8)
        s.marker.graphicalProperties.solidFill = col
        s.marker.graphicalProperties.line.solidFill = col
        s.graphicalProperties.line.solidFill = col
        s.graphicalProperties.line.width = 22000
        s.smooth = False
        ch.series.append(s)
    ws.add_chart(ch, anchor)


def analyze(data_dir, log=print):
    data_dir = Path(data_dir)
    cases = load_cases(data_dir)
    recs = collect(data_dir, cases)
    pts = points(recs)
    out = openpyxl.Workbook()

    # 1. 케이스 목록
    ws = out.active
    ws.title = '케이스 목록'
    rows = []
    for no, c in sorted(cases.items()):
        mine = [p for p in pts if p['케이스'] == c['케이스']]
        rows.append([c['케이스'], c['HX'], c.get('AR'), c.get('옵션', ''), '기준' if c['케이스'] == baseline_case(cases, c['HX']) else '',
                     ', '.join(f"{p['CMM']:.1f}" for p in mine), len(mine), c.get('메모', ''), c['폴더']])
    unreg = sorted({r['폴더'].split(os.sep)[1] for r in recs if r['케이스'] == '미등록'})
    for f in unreg:
        rows.append(['미등록', '', None, '', '', '', 0, 'cases.json에 없는 폴더', f])
    table(ws, ['케이스', 'HX', 'AR', '옵션', '비교 기준', '완료 풍량 (CMM)', '완료 풍량 수', '메모', '폴더'], rows,
          [9, 9, 7, 9, 9, 22, 10, 30, 44], fmt={})

    # 2. AR 비교 (기준 케이스 대비, 같은 목표 풍량)
    ws2 = out.create_sheet('AR 비교')
    ws2.cell(1, 1, '같은 목표 풍량끼리 기준 케이스(AR = 1)로 나눈 값. Q는 Q_avg/ITD 기준.').font = BOLD
    cmp_rows = []
    add_ratios(pts, cases)
    for p in sorted(pts, key=lambda x: (x['HX'], x['CMM'], -(x['AR'] or 0), x['케이스'])):
        cmp_rows.append([p['HX'], p['CMM'], p['케이스'], p['AR'], p['옵션'], p['Q_avg'], p['Q/ITD'], p['dP'], p['EB'],
                         p['Q비'], p['dP비'], p['n'], p['run_ids']])
    end = table(ws2, ['HX', '목표 풍량 (CMM)', '케이스', 'AR', '옵션', 'Q_avg (W)', 'Q_avg/ITD (W/K)', 'HX Δp (Pa)', 'EB (%)',
                      'Q 비 (÷기준)', 'Δp 비 (÷기준)', 'run 수', 'run_id'], cmp_rows,
                [9, 11, 9, 7, 9, 11, 12, 11, 9, 12, 12, 7, 16], r0=3,
                group_col=1)
    ws2.cell(end + 2, 1, 'EB 색: 초록 95 – 105 %, 노랑 90 – 110 %, 빨강 그 밖. 같은 풍량 run이 여럿이면 평균했다(run 수 열).')

    # 2-1. 풍량 × 케이스 표 (그래프 원본)
    ws3 = out.create_sheet('그래프')
    case_list = [c for _, c in sorted(cases.items()) if any(p['케이스'] == c['케이스'] for p in pts)]
    cmms = sorted({p['CMM'] for p in pts})
    get = {(p['케이스'], p['CMM']): p for p in pts}
    blocks = [('Q_avg (W)', 'Q_avg'), ('HX Δp (Pa)', 'dP'), ('Q 비 (÷기준)', 'Q비'), ('Δp 비 (÷기준)', 'dP비')]
    r0 = 1
    pos = {}
    for title, key in blocks:
        ws3.cell(r0, 1, title).font = BOLD
        ws3.cell(r0 + 1, 1, '풍량 (CMM)').font = BOLD
        for j, c in enumerate(case_list, 2):
            ws3.cell(r0 + 1, j, f"{c['케이스']} (AR {fmt_num(c['AR'])})").font = BOLD
        for i, cm in enumerate(cmms, r0 + 2):
            ws3.cell(i, 1, cm)
            for j, c in enumerate(case_list, 2):
                p = get.get((c['케이스'], cm))
                v = p.get(key) if p else None
                ws3.cell(i, j, v).number_format = '0.000'
        pos[key] = (r0 + 1, r0 + 1 + len(cmms))
        r0 += len(cmms) + 4
    # AR 축 표 (풍량별 시리즈)
    ar_r0 = r0
    ws3.cell(ar_r0, 1, 'AR별 (풍량마다 한 줄)').font = BOLD
    ws3.cell(ar_r0 + 1, 1, 'AR').font = BOLD
    for j, cm in enumerate(cmms, 2):
        ws3.cell(ar_r0 + 1, j, f'Q 비 @ {cm:.1f} CMM').font = BOLD
        ws3.cell(ar_r0 + 1, j + len(cmms), f'Δp 비 @ {cm:.1f} CMM').font = BOLD
    ar_cases = sorted(case_list, key=lambda c: -c['AR'])
    for i, c in enumerate(ar_cases, ar_r0 + 2):
        ws3.cell(i, 1, c['AR'])
        for j, cm in enumerate(cmms, 2):
            p = get.get((c['케이스'], cm))
            ws3.cell(i, j, p.get('Q비') if p else None).number_format = '0.000'
            ws3.cell(i, j + len(cmms), p.get('dP비') if p else None).number_format = '0.000'
    ws3.column_dimensions['A'].width = 12
    for j in range(2, 2 + 2 * max(len(cmms), len(case_list)) + 1):
        ws3.column_dimensions[get_column_letter(j)].width = 16

    if cmms and case_list:
        xr_cmm = (round(min(cmms) - 0.1, 1), round(max(cmms) + 0.1, 1), 0.1 if max(cmms) - min(cmms) <= 1.2 else 0.2)
        names = {'Q_avg': ('방열량 – 풍량', '방열량 Q_avg (W)', '0'), 'dP': ('차압 – 풍량', 'HX Δp (Pa)', '0.0'),
                 'Q비': ('방열량 비 – 풍량', 'Q / Q기준 (–)', '0.00'), 'dP비': ('차압 비 – 풍량', 'Δp / Δp기준 (–)', '0.00')}
        c0 = 2 * max(len(cmms), len(case_list)) + 3
        slots = [f'{get_column_letter(c0 + 8 * (k % 2))}{1 + 21 * (k // 2)}' for k in range(6)]
        for k, (_, key) in enumerate(blocks):
            h, last = pos[key]
            ttl, yt, yf = names[key]
            xref = Reference(ws3, min_col=1, min_row=h + 1, max_row=last)
            sers = [(ws3.cell(h, j).value, xref, Reference(ws3, min_col=j, min_row=h + 1, max_row=last))
                    for j in range(2, 2 + len(case_list))]
            yr = nice_range([p.get(key) for p in pts], floor0=key in ('Q_avg', 'dP'))
            scatter(ttl, '풍량 (CMM)', yt, slots[k], ws3, sers, xr=xr_cmm, yr=yr, yfmt=yf)
        ars = [c['AR'] for c in ar_cases]
        xr_ar = nice_range(ars + [1.0], pad=0.15)
        xref = Reference(ws3, min_col=1, min_row=ar_r0 + 2, max_row=ar_r0 + 1 + len(ar_cases))
        ar_charts = ((0, '방열량 비 – AR', 'Q / Q기준 (–)', 'Q비'), (len(cmms), '차압 비 – AR', 'Δp / Δp기준 (–)', 'dP비'))
        for k, (off, ttl, yt, key) in enumerate(ar_charts, 4):
            sers = [(ws3.cell(ar_r0 + 1, j + off).value.split(' @ ')[1], xref,
                     Reference(ws3, min_col=j + off, min_row=ar_r0 + 2, max_row=ar_r0 + 1 + len(ar_cases)))
                    for j in range(2, 2 + len(cmms))]
            scatter(ttl, 'AR (–)', yt, slots[k], ws3, sers, xr=xr_ar,
                    yr=nice_range([p.get(key) for p in pts]), xfmt='0.00')

    # 3. 측정 요약 (1cy 전부)
    ws4 = out.create_sheet('측정 요약')
    runs = sorted([r for r in recs if r['종류'] == '1cy' and r.get('Q_avg') is not None],
                  key=lambda r: (r['HX'], r['케이스'], r['목표CMM'], str(r['시작'])))
    table(ws4, ['HX', '케이스', 'AR', '옵션', '목표 풍량 (CMM)', '실측 풍량 (CMM)', '실측 물유량 (LPM)', 'T_air,in (°C)',
                'T_air,out (°C)', 'T_w,in (°C)', 'T_w,out (°C)', 'ITD (K)', 'Q_air (W)', 'Q_w (W)', 'Q_avg (W)', 'EB (%)',
                'HX Δp (Pa)', 'Q_avg/ITD (W/K)', 'Patm (hPa)', 'RH (%)', '구간 (s)', 'run_id', '기록 시작', '파일'],
          [[r['HX'], r['케이스'], r['AR'], r['옵션'], r['목표CMM'], r['실측CMM'], r['실측LPM'], r['Tin_air'], r['Tout_air'],
            r['Tw_in'], r['Tw_out'], r['ITD'], r['Q_air'], r['Q_w'], r['Q_avg'], r['EB'], r['dP'], r['Q/ITD'], r['Patm'],
            r['RH'], r['구간초'], r['run_id'], r['시작'], r['파일']] for r in runs],
          [9, 9, 6, 8] + [10] * 18 + [20, 46], fmt={})

    # 4. 파일 목록
    ws5 = out.create_sheet('파일 목록')
    table(ws5, ['케이스', '목표 풍량 (CMM)', '파일', '종류', 'run_id', '원본 파일명 (카카오워크)', '폴더', '실험자',
                '기록 시작', '기록 종료', '기록 행 수', '목표 입구공기 (°C)', '목표 물유량 (LPM)', '프로그램'],
          [[r['케이스'], r['목표CMM'], r['파일'], r['종류'], r['run_id'], r['원본'], r['폴더'], r['실험자'], r['시작'],
            r['종료'], r['행수'], r['목표T'], r['목표LPM'], r['버전']]
           for r in sorted(recs, key=lambda r: (r['HX'], r['케이스'], r['종류'] == '미완료', r['목표CMM'] or 0, r['파일']))],
          [9, 10, 36, 8, 8, 44, 40, 8, 20, 20, 9, 10, 10, 26])

    # 남은 칸(제목 줄, 그래프 원본 표)도 같은 글꼴로
    for wsx in out.worksheets:
        for row in wsx.iter_rows():
            for c in row:
                if c.value is not None and c.font.name != FONT:
                    c.font = Font(name=FONT, size=11 if c.font.b and c.column == 1 else 10, bold=c.font.b)

    dst = data_dir / OUT_NAME
    if dst.exists():
        keep = PROG_DIR / '_이전 목록'
        keep.mkdir(exist_ok=True)
        stamp = dt.datetime.now().strftime('%y%m%d_%H%M')
        shutil.copy2(dst, keep / f'실험목록_backup_{stamp}.xlsx')
    try:
        out.save(dst)
        log(f'{OUT_NAME} 갱신: 케이스 {len(cases)}개, 측정점 {len(pts)}개, 파일 {len(recs)}개')
    except PermissionError:  # 엑셀에서 열려 있어도 화면 데이터(hx_data.js)는 갱신한다
        log(f'⚠ {OUT_NAME}이(가) 엑셀에서 열려 있어 이 파일만 갱신하지 못했습니다. 닫고 새로고침하면 다시 만듭니다.')
    for p in sorted(pts, key=lambda x: (x['CMM'], x['케이스'])):
        qr = f"{p['Q비']:.3f}" if p.get('Q비') is not None else '-'
        pr = f"{p['dP비']:.3f}" if p.get('dP비') is not None else '-'
        log(f"  {p['케이스']} AR {fmt_num(p['AR']) if p['AR'] is not None else '?'}  {fmt_num(p['CMM'])} CMM  "
            f"Q_avg {p['Q_avg']:.1f} W  Δp {p['dP']:.3f} Pa  EB {p['EB']:.1f} %  Q비 {qr}  Δp비 {pr}")
    try:  # 분석 화면 데이터(hx_data.js)도 같이 갱신
        import export_data
        export_data.export(data_dir, log=log)
    except Exception as e:
        log(f'hx_data.js 갱신 실패: {e}')
    return dst


# ───────────────────────── 화면 (브라우저 대시보드) ─────────────────────────
def state_json(data_dir, inbox):
    """대시보드에 보낼 상태 전체."""
    cases = load_cases(data_dir)
    recs = collect(data_dir, cases)
    pts = points(recs)
    add_ratios(pts, cases)
    cmms = sorted({p['CMM'] for p in pts})
    out_cases = []
    for no, c in sorted(cases.items()):
        flows = {fmt_num(p['CMM']): {k: p.get(k) for k in ('Q_avg', 'Q_air', 'Q_w', 'Q/ITD', 'dP', 'EB', 'Q비', 'dP비', 'n', 'run_ids')}
                 for p in pts if p['케이스'] == c['케이스']}
        out_cases.append(dict(no=no, 케이스=c['케이스'], HX=c['HX'], AR=c.get('AR'), 옵션=c.get('옵션', ''),
                              메모=c.get('메모', ''), 폴더=c['폴더'], 기준=c['케이스'] == baseline_case(cases, c['HX']),
                              flows=flows))
    try:
        runs = scan_inbox(inbox, data_dir)
        inbox_err = None
    except Exception as e:
        runs, inbox_err = [], str(e)
    new_runs = [dict(key=r['key'], 시작=r['시작'], HX=r['HX'], CMM=r['CMM'], T=r['T'], W=r['W'], run_id=r['run_id'],
                     행수=r['행수'], 미완료=r['미완료'], 중복=r['중복'], 실험자=r['실험자'],
                     files=[f['name'] for f in r['files']]) for r in runs]
    xlsx = Path(data_dir) / OUT_NAME
    return dict(data_dir=str(data_dir), inbox=inbox, inbox_err=inbox_err, cases=out_cases, cmms=[fmt_num(x) for x in cmms],
                runs=new_runs, next_no=max(cases, default=0) + 1, unregistered=sorted({r['폴더'].split(os.sep)[1] for r in recs
                                                                                       if r['케이스'] == '미등록'}),
                xlsx_time=dt.datetime.fromtimestamp(xlsx.stat().st_mtime).strftime('%Y-%m-%d %H:%M') if xlsx.exists() else None)


def say(msg):
    """콘솔이 없을 때(pythonw)는 조용히 넘긴다."""
    if sys.stdout:
        print(msg)


def run_web(data_dir, port=8765, open_browser=True):
    import http.server
    import socketserver
    import threading
    import urllib.request
    import webbrowser

    data_dir = Path(data_dir)
    ui = PROG_DIR / 'ui.html'
    lock = threading.Lock()

    # 이미 떠 있으면 브라우저만 연다
    for p in range(port, port + 10):
        try:
            with urllib.request.urlopen(f'http://127.0.0.1:{p}/api/ping', timeout=0.5) as r:
                if r.read().decode() == str(data_dir):
                    say(f'이미 실행 중입니다: http://127.0.0.1:{p}')
                    if open_browser:
                        webbrowser.open(f'http://127.0.0.1:{p}')
                    return
        except Exception:
            pass

    class H(http.server.BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def send(self, code, body, ctype='application/json; charset=utf-8'):
            b = body if isinstance(body, bytes) else body.encode('utf-8')
            self.send_response(code)
            self.send_header('Content-Type', ctype)
            self.send_header('Cache-Control', 'no-store')
            self.send_header('Content-Length', str(len(b)))
            self.end_headers()
            self.wfile.write(b)

        def js(self, obj, code=200):
            self.send(code, json.dumps(obj, ensure_ascii=False, default=str))

        def do_GET(self):
            if self.path in ('/', '/index.html'):
                self.send(200, ui.read_bytes(), 'text/html; charset=utf-8')
            elif self.path == '/api/ping':
                self.send(200, str(data_dir), 'text/plain; charset=utf-8')
            elif self.path == '/api/state':
                with lock:
                    try:
                        self.js(state_json(data_dir, load_config()['inbox']))
                    except Exception as e:
                        self.js({'error': str(e)}, 500)
            else:
                self.send(404, 'not found', 'text/plain')

        def do_POST(self):
            n = int(self.headers.get('Content-Length') or 0)
            body = json.loads(self.rfile.read(n) or b'{}')
            with lock:
                try:
                    self.js({'msg': self.action(body)})
                except Exception as e:
                    self.js({'error': str(e)}, 400)

        def action(self, body):
            """요청 하나 = 한 줄 메시지."""
            if self.path == '/api/import':
                runs = {r['key']: r for r in scan_inbox(load_config()['inbox'], data_dir)}
                sel = [runs[k] for k in body['keys'] if k in runs]
                if not sel or len(sel) != len(body['keys']):
                    raise ValueError('받은 폴더가 바뀌었습니다. 새로고침 후 다시 고르세요.')
                cases = load_cases(data_dir)
                no = int(body['case'])
                ar = float(body['ar']) if str(body.get('ar', '')).strip() else None
                case = import_runs(sel, data_dir, cases, no, ar, body.get('option', '').strip(), log=lambda m: None)
                analyze(data_dir, log=lambda m: None)
                return f"{case['케이스']}에 {len(sel)}개 run을 넣었습니다. 엑셀도 갱신했습니다."
            if self.path == '/api/open':
                what = body.get('what')
                if what == 'xlsx':
                    analyze(data_dir, log=lambda m: None)
                    os.startfile(data_dir / OUT_NAME)
                    return '실험목록.xlsx를 최신으로 만들어 열었습니다.'
                os.startfile(Path(load_config()['inbox']) if what == 'inbox' else data_dir)
                return None
            if self.path == '/api/inbox':
                path = body.get('path', '').strip().strip('"')
                if not Path(path).is_dir():
                    raise ValueError(f'폴더가 없습니다: {path}')
                cfg = load_config()
                cfg['inbox'] = path
                save_config(cfg)
                return '받은 파일 폴더를 바꿨습니다.'
            if self.path == '/api/quit':
                threading.Timer(0.3, srv.shutdown).start()
                return '종료합니다.'
            raise ValueError('알 수 없는 요청입니다.')

    class S(socketserver.ThreadingMixIn, http.server.HTTPServer):
        daemon_threads = True
        allow_reuse_address = False

    srv = None
    for p in range(port, port + 10):
        try:
            srv = S(('127.0.0.1', p), H)
            port = p
            break
        except OSError:
            continue
    if srv is None:
        raise OSError('비어 있는 포트를 찾지 못했습니다 (8765 – 8774).')
    url = f'http://127.0.0.1:{port}'
    print(f'MCU AR 실험 관리: {url}\n이 창을 닫으면 프로그램이 꺼집니다.')
    if open_browser:
        threading.Timer(0.6, lambda: webbrowser.open(url)).start()
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass


# ───────────────────────── 명령줄 ─────────────────────────
def main():
    ap = argparse.ArgumentParser(description='MCU AR 실험 관리')
    ap.add_argument('--data', default=str(DATA_DIR), help='데이터 폴더 (기본: 프로그램 폴더의 상위 폴더)')
    ap.add_argument('--inbox', default=None, help='받은 파일 폴더')
    ap.add_argument('--drop', action='store_true', help='데이터 폴더에 바로 넣은 파일을 받은 파일로 (가져온 원본은 _받은 원본으로)')
    ap.add_argument('--no-browser', action='store_true', help='브라우저를 자동으로 열지 않음')
    ap.add_argument('--port', type=int, default=8765)
    sub = ap.add_subparsers(dest='cmd')
    sub.add_parser('gui')
    sub.add_parser('scan')
    sub.add_parser('analyze')
    sub.add_parser('drop-clean', help='드롭 파일 중 이미 들어 있는 것은 _받은 원본으로 옮김')
    sub.add_parser('auto', help='폴더 기준 자동 정리 (HXAR이 쓰는 방식). 남은 문제는 _진단\\상태.json')
    sub.add_parser('sync', help='케이스 폴더 → cases.json 등록 · 이름 반영')
    tp = sub.add_parser('tidy', help='들어 있는 파일을 표준 이름으로 바꾼다')
    tp.add_argument('--dry', action='store_true', help='바꾸지 않고 미리보기만')
    ip = sub.add_parser('import')
    ip.add_argument('runs', nargs='+', type=int, help='scan에 나온 run 번호')
    ip.add_argument('--case', type=int, required=True)
    ip.add_argument('--ar', type=float)
    ip.add_argument('--option', default='')
    ip.add_argument('--memo', default='')
    a = ap.parse_args()
    if sys.stdout and hasattr(sys.stdout, 'reconfigure'):
        sys.stdout.reconfigure(encoding='utf-8')
    inbox = a.data if a.drop else (a.inbox or load_config()['inbox'])
    if a.cmd in (None, 'gui'):
        run_web(a.data, port=a.port, open_browser=not a.no_browser)
    elif a.cmd == 'scan':
        for r in scan_inbox(inbox, a.data):
            print(f"#{r['no']:>2}  {r['시작']}  {r['HX']}  {r['CMM']} CMM  T{r['T']}  W{r['W']}  run {r['run_id']}  "
                  f"{'미완료' if r['미완료'] else str(r['행수']) + '행'}"
                  f"{'  ⚠이미 있음(' + r['중복'] + ')' if r['중복'] else ''}  {[f['name'] for f in r['files']]}")
    elif a.cmd == 'analyze':
        analyze(a.data)
    elif a.cmd == 'auto':
        st_ = auto(a.data)
        for i in st_['issues']:
            print(f"  [{i['종류']}] {i['내용']}" + (f"  {i.get('파일')}" if i.get('파일') else ''))
    elif a.cmd == 'sync':
        print('바뀜' if sync_cases(a.data, load_cases(a.data))[0] else '그대로')
    elif a.cmd == 'drop-clean':
        moved, _ = drop_clean(a.data)
        import export_data
        export_data.export(a.data, log=print)
    elif a.cmd == 'tidy':
        tidy(a.data, load_cases(a.data), dry=a.dry)
        if not a.dry:
            analyze(a.data)
    elif a.cmd == 'import':
        runs = {r['no']: r for r in scan_inbox(inbox, a.data)}
        sel = [runs[n] for n in a.runs]
        cases = load_cases(a.data)
        import_runs(sel, a.data, cases, case_key(sel[0]['HX'], a.case), a.ar, a.option, a.memo)
        if Path(inbox).resolve() == Path(a.data).resolve():
            archive_originals(sel, a.data)
        analyze(a.data)


if __name__ == '__main__':
    try:
        main()
    except Exception:
        import traceback
        tb = traceback.format_exc()
        (PROG_DIR / '오류.log').write_text(tb, encoding='utf-8')
        try:  # 11-18 월별 보관
            arc = PROG_DIR / '_진단' / '기록'
            arc.mkdir(parents=True, exist_ok=True)
            with open(arc / time.strftime('오류_%Y-%m.log'), 'a', encoding='utf-8') as fh:
                fh.write(f'===== {time.strftime("%Y-%m-%d %H:%M:%S")} · ar_manager\n{tb}\n')
        except Exception:
            pass
        if sys.stdout:
            raise
