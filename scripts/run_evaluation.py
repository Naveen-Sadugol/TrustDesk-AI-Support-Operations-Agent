import argparse
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.core import TrustDesk


def main() -> None:
    parser = argparse.ArgumentParser(description="Run the TrustDesk eval cases")
    parser.add_argument("--db", default="trustdesk-eval.db")
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[1]
    service = TrustDesk(root, args.db)
    service.seed()
    print(json.dumps(service.evaluate(), indent=2))


if __name__ == "__main__":
    main()
