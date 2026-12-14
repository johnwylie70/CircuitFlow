

def test_database_retries_transient_lock(tmp_path, monkeypatch):
    import circuitflow.database as db

    calls = {"n": 0}
    original = db._run

    def flaky(*args, **kwargs):
        calls["n"] += 1
        if calls["n"] < 3:
            raise RuntimeError("database is locked")
        return original(*args, **kwargs)

    monkeypatch.setattr(db, "_run", flaky)
    path = str(tmp_path / "t.db")
    db.execute("CREATE TABLE t (x TEXT)", file=path, retries=3, retry_backoff=0)
    calls["n"] = 0
    out = db.execute("INSERT INTO t VALUES (?)", ("a",), file=path,
                     retries=3, retry_backoff=0)
    assert out == {"rowcount": 1}
    assert db.query("SELECT x FROM t", file=path, retries=1) == [{"x": "a"}]
