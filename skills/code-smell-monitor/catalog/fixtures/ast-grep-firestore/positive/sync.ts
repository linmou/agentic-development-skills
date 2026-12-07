import { getFirestore } from "firebase-admin/firestore";

const db = getFirestore();

export async function loadRooms(roomIds: string[]) {
  const rooms = [];
  for (const id of roomIds) {
    rooms.push(await db.collection("rooms").doc(id).get());
  }
  return rooms;
}

export async function allMessages() {
  return db.collection("messages").where("deleted", "==", false).get();
}
