"""Small, auditable concept vocabulary extracted from public sections of review.md.

Edges describe what a review explicitly reports. The paper node supplies the title.
Quotes are unchanged substrings of one numbered line, including Markdown emphasis.
"""
from __future__ import annotations

from collections import Counter
from pathlib import Path
import re

if __package__:
    from .answer_text import sentences
else:
    from answer_text import sentences


RELATIONS = {"method": "uses_method", "dataset": "uses_dataset", "limitation": "reports_limitation",
             "metric": "reports_metric", "model": "uses_model", "benchmark": "evaluated_on"}

# Stable IDs are independent of display names. Keep benchmark releases separate.
_METHODS = {
    "gnn": ("그래프 신경망 (GNN)", r"GNNs?|graph neural networks?|그래프\s*신경망"),
    "cnn": ("합성곱 신경망 (CNN)", r"CNNs?|convolutional neural networks?|합성곱\s*신경망"),
    "transformer": ("Transformer", r"transformers?|트랜스포머"),
    "diffusion": ("확산 모델", r"diffusion models?|확산\s*모델"),
    "rag": ("검색 증강 생성 (RAG)", r"RAG|retrieval[- ]augmented generation|검색\s*증강\s*생성"),
    "reinforcement-learning": ("강화학습", r"reinforcement learning|강화\s*학습"),
    "active-learning": ("능동학습", r"active learning|능동\s*학습"),
    "contrastive-learning": ("대조학습", r"contrastive learning|대조\s*학습"),
    "bayesian-optimization": ("베이지안 최적화", r"Bayesian optimi[sz]ation|베이(?:지|즈)안?\s*최적화"),
    "random-forest": ("랜덤 포레스트", r"random forests?|랜덤\s*포레스트"),
    "xgboost": ("XGBoost", r"XGBoost"),
    "lora": ("저랭크 적응 (LoRA)", r"LoRA|low[- ]rank adaptation"),
    "mcts": ("몬테카를로 트리 탐색", r"MCTS|Monte Carlo tree search|몬테카를로\s*트리\s*탐색"),
}
_DATASETS = {
    "imagenet": ("ImageNet", r"ImageNet(?!\s+\d+K)|이미지넷"),
    "imagenet-1k": ("ImageNet-1K", r"ImageNet[- ]?1K"),
    "cifar-10": ("CIFAR-10", r"CIFAR[- ]?10"),
    "cifar-100": ("CIFAR-100", r"CIFAR[- ]?100"),
    "mnist": ("MNIST", r"(?<!Fashion )MNIST"),
    "fashion-mnist": ("Fashion-MNIST", r"Fashion[- ]MNIST"),
    "ms-coco": ("MS COCO", r"MS[- ]?COCO|COCO"),
    "squad": ("SQuAD", r"(?-i:SQuAD)"),
    "gsm8k": ("GSM8K", r"GSM8K"),
    "humaneval": ("HumanEval", r"HumanEval"),
    "mmlu": ("MMLU", r"(?<!Global )MMLU(?!\s+(?:Pro|prehistory))"),
    "mmlu-pro": ("MMLU-Pro", r"MMLU[- ]Pro"),
    "wikitext-103": ("WikiText-103", r"WikiText[- ]103"),
}
_LIMITATIONS = {
    "generalization": ("일반화 한계", r"일반화|generaliz(?:ation|ability)|generalis(?:ation|ability)"),
    "external-validation": ("외부 검증 부족", r"외부\s*(?:데이터(?:셋)?\s*)?검증|external validation"),
    "limited-data": ("데이터 규모·범위 제약",
                     r"(?:데이터(?:셋)?|표본|샘플)\s*(?:크기|규모|수|양|다양성|범위)|sample size|dataset size"),
    "computational-cost": ("계산 비용 부담",
                           r"(?:계산|연산|학습|추론|훈련)\s*비용|computational cost|compute cost"),
    "reproducibility": ("재현성 한계", r"재현성|reproducibility"),
    "interpretability": ("해석 가능성 한계", r"해석\s*가능성|해석력|interpretability"),
}

