"""jira_status_check 회귀 시험 (오프라인, REST는 가짜 fetch). 실행: python3 -m unittest test_jira_status_check"""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import jira_status_check  # noqa: E402
from jira_status_check import decide, next_step  # noqa: E402


class DefaultWorkflow(unittest.TestCase):
    """config.env의 JIRA_STATUS_*와 관계없이 기본 워크플로로 시험한다."""

    def setUp(self):
        jira_status_check.configure({})

    def tearDown(self):
        jira_status_check.configure()


class NextStep(DefaultWorkflow):
    def test_never_jumps_to_prod_states(self):
        # 실제 전환 목록 형태: 목록 마지막(운영 검수 완료)을 고르면 안 된다
        self.assertEqual(next_step("할 일", "스테이징 QA 요청", ["백로그", "진행 중"]), "진행 중")
        self.assertEqual(next_step("진행 중", "스테이징 QA 요청", ["개발 QA 요청", "할 일", "운영 검수 완료"]), "개발 QA 요청")
        self.assertEqual(next_step("개발 QA 요청", "스테이징 QA 요청", ["개발 검수 완료", "진행 중"]), "개발 검수 완료")

    def test_takes_furthest_allowed_up_to_target(self):
        self.assertEqual(next_step("진행 중", "스테이징 QA 요청", ["개발 QA 요청", "개발 검수 완료"]), "개발 검수 완료")
        self.assertEqual(next_step("진행 중", "개발 QA 요청", ["개발 QA 요청", "개발 검수 완료"]), "개발 QA 요청")

    def test_backlog_goes_to_todo_first(self):
        self.assertEqual(next_step("백로그", "개발 QA 요청", ["할 일"]), "할 일")

    def test_prd_walks_release_then_deploy_done(self):
        # 운영 단계 목표는 운영 배포 완료, 운영 검수(QA)·운영 검수 완료로 넘기지 않는다
        self.assertEqual(next_step("릴리즈 대기", "운영 배포 완료", ["운영 배포 완료", "스테이징 검수 완료"]), "운영 배포 완료")
        self.assertEqual(next_step("스테이징 검수 완료", "운영 배포 완료", ["릴리즈 대기", "할 일", "핫픽스 대기", "스테이징 QA 요청"]), "릴리즈 대기")
        self.assertEqual(next_step("스테이징 QA 요청", "운영 배포 완료", ["개발 검수 완료", "스테이징 검수 완료"]), "스테이징 검수 완료")
        self.assertEqual(next_step("진행 중", "운영 배포 완료", ["개발 QA 요청", "할 일", "운영 검수 완료"]), "개발 QA 요청")

    def test_target_outside_order_stops(self):
        self.assertIsNone(next_step("진행 중", "없는 상태", ["개발 QA 요청"]))

    def test_stop_when_no_in_order_move(self):
        self.assertIsNone(next_step("진행 중", "스테이징 QA 요청", ["할 일", "운영 검수 완료", "핫픽스 대기"]))


ME, OTHER = "acc-me", "acc-qa"
KEY = "PROJ-123"
IMAGE = {"type": "doc", "content": [{"type": "mediaSingle", "content": [{"type": "media", "attrs": {"id": "img-1", "alt": "dev 작동 화면"}}]}]}
FILE_ONLY = {"type": "doc", "content": [{"type": "mediaGroup", "content": [{"type": "media", "attrs": {"id": "sql-1"}}]}]}


def status_change(created, before, after, author=ME):
    return {"created": created, "author": {"accountId": author},
            "items": [{"field": "status", "fromString": before, "toString": after}]}


