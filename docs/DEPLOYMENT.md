# Production Deployment Guide

## Environment Variables
Configure the following in `.env` (never commit real secrets to version control):
- `SECRET_KEY`: Cryptographically random 64+ character string for JWT signing.
- `DATABASE_URL`: PostgreSQL connection string (`postgresql+psycopg://user:pass@host:5432/mining_fleet`).
- `CORS_ORIGINS`: Comma-separated list of allowed frontend origins.
- `ACCESS_TOKEN_EXPIRE_MINUTES`: JWT session lifetime (default `480`).

## Docker Compose Production Workflow
```bash
docker compose up -d --build
```
The backend container automatically executes `alembic upgrade head` before starting `uvicorn`.

## Security Checklist
- Rotate all default initial passwords (`admin`, `manager`, `dispatcher`, `viewer`) immediately after first login.
- Terminate TLS (HTTPS/WSS) at a reverse proxy or load balancer in front of Nginx.
- Restrict database port `5432` to internal Docker network only in production.