# A metric name is not an observed value. Keep values, units and qualifiers
# together in the evidence sentence instead of comparing incompatible tasks.
_METRICS = {
    "auroc": ("AUROC", r"AUROC|ROC[- ]AUC|area under the ROC curve"),
    "auprc": ("AUPRC", r"AUPRC|PR[- ]AUC|area under the precision[- ]recall curve"),
    "f1": ("F1 score", r"F1(?:[- ]?(?:score|점수|스코어))?"),
    "rmse": ("RMSE", r"RMSE|root mean squar(?:e|ed) error"),
    "mse": ("MSE", r"MSE|mean squared error"),
    # MAE alone also means Masked Autoencoder.
    "mae": ("Mean absolute error", r"mean absolute error|평균\s*절대\s*오차"),
    "bleu": ("BLEU", r"BLEU(?: score)?"),
    "rouge-l": ("ROUGE-L", r"ROUGE[- ]L"),
    "bertscore": ("BERTScore", r"BERTScore"),
    "mrr": ("MRR", r"MRR|mean reciprocal rank"),
    "psnr": ("PSNR", r"PSNR|peak signal[- ]to[- ]noise ratio"),
    "ssim": ("SSIM", r"SSIM|structural similarity index"),
    "rmsd": ("RMSD", r"RMSD|root mean squar(?:e|ed) deviation"),
    "tm-score": ("TM-score", r"TM[- ]score"),
    "plddt": ("pLDDT", r"pLDDT"),
    "dockq": ("DockQ", r"DockQ"),
    "gdt-ts": ("GDT-TS", r"GDT[-_ ]TS"),
    "dice": ("Dice coefficient", r"Dice (?:coefficient|score)|Dice\s*계수"),
}
_MODELS = {
    "alphafold2": ("AlphaFold 2", r"AlphaFold[- ]?2"),
    "alphafold3": ("AlphaFold 3", r"AlphaFold[- ]?3"),
    "esm-2": ("ESM-2", r"ESM[- ]?2"),
    "esm-3": ("ESM-3", r"ESM[- ]?3"),
    "esmfold": ("ESMFold", r"ESMFold"),
    "boltz-1": ("Boltz-1", r"Boltz[- ]1"),
    "boltz-2": ("Boltz-2", r"Boltz[- ]2"),
    "scibert": ("SciBERT", r"SciBERT"),
    "specter2": ("SPECTER2", r"SPECTER[- ]?2"),
    "dinov2": ("DINOv2", r"DINOv2"),
    "deepseek-r1": ("DeepSeek-R1", r"DeepSeek[- ]R1"),
    "deepseek-v3": ("DeepSeek-V3", r"DeepSeek[- ]V3"),
    "gpt-3.5-turbo": ("GPT-3.5 Turbo", r"GPT[- ]3\.5[- ]Turbo"),
    "gpt-4o-mini": ("GPT-4o mini", r"GPT[- ]4o[- ]mini"),
    "gpt-4o": ("GPT-4o", r"GPT[- ]4o"),
    "gpt-4-turbo": ("GPT-4 Turbo", r"GPT[- ]4[- ]Turbo"),
    "gpt-4": ("GPT-4", r"GPT[- ]4"),
    "gpt-4.1-mini": ("GPT-4.1 mini", r"GPT[- ]4\.1[- ]mini"),
    "gpt-4.1": ("GPT-4.1", r"GPT[- ]4\.1"),
    "gpt-5": ("GPT-5", r"GPT[- ]5"),
    "gpt-5.2": ("GPT-5.2", r"GPT[- ]5\.2"),
    "gpt-5.4": ("GPT-5.4", r"GPT[- ]5\.4"),
    "gpt-5.5": ("GPT-5.5", r"GPT[- ]5\.5"),
    "gpt-oss-20b": ("GPT-OSS-20B", r"GPT-OSS-20B"),
    "gpt-oss-120b": ("GPT-OSS-120B", r"GPT-OSS-120B"),
    **{f"qwen3-{n}b": (f"Qwen3-{n}B", rf"Qwen3[- ]{n}B") for n in (4, 8, 14, 32)},
    **{f"llama-3.1-{n}b-instruct": (f"Llama 3.1 {n}B Instruct", rf"Llama[- ]3\.1[- ]{n}B[- ]Instruct")
       for n in (8, 70)},
}
# Preserve legacy dataset IDs (e.g. MMLU). This vocabulary is disjoint.
_BENCHMARKS = {
    "gpqa-diamond": ("GPQA Diamond", r"GPQA[- ]Diamond"),
    "gpqa-main": ("GPQA Main", r"GPQA[- ]Main"),
    "gpqa-extended": ("GPQA Extended", r"GPQA[- ]Extended"),
    "gpqa": ("GPQA", r"GPQA"),
    "swe-bench-verified": ("SWE-bench Verified", r"SWE-bench[- ]Verified"),
    "swe-bench-lite": ("SWE-bench Lite", r"SWE-bench[- ]Lite"),
    "swe-bench-pro": ("SWE-bench Pro", r"SWE-bench[- ]Pro"),
    "swe-bench-multilingual": ("SWE-bench Multilingual", r"SWE-bench[- ]Multilingual"),
    "swe-bench": ("SWE-bench", r"SWE-bench"),
    "math-500": ("MATH-500", r"MATH[- ]?500"),
    "livecodebench": ("LiveCodeBench", r"LiveCodeBench"),
    "browsecomp": ("BrowseComp", r"BrowseComp"),
    "agentbench": ("AgentBench", r"AgentBench"),
    "scibench": ("SciBench", r"SciBench"),
    "chembench": ("ChemBench", r"ChemBench"),
    "scienceworld": ("ScienceWorld", r"ScienceWorld"),
    "arc-agi-1": ("ARC-AGI-1", r"ARC[- ]AGI[- ]1"),
    "arc-agi-2": ("ARC-AGI-2", r"ARC[- ]AGI[- ]2"),
    "medqa": ("MedQA", r"MedQA"),
    "medmcqa": ("MedMCQA", r"MedMCQA"),
    "frontiermath": ("FrontierMath", r"FrontierMath"),
    "olympiadbench": ("OlympiadBench", r"OlympiadBench"),
    "matbench-discovery": ("Matbench Discovery", r"Matbench[- ]Discovery"),
    "libero": ("LIBERO", r"LIBERO"),
    "robocasa": ("RoboCasa", r"RoboCasa"),
    **{f"casp{n}": (f"CASP{n}", rf"CASP[- ]?{n}") for n in range(13, 17)},
    **{f"aime-{y}": (f"AIME {y}", rf"AIME[- ]?{y}") for y in range(2023, 2027)},
}


