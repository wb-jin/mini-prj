"""근거 판정 시험.

SERVICE.md 4절 1번: 지어내지 않는다. 근거가 없으면 확인하지 못했다고 답한다.
이를 위해 "찾아온 글만으로 답할 수 있는가"를 정해진 모양으로 판정한다.

가짜 모델을 넣어 사슬의 배선만 봅니다. 실제 모델은 부르지 않습니다.
"""

import sys
import unittest

from langchain_core.runnables import RunnableLambda

from src.grounding import MAX_CHARS_PER_CONTEXT, MAX_CONTEXTS, GroundingVerdict, format_contexts, judge_grounding


class FakeLLM:
    """판정 모델 흉내. 받은 지시문을 기록하고, 정해 둔 판정을 돌려줍니다."""

    def __init__(self, verdict: GroundingVerdict | None = None, error: Exception | None = None):
        self.verdict = verdict or GroundingVerdict(answerable=True, reason="글에 답이 있습니다.")
        self.error = error
        self.prompts: list[str] = []
        self.schema = None

    def with_structured_output(self, schema):
        self.schema = schema

        def run(prompt_value):
            self.prompts.append("\n".join(str(message.content) for message in prompt_value.to_messages()))
            if self.error:
                raise self.error
            return self.verdict

        return RunnableLambda(run)


class ExplodingLLM:
    """쓰이면 바로 오류를 내는 가짜 모델. 모델이 불리지 않는다는 것을 보는 데 씁니다."""

    def with_structured_output(self, schema):
        raise AssertionError("찾아온 글이 없는데 모델이 불렸습니다")


CONTEXTS = [{"doc_id": "lessons.md#가", "text": "가 아카데미 1:1 레슨 주 1회 220,000원"}]


class GroundingTest(unittest.TestCase):
    def test_no_contexts_means_not_answerable_without_calling_the_model(self):
        for contexts in ([], [{"doc_id": "x", "text": ""}], [{"doc_id": "x", "text": "   "}]):
            with self.subTest(contexts=contexts):
                verdict = judge_grounding("프랑스오픈은 어느 도시에서 열려?", contexts, llm=ExplodingLLM())
                self.assertFalse(verdict.answerable)
                self.assertEqual(verdict.missing, "찾아온 글이 없음")

    def test_question_and_contexts_reach_the_model(self):
        llm = FakeLLM()
        judge_grounding("가 아카데미 레슨비 얼마야?", CONTEXTS, llm=llm)
        self.assertEqual(len(llm.prompts), 1)
        self.assertIn("가 아카데미 레슨비 얼마야?", llm.prompts[0])
        self.assertIn("주 1회 220,000원", llm.prompts[0])
        # 판정 기준도 함께 넘어갑니다.
        self.assertIn("판정 기준", llm.prompts[0])

    def test_model_is_asked_for_the_verdict_shape(self):
        llm = FakeLLM()
        judge_grounding("질문", CONTEXTS, llm=llm)
        self.assertIs(llm.schema, GroundingVerdict)
        self.assertEqual(sorted(GroundingVerdict.model_fields), ["answerable", "missing", "reason"])

    def test_model_verdict_is_returned_as_is(self):
        expected = GroundingVerdict(answerable=False, missing="도시 이름", reason="일정은 있지만 도시가 적혀 있지 않습니다.")
        verdict = judge_grounding("프랑스오픈은 어느 도시에서 열려?", CONTEXTS, llm=FakeLLM(expected))
        self.assertEqual(verdict, expected)

    def test_long_contexts_are_cut(self):
        # 판정 기준 글에 나오지 않는 글자로 채워서, 넘어간 글자 수만 정확히 셉니다.
        llm = FakeLLM()
        judge_grounding("질문", [{"doc_id": "a", "text": "쀼" * 3000}], llm=llm)
        self.assertEqual(llm.prompts[0].count("쀼"), MAX_CHARS_PER_CONTEXT)

    def test_too_many_contexts_are_cut(self):
        contexts = [{"doc_id": f"d{i}", "text": f"글내용{i:02d}끝"} for i in range(12)]
        text = format_contexts(contexts)
        self.assertEqual(text.count("<글 번호="), MAX_CONTEXTS)
        self.assertIn("글내용07끝", text)
        self.assertNotIn("글내용08끝", text)

    def test_braces_in_contexts_do_not_break_the_prompt(self):
        # 글에 중괄호가 있어도 지시문 틀이 깨지지 않습니다.
        llm = FakeLLM()
        judge_grounding("질문", [{"doc_id": "a", "text": '{"query": "테니스"} 같은 글'}], llm=llm)
        self.assertIn('{"query": "테니스"}', llm.prompts[0])

    def test_model_failure_lets_the_answer_continue(self):
        verdict = judge_grounding("질문", CONTEXTS, llm=FakeLLM(error=RuntimeError("일부러 낸 오류")))
        self.assertTrue(verdict.answerable)
        self.assertIn("판정 실패", verdict.reason)
        self.assertIn("RuntimeError", verdict.reason)

    def test_module_import_does_not_load_the_model_library(self):
        self.assertNotIn("langchain_aws", sys.modules)
        self.assertNotIn("boto3", sys.modules)


if __name__ == "__main__":
    unittest.main()
