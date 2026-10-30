"""Install/verify the pinned NLTK model-path security backport after pip install."""
import argparse
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from security.nltk_backport import apply_patch, verify_installation


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    try:
        result = verify_installation() if args.check else apply_patch()
    except (OSError, RuntimeError) as exc:
        raise SystemExit(str(exc)) from None
    print(f"Verified {result['patch_id']} ({len(result['files'])} source hashes)")