class EvidenceGate(DefaultWorkflow):
    """코드 반영만으로 '개발 QA 요청'으로 옮기면 QA가 볼 화면이 없다. QA 단계 이동은 증빙 댓글이 있어야 한다."""

    def setUp(self):
        super().setUp()
        self.current = "진행 중"
        self.moves = ["개발 QA 요청", "할 일"]
        self.history = [status_change("2026-10-30T17:00:00.000+0900", "할 일", "진행 중")]
        self.comments = {"9001": {"id": "9001", "author": {"accountId": ME}, "created": "2026-11-02T09:00:00.000+0900", "body": IMAGE}}
        self.paths = []

    def fetch(self, path):
        self.paths.append(path)
        if path.startswith(f"issue/{KEY}?fields="):
            return {"fields": {"issuetype": {"name": "작업"}, "status": {"name": self.current}}}
        if path.startswith("project/PROJ/statuses"):
            return [{"name": "작업", "statuses": [{"name": n} for n in ("진행 중", "개발 QA 요청", "개발 검수 완료", "스테이징 QA 요청", "운영 배포 완료")]}]
        if path == f"issue/{KEY}/transitions":
            return {"transitions": [{"to": {"name": n}} for n in self.moves]}
        if path == "myself":
            return {"accountId": ME}
        if path.startswith(f"issue/{KEY}/changelog"):
            return {"values": self.history, "total": len(self.history), "isLast": True}
        if path.startswith(f"issue/{KEY}/comment/"):
            return self.comments[path.rsplit("/", 1)[1]]
        self.fail("unexpected " + path)

    def verdict(self, env="dev", evidence=None):
        return decide(KEY, env, evidence, self.fetch)[-1]

    def test_no_evidence_holds(self):
        line = self.verdict()
        self.assertTrue(line.startswith("HOLD QA 증빙 댓글 없음"), line)
        self.assertNotIn("acli jira workitem transition", line)

    def test_comment_before_entering_current_status_holds(self):
        self.comments["9001"]["created"] = "2026-10-30T16:00:00.000+0900"
        self.assertTrue(self.verdict(evidence="9001").startswith("HOLD 댓글 9001("), self.verdict(evidence="9001"))

    def test_comment_without_inline_image_holds(self):
        self.comments["9001"]["body"] = FILE_ONLY
        self.assertIn("이미지 없음", self.verdict(evidence="9001"))

    def test_other_author_holds(self):
        self.comments["9001"]["author"]["accountId"] = OTHER
        self.assertIn("본인(인증 계정)이 아님", self.verdict(evidence="9001"))

    def test_fresh_own_image_comment_moves(self):
        self.assertEqual(self.verdict(evidence="9001"), f'MOVE acli jira workitem transition --key {KEY} --status "개발 QA 요청" --yes')

    def test_staging_step_then_rejudge_with_same_evidence(self):
        # staging E2E 댓글 뒤 본인이 STEP으로 옮긴 단계는 진입 시각에서 건너뛴다. QA가 되돌린 이동은 건너뛰지 않는다.
        self.current, self.moves = "개발 QA 요청", ["개발 검수 완료"]
        self.history.append(status_change("2026-10-31T10:00:00.000+0900", "진행 중", "개발 QA 요청"))
        self.assertTrue(self.verdict("staging", "9001").startswith("STEP "))
        self.current, self.moves = "개발 검수 완료", ["스테이징 QA 요청"]
        self.history.append(status_change("2026-11-02T09:05:00.000+0900", "개발 QA 요청", "개발 검수 완료"))
        self.assertTrue(self.verdict("staging", "9001").startswith("MOVE "))
        self.history[-1] = status_change("2026-11-02T09:05:00.000+0900", "개발 QA 요청", "개발 검수 완료", OTHER)
        self.assertTrue(self.verdict("staging", "9001").startswith("HOLD "))

    def test_pre_qa_step_needs_no_evidence(self):
        self.current, self.moves = "할 일", ["진행 중"]
        self.assertTrue(self.verdict().startswith(f'STEP acli jira workitem transition --key {KEY} --status "진행 중"'))

    def test_start_walks_backlog_one_step_at_a_time(self):
        # '백로그'에서 '진행 중' 직행 전환이 없는 워크플로: 증빙 없이 한 단계씩 간다.
        self.current, self.moves = "백로그", ["할 일"]
        self.assertEqual(self.verdict("start"), f'STEP acli jira workitem transition --key {KEY} --status "할 일" --yes  # 이 한 단계만 옮기고 다시 판정한다')
        self.current, self.moves = "할 일", ["개발 QA 요청", "진행 중"]
        self.assertEqual(self.verdict("start"), f'MOVE acli jira workitem transition --key {KEY} --status "진행 중" --yes')
        for current in ("진행 중", "개발 QA 요청"):
            self.current = current
            self.assertTrue(self.verdict("start").startswith("DONE "), current)
        self.assertFalse(any(p.startswith(f"issue/{KEY}/comment") or p == "myself" for p in self.paths))

    def test_prd_unchanged_without_evidence(self):
        self.current, self.moves = "릴리즈 대기", ["운영 배포 완료"]
        self.assertTrue(self.verdict("prd").startswith("MOVE "))
        self.assertFalse(any(p.startswith(f"issue/{KEY}/comment") or p == "myself" for p in self.paths))

    def test_hotfix_wait_is_after_staging_but_before_prd(self):
        self.current, self.moves = "핫픽스 대기", ["운영 배포 완료"]
        self.assertTrue(self.verdict("staging").startswith("DONE "))
        self.assertTrue(self.verdict("prd").startswith("MOVE "))


if __name__ == "__main__":
    unittest.main()
