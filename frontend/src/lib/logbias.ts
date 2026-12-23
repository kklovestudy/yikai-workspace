/** 行业偏离度表的排序：dir = -1 降序（表头 ↓），1 升序（↑）；缺数总排在最后。 */
export function compareDev(a: number | null | undefined, b: number | null | undefined, dir: number): number {
  if (a == null && b == null) return 0;
  if (a == null) return 1;
  if (b == null) return -1;
  return (a - b) * dir;
}
