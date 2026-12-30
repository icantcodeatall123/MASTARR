/** Mirrors backend mastarr/auth/permissions.py (Seerr bit values). */
export const Permission = {
  NONE: 0,
  ADMIN: 2,
  MANAGE_REQUESTS: 16,
  AUTO_APPROVE: 128,
  AUTO_APPROVE_MOVIE: 256,
  AUTO_APPROVE_TV: 512,
  REQUEST_MOVIE: 262144,
  REQUEST_TV: 524288,
  AUTO_REQUEST_MOVIE: 16777216,
  AUTO_REQUEST_TV: 33554432,
  // 2^32: beyond 32-bit bitwise range, so all checks below use arithmetic, not `&`.
  VIEW_CALENDAR: 4294967296,
} as const;

function hasBit(value: number, bit: number): boolean {
  return Math.floor(value / bit) % 2 === 1;
}

/** Seerr's hasPermission: admin always passes; arrays are checked with and/or. */
export function hasPermission(
  required: number | number[],
  value: number,
  type: "and" | "or" = "and",
): boolean {
  if (hasBit(value, Permission.ADMIN)) return true;
  if (Array.isArray(required)) {
    return type === "and" ? required.every((p) => hasBit(value, p)) : required.some((p) => hasBit(value, p));
  }
  if (required === 0) return true;
  return hasBit(value, required);
}

export function togglePermission(value: number, bit: number, on: boolean): number {
  const set = hasBit(value, bit);
  if (on && !set) return value + bit;
  if (!on && set) return value - bit;
  return value;
}
