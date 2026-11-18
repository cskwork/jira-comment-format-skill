#!/usr/bin/env python3
"""배포 단계에 맞는 Jira 목표 상태를 판정한다(읽기 전용).

사용: python3 jira_status_check.py <KEY> <dev|staging|prd|start> [--evidence-comment <댓글 ID>]
start는 작업을 시작할 때 '진행 중'으로 옮긴다. 백로그 접수 티켓은 '백로그 → 할 일 → 진행 중'처럼 STEP으로 한 단계씩
간다('백로그'에서 '진행 중' 직행 전환이 없는 워크플로가 있다). 증빙 댓글은 필요 없다.
dev·staging에서 QA 단계(개발 QA 요청 이후)로 옮기는 MOVE·STEP은 증빙 댓글이 있어야 낸다(코드 반영만으로
QA 단계로 옮기면 QA가 확인할 화면이 없다). 증빙 댓글 = 본인(인증 계정) 작성,
인라인 이미지 1개 이상(check_adf.py --min-media와 같은 셈), 현재 상태에 들어온 뒤 게시.
prd는 운영 반영과 운영 E2E를 확인한 뒤에만 쓴다(목표 운영 배포 완료).
출력: 이슈 유형·현재 상태·목표 상태·지금 가능한 전환과 판정 한 줄.
  MOVE  — 목표가 바로 다음 전환에 있다. 출력된 acli 명령을 실행한다.
  KEEP  — 이슈 유형 워크플로에 목표 상태가 없다(예: 하위 작업 유형에는 스테이징 단계 없음). 현재 상태를 두고 이유를 보고에 쓴다.
  DONE  — 이미 목표 상태이거나 그 뒤 단계다.
  STEP  — 목표가 워크플로에는 있지만 바로 갈 수 없다. 출력된 다음 한 단계 acli 명령만 실행하고 다시 판정한다.
  STOP  — 정순 안에서 목표 쪽으로 갈 전환이 없다. 옮기지 않고 보고한다.
  HOLD  — 옮길 수 있지만 QA 증빙 댓글이 없거나 조건에 맞지 않는다. 옮기지 않고 이유를 보고한다.

상태 이름은 워크플로마다 다르다. 기본값과 다르면 config.env 또는 환경변수로 바꾼다(쉼표 구분):
  JIRA_STATUS_ORDER   앞으로 가는 정순(운영 목표까지)
  JIRA_STATUS_START   작업 시작 목표 상태
  JIRA_STATUS_DEV     dev 배포·검증 후 목표 상태(QA 증빙 게이트는 이 상태부터)
  JIRA_STATUS_STAGING staging 배포·검증 후 목표 상태
  JIRA_STATUS_PRD     운영 반영·운영 E2E 확인 후 목표 상태
  JIRA_STATUS_SIDE    정순 밖에서 스테이징 뒤·운영 앞에 있는 단계(예: 핫픽스 대기). prd 외 목표에서는 이미 지난 단계로 본다
  JIRA_STATUS_LATER   운영 목표 뒤의 단계(QA 담당 단계, 이미 지났으면 되돌리지 않는다)
"""
import argparse
import collections
from datetime import datetime
import json
import os
import sys
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from skill_config import load_config  # noqa: E402
from check_adf import walk  # noqa: E402  (인라인 이미지 셈 재사용)

load_config()

DEFAULT_ORDER = ["백로그", "할 일", "진행 중", "개발 QA 요청", "개발 검수 완료",
                 "스테이징 QA 요청", "스테이징 검수 완료", "릴리즈 대기", "운영 배포 완료"]
DEFAULT_TARGET = {"start": "진행 중", "dev": "개발 QA 요청", "staging": "스테이징 QA 요청", "prd": "운영 배포 완료"}
DEFAULT_SIDE = ["핫픽스 대기"]
DEFAULT_LATER = ["운영 검수(QA)", "운영 검수 완료"]


