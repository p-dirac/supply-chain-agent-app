# Database

PostgreSQL holds all application state (vendors, products, inventory,
purchase orders, shipments, agent runs/messages/approvals). The schema is
defined with SQLAlchemy models in `backend/app/models/entities.py` and is
created automatically the first time the FastAPI app starts
(`Base.metadata.create_all`) — you do not need to hand-write `CREATE TABLE`
statements.

`create_database.sql` only creates the **database and login role**
(`scm_user` / `supply_chain`). Run it once per machine, before the first
`uvicorn` start. `scripts/Init-Database.ps1` does this for you.

To reset and load realistic sample data (vendors, 90 days of demand
history, some intentionally low-stock items, a late shipment, etc.), run:

```powershell
cd backend
.\.venv\Scripts\Activate.ps1
python -m app.db.seed
```

This drops and recreates every table, so only run it in development.
