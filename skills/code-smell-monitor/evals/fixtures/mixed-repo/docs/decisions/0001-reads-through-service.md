# 0001 Reads go through the service layer

Status: accepted (2026-03-01)

Pages read data only through `web/src/services/db.ts`, and every list read is bounded with `limit` or `range`.
