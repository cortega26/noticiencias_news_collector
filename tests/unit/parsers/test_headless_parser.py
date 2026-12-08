import sys
from unittest.mock import AsyncMock, MagicMock, PropertyMock, patch

import pytest

# Mock playwright using patch.dict in the test or setup, not globally here
# We will do it inside the tests or setUp


# from news_collector.collectors.headless_collector import HeadlessCollector
# Import moved to tests


@pytest.fixture
def headless_collector():
    # We need to mock the module BEFORE importing the class
    mock_playwright = MagicMock()
    with patch.dict(
        sys.modules,
        {"playwright": mock_playwright, "playwright.async_api": mock_playwright},
    ):
        from news_collector.collectors.headless_collector import HeadlessCollector

        collector = HeadlessCollector()
        collector.health_tracker = MagicMock()
        yield collector


@pytest.mark.asyncio
async def test_headless_fetches_full_content_when_missing(headless_collector):
    """
    Verifies that if an article in the feed is missing content,
    _fetch_full_content is called to retrieve it.
    """
    source_config = {
        "url": "https://openai.com/research",
        "selectors": {"item": "div.item", "title": "h2", "link": "a"},
    }

    # Mock browser and context
    mock_browser = AsyncMock()
    mock_context = AsyncMock()
    mock_page = AsyncMock()

    headless_collector.browser = mock_browser
    mock_browser.new_context.return_value = mock_context
    mock_context.new_page.return_value = mock_page
    mock_page.content.return_value = "<html>Debug content</html>"
    # Create a property mock for page.url if accessed as attribute, or a method if functional?
    # Playwright page.url is property.
    type(mock_page).url = PropertyMock(
        return_value="https://openai.com/blog"
    )  # requires PropertyMock import

    # Mock _ensure_browser so it doesn't try to launch real playwright
    with patch.object(headless_collector, "_ensure_browser", new_callable=AsyncMock):
        # Mock _emit_log to avoid side effects
        with patch.object(headless_collector, "_emit_log"):
            # Mock items found on index page
            mock_item = AsyncMock()
            # Setup query_selector for title/link
            mock_title_el = AsyncMock()
            mock_title_el.inner_text.return_value = "Test Article Title"

            mock_link_el = AsyncMock()
            mock_link_el.get_attribute.return_value = "https://openai.com/article/1"

            mock_item.query_selector.side_effect = lambda sel: (
                mock_title_el if sel == "h2" else mock_link_el if sel == "a" else None
            )

            mock_page.query_selector_all.return_value = [mock_item]

            # Mock content fetching logic
            with patch.object(
                headless_collector, "_fetch_full_content", new_callable=AsyncMock
            ) as mock_fetch:
                # Content long enough to pass the shared admission gate
                # (min_content_length in config.toml) once fetched.
                mock_fetch.return_value = (
                    "Full article content fetched separately. " * 40
                )

                # Mock _save_article to always succeed (BaseCollector dependency)
                with patch.object(
                    headless_collector, "_save_article", return_value=True
                ):
                    # Run collection
                    result = await headless_collector.collect_from_source_async(
                        "test_source", source_config
                    )

                    # Verify
                    assert (
                        result["success"] is True
                    ), f"Collection failed: {result.get('error_message')}"
                    assert (
                        result["articles_found"] == 1
                    ), "Expected 1 article found during extraction"
                    assert result["articles_saved"] == 1

                    # Verify content fetch was triggered
                    mock_fetch.assert_called_once()
                    args, _ = mock_fetch.call_args
                    assert "https://openai.com/article/1" in args[1]  # url is 2nd arg


@pytest.mark.asyncio
async def test_headless_saves_validated_model_not_raw_dict(headless_collector):
    """
    The admission gate must hand _save_article the filtered, validated
    CollectorArticleModel — the raw dict carries collector-only keys
    (tags, published_at) that extra='forbid' would reject at save time,
    silently dropping every headless article.
    """
    source_config = {
        "url": "https://openai.com/research",
        "selectors": {"item": "div.item", "title": "h2", "link": "a"},
    }

    mock_browser = AsyncMock()
    mock_context = AsyncMock()
    mock_page = AsyncMock()

    headless_collector.browser = mock_browser
    mock_browser.new_context.return_value = mock_context
    mock_context.new_page.return_value = mock_page
    mock_page.content.return_value = "<html>Debug content</html>"
    type(mock_page).url = PropertyMock(return_value="https://openai.com/blog")

    with patch.object(headless_collector, "_ensure_browser", new_callable=AsyncMock):
        with patch.object(headless_collector, "_emit_log"):
            mock_item = AsyncMock()
            mock_title_el = AsyncMock()
            mock_title_el.inner_text.return_value = "Test Article Title"
            mock_link_el = AsyncMock()
            mock_link_el.get_attribute.return_value = "https://openai.com/article/1"
            mock_item.query_selector.side_effect = lambda sel: (
                mock_title_el if sel == "h2" else mock_link_el if sel == "a" else None
            )
            mock_page.query_selector_all.return_value = [mock_item]

            with patch.object(
                headless_collector, "_fetch_full_content", new_callable=AsyncMock
            ) as mock_fetch:
                mock_fetch.return_value = (
                    "Full article content fetched separately. " * 40
                )

                with patch.object(
                    headless_collector, "_save_article", return_value=True
                ) as mock_save:
                    result = await headless_collector.collect_from_source_async(
                        "test_source", source_config
                    )

                    assert result["success"] is True
                    assert result["articles_saved"] == 1

                    # _save_article must receive a validated model, never the
                    # raw dict (which contains tags/published_at → extra keys).
                    mock_save.assert_called_once()
                    saved_arg = mock_save.call_args.args[0]
                    from news_collector.contracts import CollectorArticleModel

                    assert isinstance(saved_arg, CollectorArticleModel)
                    assert saved_arg.word_count >= 1
                    assert saved_arg.reading_time_minutes >= 1


@pytest.mark.asyncio
async def test_empty_result_dump_goes_to_the_logs_dir(headless_collector, tmp_path):
    """Plan 247: the debug dump of an empty page lands in the configured logs
    directory (one file per source), never in the process working directory."""
    mock_browser = AsyncMock()
    mock_context = AsyncMock()
    mock_page = AsyncMock()
    headless_collector.browser = mock_browser
    mock_browser.new_context.return_value = mock_context
    mock_context.new_page.return_value = mock_page
    mock_page.content.return_value = "<html>nothing here</html>"
    mock_page.query_selector_all.return_value = []
    runtime = MagicMock(logs_dir=tmp_path / "logs")

    with (
        patch.object(headless_collector, "_ensure_browser", new_callable=AsyncMock),
        patch.object(headless_collector, "_wait_for_challenge", new_callable=AsyncMock),
        patch.object(headless_collector, "_emit_log") as emit_log,
        patch(
            "news_collector.collectors.headless_collector.get_runtime_config",
            return_value=runtime,
        ),
    ):
        result = await headless_collector.collect_from_source_async(
            "src_empty", {"url": "https://example.com/news"}
        )

    dump = tmp_path / "logs" / "headless" / "empty_src_empty.html"
    assert result["success"] is True
    assert result["articles_found"] == 0
    assert dump.read_text(encoding="utf-8") == "<html>nothing here</html>"
    emit_log.assert_any_call(
        "warning",
        "collector.headless.empty_result",
        details={"dump_saved": str(dump)},
    )