def _patterns(vocabulary):
    # English boundaries allow Korean particles. Do not collapse suffixed variants.
    return [(key, label, re.compile(r"(?<![a-z0-9_+-])(?:" + pattern + r")(?![a-z0-9_+-])", re.I))
            for key, (label, pattern) in vocabulary.items()]


_METHOD = _patterns(_METHODS)
_DATASET = _patterns(_DATASETS)
_LIMITATION = _patterns(_LIMITATIONS)
_SECTIONS = {
    "how": "method", "methods": "method", "방법": "method", "연구 방법": "method",
    "achievement": "result", "results": "result", "성과": "result", "결과": "result",
    "limitation": "limitation", "limitations": "limitation", "limitation & further study": "limitation",
    "한계": "limitation", "한계점": "limitation", "한계 및 향후 연구": "limitation",
}
_PRIVATE = re.compile(
    r"(?:개인\s*(?:노트|메모|의견)|개인적|나의\s*(?:생각|메모)|personal notes?|private notes?|"
    r"관련\s*논문|related papers?|^메모\s*[:：]|^notes?\s*[:：])", re.I)
_SKIP = re.compile(
    r"^(?:[!>|<]|\*?(?:Fig(?:ure)?\.?|Table|표|그림)\s*\d)|"
    r"\[\[|\]\(|https?://|file://|zotero://|/(?:Users|home|Volumes)/|@|[<>]|\x60|…|\.{3}", re.I)