def _list(env, name, default):
    v = env.get(name)
    return [s.strip() for s in v.split(",") if s.strip()] if v else list(default)


def configure(env=os.environ):
    """환경변수(또는 시험의 빈 dict)로 워크플로를 정한다. 모듈 전역 ORDER·TARGET·AFTER를 바꾼다."""
    global ORDER, TARGET, SIDE, LATER, AFTER
    # 앞으로 가는 정순. 목록에 없는 상태는 맨 앞으로 본다.
    ORDER = _list(env, "JIRA_STATUS_ORDER", DEFAULT_ORDER)
    TARGET = {k: env.get("JIRA_STATUS_" + k.upper()) or v for k, v in DEFAULT_TARGET.items()}
    SIDE = _list(env, "JIRA_STATUS_SIDE", DEFAULT_SIDE)
    LATER = _list(env, "JIRA_STATUS_LATER", DEFAULT_LATER)
    # 목표 상태보다 뒤 단계(이미 지나갔으면 되돌리지 않는다)
    AFTER = {k: set(ORDER[ORDER.index(t) + 1:] if t in ORDER else []) | set(LATER) | (set() if k == "prd" else set(SIDE))
             for k, t in TARGET.items()}


configure()


def next_step(current, target, moves):
    """정순에서 현재 뒤·목표 앞(목표 포함)이면서 지금 갈 수 있는 가장 먼 단계. 없으면 None.

    전환 목록의 순서(예: 마지막 항목)로 고르면 운영 단계로 건너뛸 수 있어서, 다음 단계는 이 함수만 정한다.
    """
    if target not in ORDER:
        return None
    start = ORDER.index(current) + 1 if current in ORDER else 0
    allowed = [s for s in ORDER[start:ORDER.index(target) + 1] if s in moves]
    return allowed[-1] if allowed else None


def qa_from():
    """이 정순 위치부터는 QA 증빙이 있어야 옮긴다(dev 목표). dev 목표가 정순에 없으면 처음부터."""
    return ORDER.index(TARGET["dev"]) if TARGET["dev"] in ORDER else 0


def needs_evidence(env, dest):
    """prd·start 판정은 증빙을 요구하지 않는다. 정순 밖 목적지는 확인할 수 없으니 증빙을 요구한다."""
    if env in ("prd", "start"):
        return False
    return dest not in ORDER or ORDER.index(dest) >= qa_from()


def when(value):
    return datetime.fromisoformat(value)


def entered_at(histories, me, evidence_created):
    """현재 상태에 들어온 시각. 없으면 None(생성 뒤 상태가 바뀐 적 없음).

    STEP 뒤 다시 판정할 때 같은 증빙으로 이어 가도록, 증빙 게시 뒤 본인이 이 게이트를 거쳐 QA 단계로
    옮긴 상태 변경(정순 앞으로, 도착 >= dev 목표)은 건너뛰고 그 걸음을 시작한 상태에 들어온 시각을 쓴다.
    """
    changes = sorted(((when(h["created"]), h.get("author", {}).get("accountId"), i.get("fromString"), i.get("toString"))
                      for h in histories for i in h.get("items", []) if i.get("field") == "status"), key=lambda c: c[0])
    for created, author, before, after in reversed(changes):
        gated = (before in ORDER and after in ORDER and ORDER.index(after) > ORDER.index(before)
                 and ORDER.index(after) >= qa_from())
        if author == me and gated and created > evidence_created:
            continue
        return created
    return None


