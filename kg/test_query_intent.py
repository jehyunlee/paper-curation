"""No provider needed to count papers or look up verified bibliography entries."""
import json
import unittest
from unittest.mock import patch
from kg import chat, query_intent, research, test_inquiry


class ReviewSelectionTests(unittest.TestCase):
    question = "실내에서 측정한 나무 바닥재의 내구성을 옥외에서도 입증했다고 보기 어려운 이유는 뭐야?"
    line = "비에 젖은 바닥재의 마찰 계수는 검증되지 않았다."
    extra_marker = "\n로컬 리뷰 추가 발췌 (계획의 검색어로 찾음):\n"

    def records(self, excerpt, number=2):
        sid, title = f"G{number}", f"Test model {number}"
        return (dict(id=sid, title=title, text="KG facts\n로컬 리뷰 발췌 (원문 전체가 아닌 보유 리뷰):\n" + excerpt),
                dict(id=sid, kind="paper", label=title, url=f"/papers/{number}_test/index.html", excerpt=excerpt))

    def test_explicit_questions_keep_literal_lines(self):
        source, citation = self.records("- " + self.line + "\n[…]\n* 별도 평가의 정확도는 71.4%였다.")
        for prompt in (self.question, "독립 자료로도 검증됐어?", "모델의 한계는 뭐야?", "이 모델의 정확도는 몇 %였어?",
                       "이 연구의 참여자는 몇 명이었어?", "성능은 얼마나 향상됐나요?",
                       "교차 검증이 이뤄졌나?", "이 연구에서 독립 검증을 했나?", "F1은 얼마였어?"):
            with self.subTest(prompt=prompt):
                result = query_intent.review_selection(prompt, [source], [citation])
                self.assertEqual(result["question"], prompt)
                self.assertEqual(result["passages"], {
                    "G2:L1": dict(source_id="G2", title="Test model 2", quote=self.line),
                    "G2:L2": dict(source_id="G2", title="Test model 2", quote="별도 평가의 정확도는 71.4%였다.")})

    def test_does_not_take_over_other_routes(self):
        source, citation = self.records(self.line)
        for prompt in ("여러 논문의 한계는?", "두 연구의 한계는?", "한계를 자세히 분석해줘?", "한계와 성과는?",
                       "전문에서 한계는?", "성능을 표로 정리해줘?", "대표 한계 세 가지는?", "검증된 모델 목록은?",
                       "무엇을 추천해?", "한계는? 성능은?", "다른 논문과 비교할 때 한계는?",
                       "‘First Paper’와 ‘Other Paper’의 한계는?", "정확도가 높은 저자는 몇 명이야?",
                       "논문은 몇 편이야?", "이 모델의 사용 방법은?", "What are its limitations?",
                       "X와 Y의 검증 여부는?", "성능은 얼마고 한계는 뭐야?", "모델의 한계를 말해 주고 수치도 알려줘",
                       "두 개의 논문에서 한계는?", "실험에 몇 명이 참여했으며 몇 일이 걸렸어?",
                       "재현했던 연구의 훈련 과정을 설명해 줄래?", "검증했던 연구의 훈련 과정은?",
                       "재현한 연구는 어떤 절차를 사용했어?", "검증됐는지, 정확도는 몇 점인지 알려줘",
                       "어떤 방법을 썼고 한계는 뭐야?", "검증은 됐고 한계는 뭔가?",
                       "성능 개선에 대한 네 의견은?", "한계에 대해 보고서로 써 줘?", "성능" * 200 + "은 얼마야?"):
            with self.subTest(prompt=prompt):
                self.assertIsNone(query_intent.review_selection(prompt, [source], [citation]))

    def test_local_urls_unique_ids_and_full_source_line_are_required(self):
        source, citation = self.records(self.line)
        def select(s, c):
            return query_intent.review_selection(self.question, s, c)
        for url in (None, "https://site/papers/test/index.html", "/papers/_cache/index.html",
                    "/papers/a%2Fb/index.html", "/papers/%2E%2E/index.html", "/papers/a/index.html?x=1",
                    "/papers/../index.html", "/papers/a/b/index.html", "/papers/test/review.md"):
            self.assertIsNone(select([source], [dict(citation, url=url)]), url)
        self.assertIsNone(select([dict(source, id="G9")], [citation]))
        self.assertIsNone(select([source, source], [citation]))
        self.assertIsNone(select([source], [citation, citation]))
        self.assertIsNone(select([source], [dict(citation, kind="graph")]))
        self.assertIsNone(select([source], [dict(citation, excerpt=self.line[4:])]))
        self.assertIsNone(select([dict(source, text="## Private\n" + self.line)], [citation]))
        self.assertIsNone(select([source], [dict(citation, excerpt=self.line.replace("마찰 ", ""))]))

    def test_unique_quoted_title_only(self):
        other, neighbour = self.records("겨울철 노면의 온도는 측정하지 않았다.", 3)
        source, citation = self.records(self.line)
        q = "‘Test Model 2’의 한계는 뭐야?"
        result = query_intent.review_selection(q, [other, source], [neighbour, citation])
        self.assertEqual(list(result["passages"]), ["G2:L1"])
        self.assertIsNone(query_intent.review_selection(q, [other], [neighbour]))
        self.assertIsNone(query_intent.review_selection(q, [other, source], [neighbour, dict(citation, excerpt="")]))
        self.assertIsNone(query_intent.review_selection(q, [dict(other, title=source["title"]), source],
                                                       [dict(neighbour, label=source["title"]), citation]))

    def test_extra_lines_share_the_budget_without_repeating_primary(self):
        primary = [f"목재 {i}번은 실내에서 측정했다." for i in range(12)]
        source, citation = self.records("\n".join(primary))
        source["text"] += self.extra_marker + primary[0] + "\n- " + self.line + "\n## Private\n미공개 개인 기록이다."
        result = query_intent.review_selection(self.question, [source], [citation])
        lines = [item["quote"] for item in result["passages"].values()]
        self.assertEqual(lines, [primary[0], self.line, *primary[1:7]])

    def test_late_measurement_survives_the_eight_line_selection_budget(self):
        exact = "독립 평가에서 recall은 61.7%였다."
        other = [f"{i}. 모델의 정확도는 {90 + i}%였다." for i in range(10)]
        source, citation = self.records("\n".join([*other, exact]))
        citation["excerpt"] += "\n재현율은 100%였다."
        result = query_intent.review_selection("모델의 재현율은 몇 퍼센트야?", [source], [citation])
        lines = [item["quote"] for item in result["passages"].values()]
        self.assertEqual(len(lines), 8)
        self.assertEqual(lines[0], exact)
        self.assertNotIn("재현율은 100%였다.", lines)

    def test_exact_extra_marker_is_required_without_initial_excerpt(self):
        source, citation = self.records("초기 자료를 후보로 보내지 않는다.")
        citation.pop("excerpt")
        extra = self.extra_marker + self.line + "\n[…]\n추가 검증은 생략됨…\n[1] 목재의 밀도는 일정하다."
        text = source["text"] + extra
        result = query_intent.review_selection(self.question, [dict(source, text=text)], [citation])
        self.assertEqual([item["quote"] for item in result["passages"].values()], [self.line])
        self.assertIsNone(query_intent.review_selection(self.question,
                          [dict(source, text=text.replace("계획의 검색어", "유사 검색어"))], [citation]))
        self.assertIsNone(query_intent.review_selection(self.question, [dict(source, text=text, id="G5")], [citation]))

    def test_private_or_incomplete_lines_do_not_reach_selection(self):
        text = ("Test model 2\n# 논문 제목은 여기에 들어간다\n[1] 추론의 근거가 부족하다.\n"
                + self.line + " [G4]\n" + self.line + "…\n" + self.line + "...\n"
                + "긴 문장" * 200 + "\n" + self.line + "\n" + self.line
                + "\n개인 메모: 외부에 공개하지 말 것\n숫자 기록은 검증되지 않았다.")
        source, citation = self.records(text)
        result = query_intent.review_selection(self.question, [source], [citation])
        self.assertEqual([p["quote"] for p in result["passages"].values()], [self.line])

    def test_limits_never_cut_a_quote(self):
        for width in (10, 300):
            lines = [f"평가 {i}번 " + "가" * width + " 완료." for i in range(15)]
            sources, citations = zip(*(self.records("\n".join(lines), i) for i in range(2, 21)))
            result = query_intent.review_selection(self.question, sources, citations)
            self.assertLessEqual(len(json.dumps(result, ensure_ascii=False)), 12000)
            items = result["passages"].values()
            self.assertLessEqual(len({p["source_id"] for p in items}), 10)
            self.assertLessEqual(len(items), 80)
            self.assertTrue(all(p["quote"] in lines for p in items))


