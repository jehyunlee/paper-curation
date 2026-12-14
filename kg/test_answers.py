"""Offline regression tests for the structure, image adapters and skill export."""
import base64
import io
import json
import tempfile
import unittest
import zipfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from xml.etree import ElementTree

from kg import answer_export as export, answer_images as pictures, answer_views as views, answer_text
from kg.answer_service import AnswerService


def citation(sid="G1", **values):
    return {"id":sid, "kind":"paper", "label":"논문 "+sid, "excerpt":"A causes B", **values}


def example():
    refs = [citation(), citation("G2")]
    claims = [{"source_id":"G1", "text":"A → B", "quote":"A causes B"},
              {"source_id":"G2", "text":"B → C", "quote":"B leads to C"}]
    view = views.build("원인과 결과", {"retrieval":"general"}, claims, refs)
    return dict(status="completed", answer="전환을 유발합니다. [G1]\n\n다음 결과가 나타났습니다. [G2]",
                citations=refs, presentation=view)


class SentenceTests(unittest.TestCase):
    def test_endings_and_qualifiers(self):
        for text, expected in [
            ("연구 목표다.", "연구 목표임"), ("확인된 결과가 아니다.", "확인된 결과가 아님"),
            ("효과가 없었다.", "효과가 없었음"), ("판단하기 어렵습니다.", "판단하기 어려움"),
            ("기준을 만든다.", "기준을 만듦"), ("추가 검증이 필요하다.", "추가 검증이 필요함"),
            ("비용을 낮춥니다.", "비용을 낮춤"), ("유의한 차이가 없다.", "유의한 차이가 없음"),
            ("확인되지 않았습니다.", "확인되지 않았음"), ("관계 분석", "관계 분석"),
            ("추가 실험을 진행하고…", "세부 내용 확인 필요"),
            ("확인했습니다...", "확인했음")]:
            with self.subTest(text=text):
                self.assertEqual(answer_text.nominal(text), expected)

    def test_noun_endings_in_da_pass_the_centre_lint(self):
        for text, expected in [
            # A model's survey paragraph ended with '성과다'; '…과다' used to stay and failed the build.
            ("자동 과학의 이론적 한계를 넓히는 성과다.", "자동 과학의 이론적 한계를 넓히는 성과"),
            ("이번 결과다", "이번 결과"), ("가장 큰 효과다.", "가장 큰 효과"),
            ("공동 연구의 소속은 캐나다", "공동 연구의 소속은 캐나다임"), ("공급 과다", "공급 과다임"),
            # The lint reads every clause, so a stop inside one statement is nominalised too.
            ("성능을 높였다. 다만 비용이 늘었다", "성능 향상. 다만 비용이 늘었음")]:
            with self.subTest(text=text):
                self.assertEqual(export.nominal(text), expected)
                self.assertIsNone(export._DA_ENDING.search(export.nominal(text)))
        self.assertEqual(export.table_row(["결과다", "정확도가 올랐다. 근거는 표 2."]), ["결과", "정확도가 올랐음"])

    def test_failed_build_names_the_rule_but_not_the_text(self):
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp)
            self.assertIn("양식 또는 인용 검사", export._build_failure(work))
            (work / "out").mkdir()
            (work / "out" / "lint.txt").write_text(
                "통계\n\n오류 3건\n[II.3 #2 bullet dash] '~다/~니다' 종결 금지 :: 비공개 본문 문장\n"
                "[I 개요 #2 table] 2행 빈 칸\n[요약] 요약 상자는 3~5개 (현재 2)\n\n경고 0건\n", encoding="utf-8")
            message = export._build_failure(work)
        self.assertIn("[II.3 #2 bullet dash] '~다/~니다' 종결 금지", message)
        self.assertIn("[I 개요 #2 table] 2행 빈 칸", message)
        self.assertIn("외 1건", message)
        self.assertNotIn("비공개 본문", message)

    def test_report_never_refers_to_its_input_batch_or_branches(self):
        for text, expected in [
            ("이 배치의 방법론은 그래프 신경망을 씀.", "방법론은 그래프 신경망을 씀."),
            ("이 배치에서는 A가 B를 개선함.", "A가 B를 개선함."),
            ("이번 배치 논문들은 검증 자료를 공개함.", "검증 자료를 공개함."),
            ("이 배치 전반에서 데이터 부족이 병목임.", "데이터 부족이 병목임."),
            ("현재 상세 배치의 논문은 둘임.", "논문은 둘임."),
            ("세 갈래로 나눼.", "세 범주로 나눼."),
            # A batch or a layout that belongs to the research stays.
            ("로프 경로 배치를 최적화함.", "로프 경로 배치를 최적화함."),
            ("이 배치도는 센서 위치를 보여 줌.", "이 배치도는 센서 위치를 보여 줌."),
            ("각 배치에서 기울기를 계산함.", "각 배치에서 기울기를 계산함."),
            ("전체 배치를 쓰는 경사 하강과 비교함.", "전체 배치를 쓰는 경사 하강과 비교함."),
            ("이 배치 정규화 기법을 씀.", "이 배치 정규화 기법을 씀."),
            ("갈래꽃 식물의 분류를 다룸.", "갈래꽃 식물의 분류를 다룸.")]:
            with self.subTest(text=text):
                self.assertEqual(answer_text.without_meta(text), expected)

    def test_table_preserves_complete_sentences(self):
        start = "실험군과 대조군의 차이를 재분석한 결과 " * 3
        finding = start + "E. coli에서 관측한 상대 개선율은 25.2%였다. 다른 조건은 검증되지 않았다."
        view = views.build("연구 현황", {"retrieval": "institution-survey"},
            [dict(source_id="G1", text="관측 결과\n"+finding, columns=["관측 결과", finding], quote="인용")],
            [citation(date="2026-05-01")])
        cells = view["rows"][0]["cells"]
        self.assertEqual(cells[2], start + "E. coli에서 관측한 상대 개선율은 25.2%였음\n다른 조건은 검증되지 않았음")
        self.assertEqual(export.table_row(cells)[2], start + "E. coli에서 관측한 상대 개선율은 25.2%")

    def test_long_summary_and_table_remain_complete(self):
        result = example()
        long = "기존 측정 방식과 새로 제안한 방식에서 얻은 결과를 비교하고 " * 5
        result["answer"] = long + "일관된 개선을 확인하지 못했습니다. [G1]\n\n"+long+"차이가 없었습니다. [G2]"
        result["presentation"]["rows"][0]["cells"][1] = long + "일관된 개선을 확인하지 못했습니다."
        with tempfile.TemporaryDirectory() as work:
            export.prepare(Path(work), "긴 응답", result, [])
            draft = json.loads((Path(work)/"draft.json").read_text())
        self.assertEqual(draft["summary"][1]["text"], long + "차이가 없었음")
        self.assertEqual(draft["sections"][0]["blocks"][1]["rows"][0][1], long+"일관된 개선을 확인하지 못했음")
        self.assertNotRegex(json.dumps(draft, ensure_ascii=False), r"…|\.{3}")

    def test_attached_file_keeps_its_name_and_count_in_export(self):
        result = example()
        result["citations"][0].update(kind="file", label="실험 메모.txt")
        with tempfile.TemporaryDirectory() as work:
            export.prepare(Path(work), "첨부파일 검토", result, [])
            sources = json.loads((Path(work)/"sources.json").read_text())
            draft = json.loads((Path(work)/"draft.json").read_text())
        self.assertEqual(sources["S1"]["title"], "실험 메모.txt")
        self.assertIn("첨부파일 1개", str(draft["summary"]))

    def test_comparison_summary_uses_joint_conclusion(self):
        result = example()
        result["context"] = {"retrieval": "paper-comparison"}
        result["answer"] = ("첫째는 가설을 생성한다. 이후 검증한다. 두 연구의 검증 범위가 다릅니다. [G1] [G2]\n\n"
                            "방법이 다르다. 둘 간 계승 관계는 확인되지 않았다. [G1] [G2]")
        with tempfile.TemporaryDirectory() as work:
            export.prepare(Path(work), "두 연구의 관계", result, [])
            summary = json.loads((Path(work)/"draft.json").read_text())["summary"]
        self.assertEqual(summary[0]["text"], "두 연구의 검증 범위가 다름")
        self.assertEqual(summary[1]["text"], "둘 간 계승 관계는 확인되지 않았음")


