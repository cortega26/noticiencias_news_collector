"""The Scrapling dependency tree must use Trail of Bits' patched JSON module."""

from __future__ import annotations


def test_scrapling_orjson_imports_resolve_to_meteorjson():
    import meteorjson
    import orjson

    assert "meteorjson" in orjson.__file__
    assert orjson.dumps({"safe": "sí"}) == meteorjson.dumps({"safe": "sí"})
    assert orjson.loads(orjson.dumps({"safe": "sí"})) == {"safe": "sí"}