class IntentTests(unittest.TestCase):
    def setUp(self):
        f = test_inquiry.InquiryTests()
        self.addCleanup(f.doCleanups)
        f.setUp()
        self.service = f.service
        self.corpus = f.service.corpus
        self.runtime = f.runtime

    def test_explicit_count_is_cited_even_when_zero(self):
        for q, count in [("2024년 등록 논문 수", 1), ("1999년 논문은 몇 편이야?", 0),
                         ("최근 2년 등록 논문은 총 몇 편?", 4)]:
            req = {"question": q}
            plan = self.service.plan(req)
            answer = self.service.answer(dict(req, plan_id=plan["plan_id"]))
            self.assertEqual(answer["context"]["paper_count"], count)
            self.assertIn(f"{count}편", answer["answer"])
            self.assertEqual(answer["citations"][0]["id"], "G1")
            self.assertIn("집계", answer["citations"][0]["excerpt"])
            self.assertIn("[G1]", answer["answer"])
        self.assertFalse(self.runtime.calls)
        self.assertEqual(research._date("10/2022"), "2022-10")

    def test_no_total_for_a_scoped_or_analytical_request(self):
        for q in ("단백질 논문 수는?", "2024년 MIT 논문은 몇 편?", "논문 수와 발표 기관을 분석해 줘",
                  "2025년 10월 논문 수", "연도별 논문 수", "기관별 논문은 몇 편인가요?"):
            self.assertFalse(query_intent.is_count(q), q)

    def test_union_intersection_and_exclusive(self):
        required = {"science", "lab"}
        for question, mode in [("두 토픽의 공통 논문 수", "intersection"),
                               ("둘 중 하나만 속한 논문 수", "exclusive"),
                               ("두 토픽 중 하나라도 속한 논문 수", "union")]:
            self.assertEqual(query_intent.topic_mode(question, required), mode)
            self.assertEqual(query_intent.matches_topics(["science"], required, mode), mode != "intersection")
            self.assertEqual(query_intent.matches_topics(required, required, mode), mode != "exclusive")
        scope = {"mode": "topic", "topic": "science"}
        view = dict(self.corpus._view({}), **scope)
        with patch.object(self.corpus, "_view", return_value=view):
            self.assertEqual(self.corpus.retrieve("이 토픽의 논문 수", [], scope)[2]["filter_topics"], ["science"])
        with self.assertRaises(chat.ChatError):
            self.corpus.retrieve("이 토픽의 논문 수", [], {})
        for prompt in ("두 토픽의 교집합 논문 수", "둘 중 하나만 속한 논문 수"):
            with self.assertRaises(chat.ChatError):
                self.corpus.retrieve(prompt, [], {})

    def test_graph_only_cannot_fall_back_to_a_model(self):
        with patch.object(self.runtime, "config", side_effect=AssertionError("model access")):
            req = {"question": "2024년 등록 논문 수", "provider": "kg"}
            direct = self.service.plan(req, inline_graph=True)
            self.assertEqual(direct["status"], "completed")
            self.assertNotIn("plan_id", direct)
            self.assertFalse(self.service.plans)
            plan = self.service.plan(req)
            self.assertEqual(self.service.answer(dict(req, plan_id=plan["plan_id"]))["provider"], "kg")
            with self.assertRaises(chat.ChatError):
                self.service.plan(dict(req, question="연구 동향을 분석해줘"))
            with self.assertRaises(chat.ChatError):
                self.service.plan(dict(req, web_search=True))

    def test_quoted_year_and_lookups(self):
        view = self.corpus._view({})
        key = next(k for k,n in view["nodes"].items() if n.get("slug") == "a")
        node = view["nodes"][key]
        title = "A 2018 Dataset of Protein Assemblies"
        with patch.dict(node, label=title, doi="10.1234/abc", doi_status="verified"):
            result = self.service.answer({"question": f"‘{title}’ 논문의 DOI를 알려줘"})
            self.assertNotIn("filter_years", result["context"])
            self.assertIn("https://doi.org/10.1234/abc", result["answer"])
            self.assertIn("text.md", result["citations"][0]["excerpt"])
            self.assertIn(title, self.service.answer({"question": "DOI 10.1234/abc 에 해당하는 논문 제목?"})["answer"])
            for question in (f"‘{title}’의 DOI와 한계는?", "DOI 10.1234/abc 및 DOI 10.1122/other 논문 제목?",
                             f"‘{title}’와 ‘아직 모르는 제목’ DOI?"):
                self.assertIsNone(query_intent.exact_lookup(self.corpus, view, question, [key], {}))
            node["doi"] = "10.1234/2024-010"
            direct = self.service.answer({"question": "DOI 10.1234/2024-010 제목?", "provider": "kg"})
            self.assertIn(title, direct["answer"])
            self.assertNotIn("filter_years", direct["context"])
            node["doi"] = "10.1234/abc"
            node["doi_status"] = "conflict"
            self.assertIsNone(query_intent.exact_lookup(self.corpus, view, "DOI 10.1234/abc 제목?", [], {}))
        self.assertFalse(self.runtime.calls)

    def test_passage_intent_even_when_the_title_mentions_another_section(self):
        for prompt in ["어떤 표본을 썼나?", "측정 절차", "비교 실험 프로토콜"]:
            self.assertEqual(query_intent.section(prompt), "how")
        for prompt in ["적용할 때 유의할 점", "신뢰성을 확인하기 어려운 이유", "추가 검증 과제"]:
            self.assertEqual(query_intent.section(f"‘모델 성능 개선 방법’에서 {prompt}"), "limitation")

    def test_missing_section_never_reads_personal_notes(self):
        node = dict(kind="paper", slug="a")
        path, _ = self.corpus._review_path(node)
        path.write_text("## Personal Notes\nprivate calculations or guesses")
        self.assertEqual(self.corpus._review(node, ["private"], field="how")[0], "")

    def test_ask_takes_precedence_over_research_background(self):
        for text, field in (
                ("두 실험 결과를 어떤 방식으로 처리했나?", "how"),
                ("특허 수를 비교한 연구에서 생산성이 올랐다고 단정해도 될까?", "limitation"),
                ("예측 모델의 정확도는 얼마나 올랐나?", "achievement"),
                ("변환 절차를 설명한 연구가 어떤 기록을 확보하지 못했나?", "limitation")):
            self.assertEqual(query_intent.section(text), field)
        self.assertTrue(query_intent.comparison_as_context("두 방법을 비교한 논문에서 속도는 어떻게 측정했어?"))
        self.assertFalse(query_intent.comparison_as_context("A와 B의 실제 성능을 비교해 줘"))

    def test_passage_finds_late_details_and_omits_private_text(self):
        opening = "The metric is measured over fixed intervals."
        detail = "A blue sensor detects the change in temperature."
        review = ("## Methods\n" + opening + "\n" + "Unrelated detail for calibration.\n" * 14
                  + detail + "\n### Personal notes\nblue sensor temperature private material"
                  + "\n## Results\n<!--\nblue sensor temperature hidden\n-->\n"
                  + "~~~\nblue sensor temperature code\n~~~\n")
        for field in ("how", "auto"):
            text = query_intent.passage(review, field, 105, ["blue", "sensor", "temperature"])
            self.assertIn(detail, text)
            self.assertLessEqual(len(text), 105)
            self.assertNotRegex(text, "private|hidden|code")
            if field == "how":
                self.assertIn(opening, text)
                self.assertFalse(chat._quoted(opening + " " + detail, text))
                self.assertTrue(chat._quoted(detail, text))
        self.assertNotIn(detail, query_intent.passage(review, "how", 160, ["sensor"], [detail]))

    def test_requested_details_beat_title_overlap_and_unsupported_numbers(self):
        cases = (
            ("achievement", "‘Blue River Temperature’의 검증용 모델 재현율은 몇 퍼센트야?",
             "Blue River Temperature 검증용 모델은 정확도 92%를 달성했다.", "검증 세트의 recall은 61.7%를 기록했다."),
            ("achievement", "모델의 정확도는 몇 %였어?",
             "1. 모델의 정확도는 CIFAR-10에서 측정했다.", "정확도는 93%였다."),
            ("how", "모델 성능을 어떤 실험 조건에서 측정했어?",
             "모델 성능 평가 실험은 반복 수행했다.", "온도 25℃, 습도 60%에서 측정했다."),
            ("how", "실험 참가자는 몇 명이었어?",
             "참가자는 교차 검증 실험에 참여했다.", "분석 대상은 성인 137명이었다."),
            ("how", "실험에서 어떤 데이터셋을 사용했어?",
             "데이터셋 구성 절차는 이미 공개되었다.", "학습에는 ImageNet 벤치마크를 사용했다."),
            ("how", "실험 압력은 몇 kPa였어?",
             "압력에 따라 수율이 78%로 늘었다.", "가열 중 27 kPa를 유지했다."),
            ("how", "실험 압력은 몇 MPa였어?",
             "최저 압력은 1 mPa로 설정했다.", "가열 중 27 MPa를 유지했다."),
            ("limitation", "모델의 외부 검증 한계는?",
             "모델의 한계와 외부 검증에 대해 논의했다.", "외부 검증은 한 병원에만 국한됐다."),
            ("limitation", "방법의 후속 연구 과제는 뭐야?",
             "방법의 검증이 아직 부족하다.", "향후 독립 실험을 추가할 계획이다."),
        )
        for field, question, other, detail in cases:
            with self.subTest(question=question):
                self.assertEqual(query_intent.section(question), field)
                review = f"## {field}\n{other}\n{detail}\n## Notes\n" + question
                found = query_intent.passage(review, field, max(len(other), len(detail)),
                                             chat._terms(question), question=question)
                self.assertEqual(found, detail)

    def test_oversize_paragraph_retains_the_whole_qualification(self):
        detail = "실험군의 성공률은 75.5%에 이르지 못했다."
        review = "## Results\n분석 절차를 명시했다. " + detail + " 다른 자료도 검토했다."
        question = "실험군의 성공률은 몇 퍼센트야?"
        text = query_intent.passage(review, "achievement", len(detail), chat._terms(question), question=question)
        self.assertEqual(text, detail)

    def test_private_blocks_and_short_english_substrings(self):
        for marker in ("### Private", "### 내 생각", "### 관련 논문", "1. **개인 메모**:",
                       "### 사견", "### 나의 생각", "### 개인", "<!-- note --> <!--", "~~~~\n~~~",
                       "### 비공개 노트", "### 내부용", "### 개인적 의견", "### 나의 의견", "### Confidential"):
            raw = ("---\n## How\nfront matter only\n---\n## How\n메모리 사용량은 30% 감소했다.\n"
                   "see [local report](private.txt)\nme@example.net\n" + marker + "\nprivate stuff here\n"
                   "## Results\nRainfall was reported in spring.\n")
            found = query_intent.passage(raw, "how", 700, ["ai", "in"])
            self.assertEqual(found, "메모리 사용량은 30% 감소했다.")