class DiagramTests(unittest.TestCase):
    def test_direction_and_chain(self):
        graph, = example()["presentation"]["figures"]
        self.assertEqual(graph["kind"], "directed")
        self.assertEqual([(e["a"], e["b"]) for e in graph["edges"]], [("A","B"),("B","C")])

    def test_no_causation_from_order_or_negation(self):
        for quote in ["B causes A", "A and B are related", "A does not cause B",
                      "A may lead to B", "A가 B를 유발하지 않음", "A precedes B"]:
            view = views.build("인과관계", {"retrieval":"general"},
                [dict(source_id="G1", text="A → B", quote=quote)], [citation()])
            self.assertEqual(view["figures"], [])
        self.assertTrue(views._cause("온도","변화","온도가 변화를 유발했다."))
        self.assertFalse(views._cause("A","B","A is caused by B."))
        view = views.build("영향", {"retrieval":"general"},
            [dict(source_id="G1",text="빛이 변화를 유발합니다.",quote="빛이 변화를 유발했다.")], [citation()])
        self.assertEqual(view["figures"][0]["kind"],"directed")
        self.assertEqual(view["figures"][0]["edges"][0]["a"],"빛")

    def test_parallel_never_draws_arrow(self):
        view = views.build("공통점", {"retrieval":"general"},
            [dict(source_id="G1",text="생성 — 평가",quote="생성과 평가")], [citation()])
        graph, = view["figures"]
        self.assertEqual(graph["kind"], "undirected")

    def test_contrast_general_and_pair(self):
        view = views.build("차이", {"retrieval":"general"},
            [dict(source_id="G1",text="방법 | A | B\n생성 | 평가",quote="생성과 평가")], [citation()])
        self.assertEqual(view["columns"], ["비교 기준","A","B"])
        self.assertEqual(view["rows"][0]["cells"], ["방법","생성","평가"])
        ctx = dict(retrieval="paper-comparison", comparison_names=["Co-Scientist","ScientistTwo"],
                   shared_nodes=[{"label":"Google"}], unconfirmed_institutions=["Novel"])
        view = views.build("비교",ctx,[dict(source_id="G2",text="방법\n생성 평가",columns=["방법","생성","평가"])],
                           [citation(),citation("G2"),citation("G3")])
        self.assertEqual(view["rows"][0]["refs"],["G2","G3"])
        self.assertNotIn('Novel', json.dumps(view))
        self.assertEqual(len(view["figures"][0]["edges"]),2)

    def test_undated_paper_stays_in_table(self):
        refs = [citation("G2",date="2026"), citation("G3",date="날짜 미상"),citation("G4",date="2024-03")]
        claims = [dict(source_id=r["id"],text="**연구**\n결과",columns=["연구","결과"],quote="a") for r in refs]
        view = views.build("연구 현황", {"retrieval":"institution-survey"},claims,refs)
        self.assertEqual([e["date"] for e in view["figures"][0]["events"]],["2024-03","2026"])
        self.assertEqual(view["rows"][-1]["cells"][0],"날짜 미상")


