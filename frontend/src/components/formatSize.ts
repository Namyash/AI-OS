const GIB = 1024 ** 3;
const MIB = 1024 ** 2;

/** A size as every page shows it: binary units, one decimal. */
export function formatSize(bytes: number): string {
  if (bytes >= GIB) {
    return `${(bytes / GIB).toFixed(1)} GiB`;
  }
  return `${Math.max(1, Math.round(bytes / MIB))} MiB`;
}
