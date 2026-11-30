"""UIA queries, Windows Search SQL escaping and URL helpers."""

from __future__ import annotations

import re

import pytest
from hypothesis import given
from hypothesis import strategies as st

from kairo.hands.api import UiaQuery, UIElement
from kairo.hands.search_sql import (
    build_search_sql,
    contains_phrase,
    like_escape,
    scope_url,
    sql_literal,
)
from kairo.hands.uia_query import (
    element_matches,
    make_ref,
    match_rank,
    normalize_role,
    parse_ref,
    parse_uia_query,
)
from kairo.hands.urls import (
    normalize_web_target,
    parse_search_results,
    spotify_search_uri,
    youtube_search_url,
)

# -- UIA ---------------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("", UiaQuery()),
        ("Save", UiaQuery(name="Save")),
        ("Save button", UiaQuery(role="button", name="Save")),
        ("button Save as", UiaQuery(role="button", name="Save as")),
        ('role:edit name:"Text Editor"', UiaQuery(role="edit", name="Text Editor")),
        ("id:num7Button", UiaQuery(automation_id="num7Button")),
        ("menu item File", UiaQuery(role="menuitem", name="File")),
        ("=Seven", UiaQuery(name="Seven", exact=True)),
        ("name:Seven exact:true", UiaQuery(name="Seven", exact=True)),
        ("class:Edit", UiaQuery(class_name="Edit")),
        ("button", UiaQuery(role="button")),
        ('unbalanced "quote', UiaQuery(name="unbalanced quote")),
    ],
)
def test_parse_uia_query(text: str, expected: UiaQuery) -> None:
    assert parse_uia_query(text) == expected


@given(st.text(max_size=40))
def test_parse_uia_query_total(text: str) -> None:
    q = parse_uia_query(text)
    assert isinstance(q, UiaQuery)
    assert q.name == " ".join(q.name.split())


def test_element_matching_and_rank() -> None:
    el = UIElement("uia:1:2", "Save  As", "Button", automation_id="SaveAs")
    assert element_matches(el, parse_uia_query("save button"))
    assert element_matches(el, parse_uia_query("id:saveas"))
    assert not element_matches(el, parse_uia_query("save edit"))
    assert not element_matches(el, parse_uia_query("=Save"))
    assert element_matches(el, parse_uia_query('="save as"'))
    assert not element_matches(el, UiaQuery(class_name="Edit"))
    assert match_rank(el, UiaQuery(name="save as")) == 0
    assert match_rank(el, UiaQuery(name="save")) == 1
    assert match_rank(el, UiaQuery(name="as")) == 2
    assert match_rank(el, UiaQuery()) == 0
    assert normalize_role("ButtonControl") == "button"
    assert normalize_role("Text Box") == "edit"


def test_refs() -> None:
    ref = make_ref(1234, "42.7.1")
    assert ref == "uia:1234:42.7.1" and parse_ref(ref) == (1234, "42.7.1")
    for bad in ("", "uia:x:1", "uia:1:", "foo", "uia:1:a b"):
        with pytest.raises(ValueError):
            parse_ref(bad)


# -- Windows Search SQL ----------------------------------------------------------


def test_sql_escaping_helpers() -> None:
    assert sql_literal("it's") == "'it''s'"
    assert like_escape("50%_[x]") == "50[%][_][[]x]"
    assert contains_phrase('say "hi"  there') == '"say hi there"'
    assert scope_url("C:\\Users\\Owner\\") == "file:C:/Users/Owner"
    assert scope_url("D:\\") == "file:D:/"


def test_build_name_query() -> None:
    sql = build_search_sql("tax 2024", "C:\\Users\\Owner", limit=10)
    assert sql == (
        "SELECT TOP 10 System.ItemPathDisplay FROM SystemIndex "
        "WHERE SCOPE='file:C:/Users/Owner' AND System.FileName LIKE '%tax%' "
        "AND System.FileName LIKE '%2024%' ORDER BY System.Search.Rank DESC"
    )


def test_build_content_query_and_limits() -> None:
    sql = build_search_sql("O'Brien's \"plan\"", "C:\\x", content=True, limit=9999)
    assert "TOP 500 " in sql
    assert "CONTAINS(*, '\"O''Brien''s plan\"')" in sql
    with pytest.raises(ValueError):
        build_search_sql("   ", "C:\\")


@given(st.text(min_size=1, max_size=40), st.booleans())
def test_sql_literals_are_balanced(query: str, content: bool) -> None:
    if not query.split():
        return
    sql = build_search_sql(query, "C:\\Users\\O'Neil", content=content)
    # Remove every complete literal; no quote may remain outside one.
    stripped = re.sub(r"'(?:[^']|'')*'", "", sql)
    assert "'" not in stripped
    assert stripped.startswith("SELECT TOP ")


# -- URLs ------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "url"),
    [
        ("youtube", "https://www.youtube.com"),
        ("YouTube.com", "https://www.youtube.com"),
        ("Gmail", "https://mail.google.com"),
        ("example.com", "https://example.com"),
        ("example.com/a?b=1", "https://example.com/a?b=1"),
        ("http://example.org", "http://example.org"),
        ("https://sub.example.co.uk/x", "https://sub.example.co.uk/x"),
        ("localhost:8080", "https://localhost:8080"),
        ("//cdn.example.com/a", "https://cdn.example.com/a"),
    ],
)
def test_normalize_web_target(text: str, url: str) -> None:
    assert normalize_web_target(text) == url


@pytest.mark.parametrize(
    "bad",
    [
        "",
        "javascript:alert(1)",
        "file:///C:/Windows/win.ini",
        "data:text/html,hi",
        "ms-settings:display",
        "not a site",
        "https://user:pw@example.com",
        "http://",
        "exa mple.com",
    ],
)
def test_normalize_web_target_rejects(bad: str) -> None:
    with pytest.raises(ValueError):
        normalize_web_target(bad)


@given(st.text(max_size=40))
def test_web_target_only_http(text: str) -> None:
    try:
        url = normalize_web_target(text)
    except ValueError:
        return
    assert url.startswith(("http://", "https://"))


def test_media_urls() -> None:
    assert spotify_search_uri("Blinding  Lights") == "spotify:search:Blinding%20Lights"
    assert spotify_search_uri("AC/DC") == "spotify:search:AC%2FDC"
    assert (
        youtube_search_url("lo-fi & chill")
        == "https://www.youtube.com/results?search_query=lo-fi+%26+chill"
    )


def test_parse_search_results() -> None:
    text = (
        "### Kairo\nSource: https://a.example\nSummary: first\nline\n\n---\n\n"
        "### Broken block without source\n\n---\n\n"
        "### Second\nSource: https://b.example\nSummary: two"
    )
    results = parse_search_results(text)
    assert [r.to_dict() for r in results] == [
        {"title": "Kairo", "url": "https://a.example", "snippet": "first line"},
        {"title": "Second", "url": "https://b.example", "snippet": "two"},
    ]
    assert parse_search_results(text, limit=1)[0].title == "Kairo"
    assert parse_search_results("No results found.") == []
