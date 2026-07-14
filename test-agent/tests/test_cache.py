from agent.cache import AgentCache, hash_content


def test_parsed_roundtrip(tmp_path):
    cache = AgentCache(tmp_path / ".cache")
    h = hash_content("class Foo {}")
    assert cache.get_parsed(h) is None
    assert not cache.is_unchanged(h)

    cache.put_parsed(h, {"class_name": "Foo"})
    assert cache.is_unchanged(h)
    assert cache.get_parsed(h) == {"class_name": "Foo"}


def test_coverage_roundtrip(tmp_path):
    cache = AgentCache(tmp_path / ".cache")
    cache.put_coverage("run-1", {"line_pct": 71.0})
    assert cache.get_coverage("run-1") == {"line_pct": 71.0}
    assert cache.get_coverage("missing-key") is None


def test_disabled_cache_is_a_noop(tmp_path):
    cache = AgentCache(tmp_path / ".cache", enabled=False)
    h = hash_content("class Foo {}")
    cache.put_parsed(h, {"class_name": "Foo"})
    assert cache.get_parsed(h) is None
    assert not cache.is_unchanged(h)
    assert not (tmp_path / ".cache").exists()


def test_clear_removes_cache_dir(tmp_path):
    cache = AgentCache(tmp_path / ".cache")
    cache.put_parsed(hash_content("x"), {"a": 1})
    assert (tmp_path / ".cache").exists()
    cache.clear()
    assert not (tmp_path / ".cache").exists()


def test_different_content_different_hash():
    assert hash_content("class Foo {}") != hash_content("class Bar {}")
    assert hash_content("class Foo {}") == hash_content("class Foo {}")
