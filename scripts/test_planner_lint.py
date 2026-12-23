"""planner_lint 경고(운영 조치 행위자·긴 문장) 회귀 시험 (오프라인). 실행: python3 -m unittest test_planner_lint"""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from planner_lint import MAX_SENTENCE, lint, warnings  # noqa: E402


def doc(*paragraphs):
    # 굵게 등으로 한 문장이 text 노드 여러 개로 나뉜 경우를 흉내 낸다
    return {"type": "doc", "content": [
        {"type": "paragraph", "content": [{"type": "text", "text": t} for t in p]} for p in paragraphs]}


class OpsActor(unittest.TestCase):
    def test_restart_without_actor_warns(self):
        found = warnings(doc(["서버를 ", "재시작", "해 지금은 정상입니다."]))
        self.assertEqual(len(found), 1)
        self.assertIn("서버를 재시작해", found[0][1])

    def test_actor_in_same_sentence_passes(self):
        self.assertEqual(warnings(doc(["데브옵스팀이 서버를 재시작했습니다."], ["담당자가 일정을 재배포하면 보입니다."])), [])

    def test_actor_in_other_sentence_still_warns(self):
        self.assertEqual(len(warnings(doc(["데브옵스팀에 요청했습니다. 서버를 재구동했습니다."]))), 1)

    def test_warning_does_not_fail_lint(self):
        self.assertEqual(lint(doc(["서버를 재시작했습니다."])), [])


class LongSentence(unittest.TestCase):
    LONG = ("주문 유형 대신 처리율 도넛과 평균 처리 시간은 지금 월간 리포트 화면과 같은 기준"
            "(처리한 주문 수 ÷ 전체 주문 수, 처리 완료 주문의 평균 처리 시간)으로 보여 드리겠습니다.")

    def long_warnings(self, d):
        return [w for w in warnings(d) if w[0].startswith("긴 문장")]

    def test_sentence_over_limit_warns(self):
        found = self.long_warnings(doc([self.LONG]))
        self.assertEqual(len(found), 1)
        self.assertIn(f"{len(self.LONG)}자 > {MAX_SENTENCE}자", found[0][0])
        self.assertGreater(len(self.LONG), MAX_SENTENCE)

    def test_typical_sentences_pass(self):
        self.assertEqual(self.long_warnings(doc(["개발계에 반영했습니다. 화면에서 목록을 다시 확인해 주세요."])), [])

    def test_hard_break_ends_a_sentence(self):
        # 두 문장이 줄바꿈 노드로만 나뉘면 한 문장으로 세지 않는다
        d = {"type": "doc", "content": [{"type": "paragraph", "content": [
            {"type": "text", "text": "이번 수정 때문이 아니라, 항목이 연결된 분류가 화면에서 고른 분류와 달라서 생긴 일입니다."},
            {"type": "hardBreak"},
            {"type": "text", "text": "화면에는 둘 다 '분류 1'로 보이지만, 시스템 안에서는 서로 다른 분류입니다."}]}]}
        self.assertEqual(self.long_warnings(d), [])

    def test_link_address_is_not_counted(self):
        line = "[필드 정의서](https://example.test/" + "a" * 120 + ")를 붙였습니다."
        self.assertEqual(self.long_warnings(doc([line])), [])

    def test_long_sentence_does_not_fail_lint(self):
        self.assertEqual(lint(doc([self.LONG])), [])


class CauseAnswer(unittest.TestCase):
    LEAD = "최초 본문에 적어 주신 학생 미노출 이유를 확인했습니다."
    CAUSE = "핵심 원인: 늦게 들어온 학생은 한 분의 평가에만 들어갑니다."
    WHY = "왜 한 분의 평가에서만 빠졌나"
    DETAIL = "학생은 평가가 시작된 뒤에 처음 접속했습니다."

    def node(self, kind, text):
        return {"type": kind, "content": [{"type": "text", "text": text}]}

    def names(self, *nodes):
        d = {"type": "doc", "content": [n if isinstance(n, dict) else self.node("paragraph", n) for n in nodes]}
        return [w[0] for w in warnings(d) if "핵심 원인" in w[0]]

    def why(self):
        return self.node("heading", self.WHY)

    def test_background_then_cause_passes(self):
        self.assertEqual(self.names(self.LEAD, self.CAUSE, self.why()), [])

    def test_background_and_cause_in_one_paragraph_passes(self):
        one = {"type": "paragraph", "content": [
            {"type": "text", "text": self.LEAD}, {"type": "hardBreak"}, {"type": "text", "text": self.CAUSE}]}
        self.assertEqual(self.names(one, self.why()), [])

    def test_heading_and_mention_line_do_not_push_cause_down(self):
        self.assertEqual(self.names(self.node("heading", "확인 결과"), " 팀장님,", self.LEAD, self.CAUSE), [])

    def test_cause_without_background_warns(self):
        self.assertEqual(self.names(self.CAUSE, self.LEAD, self.why()), ["'핵심 원인' 앞에 배경 없음"])

    def test_buried_cause_warns(self):
        self.assertEqual(self.names(self.LEAD, self.DETAIL, self.CAUSE), ["'핵심 원인'이 상단에 없음"])

    def test_why_heading_without_cause_warns_but_does_not_fail(self):
        self.assertEqual(self.names(self.LEAD, self.why()), ["원인 답변에 '핵심 원인' 없음"])
        self.assertEqual(lint({"type": "doc", "content": [self.node("paragraph", self.LEAD), self.why()]}), [])

    def test_planner_question_in_table_is_not_a_cause_answer(self):
        cell = {"type": "tableCell", "content": [self.node("paragraph", "왜 학생이 안 보이나요?")]}
        table = {"type": "table", "content": [{"type": "tableRow", "content": [cell]}]}
        self.assertEqual(self.names("문의하신 내용에 답을 드립니다.", table), [])

    def test_other_comments_are_not_checked(self):
        self.assertEqual(self.names("개발계에 반영했습니다. 화면에서 확인해 주세요."), [])
        self.assertEqual(warnings({"type": "doc", "content": []}), [])

    def test_missing_or_plain_body_does_not_crash(self):
        for body in (None, "", "평문 본문", {}, {"type": "doc", "content": None}):
            self.assertEqual(warnings(body), [])


if __name__ == "__main__":
    unittest.main()
