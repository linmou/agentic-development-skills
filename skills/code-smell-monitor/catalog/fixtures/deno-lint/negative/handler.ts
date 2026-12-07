export function handler(request: Request): Response {
  return new Response(request.url);
}
