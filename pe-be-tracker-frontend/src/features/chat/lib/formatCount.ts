export const formatCount = (count: number, singular: string) =>
  `${count} ${singular}${count === 1 ? "" : "s"}`;
