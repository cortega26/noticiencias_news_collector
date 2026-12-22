from news_collector.reranker.reranker import rerank_articles


def test_rerank_sorting():
    articles = [
        {"id": 1, "final_score": 0.5},
        {"id": 2, "final_score": 0.9},
        {"id": 3, "final_score": 0.1},
    ]

    ranked = rerank_articles(
        articles, limit=3, source_cap_percentage=1.0, topic_cap_percentage=1.0, seed=42
    )
    assert ranked[0]["id"] == 2


def test_rerank_empty():
    assert rerank_articles([], 3, 1.0, 1.0, 42) == []


def test_rerank_filtering():
    # A source cap of 0.5 on a limit of 2 allows one article per source.
    articles = [
        {"id": 1, "final_score": 0.3, "source_id": "a"},
        {"id": 2, "final_score": 0.2, "source_id": "a"},
        {"id": 3, "final_score": 0.1, "source_id": "b"},
    ]

    ranked = rerank_articles(
        articles, limit=2, source_cap_percentage=0.5, topic_cap_percentage=1.0, seed=42
    )
    assert [article["id"] for article in ranked] == [1, 3]


def test_rerank_enforces_category_cap_across_distinct_sources():
    articles = [
        {"id": 1, "final_score": 0.95, "source_id": "s1", "category": "technology"},
        {"id": 2, "final_score": 0.92, "source_id": "s2", "category": "TECHNOLOGY"},
        {"id": 3, "final_score": 0.90, "source_id": "s3", "category": "technology"},
        {"id": 4, "final_score": 0.80, "source_id": "s4", "category": "medicine"},
        {"id": 5, "final_score": 0.78, "source_id": "s5", "category": "space"},
        {
            "id": 6,
            "final_score": 0.75,
            "source_id": "s6",
            "article_metadata": {"editorial": {"category": "physics"}},
        },
    ]

    # limit=4 with category_cap_percentage=0.35 -> max 1 per category
    ranked = rerank_articles(
        articles,
        limit=4,
        source_cap_percentage=1.0,
        topic_cap_percentage=1.0,
        seed=42,
        category_cap_percentage=0.35,
    )
    assert [article["id"] for article in ranked] == [1, 4, 5, 6]


def test_rerank_category_cap_none_preserves_legacy_behavior():
    articles = [
        {"id": 1, "final_score": 0.95, "source_id": "s1", "category": "technology"},
        {"id": 2, "final_score": 0.92, "source_id": "s2", "category": "technology"},
        {"id": 3, "final_score": 0.80, "source_id": "s3", "category": "medicine"},
    ]
    ranked = rerank_articles(
        articles,
        limit=2,
        source_cap_percentage=1.0,
        topic_cap_percentage=1.0,
        seed=42,
        category_cap_percentage=None,
    )
    assert [article["id"] for article in ranked] == [1, 2]


def test_rerank_tolerates_null_metadata_and_null_enrichment():
    articles = [
        {
            "id": 1,
            "final_score": 0.95,
            "source_id": "s1",
            "category": "space",
            "article_metadata": {"enrichment": None},
        },
        {
            "id": 2,
            "final_score": 0.90,
            "source_id": "s2",
            "category": "medicine",
            "article_metadata": None,
        },
        {
            "id": 3,
            "final_score": 0.85,
            "source_id": "s3",
            "category": "physics",
            "article_metadata": {"enrichment": {"topics": None}},
        },
    ]
    ranked = rerank_articles(
        articles,
        limit=3,
        source_cap_percentage=1.0,
        topic_cap_percentage=0.5,
        seed=42,
        category_cap_percentage=0.35,
    )
    assert [article["id"] for article in ranked] == [1, 2, 3]
