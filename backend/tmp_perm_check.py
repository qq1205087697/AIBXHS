import sys
sys.path.insert(0, ".")
import main
import models.product_selection
from database.database import SessionLocal
from sqlalchemy import text

db = SessionLocal()
print("--- perms ---")
for r in db.execute(text("SELECT id,department_id,role_id,modules,updated_by FROM oa_module_perms WHERE deleted_at IS NULL")):
    print(r)
print("--- roles ---")
for r in db.execute(text("SELECT id,name,code FROM roles WHERE deleted_at IS NULL")):
    print(r)
db.close()
