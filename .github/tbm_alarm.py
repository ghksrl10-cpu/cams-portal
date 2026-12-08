# PU LINE TBM 미기록 알람 — GitHub Actions 예약 실행
# 주간 07:30 / 야간 16:20 (KST) 에 그날 해당 근무조 TBM 기록이 없으면 ntfy로 알림
import json, os, sys, urllib.request, urllib.error
from datetime import datetime, timedelta, timezone

PROJECT = 'cams-torque'
API_KEY = 'AIzaSyDZZSI3ib_rmGz4gSMe0DgZs650IuTCvKs'
BASE = f'https://firestore.googleapis.com/v1/projects/{PROJECT}/databases/(default)/documents'
TOPICS = ['cams-tbm-admin-ca1e3d999e', 'cams-tbm-leader-ca1e3d999e']   # 관리자 · 반장
DEADLINE = {'주간': '07:30', '야간': '16:20'}
KST = timezone(timedelta(hours=9))


def get_doc(path):
    try:
        with urllib.request.urlopen(f'{BASE}/{path}?key={API_KEY}', timeout=20) as r:
            return json.load(r).get('fields', {})
    except urllib.error.HTTPError as e:
        if e.code == 404:
            return None
        raise


def str_list(fields, key):
    vals = fields.get(key, {}).get('arrayValue', {}).get('values', [])
    return [v.get('stringValue', '') for v in vals]


def notify(title, msg, prio=4):
    for t in TOPICS:
        body = json.dumps({'topic': t, 'title': title, 'message': msg, 'priority': prio, 'tags': ['warning']}).encode()
        req = urllib.request.Request('https://ntfy.sh/', data=body, method='POST', headers={'Content-Type': 'application/json'})
        urllib.request.urlopen(req, timeout=20).read()
    print('sent:', title, '|', msg)


def main():
    now = datetime.now(KST)
    if os.environ.get('TBM_TEST') == '1':
        notify('TBM 알람 시험', f'{now:%m/%d %H:%M} 예약 알람 경로 정상', 3)
        return
    shift = '주간' if now.hour < 12 else '야간'      # 실행 지연이 있어도 오전 실행 = 주간 점검
    date = now.strftime('%Y-%m-%d')

    st = get_doc('settings/tbm') or {}
    if not st.get('alarmOn', {}).get('booleanValue', False):
        print('알람 꺼짐 (관리 탭에서 켜야 동작)'); return
    hol, ext = str_list(st, 'holidays'), str_list(st, 'extraDays')
    workday = date in ext or (date not in hol and now.weekday() < 5)
    if not workday:
        print(date, '휴무일 — 점검 안 함'); return

    found = False
    for crew in ('A', 'B'):
        f = get_doc(f'tbm/{crew}__{date}')
        if f is None:
            continue
        sh = f.get('shift', {}).get('stringValue') or '주간'
        if sh == shift:
            found = True
    print(date, shift, '기록 있음' if found else '미기록')
    if not found:
        notify(f'{shift} TBM 미기록',
               f'{now:%m/%d} {shift} TBM 기록이 {DEADLINE[shift]}까지 없습니다. 반장님은 TBM 후 바로 기록해 주세요.', 5)


if __name__ == '__main__':
    try:
        main()
    except Exception as e:
        print('오류:', e); sys.exit(1)
