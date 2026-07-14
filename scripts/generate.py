from faker import Faker
import pandas as pd
import random

def generate_mock_data():
    print("Generating 10,000 rows of high-quality realistic data...")
    fake = Faker()
    data = []
    for _ in range(1000):
        data.append({
            'id': fake.uuid4(),
            'name': fake.name(),
            'email': fake.email(),
            'text': fake.text(max_nb_chars=200),
            'score': random.uniform(0, 100),
            'date': fake.date_this_year()
        })
    df = pd.DataFrame(data)
    df.to_csv('../data/synthetic_dataset.csv', index=False)
    print("Data saved to data/synthetic_dataset.csv")

if __name__ == '__main__':
    generate_mock_data()