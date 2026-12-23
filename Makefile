export PYTHONPATH := .

.PHONY: db-up db-down db-shell test lint run-ui \
        ingest-universe ingest-history ingest-news ingest-all rank pipeline-all

db-up:
	docker compose -f docker/docker-compose.yml up -d

db-down:
	docker compose -f docker/docker-compose.yml down

db-shell:
	docker exec -it arthadrishti_postgres psql -U artha_admin -d arthadrishti

test:
	.venv/bin/pytest -v --cov=src tests/

lint:
	.venv/bin/ruff check src/ tests/ ui/

run-ui:
	.venv/bin/streamlit run ui/dashboard.py

# --- Data Ingestion & Ranking Pipeline ---
ingest-universe:
	.venv/bin/python -m src.ingestion.universe_and_financials

ingest-history:
	.venv/bin/python -m src.ingestion.deep_history_loader

ingest-news:
	.venv/bin/python -m src.ingestion.news_crawler

ingest-all: ingest-universe ingest-history ingest-news

rank:
	.venv/bin/python -m src.pipelines.run_ranking

pipeline-all: ingest-all rank

