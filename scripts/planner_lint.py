#!/usr/bin/env python3
"""Jira 글은 기획·QA가 읽는다. 개발자용 내용이 섞이면 찾아낸다.

개발자용 상세(데이터·쿼리·흐름·커밋·빌드·운영 실행 순서)는 본문에 쓰지 않고
같은 댓글의 첨부 파일 하나(<키번호>_<순번>_개발자용_상세.txt)에 넣는다. md_to_adf.py(게시 전)와 check_adf.py(되읽기)가 쓴다.
warnings()는 종료 코드에 영향 없는 경고다(사람이 판단: 과제 '재배포'처럼 업무 용어일 수 있다).

  python3 planner_lint.py comment.adf.json [--max-chars 800] [--allow 용어] [--pattern 정규식]

프로젝트 고유 이름(저장소·서비스·모듈 이름 등)은 --pattern 또는 환경변수 PLANNER_LINT_EXTRA
(config.env에 둘 수 있음)에 정규식으로 더한다. 예: PLANNER_LINT_EXTRA='\\bmyapp-(?:api|web)\\b'
"""
import argparse
import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from skill_config import load_config  # noqa: E402

MAX_CHARS = 800  # 댓글 본문 글자 수 상한(멘션·이미지 제외). 이슈 설명은 0(끄기)
# 한 문장 글자 수(공백 포함, 링크 주소 제외) 경고 기준. 실측: 게시 댓글 22건 423문장의
# 90%가 70자 이하, 95%가 83자 이하. 70자는 검사를 통과한 댓글 10건 중 5건을 걸어 80자로 둔다(상위 5.9%, 2건).
# 80자로도 22건 중 11건이 걸려 실패 규칙이 아니라 경고다.
MAX_SENTENCE = 80
LINK = re.compile(r"\[([^\]]*)\]\([^)]*\)|https?://\S+")

RULES = [
    ("커밋 해시", r"(?<![\w-])(?=[0-9a-f]*\d)(?=[0-9a-f]*[a-f])[0-9a-f]{7,40}(?![\w-])"),
    ("빌드 번호", r"(?<!\w)#\d{2,4}\b"),
    ("브랜치", r"\b(?:fix|feat|feature|hotfix|bugfix|release|merge)/[\w.-]+"),
    ("개발 용어", r"\b(?:API|SQL|Redis|curl|JSON|Jenkins|Kafka|JWT|HTTP|SELECT|UPDATE|INSERT|DELETE|JOIN|"
                 r"null|true|false|hash|payload|endpoint|commit|merge|branch|pod|token|query|schema)\b"
                 r"|커밋|머지|병합|빌드|파드|토큰|쿼리|스키마|컬럼|테이블|인덱스|마이그레이션|브랜치|단위 시험"),
    ("코드 이름", r"\b[A-Z][A-Z0-9]*_[A-Z0-9_]+\b|\b[a-z][a-z0-9]*_[a-z0-9_]+\b"
                 r"|\b[a-z]+(?:[A-Z][a-z0-9]+)+\b|\b[A-Z][a-z]+(?:[A-Z][a-z0-9]+){2,}\b"
                 r"|\b\w+\.(?:java|kt|xml|vue|ts|tsx|js|py|go|rb|sql)\b|\b[A-Z]\d{3}\b"),
    ("댓글 번호 참조(링크+한 줄 요약으로)", r"댓글\s*\d{5}"),
    ("'해당 없음' 절(절째 뺀다)", r"해당\s*없음"),
]

# 운영 조치 문장에는 누가 했는지 같은 문장에 쓴다(주어 없이 "서버를 재시작했습니다"라고 쓰면 누가 했는지 묻게 된다)
OPS_ACTION = re.compile(r"재시작|재구동|재배포")
ACTOR = re.compile(r"팀|님|담당|데브옵스|DevOps|인프라|운영자|제가|저희|께서")


def extra_rules(patterns=()):
    """--pattern 값과 PLANNER_LINT_EXTRA(쉼표 대신 줄바꿈 또는 '||'로 여러 개)를 프로젝트 규칙으로 더한다."""
    load_config()
    env = os.environ.get("PLANNER_LINT_EXTRA", "")
    pats = [p for p in re.split(r"\n|\|\|", env) if p.strip()] + list(patterns)
    return [("프로젝트 고유 이름", p.strip()) for p in pats]

# 원인 답변은 배경(최초 본문·문의) → 핵심 원인 → 번호 설명 순서로 쓴다
CAUSE = re.compile(r"핵심\s*원인")
WHY_HEADING = re.compile(r"왜\s")
BACKGROUND = re.compile(r"본문|문의|요청|질문|말씀|적어\s*주신|올려\s*주신|남겨\s*주신")