_UNCERTAIN = re.compile(
    r"선행\s*연구|기존\s*(?:연구|논문|방법)|후속\s*연구|향후|제안할|계획|할\s*수\s*있|"
    r"아닌|않|못했|못함|미사용|제외|없이|대신|대비|보다|에\s*비해|기준선|비교\s*대상|"
    r"(?:와|과)\s*달리|역사|문헌\s*(?:조사|검토)|서술|동향\s*분석|"
    r"\b(?:not|never|without|instead|unlike|baseline|prior work|previous work|future|would|could|may|might|vs|than)\b",
    re.I)
_USE = r"활용|사용|이용|적용|도입|채택|결합|구현|통해|통한"
_METHOD_AFTER = re.compile(
    r"^(?:\s*\([^()]{1,42}\))?\s*(?:(?:을|를|과|와|에|으로|로|의)\s*)?"
    r"(?:(?:모델|기법|알고리즘|구조|방법|학습)(?:을|를|으로|로|과|와|에)?\s*)?"
    r"(?:" + _USE + r"|설계|구축|개발|학습시|훈련|was (?:used|applied)|is (?:used|applied)|"
    r"기반.{0,40}(?:제안|학습|설계|실험|예측|추출|개발|구축|구현|수행|통합|활용|생성|결합|탑재|사용))", re.I)
_METHOD_BEFORE = re.compile(r"\b(?:us(?:e[ds]?|ing)|appl(?:y|ied|ies)|via|adopt(?:s|ed)?|based on)\s+(?:a |an )?$", re.I)
_CONSIDERED = re.compile(r"^(?:을|를)?\s*(?:사용|활용|적용|채택|도입)(?:을|를)?\s*(?:고려|검토)")
_PRETRAINED = re.compile(r"^(?:에서|으로|로)?\s*사전\s*학습(?:된|한)?\s*(?:모델|가중치|백본)")
_DATA_AFTER = re.compile(r"^[^,;]{0,50}(?:" + _USE + r"|평가|검증|학습|훈련|실험|테스트|측정|달성|기록|"
                         r"was used|were used|is used|are used)", re.I)
_EVAL_BEFORE = re.compile(r"(?:평가|검증|실험|테스트)(?:는|은|를|을)?\s*$")
_EVAL_AFTER = re.compile(r"^에서\s*(?:수행|진행|실시)")
_DATA_BEFORE = re.compile(
    r"\b(?:evaluat(?:ed|ion)|test(?:ed|ing)?|train(?:ed|ing)?|experiments?|results?|validated|benchmarked)"
    r"\s+(?:on|using|with)\s+(?:the )?$|\b(?:us(?:e[ds]?|ing))\s+(?:the )?$", re.I)
_LIMIT_BEFORE = re.compile(r"(?:제한된|작은|적은|부족한|limited|small|lack of|poor)\s*$", re.I)
_LIMIT_AFTER = re.compile(r"^[^,;]{0,30}(?:제약|제한|어렵|어려움|불명확|부족|미흡|불확실|미검증|검증되지|"
                          r"한계|보장되지|작음|작아|적음|적어|협소|낮음|좁음|"
                          r"limited|uncertain|insufficient|lacking|is small)", re.I)
_REQUIRES_CHECK = re.compile(r"^[^,;]{0,24}(?:추가|확인|평가|검증|분석|보완|연구)?(?:이|가|는|은)?\s*필요", re.I)
_COST_BEFORE = re.compile(r"(?:높은|과도한|큰|high|excessive)\s*$", re.I)
_COST_AFTER = re.compile(r"^(?:[이가은는의]|으로)?\s*(?:여전히\s*)?(?:부담|높|크|큼|병목|과도|증가|"
                         r"많|remains high|is high|increases)", re.I)
