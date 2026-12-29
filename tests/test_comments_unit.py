"""T6 单元测试：规则意图分类、有效性/分词、球面 KMeans、哈希向量与向量文本解析、QA 响应解析。"""

from __future__ import annotations

import pytest

from app import llm as llm_module
from app.comments import clustering, embeddings, qa, service


@pytest.mark.parametrize(
    "text,intent,is_demand",
    [
        ("求链接", "link_request", True),
        ("哪里买这个收纳盒", "link_request", True),
        ("求 10 平米卧室改造教程", "demand", True),
        ("求同款外套", "demand", True),
        ("求推荐性价比高的", "demand", True),
        ("为什么这么设计", "demand", True),  # 含「为什么」→ 问原因归入显式需求
        ("这是什么？", "question", False),
        ("哈哈哈笑死", "meme", False),
        ("智商税吧，别买", "critique", False),
        ("说到心坎了，我也是这样", "resonance", False),
        ("补充一下：其实要看户型", "info", False),
        ("今天天气不错", "other", False),
        ("", "other", False),
    ],
)
def test_classify_intent_rule(text, intent, is_demand):
    assert service.classify_intent_rule(text) == (intent, is_demand)


def test_demand_type_rule_and_effective_filter():
    assert service.demand_type_rule("求链接") == "link"
    assert service.demand_type_rule("求同款") == "same_style"
    assert service.demand_type_rule("求测评一下哪个好") == "review"
    assert service.demand_type_rule("求教程") == "tutorial"
    assert service.demand_type_rule("为什么这么贵") == "reason"
    assert service.demand_type_rule("随便说说") == "other"

    assert clustering.is_effective_comment("求教程") is True
    assert clustering.is_effective_comment("哈哈") is True
    assert clustering.is_effective_comment("。") is False
    assert clustering.is_effective_comment("1") is False
    assert clustering.is_effective_comment("  ！？ ") is False
    assert clustering.is_effective_comment(None) is False
    assert "教程" in clustering.tokenize("求 10 平米卧室改造教程！")
    # 规则标签/需求词集噪声过滤：表情文本、口语疑问填充词、型号缩写噪声不进入 token
    noisy = clustering.tokenize("骁龙8ee6翻车了[捂脸][微笑] 怎么样 8e6 有没有课代表")
    assert "捂脸" not in noisy and "微笑" not in noisy and "怎么样" not in noisy and "课代表" not in noisy
    assert "8ee6" not in noisy and "8e6" not in noisy
    assert "骁龙8ee6翻车了" in noisy or any("骁龙" in token for token in noisy)


def test_embeddings_deterministic_normalized_and_similarity():
    embedder = embeddings.HashingEmbedder()
    first = embedder.embed(["求小户型收纳清单链接"])[0]
    second = embedder.embed(["求小户型收纳清单链接"])[0]
    assert first == second and len(first) == embeddings.EMBEDDING_DIM
    norm = sum(value * value for value in first) ** 0.5
    assert abs(norm - 1.0) < 1e-5
    assert embedder.embed([""])[0] == [0.0] * embeddings.EMBEDDING_DIM

    related = embedder.embed(["求小户型收纳清单链接", "小户型收纳清单求链接", "今天股票大跌"]) .pop()  # noqa: E203
    base = embedder.embed(["求小户型收纳清单链接"])[0]
    near = embedder.embed(["小户型收纳清单求链接"])[0]
    assert embeddings.cosine(base, near) > embeddings.cosine(base, related)

    text = embeddings.format_vector(first)
    assert text.startswith("[") and text.endswith("]")
    parsed = embeddings.parse_vector(text)
    assert parsed is not None and len(parsed) == embeddings.EMBEDDING_DIM
    assert embeddings.parse_vector(None) is None and embeddings.parse_vector("not-a-vector") is None
    assert embeddings.cosine([1.0, 0.0], [0.0, 1.0]) == 0.0


def test_kmeans_spherical_groups_and_is_deterministic():
    vectors = [
        [1.0, 0.0, 0.0],
        [0.99, 0.05, 0.0],
        [0.0, 1.0, 0.0],
        [0.02, 0.99, 0.0],
    ]
    assignments = clustering.kmeans_spherical(vectors, 2)
    assert assignments == clustering.kmeans_spherical(vectors, 2)
    assert assignments[0] == assignments[1]
    assert assignments[2] == assignments[3]
    assert assignments[0] != assignments[2]
    assert clustering.kmeans_spherical([], 3) == []
    assert clustering.kmeans_spherical([[1.0, 0.0]], 3) == [0]
    # 重复/全同向量：簇数自动收敛，不崩溃
    same = clustering.kmeans_spherical([[1.0, 0.0]] * 4, 3)
    assert len(same) == 4 and set(same) == {0}


def test_qa_parse_response_cases():
    ok = qa._parse_qa_response('{"answer": "用户在求链接 [C1]", "cited_indices": [1, 2, 2, 999], "refused": false}')
    assert ok == {"answer": "用户在求链接 [C1]", "indices": [1, 2], "refused": False}

    fenced = qa._parse_qa_response('```json\n{"answer": "结论", "cited_indices": [3], "refused": false}\n```')
    assert fenced["indices"] == [3] and fenced["refused"] is False

    refused = qa._parse_qa_response('{"answer": "在当前评论中未找到充分依据。", "cited_indices": [], "refused": true}')
    assert refused["refused"] is True and refused["indices"] == []

    no_citations = qa._parse_qa_response('{"answer": "我觉得是价格问题", "cited_indices": [], "refused": false}')
    assert no_citations["refused"] is True and no_citations["answer"] == qa.REFUSAL_TEXT

    marker = qa._parse_qa_response('{"answer": "在当前评论中未找到充分依据", "cited_indices": [1], "refused": false}')
    assert marker["refused"] is True and marker["indices"] == []

    with pytest.raises(llm_module.LLMCallError):
        qa._parse_qa_response("这不是 JSON")
    with pytest.raises(llm_module.LLMCallError):
        qa._parse_qa_response('["array"]')


def test_prompts_exist_and_document_contracts():
    cluster_prompt = clustering.CLUSTER_PROMPT_PATH.read_text(encoding="utf-8")
    for intent in service.INTENTS:
        assert intent in cluster_prompt
    assert "严格 JSON" in cluster_prompt
    qa_prompt = qa.QA_PROMPT_PATH.read_text(encoding="utf-8")
    assert "在当前评论中未找到充分依据" in qa_prompt
    assert "cited_indices" in qa_prompt and "refused" in qa_prompt
    assert qa.QA_PROMPT_VERSION == "comment_qa_v1" and clustering.CLUSTER_PROMPT_VERSION == "comment_cluster_v1"
