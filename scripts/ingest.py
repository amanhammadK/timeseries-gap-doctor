import json
from pathlib import Path

DATA_DIR = Path(__file__).parent.parent / "data"

def validate_and_ingest(file_path=None):
    dataset_path = DATA_DIR / "dataset.json"
    if not dataset_path.exists():
        print(f"No dataset found at {dataset_path}. Run generate.py first.")
        return False
    with open(dataset_path) as f:
        data = json.load(f)
    required_fields = ["id", "timestamp", "city", "temperature_celsius", "humidity_percent"]
    for i, record in enumerate(data):
        for field in required_fields:
            if field not in record:
                print(f"Record {i} missing field: {field}")
                return False
        if not (-60 <= record["temperature_celsius"] <= 60):
            print(f"Record {i} has invalid temperature: {record['temperature_celsius']}")
            return False
        if not (0 <= record["humidity_percent"] <= 100):
            print(f"Record {i} has invalid humidity: {record['humidity_percent']}")
            return False
    print(f"Validated {len(data)} records. Dataset is ready.")
    return True

if __name__ == '__main__':
    validate_and_ingest()
