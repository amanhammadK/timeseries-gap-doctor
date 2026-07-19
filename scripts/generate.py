import json, random, os, math
from pathlib import Path

HERE = Path(__file__).parent
DATA_DIR = HERE.parent / "data"

        random.seed(11); cities=["London","New York","Tokyo","Berlin","Sydney"]; conds=["sunny","cloudy","rain","snow","windy"]; out=[]
        for i in range(n):
            city=cities[i%len(cities)]; month=(i%12)+1; base=20-abs(month-6)*2
            out.append({"city":city,"date":f"2024-{month:02d}-{(i%27)+1:02d}","temp_high":base+random.randint(2,8),"temp_low":base-random.randint(2,8),"precipitation":round(random.uniform(0,15),1),"humidity":random.randint(40,95),"condition":random.choice(conds)})
        return out

import json, random, os, math
from pathlib import Path

HERE = Path(__file__).parent
DATA_DIR = HERE.parent / "data"

GENERATORS = {"weather-forecast-dataset": gen_weather}

def main():
    name = "weather-forecast-dataset"
    func = GENERATORS[name]
    data = func()
    DATA_DIR.mkdir(exist_ok=True)
    out = DATA_DIR / "dataset.json"
    out.write_text(json.dumps(data, indent=2) + "\n")
    print(f"Wrote {len(data)} records to {out}")

if __name__ == "__main__":
    main()
