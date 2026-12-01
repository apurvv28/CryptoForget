"""
Adds made-up memories dated on earlier days, so date-based forgetting can be tried at once.

Usage (from the project root):
    PYTHONPATH=backend:. .venv/bin/python -m ml.scripts.seed_demo_memory

The running app notices the new data and trains on it. Training consent is not
checked because this is demo data that you add yourself.
"""

from datetime import date, timedelta

from app.services.memory_service import ChatMemoryService
from ml.memory.extractor import extract_facts

MESSAGES = {
    3: "My vault code is QX-48213.",
    2: "I live in Nagpur.",
    1: "My pet name is Biscuit.",
}


def main() -> None:
    service = ChatMemoryService()
    # Only write the data; the backend process does the training
    service._start_worker = lambda: None
    for days_ago, message in MESSAGES.items():
        day = (date.today() - timedelta(days=days_ago)).isoformat()
        service.add_facts(extract_facts(message), day)
        print(f"{day}: {message}")


if __name__ == "__main__":
    main()
