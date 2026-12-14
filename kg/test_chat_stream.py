"""Exercise the real HTTP handler and plan lifecycle on an in-memory connection."""
from io import BytesIO
import json
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from kg import answer_service, serve, test_snapshot_requests


class ChatStreamTests(unittest.TestCase):
    def setUp(self):
        case = test_snapshot_requests.SnapshotRequests()
        self.addCleanup(case.doCleanups)
        case.setUp()
        self.case = case
        self.server = SimpleNamespace(server_address=("127.0.0.1", 8888), outputs=answer_service.AnswerService())
        plan = case.service.plan(case.body)
        self.body = dict(case.body, plan_id=plan["plan_id"])
        self.response = dict(status="completed", data=dict(claims=[
            dict(text="상세 설명입니다.", source_id="G2", quote="Alpha sensor"),
            dict(text="**결론**\n핵심 답변입니다.", source_id="G2", quote="Alpha sensor"),
        ]))
        self.enterContext(patch.object(serve.KnowledgeGraphHandler, "log_message"))
        self.enrich = self.enterContext(patch.object(serve.paper_refs, "enrich"))

    def request(self, accept=serve.CHAT_STREAM, *, origin="http://127.0.0.1:8888", disconnect=False,
                planning=False):
        self.output = []
        data = json.dumps(self.body).encode()
        route = "/api/chat/plan" if planning else "/api/chat"
        raw = (f"POST {route} HTTP/1.1\r\nHost: 127.0.0.1:8888\r\nOrigin: {origin}\r\n"
               "Prefer: return=representation\r\n"
               f"Accept: {accept}\r\nContent-Type: application/json\r\nContent-Length: {len(data)}\r\n\r\n")
        sock = Mock()
        sock.makefile.return_value = BytesIO(raw.encode() + data)

        def send(packet):
            if disconnect and packet.startswith(b"{"):
                raise BrokenPipeError
            self.output.append(packet)

        sock.sendall.side_effect = send
        serve.KnowledgeGraphHandler(sock, ("127.0.0.1", 111), self.server, kg_root=self.case.root,
                                    papers_root=self.case.papers, report_bridge=None, chat_service=self.case.service)
        headers, body = b"".join(self.output).split(b"\r\n\r\n", 1)
        self.headers = headers.decode()
        return [json.loads(line) for line in body.splitlines()]

    def test_planning_shows_public_matches_before_model_call(self):
        alpha = self.case.papers / "Alpha"
        alpha.mkdir()
        (alpha / "review.md").write_text("## How\nAlpha sensor was tested with a reference signal.\n"
                                         "### 개인 메모\nprivate detail")
        self.body = dict(self.case.body, question="Alpha sensor 측정 방법")
        generate = self.case.runtime.generate
        seen = []
        def during_plan(request):
            seen.append(json.loads(self.output[-1]))
            return generate(request)
        with patch.object(self.case.runtime, "generate", side_effect=during_plan):
            early, final = self.request(planning=True)
        self.assertEqual(seen, [early])
        self.assertEqual(early["type"], "candidates")
        self.assertEqual(early["snapshot_id"], self.case.first.name)
        self.assertEqual(early["papers"], [dict(label="Alpha sensor", url="/papers/Alpha/index.html",
                                                  excerpt="Alpha sensor was tested with a reference signal.")])
        self.assertEqual(final["type"], "complete")
        self.assertIn("plan_id", final["result"])
        with patch.object(self.case.runtime, "generate") as model:
            self.assertFalse(self.request(planning=True, disconnect=True))
            model.assert_not_called()

    def test_direct_lookup_in_plan_stream_never_needs_a_provider(self):
        self.body = dict(self.case.body, question="전체 등록 논문 수", provider="kg")
        with patch.object(self.case.runtime, "generate") as model:
            event, = self.request(planning=True)
        model.assert_not_called()
        self.assertEqual(event["type"], "complete")
        self.assertEqual(event["result"]["provider"], "kg")
        self.assertIn("1편", event["result"]["answer"])

    def test_evidence_precedes_generation_and_cited_lead_precedes_details(self):
        checkpoints = []

        def generate(_request):
            checkpoints.append(json.loads(self.output[-1]))
            return self.response

        self.enrich.side_effect = lambda *_: checkpoints.append(json.loads(self.output[-1]))
        with patch.object(self.case.runtime, "generate", side_effect=generate) as runtime:
            events = self.request()
        runtime.assert_called_once()
        self.assertEqual([event["type"] for event in events], ["evidence", "conclusion", "section", "complete"])
        self.assertEqual(checkpoints, [events[0], events[2]])
        self.assertEqual(events[0]["first"], {"id": "G2", "label": "Alpha sensor"})
        self.assertEqual(events[0]["paper_count"], 1)
        self.assertIn("핵심 답변입니다. [G2]", events[1]["text"])
        self.assertEqual(events[1]["citations"], [events[0]["first"]])
        self.assertIn("상세 설명", events[2]["text"])
        self.assertTrue(all(e["snapshot_id"] == self.case.first.name for e in events))
        final = events[-1]["result"]
        self.assertIn(final["answer_id"], self.server.outputs.answers)
        self.assertEqual(final["answer"], events[2]["text"] + "\n\n" + events[1]["text"])
        self.assertIn("Content-Type: application/x-ndjson", self.headers)
        self.assertIn("Cache-Control: no-store", self.headers)
        self.assertNotIn("Content-Length:", self.headers)

    def test_json_compatibility_and_replayed_plan(self):
        result, = self.request("application/json")
        self.assertIn("Content-Type: application/json", self.headers)
        self.assertIn("answer_id", result)
        error, = self.request()
        self.assertIn("409", self.headers)
        self.assertIn("만료", error["error"])
        self.assertEqual(len(self.case.runtime.requests), 1)

    def test_no_partial_model_claim_or_provider_exception_escapes(self):
        self.response["data"]["claims"][-1].update(text="private claim", quote="invalid quotation")
        self.case.runtime.response = self.response
        events = self.request()
        self.assertEqual([e["type"] for e in events], ["evidence", "error"])
        self.assertNotIn("private claim", str(events))
        self.assertNotIn("상세 설명", str(events))
        self.assertFalse(self.server.outputs.answers)
        self.body["plan_id"] = self.case.service.plan(self.case.body)["plan_id"]
        with patch.object(self.case.runtime, "generate", side_effect=RuntimeError("private exception")):
            events = self.request()
        self.assertEqual(events[-1]["status"], 500)
        self.assertNotIn("private exception", str(events))

    def test_disconnected_or_cross_origin_requests_never_start_generation(self):
        self.request(origin="https://invalid.example")
        self.assertIn("403", self.headers)
        self.assertFalse(self.request(disconnect=True))
        self.assertFalse(self.case.runtime.requests)

    def test_changed_snapshot_drops_answer_and_handle(self):
        def generate(_request):
            self.case.activate(self.case.second)
            return self.response
        with patch.object(self.case.runtime, "generate", side_effect=generate):
            events = self.request()
        self.assertEqual([e["type"] for e in events], ["evidence", "error"])
        self.assertEqual(events[-1]["status"], 409)
        self.assertFalse(self.server.outputs.answers)

    def test_only_accepted_cited_paragraphs_have_live_previews(self):
        result = dict(status="completed", answer="분석 [G1]\n\n누락 [G3]\n\n본문\n\n근거 [G2]",
                      citations=[dict(id="G1", label="자료", excerpt="확인함"), dict(id="G2", label="근거")])
        self.assertEqual([item["text"] for _, item in serve._chat_sections(result)], ["분석 [G1]"])
        self.assertFalse(list(serve._chat_sections(dict(result, status="insufficient-data"))))


if __name__ == "__main__":
    unittest.main()
