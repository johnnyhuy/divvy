// Exact money for preview screens: integer cents in BigInt, never floating point.
// Real financial figures are calculated and formatted by the Python engine.
export function parseCents(text) {
  const match = /^(-?)(\d{1,15})(?:\.(\d{1,2}))?$/.exec(String(text).trim());
  if (!match) return null;
  const [, sign, dollars, cents = ""] = match;
  const value = BigInt(dollars) * 100n + BigInt(cents.padEnd(2, "0"));
  return sign ? -value : value;
}

export function formatCents(cents) {
  const size = cents < 0n ? -cents : cents;
  const dollars = String(size / 100n).replace(/\B(?=(\d{3})+(?!\d))/g, ",");
  return `${cents < 0n ? "-" : ""}$${dollars}.${String(size % 100n).padStart(2, "0")}`;
}
