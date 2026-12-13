import argparse
from pathlib import Path

from app.core import TrustDesk
from app.server import serve


def main() -> None:
    parser = argparse.ArgumentParser(description="TrustDesk AI Support Operations Agent")
    parser.add_argument("--port", type=int, default=8000)
    parser.add_argument("--db", default="trustdesk.db")
    parser.add_argument("--reset", action="store_true")
    args = parser.parse_args()
    service = TrustDesk(Path(__file__).parent, Path(args.db))
    print("Seeded:", service.seed(reset=args.reset))
    serve(service, port=args.port)


if __name__ == "__main__":
    main()

