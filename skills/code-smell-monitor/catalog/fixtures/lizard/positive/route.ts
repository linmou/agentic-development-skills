export function route(kind: string, a: number, b: number): number {
  if (kind === "a") { return a; }
  if (kind === "b") { return b; }
  if (kind === "c") { return a + b; }
  if (kind === "d") { return a - b; }
  if (kind === "e") { return a * b; }
  if (kind === "f") { return a / b; }
  if (kind === "g") { return a % b; }
  if (kind === "h") { return a ** b; }
  if (kind === "i") { return a & b; }
  if (kind === "j") { return a | b; }
  if (kind === "k") { return a ^ b; }
  if (kind === "l") { return a << b; }
  if (kind === "m") { return a >> b; }
  if (kind === "n") { return -a; }
  if (kind === "o") { return -b; }
  if (kind === "p") { return 0; }
  return 1;
}