class SectionFigureTests(unittest.TestCase):
    def setUp(self):
        from PIL import Image
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.work = Path(folder.name)
        self.papers = self.work / "papers"
        self.result = example()
        for i, _ in enumerate(self.result["citations"], 1):
            directory = self.papers / str(i)
            (directory/"figures").mkdir(parents=True)
            (directory/"review.md").write_text(
                f"## Methods\n![탐색 전략 {i}](figures/chart.png)\n*탐색 전략 비교 {i}*\n"
            )
            Image.new("RGB", (400, 300), ("red", "blue")[i - 1]).save(directory/"figures/chart.png")
        self.result["context"] = dict(retrieval="research-landscape",matched_count=2)
        groups = []
        rows = []
        for name, ref, explanation in [
            ("탐색 전략", "G1", "후보 공간을 단계별로 좁힘. 계산 자원을 절약함."),
            ("자원 배분", "G2", "연산 예산을 과제별로 배정함."),
        ]:
            groups.append(dict(
                title=name, count=1, refs=[ref], all_refs=[ref], representative=ref,
                reviewed=True,
                branches=[dict(
                    text=f"{name}의 세부 기술을 적용",
                    note=f"{name}의 기술 세부 사항",
                    refs=[ref],
                )],
                outline={
                    "overview": [dict(text=f"{name}의 개관을 확인", refs=[ref])],
                    "motivation": [dict(text=f"{name}의 연구 동기를 설명", refs=[ref])],
                    "approach": [dict(text=f"{name}의 접근 방식을 적용", refs=[ref])],
                    "result": [dict(text=f"{name}의 결과를 보고", refs=[ref])],
                    "limit": [dict(text=f"{name}의 한계를 명시", refs=[ref])],
                },
                example=dict(ref=ref, title=f"{name} 대표 연구", text=f"{name} 방법을 검증함.",
                             **(dict(contribution=f"{name}으로 후보 검색 비용을 줄이는 방법을 확인했습니다.",
                                     originality=f"{name}에 단계별 가지치기를 결합한 설계를 제안함.")
                                if ref == "G1" else {})),
            ))
            rows.append(dict(
                cells=[name, "1편 (50%)", f"{name} 계열", explanation], refs=[ref],
            ))
        # An Elsevier reference names the first representative; the second keeps its title.
        self.result["citations"][0]["bibliography"] = dict(
            text="A. Kim, B. Lee, Staged Search for Candidate Pruning, in: Advances in Neural Information "
                 "Processing Systems, 2026.", url="")
        self.result["presentation"]["columns"] = [
            "연구 흐름", "논문 수와 비중", "세부 방법", "설명",
        ]
        self.result["presentation"]["rows"] = rows
        self.result["presentation"]["landscape"] = dict(
            scope="선정한 연구를 방법 흐름별로 정리",
            conclusion="**흐름 간 접점**\n여러 흐름의 공통 근거를 확인함. [G1]",
            sections=groups,
        )
        self.result["answer"] = ("**가짜 흐름 · 논문 경계**\n이 마크다운은 구조화된 절을 대체하면 안 됨. [G1]\n\n"
                                 "**대표 논문 · 다른 연구**\n다른 논문 설명. [G2]")

    def prepare(self, images=()):
        export.prepare(self.work, "탐색 전략", self.result, images, papers_root=self.papers)
        return json.loads((self.work/"draft.json").read_text())["sections"]

    def test_exact_landscape_sections_table_and_ordered_outline(self):
        sections = self.prepare()
        intro, detail = sections
        self.assertEqual([section["title"] for section in sections], ["연구 흐름", "방법론별 상세"])
        self.assertEqual([sub["title"] for sub in intro["subsections"]], ["범위와 분포", "주요 방법 계열"])
        distribution = intro["subsections"][0]["blocks"]
        tables = [block for block in distribution if block["type"] == "table"]
        self.assertEqual(len(tables), 1)
        table, = tables
        self.assertEqual(table["columns"], ["연구 흐름", "논문 수와 비중", "세부 방법", "설명"])
        self.assertEqual(len(table["rows"]), 2)
        self.assertEqual(table["rows"][0][:3], ["탐색 전략", "1편 (50%)", "탐색 전략 계열"])
        self.assertEqual(table["rows"][0][3], "후보 공간을 단계별로 좁힘. 계산 자원을 절약함.")
        self.assertEqual(table["source"], "연구 흐름별 선정 자료 종합 [S1,S2]")
        families = intro["subsections"][1]["blocks"]
        self.assertEqual([block["label"] for block in families], ["탐색 전략: 1편", "자원 배분: 1편"])
        self.assertEqual(families[0]["items"][0]["kind"], "dash")
        self.assertEqual(families[0]["items"][1]["kind"], "note")
        self.assertTrue(families[0]["items"][1]["text"].startswith("※ "))
        self.assertEqual([sub["title"] for sub in detail["subsections"]], ["탐색 전략", "자원 배분"])
        for subsection in detail["subsections"]:
            self.assertEqual([block.get("label") for block in subsection["blocks"]],
                             ["개관", "동기", "접근", "결과", "한계", "대표 논문"])
            self.assertFalse([block for block in subsection["blocks"] if block["type"] == "box"])
            lead = subsection["blocks"][-1]
            self.assertEqual(lead["type"], "bullet")
            self.assertRegex(lead["text"], r"[^.]\[S\d+\]$")
            for item in lead["items"]:
                self.assertRegex(item["text"], r"\[S\d+\]$")
        first, second = (sub["blocks"][-1] for sub in detail["subsections"])
        self.assertTrue(first["text"].startswith("A. Kim, B. Lee, Staged Search for Candidate Pruning, in: "
                                                 "Advances in Neural Information Processing Systems, 2026"))
        self.assertEqual([(item["label"], item["text"].rsplit(" [", 1)[0]) for item in first["items"]],
                         [("기여점", "탐색 전략으로 후보 검색 비용을 줄이는 방법을 확인"),
                          ("독창성", "탐색 전략에 단계별 가지치기를 결합한 설계를 제안")])
        # Without notes the representative keeps its title and the analysed summary.
        self.assertTrue(second["text"].startswith("자원 배분 대표 연구"))
        self.assertEqual([item["label"] for item in second["items"]], [""])
        self.assertIn("자원 배분 방법을 검증", second["items"][0]["text"])
        exported = json.dumps(sections, ensure_ascii=False)
        self.assertNotIn("가짜 흐름", exported)
        self.assertNotIn("다른 연구", exported)
        self.assertNotIn("분석 논문", exported)
        self.assertNotIn("연구 사례", exported)
        self.assertEqual(sum(block["type"] == "table" for section in sections
                             for group in [section["blocks"], *(sub["blocks"] for sub in section["subsections"])]
                             for block in group), 1)

    def test_scope_quoting_a_polite_definition_becomes_nominal_items(self):
        # The attached list defines its class politely. The centre lint rejects any '~니다' ending.
        self.result["presentation"]["landscape"]["scope"] = (
            "첨부 자료에서 분류한 논문 2편을 대상으로 함. "
            "예측 모델과 데이터셋이 여기에 들어갑니다. [G1]"
        )
        scope, = (block for block in self.prepare()[0]["subsections"][0]["blocks"]
                  if block.get("label") == "검토 범위")
        self.assertEqual(scope["text"], "첨부 자료에서 분류한 논문 2편을 대상으로 함 [S1]")
        self.assertEqual(scope["items"], [
            dict(kind="dash", label="", text="예측 모델과 데이터셋이 여기에 들어감 [S1]"),
        ])

    def test_every_inserted_figure_is_letterboxed_and_flow_scoped(self):
        from PIL import Image

        for index, ref in enumerate(self.result["citations"], 1):
            ref["url"] = f"/papers/{index}/index.html"
        self.result["presentation"]["figures"] = [dict(
            kind="mindmap", title="합성 흐름도", nodes=[dict(count=1), dict(count=1)], edges=[],
        )]
        chart = Image.new("RGB", (400, 300), "green")
        stream = io.BytesIO()
        chart.save(stream, "PNG")
        encoded = base64.b64encode(stream.getvalue()).decode()
        originals = [(self.papers / f"{index}/figures/chart.png").read_bytes() for index in (1, 2)]
        sections = self.prepare([dict(kind="local", index=0, png=encoded)])
        images = [
            (section["title"], subsection["title"], block)
            for section in sections
            for subsection in section["subsections"]
            for block in subsection["blocks"]
            if block["type"] == "image"
        ]
        self.assertEqual(len(images), 3)
        flow_images = {subsection: block for _, subsection, block in images if subsection in {"탐색 전략", "자원 배분"}}
        self.assertEqual(set(flow_images), {"탐색 전략", "자원 배분"})
        self.assertIn("[S1]", flow_images["탐색 전략"]["source"])
        self.assertIn("[S2]", flow_images["자원 배분"]["source"])
        for _, subsection, block in images:
            self.assertEqual((block["width"], block["height"]), (1600, 900))
            with Image.open(self.work / block["path"]) as frame:
                self.assertEqual(frame.size, (1600, 900))
                self.assertEqual(frame.getpixel((0, 0)), (255, 255, 255, 255))
                color = {"범위와 분포": (0, 128, 0), "탐색 전략": (255, 0, 0),
                         "자원 배분": (0, 0, 255)}[subsection]
                self.assertEqual(frame.getpixel((800, 450))[:3], color)
                self.assertEqual(frame.getpixel((199, 450)), (255, 255, 255, 255))
                self.assertEqual(frame.getpixel((200, 450))[:3], color)
                self.assertEqual(frame.getpixel((1400, 450)), (255, 255, 255, 255))
        self.assertEqual([(self.papers / f"{index}/figures/chart.png").read_bytes() for index in (1, 2)], originals)

    def test_symlinked_flow_figure_is_not_imported(self):
        for index, ref in enumerate(self.result["citations"], 1):
            ref["url"] = f"/papers/{index}/index.html"
        second = self.papers / "2/figures/chart.png"
        second.unlink()
        second.symlink_to(self.papers / "1/figures/chart.png")
        sections = self.prepare()
        detail = sections[1]
        images = {
            subsection["title"]: [block for block in subsection["blocks"] if block["type"] == "image"]
            for subsection in detail["subsections"]
        }
        self.assertEqual(len(images["탐색 전략"]), 1)
        self.assertEqual(images["자원 배분"], [])

    @unittest.skipUnless(export.BUILD.is_file() and export.PYTHON.is_file(), "local AI4S policy report installation")
    def test_landscape_hwpx_dimensions_notes_and_appendix(self):
        from PIL import Image

        for index, ref in enumerate(self.result["citations"], 1):
            ref["url"] = f"/papers/{index}/index.html"
        self.result["presentation"]["figures"] = [dict(
            kind="mindmap", title="합성 흐름도", nodes=[dict(count=1), dict(count=1)], edges=[],
        )]
        chart = Image.new("RGB", (400, 300), "green")
        stream = io.BytesIO()
        chart.save(stream, "PNG")
        encoded = base64.b64encode(stream.getvalue()).decode()
        data, _ = export.render(
            "방법론별 연구 흐름", self.result,
            [dict(kind="local", index=0, png=encoded)], papers_root=self.papers,
        )
        with zipfile.ZipFile(io.BytesIO(data)) as package:
            root = ElementTree.fromstring(package.read("Contents/section0.xml"))
            text = "".join(root.itertext())
            self.assertIn("I. 연구 흐름", text)
            self.assertIn("II. 방법론별 상세", text)
            self.assertIn("1. 범위와 분포", text)
            self.assertIn("2. 주요 방법 계열", text)
            self.assertIn("1. 탐색 전략", text)
            self.assertIn("2. 자원 배분", text)
            self.assertIn("탐색 전략의 기술 세부 사항", text)
            self.assertNotIn("* ※", text)
            self.assertIn("(대표 논문) A. Kim, B. Lee, Staged Search for Candidate Pruning", text)
            self.assertIn("(대표 논문) 자원 배분 대표 연구", text)
            self.assertIn("(기여점) 탐색 전략으로 후보 검색 비용을 줄이는 방법을 확인", text)
            self.assertIn("(독창성) 탐색 전략에 단계별 가지치기를 결합한 설계를 제안", text)
            self.assertEqual(text.count("(대표 논문)"), 2)
            self.assertNotIn("연구 사례", text)
            self.assertNotIn("분석 논문", text)
            self.assertIn("참고문헌", text)
            self.assertIn("[1]", text)
            self.assertIn("[2]", text)
            tables = [table for table in root.findall(".//{*}tbl")
                      if table.get("rowCnt") == "3" and table.get("colCnt") == "4"]
            self.assertEqual(len(tables), 1)
            preview = package.read("Preview/PrvText.txt").decode()
            self.assertIn("※ 탐색 전략의 기술 세부 사항", preview)
            self.assertNotIn("* ※", preview)
            pictures = root.findall(".//{*}pic")
            self.assertEqual(len(pictures), 3)
            for picture in pictures:
                actual = picture.find("{*}orgSz")
                displayed = picture.find("{*}curSz")
                self.assertIsNotNone(actual)
                self.assertIsNotNone(displayed)
                self.assertEqual(int(actual.get("width")) / int(actual.get("height")), 16 / 9)
                self.assertAlmostEqual(int(displayed.get("width")) / int(displayed.get("height")), 16 / 9, delta=0.002)
                image = picture.find(".//{*}img")
                with Image.open(io.BytesIO(package.read(f"BinData/{image.get('binaryItemIDRef')}.png"))) as raster:
                    self.assertEqual(raster.size, (1600, 900))


