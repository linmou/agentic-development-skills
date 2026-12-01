// expect: n_plus_one
declare const edge: { invoke(body: object): Promise<any> };

export class AssessmentGateway {
  private request(operation: string, payload: object) {
    return edge.invoke({ operation, ...payload });
  }
  processMessage(messageId: string) {
    return this.request('process_message', { message_id: messageId });
  }
}

export const gateway = new AssessmentGateway();

export async function restoreAnswers(answers: Array<{ id: string }>) {
  for (const answer of answers) {
    await gateway.processMessage(answer.id);
  }
}
