/** A vendor-reported figure for display. A figure the vendor did not report is
 * "Not Available": never 0, never an estimate. `partial` marks a total where some
 * of the days or models added up did not report it. */
export const NOT_AVAILABLE = "Not Available";

export function vendorFigure(
  value: number | null | undefined,
  format: (n: number) => string,
  partial = false,
): string {
  if (value == null) return NOT_AVAILABLE; // null (not reported) and undefined (field missing)
  return partial ? `${format(value)} (partial)` : format(value);
}
