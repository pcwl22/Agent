from fastapi import FastAPI


def test_version_file_is_used_by_api_metadata():
    from app.api import app
    from app.version import current_version

    assert current_version() == "0.1.1"
    assert isinstance(app, FastAPI)
    assert app.version == current_version()