_LIMIT_SKIP = re.compile(r"발췌|해당 내용 없음|원문\s*(?:부족|미확인)|제한이?\s*없|부족하지|높지\s*않|필요(?:가|는)?\s*없|"
                         r"(?:증거|근거)(?:가|는)?\s*(?:없|발견되지|확인되지)|\bno evidence\b|"
                         r"(?:문제|제약|한계|제한)(?:가|는|이|은|을|를)?\s*(?:없|해소|해결(?:됐|되었|됨|함|했))|"
                         r"\b(?:no limitations?|not limited|not high)\b", re.I)


def _named_index():
    # Match each name once, favoring the longest explicit release for one
    # family. Reject unknown suffixes instead of truncating decimal versions.
    names = {}
    rules = []
    for kind, vocabulary in (("metric", _METRICS), ("model", _MODELS), ("benchmark", _BENCHMARKS)):
        for key, (label, pattern) in vocabulary.items():
            group = f"n{len(names)}"
            names[group] = (kind, key, label)
            rules.append(f"(?P<{group}>{pattern})")
    boundary = (r"(?![a-z0-9_+-]|\.\d|/\d|종|\s+(?:v?\d+(?:\.\d+)?[bm]|v\d|"
                r"turbo|mini|nano|pro|plus|distill|chat|instruct|lite|verified|main|diamond|"
                r"multilingual|extended|enhanced|preview|base|small|large|long|spatial|object|goal)(?![a-z0-9]))")
    return names, re.compile(r"(?<![a-z0-9_+-])(?=[a-z평])(?:" + "|".join(rules) + ")" + boundary, re.I)


_NAMED, _NAME = _named_index()
_HYPOTHETICAL = re.compile(
    r"기존|이전\s*(?:연구|논문)|참고\s*문헌|인용된|가능성|목표|미달|미평가|미측정|고려|검토|예정|실패|"
    r"권장|후보|필요|가정|예시|예를\s*들어|(?:평가|사용|검증|측정)하지|선택\s*가능|발췌|참조값|"
    r"없음|없다|(?:할|될)\s*경우|할\s*때|임계[값치]|기준을?\s*충족|"
    r"\b(?:might|if|would|can|will|consider(?:ed)?|possible|should|propose to|plan to|"
    r"prior|previous|target|threshold|no|hypothetical|example|survey|unreported|excluded|failed)\b", re.I)
_MODEL_LEFT = re.compile(
    r"\b(?:us(?:e[ds]?|ing)|employ(?:ed|s)?|fine[- ]?tun(?:ed|ing)|prompted|queried|ran|"
    r"generated (?:using|with)|trained|adopted)\s+(?:the )?$", re.I)
_MODEL_RIGHT = re.compile(
    r"^(?:\s*(?:모델|API))?\s*(?:(?:을|를)\s*)?"
    r"(?:(?:평가자|심판|교사(?:\s*모델)?|백본|판정자|생성기|인코더|에이전트|judge|backbone|encoder|(?:main )?agent)(?:로|으로)\s*)?"
    r"(?:사용|이용|활용|적용|도입|채택|호출|미세\s*조정|파인\s*튜닝|학습시|훈련|통해|"
    r"(?:으로|로)\s*(?:생성|예측|계산|평가|채점|추출|분류|생성한|자동\s*주석)|"
    r"기반(?:의)?\s*(?:모델|에이전트|평가자|시스템|교사|분류기)(?:을|를)?\s*(?:구축|사용|활용|구현)|"
    r"(?:등\s*(?:\d+개\s*)?(?:모델|LLM)(?:을|를)?\s*(?:사용|활용))|"
    r"(?:으로|로)\s*[^,;.]{1,35}(?:생성하|예측하|분류하|평가하|채점하|추출하|마스킹하)|"
    r"(?:을|를)?\s*기반으로\s*[^,;.]{1,30}(?:구현|구축|학습|생성|추출|개발)|"
    r"(?:was|is) (?:used|fine[- ]?tuned|prompted|queried)\b)", re.I)
