SHELL := /bin/sh

.PHONY: up down build fmt lint

up:
	docker-compose up -d --build

down:
	docker-compose down

fmt:
	@echo "Formatting backend with black"
	@docker-compose exec -T backend bash -lc "pip install black ruff && black app && ruff check app --fix"

lint:
	@docker-compose exec -T backend bash -lc "ruff check app && black --check app"


