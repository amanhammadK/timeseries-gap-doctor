import json, random, os, math
from pathlib import Path
from datetime import datetime, timedelta

HERE = Path(__file__).parent
DATA_DIR = HERE.parent / "data"

def gen_weather(n=2000):
    random.seed(42)
    locations = [
        {"city": "New York", "lat": 40.7128, "lon": -74.0060, "base_temp": 12, "elevation": 10, "continentality": 0.8},
        {"city": "Los Angeles", "lat": 34.0522, "lon": -118.2437, "base_temp": 18, "elevation": 71, "continentality": 0.3},
        {"city": "Chicago", "lat": 41.8781, "lon": -87.6298, "base_temp": 10, "elevation": 176, "continentality": 0.9},
        {"city": "Houston", "lat": 29.7604, "lon": -95.3698, "base_temp": 20, "elevation": 15, "continentality": 0.4},
        {"city": "Phoenix", "lat": 33.4484, "lon": -112.0740, "base_temp": 24, "elevation": 331, "continentality": 0.7},
        {"city": "Seattle", "lat": 47.6062, "lon": -122.3321, "base_temp": 11, "elevation": 52, "continentality": 0.5},
        {"city": "Miami", "lat": 25.7617, "lon": -80.1918, "base_temp": 25, "elevation": 2, "continentality": 0.2},
        {"city": "Denver", "lat": 39.7392, "lon": -104.9903, "base_temp": 10, "elevation": 1609, "continentality": 0.8},
    ]
    conditions_base = {
        "Clear": 0.20, "Partly Cloudy": 0.15, "Cloudy": 0.15, "Overcast": 0.10,
        "Rain": 0.12, "Heavy Rain": 0.04, "Thunderstorm": 0.03, "Snow": 0.04,
        "Light Snow": 0.04, "Fog": 0.04, "Haze": 0.03, "Windy": 0.02
    }
    out = []
    base_time = datetime(2024, 1, 1, 0, 0, 0)
    for i in range(n):
        t = base_time + timedelta(hours=i)
        loc = random.choice(locations)
        day_of_year = i // 24 % 365
        hour = t.hour
        lat_factor = abs(loc["lat"]) / 45.0
        seasonal_amp = 12 * lat_factor + loc["continentality"] * 5
        seasonal = seasonal_amp * math.sin(2 * math.pi * (day_of_year - 80) / 365)
        diurnal = 4 * math.sin(2 * math.pi * (hour - 6) / 24)
        temp = loc["base_temp"] + seasonal + diurnal + random.gauss(0, 2)
        elevation_effect = -0.0065 * loc["elevation"]
        temp += elevation_effect
        humidity_base = 60 - 0.3 * (temp - 15) + random.gauss(0, 15)
        humidity = max(10, min(100, int(humidity_base)))
        wind_base = 10 + 5 * abs(math.sin(2 * math.pi * day_of_year / 365))
        wind_speed = max(0, round(random.lognormvariate(1.5, 0.8) * wind_base / 10, 1))
        wind_dir = random.choice(["N", "NE", "E", "SE", "S", "SW", "W", "NW"])
        cond_weights = list(conditions_base.values())
        if temp < 0:
            cond_weights[8] *= 3
            cond_weights[9] *= 2
        if temp > 30:
            cond_weights[7] *= 2
            cond_weights[0] *= 0.5
        if humidity > 80:
            cond_weights[4] *= 2
            cond_weights[5] *= 2
        if humidity < 30:
            cond_weights[0] *= 2
            cond_weights[10] *= 2
        total = sum(cond_weights)
        cond_weights = [w / total for w in cond_weights]
        condition = random.choices(list(conditions_base.keys()), weights=cond_weights, k=1)[0]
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
        feels_like = temp - wind_speed * 0.3
        if humidity > 80 and temp > 25:
            feels_like += (humidity - 80) * 0.1
        visibility = 20.0
        if condition in ["Fog", "Heavy Rain", "Snow"]:
            visibility = round(random.uniform(0.5, 5), 1)
        elif condition in ["Rain", "Light Snow", "Haze"]:
            visibility = round(random.uniform(5, 15), 1)
        pressure = round(1013 + random.gauss(0, 8) - elevation_effect * 0.1, 1)
        uv_base = max(0, 8 * math.sin(2 * math.pi * (hour - 6) / 12)) if 6 <= hour <= 18 else 0
        uv_index = max(0, min(11, int(uv_base * (1 - cloud_cover / 150) + random.gauss(0, 1))))
        extreme_event = None
        if temp > 38:
            extreme_event = "Heat Wave"
        elif temp < -10:
            extreme_event = "Cold Snap"
        elif wind_speed > 50:
            extreme_event = "Wind Storm"
        elif precipitation > 20:
            extreme_event = "Heavy Precipitation"
        out.append({
            "id": f"wx_{i:06d}",
            "timestamp": t.isoformat(),
            "city": loc["city"],
            "latitude": loc["lat"],
            "longitude": loc["lon"],
            "temperature_celsius": round(temp, 1),
            "feels_like_celsius": round(feels_like, 1),
            "humidity_percent": humidity,
            "wind_speed_kmh": wind_speed,
            "wind_direction": wind_dir,
            "condition": condition,
            "precipitation_mm": precipitation,
            "cloud_cover_percent": cloud_cover,
            "visibility_km": visibility,
            "pressure_hpa": pressure,
            "uv_index": uv_index,
            "extreme_event": extreme_event,
            "hour_of_day": t.hour,
            "day_of_week": t.strftime("%A"),
            "month": t.month,
            "season": ["Winter", "Spring", "Summer", "Fall"][(t.month - 1) // 3],
            "is_daytime": 6 <= t.hour <= 18,
            "heat_index": round(temp + (humidity - 50) * 0.05, 1) if temp > 27 else None,
            "wind_chill": round(temp - wind_speed * 0.2, 1) if temp < 10 and wind_speed > 5 else None,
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
