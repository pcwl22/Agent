"""Governed real-sample CRUD."""

from __future__ import annotations

from typing import Any


class SampleMixin:
    """Governed real-sample CRUD."""

    def _create_real_sample(self, sample: dict[str, Any]) -> dict[str, Any]:
        return self._evaluation_repository.create_real_sample(sample)

    def _create_real_sample_with_audit(
        self,
        sample: dict[str, Any],
        audit: dict[str, Any],
    ) -> dict[str, Any]:
        return self._evaluation_repository.create_real_sample_with_audit(sample, audit)

    def _list_real_samples(
        self,
        *,
        limit: int | None = None,
        offset: int = 0,
        include_holdout: bool = True,
    ) -> list[dict[str, Any]]:
        return self._evaluation_repository.list_real_samples(
            limit=limit,
            offset=offset,
            include_holdout=include_holdout,
        )

    def _list_real_samples_page(
        self,
        *,
        limit: int,
        cursor: str | None = None,
        include_holdout: bool = True,
    ) -> dict[str, Any]:
        return self._evaluation_repository.list_real_samples_page(
            limit=limit,
            cursor=cursor,
            include_holdout=include_holdout,
        )

    def _update_real_sample(
        self,
        sample_id: str,
        updates: dict[str, Any],
    ) -> dict[str, Any] | None:
        return self._evaluation_repository.update_real_sample(sample_id, updates)

    def _update_real_sample_if_label_fingerprint(
        self,
        sample_id: str,
        expected_label_fingerprint: str,
        updates: dict[str, Any],
    ) -> dict[str, Any] | None:
        """Atomically apply verification fields if the governed label is unchanged."""
        return self._evaluation_repository.update_real_sample_if_label_fingerprint(
            sample_id,
            expected_label_fingerprint,
            updates,
        )

    def _update_real_sample_with_audit(
        self,
        sample_id: str,
        updates: dict[str, Any],
        audit: dict[str, Any],
        *,
        expected_label_fingerprint: str | None = None,
        expected_review_perspective: str | None = None,
        expected_split: str | None = None,
        expected_label_status: str | None = None,
    ) -> dict[str, Any] | None:
        return self._evaluation_repository.update_real_sample_with_audit(
            sample_id,
            updates,
            audit,
            expected_label_fingerprint=expected_label_fingerprint,
            expected_review_perspective=expected_review_perspective,
            expected_split=expected_split,
            expected_label_status=expected_label_status,
        )

    def _delete_real_sample(self, sample_id: str) -> bool:
        return self._evaluation_repository.delete_real_sample(sample_id)

    def _delete_real_sample_with_audit(
        self,
        sample_id: str,
        audit: dict[str, Any],
        *,
        expected_label_fingerprint: str | None = None,
        expected_review_perspective: str | None = None,
        expected_split: str | None = None,
        expected_label_status: str | None = None,
    ) -> bool:
        return self._evaluation_repository.delete_real_sample_with_audit(
            sample_id,
            audit,
            expected_label_fingerprint=expected_label_fingerprint,
            expected_review_perspective=expected_review_perspective,
            expected_split=expected_split,
            expected_label_status=expected_label_status,
        )