class LandscapeOverflowTests(unittest.TestCase):
    def test_many_flows_remain_one_subsection_each_and_keep_full_bibliography(self):
        result = example()
        citations = [citation()]
        groups = []
        names = [chr(0xAC00 + i) for i in range(12)]
        rows = []
        for i, name in enumerate(names, 2):
            ref = f"G{i}"
            citations.append(citation(ref))
            groups.append(dict(
                title="흐름" + name, count=1, refs=[ref], all_refs=[ref],
                representative=ref, reviewed=True,
                branches=[dict(text="세부 방법을 적용", note="기술 메모", refs=[ref])],
                outline={key: [dict(text=f"{key} 내용을 확인", refs=[ref])]
                         for key in ("overview", "motivation", "approach", "result", "limit")},
                example=dict(ref=ref, title="대표" + name, text="대표 방법을 검증함."),
            ))
            rows.append(dict(cells=["흐름" + name, "1편", "방법 " + name, "설명 " + name], refs=[ref]))
        result["citations"] = citations
        result["context"] = dict(retrieval="research-landscape", matched_count=len(groups))
        result["answer"] = "**마크다운 경계는 무시**\n가짜 흐름과 논문을 추가하지 않음. [G1]"
        view = result["presentation"]
        view["columns"] = ["연구 흐름", "논문 수와 비중", "세부 방법", "설명"]
        view["rows"] = rows
        view["figures"] = []
        view["insights"] = dict(ending="", items=[dict(
            label="시사점", summary="선정 범위에 한정", detail="선정 자료의 해석 범위에 유의",
            refs=["G1"],
        )])
        view["landscape"] = dict(
            scope="KG에서 확인된 논문을 연구 흐름별로 분류",
            conclusion="**흐름 간 접점**\n선정 연구의 공통 영역을 확인함. [G1]",
            sections=groups,
        )

        with tempfile.TemporaryDirectory() as work:
            export.prepare(Path(work), "연구 흐름", result, [])
            draft = json.loads((Path(work) / "draft.json").read_text())

        self.assertEqual(len(draft["sections"]), 2)
        self.assertEqual([section["title"] for section in draft["sections"]], ["연구 흐름", "방법론별 상세"])
        self.assertIn("시사점", [item["label"] for item in draft["summary"]])
        detail = draft["sections"][1]
        self.assertEqual([subsection["title"] for subsection in detail["subsections"]], ["흐름" + name for name in names])
        self.assertEqual(len(detail["subsections"]), 12)
        self.assertEqual([item["label"] for item in draft["summary"] if item["label"] == "시사점"], ["시사점"])
        table, = [block for block in draft["sections"][0]["subsections"][0]["blocks"]
                  if block["type"] == "table"]
        self.assertEqual(len(table["rows"]), len(names))
        self.assertTrue(all(f"S{i}" in table["source"] for i in range(1, 14)))
        self.assertNotIn("그 밖의 연구 흐름", json.dumps(draft, ensure_ascii=False))
        self.assertNotIn("마크다운 경계", json.dumps(draft, ensure_ascii=False))


