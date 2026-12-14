"""Offline regression cases for review-backed concept edges."""
import tempfile
from pathlib import Path
import unittest

from kg import concepts


class ConceptsTest(unittest.TestCase):
    def setUp(self):
        workspace = tempfile.TemporaryDirectory()
        self.addCleanup(workspace.cleanup)
        self.root = Path(workspace.name)
        (self.root / "p").mkdir()
        self.review = self.root / "p" / "review.md"
        self.papers = {"p": {"title": "제목에만 나오는 Transformer"}}
        self.nodes = {"paper:p": {"id": "paper:p", "kind": "paper", "label": self.papers["p"]["title"]}}
        self.edges = {}

    def extract(self, raw):
        self.review.write_text(raw, encoding="utf-8")
        return concepts.project(self.root, self.papers, self.nodes, self.edges)

    def test_exact_sentence_scope_and_stable_id(self):
        raw = """# 제목에만 나오는 Transformer
## How
- 모델 설명이다. **GNN**을 적용했다. 성능은 다음과 같다.
- We used a graph neural network.
- We used retrieval-augmented generation.
## Achievement
We evaluated on CIFAR-10.
## Limitation & Further Study
일반화 가능성에 한계가 있다.
계산 비용이 높아 실시간 처리에 한계가 있다.
"""
        stats = self.extract(raw)
        self.assertEqual(stats, {
            "papers_scanned": 1, "reviews_missing": 0, "papers_with_concepts": 1,
            "nodes_by_kind": {"method": 2, "dataset": 1, "limitation": 2},
            "edges_by_relation": {"uses_method": 2, "uses_dataset": 1, "reports_limitation": 2,
                                  "reports_metric": 0, "uses_model": 0, "evaluated_on": 0},
        })
        self.assertEqual(self.edges["paper:p", "method:gnn", "uses_method"]["evidence"],
                         {"section": "How", "quote": "**GNN**을 적용했다.", "line": 3})
        self.assertIn("method:rag", self.nodes)
        self.assertNotIn("method:transformer", self.nodes)
        for key, edge in self.edges.items():
            self.assertEqual(key, (edge["source"], edge["target"], edge["relation"]))
            self.assertEqual(edge["provenance"], ["review.md"])
            ev = edge["evidence"]
            self.assertIn(ev["quote"], raw.splitlines()[ev["line"] - 1])
        self.assertEqual(self.extract(raw), stats)
        self.assertEqual(len(self.edges), 5)

    def test_releases_do_not_create_extra_edges(self):
        self.extract("""## Results
We evaluated on ImageNet-1K.
We tested on Fashion MNIST.
We tested on Fashion-MNIST.
We evaluated on CIFAR100.
MMLU Pro에서 성능을 측정했다.
MMLU-Pro를 사용했다.
We evaluated on Global MMLU prehistory.
We tested on HumanEval+.
""")
        self.assertEqual({edge["target"] for edge in self.edges.values()}, {
            "dataset:imagenet-1k", "dataset:fashion-mnist", "dataset:cifar-100", "dataset:mmlu-pro",
        })

    def test_models_metrics_and_benchmarks_keep_independent_evidence(self):
        raw = """## How
AlphaFold 3를 사용해 구조를 예측했다.
We used GPT-4o mini.
## Results
**GPQA Diamond**에서 정확도 평가를 수행했다.
We evaluated on SWE-bench Verified.
ROC-AUC 0.93, AUPRC 0.82를 기록했다.
AUROC를 측정했다.
We reported an F1 score of 0.87.
"""
        stats = self.extract(raw)
        self.assertEqual(stats["nodes_by_kind"], {"model": 2, "metric": 3, "benchmark": 2})
        lines = {"model:alphafold3": 2, "model:gpt-4o-mini": 3, "benchmark:gpqa-diamond": 5,
                 "benchmark:swe-bench-verified": 6, "metric:auroc": 7, "metric:auprc": 7, "metric:f1": 9}
        for node, number in lines.items():
            relation = concepts.RELATIONS[node.partition(":")[0]]
            edge = self.edges["paper:p", node, relation]
            self.assertEqual(edge["provenance"], ["review.md"])
            self.assertEqual(edge["evidence"]["line"], number)
            self.assertEqual(edge["evidence"]["quote"], raw.splitlines()[number - 1])

    def test_release_boundaries_reject_an_unknown_sibling_or_suffix(self):
        self.extract("""## Methods
We used GPT-4.8.
We used DeepSeek-V3.2.
We used GPT-4o-audio.
We used GPT-4o-mini-tuned.
We used Qwen3-4B-Instruct.
We used GPT-5 Pro.
We used GPT-4o Enhanced.
We used GPT-4.1-mini.
We used Llama 3.1 8B Instruct.
We used MegaAlphaFold2.
We evaluated on SWE-bench-Verified-Plus.
We evaluated on LIBERO-Spatial.
We evaluated on AIME 2024/25.
We evaluated on MATH500.
We reported Macro-F1 of 0.9.
""")
        self.assertEqual({e["target"] for e in self.edges.values()},
                         {"model:gpt-4.1-mini", "model:llama-3.1-8b-instruct", "benchmark:math-500"})

    def test_no_named_use_from_mention_future_comparator_or_data_source(self):
        self.extract("""## How
LLM과 벤치마크를 활용해 정확도 82%를 기록했다.
GPT-4o와 ESM-2의 문서에 대한 설명이다.
We consider using GPT-4o.
GPT-5를 사용할 계획이다.
GPT-4를 사용하지 않았다.
*GPT-4o를 이용한 선호도 평가 결과*
이전 연구는 GPT-5를 사용했다.
We tested on GPQA Diamond instead of MATH-500.
SWE-bench Verified에서 가져온 예시를 학습에 사용했다.
LIBERO 데이터셋으로 사전 학습한 모델을 적용했다.
## Results
목표 AUROC 0.90을 달성하지 못했다.
We did not report F1 of 0.91.
MAE를 사용했다.
F1 2024 시즌 결과를 예측했다.
기존 연구에서 RMSE는 0.3이었다.
## Limitation
GPT-4o를 사용해 검증하는 연구가 필요하다.
## Related Papers
We evaluated on MATH-500.
""")
        self.assertEqual(self.edges, {})

    def test_shared_predicate_is_limited_to_named_same_kind_lists(self):
        self.extract("""## Methods
AlphaFold2와 ESMFold를 활용했다.
We evaluated on GPQA Diamond, SWE-bench Lite and MATH-500.
AUROC와 AUPRC를 측정했다.
GPT-4o는 배경 설명에 등장하고 GPT-5를 호출했다.
DeepSeek-R1 및 LIBERO에서 실험했다.
GPQA와 신설 과제에 관한 설명 후 RoboCasa에서 평가했다.
""")
        self.assertEqual({e["target"] for e in self.edges.values()}, {
            "model:alphafold2", "model:esmfold", "model:gpt-5",
            "benchmark:gpqa-diamond", "benchmark:swe-bench-lite", "benchmark:math-500",
            "metric:auroc", "metric:auprc", "benchmark:libero", "benchmark:robocasa",
        })

    def test_context_is_not_a_claim_of_use_or_limitation(self):
        self.extract("""## How
기존 연구에서는 GNN을 사용했다.
Transformer 기반 모델의 역사를 서술한다.
We did not use XGBoost.
강화학습을 적용하지 않았다.
향후 CNN을 사용할 수 있다.
MMLU와 달리 내부 데이터로 평가함.
ImageNet 사전학습된 모델을 사용했다.
## Limitation
일반화 한계가 없다.
계산 비용이 높지 않음.
계산 비용이 높다는 증거가 없다.
계산 비용에 대한 논의 부족.
데이터 양에 민감하며 평가가 필요함.
재현성 추가 검증은 필요 없음.
External validation was not limited.
""")
        self.assertFalse(self.edges)

    def test_direct_use_and_unresolved_limitations_only(self):
        self.extract("""## How
ImageNet에서 사전학습된 모델을 사용했다.
ImageNet은 대표적인 데이터셋이며, 실제 평가는 CIFAR-10에서 수행했다.
GNN 사용을 고려했으나 최종적으로 CNN을 채택했다.
## Limitation
일반화 한계가 해결되었다.
재현성 문제가 해결되지 않아 검증이 부족하다.
""")
        self.assertEqual({e["target"] for e in self.edges.values()},
                         {"method:cnn", "dataset:cifar-10", "limitation:reproducibility"})
        self.assertEqual(self.edges["paper:p", "dataset:cifar-10", "uses_dataset"]["evidence"]["line"], 3)

    def test_private_or_unrelated_sections_are_ignored(self):
        stats = self.extract("""---
## How
GNN을 사용함
---
## Personal Notes
We used XGBoost.
## How
<!--
GNN을 사용함
-->
~~~
GNN을 사용함
~~~
> CNN을 사용함
![CNN을 사용함](note.png)
[[다른 논문]] GNN을 사용함
file:///Users/name GNN을 사용함
**개인 메모** GNN을 사용함
We used XGBoost.
## Achievement
### 개인 의견
MMLU에서 성능을 측정했다.
## 관련 논문
We tested on ImageNet.
## Related Papers
We used LoRA.
""")
        self.assertFalse(self.edges)
        self.assertEqual(stats["papers_with_concepts"], 0)

    def test_shared_concept_has_distinct_paper_evidence(self):
        self.papers["q"] = {"title": "Second"}
        self.nodes["paper:q"] = {"id": "paper:q", "kind": "paper", "label": "Second"}
        (self.root / "q").mkdir()
        (self.root / "q" / "review.md").write_text("## 방법\n그래프 신경망을 적용하였다.", encoding="utf-8")
        stats = self.extract("## Methods\nWe used GNNs.")
        self.assertEqual(stats["nodes_by_kind"], {"method": 1})
        self.assertEqual(stats["edges_by_relation"]["uses_method"], 2)
        self.assertEqual({e["evidence"]["section"] for e in self.edges.values()}, {"방법", "Methods"})

    def test_missing_reviews_and_symlinks_are_skipped(self):
        target = self.root / "other.md"
        target.write_text("## How\nWe used CNNs.", encoding="utf-8")
        for symlink in (False, True):
            if symlink:
                self.review.symlink_to(target)
            stats = concepts.project(self.root, self.papers, self.nodes, self.edges)
            self.assertEqual(stats["reviews_missing"], 1)
            self.assertEqual(stats["papers_scanned"], 0)
            self.assertFalse(self.edges)


if __name__ == "__main__":
    unittest.main()
