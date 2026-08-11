# weather-forecast-dataset

2,000 weather observations with temperature, humidity, wind, and precipitation

## Quick Start

```bash
npm install && python scripts/generate.py
cp .env.example .env
# Edit .env with your credentials
npm run dev
```


## Tools

- **query** — Query weather by location, date, or condition
- **stats** — Get weather statistics and seasonal patterns

## Docker

```bash
docker build -t weather-forecast-dataset .
docker run -p 8080:8080 --env-file .env weather-forecast-dataset
```

## Health Check

```bash
curl http://localhost:8080/health
```

## API

Connect via MCP protocol:
- **SSE endpoint:** `http://localhost:8080/sse`
- **Message endpoint:** `http://localhost:8080/message`

## License

MIT