class OnlineTests(unittest.TestCase):
    def test_passive_svg(self):
        def wrap(body):
            return '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 400 300">'+body+'</svg>'
        self.assertIn(b'line', pictures.safe_svg(wrap('<line x1="1" y1="1"/>')))
        for payload in ['<script/>','<image href="https://example.org"/>','<foreignObject/>',
                        '<path onload="x"/>','<circle fill="url(https://example.org/a)"/>',
                        '<style/>','<text style="color:red"/>','<!ENTITY test "a">']:
            with self.assertRaises(ValueError):
                pictures.safe_svg(wrap(payload))

    def test_banana_recovery_and_fallback(self):
        view = example()["presentation"]
        with patch.object(pictures,"banana",side_effect=[RuntimeError(),b"ok"]) as pb, \
             patch.object(pictures,"png",side_effect=lambda x:x), patch.object(pictures,"gpt_image") as gpt:
            self.assertEqual(pictures.illustrate(view,"banana")[0],"Paper Banana")
            self.assertEqual(pb.call_count,2)
            self.assertIn("Wrap Korean labels only at spaces",pb.call_args.args[0])
            gpt.assert_not_called()
        with patch.object(pictures,"banana",side_effect=RuntimeError()) as pb, \
             patch.object(pictures,"png",side_effect=lambda x:x), patch.object(pictures,"gpt_image",return_value=b"ok") as gpt:
            self.assertEqual(pictures.illustrate(view,"banana")[0],"GPT Image")
            self.assertEqual(pb.call_count,2)
            gpt.assert_called_once()
            self.assertIn("Wrap Korean labels only at spaces",gpt.call_args.args[0])
        with patch.object(pictures,"claude_svg",return_value=b"<svg/>") as svg, patch.object(pictures,"banana") as pb:
            self.assertEqual(pictures.illustrate(view,"claude")[:2],("Claude","image/svg+xml"))
            svg.assert_called_once()
            self.assertIn("Wrap Korean labels only at spaces",svg.call_args.args[0])
            pb.assert_not_called()

    def test_brief_sends_answer_items_only(self):
        view = {"title": "검증 방법", "columns": ["자료", "핵심 내용"],
                "rows": [{"cells": [f"논문 {i}", "가" * 900 + f" 끝{i}"], "refs": [f"G{i}"]} for i in range(1, 13)],
                "figures": [{"kind": "timeline", "title": "시간순", "events": [
                                 {"date": "2025-05", "label": "스키마 사례 [G3]", "refs": ["G3"]}]},
                             {"kind": "directed", "title": "인과", "edges": [{"a": "오독", "b": "오류", "refs": ["G1"]}]},
                             {"kind": "undirected", "title": "관련", "edges": [{"a": "검사", "b": "감사", "refs": ["G2"]}]}]}
        text = pictures.brief(view)
        data = json.loads(text)
        self.assertLessEqual(len(text), pictures.BRIEF_CHARS)
        # Rows that do not fit are left out whole; the ones sent keep every word.
        self.assertTrue(0 < len(data["rows"]) < 12)
        self.assertTrue(all(row[1].endswith(f"끝{i}") for i, row in enumerate(data["rows"], 1)))
        self.assertEqual(data["figures"][0]["dated items"], [{"date": "2025-05", "label": "스키마 사례"}])
        self.assertEqual(data["figures"][1]["causes"], [{"from": "오독", "to": "오류"}])
        self.assertEqual(data["figures"][2]["related pairs"], [["검사", "감사"]])
        self.assertNotRegex(text, r"G\d|refs")
        self.assertIn("Never translate the Korean", pictures.PROMPT)
        self.assertIn("Never invent", pictures.PROMPT)

    def test_claude_svg_has_room_to_draw_and_explains_empty_replies(self):
        calls = []
        def client(reply):
            class Stream:
                __enter__ = lambda self: self
                __exit__ = lambda self, *exc: False
                get_final_message = lambda self: reply
            class Messages:
                def stream(self, **kwargs):
                    calls.append(kwargs)
                    return Stream()
            class Client:
                messages = Messages()
                __init__ = lambda self, **kwargs: None
                __enter__ = lambda self: self
                __exit__ = lambda self, *exc: False
            return Client
        svg = '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 10 10"><text x="1" y="5">가</text></svg>'
        thought = SimpleNamespace(type="thinking", thinking="plan")
        drawn = SimpleNamespace(stop_reason="end_turn", content=[thought, SimpleNamespace(type="text", text=svg)])
        with patch.object(pictures, "credential", return_value="key"):
            with patch("anthropic.Anthropic", client(drawn)):
                self.assertIn("가".encode(), pictures.claude_svg("draw"))
            self.assertEqual(calls[-1]["max_tokens"], pictures.SVG_TOKENS + pictures.SVG_THINKING)
            self.assertEqual(calls[-1]["thinking"], {"type": "adaptive"})
            for stop, message in (("max_tokens", "출력 한도"), ("end_turn", "돌려주지")):
                reply = SimpleNamespace(stop_reason=stop, content=[thought])
                with patch("anthropic.Anthropic", client(reply)), self.assertRaisesRegex(export.OutputError, message):
                    pictures.claude_svg("draw")

    def test_cached_answer_only_and_explicit_consent(self):
        api = AnswerService()
        saved = api.register("test",example())
        with patch.object(pictures,"illustrate",return_value=("Claude","image/svg+xml",b"safe")) as generate:
            path = "/api/answers/figure"
            req = dict(answer_id=saved["answer_id"], engine="claude")
            self.assertEqual(api.request(path,req).status,400)
            self.assertEqual(api.request(path,dict(req, allow_online=True, prompt="anything")).status,400)
            self.assertEqual(api.request(path,dict(req, allow_online=True, answer_id="other")).status,410)
            self.assertEqual(api.request(path,dict(req, allow_online=True, engine="other")).status,400)
            generate.assert_not_called()
            self.assertEqual(api.request(path,dict(req, allow_online=True)).status,200)
            generate.assert_called_once()
        self.assertEqual(api.request("/api/answers/hwpx",dict(answer_id=saved["answer_id"],path="/tmp/no")).status,400)

    @unittest.skipUnless(export.BUILD.is_file() and export.PYTHON.is_file(),"local AI4S policy report installation")
    def test_skill_builds_an_editable_table_with_figure_and_numbered_sources(self):
        from PIL import Image
        img=io.BytesIO()
        Image.new("RGB",(400,300),"white").save(img,"PNG")
        data,_=export.render("인과관계 확인",example(),[dict(kind="local",index=0,png=base64.b64encode(img.getvalue()).decode())])
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            self.assertTrue(any(name.startswith("BinData/") for name in z.namelist()))
            root=ElementTree.fromstring(z.read("Contents/section0.xml"))
            self.assertIsNotNone(root.find(".//{*}pic"))
            self.assertIsNotNone(root.find(".//{*}tbl"))
            text="".join(root.itertext())
            self.assertIn("논문 G2",text)
            self.assertIn("[1]",text)
            self.assertNotIn("[S1]",text)

    @unittest.skipUnless(export.BUILD.is_file() and export.PYTHON.is_file(),"local AI4S policy report installation")
    def test_skill_accepts_plain_and_noun_da_endings_from_a_model(self):
        result = example()
        result["answer"] = ("**자동 과학의 한계**\n정확도가 올랐다. 그리고 비용도 줄었다. 이론적 한계를 넓히는 "
                            "성과다. [G1]\n\n다음 결과다. [G2]")
        data, _ = export.render("자동 과학 동향", result, [])
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            text = "".join(ElementTree.fromstring(z.read("Contents/section0.xml")).itertext())
        self.assertIn("이론적 한계를 넓히는 성과", text)
        self.assertNotIn("성과다", text)