def cause_warnings(doc):
    """원인 답변의 맨 위 구성을 본다. 원인 답변이 아니면 빈 목록.

    '왜 …'는 제목만 본다(표·목록에는 기획자의 질문을 그대로 옮긴다). 위치는 제목과 멘션뿐인 짧은 문단을 빼고 센다.
    """
    if not isinstance(doc, dict):  # 빈 설명(null)이나 평문 본문
        return []
    top = [(n.get("type"), "\n".join(blocks(n, []))) for n in doc.get("content", []) or [] if isinstance(n, dict)]
    at = next((i for i, (_, text) in enumerate(top) if CAUSE.search(text)), None)
    if at is None:
        if any(kind == "heading" and WHY_HEADING.match(text.strip()) for kind, text in top):
            return [("원인 답변에 '핵심 원인' 없음", "맨 위에 '핵심 원인: …' 한두 문장을 굵게 써 주세요")]
        return []
    found = []
    ahead = [text for kind, text in top[:at] if kind != "heading" and not (kind == "paragraph" and len(text.strip()) <= 10)]
    if len(ahead) > 1:
        found.append(("'핵심 원인'이 상단에 없음", "배경 한 줄 바로 다음으로 올려 주세요"))
    before = "\n".join(text for _, text in top[:at]) + "\n" + CAUSE.split(top[at][1], maxsplit=1)[0]
    if not BACKGROUND.search(before):
        found.append(("'핵심 원인' 앞에 배경 없음", "최초 본문·문의의 증상을 이어 주는 한 줄을 먼저 써 주세요"))
    return found


def collect(node, texts, marks, nodes):
    if isinstance(node, dict):
        t = node.get("type")
        nodes.append(t)
        if t == "text":
            texts.append(node.get("text", ""))
            marks.extend(m.get("type") for m in node.get("marks", []))
        for c in node.get("content", []) or []:
            collect(c, texts, marks, nodes)


def lint(doc, max_chars=MAX_CHARS, allow=(), patterns=()):
    """문제 목록 [(규칙, 예시)]을 돌려준다. 비어 있으면 통과."""
    texts, marks, nodes = [], [], []
    collect(doc, texts, marks, nodes)
    body = "\n".join(texts)
    found = []
    for name, pat in RULES + extra_rules(patterns):
        hits = sorted({m.group(0) for m in re.finditer(pat, body)} - set(allow))
        if hits:
            found.append((name, ", ".join(hits[:5])))
    if "codeBlock" in nodes:
        found.append(("코드 블록", "쿼리·명령은 개발자용 상세 첨부로"))
    if "code" in marks:
        found.append(("코드 서식", "`...` 대신 화면 이름·메뉴 경로로"))
    chars = len(re.sub(r"\s+", "", body))
    if max_chars and chars > max_chars:
        found.append(("길이", f"{chars}자 > {max_chars}자"))
    return found


def inline(node, out):
    """text 노드는 그대로, 줄바꿈(hardBreak)은 \\n으로 이어 붙인다."""
    if isinstance(node, dict):
        if node.get("type") == "text":
            out.append(node.get("text", ""))
        elif node.get("type") == "hardBreak":
            out.append("\n")
        for c in node.get("content", []) or []:
            inline(c, out)
    return out


def blocks(node, out):
    """문단·제목 단위로 글자를 이어 붙인다(굵게 등으로 나뉜 text 노드를 한 문장으로, 줄바꿈은 문장 경계로)."""
    if isinstance(node, dict):
        if node.get("type") in ("paragraph", "heading"):
            out.append("".join(inline(node, [])))
        else:
            for c in node.get("content", []) or []:
                blocks(c, out)
    return out


def warnings(doc, max_sentence=MAX_SENTENCE):
    """경고 목록 [(규칙, 문장)]. 종료 코드에 넣지 않는다."""
    found = []
    all_blocks = blocks(doc, [])
    found.extend(cause_warnings(doc))
    for block in all_blocks:
        for sent in re.split(r"(?<=[.!?])\s+|\n", block):
            if OPS_ACTION.search(sent) and not ACTOR.search(sent):
                found.append(("운영 조치 행위자 없음(누가 했는지 같은 문장에, 모르면 게시 전에 묻기)", sent.strip()[:80]))
            length = len(LINK.sub(lambda m: m.group(1) or "", sent).strip())
            if max_sentence and length > max_sentence:
                found.append((f"긴 문장 {length}자 > {max_sentence}자(두 문장으로 나누기)", sent.strip()[:80]))
    return found


def report(found, out=sys.stderr):
    for name, ex in found:
        print(f"기획자용 검사 실패 — {name}: {ex}", file=out)


def report_warnings(found, out=sys.stderr):
    for name, ex in found:
        print(f"기획자용 검사 경고 — {name}: {ex}", file=out)


def add_args(p):
    """md_to_adf.py·check_adf.py와 같은 검사 옵션."""
    p.add_argument("--allow", action="append", default=[], help="기획자도 아는 용어로 확인한 것만 허용")
    p.add_argument("--pattern", action="append", default=[],
                   help="프로젝트 고유 이름 정규식(여러 번 가능, PLANNER_LINT_EXTRA와 합쳐짐)")


def main():
    p = argparse.ArgumentParser()
    p.add_argument("adf")
    p.add_argument("--max-chars", type=int, default=MAX_CHARS)
    add_args(p)
    a = p.parse_args()
    doc = json.load(open(a.adf, encoding="utf-8"))
    found = lint(doc, a.max_chars, a.allow, a.pattern)
    report(found)
    report_warnings(warnings(doc))
    sys.exit(1 if found else 0)


if __name__ == "__main__":
    main()
