import hashlib
import io
import json

import pytest

from eval.contract_nli import dataset, download


def pin(monkeypatch, content):
    digest = hashlib.sha256(content).hexdigest()
    monkeypatch.setattr(dataset, "ARCHIVE_SHA256", digest)
    monkeypatch.setattr(download, "ARCHIVE_SHA256", digest)
    return digest


def test_download_verifies_before_publishing_and_preserves_receipt(
    tmp_path, monkeypatch
):
    content = b"synthetic archive bytes"
    digest = pin(monkeypatch, content)
    calls = []

    def fetch(url, timeout):
        calls.append(url)
        return io.BytesIO(content)

    monkeypatch.setattr(download, "urlopen", fetch)
    target = tmp_path / "dataset.zip"
    first = download.download(target)
    assert first["archive_sha256"] == digest
    assert first["retrieved_at"]
    second = download.download(target)
    assert second["retrieved_at"] == first["retrieved_at"]
    assert len(calls) == 1 and target.read_bytes() == content
    assert not list(tmp_path.glob("*.download"))
    assert json.loads(target.with_suffix(".receipt.json").read_text())["bytes"] == len(
        content
    )


def test_corrupt_download_is_not_published(tmp_path, monkeypatch):
    pin(monkeypatch, b"expected")
    monkeypatch.setattr(
        download, "urlopen", lambda *_args, **_kwargs: io.BytesIO(b"corrupt")
    )
    target = tmp_path / "dataset.zip"
    with pytest.raises(ValueError, match="checksum"):
        download.download(target)
    assert not target.exists()
    assert not list(tmp_path.glob("*.download"))


def test_existing_copy_is_verified_without_inventing_download_time(
    tmp_path, monkeypatch
):
    content = b"pre-existing"
    pin(monkeypatch, content)
    target = tmp_path / "dataset.zip"
    target.write_bytes(content)
    receipt = download.download(target)
    assert receipt["retrieved_at"] is None
    assert receipt["verified_at"]
