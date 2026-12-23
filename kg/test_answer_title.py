"""A single title serves the report preview, exported documents and downloads."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.parse import unquote

from kg import answer_export, answer_images, answer_title
from kg.answer_service import AnswerService
from kg.test_answers import example


INITIAL = ("#ai4s-neurips2026 에서 발표된 AI for Science 연구 내용들이 #ai4s+scisci 에 등장하는 과거 논문들과 "
           "구분되는 차이점은? AI for Science 논문 구분은 첨부파일에 있는 Natural/Applied Science 논문으로 한정해서 본다.")
SECOND = "논문의 편수보다 내용면에서 NeurIPS 발표들의 발전 상황들을 정리해줘"
THIRD = "소재 분야만 한정해서 NeurIPS2026 이전 대비 이후 발전된 내용을 정리해봐"
SCOPE = dict(retrieval="topic-contrast", continued_scope=True, filter_topics=["ai4s-neurips2026", "ai4s+scisci"],
             cutoff_year=2026, comparison_axis="연구의 발전")


def questions(*questions):
    return [dict(role="user", content=text) for text in questions]


class TitleTests(unittest.TestCase):
    def test_conference_subject_and_axis_come_from_current_selection(self):
        self.assertEqual(answer_title.make(SECOND, SCOPE, history=questions(INITIAL)),
                         "NeurIPS 2026 전후 AI for Science 연구의 변화")
        history = questions(INITIAL, SECOND)
        narrowed = dict(SCOPE, selected_fields=["소재"])
        self.assertEqual(answer_title.make(THIRD, narrowed, history=history),
                         "NeurIPS 2026 전후 소재 분야 AI 연구의 변화")
        history.extend(questions(THIRD))
        self.assertEqual(answer_title.make("그럼 화학은?", dict(SCOPE, selected_fields=["화학"]), history=history),
                         "NeurIPS 2026 전후 화학 분야 AI 연구의 변화")
        self.assertEqual(answer_title.make("한계는?", dict(narrowed, comparison_axis="한계"), history=history),
                         "NeurIPS 2026 전후 소재 분야 AI 연구 한계 비교")
        self.assertEqual(answer_title.make("다시 전체 분야로", SCOPE, history=history),
                         "NeurIPS 2026 전후 AI for Science 연구의 변화")

    def test_generic_followup_and_changed_period_preserve_the_subject_only(self):
        history = questions("#biology 2025년 단백질 구조 예측 방법을 설명해줘", "그럼 결과는?")
        history += [dict(role="assistant", content="음성 데이터 연구 동향")]
        scope = dict(filter_topics=["biology"], filter_years=["2024", "2025"], continued_scope=True)
        self.assertEqual(answer_title.make("이번에는 한계는?", scope, history=history),
                         "2024·2025년 단백질 구조 예측 연구 한계")
        self.assertEqual(answer_title.make("새 질문, 로봇 연구 동향 알려줘", {}, history=history), "로봇 연구 동향")
        citation_scope = dict(continued_scope=True, filter_label="앞선 답변의 인용 논문")
        title = answer_title.make("방법은?", citation_scope, history=history,
                                  citations=[dict(kind="paper", label="AlphaNet")])
        self.assertEqual(title, "AlphaNet 연구 방법")
        self.assertNotIn("단백질", answer_title.make("한계는?", citation_scope, history=history))
        self.assertNotIn("단백질", answer_title.make("한계는?", {}, history=history))

    def test_titles_are_short_and_not_file_paths_or_full_instructions(self):
        for question in ("@private.md 파일을 알려줘", "https://private.org 자료를 설명해줘",
                         "개인 연구 일지를 정리해줘", "앞선 대화 " * 50 + "분석해줘"):
            with self.subTest(question=question):
                title = answer_title.make(question, {})
                self.assertLessEqual(len(title), 48)
                self.assertRegex(title, "분석$")
                self.assertNotRegex(title, "private|파일|개인|대화|해줘|@|/")

    def test_named_groups_and_count_scope_are_preferred_to_followup_instructions(self):
        scope = dict(retrieval="registry-count", filter_years=["2024", "2025"],
                     filter_topics=["ai4s+scisci"], continued_scope=True)
        self.assertEqual(answer_title.make("2024년도 포함해", scope, history=questions("#ai4s+scisci 2025년 논문 수")),
                         "2024·2025년 AI for Science·과학계량학 논문 현황")
        groups = {"출발 분야 · 신약 개발": ["G2"], "적용 분야 · 배터리 소재": ["G3"]}
        self.assertEqual(answer_title.make("방법을 적용할 수 있을까?", dict(retrieval="transfer", evidence_groups=groups)),
                         "신약 개발·배터리 소재 연구 방법의 적용 가능성")
        self.assertEqual(answer_title.make("AI가 과학적 가설을 생성하는 방법에는 어떤 것들이 있지?", {}),
                         "AI 기반 과학적 가설 생성 연구 방법")

    def test_frozen_title_used_in_hwpx_draft_and_download_but_not_online_figure(self):
        result = example()
        title = "NeurIPS 2026 전후 소재 분야 AI 연구의 변화"
        result["presentation"]["report_title"] = title
        service = AnswerService()
        saved = service.register(THIRD, result)
        self.assertEqual(saved["presentation"]["report_title"], title)
        self.assertNotIn(title, answer_images.brief(saved["presentation"]))
        with tempfile.TemporaryDirectory() as tmp:
            answer_export.prepare(Path(tmp), THIRD, saved, [])
            draft = json.loads((Path(tmp) / "draft.json").read_text())
            self.assertEqual(draft["title"], title)
            self.assertNotIn(THIRD, str(draft))
        with patch.object(answer_export, "render", return_value=(b"test", 0)) as render:
            response = service.request("/api/answers/hwpx", {"answer_id": saved["answer_id"]})
            self.assertEqual(response.status, 200)
            self.assertIn("KG_" + title + ".hwpx", unquote(response.headers["Content-Disposition"]))
            self.assertEqual(render.call_args.args[0], title)


if __name__ == "__main__":
    unittest.main()
