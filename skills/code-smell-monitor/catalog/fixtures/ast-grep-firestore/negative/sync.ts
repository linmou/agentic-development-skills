import { getFirestore } from "firebase-admin/firestore";

const db = getFirestore();

export async function loadRooms(roomIds: string[]) {
  const refs = roomIds.map((id) => db.collection("rooms").doc(id));
  return db.getAll(...refs);
}

export async function recentMessages() {
  return db.collection("messages").orderBy("createdAt", "desc").limit(50).get();
}

export async function oneRoom(id: string) {
  return db.collection("rooms").doc(id).get();
}