_BENCH_LEFT = re.compile(
    r"\b(?:evaluated|evaluation|tested|benchmarked|verified|validated|experiments?|results?) "
    r"(?:on|using|against) (?:the )?$", re.I)
_BENCH_RIGHT = re.compile(
    r"^\s*(?:(?:벤치마크|평가셋|데이터셋|테스트셋)\s*)?"
    r"(?:(?:에서(?:도|는)?|상에서|로|으로|을|를)\s*(?:모델[을의]?\s*)?"
    r"(?:평가|실험|검증|테스트|측정|(?:(?:평균|각각)\s*)?(?:성공률|정확도|점수|성능|F1|SOTA|\d+\.?\d*\s*%))|"
    r"(?:조작\s*)?\d+\.?\d*\s*%\s*(?:성공률|정확도|달성|기록)|"
    r"(?:의\s*)?(?:성공률|정확도|점수|성능)\s*(?:가|이|은|는|을|를)?\s*(?:\d|측정|평가|달성|기록|향상|개선))", re.I)
_METRIC_LEFT = re.compile(
    r"(?:평가\s*지표(?:로|는)?\s*[:：]?|\b(?:measured|reported|achieved|obtained|"
    r"computed|calculated|evaluated using|scored)(?: an?| the)?)\s*$", re.I)
_METRIC_RIGHT = re.compile(
    r"^\s*(?:점수|지표|score)?\s*(?:(?:을|를|가|이|은|는|로|으로|에서|의)\s*)?"
    r"(?:(?:평가|측정|보고|기록|산출|계산|달성|개선|향상|감소|증가)|"
    r"(?:(?:of|was|is|=|:|：|평균|최대|최소|약)\s*)?[+-]?(?:\d+\.\d+|\d+\s*%|"
    r"\d+\s*(?:점|달성|기록|에서|으로|Å))|(?:was|is) (?:reported|measured|computed))", re.I)


_JOIN = re.compile(r"\s*(?:[,·&/]|와|과|및|and|,\s*and)\s*", re.I)


def _named_concepts(text):
    if _HYPOTHETICAL.search(text) or re.fullmatch(r"\*[^*]+\*", text):
        return
    hits = list(_NAME.finditer(text))
    for i, hit in enumerate(hits):
        kind, key, label = _NAMED[hit.lastgroup]
        # Only coordinated, same-kind nouns can share the action. Never skip
        # unknown words, cross a clause boundary, or infer use from proximity.
        a = b = i
        while (a and _NAMED[hits[a - 1].lastgroup][0] == kind
               and _JOIN.fullmatch(text[hits[a - 1].end():hits[a].start()])):
            a -= 1
        while (b + 1 < len(hits) and _NAMED[hits[b + 1].lastgroup][0] == kind
               and _JOIN.fullmatch(text[hits[b].end():hits[b + 1].start()])):
            b += 1
        left, right = text[:hits[a].start()], text[hits[b].end():]
        if kind == "model":
            linked = _MODEL_LEFT.search(left) or _MODEL_RIGHT.match(right)
        elif kind == "benchmark":
            linked = _BENCH_LEFT.search(left) or _BENCH_RIGHT.match(right)
        else:
            linked = _METRIC_LEFT.search(left) or _METRIC_RIGHT.match(right)
        if linked:
            yield kind, key, label


