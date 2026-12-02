def list_rooms(db, owner_id):
    return db.table("rooms").select("*").eq("owner_id", owner_id).limit(50).execute()
