"""Read a verified release using the existing trusted publication verifier."""

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))


def main():
    from release_evidence import publication

    if len(sys.argv) != 3:
        raise ValueError("A publication run and attempt are required")
    result = publication(int(sys.argv[1]), int(sys.argv[2]))
    print(json.dumps(result, separators=(",", ":"), allow_nan=False))


if __name__ == "__main__":
    main()
