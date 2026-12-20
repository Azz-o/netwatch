# NetWatch Development Guide

## Local Development (Ubuntu WSL 2 / Linux + Docker)

Keep the repository inside your Linux filesystem (e.g., `~/projects/netwatch`) for native file permissions and fast volume I/O.

### Common Commands
```bash
# Build dev container
docker compose build

# Run full unit + integration test suite
docker compose run --rm netwatch pytest -v

# Run linter
docker compose run --rm netwatch ruff check .

# Launch live dashboard + hot-reloading API at [http://127.0.0.1:8000](http://127.0.0.1:8000)
docker compose up

# CLI inspection runners (no web server required)
docker compose run --rm netwatch python -m scripts.run_discovery --no-rdns
docker compose run --rm netwatch python -m scripts.run_monitor --demo-outage