def _passages(raw):
    """Read exact lines in allow-listed sections, excluding nested notes and fixtures."""
    section = kind = fence = None
    comment = frontmatter = False
    for number, raw_line in enumerate(raw.splitlines(), 1):
        line = raw_line.strip()
        if number == 1 and line == "---":
            frontmatter = True
            continue
        if frontmatter:
            if line in {"---", "..."}:
                frontmatter = False
            continue
        if comment or "<!--" in line:
            comment = "-->" not in line
            continue
        if line.startswith(("\x60\x60\x60", "~~~")):
            if not fence or fence == line[:3]:
                fence = None if fence else line[:3]
            continue
        if fence or not line:
            continue
        if line.startswith("#"):
            section = line[3:].strip() if line.startswith("## ") else ""
            kind = _SECTIONS.get(section.casefold())
            continue
        if not kind:
            continue
        line = re.sub(r"^(?:[-*+] |\d+[.)]\s+)", "", line).strip()
        if _PRIVATE.search(line.replace("**", "")):
            kind = None
            continue
        if _SKIP.search(line):
            continue
        for quote in sentences(line):
            if 5 <= len(quote) <= 380:
                yield kind, section, number, quote


def _matches(text, patterns, before, after, *, dataset=False):
    for key, label, pattern in patterns:
        for hit in pattern.finditer(text):
            left, right = text[:hit.start()], text[hit.end():]
            if _CONSIDERED.match(right) or (dataset and _PRETRAINED.match(right)):
                continue
            if (before.search(left) or after.search(right)
                    or (dataset and _EVAL_BEFORE.search(left) and _EVAL_AFTER.match(right))):
                yield key, label
                break


def _concepts(kind, quote):
    text = quote.replace("**", "")
    if kind == "limitation":
        if not _LIMIT_SKIP.search(text):
            for key, label, pattern in _LIMITATION:
                for hit in pattern.finditer(text):
                    left, right = text[:hit.start()], text[hit.end():]
                    if key == "computational-cost":
                        restricted = _COST_BEFORE.search(left) or _COST_AFTER.search(right)
                    else:
                        restricted = (_LIMIT_BEFORE.search(left) or _LIMIT_AFTER.search(right)
                                      or (key != "limited-data" and _REQUIRES_CHECK.search(right)))
                    if restricted:
                        yield "limitation", key, label
                        break
    elif not _UNCERTAIN.search(text):
        for key, label in _matches(text, _METHOD, _METHOD_BEFORE, _METHOD_AFTER):
            yield "method", key, label
        for key, label in _matches(text, _DATASET, _DATA_BEFORE, _DATA_AFTER, dataset=True):
            yield "dataset", key, label
        yield from _named_concepts(text)


def project(folder, papers, nodes, edges):
    """Project at most one review citation for each paper/concept pair."""
    folder = Path(folder)
    counts = Counter()
    identifiers = set()
    for slug in papers:
        source = "paper:" + slug
        if source not in nodes:
            raise ValueError(f"Missing paper node: {source}")
        path = folder / slug / "review.md"
        if (not slug or slug.startswith(".") or "/" in slug or "\\" in slug or folder.is_symlink()
                or path.parent.is_symlink() or path.is_symlink() or not path.is_file()):
            counts["missing"] += 1
            continue
        raw = path.read_text(encoding="utf-8-sig")
        counts["scanned"] += 1
        seen = set()
        for section_kind, section, number, quote in _passages(raw):
            for kind, key, label in _concepts(section_kind, quote):
                target = kind + ":" + key
                if target in seen:
                    continue
                seen.add(target)
                identifiers.add(target)
                nodes.setdefault(target, dict(id=target, kind=kind, label=label))
                relation = RELATIONS[kind]
                edges.setdefault((source, target, relation),
                                 dict(source=source, target=target, relation=relation,
                                      provenance=["review.md"],
                                      evidence=dict(quote=quote, section=section, line=number)))
                counts[relation] += 1
        if seen:
            counts["covered"] += 1
    return dict(papers_scanned=counts["scanned"], reviews_missing=counts["missing"],
                papers_with_concepts=counts["covered"],
                nodes_by_kind=dict(Counter(nodes[key]["kind"] for key in sorted(identifiers))),
                edges_by_relation={rel: counts[rel] for rel in RELATIONS.values()})
