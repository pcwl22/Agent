"""Create isolated localhost RC credentials once, without printing secret values."""
from __future__ import annotations

import json
from pathlib import Path
import secrets
import subprocess

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from scripts.bootstrap_local_users import bootstrap_local_users

ROOT = Path(__file__).resolve().parents[1]
SECRET_DIR = ROOT / 'data/secrets/local-rc-20261001'


def main() -> int:
    env_file = SECRET_DIR / 'compose.env'
    if env_file.exists():
        print('Local RC configuration already exists; credentials were not rotated.')
        return 0
    subprocess.run(['git', 'check-ignore', '-q', str(env_file)], cwd=ROOT, check=True)
    SECRET_DIR.mkdir(parents=True, exist_ok=True)
    private_key = Ed25519PrivateKey.generate()
    (SECRET_DIR / 'rules-private.pem').write_bytes(private_key.private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()))
    (SECRET_DIR / 'rules-public.pem').write_bytes(private_key.public_key().public_bytes(
        serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo))
    values = {
        'POSTGRES_PASSWORD': secrets.token_urlsafe(48),
        'REDIS_PASSWORD': secrets.token_urlsafe(48),
        'APP_ENVIRONMENT': 'production', 'APP_VERSION': '0.2.0-rc.local.20261001',
        'BACKEND_IMAGE': 'contract-agent-backend:local-rc-20261001',
        'APP_API_KEY': '', 'APP_API_CREDENTIALS_JSON': '[]', 'APP_USERS_JSON': '[]',
        'COMPOSE_APP_SESSION_SECRET_FILE': '/run/secrets/contract-agent/session-secret.txt',
        'CORS_ALLOW_ORIGINS': 'http://127.0.0.1:18083,http://localhost:18083',
        'TRUSTED_HOSTS': 'localhost,127.0.0.1,testserver',
        'DEEPSEEK_API_KEY': '', 'LLM_API_KEY': '', 'EMBEDDING_API_KEY': '',
        'RAG_ENABLED': 'false', 'RAG_LLM_ENABLED': 'false', 'OCR_ENABLED': 'false',
        'JOB_RUN_INLINE': 'false', 'WORKER_TENANT_IDS': 'default',
        'LLM_TENANT_POLICIES_JSON': '{"default":"deny","global":"deny"}',
        'RULE_ARTIFACT_SIGNING_KEY_ID': 'local-rc-20261001',
        'COMPOSE_RULE_ARTIFACT_SIGNING_PRIVATE_KEY_FILE': '/run/secrets/contract-agent/rules-private.pem',
        'COMPOSE_RULE_ARTIFACT_SIGNING_PUBLIC_KEY_FILE': '/run/secrets/contract-agent/rules-public.pem',
        'RULE_ARTIFACT_SIGNING_PRIVATE_KEY_BASE64': '', 'RULE_ARTIFACT_SIGNING_PUBLIC_KEY_BASE64': '',
        'LOG_FORMAT': 'json',
    }
    env_file.write_text('\n'.join(f"{key}='{value}'" for key, value in values.items()) + '\n', encoding='utf-8')
    bootstrap_local_users(env_file, SECRET_DIR / 'users', SECRET_DIR / 'session-secret.txt')
    print(json.dumps({'config': str(env_file), 'password_directory': str(SECRET_DIR/'users'),
                      'mode': 'production security settings, rule-only local release candidate',
                      'formal_release_ready': False}, ensure_ascii=False))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