def evidence_problem(comment, me, histories):
    """증빙 댓글이 조건에 맞으면 None, 아니면 HOLD 이유."""
    if comment is None:
        return "QA 증빙 댓글 없음(--evidence-comment)"
    if comment.get("author", {}).get("accountId") != me:
        return f"댓글 {comment['id']} 작성자가 본인(인증 계정)이 아님"
    cnt, media, texts, files = collections.Counter(), [], [], []
    walk(comment.get("body") or {}, cnt, media, texts, files)
    if not media:
        return f"댓글 {comment['id']}에 작동 화면 이미지 없음(인라인 이미지 0개)"
    created = when(comment["created"])
    entered = entered_at(histories, me, created)
    if entered and created <= entered:
        return f"댓글 {comment['id']}({comment['created']})이 현재 상태 진입({entered.isoformat()}) 전에 게시됨"
    return None


def get(path, cred):
    import jira_inline_image as j  # auth·SITE 재사용(Pillow 필요), 시험은 가짜 fetch를 쓴다
    with urllib.request.urlopen(j.request(path, cred)) as r:
        return json.load(r)


def changelog(key, fetch):
    values, start = [], 0
    while True:
        page = fetch(f"issue/{key}/changelog?startAt={start}&maxResults=100")
        values += page.get("values", [])
        start += len(page.get("values", []))
        if page.get("isLast", True) or not page.get("values") or start >= page.get("total", start):
            return values


def decide(key, env, evidence_id, fetch):
    """판정 줄 목록. fetch(path)는 REST v3 GET(시험에서 바꿔 넣는다)."""
    issue = fetch(f"issue/{key}?fields=issuetype,status,parent")["fields"]
    itype, current = issue["issuetype"]["name"], issue["status"]["name"]
    project = key.split("-")[0]
    statuses = next((t["statuses"] for t in fetch(f"project/{project}/statuses") if t["name"] == itype), [])
    names = {s["name"] for s in statuses}
    moves = [t["to"]["name"] for t in fetch(f"issue/{key}/transitions")["transitions"]]
    target = TARGET[env]
    parent = (issue.get("parent") or {}).get("key")
    lines = [f"{key} 유형={itype} 현재={current} 목표={target} 가능한 전환={' / '.join(moves) or '-'}" + (f" 상위={parent}" if parent else "")]
    dest = target if target in moves else next_step(current, target, moves)
    if current == target or current in AFTER[env]:
        lines.append(f"DONE 이미 '{current}' — 상태를 유지한다.")
    elif target not in names:
        lines.append(f"KEEP '{itype}' 워크플로에 '{target}'이(가) 없다. '{current}'에 두고, 보고·댓글에 '{itype} 유형이라 {target} 단계 없음'을 쓴다.")
    elif dest is None:
        lines.append(f"STOP '{current}'에서 정순({' → '.join(ORDER)}) 안의 다음 전환이 없다. 옮기지 않고 보고한다.")
    elif needs_evidence(env, dest) and (problem := evidence_problem(
            fetch(f"issue/{key}/comment/{evidence_id}") if evidence_id else None,
            fetch("myself")["accountId"], changelog(key, fetch))):
        lines.append(f"HOLD {problem}. '{dest}'(으)로 옮기지 않는다. E2E 결과 댓글을 게시해 check_adf.py --min-media 1 PASS를 확인한 뒤 --evidence-comment <댓글 ID>로 다시 판정한다.")
    elif dest == target:
        lines.append(f'MOVE acli jira workitem transition --key {key} --status "{target}" --yes')
    else:
        lines.append(f'STEP acli jira workitem transition --key {key} --status "{dest}" --yes  # 이 한 단계만 옮기고 다시 판정한다')
    return lines


def main():
    p = argparse.ArgumentParser(usage=__doc__)
    p.add_argument("key")
    p.add_argument("env", choices=sorted(TARGET))
    p.add_argument("--evidence-comment", help="dev·staging QA 결과 댓글 ID(check_adf.py --min-media 1 PASS한 것)")
    a = p.parse_args()
    import jira_inline_image as j
    cred = j.auth()
    print("\n".join(decide(a.key, a.env, a.evidence_comment, lambda path: get(path, cred))))


if __name__ == "__main__":
    main()
