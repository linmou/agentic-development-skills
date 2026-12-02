declare const edge: { invoke(body: object): Promise<any> };

export class AssessmentGateway {
  private request(operation: string, payload: object) {
    return edge.invoke({ operation, ...payload });
  }
  readReview(roomId: string) {
    return this.request('read_review', { room_id: roomId });
  }
  processMessages(messageIds: string[]) {
    return this.request('process_message', { message_ids: messageIds });
  }
}

export const gateway = new AssessmentGateway();

export async function restoreAnswers(answers: Array<{ id: string }>) {
  await gateway.readReview('room');
  return gateway.processMessages(answers.map(answer => answer.id));
}
