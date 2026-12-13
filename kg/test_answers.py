"""Offline regression tests for the structure, image adapters and skill export."""
import base64
import io
import json
import tempfile
import unittest
import zipfile
from pathlib import Path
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

    def test_table_preserves_complete_sentences(self):
        start = "실험군과 대조군의 차이를 재분석한 결과 " * 3
        finding = start + "E. coli에서 관측한 상대 개선율은 25.2%였다. 다른 조건은 검증되지 않았다."
        view = views.build("연구 현황", {"retrieval": "institution-survey"},
            [dict(source_id="G1", text="관측 결과\n"+finding, columns=["관측 결과", finding], quote="인용")],
            [citation(date="2026-05-01")])
        cells = view["rows"][0]["cells"]
        self.assertEqual(cells[2], start + "E. coli에서 관측한 상대 개선율은 25.2%였음\n다른 조건은 검증되지 않았음")
        self.assertEqual(export.table_row(cells)[2], cells[2].splitlines()[0])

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
            gpt.assert_not_called()
        with patch.object(pictures,"banana",side_effect=RuntimeError()) as pb, \
             patch.object(pictures,"png",side_effect=lambda x:x), patch.object(pictures,"gpt_image",return_value=b"ok") as gpt:
            self.assertEqual(pictures.illustrate(view,"banana")[0],"GPT Image")
            self.assertEqual(pb.call_count,2)
            gpt.assert_called_once()
        with patch.object(pictures,"claude_svg",return_value=b"<svg/>") as svg, patch.object(pictures,"banana") as pb:
            self.assertEqual(pictures.illustrate(view,"claude")[:2],("Claude","image/svg+xml"))
            svg.assert_called_once()
            pb.assert_not_called()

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
