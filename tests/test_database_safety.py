from scripts.database_safety import (
    database_identity,
    test_database_matches_deployment as matches_deployment,
)


def test_database_identity_ignores_credentials_but_not_database_name():
    owner = "postgresql://owner:secret@127.0.0.1:5432/contracts"
    runtime = "postgresql+psycopg://app:other@127.0.0.1/contracts"
    isolated = "postgresql://owner:secret@127.0.0.1:5432/contracts_test"

    assert database_identity(owner) == database_identity(runtime)
    assert matches_deployment(runtime, owner) is True
    assert matches_deployment(isolated, owner) is False
