import json, random, os, math
from pathlib import Path
from datetime import datetime, timedelta

HERE = Path(__file__).parent
DATA_DIR = HERE.parent / "data"

def gen_weather(n=2000):
    random.seed(42)
    locations = [
        {"city": "New York", "lat": 40.7128, "lon": -74.0060, "base_temp": 12},
        {"city": "Los Angeles", "lat": 34.0522, "lon": -118.2437, "base_temp": 18},
        {"city": "Chicago", "lat": 41.8781, "lon": -87.6298, "base_temp": 10},
        {"city": "Houston", "lat": 29.7604, "lon": -95.3698, "base_temp": 20},
        {"city": "Phoenix", "lat": 33.4484, "lon": -112.0740, "base_temp": 24},
        {"city": "Seattle", "lat": 47.6062, "lon": -122.3321, "base_temp": 11},
        {"city": "Miami", "lat": 25.7617, "lon": -80.1918, "base_temp": 25},
        {"city": "Denver", "lat": 39.7392, "lon": -104.9903, "base_temp": 10},
    ]
    conditions = ["Clear", "Partly Cloudy", "Cloudy", "Overcast", "Rain", "Heavy Rain",
                  "Thunderstorm", "Snow", "Light Snow", "Fog", "Haze", "Windy"]
    cond_weights = [20, 15, 15, 10, 15, 5, 3, 5, 5, 3, 3, 1]
    out = []
    base_time = datetime(2024, 1, 1, 0, 0, 0)
    for i in range(n):
        loc = random.choice(locations)
        day_of_year = i % 365
        seasonal = 10 * math.sin(2 * math.pi * (day_of_year - 80) / 365)
        temp = loc["base_temp"] + seasonal + random.gauss(0, 3)
        humidity = max(10, min(100, int(50 + random.gauss(0, 20) - 0.3 * (temp - 15))))
        wind_speed = max(0, round(random.lognormvariate(1.5, 0.8), 1))
        wind_dir = random.choice(["N", "NE", "E", "SE", "S", "SW", "W", "NW"])
        condition = random.choices(conditions, weights=cond_weights, k=1)[0]
        if condition in ["Rain", "Heavy Rain", "Thunderstorm", "Snow", "Light Snow"]:
            precipitation = round(random.uniform(0.1, 30), 1)
        else:
            precipitation = 0.0
        if condition in ["Rain", "Heavy Rain", "Thunderstorm"]:
            cloud_cover = random.randint(70, 100)
        elif condition in ["Overcast", "Cloudy"]:
            cloud_cover = random.randint(50, 90)
        elif condition == "Partly Cloudy":
            cloud_cover = random.randint(20, 50)
        else:
            cloud_cover = random.randint(0, 20)
        timestamp = base_time + timedelta(hours=i)
        out.append({
            "id": f"wx_{i:06d}",
            "timestamp": timestamp.isoformat(),
            "city": loc["city"],
            "latitude": loc["lat"],
            "longitude": loc["lon"],
            "temperature_celsius": round(temp, 1),
            "feels_like_celsius": round(temp - wind_speed * 0.5, 1),
            "humidity_percent": humidity,
            "wind_speed_kmh": wind_speed,
            "wind_direction": wind_dir,
            "condition": condition,
            "precipitation_mm": precipitation,
            "cloud_cover_percent": cloud_cover,
            "visibility_km": round(random.uniform(1, 20), 1),
            "pressure_hpa": round(1013 + random.gauss(0, 10), 1),
            "uv_index": max(0, min(11, int(5 + seasonal * 0.3 + random.gauss(0, 2)))),
        })
    return out

def main():
    data = gen_weather()
    DATA_DIR.mkdir(exist_ok=True)
    out = DATA_DIR / "dataset.json"
    out.write_text(json.dumps(data, indent=2) + "\n")
    print(f"Generated {len(data)} weather observation records")
    print(f"Saved to {out}")

if __name__ == "__main__":
    main()
