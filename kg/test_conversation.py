"""Continuation scope and citations use only completed turns in this KG session."""
import unittest
from unittest.mock import patch

from kg import conversation, query_scope


class ConversationTests(unittest.TestCase):
    def setUp(self):
        self.store = conversation.ConversationStore()
        self.scope = dict(mode="topic", topic="ai4s", snapshot_id="snapshot-a")
        self.value = dict(scope=self.scope, question="#ai4s 2025년 논문은?")
        self.result = dict(status="completed", provider="kg", context={}, answer="PRIVATE [G99]",
                           citations=[dict(id="G1", kind="graph", node_id=None),
                                      dict(id="G2", kind="paper", node_id="n3"),
                                      dict(id="G3", kind="file", node_id=None),
                                      dict(id="G4", kind="paper", node_id="n7")])
        self.turn = dict(self.value, continuation_id=self.store.remember(self.value, self.result))

    def test_followups_exceed_prompt_history_but_still_resolve_the_initial_scope(self):
        turn = self.turn
        for _ in range(6):
            request = dict(turn, question="그중 연구 방법은?")
            turn = dict(request, continuation_id=self.store.remember(request, self.result))
        history = self.store.history(turn, [dict(role="assistant", content="#other 2024년")])
        self.assertEqual(len(history), 7)
        self.assertEqual({item["role"] for item in history}, {"user"})
        scope = query_scope.resolve(None, dict(self.scope, catalog_topics=[{"id": "ai4s"}]), "그중 한계는?", history)
        self.assertEqual(scope.topics, ["ai4s"])
        self.assertIn("2025년", scope.question)
        self.assertNotIn("PRIVATE", str(history))
        for i in range(25):
            turn = dict(turn, continuation_id=self.store.remember(dict(turn, question=str(i)), self.result))
        self.assertEqual([item["content"] for item in self.store.history(turn, [])], list(map(str, range(5, 25))))

    def test_immutable_branches_do_not_mix_earlier_or_client_provided_references(self):
        self.assertRegex(self.turn["continuation_id"], r"^[A-Za-z0-9_-]{32}$")
        self.result["citations"][1]["node_id"] = "n11"
        branch = dict(self.turn, question="이 중 한 편만")
        token = self.store.remember(branch, dict(self.result, citations=self.result["citations"][1:2]))
        self.assertNotEqual(token, self.turn["continuation_id"])
        current = dict(branch, continuation_id=token, history=[dict(role="assistant", content="n42 [G4]")])
        self.assertEqual(self.store.referenced_papers(current, "이 논문의 방법은?"), ("n11",))
        with self.assertRaisesRegex(ValueError, "번호"):
            self.store.referenced_papers(current, "[G4]의 방법은?")
        history = self.store.history(current, [])
        history[0]["content"] = "MUTATED"
        self.assertEqual(self.store.history(self.turn, []), [dict(role="user", content=self.value["question"])])
        self.assertEqual(self.store.referenced_papers(self.turn, "[G2]의 방법은?"), ("n3",))

    def test_explicit_refs_count_papers_in_display_order_and_reject_nonpapers(self):
        for question, expected in (
            ("앞서 제시한 두 논문에서", ("n3", "n7")), ("위 논문들의 한계", ("n3", "n7")),
            ("방금 인용한 논문만", ("n3", "n7")), ("[G2] 논문의 방법은?", ("n3",)),
            ("두 번째 논문만", ("n7",)), ("[G4]와 [G2] 그리고 [G4]", ("n7", "n3")),
            ("첫 번째와 두 번째 논문을 비교", ("n3", "n7")),
        ):
            with self.subTest(question=question):
                self.assertEqual(self.store.referenced_papers(self.turn, question), expected)
        for question in ("[G1]", "[G3]", "[G2]와 [G99]", "세 번째 논문", "위 세 논문", "이 논문은?"):
            with self.subTest(question=question), self.assertRaises(ValueError):
                self.store.referenced_papers(self.turn, question)
        for question in ("상위 논문을 추천", "두 논문을 비교", "위 논문들 말고 다른 연구", "새 질문, 이 논문"):
            self.assertIsNone(self.store.referenced_papers(self.turn, question))
        selected = dict(self.turn, scope=dict(self.scope, selected_id="n34"))
        self.assertIsNone(self.store.referenced_papers(selected, "이 논문을 분석해줘"))

    def test_pivot_keeps_explicit_selection_even_if_last_answer_cited_only_one(self):
        self.assertIsNone(self.store.referenced_papers(self.turn, "결과는?"))
        request = dict(self.turn, question="[G2]와 [G4] 논문의 한계는?")
        result = dict(self.result, citations=self.result["citations"][1:2])
        current = dict(request, continuation_id=self.store.remember(request, result))
        self.assertEqual(self.store.referenced_papers(current, "결과는?"), ("n3", "n7"))
        self.assertEqual(self.store.referenced_papers(current, "그중 연구 방법은?"), ("n3", "n7"))
        self.assertEqual(self.store.referenced_papers(current, "첫 번째 논문만"), ("n3",))
        for text in ("새 질문, 결과는?", "로봇 논문 추천해 줘", "#robotics 연구 방법은?", "전체 KG에서 찾아줘"):
            self.assertIsNone(self.store.referenced_papers(current, text))

    def test_comparison_selection_is_branch_local_bound_to_files_and_revision(self):
        scope = query_scope.Resolution("원래 비교", ["a", "b"], "compare", cutoff=2026,
                                       groups={"a": {"one"}, "b": {"two", "three"}},
                                       screened={"a": frozenset(["one"]), "b": frozenset(["two"])})
        value = dict(self.value, attachments=["list-1"])
        token = self.store.remember(value, self.result, comparison=("generation", scope))
        req = dict(value, continuation_id=token)
        first = self.store.comparison(req, "generation")
        first.fields = ("의료",)
        first.screened.clear()
        first.groups["b"] = set()
        self.assertEqual(self.store.comparison(req, "generation"), scope)
        self.assertIsNone(self.store.comparison(req, "new"))
        self.assertIsNone(self.store.comparison(dict(req, scope={"mode": "overview"}), "generation"))
        for attachments in ([], ["list-2"], ["list-1", "list-2"]):
            self.assertIsNone(self.store.comparison(dict(req, attachments=attachments), "generation"))

    def test_no_cross_view_or_cross_snapshot_reuse(self):
        for change in (dict(mode="overview"), dict(topic="robotics"), dict(snapshot_id="new")):
            other = dict(self.turn, scope=dict(self.scope, **change))
            self.assertEqual(self.store.history(other, []), [])
            with self.assertRaises(ValueError):
                self.store.referenced_papers(other, "[G2]의 결과는?")

    def test_exclusions_use_the_complement_of_unique_cited_papers(self):
        for question in ("[G2] 논문은 빼고 나머지 논문들의 차이는?", "첫 번째 논문은 제외한 나머지만",
                         "그 논문들 중 첫 번째를 제외해줘", "위 논문 중 [G2]를 뺀 나머지만"):
            with self.subTest(question=question):
                self.assertEqual(self.store.referenced_papers(self.turn, question), ("n7",))
        self.assertIsNone(self.store.referenced_papers(self.turn, "위 논문들 대신 새 연구를 찾아 줘"))
        self.result["citations"].extend([dict(id="G5", kind="paper", node_id="n3"),
                                         dict(id="G6", kind="paper", node_id="n8")])
        current = dict(self.turn, continuation_id=self.store.remember(self.value, self.result))
        self.assertEqual(self.store.referenced_papers(current, "[G2]와 [G6]을 제외해 줘"), ("n7",))
        self.assertEqual(self.store.referenced_papers(current, "두 번째 논문을 빼줘"), ("n3", "n8"))
        self.assertEqual(self.store.referenced_papers(self.turn, "그 논문들의 한계"), ("n3", "n7"))

    def test_empty_unknown_or_ambiguous_exclusions_do_not_invert_scope(self):
        for question in ("[G2]와 [G4]를 제외", "첫 번째와 두 번째 논문은 빼고 나머지만",
                         "그 논문들 중 세 번째를 제외", "[G3]을 제외", "위 논문들 중 일부를 제외",
                         "[G2]만 남기고 나머지를 제외", "[G2]만 빼고 [G4]도 제외", "[G2]를 제외하지 마",
                         "[G2]를 남기고 그 논문들 중 [G4]를 제외",
                         "첫 번째 논문을 제외하고 [G4]를 다시 비교", "[G4]의 방법을 제외하고 결과만"):
            with self.subTest(question=question), self.assertRaises(ValueError):
                self.store.referenced_papers(self.turn, question)

    def test_failed_and_local_only_turns_are_not_saved_and_reset_severs_history(self):
        for change in (dict(status="insufficient-data"), dict(status="failed"), dict(context=dict(local_only=True))):
            self.assertIsNone(self.store.remember(self.turn, dict(self.result, **change)))
        token = self.store.remember(dict(self.turn, question="이전 대화는 잊고 신약 논문을 찾아 줘"), self.result)
        self.assertEqual(len(self.store.history(dict(self.turn, continuation_id=token), [])), 1)

    def test_eviction_or_restart_can_reuse_short_history_but_never_invent_paper_ids(self):
        recent = [dict(role="user", content="이전 질문")]
        store = conversation.ConversationStore(capacity=1, ttl=5)
        with patch.object(conversation.time, "monotonic", return_value=10):
            first = store.remember(self.value, self.result)
            second = store.remember(self.value, self.result)
            self.assertEqual(store.history(dict(self.value, continuation_id=first), recent), recent)
            self.assertNotEqual(store.history(dict(self.value, continuation_id=second), recent), recent)
        with patch.object(conversation.time, "monotonic", return_value=15):
            for request in (self.value, self.turn, dict(self.value, continuation_id=second)):
                self.assertEqual(store.history(request, recent), recent)
                with self.assertRaises(ValueError):
                    store.referenced_papers(request, "[G2]의 결과는?")
            request = dict(self.turn, question="그중에서 더 찾기",
                           history=[*recent, dict(role="assistant", content="이전 답변")])
            restored = store.remember(request, self.result)
            self.assertEqual(store.history(dict(self.value, continuation_id=restored), []),
                             [*recent, dict(role="user", content=request["question"])])


if __name__ == "__main__":
    unittest.main()
