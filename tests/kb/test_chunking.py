def test_splits_by_headings_and_keeps_heading_path() -> None:
    from support_agent.kb.chunking import chunk_markdown

    text = "# Returns\n\nIntro text.\n\n## Refund timing\n\nRefunds take 5 days.\n"
    chunks = chunk_markdown(text, "returns-policy.md")
    headings = [c.heading for c in chunks]
    assert any("Refund timing" in h for h in headings)
    refund = next(c for c in chunks if "Refund timing" in c.heading)
    assert "Returns" in refund.heading
    assert refund.source == "returns-policy.md"
    assert "5 days" in refund.text


def test_never_returns_empty_chunks() -> None:
    from support_agent.kb.chunking import chunk_markdown

    chunks = chunk_markdown("# A\n\n## B\n\n\n\n## C\n\nBody.\n", "a.md")
    assert chunks
    assert all(c.text.strip() for c in chunks)


def test_empty_document_gives_no_chunks() -> None:
    from support_agent.kb.chunking import chunk_markdown

    assert chunk_markdown("  \n\n", "empty.md") == []


def test_long_section_is_split_into_overlapping_children_with_parent_text() -> None:
    from support_agent.kb.chunking import chunk_markdown

    body = " ".join(f"sentence{i} is here." for i in range(200))
    chunks = chunk_markdown(f"# Big\n\n{body}\n", "big.md")
    assert len(chunks) > 1
    assert all(len(c.text) <= 700 for c in chunks)
    assert all(body[:50] in c.parent_text for c in chunks)
    assert [c.ordinal for c in chunks] == list(range(len(chunks)))
    first_words = set(chunks[1].text.split()[:3])
    assert first_words & set(chunks[0].text.split()[-30:])
